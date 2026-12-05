"""Agent-based simulation of two game economies linked by a universal token (UT).

Rules modelled
--------------
* Each game has ONE convertible currency; the only path is game currency -> UT -> game currency.
* Selling burns currency in the source game, buying mints it in the destination game.
* No cash, no player-to-player trading, no discounted pools.
* Controls: fee, per-account cooldown, UT lock, per-conversion cap, daily import budget, and
  rates that follow each game's money supply (see ``crossgame_ut.core.rates``).
* Game A gains players and suffers income inflation (power creep); Game B is stable.
* Attack: farming bots farm the easy game (A) and cash into the harder game (B).

The loop is vectorised over players with numpy; one iteration is one day.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ..core.rates import spread_prices, step_rate, target_rate
from .config import Cfg


def simulate(c: Cfg) -> pd.DataFrame:
    rng = np.random.default_rng(c.seed)
    G = 2
    n_bots = int(c.n_real * c.bot_frac)
    N = c.n_real + n_bots
    inc0 = np.array(c.income)
    sp = np.array(c.store_price)
    gr = np.array(c.income_growth)
    is_bot = np.arange(N) >= c.n_real
    real = ~is_bot

    # membership: only A / only B / both (bots are in both)
    a = (1 - c.p_both) / 2
    r = rng.random(N)
    mem = np.zeros((N, G), bool)
    mem[:, 0] = (r < a) | (r >= 2 * a)
    mem[:, 1] = ((r >= a) & (r < 2 * a)) | (r >= 2 * a)
    mem[is_bot] = True
    join = np.zeros((N, G), int)
    late = (rng.random(N) < c.growth_share) & mem[:, 0] & real
    join[:, 0] = np.where(late, rng.integers(0, c.days, N), 0)

    is_payer = real & (rng.random(N) < c.payer_frac)
    is_f2p = real & ~is_payer
    need = np.clip(rng.lognormal(0, 0.5, (N, G)), 0.2, 4.0)

    target = inc0 * 5.0                      # healthy balance per player = 5 days of income
    bal = np.zeros((N, G))
    ut = np.zeros(N)
    pend = np.zeros((c.days + c.lock + 2, N))   # UT released from the lock on a future day
    last = np.full(N, -10**6)                   # last conversion day per account
    v = sp.copy()                               # UT value per unit of each game's currency
    fa_ema = np.zeros(G)                        # smoothed daily faucet, drives the import budget
    K = (c.expiry + 1) if c.expiry is not None else 0     # UT cohorts kept for age-based expiry
    lots = np.zeros((K, N)) if K else None                # lots[d % K] = UT that became spendable on day d
    rows = []

    for d in range(c.days):
        inc = inc0 * (1 + gr) ** d
        newly = mem & (join == d) & real[:, None]
        bal = np.where(newly, (5.0 if d == 0 else 1.0) * inc, bal)
        jn = mem & (d >= join)
        both = jn.all(1)
        idx = np.array([bal[real & jn[:, g], g].mean() / target[g] for g in range(G)])

        # ---- rate controller ----
        if c.dynamic:
            v = step_rate(v, target_rate(sp, idx, c.k), c.ema, c.slew)
        else:
            v = sp.copy()
        bid, ask = spread_prices(v, c.fee)

        # ---- age-based expiry: UT expires `expiry` days after it becomes spendable (FIFO spending) ----
        exp_real = exp_bot = 0.0
        if lots is not None:
            slot = d % K
            gone = lots[slot].copy()            # cohort from day d-K is now older than `expiry` days
            lots[slot] = 0.0
            ut -= gone
            exp_real, exp_bot = gone[real].sum(), gone[is_bot].sum()
            lots[slot] += pend[d]
        ut += pend[d]

        act = (rng.random((N, G)) < c.p_active) & jn
        earn = rng.lognormal(-0.08, 0.4, (N, G)) * inc * act
        earn[is_bot] = 0
        earn[is_bot, 0] = rng.lognormal(-0.08, 0.4, n_bots) * inc[0] * c.bot_mult   # bots farm only Game A
        bal += earn
        fa_today = earn[real].sum(0)
        fa_ema = fa_today if d == 0 else 0.9 * fa_ema + 0.1 * fa_today
        demand = inc * need * rng.uniform(0.7, 1.3, (N, G)) * act * real[:, None]
        short0 = np.maximum(demand - bal, 0)

        conv_real = bot_extract = fee_burn = real_req = real_got = 0.0

        def capu(g, inc=inc):
            return (c.cap * inc[g]) if c.cap is not None else np.inf

        if c.convert and c.swap:
            # ---- swap: spend the OTHER game's surplus on a shortage here, in one atomic step; no UT is held ----
            for g in rng.permutation(G):
                h = 1 - g
                ok = (d - last >= c.cooldown) & both
                per_unit = ask[g] / bid[h]                          # units of h's currency per unit of g's currency
                surplus = np.maximum(bal[:, h] - c.hoard_days * inc[h], 0) * c.sell_frac
                want = np.minimum(short0[:, g], surplus / per_unit) * real * ok
                if g == 1:                                          # bots cash their Game A farm into Game B
                    bot_out = np.minimum(bal[:, 0], capu(0)) / per_unit
                    want = want + np.minimum(bot_out, capu(1)) * is_bot * ok
                want = np.minimum(want, np.minimum(capu(g), capu(h) / per_unit))
                budget = c.imp_frac * fa_ema[g] if c.imp_frac is not None else np.inf
                R = want.sum()
                got = want * (min(1.0, budget / R) if R > 0 else 1.0)
                cost = got * per_unit
                bal[:, h] -= cost
                bal[:, g] += got * real
                bot_extract += got[is_bot].sum() * sp[g]
                conv_real += cost[real].sum() * sp[h] + got[real].sum() * sp[g]
                real_req += want[real].sum()
                real_got += got[real].sum()
                fee_burn += (cost * (v[h] - bid[h]) + got * (ask[g] - v[g])).sum()
                last[got > 0] = d
        elif c.convert:
            # ---- buy: spend unlocked UT to mint currency in a game ----
            for g in rng.permutation(G):
                ok = (d - last >= c.cooldown) & both
                want = np.minimum(short0[:, g], ut / ask[g]) * real * ok
                if g == 1:
                    want = want + np.minimum(ut / ask[g], capu(g)) * is_bot * ok
                want = np.minimum(want, capu(g))
                budget = c.imp_frac * fa_ema[g] if c.imp_frac is not None else np.inf
                R = want.sum()
                got = want * (min(1.0, budget / R) if R > 0 else 1.0)
                spent = got * ask[g]
                ut -= spent
                if lots is not None:                    # spend the oldest UT first
                    left = spent.copy()
                    for j in range(1, K + 1):
                        sl = (d + j) % K
                        take = np.minimum(lots[sl], left)
                        lots[sl] -= take
                        left -= take
                        if not left.any():
                            break
                bal[:, g] += got * real
                bot_extract += got[is_bot].sum() * sp[g]
                conv_real += got[real].sum() * sp[g]
                real_req += want[real].sum()
                real_got += got[real].sum()
                fee_burn += (got * (ask[g] - v[g])).sum()
                last[got > 0] = d
            # ---- sell: burn currency in a game, receive (possibly locked) UT ----
            for h in rng.permutation(G):
                ok = (d - last >= c.cooldown) & both
                surplus = np.maximum(bal[:, h] - c.hoard_days * inc[h], 0)
                p_sell = np.where(short0[:, 1 - h] > 0, 0.8, c.p_sell_idle)
                units = c.sell_frac * surplus * (rng.random(N) < p_sell) * real * ok
                if h == 0:
                    units = np.where(is_bot, bal[:, 0] * ok, units)
                units = np.minimum(units, capu(h))
                bal[:, h] -= units
                gain = units * bid[h]
                if c.lock > 0:
                    pend[d + c.lock] += gain
                else:
                    ut += gain
                    if lots is not None:
                        lots[d % K] += gain
                conv_real += units[real].sum() * sp[h]
                fee_burn += (units * (v[h] - bid[h])).sum()
                last[units > 0] = d

        # ---- store purchases, spending, upkeep sink ----
        rem = np.maximum(demand - bal, 0)
        pay_will = rng.random((N, G)) < c.payer_buy_prob
        store_units = rem * is_payer[:, None] * pay_will
        store_cash = (store_units * sp).sum()
        unmet = (rem * is_f2p[:, None] * sp).sum() / max((demand * is_f2p[:, None] * sp).sum(), 1e-9)
        bal = bal + store_units
        spend = np.minimum(bal, demand)
        bal = (bal - spend) * np.where(real[:, None], 1 - c.sink_rate, 1.0)

        rows.append(dict(
            day=d, idx_A=idx[0], idx_B=idx[1], rate_A=v[0] / sp[0], rate_B=v[1] / sp[1],
            f2p_unmet=unmet, store_cash=store_cash, conv_real=conv_real, bot_extract=bot_extract,
            real_fill=real_got / real_req if real_req > 0 else np.nan,
            ut_float=ut.sum() + pend[d + 1:].sum(), fee_burn=fee_burn,
            ut_expired_real=exp_real, ut_expired_bot=exp_bot,
            violation=float((bal < -1e-9).any() or (ut < -1e-9).any()),
        ))
    return pd.DataFrame(rows)
