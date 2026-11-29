"""Client library for game servers talking to the ledger over HTTP. Standard library only.

A game server never trusts a client and never mints currency on its own. The safe patterns are built in:

* **sell** (game currency -> UT): deduct first, ask the ledger, refund if the ledger refuses.
* **buy** (UT -> game currency): the ledger answers with a signed mint order; the SDK checks the signature
  before it lets you grant anything.
* **swap** (currency A -> currency B): the source game deducts and calls the ledger; the *destination* game
  redeems the returned order with :meth:`GameServerClient.redeem`.
* Every money call carries an idempotency key and is retried with the **same** key if the network drops,
  so a lost response can never charge a player twice.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from typing import Any

from .ledger.service import verify_order

Transport = Callable[[str, str, dict[str, str], dict | None], "tuple[int, dict]"]
Order = dict[str, Any]


class UTError(Exception):
    """The ledger refused a request. ``code`` is stable (``cooldown_active``, ``cap_exceeded``, ...)."""

    def __init__(self, status: int, code: str, message: str, details: dict | None = None):
        super().__init__(f"{code}: {message}")
        self.status, self.code, self.message, self.details = status, code, message, details or {}


class TransportError(Exception):
    """The request may or may not have reached the ledger (timeout, connection reset)."""


class UnknownOutcome(Exception):
    """A money call could not be confirmed after retries. Do NOT refund; reconcile with ``idempotency_key``."""

    def __init__(self, idempotency_key: str):
        super().__init__(f"outcome unknown for idempotency key {idempotency_key}; retry with the same key")
        self.idempotency_key = idempotency_key


def _urllib_transport(base_url: str, timeout: float) -> Transport:
    def send(method: str, path: str, headers: dict[str, str], body: dict | None) -> tuple[int, dict]:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(base_url.rstrip("/") + path, data=data, method=method,
                                     headers={"content-type": "application/json", **headers})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read() or b"{}")
            except ValueError:
                return exc.code, {}
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            raise TransportError(str(exc)) from exc

    return send


class GameServerClient:
    """One instance per game. ``game_key`` is the secret returned when the game was registered."""

    def __init__(self, base_url: str, game_id: str, game_key: str, *, admin_key: str | None = None,
                 transport: Transport | None = None, timeout: float = 10.0, retries: int = 2):
        self.game_id, self.game_key, self.admin_key, self.retries = game_id, game_key, admin_key, retries
        self._send = transport or _urllib_transport(base_url, timeout)

    # ------------------------------------------------------------------ plumbing
    def _call(self, method: str, path: str, body: dict | None = None, *, auth: str | None = None) -> dict:
        headers = {}
        if auth == "game":
            headers["X-Game-Key"] = self.game_key
        elif auth == "admin":
            if not self.admin_key:
                raise ValueError("this call needs admin_key")
            headers["X-Admin-Key"] = self.admin_key
        status, data = self._send(method, path, headers, body)
        if status >= 400:
            raise UTError(status, data.get("error", "http_error"), data.get("message", f"HTTP {status}"),
                          data.get("details"))
        return data

    def _money_call(self, path: str, body: dict, key: str) -> dict:
        """POST with the same idempotency key on every attempt; retry only when the outcome is unknown."""
        last: Exception | None = None
        for _ in range(self.retries + 1):
            try:
                return self._call("POST", path, {**body, "idempotency_key": key}, auth="game")
            except TransportError as exc:
                last = exc
            except UTError as exc:
                if exc.status not in (502, 503, 504):
                    raise
                last = exc
        raise UnknownOutcome(key) from last

    # ------------------------------------------------------------------ setup and daily reporting
    def register_game(self, name: str, nominal: float, target_supply: float, income_ref: float) -> dict:
        """Admin only. Returns the game's secret; store it, it is shown once."""
        return self._call("POST", "/games", dict(game_id=self.game_id, name=name, nominal=nominal,
                                                   target_supply=target_supply, income_ref=income_ref), auth="admin")

    def report_day(self, day: int, supply_per_player: float, daily_faucet: float) -> dict:
        """Send once a day: average currency held per active player and total currency earned that day."""
        return self._call("POST", f"/games/{self.game_id}/snapshot",
                          dict(day=day, supply_per_player=supply_per_player, daily_faucet=daily_faucet), auth="game")

    def create_wallet(self, wallet_id: str | None = None) -> dict:
        return self._call("POST", "/wallets", {"wallet_id": wallet_id} if wallet_id else {})

    def link_player(self, wallet_id: str, game_account_id: str) -> dict:
        """Attach this game's account for a player to their wallet (one account per game per wallet)."""
        return self._call("POST", f"/wallets/{wallet_id}/links", dict(game_id=self.game_id,
                                                                       game_account_id=game_account_id))

    # ------------------------------------------------------------------ reads
    def quote(self, game_id: str | None = None) -> dict:
        return self._call("GET", f"/games/{game_id or self.game_id}/quote")

    def wallet(self, wallet_id: str) -> dict:
        return self._call("GET", f"/wallets/{wallet_id}")

    def quote_swap(self, to_game: str, units: int) -> dict:
        """What a swap from this game into ``units`` of ``to_game``'s currency would cost."""
        return self._call("GET", f"/swap/quote?from_game={self.game_id}&to_game={to_game}&units={units}")

    # ------------------------------------------------------------------ conversions
    def sell(self, wallet_id: str, units: int, *, deduct: Callable[[int], None], refund: Callable[[int], None],
             idempotency_key: str | None = None) -> dict:
        """Game currency -> UT. ``deduct`` must raise if the player cannot afford it."""
        key = idempotency_key or uuid.uuid4().hex
        deduct(units)
        try:
            return self._money_call(f"/wallets/{wallet_id}/sell", dict(game_id=self.game_id, units=units), key)
        except UTError:
            refund(units)                       # the ledger said no, so nothing happened: give it back
            raise
        # UnknownOutcome propagates without a refund: the sell may have gone through.

    def buy(self, wallet_id: str, units: int, *, grant: Callable[[Order], None], allow_partial: bool = False,
            idempotency_key: str | None = None) -> dict:
        """UT -> game currency. ``grant(order)`` runs only after the signature checks out."""
        key = idempotency_key or uuid.uuid4().hex
        result = self._money_call(f"/wallets/{wallet_id}/buy",
                                  dict(game_id=self.game_id, units=units, allow_partial=allow_partial), key)
        self.redeem(result["mint_order"], grant)
        return result

    def swap(self, wallet_id: str, to_game: str, units_out: int, *, deduct: Callable[[int], None],
             refund: Callable[[int], None], idempotency_key: str | None = None) -> dict:
        """Source-game side of a swap. Deducts the quoted amount, calls the ledger, and returns the result.

        The result holds a mint order signed for ``to_game``. Hand it to that game's server, which grants the
        currency by calling :meth:`redeem` on its own client.
        """
        key = idempotency_key or uuid.uuid4().hex
        units_in = self.quote_swap(to_game, units_out)["units_in"]
        deduct(units_in)
        try:
            return self._money_call(f"/wallets/{wallet_id}/swap",
                                    dict(from_game=self.game_id, to_game=to_game, units=units_out), key)
        except UTError:
            refund(units_in)
            raise

    def redeem(self, order: Order, grant: Callable[[Order], None]) -> None:
        """Check a mint order really came from the ledger for this game, then grant it.

        ``grant`` must be idempotent on ``order["order_id"]``: an order can arrive twice (retries, replays).
        """
        if order.get("game_id") != self.game_id:
            raise ValueError(f"order is for game {order.get('game_id')!r}, not {self.game_id!r}")
        if not verify_order(self.game_key, order):
            raise ValueError("mint order signature is invalid; refusing to grant")
        grant(order)
