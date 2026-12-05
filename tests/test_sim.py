"""Simulator regression tests. Assertions are qualitative bands, not exact numbers, so they survive
numpy version changes while still catching a broken model."""

import pandas as pd
import pytest

from crossgame_ut.sim import CONTROLLED, NAIVE, Cfg, simulate, summarize
from crossgame_ut.sim.experiments import run_many


def test_simulation_is_deterministic_for_a_seed():
    a = simulate(Cfg(days=40, n_real=500, **CONTROLLED, bot_frac=0.05, seed=7))
    b = simulate(Cfg(days=40, n_real=500, **CONTROLLED, bot_frac=0.05, seed=7))
    pd.testing.assert_frame_equal(a, b)


def test_different_seeds_differ():
    a = simulate(Cfg(days=40, n_real=500, seed=1))
    b = simulate(Cfg(days=40, n_real=500, seed=2))
    assert not a.equals(b)


@pytest.mark.parametrize("params", [{}, NAIVE, CONTROLLED])
def test_no_negative_balances_ever(params):
    df = simulate(Cfg(days=60, n_real=800, bot_frac=0.05, **params))
    assert df.violation.sum() == 0


def test_isolated_baseline_has_no_conversion_activity():
    s = summarize(simulate(Cfg(days=60, n_real=800)))
    assert s["real_conversion_Rs/day"] == 0
    assert s["bot_extracted_Rs/day"] == 0


def test_controls_cut_bot_extraction_by_an_order_of_magnitude():
    naive = summarize(run_many(Cfg(days=90, n_real=1500, bot_frac=0.05, **NAIVE), seeds=(0, 1)))
    ctrl = summarize(run_many(Cfg(days=90, n_real=1500, bot_frac=0.05, **CONTROLLED), seeds=(0, 1)))
    assert naive["bot_extracted_Rs/day"] > 10 * ctrl["bot_extracted_Rs/day"]


def test_cooldown_is_the_most_important_control():
    common = dict(days=90, n_real=1500, bot_frac=0.05)
    full = summarize(run_many(Cfg(**CONTROLLED, **common), (0, 1)))
    no_cd = summarize(run_many(Cfg(**{**CONTROLLED, "cooldown": 0}, **common), (0, 1)))
    assert no_cd["bot_extracted_Rs/day"] > 2 * full["bot_extracted_Rs/day"]


def test_real_players_are_still_served_under_controls():
    s = summarize(run_many(Cfg(days=90, n_real=1500, bot_frac=0.05, **CONTROLLED), seeds=(0, 1)))
    assert s["real_buy_fill_%"] > 95


def test_dynamic_rate_stays_within_slew_limit():
    df = simulate(Cfg(days=120, n_real=800, **CONTROLLED))
    for col in ("rate_A", "rate_B"):
        step = df[col].pct_change().abs().dropna()
        assert step.max() <= CONTROLLED.get("slew", 0.01) + 1e-9


def test_rate_falls_in_the_inflating_game():
    df = simulate(Cfg(days=180, n_real=1500, **CONTROLLED))
    assert df.rate_A.iloc[-1] < 1.0


def test_expiry_off_by_default_changes_nothing():
    a = simulate(Cfg(days=40, n_real=500, **CONTROLLED, seed=3))
    b = simulate(Cfg(days=40, n_real=500, **CONTROLLED, expiry=None, seed=3))
    pd.testing.assert_frame_equal(a, b)
    assert a.ut_expired_real.sum() == 0


def test_age_based_expiry_cuts_the_ut_pile_and_never_goes_negative():
    base = dict(days=120, n_real=1500, bot_frac=0.05, **CONTROLLED)
    no = simulate(Cfg(**base, seed=0))
    ex = simulate(Cfg(**base, expiry=30, seed=0))
    assert ex.ut_float.iloc[-1] < 0.7 * no.ut_float.iloc[-1]
    assert ex.ut_expired_real.sum() > 0
    assert ex.violation.sum() == 0


def test_pile_up_is_driven_by_selling_with_nothing_to_buy():
    base = dict(days=120, n_real=1500, **CONTROLLED)
    chatty = simulate(Cfg(**base, p_sell_idle=0.3, seed=0))
    needy = simulate(Cfg(**base, p_sell_idle=0.0, seed=0))
    assert needy.ut_float.iloc[-1] < 0.3 * chatty.ut_float.iloc[-1]


def test_swap_mode_holds_no_ut_and_keeps_invariants():
    df = simulate(Cfg(days=60, n_real=800, **CONTROLLED, swap=True, bot_frac=0.05, seed=2))
    assert df.ut_float.max() == 0 and df.violation.sum() == 0
    assert df.conv_real.sum() > 0 and df.real_fill.dropna().min() > 0.8


def test_swap_off_by_default_changes_nothing():
    a = simulate(Cfg(days=40, n_real=500, **CONTROLLED, seed=3))
    b = simulate(Cfg(days=40, n_real=500, **CONTROLLED, swap=False, seed=3))
    assert a.equals(b)
