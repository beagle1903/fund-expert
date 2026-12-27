"""Map user-chosen horizon to a single yearly-return signal column R."""

import pandas as pd

from fundexpert.config import RETURN_PERIOD_YEARS, ScoringConfig


def _annualise(cumulative_pct: pd.Series, years: float) -> pd.Series:
    """Turn a total return over `years` into the yearly rate that compounds to it."""
    # A fund cannot lose more than everything; the floor keeps the root real.
    growth = (1 + cumulative_pct / 100).clip(lower=0)
    return (growth ** (1 / years) - 1) * 100


def apply_horizon(df: pd.DataFrame, horizon: str, scoring_config: ScoringConfig) -> tuple[pd.DataFrame, int]:
    """Add column `R` = mean yearly rate of the horizon-bucket returns; drop rows without the shortest one.

    Yearly rates put periods of different length on one scale, so a fund that
    lacks the longer period is judged on the shorter one alone.
    """
    cols = list(scoring_config.horizon_buckets[horizon])
    yearly = pd.DataFrame({col: _annualise(df[col], RETURN_PERIOD_YEARS[col]) for col in cols})
    R = yearly.mean(axis=1, skipna=True)
    # Require at least the shortest period (cols[0]) to exist to ensure a minimum track record
    keep_mask = df[cols[0]].notna()
    out = df.loc[keep_mask].assign(R=R[keep_mask])
    return out, int((~keep_mask).sum())
