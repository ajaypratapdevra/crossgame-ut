"""Universal-token ledger: the production-shaped counterpart of the simulator.

Money model
-----------
* Multi-asset, double-entry. Assets are ``UT`` and one ``G:<game>`` asset per game.
  Every transfer posts entries whose amounts sum to zero *per asset*; entries are append-only.
* UT is stored as integer micro-UT (``UT_SCALE``). Game currency is an integer count of units.
* Selling burns game currency (the game server deducts it first, then calls ``sell``).
  Buying mints game currency: the ledger returns an HMAC-signed *mint order* that the game server
  verifies and executes. The ledger cannot see inside a game; that trust boundary is documented.

Rules enforced (identical to the simulator's CONTROLLED preset)
---------------------------------------------------------------
fee (bid/ask spread), per-wallet cooldown, UT lock after selling, per-conversion cap,
per-game daily import budget, and slew-limited dynamic rates driven by economy snapshots.
Plus: one account per game per wallet, and a wallet must be linked to >= 2 games to convert.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import re
import secrets
import sqlite3
import time
import uuid
from collections import defaultdict
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass

from ..core.rates import spread_prices, step_rate, target_rate
from .db import SCHEMA, connect, tx
from .errors import (
    AlreadyExists,
    CapExceeded,
    CooldownActive,
    IdempotencyConflict,
    ImportBudgetExceeded,
    InsufficientFunds,
    IntegrityViolation,
    InvalidRequest,
    NotFound,
    NotLinked,
    SnapshotRejected,
    Unauthorized,
)

UT_SCALE = 1_000_000
DAY = 86_400.0
_ID = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")


@dataclass(frozen=True)
class Rules:
    fee: float = 0.05                 # total bid/ask spread, half on each leg
    cooldown_days: float = 3.0        # per wallet, across both legs
    lock_days: float = 2.0            # UT from a sell is unspendable for this long
    cap_days: float | None = 2.0      # max units per conversion, in days of ``income_ref``
    imp_frac: float | None = 0.10     # daily import budget as a fraction of the game's faucet
    k: float = 1.0
    ema: float = 0.2
    slew: float = 0.01                # max relative rate change per snapshot
    dynamic: bool = True              # False pins every rate at its nominal value (the 'naive' design)
    min_games_linked: int = 2
    # A swap does a sell and a buy in one conversion, so it spends one cooldown where the two-step flow spends two.
    # Simulation says ~5 days keeps bot protection level with a 3-day two-step cooldown. None means "same as cooldown_days".
    swap_cooldown_days: float | None = None


def verify_order(secret: str, order: dict) -> bool:
    """For game servers: check a mint order really came from the ledger."""
    body = {k: v for k, v in order.items() if k != "signature"}
    expected = _sign(secret, body)
    return hmac.compare_digest(expected, str(order.get("signature", "")))


def _sign(secret: str, payload: dict) -> str:
    msg = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()


def _check_id(value: str, what: str) -> str:
    if not isinstance(value, str) or not _ID.match(value):
        raise InvalidRequest(f"invalid {what}: use 1-64 chars of letters, digits, '_' or '-'")
    return value


class LedgerService:
    def __init__(self, db_path: str, rules: Rules | None = None, clock: Callable[[], float] = time.time):
        self.db_path = db_path
        self.rules = rules or Rules()
        self.clock = clock
        with closing(connect(db_path)) as conn:
            conn.executescript(SCHEMA)
            with tx(conn):
                self._account(conn, "sys:ut:issuer", "UT", allow_negative=True)
                self._account(conn, "sys:ut:fee_sink", "UT")

    # ------------------------------------------------------------------ helpers
    def _conn(self) -> sqlite3.Connection:
        return connect(self.db_path)

    @staticmethod
    def _account(conn, account_id: str, asset: str, allow_negative: bool = False) -> None:
        conn.execute("INSERT OR IGNORE INTO accounts(id, asset, allow_negative) VALUES (?,?,?)",
                     (account_id, asset, int(allow_negative)))
        conn.execute("INSERT OR IGNORE INTO balances(account_id, balance) VALUES (?,0)", (account_id,))

    @staticmethod
    def _game(conn, game_id: str) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM games WHERE id=?", (game_id,)).fetchone()
        if row is None:
            raise NotFound(f"unknown game {game_id!r}")
        return row

    @staticmethod
    def _wallet(conn, wallet_id: str) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM wallets WHERE id=?", (wallet_id,)).fetchone()
        if row is None:
            raise NotFound(f"unknown wallet {wallet_id!r}")
        return row

    @staticmethod
    def _balance(conn, account_id: str) -> int:
        row = conn.execute("SELECT balance FROM balances WHERE account_id=?", (account_id,)).fetchone()
        return int(row["balance"]) if row else 0

    @staticmethod
    def _post(conn, transfer_id: int, legs: list[tuple[str, str, int]]) -> None:
        """Append balanced entries and update balances. Raises if any non-negative account goes below 0."""
        sums: dict[str, int] = defaultdict(int)
        for _, asset, amount in legs:
            sums[asset] += amount
        if any(sums.values()):
            raise IntegrityViolation("unbalanced transfer", sums=dict(sums))
        for account_id, asset, amount in legs:
            conn.execute("INSERT INTO entries(transfer_id, account_id, asset, amount) VALUES (?,?,?,?)",
                         (transfer_id, account_id, asset, amount))
            conn.execute("UPDATE balances SET balance = balance + ? WHERE account_id=?", (amount, account_id))
        for account_id, _, _ in legs:
            row = conn.execute(
                "SELECT a.allow_negative, b.balance FROM accounts a JOIN balances b ON b.account_id=a.id "
                "WHERE a.id=?", (account_id,)).fetchone()
            if row["balance"] < 0 and not row["allow_negative"]:
                raise InsufficientFunds(f"insufficient funds in {account_id}")

    def _release_due(self, conn, wallet_id: str, now: float) -> int:
        rows = conn.execute("SELECT id, amount FROM locks WHERE wallet_id=? AND released=0 AND unlock_at<=?",
                            (wallet_id, now)).fetchall()
        if not rows:
            return 0
        total = sum(int(r["amount"]) for r in rows)
        cur = conn.execute("INSERT INTO transfers(kind, wallet_id, created_at) VALUES ('release',?,?)",
                           (wallet_id, now))
        self._post(conn, cur.lastrowid, [(f"w:{wallet_id}:ut_locked", "UT", -total),
                                         (f"w:{wallet_id}:ut", "UT", total)])
        conn.executemany("UPDATE locks SET released=1 WHERE id=?", [(r["id"],) for r in rows])
        return total

    # ------------------------------------------------------------------ admin / registration
    def register_game(self, game_id: str, name: str, nominal: float, target_supply: float,
                      income_ref: float, secret: str | None = None) -> dict:
        _check_id(game_id, "game id")
        if min(nominal, target_supply, income_ref) <= 0:
            raise InvalidRequest("nominal, target_supply and income_ref must be positive")
        secret = secret or secrets.token_hex(24)
        with closing(self._conn()) as conn, tx(conn):
            if conn.execute("SELECT 1 FROM games WHERE id=?", (game_id,)).fetchone():
                raise AlreadyExists(f"game {game_id!r} already registered")
            conn.execute(
                "INSERT INTO games(id,name,nominal,target_supply,income_ref,rate,secret,created_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (game_id, name, nominal, target_supply, income_ref, nominal, secret, self.clock()))
            asset = f"G:{game_id}"
            self._account(conn, f"sys:g:{game_id}:ext", asset, allow_negative=True)
            self._account(conn, f"sys:g:{game_id}:burned", asset)
            self._account(conn, f"sys:g:{game_id}:minted", asset, allow_negative=True)
        return {"game_id": game_id, "secret": secret}

    def authenticate_game(self, game_id: str, key: str | None) -> None:
        with closing(self._conn()) as conn:
            row = conn.execute("SELECT secret FROM games WHERE id=?", (game_id,)).fetchone()
        if row is None or not key or not hmac.compare_digest(row["secret"], key):
            raise Unauthorized("invalid game key")

    def create_wallet(self, wallet_id: str | None = None) -> dict:
        wallet_id = _check_id(wallet_id or uuid.uuid4().hex, "wallet id")
        with closing(self._conn()) as conn, tx(conn):
            if conn.execute("SELECT 1 FROM wallets WHERE id=?", (wallet_id,)).fetchone():
                raise AlreadyExists(f"wallet {wallet_id!r} exists")
            conn.execute("INSERT INTO wallets(id, created_at) VALUES (?,?)", (wallet_id, self.clock()))
            self._account(conn, f"w:{wallet_id}:ut", "UT")
            self._account(conn, f"w:{wallet_id}:ut_locked", "UT")
        return {"wallet_id": wallet_id}

    def link_account(self, wallet_id: str, game_id: str, game_account_id: str) -> dict:
        _check_id(game_account_id, "game account id")
        with closing(self._conn()) as conn, tx(conn):
            self._wallet(conn, wallet_id)
            self._game(conn, game_id)
            try:
                conn.execute("INSERT INTO links(wallet_id, game_id, game_account_id) VALUES (?,?,?)",
                             (wallet_id, game_id, game_account_id))
            except sqlite3.IntegrityError as exc:
                raise AlreadyExists("wallet already has an account in this game, or this game account "
                                    "is already linked to a wallet") from exc
        return {"wallet_id": wallet_id, "game_id": game_id, "game_account_id": game_account_id}

    # ------------------------------------------------------------------ rates
    def snapshot(self, game_id: str, day: int, supply_per_player: float, daily_faucet: float) -> dict:
        """Daily economy report from the game server. Moves the rate towards its target, slew-limited."""
        if supply_per_player < 0 or daily_faucet < 0:
            raise InvalidRequest("supply_per_player and daily_faucet must be >= 0")
        with closing(self._conn()) as conn, tx(conn):
            g = self._game(conn, game_id)
            if g["last_snapshot_day"] is not None and day <= g["last_snapshot_day"]:
                raise SnapshotRejected(f"snapshot for day {day} is not newer than day {g['last_snapshot_day']}")
            idx = supply_per_player / g["target_supply"]
            r = self.rules
            if r.dynamic:
                new_rate = float(step_rate(g["rate"], float(target_rate(g["nominal"], idx, r.k)), r.ema, r.slew))
            else:
                new_rate = float(g["rate"])
            first = g["last_snapshot_day"] is None
            faucet = daily_faucet if first else 0.9 * g["faucet_ema"] + 0.1 * daily_faucet
            conn.execute("UPDATE games SET rate=?, faucet_ema=?, last_snapshot_day=? WHERE id=?",
                         (new_rate, faucet, day, game_id))
            conn.execute("INSERT INTO rate_history(game_id, day, rate, supply_index) VALUES (?,?,?,?)",
                         (game_id, day, new_rate, idx))
        return {"game_id": game_id, "day": day, "supply_index": idx, "rate": new_rate,
                "rate_vs_nominal": new_rate / g["nominal"], "daily_import_budget": self._budget_units(faucet)}

    def _budget_units(self, faucet_ema: float) -> float | None:
        if self.rules.imp_frac is None:
            return None
        return math.floor(self.rules.imp_frac * faucet_ema)

    def quote(self, game_id: str) -> dict:
        with closing(self._conn()) as conn:
            g = self._game(conn, game_id)
            used = self._import_used(conn, game_id, self.clock())
        bid, ask = spread_prices(g["rate"], self.rules.fee)
        budget = self._budget_units(g["faucet_ema"])
        return {"game_id": game_id, "rate": g["rate"], "bid": bid, "ask": ask, "nominal": g["nominal"],
                "rate_vs_nominal": g["rate"] / g["nominal"], "fee": self.rules.fee,
                "import_budget_today": budget, "imported_today": used,
                "import_remaining": None if budget is None else max(budget - used, 0)}

    @staticmethod
    def _import_used(conn, game_id: str, now: float) -> int:
        row = conn.execute("SELECT units FROM import_usage WHERE game_id=? AND day=?",
                           (game_id, int(now // DAY))).fetchone()
        return int(row["units"]) if row else 0

    # ------------------------------------------------------------------ conversions
    @staticmethod
    def _replay(conn, wallet_id: str, idem_key: str, req_hash: str) -> dict | None:
        prior = conn.execute("SELECT request_hash, response FROM transfers WHERE wallet_id=? AND idem_key=?",
                             (wallet_id, idem_key)).fetchone()
        if prior is None:
            return None
        if prior["request_hash"] != req_hash:
            raise IdempotencyConflict("idempotency key reused with a different request")
        return {**json.loads(prior["response"]), "replayed": True}

    def _check_eligible(self, conn, wallet_id: str, now: float, game_ids: list[str],
                        cooldown_days: float | None = None) -> dict[str, sqlite3.Row]:
        """Links, minimum games and cooldown. Returns the wallet's link for each requested game."""
        r = self.rules
        links = conn.execute("SELECT game_id, game_account_id FROM links WHERE wallet_id=?", (wallet_id,)).fetchall()
        by_game = {x["game_id"]: x for x in links}
        for gid in game_ids:
            if gid not in by_game:
                raise NotLinked(f"wallet has no linked account in {gid!r}")
        if len(links) < r.min_games_linked:
            raise NotLinked(f"wallet must be linked to at least {r.min_games_linked} games to convert")
        last = self._wallet(conn, wallet_id)["last_convert_at"]
        cd = (r.cooldown_days if cooldown_days is None else cooldown_days) * DAY
        if last is not None and now - last < cd:
            wait = cd - (now - last)
            raise CooldownActive(f"cooldown active, retry in {wait / 3600:.1f}h", retry_after_seconds=wait)
        return by_game

    def sell(self, wallet_id: str, game_id: str, units: int, idem_key: str) -> dict:
        """Game currency -> UT. The game server must already have deducted ``units`` from the player."""
        return self._convert("sell", wallet_id, game_id, units, idem_key, False)

    def buy(self, wallet_id: str, game_id: str, units: int, idem_key: str, allow_partial: bool = False) -> dict:
        """UT -> game currency. Returns a signed mint order for the game server to execute."""
        return self._convert("buy", wallet_id, game_id, units, idem_key, allow_partial)

    def _convert(self, kind: str, wallet_id: str, game_id: str, units: int, idem_key: str,
                 allow_partial: bool) -> dict:
        if isinstance(units, bool) or not isinstance(units, int) or units <= 0:
            raise InvalidRequest("units must be a positive integer")
        if not idem_key or len(idem_key) > 128:
            raise InvalidRequest("idempotency key is required (max 128 chars)")
        r = self.rules
        now = self.clock()
        req_hash = hashlib.sha256(json.dumps([kind, game_id, units, allow_partial]).encode()).hexdigest()

        with closing(self._conn()) as conn, tx(conn):
            self._wallet(conn, wallet_id)
            replayed = self._replay(conn, wallet_id, idem_key, req_hash)
            if replayed is not None:
                return replayed

            self._release_due(conn, wallet_id, now)
            g = self._game(conn, game_id)

            # --- eligibility: links, cooldown, cap ---
            mine = self._check_eligible(conn, wallet_id, now, [game_id])[game_id]
            if r.cap_days is not None and units > r.cap_days * g["income_ref"]:
                raise CapExceeded(f"max {int(r.cap_days * g['income_ref'])} units per conversion",
                                  max_units=int(r.cap_days * g["income_ref"]))

            cur = conn.execute("INSERT INTO transfers(kind, wallet_id, game_id, idem_key, request_hash, created_at) "
                               "VALUES (?,?,?,?,?,?)", (kind, wallet_id, game_id, idem_key, req_hash, now))
            tid = cur.lastrowid
            rate = g["rate"]
            bid, ask = spread_prices(rate, r.fee)
            asset = f"G:{game_id}"
            wa, wl = f"w:{wallet_id}:ut", f"w:{wallet_id}:ut_locked"
            response: dict = {"transfer_id": tid, "kind": kind, "wallet_id": wallet_id, "game_id": game_id,
                              "rate": rate, "replayed": False}

            if kind == "sell":
                gross = math.ceil(units * rate * UT_SCALE - 1e-9)
                gain = math.floor(units * bid * UT_SCALE + 1e-9)
                fee = gross - gain
                to_account = wl if r.lock_days > 0 else wa
                self._post(conn, tid, [
                    (f"sys:g:{game_id}:ext", asset, -units), (f"sys:g:{game_id}:burned", asset, units),
                    ("sys:ut:issuer", "UT", -gross), (to_account, "UT", gain), ("sys:ut:fee_sink", "UT", fee)])
                unlock_at = None
                if r.lock_days > 0:
                    unlock_at = now + r.lock_days * DAY
                    conn.execute("INSERT INTO locks(wallet_id, amount, unlock_at) VALUES (?,?,?)",
                                 (wallet_id, gain, unlock_at))
                response.update(units=units, ut_received=gain / UT_SCALE, fee_ut=fee / UT_SCALE,
                                locked_until=unlock_at)
            else:
                budget = self._budget_units(g["faucet_ema"])
                if budget is not None:
                    remaining = max(budget - self._import_used(conn, game_id, now), 0)
                    if units > remaining:
                        if allow_partial and remaining > 0:
                            units = remaining
                        else:
                            raise ImportBudgetExceeded(f"daily import budget for {game_id!r} has "
                                                       f"{remaining} units left", remaining=remaining)
                cost = math.ceil(units * ask * UT_SCALE - 1e-9)
                gross = math.floor(units * rate * UT_SCALE + 1e-9)
                fee = cost - gross
                self._post(conn, tid, [
                    (wa, "UT", -cost), ("sys:ut:issuer", "UT", gross), ("sys:ut:fee_sink", "UT", fee),
                    (f"sys:g:{game_id}:ext", asset, units), (f"sys:g:{game_id}:minted", asset, -units)])
                conn.execute("INSERT INTO import_usage(game_id, day, units) VALUES (?,?,?) "
                             "ON CONFLICT(game_id, day) DO UPDATE SET units = units + excluded.units",
                             (game_id, int(now // DAY), units))
                order = {"order_id": tid, "game_id": game_id, "game_account_id": mine["game_account_id"],
                         "units": units, "issued_at": now}
                order["signature"] = _sign(g["secret"], order)
                response.update(units=units, ut_spent=cost / UT_SCALE, fee_ut=fee / UT_SCALE, mint_order=order)

            conn.execute("UPDATE wallets SET last_convert_at=? WHERE id=?", (now, wallet_id))
            conn.execute("UPDATE transfers SET response=? WHERE id=?", (json.dumps(response), tid))
            return response

    # ------------------------------------------------------------------ swap
    def _swap_amounts(self, src: sqlite3.Row, dst: sqlite3.Row, units_out: int) -> dict:
        """Smallest source amount that pays for ``units_out`` of the destination currency, in integer micro-UT."""
        fee = self.rules.fee
        _, ask_dst = spread_prices(dst["rate"], fee)
        bid_src, _ = spread_prices(src["rate"], fee)
        cost = math.ceil(units_out * ask_dst * UT_SCALE - 1e-9)           # micro-UT the buy leg needs
        units_in = max(1, math.ceil(cost / (bid_src * UT_SCALE) - 1e-9))
        while math.floor(units_in * bid_src * UT_SCALE + 1e-9) < cost:    # guard against float rounding
            units_in += 1
        gross_sell = math.ceil(units_in * src["rate"] * UT_SCALE - 1e-9)
        gain = math.floor(units_in * bid_src * UT_SCALE + 1e-9)
        gross_buy = math.floor(units_out * dst["rate"] * UT_SCALE + 1e-9)
        return {"units_in": units_in, "units_out": units_out, "cost": cost, "gain": gain,
                "gross_sell": gross_sell, "gross_buy": gross_buy}

    def quote_swap(self, from_game: str, to_game: str, units_out: int) -> dict:
        """How much of ``from_game``'s currency a swap into ``units_out`` of ``to_game``'s currency costs."""
        if isinstance(units_out, bool) or not isinstance(units_out, int) or units_out <= 0:
            raise InvalidRequest("units must be a positive integer")
        if from_game == to_game:
            raise InvalidRequest("a swap needs two different games")
        with closing(self._conn()) as conn:
            src, dst = self._game(conn, from_game), self._game(conn, to_game)
        a = self._swap_amounts(src, dst, units_out)
        return {"from_game": from_game, "to_game": to_game, "units_in": a["units_in"], "units_out": units_out,
                "fee_ut": (a["gross_sell"] - a["gross_buy"]) / UT_SCALE}

    def swap(self, wallet_id: str, from_game: str, to_game: str, units_out: int, idem_key: str) -> dict:
        """Game A currency -> game B currency in one atomic step; the UT never reaches the wallet.

        The caller asks for ``units_out`` of the destination currency. The ledger works out the smallest source
        amount that pays for it (``units_in``, which the source game must already have deducted) and returns a
        signed mint order for the destination game. Cooldown, links, the per-conversion cap (on the source side)
        and the import budget (on the destination side) all apply. Because no UT is ever held, there is no UT
        lock and nothing is left over; rounding dust goes to the fee sink.
        """
        if isinstance(units_out, bool) or not isinstance(units_out, int) or units_out <= 0:
            raise InvalidRequest("units must be a positive integer")
        if from_game == to_game:
            raise InvalidRequest("a swap needs two different games")
        if not idem_key or len(idem_key) > 128:
            raise InvalidRequest("idempotency key is required (max 128 chars)")
        r, now = self.rules, self.clock()
        req_hash = hashlib.sha256(json.dumps(["swap", from_game, to_game, units_out]).encode()).hexdigest()

        with closing(self._conn()) as conn, tx(conn):
            self._wallet(conn, wallet_id)
            replayed = self._replay(conn, wallet_id, idem_key, req_hash)
            if replayed is not None:
                return replayed
            src, dst = self._game(conn, from_game), self._game(conn, to_game)
            links = self._check_eligible(conn, wallet_id, now, [from_game, to_game], r.swap_cooldown_days)
            a = self._swap_amounts(src, dst, units_out)
            if r.cap_days is not None and a["units_in"] > r.cap_days * src["income_ref"]:
                raise CapExceeded(f"max {int(r.cap_days * src['income_ref'])} units per conversion",
                                  max_units=int(r.cap_days * src["income_ref"]))
            budget = self._budget_units(dst["faucet_ema"])
            if budget is not None:
                remaining = max(budget - self._import_used(conn, to_game, now), 0)
                if units_out > remaining:
                    raise ImportBudgetExceeded(f"daily import budget for {to_game!r} has {remaining} units left",
                                               remaining=remaining)

            cur = conn.execute("INSERT INTO transfers(kind, wallet_id, game_id, idem_key, request_hash, created_at) "
                               "VALUES ('swap',?,?,?,?,?)", (wallet_id, from_game, idem_key, req_hash, now))
            tid = cur.lastrowid
            fees_and_dust = a["gross_sell"] - a["gross_buy"]               # everything the sink keeps
            self._post(conn, tid, [
                (f"sys:g:{from_game}:ext", f"G:{from_game}", -a["units_in"]),
                (f"sys:g:{from_game}:burned", f"G:{from_game}", a["units_in"]),
                ("sys:ut:issuer", "UT", a["gross_buy"] - a["gross_sell"]),
                ("sys:ut:fee_sink", "UT", fees_and_dust),
                (f"sys:g:{to_game}:ext", f"G:{to_game}", units_out),
                (f"sys:g:{to_game}:minted", f"G:{to_game}", -units_out)])
            conn.execute("INSERT INTO import_usage(game_id, day, units) VALUES (?,?,?) "
                         "ON CONFLICT(game_id, day) DO UPDATE SET units = units + excluded.units",
                         (to_game, int(now // DAY), units_out))
            order = {"order_id": tid, "game_id": to_game, "game_account_id": links[to_game]["game_account_id"],
                     "units": units_out, "issued_at": now}
            order["signature"] = _sign(dst["secret"], order)
            response = {"transfer_id": tid, "kind": "swap", "wallet_id": wallet_id, "from_game": from_game,
                        "to_game": to_game, "units_in": a["units_in"], "units_out": units_out,
                        "fee_ut": fees_and_dust / UT_SCALE, "mint_order": order, "replayed": False}
            conn.execute("UPDATE wallets SET last_convert_at=? WHERE id=?", (now, wallet_id))
            conn.execute("UPDATE transfers SET response=? WHERE id=?", (json.dumps(response), tid))
            return response

    # ------------------------------------------------------------------ reads
    def wallet_state(self, wallet_id: str) -> dict:
        now = self.clock()
        with closing(self._conn()) as conn, tx(conn):
            w = self._wallet(conn, wallet_id)
            self._release_due(conn, wallet_id, now)
            avail = self._balance(conn, f"w:{wallet_id}:ut")
            locked = self._balance(conn, f"w:{wallet_id}:ut_locked")
            links = [dict(x) for x in conn.execute(
                "SELECT game_id, game_account_id FROM links WHERE wallet_id=?", (wallet_id,))]
        nxt = None if w["last_convert_at"] is None else w["last_convert_at"] + self.rules.cooldown_days * DAY
        return {"wallet_id": wallet_id, "ut_available": avail / UT_SCALE, "ut_locked": locked / UT_SCALE,
                "links": links, "last_convert_at": w["last_convert_at"],
                "next_convert_at": nxt if nxt is not None and nxt > now else None}

    def game_report(self, game_id: str) -> dict:
        with closing(self._conn()) as conn:
            g = self._game(conn, game_id)
            minted = -self._balance(conn, f"sys:g:{game_id}:minted")
            burned = self._balance(conn, f"sys:g:{game_id}:burned")
        return {"game_id": game_id, "minted_units": minted, "burned_units": burned,
                "net_units": minted - burned, "rate": g["rate"], "rate_vs_nominal": g["rate"] / g["nominal"]}

    def system_report(self) -> dict:
        with closing(self._conn()) as conn:
            issuer = self._balance(conn, "sys:ut:issuer")
            fees = self._balance(conn, "sys:ut:fee_sink")
            held = conn.execute("SELECT COALESCE(SUM(b.balance),0) s FROM balances b JOIN accounts a ON a.id=b.account_id "
                                "WHERE b.account_id LIKE 'w:%'").fetchone()["s"]
        return {"ut_in_wallets": held / UT_SCALE, "ut_issued_net": -issuer / UT_SCALE,
                "ut_fees_collected": fees / UT_SCALE}

    # ------------------------------------------------------------------ audit
    def verify_integrity(self) -> dict:
        """Recompute everything from the immutable entries and compare with the stored state."""
        problems: list[str] = []
        with closing(self._conn()) as conn:
            for row in conn.execute("SELECT transfer_id, asset, SUM(amount) s FROM entries "
                                    "GROUP BY transfer_id, asset HAVING s != 0"):
                problems.append(f"transfer {row['transfer_id']} unbalanced in {row['asset']} by {row['s']}")
            for row in conn.execute("SELECT b.account_id, b.balance, COALESCE(SUM(e.amount),0) s FROM balances b "
                                    "LEFT JOIN entries e ON e.account_id=b.account_id GROUP BY b.account_id "
                                    "HAVING b.balance != s"):
                problems.append(f"balance drift on {row['account_id']}: stored {row['balance']} vs entries {row['s']}")
            for row in conn.execute("SELECT a.id, b.balance FROM accounts a JOIN balances b ON b.account_id=a.id "
                                    "WHERE a.allow_negative=0 AND b.balance<0"):
                problems.append(f"negative balance on {row['id']}: {row['balance']}")
            for row in conn.execute("SELECT e.id FROM entries e JOIN accounts a ON a.id=e.account_id "
                                    "WHERE e.asset != a.asset"):
                problems.append(f"entry {row['id']} posted to an account of a different asset")
            for row in conn.execute("SELECT asset, SUM(b.balance) s FROM balances b JOIN accounts a ON a.id=b.account_id "
                                    "GROUP BY asset HAVING s != 0"):
                problems.append(f"asset {row['asset']} does not net to zero: {row['s']}")
            locked = {r["wallet_id"]: int(r["s"]) for r in conn.execute(
                "SELECT wallet_id, SUM(amount) s FROM locks WHERE released=0 GROUP BY wallet_id")}
            for row in conn.execute("SELECT id FROM wallets"):
                bal = self._balance(conn, f"w:{row['id']}:ut_locked")
                if bal != locked.get(row["id"], 0):
                    problems.append(f"locked balance of wallet {row['id']} ({bal}) != open locks ({locked.get(row['id'], 0)})")
            n_transfers = conn.execute("SELECT COUNT(*) c FROM transfers").fetchone()["c"]
            n_entries = conn.execute("SELECT COUNT(*) c FROM entries").fetchone()["c"]
        return {"ok": not problems, "problems": problems, "transfers": n_transfers, "entries": n_entries}
