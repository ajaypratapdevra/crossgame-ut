import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from crossgame_ut.demo.app import MAX_HISTORY, create_demo_app
from crossgame_ut.demo.world import World, replay, run_attack
from crossgame_ut.ledger.errors import CooldownActive

PLAY = {"type": "play"}
NEXT = {"type": "next_day"}
SELL = {"type": "sell", "game": "quest", "units": 1000}


@pytest.fixture
def client():
    return TestClient(create_demo_app())


def step(client, mode, history, action=None):
    r = client.post("/api/step", json={"mode": mode, "history": history, "action": action})
    assert r.status_code == 200, r.text
    return r.json()


def test_page_and_health(client):
    assert "CrossGame-UT" in client.get("/").text
    assert client.get("/health").json() == {"status": "ok"}


def test_fresh_state_needs_no_history(client):
    s = step(client, "controlled", [])["state"]
    assert s["day"] == 0 and s["integrity"] is True
    assert s["games"]["quest"]["balance"] == 5000 and s["ut_available"] == 0


def test_controlled_flow_over_stateless_calls(client):
    history = []
    for action in (PLAY, SELL):
        out = step(client, "controlled", history, action)
        assert out["accepted"]
        history.append(action)
    assert out["state"]["ut_locked"] == pytest.approx(4.875)

    blocked = step(client, "controlled", history, {"type": "sell", "game": "quest", "units": 100})
    assert blocked["accepted"] is False and blocked["error"]["error"] == "cooldown_active"
    assert blocked["state"]["log"][0]["kind"] == "err"            # shown to the player this once

    for _ in range(3):
        history.append(NEXT)
    bought = step(client, "controlled", history, {"type": "buy", "game": "arena", "units": 5})
    assert bought["accepted"] and bought["state"]["integrity"] is True
    assert bought["state"]["ut_available"] < 4.875                # UT was spent


def test_refused_action_leaves_state_exactly_unchanged(client):
    history = [PLAY, SELL]
    before = step(client, "controlled", history)["state"]
    out = step(client, "controlled", history, {"type": "sell", "game": "quest", "units": 100})
    assert not out["accepted"]
    after = step(client, "controlled", history)["state"]
    assert {k: after[k] for k in ("games", "ut_available", "ut_locked", "day")} == \
           {k: before[k] for k in ("games", "ut_available", "ut_locked", "day")}


def test_replay_is_deterministic():
    history = [PLAY, SELL, NEXT, PLAY, NEXT, NEXT, NEXT, {"type": "buy", "game": "arena", "units": 4}]
    a, b = replay("controlled", history), replay("controlled", history)
    try:
        assert a.state()["games"] == b.state()["games"]
        assert a.state()["ut_available"] == b.state()["ut_available"]
        assert a.state()["day"] == b.state()["day"] == 4
    finally:
        a.close()
        b.close()


def test_naive_mode_has_no_controls(client):
    history = [SELL]
    out = step(client, "naive", history, SELL)
    assert out["accepted"] and out["state"]["ut_locked"] == 0     # no cooldown, no lock


def test_input_validation(client):
    bad_units = client.post("/api/step", json={"mode": "naive", "history": [], "action": {**SELL, "units": 0}})
    assert bad_units.status_code == 422
    bad_mode = client.post("/api/step", json={"mode": "chaos", "history": []})
    assert bad_mode.status_code == 422
    too_long = client.post("/api/step", json={"mode": "naive", "history": [PLAY] * (MAX_HISTORY + 1)})
    assert too_long.status_code == 422
    missing = client.post("/api/step", json={"mode": "naive", "history": [], "action": {"type": "sell"}})
    assert missing.status_code == 200 and missing.json()["accepted"] is False


def test_cannot_sell_more_than_you_have(client):
    out = step(client, "naive", [], {"type": "sell", "game": "quest", "units": 10**8})
    assert out["accepted"] is False


def test_requests_do_not_leak_temp_directories(client):
    tmp = Path(tempfile.gettempdir())
    before = {p.name for p in tmp.glob("ut-demo-*")}
    step(client, "controlled", [PLAY, SELL, NEXT], PLAY)
    client.post("/api/compare", json={"n_bots": 3, "days": 3})
    after = {p.name for p in tmp.glob("ut-demo-*")}
    assert after == before


def test_refused_sell_refunds_the_player():
    w = World("controlled")
    try:
        before = w.bal["quest"]["you"]
        w.sell("you", "quest", 1000)
        with pytest.raises(CooldownActive):
            w.sell("you", "quest", 500)
        assert w.bal["quest"]["you"] == before - 1000             # the failed attempt cost nothing
    finally:
        w.close()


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


def test_attack_size_is_capped(client):
    assert client.post("/api/compare", json={"n_bots": 41, "days": 10}).status_code == 422
    assert client.post("/api/compare", json={"n_bots": 10, "days": 21}).status_code == 422


def test_swap_is_one_step_and_leaves_no_ut(client):
    history = [PLAY, PLAY, PLAY]
    out = step(client, "controlled", history, {"type": "swap", "game": "arena", "units": 5})
    assert out["accepted"]
    st = out["state"]
    assert st["ut_available"] == 0 and st["ut_locked"] == 0 and st["integrity"] is True
    before = step(client, "controlled", history)["state"]["games"]
    assert st["games"]["arena"]["balance"] == before["arena"]["balance"] + 5
    assert st["games"]["quest"]["balance"] < before["quest"]["balance"]
    history.append({"type": "swap", "game": "arena", "units": 5})
    blocked = step(client, "controlled", history, {"type": "swap", "game": "arena", "units": 5})
    assert blocked["accepted"] is False and blocked["error"]["error"] == "cooldown_active"


def test_swap_needs_enough_balance(client):
    out = step(client, "naive", [], {"type": "swap", "game": "quest", "units": 10**6})
    assert out["accepted"] is False
