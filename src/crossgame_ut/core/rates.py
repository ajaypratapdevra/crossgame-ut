"""Pure pricing rules shared by the simulator and the ledger service.

Vocabulary
----------
nominal      Value (in UT) of one unit of a game's currency when its economy is healthy.
supply index Money supply per active player divided by the developer's healthy target.
             1.0 is healthy, above 1.0 means the game is inflating.
rate         Current UT value of one unit of game currency. It falls when the game
             inflates, so inflated currency buys less UT, and rises when it deflates.

All functions accept scalars or numpy arrays.
"""

from __future__ import annotations

import numpy as np

RATE_FLOOR = 0.25   # rate never goes below 25% of nominal
RATE_CEIL = 4.0     # ... or above 400% of nominal


def target_rate(nominal, supply_index, k: float = 1.0, lo: float = RATE_FLOOR, hi: float = RATE_CEIL):
    """Rate the controller is steering towards: nominal * supply_index ** -k, clipped."""
    with np.errstate(divide="ignore", over="ignore"):
        raw = np.power(np.asarray(supply_index, dtype=float), -k)
    return nominal * np.clip(raw, lo, hi)


def step_rate(current, desired, ema: float = 0.2, slew: float = 0.01):
    """Move ``current`` towards ``desired`` by a smoothed step.

    ``ema`` smooths the move; ``slew`` hard-limits the relative change per update
    (one update per day), so rates can never jump.
    """
    return current * np.clip((desired / current) ** ema, 1 - slew, 1 + slew)


def spread_prices(rate, fee: float):
    """(bid, ask) around ``rate`` with a total spread of ``fee`` (half on each side)."""
    return rate * (1 - fee / 2), rate * (1 + fee / 2)


def round_trip_multiplier(fee: float) -> float:
    """What 1.0 UT becomes after buying then selling the same currency at a fixed rate."""
    return ((1 - fee / 2) / (1 + fee / 2)) ** 2


def worst_case_drift(slew: float, cooldown_days: int) -> float:
    """Largest relative rate move possible inside one cooldown window."""
    return (1 + slew) ** max(cooldown_days, 1) - 1
