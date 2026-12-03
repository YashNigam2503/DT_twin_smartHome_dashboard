from datetime import datetime, timedelta
import pytest
import yaml

from app.api import create_router
from app.ml.drift import DriftMonitor
from app.ml.pipeline import MLModelManager
from app.model.state import TwinState
from app.store import SQLiteStore


@pytest.fixture
def test_setup(tmp_path):
    db_file = tmp_path / "test_twin.db"
    store = SQLiteStore(str(db_file))

    with open("twin/app/rules/thresholds.yaml", "r", encoding="utf-8") as f:
        thresholds = yaml.safe_load(f)

    with open("twin/app/model/layout.yaml", "r", encoding="utf-8") as f:
        layout = yaml.safe_load(f)

    ml_manager = MLModelManager()
    drift_monitor = DriftMonitor(retrain_mode="weekly", thresholds=thresholds)

    twin_state = TwinState(
        thresholds=thresholds,
        layout=layout,
        store=store,
        ml_manager=ml_manager,
        drift_monitor=drift_monitor
    )

    return twin_state, store


def test_initial_state_and_rest_functions(test_setup):
    twin_state, store = test_setup

    t0 = datetime(2016, 4, 1, 10, 0, 0)
    # Process readings for kitchen and bathroom
    twin_state.process_reading("kitchen/temperature", t0, 20.5, "°C")
    twin_state.process_reading("kitchen/humidity", t0, 48.0, "%")
    twin_state.process_reading("bathroom/humidity", t0, 65.0, "%")
    twin_state.process_reading("energy/appliances", t0, 95.0, "Wh")
    twin_state.process_reading("energy/lights", t0, 20.0, "Wh")
    twin_state.on_tick_completed(t0)

    # Test state dictionary (served by GET /state)
    state = twin_state.get_full_state_dict()
    assert state["twin_time"] == t0.isoformat()
    assert "kitchen" in state["rooms"]
    assert state["rooms"]["kitchen"]["temperature"] == 20.5
    assert state["rooms"]["kitchen"]["comfort_state"] == "comfortable"
    assert state["rooms"]["kitchen"]["humidity_state"] == "normal"
    assert state["house"]["appliances_power_wh"] == 95.0

    # Test room details (served by GET /rooms/kitchen)
    room = twin_state.rooms["kitchen"]
    assert room.id == "kitchen"
    assert len(twin_state.buffers_24h["kitchen/temperature"]) == 1

    # Test SQLite history (served by GET /history/kitchen/temperature)
    history = store.get_history("kitchen/temperature")
    assert len(history) == 1
    assert history[0]["value"] == 20.5

    # Test transitions
    assert len(twin_state.transitions) > 0


def test_stale_sensor_detected_each_tick_and_recovers(test_setup):
    twin_state, store = test_setup
    missing = "kitchen/temperature"
    never_read = "laundry/temperature"
    weather = [sid for sid, s in twin_state.sensors.items() if s.cadence_minutes == 60]
    ten_min = [sid for sid, s in twin_state.sensors.items() if s.cadence_minutes == 10 and sid != never_read]

    def run_tick(ts, skip=()):
        for sid in ten_min:
            if sid not in skip:
                twin_state.process_reading(sid, ts, 50.0, "")
        if ts.minute == 0:
            for sid in weather:
                twin_state.process_reading(sid, ts, 10.0, "")
        twin_state.on_tick_completed(ts)

    t0 = datetime(2016, 4, 1, 10, 0, 0)
    run_tick(t0)
    assert twin_state.sensors[missing].health == "ok"

    # Missing sensor: still ok at 2 cadences (20 min), stale once it is older than that
    run_tick(t0 + timedelta(minutes=10), skip={missing})
    run_tick(t0 + timedelta(minutes=20), skip={missing})
    assert twin_state.sensors[missing].health == "ok"
    run_tick(t0 + timedelta(minutes=30), skip={missing})
    assert twin_state.sensors[missing].health == "stale"
    assert any(t.entity == f"sensor:{missing}" and t.to_state == "stale" for t in twin_state.transitions)
    assert twin_state.get_full_state_dict()["sensors"][missing]["health"] == "stale"

    # Weather (hourly) stays ok between its readings; the never-read sensor is left alone
    for m in (40, 50):
        run_tick(t0 + timedelta(minutes=m), skip={missing})
        assert all(twin_state.sensors[sid].health == "ok" for sid in weather)
    assert twin_state.sensors[never_read].health == "ok"
    assert twin_state.sensors[never_read].last_ts is None

    # The missing sensor reports again and recovers
    run_tick(t0 + timedelta(minutes=60))
    assert twin_state.sensors[missing].health == "ok"
    assert all(twin_state.sensors[sid].health == "ok" for sid in weather)
    assert any(t.entity == f"sensor:{missing}" and t.from_state == "stale" and t.to_state == "ok" for t in twin_state.transitions)
