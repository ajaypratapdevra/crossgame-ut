"""End-to-end walkthrough of the ledger: two games, one wallet, every rule firing once.

Run:  python examples/demo_two_games.py
No server needed; it drives the service directly with a controllable clock.
"""

import tempfile
from pathlib import Path

from crossgame_ut.ledger import LedgerService, Rules, verify_order
from crossgame_ut.ledger import errors as E

DAY = 86_400.0
now = [1_700_000_000.0]
svc = LedgerService(str(Path(tempfile.mkdtemp()) / "demo.db"), Rules(), clock=lambda: now[0])


def step(title: str) -> None:
    print(f"\n--- {title}")


step("Register two games (game A: easy gold, game B: scarce diamonds)")
svc.register_game("quest", "Quest Online", nominal=0.005, target_supply=5000, income_ref=1000)
b = svc.register_game("arena", "Arena Clash", nominal=0.08, target_supply=250, income_ref=50)
svc.snapshot("quest", 0, supply_per_player=5000, daily_faucet=4000)
svc.snapshot("arena", 0, supply_per_player=250, daily_faucet=200)
print("quest quote:", {k: round(v, 5) if isinstance(v, float) else v for k, v in svc.quote("quest").items()})

step("One wallet, one account per game")
svc.create_wallet("alice")
svc.link_account("alice", "quest", "alice_q")
svc.link_account("alice", "arena", "alice_a")
try:
    svc.link_account("alice", "quest", "alice_q2")
except E.AlreadyExists as exc:
    print("second account in the same game rejected:", exc)

step("Sell 1,000 quest gold -> UT (fee taken, proceeds locked)")
r = svc.sell("alice", "quest", 1000, "sell-1")
print(f"received {r['ut_received']} UT, fee {r['fee_ut']} UT, locked for 2 days")
print("wallet:", {k: v for k, v in svc.wallet_state("alice").items() if k.startswith("ut_")})

step("Try to convert again right away -> cooldown")
try:
    svc.sell("alice", "quest", 500, "sell-2")
except E.CooldownActive as exc:
    print("blocked:", exc)

step("Replay the first request with the same idempotency key -> same result, no double burn")
print("replayed:", svc.sell("alice", "quest", 1000, "sell-1")["replayed"], "| burned units:",
      svc.game_report("quest")["burned_units"])

step("Day 3: lock and cooldown expired; buy arena diamonds")
now[0] += 3 * DAY
r = svc.buy("alice", "arena", 5, "buy-1")
print(f"spent {r['ut_spent']} UT for {r['units']} diamonds")
print("mint order verifies with the game's secret:", verify_order(b["secret"], r["mint_order"]))

step("Inflation in quest -> its rate falls (slew-limited, 1%/day max)")
for day in range(1, 15):
    svc.snapshot("quest", day, supply_per_player=9000, daily_faucet=4000)
print(f"quest rate vs nominal after 14 days: {svc.quote('quest')['rate_vs_nominal']:.3f}")

step("Audit")
print("integrity:", svc.verify_integrity())
print("system:", svc.system_report())
print("quest:", svc.game_report("quest"), "\narena:", svc.game_report("arena"))
