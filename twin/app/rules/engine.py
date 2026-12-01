from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple


def evaluate_comfort_state(
    current_temp: float,
    previous_state: str,
    thresholds: Dict[str, Any]
) -> str:
    cfg = thresholds.get("comfort", {})
    low = cfg.get("low_celsius", 18.0)
    high = cfg.get("high_celsius", 24.0)
    hyst = cfg.get("hysteresis_celsius", 0.5)

    if previous_state == "cold":
        if current_temp >= low + hyst:
            return "comfortable"
        return "cold"
    elif previous_state == "warm":
        if current_temp <= high - hyst:
            return "comfortable"
        return "warm"
    elif previous_state == "comfortable":
        if current_temp < low - hyst:
            return "cold"
        elif current_temp > high + hyst:
            return "warm"
        return "comfortable"
    else:  # unknown or unset
        if current_temp < low:
            return "cold"
        elif current_temp > high:
            return "warm"
        return "comfortable"


def evaluate_humidity_state(
    current_rh: float,
    previous_state: str,
    thresholds: Dict[str, Any]
) -> str:
    cfg = thresholds.get("humidity", {})
    dry = cfg.get("dry_percent", 30.0)
    humid = cfg.get("humid_percent", 70.0)
    hyst = cfg.get("hysteresis_percent", 3.0)

    if previous_state == "dry":
        if current_rh >= dry + hyst:
            return "normal"
        return "dry"
    elif previous_state == "humid":
        if current_rh <= humid - hyst:
            return "normal"
        return "humid"
    elif previous_state == "normal":
        if current_rh < dry - hyst:
            return "dry"
        elif current_rh > humid + hyst:
            return "humid"
        return "normal"
    else:  # unknown or unset
        if current_rh < dry:
            return "dry"
        elif current_rh > humid:
            return "humid"
        return "normal"


