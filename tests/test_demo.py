import pytest
from fastapi.testclient import TestClient

from crossgame_ut.demo.app import create_demo_app
from crossgame_ut.demo.world import World, run_attack
from crossgame_ut.ledger.errors import CooldownActive


@pytest.fixture
def client():
    return TestClient(create_demo_app())


def test_page_is_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "CrossGame-UT" in r.text


def test_controlled_player_flow_cooldown_lock_and_signed_mint(client):
    client.post("/api/reset", json={"mode": "controlled"})
    client.post("/api/play", json={"mode": "controlled"})
    sold = client.post("/api/sell", json={"mode": "controlled", "game": "quest", "units": 1000})
    assert sold.status_code == 200
    s = sold.json()
    assert s["ut_locked"] == pytest.approx(4.875) and s["games"]["quest"]["balance"] >= 4000
    blocked = client.post("/api/sell", json={"mode": "controlled", "game": "quest", "units": 100})
    assert blocked.status_code == 429 and blocked.json()["error"] == "cooldown_active"
    for _ in range(3):
        client.post("/api/next-day", json={"mode": "controlled"})
    bought = client.post("/api/buy", json={"mode": "controlled", "game": "arena", "units": 5})
    assert bought.status_code == 200 and bought.json()["integrity"] is True


def test_refused_sell_refunds_the_player():
    w = World("controlled")
    before = w.bal["quest"]["you"]
    w.sell("you", "quest", 1000)
    with pytest.raises(CooldownActive):
        w.sell("you", "quest", 500)                      # cooldown
    assert w.bal["quest"]["you"] == before - 1000        # the failed attempt did not cost the player


def test_cannot_sell_more_than_you_have(client):
    r = client.post("/api/sell", json={"mode": "naive", "game": "quest", "units": 10**9})
    assert r.status_code == 400


def test_naive_mode_has_no_controls(client):
    client.post("/api/reset", json={"mode": "naive"})
    client.post("/api/sell", json={"mode": "naive", "game": "quest", "units": 1000})
    again = client.post("/api/sell", json={"mode": "naive", "game": "quest", "units": 1000})
    assert again.status_code == 200                      # no cooldown, no cap
    assert again.json()["ut_locked"] == 0                # no lock


def test_attack_comparison_shows_controls_work():
    naive = run_attack("naive", 10, 10)
    ctrl = run_attack("controlled", 10, 10)
    assert naive["value_rs"] > 10 * ctrl["value_rs"]
    assert naive["integrity"] and ctrl["integrity"]
    assert "cooldown_active" in ctrl["blocked"]


def test_compare_endpoint(client):
    r = client.post("/api/compare", json={"n_bots": 8, "days": 8})
    assert r.status_code == 200
    body = r.json()
    assert body["reduction_pct"] > 80
    assert len(body["naive"]["daily_value_rs"]) == 8
