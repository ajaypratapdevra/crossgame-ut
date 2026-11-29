import pytest
from fastapi.testclient import TestClient

from crossgame_ut.ledger import LedgerService
from crossgame_ut.ledger.api import create_app
from crossgame_ut.sdk import GameServerClient, TransportError, UnknownOutcome, UTError

ADMIN = "sdk-admin"


class Fixture:
    def __init__(self, tmp_path, clock):
        self.svc = LedgerService(str(tmp_path / "sdk.db"), clock=clock)
        self.http = TestClient(create_app(service=self.svc, admin_key=ADMIN))
        self.fail_next = 0                              # responses to drop (the request still reaches the ledger)

    def transport(self, method, path, headers, body):
        r = self.http.request(method, path, headers=headers, json=body)
        if self.fail_next and method == "POST" and "/wallets/" in path and path.count("/") == 3:
            self.fail_next -= 1
            raise TransportError("response lost")
        return r.status_code, r.json()

    def client(self, game_id, key="", **kw):
        return GameServerClient("http://test", game_id, key, admin_key=ADMIN, transport=self.transport, **kw)


@pytest.fixture
def env(tmp_path, clock):
    f = Fixture(tmp_path, clock)
    quest, arena = f.client("quest"), f.client("arena")
    qk = quest.register_game("Quest Online", 0.005, 5000, 1000)["secret"]
    ak = arena.register_game("Arena Clash", 0.08, 250, 50)["secret"]
    quest, arena = f.client("quest", qk), f.client("arena", ak)
    quest.report_day(0, 5000, 4000)
    arena.report_day(0, 250, 200)
    quest.create_wallet("p1")
    quest.link_player("p1", "q-1")
    arena.link_player("p1", "a-1")
    return f, quest, arena


class Purse:
    """A stand-in for a game's own database."""
    def __init__(self, balance=0):
        self.balance, self.granted = balance, []

    def deduct(self, n):
        if n > self.balance:
            raise RuntimeError("not enough currency")
        self.balance -= n

    def refund(self, n):
        self.balance += n

    def grant(self, order):
        if order["order_id"] not in self.granted:          # idempotent on order_id, as the docs require
            self.granted.append(order["order_id"])
            self.balance += order["units"]


def test_sell_then_buy_through_the_sdk(env, clock):
    f, quest, arena = env
    gold, gems = Purse(5000), Purse()
    sold = quest.sell("p1", 1000, deduct=gold.deduct, refund=gold.refund)
    assert gold.balance == 4000 and sold["ut_received"] == pytest.approx(4.875)
    clock.advance(days=3)
    arena.buy("p1", 5, grant=gems.grant)
    assert gems.balance == 5
    assert f.svc.verify_integrity()["ok"]


def test_refused_sell_refunds_the_player(env):
    f, quest, _ = env
    gold = Purse(5000)
    quest.sell("p1", 1000, deduct=gold.deduct, refund=gold.refund)
    with pytest.raises(UTError) as err:
        quest.sell("p1", 500, deduct=gold.deduct, refund=gold.refund)       # cooldown
    assert err.value.code == "cooldown_active" and err.value.status == 429
    assert gold.balance == 4000                                             # the 500 came back


def test_lost_response_is_retried_with_the_same_key_and_charges_once(env):
    f, quest, _ = env
    gold = Purse(5000)
    f.fail_next = 1                                    # first response is lost after the ledger already acted
    result = quest.sell("p1", 1000, deduct=gold.deduct, refund=gold.refund)
    assert result["replayed"] is True                  # the retry hit the stored result
    assert f.svc.game_report("quest")["burned_units"] == 1000
    assert gold.balance == 4000


def test_unknown_outcome_never_refunds(env):
    f, quest, _ = env
    gold = Purse(5000)
    f.fail_next = 99
    with pytest.raises(UnknownOutcome) as err:
        quest.sell("p1", 1000, deduct=gold.deduct, refund=gold.refund)
    assert err.value.idempotency_key
    assert gold.balance == 4000                        # still deducted; the sell may have happened


def test_forged_or_misdirected_orders_are_not_granted(env, clock):
    f, quest, arena = env
    gems, gold = Purse(), Purse(5000)
    quest.sell("p1", 1000, deduct=gold.deduct, refund=gold.refund)
    clock.advance(days=3)
    arena.buy("p1", 5, grant=gems.grant)
    order = {"order_id": 99, "game_id": "arena", "game_account_id": "a-1", "units": 5000, "issued_at": 1.0,
             "signature": "0" * 64}
    with pytest.raises(ValueError, match="signature"):
        arena.redeem(order, gems.grant)
    with pytest.raises(ValueError, match="not 'quest'"):
        quest.redeem(order, Purse().grant)
    assert gems.balance == 5


def test_swap_is_split_across_the_two_game_servers(env):
    f, quest, arena = env
    gold, gems = Purse(5000), Purse()
    result = quest.swap("p1", "arena", 5, deduct=gold.deduct, refund=gold.refund)
    assert gold.balance == 5000 - result["units_in"]
    arena.redeem(result["mint_order"], gems.grant)                           # the destination game grants it
    arena.redeem(result["mint_order"], gems.grant)                           # a duplicate delivery changes nothing
    assert gems.balance == 5
    assert f.svc.wallet_state("p1")["ut_available"] == 0
    assert f.svc.verify_integrity()["ok"]


def test_refused_swap_refunds(env):
    f, quest, _ = env
    gold = Purse(5000)
    quest.swap("p1", "arena", 5, deduct=gold.deduct, refund=gold.refund)
    after_first = gold.balance
    with pytest.raises(UTError) as err:
        quest.swap("p1", "arena", 5, deduct=gold.deduct, refund=gold.refund)
    assert err.value.code == "cooldown_active" and gold.balance == after_first


def test_admin_call_needs_the_admin_key(env):
    f, quest, _ = env
    no_admin = GameServerClient("http://test", "x", "k", transport=f.transport)
    with pytest.raises(ValueError, match="admin_key"):
        no_admin.register_game("X", 0.01, 100, 10)
    with pytest.raises(UTError) as err:
        GameServerClient("http://test", "quest", "wrong", transport=f.transport).report_day(5, 5000, 4000)
    assert err.value.status == 401
