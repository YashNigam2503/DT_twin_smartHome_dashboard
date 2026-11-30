from datetime import datetime, timedelta
import logging
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor

logger = logging.getLogger("ml.pipeline")

FEATURE_NAMES = [
    "appliances_current",
    "appliances_mean_1h",
    "appliances_mean_3h",
    "appliances_lag_24h",
    "lights_current",
    "hour_fraction",
    "day_of_week",
    "T6",
    "T2",
    "RH_1",
    "RH_5"
]


def extract_features_from_dataframe(df: pd.DataFrame) -> Tuple[pd.DataFrame, pd.Series]:
    """Offline feature extractor on a DataFrame sorted by date.
    Calculates features at time t using only data up to t, and target y(t) = next 60m mean.
    """
    df = df.copy()
    if not np.issubdtype(df["date"].dtype, np.datetime64):
        df["date"] = pd.to_datetime(df["date"])
    df = df.sort_values("date").reset_index(drop=True)

    # Features
    app = df["Appliances"].astype(float)
    df["appliances_current"] = app
    df["appliances_mean_1h"] = app.rolling(window=6, min_periods=1).mean()
    df["appliances_mean_3h"] = app.rolling(window=18, min_periods=1).mean()
    df["appliances_lag_24h"] = app.shift(144)  # 144 * 10min = 24h
    df["lights_current"] = df["lights"].astype(float)
    df["hour_fraction"] = df["date"].dt.hour + df["date"].dt.minute / 60.0
    df["day_of_week"] = df["date"].dt.day_of_week if hasattr(df["date"].dt, "day_of_week") else df["date"].dt.dayofweek
    df["T6"] = df["T6"].astype(float)
    df["T2"] = df["T2"].astype(float)
    df["RH_1"] = df["RH_1"].astype(float)
    df["RH_5"] = df["RH_5"].astype(float)

    # Target: mean of next 6 readings (t+10m to t+60m)
    # Target at index i is mean(app[i+1 : i+7])
    # Can be computed by rolling(6).mean() shifted backward by 6
    target = app.iloc[::-1].rolling(window=6, min_periods=6).mean().iloc[::-1].shift(-1)
    df["target"] = target

    # Drop rows without lag24 or target (first 144 and last 6 rows)
    valid_mask = df["appliances_lag_24h"].notna() & df["target"].notna()
    clean_df = df[valid_mask].copy()

    X = clean_df[FEATURE_NAMES]
    y = clean_df["target"]
    return clean_df, X, y


def build_live_features_from_buffers(
    ts: datetime,
    current_readings: Dict[str, float],
    appliances_history: List[Tuple[datetime, float]]
) -> Optional[Dict[str, float]]:
    """Builds the 11 features from twin memory buffers at timestamp ts."""
    # Required sensor readings at ts
    app_curr = current_readings.get("energy/appliances")
    lights_curr = current_readings.get("energy/lights", 0.0)
    t6 = current_readings.get("outside_north/temperature")
    t2 = current_readings.get("living_room/temperature")
    rh1 = current_readings.get("kitchen/humidity")
    rh5 = current_readings.get("bathroom/humidity")

    if app_curr is None or t6 is None or t2 is None or rh1 is None or rh5 is None:
        return None

    # Calculate 1h mean and 3h mean from appliances history
    h1_cutoff = ts - timedelta(minutes=50)  # last 6 readings: [ts-50m, ts]
    h3_cutoff = ts - timedelta(minutes=170) # last 18 readings: [ts-170m, ts]
    lag24_target = ts - timedelta(hours=24)

    vals_1h = [val for r_ts, val in appliances_history if h1_cutoff <= r_ts <= ts]
    vals_3h = [val for r_ts, val in appliances_history if h3_cutoff <= r_ts <= ts]

    mean_1h = float(np.mean(vals_1h)) if vals_1h else app_curr
    mean_3h = float(np.mean(vals_3h)) if vals_3h else app_curr

    # Find reading closest to t - 24h within ±20 min tolerance
    lag24_val = None
    min_delta = timedelta(minutes=25)
    for r_ts, val in appliances_history:
        delta = abs(r_ts - lag24_target)
        if delta < min_delta:
            min_delta = delta
            lag24_val = val

    if lag24_val is None:
        # Fall back to mean of 3h if 24h lag not yet buffered
        lag24_val = mean_3h

    hour_fraction = ts.hour + ts.minute / 60.0
    day_of_week = ts.weekday()

    return {
        "appliances_current": float(app_curr),
        "appliances_mean_1h": float(mean_1h),
        "appliances_mean_3h": float(mean_3h),
        "appliances_lag_24h": float(lag24_val),
        "lights_current": float(lights_curr),
        "hour_fraction": float(hour_fraction),
        "day_of_week": int(day_of_week),
        "T6": float(t6),
        "T2": float(t2),
        "RH_1": float(rh1),
        "RH_5": float(rh5)
    }


