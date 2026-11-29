"""FastAPI app for the demo. Stateless: the browser keeps the list of actions and the server replays them.

That makes it safe on serverless hosts (no shared memory between requests) and keeps every state
transition running through the real ledger.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from ..ledger.errors import LedgerError
from .world import DemoError, apply, replay, run_attack

STATIC = Path(__file__).parent / "static"
MAX_HISTORY = 300


class ActionIn(BaseModel):
    type: Literal["play", "next_day", "sell", "buy", "swap"]
    game: Literal["quest", "arena"] | None = None
    units: int | None = Field(default=None, gt=0, le=10**9)


class StepIn(BaseModel):
    mode: Literal["controlled", "naive"] = "controlled"
    history: list[ActionIn] = Field(default_factory=list, max_length=MAX_HISTORY)
    action: ActionIn | None = None


class CompareIn(BaseModel):
    n_bots: int = Field(default=20, ge=1, le=40)      # cost grows with bots x days; capped for serverless
    days: int = Field(default=14, ge=1, le=20)


def create_demo_app() -> FastAPI:
    app = FastAPI(title="CrossGame-UT demo")

    @app.exception_handler(DemoError)
    async def _demo_error(_: Request, exc: DemoError):
        return JSONResponse(status_code=exc.status, content={"error": exc.code, "message": str(exc)})

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.post("/api/step")
    def step(body: StepIn):
        """Replay ``history``, then try ``action``. A refused action is reported, not stored."""
        w = replay(body.mode, [a.model_dump(exclude_none=True) for a in body.history])
        try:
            accepted, error = True, None
            if body.action is not None:
                try:
                    apply(w, body.action.model_dump(exclude_none=True))
                except (LedgerError, DemoError) as exc:
                    w.note_error(exc)
                    accepted, error = False, {"error": exc.code, "message": str(exc)}
            return {"state": w.state(), "accepted": accepted, "error": error}
        finally:
            w.close()

    @app.post("/api/compare")
    def compare(body: CompareIn):
        naive = run_attack("naive", body.n_bots, body.days)
        controlled = run_attack("controlled", body.n_bots, body.days)
        cut = 100 * (1 - controlled["value_rs"] / naive["value_rs"]) if naive["value_rs"] else 0.0
        return {"naive": naive, "controlled": controlled, "reduction_pct": round(cut, 1),
                "n_bots": body.n_bots, "days": body.days}

    return app
