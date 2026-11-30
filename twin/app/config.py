import os
from pathlib import Path
from typing import Any, Dict
import yaml


def find_file(relative_or_abs_path: str, fallback_paths: list[str]) -> Path:
    p = Path(relative_or_abs_path)
    if p.exists():
        return p
    for fb in fallback_paths:
        fbp = Path(fb)
        if fbp.exists():
            return fbp
    return p


class Config:
    def __init__(self):
        # Environment variables
        self.MQTT_HOST = os.getenv("MQTT_HOST", "localhost")
        self.MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
        self.REPLAY_START = os.getenv("REPLAY_START", "2016-04-01 00:00:00")
        self.REPLAY_END = os.getenv("REPLAY_END", "2016-05-27 18:00:00")
        self.REPLAY_SPEED = float(os.getenv("REPLAY_SPEED", "600"))
        self.RETRAIN_MODE = os.getenv("RETRAIN_MODE", "weekly")  # 'drift' or 'weekly'

        # File paths
        csv_env = os.getenv("CSV_PATH", "data/energydata_complete.csv")
        self.CSV_PATH = str(find_file(csv_env, [
            "data/energydata_complete.csv",
            "../data/energydata_complete.csv",
            "/app/data/energydata_complete.csv"
        ]))

        db_env = os.getenv("DB_PATH", "data/twin_history.db")
        self.DB_PATH = str(find_file(db_env, [
            "data/twin_history.db",
            "../data/twin_history.db",
            "/app/data/twin_history.db"
        ]))

        thresh_env = os.getenv("THRESHOLDS_PATH", "twin/app/rules/thresholds.yaml")
        self.THRESHOLDS_PATH = str(find_file(thresh_env, [
            "twin/app/rules/thresholds.yaml",
            "app/rules/thresholds.yaml",
            "/app/app/rules/thresholds.yaml"
        ]))

        layout_env = os.getenv("LAYOUT_PATH", "twin/app/model/layout.yaml")
        self.LAYOUT_PATH = str(find_file(layout_env, [
            "twin/app/model/layout.yaml",
            "app/model/layout.yaml",
            "/app/app/model/layout.yaml"
        ]))

        self.thresholds: Dict[str, Any] = {}
        self.layout: Dict[str, Any] = {}
        self.load_configs()

    def load_configs(self):
        if Path(self.THRESHOLDS_PATH).exists():
            with open(self.THRESHOLDS_PATH, "r", encoding="utf-8") as f:
                self.thresholds = yaml.safe_load(f) or {}

        if Path(self.LAYOUT_PATH).exists():
            with open(self.LAYOUT_PATH, "r", encoding="utf-8") as f:
                self.layout = yaml.safe_load(f) or {}


settings = Config()