def evaluate_ventilate_advice(
    recent_rh_readings: List[Tuple[datetime, float]],
    current_ts: datetime,
    thresholds: Dict[str, Any]
) -> bool:
    """Ventilate advice: humidity above 70% for 60 minutes in a row."""
    cfg = thresholds.get("ventilate", {})
    threshold = cfg.get("humidity_threshold", 70.0)
    duration_mins = cfg.get("consecutive_minutes", 60)

    cutoff = current_ts - timedelta(minutes=duration_mins)
    # Filter readings in [cutoff, current_ts]
    window = [rh for ts, rh in recent_rh_readings if ts >= cutoff and ts <= current_ts]
    # Need at least 6 readings for 60 min (10 min cadence)
    if len(window) < (duration_mins // 10):
        return False
    return all(rh > threshold for rh in window)


def evaluate_mould_risk(
    rh_readings_24h: List[Tuple[datetime, float]],
    current_ts: datetime,
    shower_mute_windows: List[Tuple[datetime, datetime]],
    thresholds: Dict[str, Any]
) -> bool:
    """Mould risk: share of last 24h spent above 70% is over 10%.
    While a shower event is active and for 60 min after, that time is not counted.
    """
    cfg = thresholds.get("mould_risk", {})
    threshold = cfg.get("humidity_threshold", 70.0)
    share_threshold = cfg.get("share_threshold", 0.10)

    cutoff = current_ts - timedelta(hours=24)
    valid_readings = []

    for ts, rh in rh_readings_24h:
        if ts < cutoff or ts > current_ts:
            continue
        # Check if ts falls inside any shower mute window
        is_muted = any(start <= ts <= end for start, end in shower_mute_windows)
        if not is_muted:
            valid_readings.append(rh)

    if not valid_readings:
        return False

    count_above = sum(1 for rh in valid_readings if rh > threshold)
    return (count_above / len(valid_readings)) > share_threshold


def evaluate_house_energy_state(
    current_appliances_wh: float,
    current_ts: datetime,
    hourly_p75_dict: Dict[int, float],
    thresholds: Dict[str, Any]
) -> str:
    """night: 23:00 to 06:00 and appliances below night baseline;
    active: appliances above 75th percentile for that hour of day;
    otherwise quiet.
    """
    cfg = thresholds.get("house_energy", {})
    night_start = cfg.get("night_start_hour", 23)
    night_end = cfg.get("night_end_hour", 6)
    default_night_baseline = cfg.get("default_night_baseline_wh", 60.0)

    hour = current_ts.hour
    is_night_time = (hour >= night_start or hour < night_end)

    p75_for_hour = hourly_p75_dict.get(hour, 196.0)
    night_baseline = hourly_p75_dict.get(3, default_night_baseline)  # use 03:00 as representative night baseline

    if is_night_time and current_appliances_wh <= night_baseline:
        return "night"
    elif current_appliances_wh > p75_for_hour:
        return "active"
    else:
        return "quiet"


def evaluate_sensor_health(
    sensor_id: str,
    last_val: Optional[float],
    last_ts: Optional[datetime],
    current_twin_ts: datetime,
    cadence_mins: int,
    thresholds: Dict[str, Any]
) -> str:
    cfg = thresholds.get("sensor_health", {})
    stale_mult = cfg.get("stale_cadence_multiplier", 2.0)

    if last_ts is None:
        return "stale"

    # Suspect check for outside humidity
    if sensor_id == "outside_north/humidity" and last_val is not None:
        min_lim = cfg.get("outside_humidity_min", 1.0)
        max_lim = cfg.get("outside_humidity_max", 99.9)
        if last_val <= min_lim or last_val >= max_lim:
            return "suspect"

    # Stale check
    stale_threshold_seconds = cadence_mins * 60 * stale_mult
    if (current_twin_ts - last_ts).total_seconds() > stale_threshold_seconds:
        return "stale"

    return "ok"


class EventDetector:
    def __init__(self, thresholds: Dict[str, Any]):
        self.thresholds = thresholds
        # Active shower state: dict or None
        self.active_shower: Optional[Dict[str, Any]] = None
        # Finished showers mute windows: [(start_ts, mute_end_ts)]
        self.shower_mute_windows: List[Tuple[datetime, datetime]] = []

        # Active cooking state
        self.active_cooking: Optional[Dict[str, Any]] = None

    def set_event_db_id(self, event_type: str, db_id: int):
        """Store the database id of the event that was just started, so its end can be recorded."""
        active = self.active_shower if event_type == "shower" else self.active_cooking
        if active is not None:
            active["db_id"] = db_id

    def update_humidity(
        self,
        room: str,
        current_ts: datetime,
        current_rh: float,
        recent_buffer: List[Tuple[datetime, float]]
    ) -> List[Dict[str, Any]]:
        """Processes humidity reading for event detection.
        Returns list of event updates: [{'action': 'start'|'end', 'event_type': ..., 'room': ..., 'details': ...}]
        """
        updates = []
        cfg = self.thresholds.get("events", {})

        if room == "bathroom":
            updates.extend(self._handle_shower(current_ts, current_rh, recent_buffer, cfg.get("shower", {})))
        elif room == "kitchen":
            updates.extend(self._handle_cooking(current_ts, current_rh, recent_buffer, cfg.get("cooking", {})))

        # Prune old shower mute windows older than 48 hours
        cutoff = current_ts - timedelta(hours=48)
        self.shower_mute_windows = [
            (s, e) for (s, e) in self.shower_mute_windows if e >= cutoff
        ]

        return updates

    def _handle_shower(
        self,
        ts: datetime,
        current_rh: float,
        recent_buffer: List[Tuple[datetime, float]],
        cfg: Dict[str, Any]
    ) -> List[Dict[str, Any]]:
        updates = []
        rise_pts = cfg.get("rise_points", 8.0)
        rise_win = cfg.get("rise_window_minutes", 20)
        end_return_pts = cfg.get("end_return_points", 5.0)
        max_duration = cfg.get("max_duration_minutes", 120)

        if self.active_shower is not None:
            # Check end conditions
            start_ts = self.active_shower["start_ts"]
            pre_level = self.active_shower["pre_level"]
            duration_mins = (ts - start_ts).total_seconds() / 60.0

            should_end = False
            end_reason = ""
            if current_rh <= pre_level + end_return_pts:
                should_end = True
                end_reason = "returned_to_baseline"
            elif duration_mins >= max_duration:
                should_end = True
                end_reason = "max_duration_reached"

            if should_end:
                mute_extra_mins = self.thresholds.get("mould_risk", {}).get("shower_mute_extra_minutes", 60)
                mute_end_ts = ts + timedelta(minutes=mute_extra_mins)
                self.shower_mute_windows.append((start_ts, mute_end_ts))

                event_id = self.active_shower.get("db_id")
                updates.append({
                    "action": "end",
                    "event_type": "shower",
                    "room": "bathroom",
                    "event_id": event_id,
                    "start_ts": start_ts,
                    "end_ts": ts,
                    "details": {"end_reason": end_reason, "duration_mins": duration_mins}
                })
                self.active_shower = None
        else:
            # Check trigger: RH rises >= rise_pts within rise_win (20 min)
            win_start = ts - timedelta(minutes=rise_win)
            readings_in_win = [rh for r_ts, rh in recent_buffer if win_start <= r_ts <= ts]
            if len(readings_in_win) >= 2:
                min_rh = min(readings_in_win[:-1])  # min prior to current reading
                if (current_rh - min_rh) >= rise_pts:
                    self.active_shower = {
                        "start_ts": ts,
                        "pre_level": min_rh,
                        "trigger_rh": current_rh,
                    }
                    updates.append({
                        "action": "start",
                        "event_type": "shower",
                        "room": "bathroom",
                        "start_ts": ts,
                        "details": {"pre_level": min_rh, "rise": current_rh - min_rh}
                    })

        return updates

    def _handle_cooking(
        self,
        ts: datetime,
        current_rh: float,
        recent_buffer: List[Tuple[datetime, float]],
        cfg: Dict[str, Any]
    ) -> List[Dict[str, Any]]:
        updates = []
        rise_pts = cfg.get("rise_points", 5.0)
        rise_win = cfg.get("rise_window_minutes", 20)
        end_return_pts = cfg.get("end_return_points", 5.0)
        max_duration = cfg.get("max_duration_minutes", 120)

        if self.active_cooking is not None:
            start_ts = self.active_cooking["start_ts"]
            pre_level = self.active_cooking["pre_level"]
            duration_mins = (ts - start_ts).total_seconds() / 60.0

            should_end = False
            end_reason = ""
            if current_rh <= pre_level + end_return_pts:
                should_end = True
                end_reason = "returned_to_baseline"
            elif duration_mins >= max_duration:
                should_end = True
                end_reason = "max_duration_reached"

            if should_end:
                event_id = self.active_cooking.get("db_id")
                updates.append({
                    "action": "end",
                    "event_type": "cooking",
                    "room": "kitchen",
                    "event_id": event_id,
                    "start_ts": start_ts,
                    "end_ts": ts,
                    "details": {"end_reason": end_reason, "duration_mins": duration_mins}
                })
                self.active_cooking = None
        else:
            win_start = ts - timedelta(minutes=rise_win)
            readings_in_win = [rh for r_ts, rh in recent_buffer if win_start <= r_ts <= ts]
            if len(readings_in_win) >= 2:
                min_rh = min(readings_in_win[:-1])
                if (current_rh - min_rh) >= rise_pts:
                    self.active_cooking = {
                        "start_ts": ts,
                        "pre_level": min_rh,
                        "trigger_rh": current_rh,
                    }
                    updates.append({
                        "action": "start",
                        "event_type": "cooking",
                        "room": "kitchen",
                        "start_ts": ts,
                        "details": {"pre_level": min_rh, "rise": current_rh - min_rh}
                    })

        return updates

