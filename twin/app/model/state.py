from collections import defaultdict
from datetime import datetime, timedelta
import logging
from typing import Any, Callable, Dict, List, Optional, Tuple
import pandas as pd

from app.model.entities import (
    Event,
    HouseEntity,
    OutsideEntity,
    RoomEntity,
    SensorEntity,
    Transition,
    WeatherEntity,
)
from app.rules.engine import (
    EventDetector,
    evaluate_comfort_state,
    evaluate_house_energy_state,
    evaluate_humidity_state,
    evaluate_mould_risk,
    evaluate_sensor_health,
    evaluate_ventilate_advice,
)
from app.ml.drift import DriftMonitor
from app.ml.pipeline import (
    MLModelManager,
    build_live_features_from_buffers,
)
from app.store import SQLiteStore

logger = logging.getLogger("model.state")

# Sensor id -> dataset column, so received readings can be rebuilt into CSV-shaped rows for retraining
SENSOR_COLUMNS = {
    "energy/appliances": "Appliances", "energy/lights": "lights",
    "kitchen/temperature": "T1", "kitchen/humidity": "RH_1",
    "living_room/temperature": "T2", "living_room/humidity": "RH_2",
    "laundry/temperature": "T3", "laundry/humidity": "RH_3",
    "office/temperature": "T4", "office/humidity": "RH_4",
    "bathroom/temperature": "T5", "bathroom/humidity": "RH_5",
    "outside_north/temperature": "T6", "outside_north/humidity": "RH_6",
    "ironing_room/temperature": "T7", "ironing_room/humidity": "RH_7",
    "teen_room/temperature": "T8", "teen_room/humidity": "RH_8",
    "parents_room/temperature": "T9", "parents_room/humidity": "RH_9",
    "weather/temperature": "T_out", "weather/pressure": "Press_mm_hg", "weather/humidity": "RH_out",
    "weather/windspeed": "Windspeed", "weather/visibility": "Visibility", "weather/dewpoint": "Tdewpoint",
}


