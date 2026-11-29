import pytest
from fastapi.testclient import TestClient

from crossgame_ut.ledger import LedgerService, verify_order
from crossgame_ut.ledger.api import create_app

ADMIN = {"X-Admin-Key": "test-admin"}


@pytest.fixture
def client(tmp_path, clock):
    svc = LedgerService(str(tmp_path / "api.db"), clock=clock)
    return TestClient(create_app(service=svc, admin_key="test-admin"))


def _bootstrap(client):
    keys = {}
    for gid, nominal, target, income in (("A", 0.005, 5000, 1000), ("B", 0.08, 250, 50)):
        r = client.post("/games", headers=ADMIN, json=dict(game_id=gid, name=gid, nominal=nominal,
                                                           target_supply=target, income_ref=income))
        assert r.status_code == 201
        keys[gid] = r.json()["secret"]
    client.post("/games/A/snapshot", headers={"X-Game-Key": keys["A"]}, json=dict(day=0, supply_per_player=5000, daily_faucet=4000))
    client.post("/games/B/snapshot", headers={"X-Game-Key": keys["B"]}, json=dict(day=0, supply_per_player=250, daily_faucet=200))
    assert client.post("/wallets", json={"wallet_id": "w1"}).status_code == 201
    for gid in "AB":
        assert client.post("/wallets/w1/links", json=dict(game_id=gid, game_account_id=f"{gid.lower()}1")).status_code == 201
    return keys


def test_full_conversion_flow_over_http(client, clock):
    keys = _bootstrap(client)
    sell = client.post("/wallets/w1/sell", headers={"X-Game-Key": keys["A"]},
                       json=dict(game_id="A", units=2000, idempotency_key="s1"))
    assert sell.status_code == 200 and sell.json()["ut_received"] == pytest.approx(9.75)
    clock.advance(days=3)
    buy = client.post("/wallets/w1/buy", headers={"X-Game-Key": keys["B"]},
                      json=dict(game_id="B", units=10, idempotency_key="b1"))
    assert buy.status_code == 200
    assert verify_order(keys["B"], buy.json()["mint_order"])
    assert client.get("/audit/integrity", headers=ADMIN).json()["ok"] is True
    assert client.get("/games/B/report").json()["minted_units"] == 10


def test_rules_surface_as_http_errors(client):
    keys = _bootstrap(client)
    h = {"X-Game-Key": keys["A"]}
    client.post("/wallets/w1/sell", headers=h, json=dict(game_id="A", units=500, idempotency_key="k1"))
    r = client.post("/wallets/w1/sell", headers=h, json=dict(game_id="A", units=500, idempotency_key="k2"))
    assert r.status_code == 429 and r.json()["error"] == "cooldown_active"
    r = client.post("/wallets/w1/sell", headers=h, json=dict(game_id="A", units=999_999, idempotency_key="k3"))
    assert r.status_code in (422, 429)


def test_auth_is_required(client):
    keys = _bootstrap(client)
    body = dict(game_id="A", units=10, idempotency_key="k")
    assert client.post("/wallets/w1/sell", json=body).status_code == 401
    assert client.post("/wallets/w1/sell", headers={"X-Game-Key": keys["B"]}, json=body).status_code == 401
    assert client.post("/games", json=dict(game_id="Z", name="Z", nominal=1, target_supply=1, income_ref=1)).status_code == 401
    assert client.get("/audit/integrity").status_code == 401


def test_validation_and_not_found(client):
    _bootstrap(client)
    assert client.get("/wallets/nope").status_code == 404
    keys = {"A": "x"}
    r = client.post("/wallets/w1/sell", headers={"X-Game-Key": keys["A"]}, json=dict(game_id="A", units=-1, idempotency_key="k"))
    assert r.status_code == 422
    assert client.get("/health").json() == {"status": "ok"}


def test_quote_exposes_spread_and_budget(client):
    _bootstrap(client)
    q = client.get("/games/B/quote").json()
    assert q["bid"] < q["rate"] < q["ask"]
    assert q["import_budget_today"] == 20


def test_swap_over_http(client, clock):
    keys = _bootstrap(client)
    q = client.get("/swap/quote", params=dict(from_game="A", to_game="B", units=10))
    assert q.status_code == 200
    r = client.post("/wallets/w1/swap", headers={"X-Game-Key": keys["A"]},
                    json=dict(from_game="A", to_game="B", units=10, idempotency_key="sw1"))
    assert r.status_code == 200 and r.json()["units_in"] == q.json()["units_in"]
    assert verify_order(keys["B"], r.json()["mint_order"])
    denied = client.post("/wallets/w1/swap", headers={"X-Game-Key": keys["B"]},     # not the source game's key
                         json=dict(from_game="A", to_game="B", units=5, idempotency_key="sw2"))
    assert denied.status_code == 401
    again = client.post("/wallets/w1/swap", headers={"X-Game-Key": keys["A"]},
                        json=dict(from_game="A", to_game="B", units=5, idempotency_key="sw3"))
    assert again.status_code == 429 or again.json()["error"] == "cooldown_active"
    assert client.get("/audit/integrity", headers=ADMIN).json()["ok"] is True
