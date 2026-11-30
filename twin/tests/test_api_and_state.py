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
