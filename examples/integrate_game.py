"""What a game studio's code looks like. Two toy game servers talk to a real ledger over real HTTP.

Run:  python examples/integrate_game.py

The ledger starts in a background thread on a free local port with a controllable clock (so the script can
skip the 3-day cooldown). In production you would run `ut-ledger` or the Docker image instead and point
``base_url`` at it. Only ``GameServerClient`` and your own database calls are game-specific.
"""

import socket
import tempfile
import threading
import time
from pathlib import Path

import uvicorn

from crossgame_ut.ledger.api import create_app
from crossgame_ut.sdk import GameServerClient, UTError

ADMIN_KEY = "example-admin-key"
DAY = 86_400.0
clock = [1_700_000_000.0]


class Purse:
    """Stand-in for a game's own player database."""

    def __init__(self, name: str, balance: int = 0):
        self.name, self.balance, self.granted = name, balance, set()

    def deduct(self, n: int) -> None:
        if n > self.balance:
            raise RuntimeError(f"not enough {self.name}")
        self.balance -= n

    def refund(self, n: int) -> None:
        self.balance += n

    def grant(self, order: dict) -> None:
        if order["order_id"] not in self.granted:                 # idempotent on order_id
            self.granted.add(order["order_id"])
            self.balance += order["units"]


def start_ledger() -> str:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    app = create_app(db_path=str(Path(tempfile.mkdtemp()) / "ledger.db"), admin_key=ADMIN_KEY, clock=lambda: clock[0])
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    return f"http://127.0.0.1:{port}"


def main() -> None:
    url = start_ledger()

    # 1. Studio setup, once per game (admin). The secret is shown once; keep it in your server config.
    quest_key = GameServerClient(url, "quest", "", admin_key=ADMIN_KEY).register_game("Quest Online", 0.005, 5000, 1000)["secret"]
    arena_key = GameServerClient(url, "arena", "", admin_key=ADMIN_KEY).register_game("Arena Clash", 0.08, 250, 50)["secret"]
    quest, arena = GameServerClient(url, "quest", quest_key), GameServerClient(url, "arena", arena_key)

    # 2. Every day, each game reports how much currency its players hold and earned. Rates follow this.
    quest.report_day(0, supply_per_player=5000, daily_faucet=4000)
    arena.report_day(0, supply_per_player=250, daily_faucet=200)

    # 3. A player opts in: one wallet, one linked account per game.
    quest.create_wallet("alice")
    quest.link_player("alice", "alice-in-quest")
    arena.link_player("alice", "alice-in-arena")

    gold, gems = Purse("Gold", 5000), Purse("Gems")

    # 4. Sell Gold for UT. deduct() runs first; refund() runs only if the ledger says no.
    sold = quest.sell("alice", 1000, deduct=gold.deduct, refund=gold.refund)
    print(f"sold 1000 Gold for {sold['ut_received']} UT (locked for 2 days). Gold left: {gold.balance}")

    # 5. Try again too soon: the cooldown refuses, and the SDK has already given the Gold back.
    try:
        quest.sell("alice", 500, deduct=gold.deduct, refund=gold.refund)
    except UTError as err:
        print(f"refused: {err.code}; Gold still {gold.balance}")

    # 6. Three days later, spend the UT on Gems. grant() runs only after the signature is verified.
    clock[0] += 3 * DAY
    arena.buy("alice", 5, grant=gems.grant)
    print(f"bought 5 Gems. Gems now: {gems.balance}")

    # 7. Or skip the wallet entirely: a one-step swap. Quest deducts and calls the ledger;
    #    Arena's own server redeems the signed order it receives.
    clock[0] += 3 * DAY
    result = quest.swap("alice", "arena", 5, deduct=gold.deduct, refund=gold.refund)
    arena.redeem(result["mint_order"], gems.grant)
    print(f"swapped {result['units_in']} Gold for 5 Gems in one step. Gold {gold.balance}, Gems {gems.balance}")

    print("UT in the wallet (left over from the step 4 sale, the swap added none):", quest.wallet("alice")["ut_available"])


if __name__ == "__main__":
    main()
