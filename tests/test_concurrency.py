"""Concurrency and randomized invariant tests."""

import random
import threading
from concurrent.futures import ThreadPoolExecutor

from crossgame_ut.ledger import Rules
from crossgame_ut.ledger import errors as E


def _setup(make_service, rules, n_wallets=20):
    svc = make_service(rules)
    svc.register_game("A", "A", 0.005, 5000, 1000)
    svc.register_game("B", "B", 0.08, 250, 50)
    svc.snapshot("A", 0, 5000, 4000)
    svc.snapshot("B", 0, 250, 200)
    for i in range(n_wallets):
        svc.create_wallet(f"w{i}")
        svc.link_account(f"w{i}", "A", f"a{i}")
        svc.link_account(f"w{i}", "B", f"b{i}")
    return svc


def test_same_idempotency_key_from_many_threads_executes_once(make_service):
    svc = _setup(make_service, Rules(cooldown_days=0, lock_days=0), n_wallets=1)
    results, errors = [], []

    def go():
        try:
            results.append(svc.sell("w0", "A", 1000, "dup"))
        except Exception as exc:       # pragma: no cover - would fail the assertion below
            errors.append(exc)

    threads = [threading.Thread(target=go) for _ in range(16)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors
    assert len({r["transfer_id"] for r in results}) == 1
    assert sum(1 for r in results if not r["replayed"]) == 1
    assert svc.game_report("A")["burned_units"] == 1000          # burned exactly once
    assert svc.verify_integrity()["ok"]


def test_concurrent_buys_never_overspend_wallet_or_exceed_import_budget(make_service):
    svc = _setup(make_service, Rules(cooldown_days=0, lock_days=0, cap_days=None, imp_frac=0.10), n_wallets=20)
    for i in range(20):
        svc.sell(f"w{i}", "A", 1000, f"fund{i}")                 # 4.875 UT each
    budget = svc.quote("B")["import_budget_today"]               # 20 units
    outcomes = {"ok": 0, "budget": 0, "funds": 0}
    lock = threading.Lock()

    def buy(i):
        try:
            r = svc.buy(f"w{i % 20}", "B", 8, f"buy-{i}", allow_partial=True)
            with lock:
                outcomes["ok"] += r["units"]
        except E.ImportBudgetExceeded:
            with lock:
                outcomes["budget"] += 1
        except E.InsufficientFunds:
            with lock:
                outcomes["funds"] += 1

    with ThreadPoolExecutor(max_workers=16) as pool:
        list(pool.map(buy, range(60)))
    assert outcomes["ok"] <= budget
    assert svc.quote("B")["imported_today"] == outcomes["ok"]
    assert svc.game_report("B")["minted_units"] == outcomes["ok"]
    assert svc.verify_integrity()["ok"]


def test_random_operation_fuzz_preserves_all_invariants(make_service, clock):
    rng = random.Random(1234)
    svc = _setup(make_service, Rules(), n_wallets=12)
    allowed = (E.LedgerError,)
    day = 1
    for step in range(600):
        action = rng.random()
        w = f"w{rng.randrange(12)}"
        try:
            if action < 0.35:
                svc.sell(w, rng.choice("AB"), rng.randint(1, 2500), f"k{step}")
            elif action < 0.70:
                svc.buy(w, rng.choice("AB"), rng.randint(1, 60), f"k{step}", allow_partial=rng.random() < 0.5)
            elif action < 0.80:
                svc.sell(w, "A", 100, f"k{step - 1}")        # likely an idempotent replay or conflict
            elif action < 0.95:
                clock.advance(days=rng.random() * 2)
            else:
                day += 1
                svc.snapshot(rng.choice("AB"), day, rng.uniform(0, 20_000), rng.uniform(0, 5000))
        except allowed:
            pass
        if step % 50 == 0:
            report = svc.verify_integrity()
            assert report["ok"], report["problems"]
    final = svc.verify_integrity()
    assert final["ok"], final["problems"]
    assert final["transfers"] > 20                              # the fuzz actually did something
