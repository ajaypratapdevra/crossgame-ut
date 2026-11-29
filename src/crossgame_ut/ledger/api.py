"""HTTP API (FastAPI). Game servers authenticate with ``X-Game-Key``; admin calls with ``X-Admin-Key``."""

from __future__ import annotations

import hmac
import os
from collections.abc import Callable

from fastapi import Body, FastAPI, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .errors import LedgerError, Unauthorized
from .service import LedgerService, Rules


class GameIn(BaseModel):
    game_id: str
    name: str
    nominal: float = Field(gt=0, description="UT per unit of game currency when the economy is healthy")
    target_supply: float = Field(gt=0, description="healthy balance per active player")
    income_ref: float = Field(gt=0, description="typical daily earn per player; the unit for conversion caps")


class WalletIn(BaseModel):
    wallet_id: str | None = None


class LinkIn(BaseModel):
    game_id: str
    game_account_id: str


class SnapshotIn(BaseModel):
    day: int = Field(ge=0)
    supply_per_player: float = Field(ge=0)
    daily_faucet: float = Field(ge=0)


class ConvertIn(BaseModel):
    game_id: str
    units: int = Field(gt=0)
    idempotency_key: str = Field(min_length=1, max_length=128)
    allow_partial: bool = False


class SwapIn(BaseModel):
    from_game: str
    to_game: str
    units: int = Field(gt=0, description="how much of the destination currency to receive")
    idempotency_key: str = Field(min_length=1, max_length=128)


def create_app(db_path: str | None = None, rules: Rules | None = None, admin_key: str | None = None,
               clock: Callable[[], float] | None = None, service: LedgerService | None = None) -> FastAPI:
    svc = service or LedgerService(db_path or os.environ.get("UT_DB", "ut_ledger.db"), rules,
                                   *([clock] if clock else []))
    admin = admin_key or os.environ.get("UT_ADMIN_KEY", "dev-admin-key")
    app = FastAPI(title="Cross-game Universal Token Ledger", version="0.1.0")
    app.state.service = svc

    @app.exception_handler(LedgerError)
    async def _ledger_error(_: Request, exc: LedgerError):
        return JSONResponse(status_code=exc.status,
                            content={"error": exc.code, "message": str(exc), "details": exc.details})

    def require_admin(key: str | None) -> None:
        if not key or not hmac.compare_digest(key, admin):
            raise Unauthorized("invalid admin key")

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.post("/games", status_code=201)
    def register_game(body: GameIn, x_admin_key: str | None = Header(default=None)):
        require_admin(x_admin_key)
        return svc.register_game(body.game_id, body.name, body.nominal, body.target_supply, body.income_ref)

    @app.post("/games/{game_id}/snapshot")
    def snapshot(game_id: str, body: SnapshotIn, x_game_key: str | None = Header(default=None)):
        svc.authenticate_game(game_id, x_game_key)
        return svc.snapshot(game_id, body.day, body.supply_per_player, body.daily_faucet)

    @app.get("/games/{game_id}/quote")
    def quote(game_id: str):
        return svc.quote(game_id)

    @app.get("/games/{game_id}/report")
    def game_report(game_id: str):
        return svc.game_report(game_id)

    @app.post("/wallets", status_code=201)
    def create_wallet(body: WalletIn = Body(default_factory=WalletIn)):
        return svc.create_wallet(body.wallet_id)

    @app.post("/wallets/{wallet_id}/links", status_code=201)
    def link(wallet_id: str, body: LinkIn):
        return svc.link_account(wallet_id, body.game_id, body.game_account_id)

    @app.get("/wallets/{wallet_id}")
    def wallet(wallet_id: str):
        return svc.wallet_state(wallet_id)

    @app.post("/wallets/{wallet_id}/sell")
    def sell(wallet_id: str, body: ConvertIn, x_game_key: str | None = Header(default=None)):
        svc.authenticate_game(body.game_id, x_game_key)
        return svc.sell(wallet_id, body.game_id, body.units, body.idempotency_key)

    @app.post("/wallets/{wallet_id}/buy")
    def buy(wallet_id: str, body: ConvertIn, x_game_key: str | None = Header(default=None)):
        svc.authenticate_game(body.game_id, x_game_key)
        return svc.buy(wallet_id, body.game_id, body.units, body.idempotency_key, body.allow_partial)

    @app.get("/swap/quote")
    def swap_quote(from_game: str, to_game: str, units: int):
        return svc.quote_swap(from_game, to_game, units)

    @app.post("/wallets/{wallet_id}/swap")
    def swap(wallet_id: str, body: SwapIn, x_game_key: str | None = Header(default=None)):
        """Authenticated as the source game, which has already deducted the amount it will get quoted."""
        svc.authenticate_game(body.from_game, x_game_key)
        return svc.swap(wallet_id, body.from_game, body.to_game, body.units, body.idempotency_key)

    @app.get("/audit/integrity")
    def integrity(x_admin_key: str | None = Header(default=None)):
        require_admin(x_admin_key)
        return svc.verify_integrity()

    @app.get("/audit/system")
    def system(x_admin_key: str | None = Header(default=None)):
        require_admin(x_admin_key)
        return svc.system_report()

    return app
