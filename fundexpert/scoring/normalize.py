"""Per-column percentile-clipped scaling with constant-range and NaN guards."""

import pandas as pd
import numpy as np


def minmax_normalize(series: pd.Series) -> pd.Series:
    """Scale a numeric series to [0, 1] between its 1st and 99th percentile.

    - Values outside the two percentiles are clipped to 0 or 1, so a few
      outliers cannot squeeze every other fund together.
    - Columns whose two percentiles are equal return 0.5 everywhere (neutral).
    - NaN and infinite values become 0.5 (neutral contribution).
    """
    s = series.astype(float).replace([np.inf, -np.inf], np.nan)
    finite = s.dropna()
    if len(finite) == 0:
        return pd.Series([0.5] * len(s), index=s.index)

    quantiles = finite.quantile([0.01, 0.99])
    lo, hi = quantiles[0.01], quantiles[0.99]
    if hi == lo:
        return pd.Series([0.5] * len(s), index=s.index)

    out = (s - lo) / (hi - lo)
    return out.clip(0, 1).fillna(0.5)
