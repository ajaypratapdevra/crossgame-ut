import numpy as np
import pytest

from crossgame_ut.core.rates import (
    round_trip_multiplier,
    spread_prices,
    step_rate,
    target_rate,
    worst_case_drift,
)


def test_target_rate_falls_when_game_inflates_and_rises_when_it_deflates():
    assert target_rate(1.0, 2.0) == pytest.approx(0.5)
    assert target_rate(1.0, 0.5) == pytest.approx(2.0)
    assert target_rate(1.0, 1.0) == pytest.approx(1.0)


def test_target_rate_is_clipped():
    assert target_rate(1.0, 100.0) == pytest.approx(0.25)
    assert target_rate(1.0, 0.0) == pytest.approx(4.0)       # zero supply must not blow up


def test_step_rate_never_moves_more_than_slew():
    cur = 1.0
    for _ in range(50):
        new = float(step_rate(cur, 4.0, ema=1.0, slew=0.01))
        assert abs(new / cur - 1) <= 0.01 + 1e-12
        cur = new


def test_step_rate_converges_to_target():
    cur = 1.0
    for _ in range(2000):
        cur = float(step_rate(cur, 1.5, ema=0.2, slew=0.01))
    assert cur == pytest.approx(1.5, rel=1e-3)


def test_functions_are_vectorised():
    out = target_rate(np.array([1.0, 2.0]), np.array([2.0, 0.5]))
    assert out == pytest.approx([0.5, 4.0])


def test_spread_is_symmetric_and_round_trip_loses_money():
    bid, ask = spread_prices(10.0, 0.05)
    assert bid == pytest.approx(9.75) and ask == pytest.approx(10.25)
    assert round_trip_multiplier(0.05) < 1.0
    assert round_trip_multiplier(0.0) == 1.0


def test_design_rule_fee_must_exceed_drift_within_cooldown():
    # the shipped defaults satisfy the rule
    assert 0.05 >= worst_case_drift(0.01, 3)
    # a 5% slew with the same cooldown would not
    assert 0.05 < worst_case_drift(0.05, 3)
