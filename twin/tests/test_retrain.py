"""Retraining follows PLAN (drift monitor and retraining): archive rows before REPLAY_START plus the
readings the twin received over MQTT, every row older than twin time, validation MAE and alert
threshold recomputed. Readings go through TwinState.process_reading exactly as the MQTT client does."""
from datetime import datetime

import pandas as pd
import pytest
import yaml
from sklearn.dummy import DummyRegressor

from app.ml import pipeline
from app.ml.drift import DriftMonitor
from app.ml.pipeline import MLModelManager
from app.model.state import SENSOR_COLUMNS, TwinState
from app.store import SQLiteStore

CSV = "data/energydata_complete.csv"
REPLAY_START = datetime(2016, 4, 1)
TWIN_TIME = datetime(2016, 4, 3)               # retrain fires while this tick is still arriving
SENTINEL_TS = datetime(2016, 4, 2, 12, 0)
SENTINEL_WH = 12345.0                          # not in the CSV: proves training data came over MQTT
FEATURE_SENSORS = ["energy/appliances", "energy/lights", "outside_north/temperature",
                   "living_room/temperature", "kitchen/humidity", "bathroom/humidity"]


class FitRecorder:
    """Fast stand-in for the forest that records how many rows each fit saw."""
    sizes = []

    def __init__(self):
        self.model = DummyRegressor()

    def fit(self, X, y):
        FitRecorder.sizes.append(len(X))
        self.model.fit(X, y)
        return self

    def predict(self, X):
        return self.model.predict(X)


@pytest.fixture
def twin(tmp_path, monkeypatch):
    with open("twin/app/rules/thresholds.yaml", encoding="utf-8") as f:
        thresholds = yaml.safe_load(f)
    with open("twin/app/model/layout.yaml", encoding="utf-8") as f:
        layout = yaml.safe_load(f)
    store = SQLiteStore(str(tmp_path / "twin.db"))
    monkeypatch.setattr(store, "record_reading", lambda *a, **k: None)   # persistence is not under test
    state = TwinState(thresholds=thresholds, layout=layout, store=store,
                      ml_manager=MLModelManager(), drift_monitor=DriftMonitor(thresholds=thresholds))

    captured = {}
    real_extract = pipeline.extract_features_from_dataframe

    def spy(df):
        captured["df"] = df.copy()
        return real_extract(df)

    monkeypatch.setattr(pipeline, "extract_features_from_dataframe", spy)
    monkeypatch.setattr(MLModelManager, "_new_forest", staticmethod(FitRecorder))
    FitRecorder.sizes = []
    return state, captured


def feed(state, rows):
    for _, row in rows.iterrows():
        ts = row["date"].to_pydatetime()
        for sid in FEATURE_SENSORS:
            col = SENSOR_COLUMNS[sid]
            value = SENTINEL_WH if (ts == SENTINEL_TS and col == "Appliances") else float(row[col])
            state.process_reading(sid, ts, value, "")


def test_retrain_uses_archive_plus_received_rows_only(twin):
    state, captured = twin
    state.replay_start = REPLAY_START
    df = pd.read_csv(CSV, parse_dates=["date"])

    state.bootstrap_initial_state(CSV, REPLAY_START)
    assert state.received_rows == {}, "muted warm-up rows must not count as received over MQTT"

    feed(state, df[(df.date >= REPLAY_START) & (df.date < TWIN_TIME)])
    state.process_reading("energy/appliances", TWIN_TIME, 999.0, "")   # the tick still in progress
    state.retrain_model(TWIN_TIME)

    trained = captured["df"]
    received = trained[trained.date >= REPLAY_START]
    archive = trained[trained.date < REPLAY_START]
    assert not trained.date.duplicated().any(), "a timestamp appears twice in the training data"
    assert (trained.date < TWIN_TIME).all(), "a retraining row is not older than twin time"
    assert len(archive) == (df.date < REPLAY_START).sum(), "archive rows before REPLAY_START missing"
    assert len(received) == 288, "expected exactly the 288 ticks received on 1-2 April"
    assert received.loc[received.date == SENTINEL_TS, "Appliances"].item() == SENTINEL_WH, \
        "replayed-period values must come from what MQTT delivered, not from the CSV"

    m = state.ml_manager
    assert m.version == 2
    assert (m.validation_mae, m.residual_p95) != (36.0, 75.0), "validation MAE / alert threshold not recomputed"
    assert m.trained_until == TWIN_TIME.isoformat()
    validate_fit, deployed_fit = FitRecorder.sizes
    assert deployed_fit > validate_fit, "the deployed model must be refit on all rows, last 14 days included"


def test_retrain_skipped_without_replay_start(twin):
    state, captured = twin
    state.retrain_model(TWIN_TIME)
    assert "df" not in captured and state.ml_manager.version == 1
