"""Two toy 'game servers' on top of the real ledger.

The demo plays the role a studio would: it keeps player balances itself, deducts currency BEFORE
asking the ledger to sell it, and verifies the ledger's signed mint order BEFORE minting.
Time is a controllable clock so cooldowns and locks can be explored in seconds.
"""

from __future__ import annotations

import os
import random
import shutil
import tempfile
import uuid
from collections import Counter

from ..ledger import LedgerService, Rules, verify_order
from ..ledger.errors import LedgerError

DAY = 86_400.0
T0 = 1_700_000_000.0
BACKGROUND = 200            # assumed other active players per game (sets faucet and money-supply scale)

GAMES = {
    "quest": dict(name="Quest Online", currency="Gold", nominal=0.005, target=5000.0, income=1000.0),
    "arena": dict(name="Arena Clash", currency="Gems", nominal=0.08, target=250.0, income=50.0),
}

CONTROLLED = Rules()    # fee 5%, cooldown 3d, lock 2d, cap 2 days of income, import budget 10%, dynamic rates
NAIVE = Rules(fee=0.0, cooldown_days=0, lock_days=0, cap_days=None, imp_frac=None, dynamic=False)
RULES = {"controlled": CONTROLLED, "naive": NAIVE}


class DemoError(Exception):
    code = "demo_error"
    status = 400

    def __init__(self, message: str):
        super().__init__(message)
        self.details: dict = {}


class World:
    def __init__(self, mode: str, seed: int = 0):
        if mode not in RULES:
            raise DemoError(f"unknown mode {mode!r}")
        self.mode = mode
        self.rng = random.Random(seed)
        self.t = T0
        self.day = 0
        self._dir = tempfile.mkdtemp(prefix="ut-demo-")
        self.svc = LedgerService(os.path.join(self._dir, "ledger.db"), RULES[mode], clock=lambda: self.t)
        self.secrets = {gid: self.svc.register_game(gid, g["name"], g["nominal"], g["target"], g["income"])["secret"]
                        for gid, g in GAMES.items()}
        self.bal: dict[str, dict[str, float]] = {gid: {} for gid in GAMES}
        self.earned_today = {gid: 0.0 for gid in GAMES}
        self.log: list[dict] = []
        self.add_player("you", start_at_target=True)
        self._snapshot()

    def close(self) -> None:
        """Remove this world's temporary ledger database."""
        shutil.rmtree(self._dir, ignore_errors=True)

    # ---------------------------------------------------------------- population
    def add_player(self, who: str, start_at_target: bool = False) -> None:
        self.svc.create_wallet(who)
        for gid, g in GAMES.items():
            self.svc.link_account(who, gid, f"{who}-{gid}")
            self.bal[gid][who] = g["target"] if start_at_target else 0.0

    def _snapshot(self) -> None:
        for gid, g in GAMES.items():
            n = BACKGROUND + len(self.bal[gid])
            supply = (BACKGROUND * g["target"] + sum(self.bal[gid].values())) / n
            faucet = BACKGROUND * g["income"] + self.earned_today[gid]
            self.svc.snapshot(gid, self.day, supply, faucet)
            self.earned_today[gid] = 0.0

    def next_day(self) -> None:
        self.t += DAY
        self.day += 1
        self._snapshot()
        self._log("info", f"Day {self.day} begins. Rates and import budgets updated.")

    # ---------------------------------------------------------------- game-side actions
    def earn(self, who: str, game: str, amount: float) -> None:
        self.bal[game][who] += amount
        self.earned_today[game] += amount

    def play_day(self, who: str = "you") -> dict:
        got = {}
        for gid, g in GAMES.items():
            amount = round(g["income"] * self.rng.uniform(0.8, 1.2))
            self.earn(who, gid, amount)
            got[gid] = amount
        self._log("ok", f"You played today: +{got['quest']} Gold, +{got['arena']} Gems.")
        return got

    def sell(self, who: str, game: str, units: int) -> dict:
        """The game deducts first, then asks the ledger; on refusal the game refunds."""
        cur = GAMES[game]["currency"]
        if units > self.bal[game][who]:
            raise DemoError(f"you only have {int(self.bal[game][who])} {cur}")
        self.bal[game][who] -= units
        try:
            r = self.svc.sell(who, game, units, uuid.uuid4().hex)
        except LedgerError:
            self.bal[game][who] += units
            raise
        self._log("ok", f"Sold {units} {cur} for {r['ut_received']:.3f} UT (fee {r['fee_ut']:.3f})"
                        + (" - locked for 2 days." if r["locked_until"] else "."))
        return r

    def buy(self, who: str, game: str, units: int, allow_partial: bool = False) -> dict:
        cur = GAMES[game]["currency"]
        r = self.svc.buy(who, game, units, uuid.uuid4().hex, allow_partial)
        order = r["mint_order"]
        if not verify_order(self.secrets[game], order):       # never mint on an unverified order
            raise DemoError("mint order failed signature check")
        self.bal[game][who] += order["units"]
        self._log("ok", f"Bought {order['units']} {cur} for {r['ut_spent']:.3f} UT (fee {r['fee_ut']:.3f}).")
        return r

    def swap(self, who: str, to_game: str, units_out: int) -> dict:
        """Gold <-> Gems in one atomic step: the source game deducts first, the ledger returns a mint order."""
        from_game = next(g for g in GAMES if g != to_game)
        src, dst = GAMES[from_game]["currency"], GAMES[to_game]["currency"]
        units_in = self.svc.quote_swap(from_game, to_game, units_out)["units_in"]
        if units_in > self.bal[from_game][who]:
            raise DemoError(f"that swap needs {units_in} {src} and you have {int(self.bal[from_game][who])}")
        self.bal[from_game][who] -= units_in
        try:
            r = self.svc.swap(who, from_game, to_game, units_out, uuid.uuid4().hex)
        except LedgerError:
            self.bal[from_game][who] += units_in
            raise
        order = r["mint_order"]
        if not verify_order(self.secrets[to_game], order):
            raise DemoError("mint order failed signature check")
        self.bal[to_game][who] += order["units"]
        self._log("ok", f"Swapped {r['units_in']} {src} for {order['units']} {dst} in one step (fee {r['fee_ut']:.3f} UT, no UT left over).")
        return r

    def _log(self, kind: str, text: str) -> None:
        self.log.append({"kind": kind, "text": text, "day": self.day})
        del self.log[:-60]

    def note_error(self, exc: Exception) -> None:
        self._log("err", str(exc))

    # ---------------------------------------------------------------- view
    def state(self) -> dict:
        w = self.svc.wallet_state("you")
        nxt = w["next_convert_at"]
        games = {}
        for gid, g in GAMES.items():
            q = self.svc.quote(gid)
            games[gid] = {"name": g["name"], "currency": g["currency"], "balance": int(self.bal[gid]["you"]),
                          "rate_vs_nominal": q["rate_vs_nominal"], "import_remaining": q["import_remaining"],
                          "fee": q["fee"], "bid": q["bid"], "ask": q["ask"]}
        return {"mode": self.mode, "day": self.day, "games": games,
                "ut_available": w["ut_available"], "ut_locked": w["ut_locked"],
                "cooldown_days_left": None if nxt is None else max((nxt - self.t) / DAY, 0),
                "log": self.log[-14:][::-1],
                "integrity": self.svc.verify_integrity()["ok"]}


