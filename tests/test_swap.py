import math
import random

import pytest

from crossgame_ut.ledger import verify_order
from crossgame_ut.ledger.errors import (
    CapExceeded,
    CooldownActive,
    IdempotencyConflict,
    ImportBudgetExceeded,
    InvalidRequest,
    NotLinked,
)

UT = 1_000_000


def test_swap_moves_value_between_games_and_leaves_no_ut_in_the_wallet(world):
    svc, keys = world
    r = svc.swap("w1", "A", "B", 10, "k1")
    assert r["units_out"] == 10 and r["units_in"] > 0
    assert verify_order(keys["B"], r["mint_order"]) and r["mint_order"]["units"] == 10
    w = svc.wallet_state("w1")
    assert w["ut_available"] == 0 and w["ut_locked"] == 0          # the UT never reached the wallet
    assert svc.game_report("A")["burned_units"] == r["units_in"]
    assert svc.game_report("B")["minted_units"] == 10
    assert svc.system_report()["ut_in_wallets"] == 0
    assert svc.verify_integrity()["ok"]


def test_swap_charges_the_smallest_amount_that_pays_for_the_purchase(world):
    svc, _ = world
    q = svc.quote_swap("A", "B", 10)
    r = svc.swap("w1", "A", "B", 10, "k1")
    assert q["units_in"] == r["units_in"]
    a, b = svc.quote("A"), svc.quote("B")
    cost = math.ceil(10 * b["ask"] * UT - 1e-9)
    assert math.floor(r["units_in"] * a["bid"] * UT + 1e-9) >= cost
    assert math.floor((r["units_in"] - 1) * a["bid"] * UT + 1e-9) < cost       # one less would not pay


def test_swap_costs_both_spreads_like_a_sell_then_a_buy(world, make_service, clock):
    svc, _ = world
    q = svc.quote_swap("A", "B", 10)
    a, b = svc.quote("A"), svc.quote("B")
    via_ut = 10 * b["ask"] / a["bid"]                              # what sell-then-buy would cost in Alpha units
    assert via_ut <= q["units_in"] < via_ut + 2                      # same price, plus at most rounding


def test_swap_starts_one_cooldown_for_the_whole_wallet(world, clock):
    svc, _ = world
    svc.swap("w1", "A", "B", 5, "k1")
    with pytest.raises(CooldownActive):
        svc.swap("w1", "A", "B", 5, "k2")
    with pytest.raises(CooldownActive):
        svc.sell("w1", "A", 100, "k3")
    clock.advance(days=3)
    svc.swap("w1", "A", "B", 5, "k4")


def test_destination_import_budget_applies(world):
    svc, _ = world
    with pytest.raises(ImportBudgetExceeded):
        svc.swap("w1", "A", "B", 21, "k1")                          # budget for B is 20 units/day
    assert svc.verify_integrity()["ok"] and svc.game_report("B")["minted_units"] == 0
    svc.swap("w1", "A", "B", 20, "k2")                              # exactly the budget is fine


def test_source_side_cap_applies(make_service):
    from crossgame_ut.ledger import Rules
    svc = make_service(Rules(imp_frac=None))                        # no import budget, so only the cap can refuse
    svc.register_game("A", "Alpha", nominal=0.005, target_supply=5000, income_ref=1000)
    svc.register_game("B", "Beta", nominal=0.08, target_supply=250, income_ref=50)
    svc.create_wallet("w1")
    svc.link_account("w1", "A", "a1")
    svc.link_account("w1", "B", "b1")
    with pytest.raises(CapExceeded):
        svc.swap("w1", "A", "B", 400, "k1")                         # would burn ~6,800 Alpha, cap is 2,000
    assert svc.verify_integrity()["ok"]


def test_refused_swap_changes_nothing(world):
    svc, _ = world
    before = svc.system_report(), svc.game_report("A"), svc.game_report("B")
    with pytest.raises(ImportBudgetExceeded):
        svc.swap("w1", "A", "B", 21, "k1")
    assert (svc.system_report(), svc.game_report("A"), svc.game_report("B")) == before


def test_swap_is_idempotent(world):
    svc, _ = world
    first = svc.swap("w1", "A", "B", 5, "same")
    again = svc.swap("w1", "A", "B", 5, "same")
    assert again["replayed"] and again["transfer_id"] == first["transfer_id"]
    assert svc.game_report("B")["minted_units"] == 5
    with pytest.raises(IdempotencyConflict):
        svc.swap("w1", "A", "B", 6, "same")


def test_swap_validation(world, make_service):
    svc, _ = world
    with pytest.raises(InvalidRequest):
        svc.swap("w1", "A", "A", 5, "k1")
    with pytest.raises(InvalidRequest):
        svc.swap("w1", "A", "B", 0, "k2")
    with pytest.raises(InvalidRequest):
        svc.quote_swap("A", "A", 5)
    svc.create_wallet("solo")
    svc.link_account("solo", "A", "solo-a")
    with pytest.raises(NotLinked):
        svc.swap("solo", "A", "B", 5, "k3")


def test_swap_keeps_every_invariant_under_random_use(world, clock):
    svc, _ = world
    rng = random.Random(7)
    for i in range(120):
        clock.advance(days=rng.choice([0, 1, 3, 4]))
        src, dst = rng.choice([("A", "B"), ("B", "A")])
        try:
            svc.swap("w1", src, dst, rng.randint(1, 30), f"k{i}")
        except (CooldownActive, CapExceeded, ImportBudgetExceeded):
            pass
        if i % 10 == 0:
            svc.snapshot("A", i + 1, 5000, 4000)
            svc.snapshot("B", i + 1, 250, 200)
    report = svc.verify_integrity()
    assert report["ok"], report["problems"]
    assert svc.system_report()["ut_in_wallets"] == 0


def test_swap_can_have_its_own_longer_cooldown(make_service, clock):
    from crossgame_ut.ledger import Rules
    svc = make_service(Rules(swap_cooldown_days=5.0))
    svc.register_game("A", "Alpha", nominal=0.005, target_supply=5000, income_ref=1000)
    svc.register_game("B", "Beta", nominal=0.08, target_supply=250, income_ref=50)
    svc.snapshot("A", 0, 5000, 4000)
    svc.snapshot("B", 0, 250, 200)
    svc.create_wallet("w1")
    svc.link_account("w1", "A", "a1")
    svc.link_account("w1", "B", "b1")
    svc.swap("w1", "A", "B", 5, "k1")
    clock.advance(days=4)
    with pytest.raises(CooldownActive):
        svc.swap("w1", "A", "B", 5, "k2")                            # 4 days is not enough for a swap
    svc.sell("w1", "A", 100, "k3")                                   # but the ordinary 3-day cooldown still governs sells
    clock.advance(days=5)
    svc.swap("w1", "A", "B", 5, "k4")
