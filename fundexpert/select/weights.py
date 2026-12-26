"""Score-proportional weights, snapped to multiples of 5 with a 5% floor."""

import pandas as pd

from fundexpert.config import SelectionConfig


def compute_weights(selected: pd.DataFrame, selection_config: SelectionConfig) -> pd.DataFrame:
    """Add `display_weight_pct` column.

    Each selected fund gets a 5% floor, the remaining 100 - 5*N is distributed
    score-proportionally using the largest-remainder method on units of 5%.
    Sum is exactly 100. With N=20 (the `pick_top` limit), every fund gets
    exactly 5%; more funds cannot all get the floor and raise ValueError.
    """
    out = selected.copy()
    n = len(out)
    if n == 0:
        out["display_weight_pct"] = pd.Series(dtype=int)
        return out
    if n * selection_config.weight_step_pct > 100:
        raise ValueError(
            f"Cannot weight {n} funds: each needs at least {selection_config.weight_step_pct}%, "
            f"so at most {100 // selection_config.weight_step_pct} fit."
        )

    scores = out["score"].astype(float).clip(lower=selection_config.weight_epsilon)
    total_units = 100 // selection_config.weight_step_pct                      # 20 units of 5% each
    base_units = 1                                   # 5% floor per fund
    remaining_units = total_units - base_units * n   # units to distribute by score

    proportions = scores / scores.sum()
    raw_extra = proportions * remaining_units
    floor_extra = raw_extra.astype(int)
    leftover = int(remaining_units - floor_extra.sum())

    units = floor_extra + base_units
    if leftover > 0:
        # Largest-remainder: hand the leftover units to the funds with the
        # biggest fractional part. Stable on ties (pandas keeps insertion order).
        remainders = raw_extra - floor_extra
        winners = remainders.nlargest(leftover).index
        units.loc[winners] += 1

    out["display_weight_pct"] = (units * selection_config.weight_step_pct).astype(int)
    return out
