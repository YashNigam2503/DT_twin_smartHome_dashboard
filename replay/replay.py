import csv
from datetime import datetime
import json
import logging
import os
import sys
import time
from typing import Any, Dict, List, Optional
import paho.mqtt.client as mqtt
import yaml

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [Replay] %(message)s"
)
logger = logging.getLogger("replay")


def parse_timestamp(ts_str: str) -> datetime:
    ts_str = ts_str.strip().strip('"').strip("'")
    if "T" in ts_str:
        return datetime.fromisoformat(ts_str)
    return datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S")


def calculate_target_time(t0_monotonic: float, t_sim: datetime, t0_sim: datetime, speed: float) -> float:
    """Compute target monotonic time for simulation timestamp.
    Formula: target = t0 + (T - T0) / speed
    """
    delta_seconds = (t_sim - t0_sim).total_seconds()
    return t0_monotonic + (delta_seconds / speed)


class ReplayService:
    def __init__(
        self,
        csv_path: str,
        sensors_yaml_path: str,
        mqtt_host: str = "mosquitto",
        mqtt_port: int = 1883,
        start_ts: Optional[datetime] = None,
        end_ts: Optional[datetime] = None,
        speed: float = 600.0,
    ):
        self.csv_path = csv_path
        self.sensors_yaml_path = sensors_yaml_path
        self.mqtt_host = mqtt_host
        self.mqtt_port = mqtt_port
        self.start_ts = start_ts
        self.end_ts = end_ts
        self.speed = speed

        self.sensors: List[Dict[str, Any]] = []
        self.load_sensors_config()

        self.mqtt_client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id="replay_service"
        )

    def load_sensors_config(self):
        with open(self.sensors_yaml_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
            self.sensors = data.get("sensors", [])
        logger.info(f"Loaded {len(self.sensors)} sensor definitions from {self.sensors_yaml_path}")

    def connect_mqtt(self, max_retries: int = 30, retry_delay: float = 2.0):
        for attempt in range(1, max_retries + 1):
            try:
                logger.info(f"Connecting to MQTT broker at {self.mqtt_host}:{self.mqtt_port} (attempt {attempt}/{max_retries})...")
                self.mqtt_client.connect(self.mqtt_host, self.mqtt_port, keepalive=60)
                self.mqtt_client.loop_start()
                logger.info("Connected to MQTT broker successfully.")
                return
            except Exception as e:
                logger.warning(f"Failed to connect to MQTT broker: {e}. Retrying in {retry_delay}s...")
                time.sleep(retry_delay)
        raise ConnectionError(f"Could not connect to MQTT broker {self.mqtt_host}:{self.mqtt_port} after {max_retries} attempts.")

    def publish_status(self, state: str, extra: Optional[Dict[str, Any]] = None):
        payload = {
            "state": state,
            "start": self.start_ts.isoformat() if self.start_ts else None,
            "end": self.end_ts.isoformat() if self.end_ts else None,
            "speed": self.speed,
            "t0_wall": datetime.now().isoformat(),
        }
        if extra:
            payload.update(extra)
        
        self.mqtt_client.publish(
            "home/replay/status",
            payload=json.dumps(payload),
            qos=1,
            retain=True
        )
        logger.info(f"Published replay status: {state}")

    def run(self):
        self.connect_mqtt()

        # Load CSV rows
        if not os.path.exists(self.csv_path):
            raise FileNotFoundError(f"CSV file not found at: {self.csv_path}")

        rows_to_replay = []
        with open(self.csv_path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                ts = parse_timestamp(row["date"])
                if self.start_ts and ts < self.start_ts:
                    continue
                if self.end_ts and ts > self.end_ts:
                    continue
                rows_to_replay.append((ts, row))

        total_rows = len(rows_to_replay)
        logger.info(f"Found {total_rows} rows to replay between {self.start_ts} and {self.end_ts} at {self.speed}x speed.")

        if total_rows == 0:
            logger.warning("No rows found for the specified replay period.")
            self.publish_status("finished", {"rows_replayed": 0})
            return

        t0_sim = rows_to_replay[0][0]
        t0_monotonic = time.monotonic()

        self.publish_status("running", {
            "total_rows": total_rows,
            "t0_sim": t0_sim.isoformat()
        })

        lags: List[float] = []

        for idx, (ts, row) in enumerate(rows_to_replay):
            target_time = calculate_target_time(t0_monotonic, ts, t0_sim, self.speed)
            now = time.monotonic()
            sleep_needed = target_time - now
            if sleep_needed > 0:
                time.sleep(sleep_needed)

            actual_time = time.monotonic()
            lag = max(0.0, actual_time - target_time)
            lags.append(lag)

            # Publish readings for this tick
            is_hourly = (ts.minute == 0)
            for sensor in self.sensors:
                # Weather columns linearly interpolated in original dataset: only stream when minute == 0
                if sensor.get("hourly_only") and not is_hourly:
                    continue

                col_name = sensor["column"]
                if col_name not in row:
                    continue

                raw_val = row[col_name].strip()
                try:
                    val = float(raw_val)
                except ValueError:
                    continue

                payload = {
                    "sensor_id": sensor["sensor_id"],
                    "ts": ts.isoformat(),
                    "value": val,
                    "unit": sensor["unit"],
                }

                self.mqtt_client.publish(
                    sensor["topic"],
                    payload=json.dumps(payload),
                    qos=1
                )

            if (idx + 1) % 100 == 0 or (idx + 1) == total_rows:
                mean_lag_ms = (sum(lags) / len(lags)) * 1000.0 if lags else 0.0
                max_lag_ms = max(lags) * 1000.0 if lags else 0.0
                logger.info(
                    f"Progress: {idx + 1}/{total_rows} rows (sim time {ts.isoformat()}). "
                    f"Mean lag: {mean_lag_ms:.2f} ms, Max lag: {max_lag_ms:.2f} ms"
                )

        mean_lag_ms = (sum(lags) / len(lags)) * 1000.0 if lags else 0.0
        max_lag_ms = max(lags) * 1000.0 if lags else 0.0
        logger.info(f"Replay completed! Total rows: {total_rows}. Mean lag: {mean_lag_ms:.2f} ms, Max lag: {max_lag_ms:.2f} ms")

        self.publish_status("finished", {
            "rows_replayed": total_rows,
            "mean_lag_ms": round(mean_lag_ms, 2),
            "max_lag_ms": round(max_lag_ms, 2)
        })

        # Wait briefly for broker to flush publishes
        time.sleep(1.0)
        self.mqtt_client.loop_stop()
        self.mqtt_client.disconnect()


def main():
    csv_path = os.getenv("CSV_PATH", "data/energydata_complete.csv")
    sensors_yaml = os.getenv("SENSORS_YAML", "sensors.yaml")
    if not os.path.exists(sensors_yaml):
        # Fallback if run from project root
        sensors_yaml = "replay/sensors.yaml"

    start_str = os.getenv("REPLAY_START", "2016-04-01 00:00:00")
    end_str = os.getenv("REPLAY_END", "2016-05-27 18:00:00")
    speed_str = os.getenv("REPLAY_SPEED", "600")
    mqtt_host = os.getenv("MQTT_HOST", "mosquitto")
    mqtt_port = int(os.getenv("MQTT_PORT", "1883"))

    start_ts = parse_timestamp(start_str) if start_str else None
    end_ts = parse_timestamp(end_str) if end_str else None
    speed = float(speed_str)

    service = ReplayService(
        csv_path=csv_path,
        sensors_yaml_path=sensors_yaml,
        mqtt_host=mqtt_host,
        mqtt_port=mqtt_port,
        start_ts=start_ts,
        end_ts=end_ts,
        speed=speed,
    )
    service.run()


if __name__ == "__main__":
    main()