class TwinState:
    def __init__(
        self,
        thresholds: Dict[str, Any],
        layout: Dict[str, Any],
        store: SQLiteStore,
        ml_manager: MLModelManager,
        drift_monitor: DriftMonitor,
    ):
        self.thresholds = thresholds
        self.layout = layout
        self.store = store
        self.ml_manager = ml_manager
        self.drift_monitor = drift_monitor

        # Twin time: timestamp of latest reading
        self.twin_time: Optional[datetime] = None
        self.replay_speed: float = 600.0
        self.replay_status: str = "stopped"

        # Graph of Entities
        self.house = HouseEntity()
        self.outside = OutsideEntity()
        self.weather = WeatherEntity()
        self.rooms: Dict[str, RoomEntity] = {}
        self.sensors: Dict[str, SensorEntity] = {}

        # Mappings: sensor_id -> (target_entity_type, target_entity_id, quantity)
        self.sensor_mapping: Dict[str, Tuple[str, str, str]] = {}

        # Buffers: sensor_id -> list of (datetime, value)
        self.buffers_24h: Dict[str, List[Tuple[datetime, float]]] = defaultdict(list)

        # Transition logs & active events
        self.transitions: List[Transition] = []
        self.active_events: List[Event] = []
        self.recent_events: List[Event] = []

        # Event detector
        self.event_detector = EventDetector(self.thresholds)

        # Pending forecast targets: ts -> {"predicted": float, "readings": [float]}
        self.pending_forecasts: Dict[datetime, Dict[str, Any]] = {}

        # High usage alert cooldown tracking
        self.last_high_usage_alert_ts: Optional[datetime] = None

        # Readings received over MQTT, one CSV-shaped row per tick: ts -> {column: value}.
        # Retraining uses these plus archive rows before replay_start (set by main at startup).
        self.received_rows: Dict[datetime, Dict[str, float]] = {}
        self.replay_start: Optional[datetime] = None

        # Broadcaster hook (for WebSocket / MQTT state publication)
        self.on_state_tick: Optional[Callable[[Dict[str, Any]], None]] = None

        self._init_entities()

    def _init_entities(self):
        # Build rooms from layout
        rooms_cfg = self.layout.get("rooms", {})
        for room_id, rdata in rooms_cfg.items():
            self.rooms[room_id] = RoomEntity(
                id=room_id,
                name=rdata.get("name", room_id.replace("_", " ").title()),
                floor=rdata.get("floor", "ground"),
                is_wet_room=rdata.get("is_wet_room", False)
            )
            # Register room sensors
            for q, sid in rdata.get("sensors", {}).items():
                self.sensor_mapping[sid] = ("room", room_id, q)
                unit = "°C" if q == "temperature" else "%"
                self.sensors[sid] = SensorEntity(id=sid, quantity=q, unit=unit, cadence_minutes=10)

        # Register house energy sensors
        self.sensors["energy/appliances"] = SensorEntity(id="energy/appliances", quantity="appliances", unit="Wh", cadence_minutes=10)
        self.sensor_mapping["energy/appliances"] = ("house", "house", "appliances")

        self.sensors["energy/lights"] = SensorEntity(id="energy/lights", quantity="lights", unit="Wh", cadence_minutes=10)
        self.sensor_mapping["energy/lights"] = ("house", "house", "lights")

        # Register outside sensors
        self.sensors["outside_north/temperature"] = SensorEntity(id="outside_north/temperature", quantity="temperature", unit="°C", cadence_minutes=10)
        self.sensor_mapping["outside_north/temperature"] = ("outside", "outside", "temperature")

        self.sensors["outside_north/humidity"] = SensorEntity(id="outside_north/humidity", quantity="humidity", unit="%", cadence_minutes=10)
        self.sensor_mapping["outside_north/humidity"] = ("outside", "outside", "humidity")

        # Register weather station sensors
        weather_sensors = [
            ("weather/temperature", "temperature", "°C"),
            ("weather/pressure", "pressure", "mmHg"),
            ("weather/humidity", "humidity", "%"),
            ("weather/windspeed", "windspeed", "m/s"),
            ("weather/visibility", "visibility", "km"),
            ("weather/dewpoint", "dewpoint", "°C"),
        ]
        for sid, q, u in weather_sensors:
            self.sensors[sid] = SensorEntity(id=sid, quantity=q, unit=u, cadence_minutes=60)
            self.sensor_mapping[sid] = ("weather", "weather", q)

    def process_reading(self, sensor_id: str, ts_dt: datetime, value: float, unit: str, mute_events: bool = False):
        """Processes a single MQTT reading from a sensor."""
        # 1. Update twin time
        if self.twin_time is None or ts_dt > self.twin_time:
            self.twin_time = ts_dt

        # 2. Update buffer
        buf = self.buffers_24h[sensor_id]
        buf.append((ts_dt, value))
        # Keep rolling 24h
        cutoff_24h = ts_dt - timedelta(hours=24)
        self.buffers_24h[sensor_id] = [(t, v) for t, v in buf if t >= cutoff_24h]

        # 3. Update Sensor Entity
        sensor = self.sensors.get(sensor_id)
        if sensor:
            old_health = sensor.health
            sensor.last_value = value
            sensor.last_ts = ts_dt.isoformat()
            new_health = evaluate_sensor_health(
                sensor_id, value, ts_dt, self.twin_time, sensor.cadence_minutes, self.thresholds
            )
            if new_health != old_health:
                sensor.health = new_health
                self._record_transition(f"sensor:{sensor_id}", "health", old_health, new_health, ts_dt, mute_events)

        # 4. Route to observed Entity
        target = self.sensor_mapping.get(sensor_id)
        if not target:
            return

        ent_type, ent_id, quantity = target

        if ent_type == "room":
            self._update_room(ent_id, quantity, value, ts_dt, mute_events)
        elif ent_type == "outside":
            self._update_outside(quantity, value, ts_dt, mute_events)
        elif ent_type == "weather":
            self._update_weather(quantity, value, ts_dt)
        elif ent_type == "house":
            self._update_house_energy(quantity, value, ts_dt, mute_events)

        # Save to SQLite if not muting (muting used for initial state replay from archive)
        if not mute_events:
            self.store.record_reading(sensor_id, ts_dt.isoformat(), value, unit)
            # Muted warm-up rows are archive data, already used by retraining via the CSV: not recorded
            column = SENSOR_COLUMNS.get(sensor_id)
            if column:
                self.received_rows.setdefault(ts_dt, {})[column] = value

    def _update_room(self, room_id: str, quantity: str, value: float, ts: datetime, mute_events: bool):
        room = self.rooms[room_id]
        if quantity == "temperature":
            room.temperature = value
            # Evaluate comfort
            new_comfort = evaluate_comfort_state(value, room.comfort_state, self.thresholds)
            if new_comfort != room.comfort_state:
                old = room.comfort_state
                room.comfort_state = new_comfort
                self._record_transition(f"room:{room_id}", "comfort_state", old, new_comfort, ts, mute_events)

        elif quantity == "humidity":
            room.humidity = value
            # Evaluate humidity state
            new_rh_state = evaluate_humidity_state(value, room.humidity_state, self.thresholds)
            if new_rh_state != room.humidity_state:
                old = room.humidity_state
                room.humidity_state = new_rh_state
                self._record_transition(f"room:{room_id}", "humidity_state", old, new_rh_state, ts, mute_events)

            # Evaluate ventilate advice
            rh_buf = self.buffers_24h.get(f"{room_id}/humidity", [])
            new_vent = evaluate_ventilate_advice(rh_buf, ts, self.thresholds)
            if new_vent != room.ventilate_advice:
                old_v = "on" if room.ventilate_advice else "off"
                new_v = "on" if new_vent else "off"
                room.ventilate_advice = new_vent
                self._record_transition(f"room:{room_id}", "ventilate_advice", old_v, new_v, ts, mute_events)

            # Evaluate events (shower in bathroom, cooking in kitchen)
            if not mute_events:
                ev_updates = self.event_detector.update_humidity(room_id, ts, value, rh_buf)
                for up in ev_updates:
                    if up["action"] == "start":
                        ev_id = self.store.record_event_start(up["event_type"], room_id, ts.isoformat(), up.get("details"))
                        self.event_detector.set_event_db_id(up["event_type"], ev_id)
                        ev_obj = Event(
                            id=ev_id,
                            event_type=up["event_type"],
                            room=room_id,
                            start_ts=ts.isoformat(),
                            details=up.get("details", {})
                        )
                        self.active_events.append(ev_obj)
                        self.recent_events.insert(0, ev_obj)
                        if up["event_type"] not in room.active_events:
                            room.active_events.append(up["event_type"])
                    elif up["action"] == "end":
                        end_details = up.get("details", {})
                        if up.get("event_id"):
                            self.store.record_event_end(up["event_id"], ts.isoformat(), end_details)
                        # Remove from active
                        self.active_events = [e for e in self.active_events if not (e.event_type == up["event_type"] and e.room == room_id)]
                        if up["event_type"] in room.active_events:
                            room.active_events.remove(up["event_type"])
                        # Update event object in recent
                        for re in self.recent_events:
                            if re.event_type == up["event_type"] and re.room == room_id and re.end_ts is None:
                                re.end_ts = ts.isoformat()
                                re.details = {**(re.details or {}), **end_details}

            # Evaluate mould risk
            mute_windows = self.event_detector.shower_mute_windows if room_id == "bathroom" else []
            new_mould = evaluate_mould_risk(rh_buf, ts, mute_windows, self.thresholds)
            if new_mould != room.mould_risk:
                old_m = "on" if room.mould_risk else "off"
                new_m = "on" if new_mould else "off"
                room.mould_risk = new_mould
                self._record_transition(f"room:{room_id}", "mould_risk", old_m, new_m, ts, mute_events)

    def _update_outside(self, quantity: str, value: float, ts: datetime, mute_events: bool):
        if quantity == "temperature":
            self.outside.temperature = value
        elif quantity == "humidity":
            # Suspect check
            min_rh = self.thresholds.get("sensor_health", {}).get("outside_humidity_min", 1.0)
            max_rh = self.thresholds.get("sensor_health", {}).get("outside_humidity_max", 99.9)
            if value <= min_rh or value >= max_rh:
                self.outside.humidity_suspect = True
            else:
                self.outside.humidity_suspect = False
                self.outside.humidity = value

    def _update_weather(self, quantity: str, value: float, ts: datetime):
        self.weather.last_ts = ts.isoformat()
        if quantity == "temperature":
            self.weather.temperature = value
        elif quantity == "pressure":
            self.weather.pressure = value
        elif quantity == "humidity":
            self.weather.humidity = value
        elif quantity == "windspeed":
            self.weather.windspeed = value
        elif quantity == "visibility":
            self.weather.visibility = value
        elif quantity == "dewpoint":
            self.weather.dewpoint = value

    def _update_house_energy(self, quantity: str, value: float, ts: datetime, mute_events: bool):
        if quantity == "appliances":
            self.house.appliances_power_wh = value
            # Evaluate house energy state
            new_state = evaluate_house_energy_state(
                value, ts, self.ml_manager.hourly_p75, self.thresholds
            )
            if new_state != self.house.energy_state:
                old = self.house.energy_state
                self.house.energy_state = new_state
                self._record_transition("house", "energy_state", old, new_state, ts, mute_events)

            # Update pending forecasts with new actual reading
            if not mute_events:
                self._update_pending_forecasts(ts, value)

        elif quantity == "lights":
            self.house.lights_power_wh = value

    def _update_pending_forecasts(self, current_ts: datetime, appliance_val: float):
        """Checks pending predictions, appends appliance reading, and evaluates errors when 60m complete."""
        finished_ts: List[datetime] = []

        for p_ts, data in self.pending_forecasts.items():
            if p_ts < current_ts <= p_ts + timedelta(minutes=60):
                data["readings"].append(appliance_val)
                if len(data["readings"]) == 6 or current_ts == p_ts + timedelta(minutes=60):
                    # 1 hour elapsed (6 readings)
                    actual_mean = float(sum(data["readings"]) / len(data["readings"]))
                    predicted = data["predicted"]
                    error = actual_mean - predicted

                    # Record in SQLite
                    self.store.update_prediction_actual(p_ts.isoformat(), actual_mean, error)

                    # Update drift monitor
                    retrain_needed = self.drift_monitor.record_live_error(
                        current_ts, error, self.ml_manager.validation_mae
                    )
                    if retrain_needed:
                        self.retrain_model(current_ts)

                    # High usage alert check (actual - predicted > residual_p95)
                    residual_p95 = self.ml_manager.residual_p95
                    if error > residual_p95:
                        gap_needed = timedelta(minutes=self.thresholds.get("events", {}).get("high_usage_alert", {}).get("min_gap_minutes", 60))
                        if self.last_high_usage_alert_ts is None or (current_ts - self.last_high_usage_alert_ts) >= gap_needed:
                            self.last_high_usage_alert_ts = current_ts
                            ev_id = self.store.record_event_start(
                                "high_usage", "house", current_ts.isoformat(),
                                {"error": round(error, 2), "threshold": round(residual_p95, 2)}
                            )
                            alert_ev = Event(
                                id=ev_id,
                                event_type="high_usage",
                                room="house",
                                start_ts=current_ts.isoformat(),
                                end_ts=(current_ts + timedelta(hours=1)).isoformat(),
                                details={"error": round(error, 2), "threshold": round(residual_p95, 2)}
                            )
                            self.active_events.append(alert_ev)
                            self.recent_events.insert(0, alert_ev)
                            if "high_usage" not in self.house.active_alerts:
                                self.house.active_alerts.append("high_usage")

                    finished_ts.append(p_ts)

        for f_ts in finished_ts:
            del self.pending_forecasts[f_ts]

    def received_records(self, before: datetime) -> List[Dict[str, Any]]:
        """Received ticks strictly older than `before`, as CSV-shaped rows."""
        return [{"date": ts, **cols} for ts, cols in sorted(self.received_rows.items()) if ts < before]

    def retrain_model(self, current_ts: datetime):
        """Retrain on archive rows before replay_start plus everything received over MQTT so far."""
        if self.replay_start is None:
            logger.warning("Retrain skipped: replay_start is not set, so the archive cutoff is unknown.")
            return
        self.ml_manager.retrain(
            csv_path=self.thresholds.get("CSV_PATH", "data/energydata_complete.csv"),
            replay_start=self.replay_start,
            mqtt_records=self.received_records(before=current_ts),
            twin_time=current_ts
        )

    def on_tick_completed(self, tick_ts: datetime):
        """Called after all sensor messages for a 10-minute tick have been processed."""
        # 1. Update ML Meta on House
        self.house.ml_meta.model_version = self.ml_manager.version
        self.house.ml_meta.trained_until = self.ml_manager.trained_until
        self.house.ml_meta.validation_mae = round(self.ml_manager.validation_mae, 2)
        self.house.ml_meta.rolling_mae = round(self.drift_monitor.rolling_mae, 2)
        self.house.ml_meta.drift_ratio = round(self.drift_monitor.drift_ratio, 2)
        self.house.ml_meta.drift_state = self.drift_monitor.drift_state
        self.house.ml_meta.last_retrain = self.drift_monitor.last_retrain_ts.isoformat() if self.drift_monitor.last_retrain_ts else None
        self.house.ml_meta.baseline_last_hour_mae = round(self.ml_manager.baseline_last_hour_mae, 2)
        self.house.ml_meta.baseline_hourly_mean_mae = round(self.ml_manager.baseline_hourly_mean_mae, 2)
        self.house.ml_meta.residual_p95 = round(self.ml_manager.residual_p95, 2)

        # 2. Run Live ML Forecast
        current_readings = {sid: s.last_value for sid, s in self.sensors.items() if s.last_value is not None}
        app_history = self.buffers_24h.get("energy/appliances", [])
        features = build_live_features_from_buffers(tick_ts, current_readings, app_history)
        if features is not None:
            forecast_wh = self.ml_manager.predict(features)
            self.house.forecast_next_hour_wh = round(forecast_wh, 2)
            # Register in pending forecasts for error checking in 1h
            self.pending_forecasts[tick_ts] = {
                "predicted": forecast_wh,
                "readings": []
            }
            self.store.record_prediction(tick_ts.isoformat(), round(forecast_wh, 2))

        # 3. Clean up active alerts whose end_ts has passed
        active_remaining = []
        for ev in self.active_events:
            if ev.end_ts and tick_ts >= datetime.fromisoformat(ev.end_ts):
                if ev.event_type == "high_usage" and "high_usage" in self.house.active_alerts:
                    self.house.active_alerts.remove("high_usage")
            else:
                active_remaining.append(ev)
        self.active_events = active_remaining

        # 4. Re-check sensor health against the completed tick, so a sensor that stops sending turns stale
        self._recheck_sensor_health(tick_ts)

        # 5. Notify broadcaster hook
        if self.on_state_tick:
            self.on_state_tick(self.get_full_state_dict())

    def _recheck_sensor_health(self, tick_ts: datetime):
        """Stale check for every sensor at the end of a tick, using each sensor's own cadence.
        Sensors with no reading yet are left as they are. A stale sensor recovers in process_reading."""
        for sid, sensor in self.sensors.items():
            if sensor.last_ts is None:
                continue
            new_health = evaluate_sensor_health(
                sid, sensor.last_value, datetime.fromisoformat(sensor.last_ts),
                tick_ts, sensor.cadence_minutes, self.thresholds
            )
            if new_health == "ok" and sensor.health == "suspect":
                continue  # only a new reading clears suspect
            if new_health != sensor.health:
                old_health = sensor.health
                sensor.health = new_health
                self._record_transition(f"sensor:{sid}", "health", old_health, new_health, tick_ts, False)

    def _record_transition(self, entity: str, attr: str, from_state: Optional[str], to_state: str, ts: datetime, mute: bool):
        tr = Transition(
            entity=entity,
            attribute=attr,
            from_state=from_state,
            to_state=to_state,
            ts=ts.isoformat()
        )
        self.transitions.append(tr)
        if len(self.transitions) > 200:
            self.transitions.pop(0)

        if not mute:
            self.store.record_transition(entity, attr, from_state, to_state, ts.isoformat())

    def get_full_state_dict(self) -> Dict[str, Any]:
        return {
            "twin_time": self.twin_time.isoformat() if self.twin_time else None,
            "replay_speed": self.replay_speed,
            "replay_status": self.replay_status,
            "house": self.house.model_dump(),
            "outside": self.outside.model_dump(),
            "weather": self.weather.model_dump(),
            "rooms": {rid: r.model_dump() for rid, r in self.rooms.items()},
            "sensors": {sid: s.model_dump() for sid, s in self.sensors.items()},
            "active_events": [e.model_dump() for e in self.active_events],
            "recent_events": [e.model_dump() for e in self.recent_events[:30]],
            "recent_transitions": [t.model_dump() for t in self.transitions[-30:]]
        }

    def bootstrap_initial_state(self, csv_path: str, replay_start: datetime):
        """Loads 24 hours of data before replay_start to establish initial state with events muted."""
        logger.info(f"Bootstrapping initial state from archive {csv_path} for 24h preceding {replay_start.isoformat()}...")
        df = pd.read_csv(csv_path)
        df["date"] = pd.to_datetime(df["date"])

        start_24h = replay_start - timedelta(hours=24)
        history_df = df[(df["date"] >= start_24h) & (df["date"] < replay_start)].sort_values("date").reset_index(drop=True)

        logger.info(f"Replaying {len(history_df)} archive rows for initial state warm-up...")
        for _, row in history_df.iterrows():
            ts = row["date"].to_pydatetime()
            is_hourly = (ts.minute == 0)

            for sid, target in self.sensor_mapping.items():
                col_name = None
                # Map sid back to column name
                if sid == "energy/appliances": col_name = "Appliances"
                elif sid == "energy/lights": col_name = "lights"
                elif sid == "kitchen/temperature": col_name = "T1"
                elif sid == "kitchen/humidity": col_name = "RH_1"
                elif sid == "living_room/temperature": col_name = "T2"
                elif sid == "living_room/humidity": col_name = "RH_2"
                elif sid == "laundry/temperature": col_name = "T3"
                elif sid == "laundry/humidity": col_name = "RH_3"
                elif sid == "office/temperature": col_name = "T4"
                elif sid == "office/humidity": col_name = "RH_4"
                elif sid == "bathroom/temperature": col_name = "T5"
                elif sid == "bathroom/humidity": col_name = "RH_5"
                elif sid == "outside_north/temperature": col_name = "T6"
                elif sid == "outside_north/humidity": col_name = "RH_6"
                elif sid == "ironing_room/temperature": col_name = "T7"
                elif sid == "ironing_room/humidity": col_name = "RH_7"
                elif sid == "teen_room/temperature": col_name = "T8"
                elif sid == "teen_room/humidity": col_name = "RH_8"
                elif sid == "parents_room/temperature": col_name = "T9"
                elif sid == "parents_room/humidity": col_name = "RH_9"
                elif sid == "weather/temperature" and is_hourly: col_name = "T_out"
                elif sid == "weather/pressure" and is_hourly: col_name = "Press_mm_hg"
                elif sid == "weather/humidity" and is_hourly: col_name = "RH_out"
                elif sid == "weather/windspeed" and is_hourly: col_name = "Windspeed"
                elif sid == "weather/visibility" and is_hourly: col_name = "Visibility"
                elif sid == "weather/dewpoint" and is_hourly: col_name = "Tdewpoint"

                if col_name and col_name in row and pd.notna(row[col_name]):
                    val = float(row[col_name])
                    unit = self.sensors[sid].unit if sid in self.sensors else ""
                    self.process_reading(sid, ts, val, unit, mute_events=True)

        logger.info(f"Initial state warm-up completed. Current twin time: {self.twin_time}")
