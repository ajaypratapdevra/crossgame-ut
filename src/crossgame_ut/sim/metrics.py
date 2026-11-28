from __future__ import annotations

import pandas as pd


def summarize(df: pd.DataFrame, last: int = 60) -> pd.Series:
    """Collapse a (multi-seed) daily frame into the headline metrics.

    ``real_conversion_Rs/day`` counts both legs (sell and buy) of real players' conversions.
    ``supply_index_*`` is averaged over the last ``last`` days; 1.0 means healthy.
    """
    tail = df[df.day >= df.day.max() - last + 1]

    def per_day(col: str) -> float:
        return df.groupby("day")[col].mean().mean()

    return pd.Series({
        "supply_index_A (1.0=healthy)": tail.idx_A.mean(),
        "supply_index_B (1.0=healthy)": tail.idx_B.mean(),
        "F2P_unmet_demand_%": 100 * tail.f2p_unmet.mean(),
        "real_conversion_Rs/day": per_day("conv_real"),
        "real_buy_fill_%": 100 * df.real_fill.mean() if df.real_fill.notna().any() else float("nan"),
        "bot_extracted_Rs/day": per_day("bot_extract"),
        "store_revenue_Rs/day": per_day("store_cash"),
        "UT_float_Rs_end": df[df.day == df.day.max()].ut_float.mean(),
        "fees_burned_Rs/day": per_day("fee_burn"),
        "UT_expired_real_Rs/day": per_day("ut_expired_real"),
        "invariant_violations": df.violation.sum(),
    })
