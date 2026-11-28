"""FastAPI app for the demo: serves the page and a small JSON API around two ``World`` instances."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from ..ledger.errors import LedgerError
from .world import DemoError, World, run_attack

STATIC = Path(__file__).parent / "static"


class ModeIn(BaseModel):
    mode: str = "controlled"


class ConvertIn(ModeIn):
    game: str
    units: int = Field(gt=0)


class CompareIn(BaseModel):
    n_bots: int = Field(default=20, ge=1, le=100)
    days: int = Field(default=14, ge=1, le=30)


def create_demo_app() -> FastAPI:
    app = FastAPI(title="CrossGame-UT demo")
    worlds: dict[str, World] = {}

    def world(mode: str) -> World:
        if mode not in worlds:
            worlds[mode] = World(mode)
        return worlds[mode]

    @app.exception_handler(LedgerError)
    async def _ledger_error(_: Request, exc: LedgerError):
        return JSONResponse(status_code=exc.status, content={"error": exc.code, "message": str(exc)})

    @app.exception_handler(DemoError)
    async def _demo_error(_: Request, exc: DemoError):
        return JSONResponse(status_code=exc.status, content={"error": exc.code, "message": str(exc)})

    def guarded(mode: str, fn):
        w = world(mode)
        try:
            fn(w)
        except (LedgerError, DemoError) as exc:
            w.note_error(exc)
            raise
        return w.state()

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/state")
    def state(mode: str = "controlled"):
        return world(mode).state()

    @app.post("/api/play")
    def play(body: ModeIn):
        return guarded(body.mode, lambda w: w.play_day())

    @app.post("/api/next-day")
    def next_day(body: ModeIn):
        return guarded(body.mode, lambda w: w.next_day())

    @app.post("/api/sell")
    def sell(body: ConvertIn):
        return guarded(body.mode, lambda w: w.sell("you", body.game, body.units))

    @app.post("/api/buy")
    def buy(body: ConvertIn):
        return guarded(body.mode, lambda w: w.buy("you", body.game, body.units))

    @app.post("/api/reset")
    def reset(body: ModeIn):
        worlds.pop(body.mode, None)
        return world(body.mode).state()

    @app.post("/api/compare")
    def compare(body: CompareIn):
        naive = run_attack("naive", body.n_bots, body.days)
        controlled = run_attack("controlled", body.n_bots, body.days)
        cut = 100 * (1 - controlled["value_rs"] / naive["value_rs"]) if naive["value_rs"] else 0.0
        return {"naive": naive, "controlled": controlled, "reduction_pct": round(cut, 1),
                "n_bots": body.n_bots, "days": body.days}

    return app
