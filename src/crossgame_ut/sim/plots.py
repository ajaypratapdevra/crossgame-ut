"""Figures for the README. Colour-blind-safe (Okabe-Ito) palette, one message per figure."""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

BLUE, ORANGE, GREEN, RED, PURPLE, GREY = "#0072B2", "#E69F00", "#009E73", "#D55E00", "#CC79A7", "#6b6b6b"
SCEN_STYLE = {
    "1 Isolated (no conversion)": (GREY, "-"),
    "2 Naive conversion": (ORANGE, "-"),
    "3 Controlled conversion": (BLUE, "-"),
    "4 Naive + 5% bots": (RED, "--"),
    "5 Controlled + 5% bots": (GREEN, "--"),
}
plt.rcParams.update({"axes.spines.top": False, "axes.spines.right": False, "axes.grid": True,
                     "grid.alpha": 0.25, "font.size": 10, "axes.titleweight": "bold", "axes.titlesize": 11})


def _save(fig, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=160, bbox_inches="tight")
    plt.close(fig)
    return path


def fig_supply(results: dict[str, pd.DataFrame], out: Path) -> Path:
    fig, ax = plt.subplots(1, 2, figsize=(12, 4), sharey=True)
    for name, df in results.items():
        m = df.groupby("day").mean(numeric_only=True)
        color, ls = SCEN_STYLE[name]
        ax[0].plot(m.idx_A, color=color, ls=ls, label=name)
        ax[1].plot(m.idx_B, color=color, ls=ls)
    for a, t in zip(ax, ("Game A (easy, inflating)", "Game B (hard, stable)"), strict=True):
        a.axhline(1.0, color="black", lw=0.8)
        a.set_title(f"Money supply index - {t}")
        a.set_xlabel("day")
    ax[0].set_ylabel("supply per player / healthy target (1.0 = healthy)")
    ax[0].legend(fontsize=8, frameon=False)
    return _save(fig, out / "supply_index.png")


def fig_bots(table: pd.DataFrame, out: Path) -> Path:
    naive, ctrl = "4 Naive + 5% bots", "5 Controlled + 5% bots"
    vals = [table.loc["bot_extracted_Rs/day", naive], table.loc["bot_extracted_Rs/day", ctrl]]
    fig, ax = plt.subplots(figsize=(6, 3.6))
    bars = ax.bar(["Naive conversion", "Controlled conversion"], vals, color=[RED, GREEN], width=0.55)
    for b, v in zip(bars, vals, strict=True):
        ax.text(b.get_x() + b.get_width() / 2, v, f"{v:,.0f}", ha="center", va="bottom", fontweight="bold")
    ax.set_ylabel("Rs/day extracted by bots")
    ax.set_title(f"Farming bots: {100 * (1 - vals[1] / vals[0]):.0f}% less extraction with controls")
    return _save(fig, out / "bot_extraction.png")


def fig_ablation(abl: pd.DataFrame, out: Path) -> Path:
    a = abl.sort_values("bot_extracted_Rs/day")
    fig, ax = plt.subplots(1, 2, figsize=(12, 4), gridspec_kw={"width_ratios": [1.3, 1]})
    colors = [RED if n == "NO controls" else (GREEN if n == "all controls" else BLUE) for n in a.index]
    bars = ax[0].barh(a.index, a["bot_extracted_Rs/day"], color=colors)
    ax[0].set_title("Bot extraction (Rs/day) - lower is better")
    ax[0].bar_label(bars, fmt="%.0f", padding=3, fontsize=8)
    ax[0].set_xlim(0, a["bot_extracted_Rs/day"].max() * 1.15)
    bars = ax[1].barh(a.index, a["real_buy_fill_%"], color=colors)
    ax[1].set_xlim(90, 101.5)
    ax[1].bar_label(bars, fmt="%.1f", padding=3, fontsize=8)
    ax[1].set_yticklabels([])
    ax[1].set_title("Real players' buy fill rate (%) - higher is better")
    return _save(fig, out / "ablation.png")


def fig_cooldown(sweep: pd.DataFrame, out: Path) -> Path:
    fig, ax = plt.subplots(1, 2, figsize=(11, 3.8))
    ax[0].plot(sweep.cooldown_days, sweep["bot_extracted_Rs/day"], "o-", color=RED)
    ax[0].set_title("Bot extraction vs cooldown")
    ax[0].set_ylabel("Rs/day")
    ax[1].plot(sweep.cooldown_days, sweep["real_conversion_Rs/day"], "o-", color=BLUE)
    ax[1].set_title("Real players' conversion volume vs cooldown")
    ax[1].set_ylabel("Rs/day (both legs)")
    for a in ax:
        a.set_xlabel("cooldown (days)")
    return _save(fig, out / "cooldown_tradeoff.png")