def apply(w: World, action: dict) -> None:
    """Run one player action. Raises LedgerError or DemoError if the action is refused."""
    kind = action.get("type")
    if kind == "play":
        w.play_day()
    elif kind == "next_day":
        w.next_day()
    elif kind == "swap":
        game, units = action.get("game"), action.get("units")
        if game not in GAMES or not isinstance(units, int) or units <= 0:
            raise DemoError("a swap needs a destination game and a positive number of units")
        w.swap("you", game, units)
    elif kind in ("sell", "buy"):
        game, units = action.get("game"), action.get("units")
        if game not in GAMES or not isinstance(units, int) or units <= 0:
            raise DemoError("a sell or buy needs a game and a positive number of units")
        (w.sell if kind == "sell" else w.buy)("you", game, units)
    else:
        raise DemoError(f"unknown action {kind!r}")


def replay(mode: str, history: list[dict]) -> World:
    """Rebuild a world by replaying accepted actions.

    The world is deterministic (fixed seed, controllable clock), so the same history always
    gives the same state. That keeps the demo stateless, which is what serverless hosting needs.
    """
    w = World(mode)
    try:
        for action in history:
            try:
                apply(w, action)
            except (LedgerError, DemoError):
                pass                      # a refused action never changed state, so skipping is exact
    except BaseException:
        w.close()
        raise
    return w


def run_attack(mode: str, n_bots: int, days: int, seed: int = 1) -> dict:
    """Farming bots grind Game A (Gold) and cash into Game B (Gems) against a fresh world."""
    w = World(mode, seed)
    try:
        return _attack(w, mode, n_bots, days, seed)
    finally:
        w.close()


def _attack(w: World, mode: str, n_bots: int, days: int, seed: int) -> dict:
    quest, arena = GAMES["quest"], GAMES["arena"]
    bots = [f"bot{i}" for i in range(n_bots)]
    for b in bots:
        w.add_player(b)
    rng = random.Random(seed)
    errors: Counter = Counter()
    gems = 0
    daily = []

    def attempt(fn, *args, **kw):
        try:
            return fn(*args, **kw)
        except LedgerError as exc:
            errors[exc.code] += 1
            return exc

    for _ in range(days):
        for b in bots:
            w.earn(b, "quest", round(5 * quest["income"] * rng.uniform(0.9, 1.1)))   # bots farm 5x a human
            ut = w.svc.wallet_state(b)["ut_available"]
            units = int(ut / w.svc.quote("arena")["ask"])
            if units > 0:
                r = attempt(w.buy, b, "arena", units, True)
                if getattr(r, "code", None) == "cap_exceeded":
                    r = attempt(w.buy, b, "arena", r.details["max_units"], True)
                if isinstance(r, dict):
                    gems += r["units"]
            sell_units = int(w.bal["quest"][b])
            if sell_units > 0:
                r = attempt(w.sell, b, "quest", sell_units)
                if getattr(r, "code", None) == "cap_exceeded":
                    attempt(w.sell, b, "quest", r.details["max_units"])
        daily.append(round(gems * arena["nominal"], 2))
        w.next_day()
    return {"mode": mode, "gems": gems, "value_rs": round(gems * arena["nominal"], 2), "daily_value_rs": daily,
            "blocked": dict(errors), "integrity": w.svc.verify_integrity()["ok"]}
