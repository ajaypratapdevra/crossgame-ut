import pytest

from crossgame_ut.ledger import LedgerService, Rules

DAY = 86_400.0


class FakeClock:
    def __init__(self, t: float = 1_000_000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, days: float = 0.0, seconds: float = 0.0) -> None:
        self.t += days * DAY + seconds


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def make_service(tmp_path, clock):
    counter = {"n": 0}

    def _make(rules: Rules | None = None) -> LedgerService:
        counter["n"] += 1
        return LedgerService(str(tmp_path / f"ledger{counter['n']}.db"), rules, clock)

    return _make


@pytest.fixture
def world(make_service):
    """Two registered games with a first snapshot, plus one wallet linked to both."""
    svc = make_service()
    a = svc.register_game("A", "Alpha", nominal=0.005, target_supply=5000, income_ref=1000)
    b = svc.register_game("B", "Beta", nominal=0.08, target_supply=250, income_ref=50)
    svc.snapshot("A", 0, 5000, 4000)     # faucet 4000/day -> import budget 400 units/day
    svc.snapshot("B", 0, 250, 200)       # faucet 200/day  -> import budget 20 units/day
    svc.create_wallet("w1")
    svc.link_account("w1", "A", "a1")
    svc.link_account("w1", "B", "b1")
    return svc, {"A": a["secret"], "B": b["secret"]}