def fig_bot_scaling(sweep: pd.DataFrame, out: Path) -> Path:
    fig, ax = plt.subplots(figsize=(6.5, 4))
    for design, color in (("naive", RED), ("controlled", GREEN)):
        s = sweep[sweep.design == design]
        ax.plot(100 * s.bot_frac, s["bot_extracted_Rs/day"], "o-", color=color, label=design)
    ax.set_xlabel("bots as % of real players")
    ax.set_ylabel("Rs/day extracted by bots")
    ax.set_title("Extraction scales linearly without controls, saturates with them")
    ax.legend(frameon=False)
    return _save(fig, out / "bot_scaling.png")


def fig_rates(results: dict[str, pd.DataFrame], out: Path) -> Path:
    df = results["3 Controlled conversion"].groupby("day").mean(numeric_only=True)
    fig, ax = plt.subplots(figsize=(6.5, 4))
    ax.plot(df.rate_A, color=BLUE, label="Game A (inflating)")
    ax.plot(df.rate_B, color=ORANGE, label="Game B (stable)")
    ax.axhline(1.0, color="black", lw=0.8)
    ax.set_xlabel("day")
    ax.set_ylabel("UT per unit of game currency, vs nominal")
    ax.set_title("Dynamic rates (slew-limited to 1%/day)")
    ax.legend(frameon=False)
    return _save(fig, out / "dynamic_rates.png")


def fig_expiry(table: pd.DataFrame, traj: dict, out: Path) -> Path:
    fig, ax = plt.subplots(1, 2, figsize=(12, 4))
    palette = [GREY, BLUE, GREEN, ORANGE, RED, PURPLE]
    for (label, series), color in zip(traj.items(), palette, strict=False):
        ax[0].plot(series.values, color=color, label=label)
    ax[0].set_title("UT outstanding by expiry window")
    ax[0].set_xlabel("day")
    ax[0].set_ylabel("Rs-equivalent")
    ax[0].legend(fontsize=8, frameon=False)
    loss = table["UT_expired_real_Rs/day"]
    conv = table["real_conversion_Rs/day"]
    bars = ax[1].bar(table.index, 100 * loss / conv, color=ORANGE)
    ax[1].bar_label(bars, fmt="%.0f%%", fontsize=8, padding=2)
    ax[1].set_title("Cost to real players: UT lost, as % of their conversion volume")
    ax[1].set_ylabel("%")
    return _save(fig, out / "expiry_tradeoff.png")


def fig_swap(tbl: pd.DataFrame, traj: dict, out: Path) -> Path:
    fig, ax = plt.subplots(1, 3, figsize=(16, 4.2))
    for (label, series), color in zip(traj.items(), [BLUE, GREEN, ORANGE, RED], strict=False):
        ax[0].plot(series.values, color=color, label=label)
    ax[0].set_title("UT outstanding")
    ax[0].set_xlabel("day")
    ax[0].set_ylabel("Rs-equivalent")
    ax[0].legend(fontsize=8, frameon=False)
    labels = [s.replace(", ", ",\n").replace(" (", "\n(") for s in tbl.index]
    bars = ax[1].bar(labels, tbl["real_buy_fill_%"], color=[BLUE, GREEN, ORANGE, RED])
    ax[1].bar_label(bars, fmt="%.1f%%", fontsize=8, padding=2)
    ax[1].set_ylim(0, 105)
    ax[1].set_title("Real players' buy fill rate")
    ax[1].tick_params(axis="x", labelsize=8)
    bars = ax[2].bar(labels, tbl["bot_extracted_Rs/day"], color=[BLUE, GREEN, ORANGE, RED])
    ax[2].bar_label(bars, fmt="%.0f", fontsize=8, padding=2)
    ax[2].set_title("Bot extraction (Rs/day)")
    ax[2].tick_params(axis="x", labelsize=8)
    return _save(fig, out / "swap_vs_two_step.png")


def fig_sell_behavior(tbl: pd.DataFrame, out: Path) -> Path:
    fig, ax = plt.subplots(1, 2, figsize=(11, 3.8))
    labels = [f"{p:g}" for p in tbl.index]
    bars = ax[0].bar(labels, tbl["UT_float_Rs_end"], color=BLUE)
    ax[0].bar_label(bars, fmt="%.0f", fontsize=8, padding=2)
    ax[0].set_title("UT outstanding at day 180")
    ax[0].set_xlabel("chance a player sells with nothing to buy (per day)")
    ax[1].plot(labels, tbl["real_buy_fill_%"], "o-", color=GREEN, label="real buy fill %")
    ax[1].plot(labels, tbl["F2P_unmet_demand_%"], "o-", color=RED, label="F2P unmet demand %")
    ax[1].set_ylim(0, 105)
    ax[1].set_title("Player outcomes barely change")
    ax[1].set_xlabel("chance a player sells with nothing to buy (per day)")
    ax[1].legend(frameon=False, fontsize=8)
    return _save(fig, out / "sell_behavior.png")
