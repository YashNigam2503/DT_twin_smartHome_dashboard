from datetime import datetime, timedelta
import logging
from typing import Any, Dict, List, Optional, Tuple
import numpy as np

logger = logging.getLogger("ml.drift")


class DriftMonitor:
    def __init__(
        self,
        retrain_mode: str = "weekly",
        thresholds: Optional[Dict[str, Any]] = None
    ):
        self.retrain_mode = retrain_mode
        self.thresholds = thresholds or {}
        cfg = self.thresholds.get("drift_monitor", {})
        self.watch_ratio = cfg.get("watch_ratio", 1.25)
        self.drift_ratio_thresh = cfg.get("drift_ratio", 1.50)
        self.drift_duration_hours = cfg.get("drift_duration_hours", 24)
        self.cooldown_days = cfg.get("cooldown_days", 3)
        self.weekly_retrain_days = cfg.get("weekly_retrain_days", 7)

        self.errors_24h: List[Tuple[datetime, float]] = []
        self.drift_ratio: float = 1.0
        self.rolling_mae: float = 35.0
        self.drift_state: str = "ok"  # "ok", "watch", "drift"
        self.drift_above_thresh_start: Optional[datetime] = None
        self.last_retrain_ts: Optional[datetime] = None

    def initialize_schedule(self, start_ts: datetime):
        if self.last_retrain_ts is None:
            self.last_retrain_ts = start_ts

    def record_live_error(
        self,
        ts: datetime,
        error_val: float,
        validation_mae: float
    ) -> bool:
        """Records a realized prediction absolute error at twin time ts.
        Returns True if retraining should be triggered.
        """
        self.errors_24h.append((ts, abs(error_val)))

        # Prune older than 24 hours
        cutoff = ts - timedelta(hours=24)
        self.errors_24h = [(t, e) for t, e in self.errors_24h if t >= cutoff]

        if self.errors_24h and validation_mae > 0:
            self.rolling_mae = float(np.mean([e for t, e in self.errors_24h]))
            self.drift_ratio = float(self.rolling_mae / validation_mae)
        else:
            self.drift_ratio = 1.0

        # Update drift state machine
        if self.drift_ratio < self.watch_ratio:
            self.drift_state = "ok"
            self.drift_above_thresh_start = None
        elif self.drift_ratio < self.drift_ratio_thresh:
            self.drift_state = "watch"
            self.drift_above_thresh_start = None
        else:  # drift_ratio >= 1.50
            if self.drift_above_thresh_start is None:
                self.drift_above_thresh_start = ts
                self.drift_state = "watch"
            else:
                elapsed_hours = (ts - self.drift_above_thresh_start).total_seconds() / 3600.0
                if elapsed_hours >= self.drift_duration_hours:
                    self.drift_state = "drift"
                else:
                    self.drift_state = "watch"

        return self.check_retrain_needed(ts)

    def check_retrain_needed(self, current_ts: datetime) -> bool:
        if self.last_retrain_ts is None:
            self.last_retrain_ts = current_ts
            return False

        # Weekly mode check
        if self.retrain_mode == "weekly":
            elapsed_days = (current_ts - self.last_retrain_ts).total_seconds() / 86400.0
            if elapsed_days >= self.weekly_retrain_days:
                logger.info(f"Weekly retraining triggered at twin time {current_ts.isoformat()} (elapsed {elapsed_days:.1f} days).")
                self.last_retrain_ts = current_ts
                return True

        # Drift trigger mode check
        if self.drift_state == "drift":
            elapsed_cooldown = (current_ts - self.last_retrain_ts).total_seconds() / 86400.0
            if elapsed_cooldown >= self.cooldown_days:
                logger.info(f"Drift retraining triggered at twin time {current_ts.isoformat()} (drift_ratio={self.drift_ratio:.2f}).")
                self.last_retrain_ts = current_ts
                self.drift_above_thresh_start = None
                self.drift_state = "ok"
                return True

        return False

