from datetime import datetime
import json
import logging
import threading
import time
from typing import Any, Dict, Optional
import paho.mqtt.client as mqtt

from app.model.state import TwinState

logger = logging.getLogger("mqtt_client")


class TwinMQTTClient:
    def __init__(
        self,
        twin_state: TwinState,
        mqtt_host: str = "mosquitto",
        mqtt_port: int = 1883
    ):
        self.twin_state = twin_state
        self.mqtt_host = mqtt_host
        self.mqtt_port = mqtt_port

        self.client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id="twin_service"
        )
        self.client.on_connect = self.on_connect
        self.client.on_message = self.on_message

        self.current_tick_ts: Optional[datetime] = None
        self.tick_lock = threading.Lock()

        # Connect broadcaster hook to publish twin state back to MQTT topic
        self.twin_state.on_state_tick = self.broadcast_state_snapshot

    def on_connect(self, client, userdata, flags, rc, properties=None):
        logger.info(f"Connected to MQTT broker with result code {rc}")
        # Subscribe to all sensor topics and replay status
        client.subscribe("home/sensors/#", qos=1)
        client.subscribe("home/replay/status", qos=1)
        logger.info("Subscribed to 'home/sensors/#' and 'home/replay/status'")

    def on_message(self, client, userdata, msg):
        try:
            topic = msg.topic
            payload_str = msg.payload.decode("utf-8")
            data = json.loads(payload_str)

            if topic == "home/replay/status":
                self._handle_replay_status(data)
            elif topic.startswith("home/sensors/"):
                self._handle_sensor_reading(data)
        except Exception as e:
            logger.error(f"Error handling message on {msg.topic}: {e}", exc_info=True)

    def _handle_replay_status(self, data: Dict[str, Any]):
        state = data.get("state", "running")
        speed = float(data.get("speed", 600.0))
        self.twin_state.replay_status = state
        self.twin_state.replay_speed = speed
        logger.info(f"Replay status update: state={state}, speed={speed}x")

    def _handle_sensor_reading(self, data: Dict[str, Any]):
        sensor_id = data["sensor_id"]
        ts_str = data["ts"]
        ts_dt = datetime.fromisoformat(ts_str) if "T" in ts_str else datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S")
        val = float(data["value"])
        unit = data.get("unit", "")

        with self.tick_lock:
            # Check if we have moved to a new tick
            if self.current_tick_ts is None:
                self.current_tick_ts = ts_dt
            elif ts_dt > self.current_tick_ts:
                # Complete previous tick
                self.twin_state.on_tick_completed(self.current_tick_ts)
                self.current_tick_ts = ts_dt

            # Process reading in twin state
            self.twin_state.process_reading(sensor_id, ts_dt, val, unit, mute_events=False)

    def broadcast_state_snapshot(self, state_dict: Dict[str, Any]):
        """Publishes the retained twin state snapshot to MQTT topic 'home/twin/state'."""
        try:
            payload = json.dumps(state_dict)
            self.client.publish("home/twin/state", payload=payload, qos=1, retain=True)
        except Exception as e:
            logger.warning(f"Failed to publish home/twin/state: {e}")

    def start(self, max_retries: int = 30, retry_delay: float = 2.0):
        for attempt in range(1, max_retries + 1):
            try:
                logger.info(f"Connecting Twin MQTT client to {self.mqtt_host}:{self.mqtt_port} (attempt {attempt}/{max_retries})...")
                self.client.connect(self.mqtt_host, self.mqtt_port, keepalive=60)
                self.client.loop_start()
                logger.info("Twin MQTT client loop started.")
                return
            except Exception as e:
                logger.warning(f"Failed to connect to MQTT broker: {e}. Retrying in {retry_delay}s...")
                time.sleep(retry_delay)
        logger.error(f"Failed to connect Twin MQTT client after {max_retries} attempts.")

    def stop(self):
        self.client.loop_stop()
        self.client.disconnect()

