from datetime import datetime
import json
from pathlib import Path
import sqlite3
from typing import Any, Dict, List, Optional


class SQLiteStore:
    def __init__(self, db_path: str):
        self.db_path = db_path
        # Ensure parent dir exists
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    def get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def init_db(self):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS readings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sensor_id TEXT NOT NULL,
                ts TEXT NOT NULL,
                value REAL NOT NULL,
                unit TEXT,
                UNIQUE(sensor_id, ts) ON CONFLICT REPLACE
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_readings_sensor_ts ON readings (sensor_id, ts)")

            cursor.execute("""
            CREATE TABLE IF NOT EXISTS transitions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                entity TEXT NOT NULL,
                attribute TEXT NOT NULL,
                from_state TEXT,
                to_state TEXT NOT NULL,
                ts TEXT NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_transitions_entity_ts ON transitions (entity, ts)")

            cursor.execute("""
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_type TEXT NOT NULL,
                room TEXT,
                start_ts TEXT NOT NULL,
                end_ts TEXT,
                details TEXT
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_events_start ON events (start_ts)")

            cursor.execute("""
            CREATE TABLE IF NOT EXISTS predictions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL UNIQUE ON CONFLICT REPLACE,
                predicted REAL NOT NULL,
                actual REAL,
                error REAL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_predictions_ts ON predictions (ts)")
            conn.commit()

    def record_reading(self, sensor_id: str, ts: str, value: float, unit: str):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO readings (sensor_id, ts, value, unit) VALUES (?, ?, ?, ?)",
                (sensor_id, ts, value, unit)
            )
            conn.commit()

    def record_readings_batch(self, readings: List[Dict[str, Any]]):
        if not readings:
            return
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.executemany(
                "INSERT INTO readings (sensor_id, ts, value, unit) VALUES (:sensor_id, :ts, :value, :unit)",
                readings
            )
            conn.commit()

    def record_transition(self, entity: str, attribute: str, from_state: Optional[str], to_state: str, ts: str):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO transitions (entity, attribute, from_state, to_state, ts) VALUES (?, ?, ?, ?, ?)",
                (entity, attribute, from_state, to_state, ts)
            )
            conn.commit()

    def record_event_start(self, event_type: str, room: Optional[str], start_ts: str, details: Optional[Dict[str, Any]] = None) -> int:
        details_str = json.dumps(details) if details else "{}"
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO events (event_type, room, start_ts, details) VALUES (?, ?, ?, ?)",
                (event_type, room, start_ts, details_str)
            )
            event_id = cursor.lastrowid
            conn.commit()
            return event_id

    def record_event_end(self, event_id: int, end_ts: str, end_details: Optional[Dict[str, Any]] = None):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            if end_details:
                row = cursor.execute("SELECT details FROM events WHERE id = ?", (event_id,)).fetchone()
                details = json.loads(row[0]) if row and row[0] else {}
                details.update(end_details)
                cursor.execute(
                    "UPDATE events SET end_ts = ?, details = ? WHERE id = ?",
                    (end_ts, json.dumps(details), event_id)
                )
            else:
                cursor.execute("UPDATE events SET end_ts = ? WHERE id = ?", (end_ts, event_id))
            conn.commit()

    def record_prediction(self, ts: str, predicted: float):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO predictions (ts, predicted) VALUES (?, ?)",
                (ts, predicted)
            )
            conn.commit()

    def update_prediction_actual(self, ts: str, actual: float, error: float):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE predictions SET actual = ?, error = ? WHERE ts = ?",
                (actual, error, ts)
            )
            conn.commit()

    def get_history(self, sensor_id: str, from_ts: Optional[str] = None, to_ts: Optional[str] = None, limit: int = 1000) -> List[Dict[str, Any]]:
        query = "SELECT sensor_id, ts, value, unit FROM readings WHERE sensor_id = ?"
        params: List[Any] = [sensor_id]
        if from_ts:
            query += " AND ts >= ?"
            params.append(from_ts)
        if to_ts:
            query += " AND ts <= ?"
            params.append(to_ts)
        query += " ORDER BY ts ASC LIMIT ?"
        params.append(limit)

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, params)
            return [dict(row) for row in cursor.fetchall()]

    def get_events(self, since: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
        query = "SELECT id, event_type, room, start_ts, end_ts, details FROM events"
        params: List[Any] = []
        if since:
            query += " WHERE start_ts >= ?"
            params.append(since)
        query += " ORDER BY start_ts DESC LIMIT ?"
        params.append(limit)

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, params)
            results = []
            for row in cursor.fetchall():
                d = dict(row)
                if d.get("details"):
                    try:
                        d["details"] = json.loads(d["details"])
                    except Exception:
                        pass
                results.append(d)
            return results

    def clear(self):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM readings")
            cursor.execute("DELETE FROM transitions")
            cursor.execute("DELETE FROM events")
            cursor.execute("DELETE FROM predictions")
            conn.commit()

