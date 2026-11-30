from datetime import datetime, timedelta
import random
import numpy as np
import pandas as pd
import pytest

from app.ml.pipeline import (
    FEATURE_NAMES,
    MLModelManager,
    build_live_features_from_buffers,
    extract_features_from_dataframe,
)
from app.ml.drift import DriftMonitor


def test_no_leakage_in_training():
    csv_path = "data/energydata_complete.csv"
    replay_start = datetime(2016, 4, 1, 0, 0, 0)

    df = pd.read_csv(csv_path)
    df["date"] = pd.to_datetime(df["date"])

    # Initial training slice
    archive_df = df[df["date"] < replay_start].copy()
    assert (archive_df["date"] < replay_start).all(), "Leakage detected: Archive data contains dates >= replay_start"

    clean_df, X, y = extract_features_from_dataframe(archive_df)
    assert (clean_df["date"] < replay_start).all(), "Leakage detected: Feature dataframe contains dates >= replay_start"

    # Retraining test with twin_time
    twin_time = datetime(2016, 4, 15, 12, 0, 0)
    # Simulate MQTT records up to twin_time
    mqtt_records = df[(df["date"] >= replay_start) & (df["date"] <= twin_time)].to_dict(orient="records")

    retrain_df = pd.DataFrame(mqtt_records)
    retrain_df["date"] = pd.to_datetime(retrain_df["date"])
    assert (retrain_df["date"] <= twin_time).all(), "Leakage detected: Retrain data contains dates > twin_time"


def test_feature_parity_offline_vs_live():
    """Verify that features computed offline from the full DataFrame match
    features computed live from rolling buffers for 100 random timestamps.
    """
    csv_path = "data/energydata_complete.csv"
    df = pd.read_csv(csv_path)
    df["date"] = pd.to_datetime(df["date"])

    # Compute offline features
    clean_df, X_offline, y_offline = extract_features_from_dataframe(df)

    # Sample 100 random row indices from clean_df
    random.seed(42)
    sample_indices = random.sample(range(len(clean_df)), 100)

    for idx in sample_indices:
        row = clean_df.iloc[idx]
        ts = row["date"].to_pydatetime()

        # Build simulated live buffer up to timestamp ts
        # Look back 25 hours
        cutoff_25h = ts - timedelta(hours=25)
        hist_df = df[(df["date"] >= cutoff_25h) & (df["date"] <= ts)].sort_values("date")

        appliances_history = [
            (r["date"].to_pydatetime(), float(r["Appliances"]))
            for _, r in hist_df.iterrows()
        ]

        curr_row = hist_df[hist_df["date"] == ts].iloc[0]
        current_readings = {
            "energy/appliances": float(curr_row["Appliances"]),
            "energy/lights": float(curr_row["lights"]),
            "outside_north/temperature": float(curr_row["T6"]),
            "living_room/temperature": float(curr_row["T2"]),
            "kitchen/humidity": float(curr_row["RH_1"]),
            "bathroom/humidity": float(curr_row["RH_5"]),
        }

        live_features = build_live_features_from_buffers(ts, current_readings, appliances_history)
        assert live_features is not None, f"Live features could not be built at {ts}"

        # Compare every feature
        for feat in FEATURE_NAMES:
            offline_val = float(row[feat])
            live_val = float(live_features[feat])
            assert pytest.approx(live_val, rel=1e-4, abs=1e-4) == offline_val, (
                f"Feature mismatch at {ts} for '{feat}': offline={offline_val}, live={live_val}"
            )


def test_drift_monitor_transitions():
    monitor = DriftMonitor(
        retrain_mode="drift",
        thresholds={
            "drift_monitor": {
                "watch_ratio": 1.25,
                "drift_ratio": 1.50,
                "drift_duration_hours": 24,
                "cooldown_days": 3
            }
        }
    )
    t0 = datetime(2016, 4, 1, 0, 0, 0)
    monitor.initialize_schedule(t0)
    val_mae = 30.0

    # Normal error (25.0): ratio = 25/30 = 0.83 -> ok
    should_retrain = monitor.record_live_error(t0, 25.0, val_mae)
    assert monitor.drift_state == "ok"
    assert should_retrain is False

    # Elevated errors: feed multiple 42.0 errors so rolling mean becomes 42.0
    # ratio = 42/30 = 1.40 (between 1.25 and 1.50) -> watch
    for i in range(1, 5):
        t_step = t0 + timedelta(hours=i)
        monitor.record_live_error(t_step, 42.0, val_mae)
    assert monitor.drift_state == "watch"

    # High errors (50.0): ratio = 50/30 = 1.66 >= 1.5
    # First time above 1.5 -> still watch until 24h pass
    t_high1 = t0 + timedelta(hours=10)
    for i in range(5, 10):
        monitor.record_live_error(t0 + timedelta(hours=i), 50.0, val_mae)
    assert monitor.drift_state == "watch"

    # Sustained high errors for > 24 hours from initial trigger
    t_drift = t0 + timedelta(hours=36)
    for i in range(10, 36):
        monitor.record_live_error(t0 + timedelta(hours=i), 50.0, val_mae)
    assert monitor.drift_state == "drift"

    # Cooldown check: 4 days from t0 (> 3 days cooldown)
    t_cooldown = t0 + timedelta(days=4)
    should_retrain = monitor.record_live_error(t_cooldown, 50.0, val_mae)
    assert should_retrain is True


def test_weekly_retraining_trigger():
    monitor = DriftMonitor(
        retrain_mode="weekly",
        thresholds={"drift_monitor": {"weekly_retrain_days": 7}}
    )
    t0 = datetime(2016, 4, 1, 0, 0, 0)
    monitor.initialize_schedule(t0)

    # 5 days later -> no retrain
    t1 = t0 + timedelta(days=5)
    assert monitor.check_retrain_needed(t1) is False

    # 7.1 days later -> retrain triggered!
    t2 = t0 + timedelta(days=7, hours=3)
    assert monitor.check_retrain_needed(t2) is True

    # Immediate next tick -> retrain False
    t3 = t2 + timedelta(minutes=10)
    assert monitor.check_retrain_needed(t3) is False
