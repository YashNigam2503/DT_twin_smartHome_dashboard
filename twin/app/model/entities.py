from datetime import datetime
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class SensorEntity(BaseModel):
    id: str
    quantity: str
    unit: str
    cadence_minutes: int = 10
    last_value: Optional[float] = None
    last_ts: Optional[str] = None
    health: str = "ok"  # "ok", "stale", "suspect"


class RoomEntity(BaseModel):
    id: str
    name: str
    floor: str  # "ground" or "upper"
    is_wet_room: bool = False
    temperature: Optional[float] = None
    humidity: Optional[float] = None
    comfort_state: str = "unknown"  # "cold", "comfortable", "warm"
    humidity_state: str = "unknown"  # "dry", "normal", "humid"
    ventilate_advice: bool = False
    mould_risk: bool = False
    active_events: List[str] = Field(default_factory=list)


class OutsideEntity(BaseModel):
    temperature: Optional[float] = None
    humidity: Optional[float] = None
    humidity_suspect: bool = False


class WeatherEntity(BaseModel):
    temperature: Optional[float] = None
    pressure: Optional[float] = None
    humidity: Optional[float] = None
    windspeed: Optional[float] = None
    visibility: Optional[float] = None
    dewpoint: Optional[float] = None
    last_ts: Optional[str] = None


class MLMeta(BaseModel):
    model_version: int = 1
    trained_until: Optional[str] = None
    validation_mae: Optional[float] = None
    rolling_mae: Optional[float] = None
    drift_ratio: Optional[float] = None
    drift_state: str = "ok"  # "ok", "watch", "drift"
    last_retrain: Optional[str] = None
    baseline_last_hour_mae: Optional[float] = None
    baseline_hourly_mean_mae: Optional[float] = None
    residual_p95: Optional[float] = None


class HouseEntity(BaseModel):
    energy_state: str = "unknown"  # "active", "quiet", "night"
    appliances_power_wh: Optional[float] = None
    lights_power_wh: Optional[float] = None
    forecast_next_hour_wh: Optional[float] = None
    active_alerts: List[str] = Field(default_factory=list)
    ml_meta: MLMeta = Field(default_factory=MLMeta)


class Transition(BaseModel):
    entity: str
    attribute: str
    from_state: Optional[str] = None
    to_state: str
    ts: str


class Event(BaseModel):
    id: Optional[int] = None
    event_type: str
    room: Optional[str] = None
    start_ts: str
    end_ts: Optional[str] = None
    details: Dict[str, Any] = Field(default_factory=dict)

