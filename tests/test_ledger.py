from contextlib import closing

import pytest

from crossgame_ut.ledger import Rules, verify_order
from crossgame_ut.ledger import errors as E


def test_sell_locks_proceeds_then_releases_after_lock_period(world, clock):
    svc, _ = world
    r = svc.sell("w1", "A", 1000, "s1")
    assert r["ut_received"] == pytest.approx(4.875)          # 1000 * 0.005 * (1 - 2.5%)
    assert r["fee_ut"] == pytest.approx(0.125)
    st = svc.wallet_state("w1")
    assert st["ut_available"] == 0 and st["ut_locked"] == pytest.approx(4.875)
    clock.advance(days=1.9)
    assert svc.wallet_state("w1")["ut_available"] == 0
    clock.advance(days=0.2)
    st = svc.wallet_state("w1")
    assert st["ut_available"] == pytest.approx(4.875) and st["ut_locked"] == 0
    assert svc.verify_integrity()["ok"]


def test_cannot_spend_locked_ut(world):
    svc, _ = world
    svc.sell("w1", "A", 1000, "s1")
    with pytest.raises(E.CooldownActive):                    # cooldown also blocks it...
        svc.buy("w1", "B", 5, "b1")


def test_cannot_spend_locked_ut_even_after_cooldown_if_lock_is_longer(make_service, clock):
    svc = make_service(Rules(cooldown_days=1, lock_days=5))
    svc.register_game("A", "A", 0.005, 5000, 1000)
    svc.register_game("B", "B", 0.08, 250, 50)
    svc.snapshot("A", 0, 5000, 4000)
    svc.snapshot("B", 0, 250, 200)
    svc.create_wallet("w")
    svc.link_account("w", "A", "a")
    svc.link_account("w", "B", "b")
    svc.sell("w", "A", 1000, "s")
    clock.advance(days=2)
    with pytest.raises(E.InsufficientFunds):
        svc.buy("w", "B", 5, "b")
    clock.advance(days=4)
    assert svc.buy("w", "B", 5, "b2")["units"] == 5


def test_cooldown_blocks_back_to_back_conversions_then_expires(world, clock):
    svc, _ = world
    svc.sell("w1", "A", 500, "s1")
    clock.advance(days=2.9)
    with pytest.raises(E.CooldownActive) as exc:
        svc.sell("w1", "A", 500, "s2")
    assert exc.value.details["retry_after_seconds"] > 0
    clock.advance(days=0.2)
    assert svc.sell("w1", "A", 500, "s3")["units"] == 500


def test_cap_limits_units_per_conversion(world):
    svc, _ = world
    with pytest.raises(E.CapExceeded) as exc:
        svc.sell("w1", "A", 2001, "s1")                      # cap = 2 days * 1000
    assert exc.value.details["max_units"] == 2000
    assert svc.sell("w1", "A", 2000, "s2")["units"] == 2000


def test_import_budget_is_enforced_per_game_per_day(world, clock):
    svc, _ = world
    svc.create_wallet("w2")
    svc.link_account("w2", "A", "a2")
    svc.link_account("w2", "B", "b2")
    for i, w in enumerate(("w1", "w2")):
        svc.sell(w, "A", 2000, f"sell{i}")                   # each gets 9.75 UT
    clock.advance(days=3)
    svc.buy("w1", "B", 15, "buy1")                           # budget for B is 20 units/day
    with pytest.raises(E.ImportBudgetExceeded) as exc:
        svc.buy("w2", "B", 10, "buy2")
    assert exc.value.details["remaining"] == 5
    part = svc.buy("w2", "B", 10, "buy3", allow_partial=True)
    assert part["units"] == 5
    assert svc.quote("B")["import_remaining"] == 0
    clock.advance(days=1)                                    # new day, budget resets
    assert svc.quote("B")["import_remaining"] == 20


def test_buy_is_blocked_before_any_snapshot_because_budget_is_zero(make_service, clock):
    svc = make_service()
    svc.register_game("A", "A", 0.005, 5000, 1000)
    svc.register_game("B", "B", 0.08, 250, 50)
    svc.create_wallet("w")
    svc.link_account("w", "A", "a")
    svc.link_account("w", "B", "b")
    with pytest.raises((E.ImportBudgetExceeded, E.InsufficientFunds)):
        svc.buy("w", "B", 1, "k")


def test_idempotent_replay_returns_same_result_and_does_not_double_charge(world):
    svc, _ = world
    first = svc.sell("w1", "A", 1000, "same-key")
    again = svc.sell("w1", "A", 1000, "same-key")
    assert again["replayed"] is True
    assert again["transfer_id"] == first["transfer_id"]
    assert svc.wallet_state("w1")["ut_locked"] == pytest.approx(4.875)
    assert svc.game_report("A")["burned_units"] == 1000


