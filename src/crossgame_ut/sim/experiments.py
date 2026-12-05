"""Experiments built on the simulator. Each returns plain DataFrames so they are easy to test and plot."""

from __future__ import annotations

from dataclasses import replace

import pandas as pd

from .config import CONTROLLED, NAIVE, Cfg, scenarios
from .engine import simulate
from .metrics import summarize

ABLATIONS: dict[str, dict] = {
    "all controls": {},
    "- cooldown": dict(cooldown=0),
    "- per-conversion cap": dict(cap=None),
    "- fee": dict(fee=0.0),
    "- dynamic rates": dict(dynamic=False),
    "- import budget": dict(imp_frac=None),
    "- UT lock": dict(lock=0),
    "NO controls": dict(dynamic=False, fee=0.0, cooldown=0, lock=0, cap=None, imp_frac=None),
}


def run_many(cfg: Cfg, seeds=(0, 1, 2)) -> pd.DataFrame:
    return pd.concat([simulate(replace(cfg, seed=s)).assign(seed=s) for s in seeds], ignore_index=True)


def run_scenarios(seeds=(0, 1, 2)) -> dict[str, pd.DataFrame]:
    return {name: run_many(cfg, seeds) for name, cfg in scenarios().items()}


def scenario_table(results: dict[str, pd.DataFrame]) -> pd.DataFrame:
    return pd.DataFrame({k: summarize(v) for k, v in results.items()}).round(2)


def run_ablation(seeds=(0, 1), bot_frac: float = 0.05) -> pd.DataFrame:
    """Remove ONE control at a time while farming bots attack."""
    out = {}
    for name, override in ABLATIONS.items():
        out[name] = summarize(run_many(Cfg(**{**CONTROLLED, **override}, bot_frac=bot_frac), seeds))
    return pd.DataFrame(out).T.round(2)


def sweep_cooldown(days=(0, 1, 2, 3, 5, 7), seeds=(0, 1), bot_frac: float = 0.05) -> pd.DataFrame:
    """Security vs convenience: longer cooldowns starve bots but also real players."""
    rows = []
    for cd in days:
        s = summarize(run_many(Cfg(**{**CONTROLLED, "cooldown": cd}, bot_frac=bot_frac), seeds))
        rows.append({"cooldown_days": cd, "bot_extracted_Rs/day": s["bot_extracted_Rs/day"],
                     "real_buy_fill_%": s["real_buy_fill_%"], "real_conversion_Rs/day": s["real_conversion_Rs/day"]})
    return pd.DataFrame(rows).round(2)


def sweep_expiry(days=(None, 120, 90, 60, 30, 14), seeds=(0, 1), bot_frac: float = 0.05):
    """Does idle-expiry stop UT piling up, and what does it cost real players?

    Returns (summary table, daily UT-float trajectories keyed by label).
    """
    rows, traj = [], {}
    for e in days:
        df = run_many(Cfg(**CONTROLLED, expiry=e, bot_frac=bot_frac), seeds)
        s = summarize(df)
        label = "no expiry" if e is None else f"{e} days"
        traj[label] = df.groupby("day").ut_float.mean()
        rows.append({
            "expiry": label,
            "UT_float_Rs_end": s["UT_float_Rs_end"],
            "UT_expired_real_Rs/day": s["UT_expired_real_Rs/day"],
            "real_conversion_Rs/day": s["real_conversion_Rs/day"],
            "real_buy_fill_%": s["real_buy_fill_%"],
            "bot_extracted_Rs/day": s["bot_extracted_Rs/day"],
            "F2P_unmet_demand_%": s["F2P_unmet_demand_%"],
        })
    return pd.DataFrame(rows).set_index("expiry").round(2), traj


def sweep_sell_behavior(p_idle=(0.3, 0.1, 0.03, 0.0), seeds=(0, 1), bot_frac: float = 0.05) -> pd.DataFrame:
    """Is the UT pile-up structural, or caused by players selling with nothing to buy?"""
    rows = []
    for p in p_idle:
        s = summarize(run_many(Cfg(**CONTROLLED, bot_frac=bot_frac, p_sell_idle=p), seeds))
        rows.append({"p_sell_idle": p, "UT_float_Rs_end": s["UT_float_Rs_end"],
                     "real_conversion_Rs/day": s["real_conversion_Rs/day"],
                     "real_buy_fill_%": s["real_buy_fill_%"], "F2P_unmet_demand_%": s["F2P_unmet_demand_%"],
                     "bot_extracted_Rs/day": s["bot_extracted_Rs/day"]})
    return pd.DataFrame(rows).set_index("p_sell_idle").round(2)


def compare_swap(seeds=(0, 1), bot_frac: float = 0.05):
    """Two-step conversion (sell into a wallet, buy later) versus a one-step swap at the point of need.

    Returns (summary table, daily UT-float trajectories keyed by label).
    """
    variants = {
        "two-step (as modelled)": CONTROLLED,
        "two-step, sell only at need": {**CONTROLLED, "p_sell_idle": 0.0},
        "one-step swap": {**CONTROLLED, "swap": True},
        "one-step swap, 5-day cooldown": {**CONTROLLED, "swap": True, "cooldown": 5},
    }
    rows, traj = [], {}
    for label, params in variants.items():
        df = run_many(Cfg(**params, bot_frac=bot_frac), seeds)
        s = summarize(df)
        traj[label] = df.groupby("day").ut_float.mean()
        rows.append({"design": label, "UT_float_Rs_end": s["UT_float_Rs_end"],
                     "real_conversion_Rs/day": s["real_conversion_Rs/day"], "real_buy_fill_%": s["real_buy_fill_%"],
                     "F2P_unmet_demand_%": s["F2P_unmet_demand_%"], "bot_extracted_Rs/day": s["bot_extracted_Rs/day"],
                     "fees_burned_Rs/day": s["fees_burned_Rs/day"], "invariant_violations": s["invariant_violations"]})
    return pd.DataFrame(rows).set_index("design").round(2), traj


def sweep_swap_cooldown(days=(3, 4, 5, 6, 7, 9), seeds=(0, 1), bot_frac: float = 0.05) -> pd.DataFrame:
    """A swap spends one cooldown where sell-then-buy spends two. How long must the swap cooldown be?"""
    rows = []
    for cd in days:
        s = summarize(run_many(Cfg(**{**CONTROLLED, "swap": True, "cooldown": cd}, bot_frac=bot_frac), seeds))
        rows.append({"swap_cooldown_days": cd, "bot_extracted_Rs/day": s["bot_extracted_Rs/day"],
                     "real_buy_fill_%": s["real_buy_fill_%"], "real_conversion_Rs/day": s["real_conversion_Rs/day"],
                     "F2P_unmet_demand_%": s["F2P_unmet_demand_%"]})
    return pd.DataFrame(rows).set_index("swap_cooldown_days").round(2)


def sweep_bots(fracs=(0.0, 0.02, 0.05, 0.10, 0.20), seeds=(0, 1)) -> pd.DataFrame:
    """How the two designs scale as the bot population grows."""
    rows = []
    for f in fracs:
        for label, params in (("naive", NAIVE), ("controlled", CONTROLLED)):
            s = summarize(run_many(Cfg(**params, bot_frac=f), seeds))
            rows.append({"bot_frac": f, "design": label, "bot_extracted_Rs/day": s["bot_extracted_Rs/day"],
                         "real_conversion_Rs/day": s["real_conversion_Rs/day"]})
    return pd.DataFrame(rows).round(2)
