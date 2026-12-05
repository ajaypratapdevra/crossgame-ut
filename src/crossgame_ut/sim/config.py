"""Simulation parameters. Every number here is an assumption, not a measurement."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Cfg:
    # population / horizon
    days: int = 180
    n_real: int = 4000
    bot_frac: float = 0.0                   # farming bots as a fraction of real players
    p_active: float = 0.65                  # chance a member plays a given game on a given day
    payer_frac: float = 0.12
    payer_buy_prob: float = 0.6
    p_both: float = 0.40                    # share of players in both games (only they can convert)

    # per-game economy: index 0 = Game A (easy, inflating), index 1 = Game B (hard, stable)
    income: tuple = (1000.0, 50.0)          # mean daily earn per active player
    store_price: tuple = (0.005, 0.08)      # Rs per unit in the official store (= nominal UT value)
    income_growth: tuple = (0.003, 0.0)     # daily power creep
    growth_share: float = 0.5               # share of Game A members who join later
    hoard_days: float = 7.0
    sell_frac: float = 0.5
    p_sell_idle: float = 0.3                # daily chance a player sells surplus even with nothing to buy (0.8 if short in the other game)
    sink_rate: float = 0.02                 # daily upkeep burn on balances

    # conversion system under test
    convert: bool = False
    dynamic: bool = False                   # rates follow the supply index
    k: float = 1.0                          # sensitivity of the rate to the supply index
    ema: float = 0.2
    slew: float = 0.01                      # max relative rate change per day
    fee: float = 0.0                        # total spread (half on each leg)
    cooldown: int = 0                       # days between conversions per account
    lock: int = 0                           # days UT is locked after a sell
    cap: float | None = None                # max units per conversion, in days of income
    imp_frac: float | None = None           # daily import budget as a fraction of the game's faucet
    expiry: int | None = None               # UT is burned this many days after it becomes spendable (oldest spent first)
    swap: bool = False                      # convert only at the point of need, in one step; no UT is ever held

    # attack
    bot_mult: float = 5.0                   # bots farm this many times a normal player's income
    seed: int = 0


NAIVE = dict(convert=True)
CONTROLLED = dict(convert=True, dynamic=True, fee=0.05, cooldown=3, lock=2, cap=2.0, imp_frac=0.10)


def scenarios() -> dict[str, Cfg]:
    """The five headline scenarios."""
    return {
        "1 Isolated (no conversion)": Cfg(),
        "2 Naive conversion": Cfg(**NAIVE),
        "3 Controlled conversion": Cfg(**CONTROLLED),
        "4 Naive + 5% bots": Cfg(**NAIVE, bot_frac=0.05),
        "5 Controlled + 5% bots": Cfg(**CONTROLLED, bot_frac=0.05),
    }