class MLModelManager:
    def __init__(self):
        self.model: Optional[RandomForestRegressor] = None
        self.version: int = 1
        self.trained_until: Optional[str] = None
        self.validation_mae: float = 36.0
        self.residual_p95: float = 75.0
        self.baseline_last_hour_mae: float = 36.0
        self.baseline_hourly_mean_mae: float = 40.0
        self.hourly_training_means: Dict[int, float] = {}
        self.hourly_p75: Dict[int, float] = {}

    def train_on_archive(self, csv_path: str, replay_start: datetime):
        """Train model on archive rows before REPLAY_START with 14-day validation split."""
        logger.info(f"Loading archive dataset from {csv_path} for initial training (cutoff {replay_start})...")
        df = pd.read_csv(csv_path)
        df["date"] = pd.to_datetime(df["date"])

        # Filter rows before REPLAY_START strictly
        archive_df = df[df["date"] < replay_start].sort_values("date").reset_index(drop=True)
        if len(archive_df) < 500:
            raise ValueError(f"Insufficient archive rows before {replay_start}: {len(archive_df)}")

        # Calculate hourly statistics for House energy state
        archive_df["hour"] = archive_df["date"].dt.hour
        self.hourly_training_means = archive_df.groupby("hour")["Appliances"].mean().to_dict()
        self.hourly_p75 = archive_df.groupby("hour")["Appliances"].quantile(0.75).to_dict()

        # Extract features and targets
        clean_df, X, y = extract_features_from_dataframe(archive_df)

        # The model trained without the last 14 days is the one deployed at start
        self.model, val_start = self._fit_and_validate(clean_df, X, y, self.hourly_training_means)
        self.trained_until = val_start.isoformat()
        logger.info(f"Training complete. {self._metrics_summary()}")

    @staticmethod
    def _new_forest() -> RandomForestRegressor:
        # n_jobs=1: threaded joblib workers race on the global warnings filters and
        # single-row predict gains nothing from parallelism.
        return RandomForestRegressor(n_estimators=200, min_samples_leaf=5, random_state=42, n_jobs=1)

    def _fit_and_validate(
        self, clean_df: pd.DataFrame, X: pd.DataFrame, y: pd.Series, hour_means: Dict[int, float]
    ) -> Tuple[RandomForestRegressor, datetime]:
        """Fits on all but the last 14 days, then sets validation MAE, both baselines and the
        high-usage alert threshold (95th percentile of positive residuals) from those 14 days."""
        val_start = clean_df["date"].max() - timedelta(days=14)
        train_mask = clean_df["date"] < val_start
        val_mask = ~train_mask
        X_train, y_train = X[train_mask], y[train_mask]
        X_val, y_val = X[val_mask], y[val_mask]
        logger.info(f"Training set: {len(X_train)} samples, Validation set: {len(X_val)} samples.")

        rf = self._new_forest()
        rf.fit(X_train, y_train)
        preds_val = rf.predict(X_val)
        self.validation_mae = float(np.mean(np.abs(y_val.values - preds_val)))

        # Baselines on the same validation set: mean of the last hour, training mean for that hour of day
        self.baseline_last_hour_mae = float(np.mean(np.abs(y_val.values - X_val["appliances_mean_1h"].values)))
        hour_mean_preds = clean_df.loc[val_mask, "date"].dt.hour.map(hour_means).fillna(60.0).values
        self.baseline_hourly_mean_mae = float(np.mean(np.abs(y_val.values - hour_mean_preds)))

        residuals = y_val.values - preds_val
        positive_residuals = residuals[residuals > 0]
        if len(positive_residuals) > 0:
            self.residual_p95 = float(np.percentile(positive_residuals, 95))
        else:
            self.residual_p95 = float(np.percentile(residuals, 95))
        return rf, val_start

    def _metrics_summary(self) -> str:
        return (f"Val MAE: {self.validation_mae:.2f} Wh | "
                f"Last-hour Baseline MAE: {self.baseline_last_hour_mae:.2f} Wh | "
                f"Hourly-mean Baseline MAE: {self.baseline_hourly_mean_mae:.2f} Wh | "
                f"Residual P95: {self.residual_p95:.2f} Wh")

    def predict(self, feature_dict: Dict[str, float]) -> float:
        if self.model is None:
            return 60.0
        X_row = pd.DataFrame([feature_dict])[FEATURE_NAMES]
        pred = self.model.predict(X_row)[0]
        return float(pred)

    def retrain(
        self,
        csv_path: str,
        replay_start: datetime,
        mqtt_records: List[Dict[str, Any]],
        twin_time: datetime
    ):
        """Retrains on archive rows before replay_start (the original cutoff) plus the rows the twin
        received over MQTT that are strictly older than twin_time (PLAN: drift monitor and retraining).

        mqtt_records: one dict per received tick, {"date": datetime, <CSV column>: value, ...}.
        Validation MAE, both baselines and the alert threshold are recomputed on the last 14 days;
        the deployed model is then refit on all rows so it also learns from those 14 days.
        """
        logger.info(f"Retraining model at twin time {twin_time.isoformat()} (Version {self.version} -> {self.version + 1})...")
        df = pd.read_csv(csv_path)
        df["date"] = pd.to_datetime(df["date"])
        archive_df = df[df["date"] < replay_start].copy()

        received_df = pd.DataFrame(mqtt_records)
        if not received_df.empty:
            received_df["date"] = pd.to_datetime(received_df["date"])
            # Received rows start at replay_start, so they never overlap the archive. Strictly older than
            # twin_time: the tick in progress is still incomplete, and no row may come from the future.
            received_df = received_df[(received_df["date"] >= replay_start) & (received_df["date"] < twin_time)]
        combined_df = pd.concat([archive_df, received_df], ignore_index=True).sort_values("date").reset_index(drop=True)

        clean_df, X, y = extract_features_from_dataframe(combined_df)
        # A lost MQTT message leaves a gap; drop those rows here rather than earlier, so that
        # time-based windows (rolling means, the 24 h lag) stay aligned.
        complete = X.notna().all(axis=1).values
        clean_df, X, y = clean_df[complete], X[complete], y[complete]
        if len(clean_df) < 500:
            logger.warning("Not enough samples for retraining.")
            return

        hour_means = clean_df.groupby(clean_df["date"].dt.hour)["appliances_current"].mean().to_dict()
        self._fit_and_validate(clean_df, X, y, hour_means)
        rf = self._new_forest()
        rf.fit(X, y)
        self.model = rf
        self.version += 1
        self.trained_until = twin_time.isoformat()
        logger.info(
            f"Retrain finished successfully. New model version: {self.version} | "
            f"archive rows: {len(archive_df)}, received rows: {len(received_df)} | {self._metrics_summary()}"
        )
