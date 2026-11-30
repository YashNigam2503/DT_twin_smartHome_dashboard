import pytest
from datetime import datetime, timedelta
from replay.replay import calculate_target_time, parse_timestamp


def test_calculate_target_time_speed_600():
    t0_monotonic = 1000.0
    t0_sim = datetime(2016, 4, 1, 0, 0, 0)
    speed = 600.0

    # 10 minutes later (600 seconds in simulation)
    t1_sim = t0_sim + timedelta(minutes=10)
    target1 = calculate_target_time(t0_monotonic, t1_sim, t0_sim, speed)
    # Expected target is t0 + 600 / 600 = 1000.0 + 1.0 = 1001.0
    assert pytest.approx(target1, rel=1e-6) == 1001.0

    # 1 hour later (3600 seconds in simulation)
    t2_sim = t0_sim + timedelta(hours=1)
    target2 = calculate_target_time(t0_monotonic, t2_sim, t0_sim, speed)
    # Expected target is 1000.0 + 3600 / 600 = 1006.0
    assert pytest.approx(target2, rel=1e-6) == 1006.0


def test_calculate_target_time_speed_3600():
    t0_monotonic = 500.0
    t0_sim = datetime(2016, 4, 1, 0, 0, 0)
    speed = 3600.0

    # 1 hour later (3600 seconds in simulation)
    t1_sim = t0_sim + timedelta(hours=1)
    target1 = calculate_target_time(t0_monotonic, t1_sim, t0_sim, speed)
    # At speed 3600, 1 hour should take 1 second
    assert pytest.approx(target1, rel=1e-6) == 501.0


def test_timing_does_not_accumulate_drift():
    """Verify that simulating a fake delayed clock does not shift future targets."""
    t0_monotonic = 0.0
    t0_sim = datetime(2016, 4, 1, 0, 0, 0)
    speed = 600.0

    # Even if previous tick experienced lag, next target depends only on (T - T0)
    t_row_50 = t0_sim + timedelta(minutes=10 * 50)
    target_50 = calculate_target_time(t0_monotonic, t_row_50, t0_sim, speed)
    expected_target_50 = 0.0 + (50 * 600) / 600.0  # 50.0 seconds
    assert pytest.approx(target_50, rel=1e-6) == 50.0


def test_parse_timestamp():
    ts1 = parse_timestamp("2016-04-01 12:30:00")
    assert ts1 == datetime(2016, 4, 1, 12, 30, 0)

    ts2 = parse_timestamp('"2016-04-01T12:30:00"')
    assert ts2 == datetime(2016, 4, 1, 12, 30, 0)

