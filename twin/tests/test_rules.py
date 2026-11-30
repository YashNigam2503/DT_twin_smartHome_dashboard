from datetime import datetime, timedelta
import pytest
import yaml

from app.rules.engine import (
    EventDetector,
    evaluate_comfort_state,
    evaluate_house_energy_state,
    evaluate_humidity_state,
    evaluate_mould_risk,
    evaluate_sensor_health,
    evaluate_ventilate_advice,
)


@pytest.fixture
def thresholds():
    with open("twin/app/rules/thresholds.yaml", "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def test_comfort_rule_with_hysteresis(thresholds):
    # Base: low=18, high=24, hyst=0.5
    # Initial state cold (< 18)
    assert evaluate_comfort_state(17.0, "unknown", thresholds) == "cold"

    # From cold: 18.2 is below 18 + 0.5 = 18.5 -> remains cold
    assert evaluate_comfort_state(18.2, "cold", thresholds) == "cold"
    # Reaching 18.5 -> flips to comfortable
    assert evaluate_comfort_state(18.5, "cold", thresholds) == "comfortable"

    # From comfortable: dropping to 17.6 is above 18 - 0.5 = 17.5 -> remains comfortable
    assert evaluate_comfort_state(17.6, "comfortable", thresholds) == "comfortable"
    # Dropping to 17.4 (< 17.5) -> flips to cold
    assert evaluate_comfort_state(17.4, "comfortable", thresholds) == "cold"

    # From comfortable: reaching 24.3 is below 24 + 0.5 = 24.5 -> remains comfortable
    assert evaluate_comfort_state(24.3, "comfortable", thresholds) == "comfortable"
    # Reaching 24.6 (> 24.5) -> flips to warm
    assert evaluate_comfort_state(24.6, "comfortable", thresholds) == "warm"

    # From warm: dropping to 23.8 (> 23.5) -> remains warm
    assert evaluate_comfort_state(23.8, "warm", thresholds) == "warm"
    # Dropping to 23.4 (<= 23.5) -> flips to comfortable
    assert evaluate_comfort_state(23.4, "warm", thresholds) == "comfortable"


def test_humidity_rule_with_hysteresis(thresholds):
    # Base: dry < 30, normal 30..70, humid > 70. hyst=3.0
    # From unknown
    assert evaluate_humidity_state(25.0, "unknown", thresholds) == "dry"
    assert evaluate_humidity_state(50.0, "unknown", thresholds) == "normal"
    assert evaluate_humidity_state(75.0, "unknown", thresholds) == "humid"

    # From normal: 72% (< 70 + 3 = 73%) remains normal
    assert evaluate_humidity_state(72.0, "normal", thresholds) == "normal"
    # 73.5% (> 73%) flips to humid
    assert evaluate_humidity_state(73.5, "normal", thresholds) == "humid"

    # From humid: 68% (> 70 - 3 = 67%) remains humid
    assert evaluate_humidity_state(68.0, "humid", thresholds) == "humid"
    # 66% (<= 67%) flips to normal
    assert evaluate_humidity_state(66.0, "humid", thresholds) == "normal"

    # From normal: 28% (>= 30 - 3 = 27%) remains normal
    assert evaluate_humidity_state(28.0, "normal", thresholds) == "normal"
    # 26% (< 27%) flips to dry
    assert evaluate_humidity_state(26.0, "normal", thresholds) == "dry"

    # From dry: 32% (< 30 + 3 = 33%) remains dry
    assert evaluate_humidity_state(32.0, "dry", thresholds) == "dry"
    # 33.5% (>= 33%) flips to normal
    assert evaluate_humidity_state(33.5, "dry", thresholds) == "normal"


def test_ventilate_advice(thresholds):
    t0 = datetime(2016, 4, 1, 10, 0, 0)
    # 6 readings of 75% over 60 minutes
    readings = [(t0 + timedelta(minutes=10 * i), 75.0) for i in range(6)]
    now = t0 + timedelta(minutes=50)

    # 6 consecutive readings above 70% -> advice on
    assert evaluate_ventilate_advice(readings, now, thresholds) is True

    # If one reading in the window drops below 70% -> advice off
    readings_interrupted = list(readings)
    readings_interrupted[3] = (readings[3][0], 65.0)
    assert evaluate_ventilate_advice(readings_interrupted, now, thresholds) is False


def test_mould_risk_and_shower_mute(thresholds):
    t0 = datetime(2016, 4, 1, 0, 0, 0)
    # 24 hours of readings (144 readings)
    # Normal humidity is 55%
    readings_24h = [(t0 + timedelta(minutes=10 * i), 55.0) for i in range(144)]
    now = t0 + timedelta(minutes=1430)

    # Base: 0% above 70% -> no mould risk
    assert evaluate_mould_risk(readings_24h, now, [], thresholds) is False

    # Simulate a single shower: 1 hour at 85% (6 readings)
    shower_readings = list(readings_24h)
    for i in range(50, 56):
        shower_readings[i] = (shower_readings[i][0], 85.0)

    # 6 / 144 = 4.1% of the day, which is below the 10% threshold anyway
    assert evaluate_mould_risk(shower_readings, now, [], thresholds) is False

    # Simulate elevated humidity for 20 readings (20/144 = 13.8% > 10%)
    high_rh_readings = list(readings_24h)
    for i in range(40, 60):
        high_rh_readings[i] = (high_rh_readings[i][0], 75.0)

    # Without shower mute, this triggers mould risk
    assert evaluate_mould_risk(high_rh_readings, now, [], thresholds) is True

    # If those readings are covered by a shower mute window, they must NOT count towards mould risk
    shower_start = t0 + timedelta(minutes=10 * 40)
    shower_end_with_mute = t0 + timedelta(minutes=10 * 60)
    mute_windows = [(shower_start, shower_end_with_mute)]

    # With shower mute active, mould risk should be False
    assert evaluate_mould_risk(high_rh_readings, now, mute_windows, thresholds) is False


def test_shower_event_detection_and_end(thresholds):
    detector = EventDetector(thresholds)
    t0 = datetime(2016, 4, 1, 19, 0, 0)

    # Bathroom baseline: 55%
    buf = [(t0, 55.0)]
    updates = detector.update_humidity("bathroom", t0, 55.0, buf)
    assert len(updates) == 0
    assert detector.active_shower is None

    # 10 min later: humidity spikes to 70% (+15 points in 10 mins)
    t1 = t0 + timedelta(minutes=10)
    buf.append((t1, 70.0))
    updates = detector.update_humidity("bathroom", t1, 70.0, buf)
    assert len(updates) == 1
    assert updates[0]["action"] == "start"
    assert updates[0]["event_type"] == "shower"
    assert detector.active_shower is not None
    assert detector.active_shower["pre_level"] == 55.0

    # 20 min later: humidity begins to drop to 65% (still > 55 + 5 = 60)
    t2 = t1 + timedelta(minutes=10)
    buf.append((t2, 65.0))
    updates = detector.update_humidity("bathroom", t2, 65.0, buf)
    assert len(updates) == 0
    assert detector.active_shower is not None

    # 30 min later: humidity drops to 59% (<= 55 + 5 = 60%) -> shower ends!
    t3 = t2 + timedelta(minutes=10)
    buf.append((t3, 59.0))
    updates = detector.update_humidity("bathroom", t3, 59.0, buf)
    assert len(updates) == 1
    assert updates[0]["action"] == "end"
    assert updates[0]["event_type"] == "shower"
    assert detector.active_shower is None
    # Shower mute window recorded with 60 min extra
    assert len(detector.shower_mute_windows) == 1
    start_m, end_m = detector.shower_mute_windows[0]
    assert end_m == t3 + timedelta(minutes=60)


def test_cooking_event_detection_and_end(thresholds):
    detector = EventDetector(thresholds)
    t0 = datetime(2016, 4, 1, 18, 0, 0)

    # Kitchen baseline: 45%
    buf = [(t0, 45.0)]
    detector.update_humidity("kitchen", t0, 45.0, buf)

    # Spike: +7 points in 10 mins
    t1 = t0 + timedelta(minutes=10)
    buf.append((t1, 52.0))
    updates = detector.update_humidity("kitchen", t1, 52.0, buf)
    assert len(updates) == 1
    assert updates[0]["action"] == "start"
    assert updates[0]["event_type"] == "cooking"

    # Drops back to 49% (within 45 + 5 = 50%) -> ends
    t2 = t1 + timedelta(minutes=10)
    buf.append((t2, 49.0))
    updates = detector.update_humidity("kitchen", t2, 49.0, buf)
    assert len(updates) == 1
    assert updates[0]["action"] == "end"


def test_house_energy_state(thresholds):
    p75_dict = {
        3: 50.0,   # night hour
        12: 120.0, # noon
        20: 200.0  # evening
    }

    # Night time (03:00) with low appliances (40 <= 50) -> night
    ts_night = datetime(2016, 4, 1, 3, 0, 0)
    assert evaluate_house_energy_state(40.0, ts_night, p75_dict, thresholds) == "night"

    # Night time (03:00) with high appliances (90 > 50) -> active
    assert evaluate_house_energy_state(90.0, ts_night, p75_dict, thresholds) == "active"

    # Daytime (12:00) with appliances 80 (< 120) -> quiet
    ts_day = datetime(2016, 4, 1, 12, 0, 0)
    assert evaluate_house_energy_state(80.0, ts_day, p75_dict, thresholds) == "quiet"

    # Daytime (12:00) with appliances 250 (> 120) -> active
    assert evaluate_house_energy_state(250.0, ts_day, p75_dict, thresholds) == "active"


def test_sensor_health_checks(thresholds):
    twin_ts = datetime(2016, 4, 1, 12, 30, 0)

    # 10 min cadence sensor: last read 15 min ago (< 20 min) -> ok
    ts_recent = twin_ts - timedelta(minutes=15)
    assert evaluate_sensor_health("kitchen/temperature", 20.5, ts_recent, twin_ts, 10, thresholds) == "ok"

    # Last read 25 min ago (> 20 min) -> stale
    ts_stale = twin_ts - timedelta(minutes=25)
    assert evaluate_sensor_health("kitchen/temperature", 20.5, ts_stale, twin_ts, 10, thresholds) == "stale"

    # Outside humidity pinned at 1.0 or 99.9 -> suspect
    assert evaluate_sensor_health("outside_north/humidity", 1.0, ts_recent, twin_ts, 10, thresholds) == "suspect"
    assert evaluate_sensor_health("outside_north/humidity", 99.9, ts_recent, twin_ts, 10, thresholds) == "suspect"
    assert evaluate_sensor_health("outside_north/humidity", 75.0, ts_recent, twin_ts, 10, thresholds) == "ok"