def test_idempotency_key_reuse_with_different_request_is_rejected(world):
    svc, _ = world
    svc.sell("w1", "A", 1000, "k")
    with pytest.raises(E.IdempotencyConflict):
        svc.sell("w1", "A", 999, "k")


def test_replay_bypasses_cooldown_but_new_key_does_not(world):
    svc, _ = world
    svc.sell("w1", "A", 1000, "k1")
    assert svc.sell("w1", "A", 1000, "k1")["replayed"]
    with pytest.raises(E.CooldownActive):
        svc.sell("w1", "A", 1000, "k2")


def test_one_account_per_game_per_wallet_and_one_wallet_per_game_account(world):
    svc, _ = world
    with pytest.raises(E.AlreadyExists):
        svc.link_account("w1", "A", "another-account")       # wallet already has an A account
    svc.create_wallet("w2")
    with pytest.raises(E.AlreadyExists):
        svc.link_account("w2", "A", "a1")                    # a1 already belongs to w1


def test_wallet_needs_two_linked_games_to_convert(world):
    svc, _ = world
    svc.create_wallet("solo")
    svc.link_account("solo", "A", "solo-a")
    with pytest.raises(E.NotLinked):
        svc.sell("solo", "A", 100, "k")


def test_unlinked_game_is_rejected(world):
    svc, _ = world
    svc.register_game("C", "Gamma", 0.01, 100, 10)
    with pytest.raises(E.NotLinked):
        svc.sell("w1", "C", 5, "k")


def test_mint_order_is_signed_and_tamper_evident(world, clock):
    svc, secrets = world
    svc.sell("w1", "A", 2000, "s")
    clock.advance(days=3)
    order = svc.buy("w1", "B", 10, "b")["mint_order"]
    assert order["game_account_id"] == "b1" and order["units"] == 10
    assert verify_order(secrets["B"], order)
    assert not verify_order(secrets["A"], order)             # wrong game's secret
    assert not verify_order(secrets["B"], {**order, "units": 1000})


def test_rate_follows_inflation_and_is_slew_limited(world):
    svc, _ = world
    before = svc.quote("A")["rate"]
    for day in range(1, 31):
        svc.snapshot("A", day, supply_per_player=10_000, daily_faucet=4000)   # supply index 2.0
    q = svc.quote("A")
    assert q["rate"] < before
    assert q["rate"] >= before * 0.99 ** 30 - 1e-12          # never faster than 1% per snapshot
    for day in range(31, 600):
        svc.snapshot("A", day, supply_per_player=10_000, daily_faucet=4000)
    assert svc.quote("A")["rate_vs_nominal"] == pytest.approx(0.5, rel=0.02)


def test_snapshot_must_move_forward(world):
    svc, _ = world
    with pytest.raises(E.SnapshotRejected):
        svc.snapshot("A", 0, 5000, 4000)


def test_money_supply_moves_between_games_net_of_fee(world, clock):
    svc, _ = world
    svc.sell("w1", "A", 2000, "s")
    clock.advance(days=3)
    svc.buy("w1", "B", 10, "b")
    a, b = svc.game_report("A"), svc.game_report("B")
    assert a["burned_units"] == 2000 and a["minted_units"] == 0
    assert b["minted_units"] == 10 and b["burned_units"] == 0
    sysr = svc.system_report()
    assert sysr["ut_fees_collected"] > 0
    assert svc.verify_integrity()["ok"]


@pytest.mark.parametrize("bad", [0, -5, 1.5, True, "10"])
def test_invalid_units_rejected(world, bad):
    svc, _ = world
    with pytest.raises(E.InvalidRequest):
        svc.sell("w1", "A", bad, "k")


def test_integrity_check_detects_tampering(world):
    svc, _ = world
    svc.sell("w1", "A", 1000, "s")
    assert svc.verify_integrity()["ok"]
    from crossgame_ut.ledger.db import connect
    with closing(connect(svc.db_path)) as conn:
        conn.execute("UPDATE balances SET balance = balance + 1 WHERE account_id='sys:ut:fee_sink'")
    report = svc.verify_integrity()
    assert not report["ok"] and any("drift" in p for p in report["problems"])


def test_entries_are_balanced_per_asset(world, clock):
    svc, _ = world
    svc.sell("w1", "A", 1500, "s")
    clock.advance(days=3)
    svc.buy("w1", "B", 7, "b")
    from crossgame_ut.ledger.db import connect
    with closing(connect(svc.db_path)) as conn:
        rows = conn.execute("SELECT transfer_id, asset, SUM(amount) s FROM entries GROUP BY transfer_id, asset").fetchall()
    assert rows and all(r["s"] == 0 for r in rows)


def test_non_dynamic_rules_pin_the_rate_at_nominal(make_service):
    svc = make_service(Rules(dynamic=False))
    svc.register_game("A", "A", 0.005, 5000, 1000)
    for day in range(30):
        svc.snapshot("A", day, supply_per_player=20_000, daily_faucet=4000)
    assert svc.quote("A")["rate"] == 0.005
