"""Top-N selection with per-strategy and per-sector caps, never silently relaxed."""

from dataclasses import dataclass
from typing import Literal

import pandas as pd

# "empty_pool": no candidate was left to pick from.
# "partial_portfolio": the caps or the pool left fewer funds than requested.
WarningCode = Literal["empty_pool", "partial_portfolio"]


@dataclass(frozen=True)
class SelectionWarning:
    """Why a selection fell short; each front end words it in its own language."""

    code: WarningCode
    picked: int
    requested: int


def pick_top(
    scored: pd.DataFrame,
    n: int,
    max_per_type: int,
    max_per_sector: int,
    is_sorted: bool = False,
) -> tuple[pd.DataFrame, SelectionWarning | None]:
    """Return (selected_rows, warning_or_None).

    Walks scored rows in descending score order. Skips a candidate when:
    - its `strategy` bucket has hit `max_per_type`, or
    - its `sector` bucket has hit `max_per_sector` (sector "diversified" is
      exempt — most non-themed funds live there and shouldn't be capped).
    """
    if n > 20:
        raise ValueError("Cannot pick more than 20 funds due to weight granularity constraints.")

    if not is_sorted:
        sorted_df = scored.sort_values(["score", "fon_kodu"], ascending=[False, True])
    else:
        sorted_df = scored
    strat_counts: dict[str, int] = {}
    sector_counts: dict[str, int] = {}
    selected_indices: list = []

    for idx, bucket, sector in zip(sorted_df.index, sorted_df["strategy"], sorted_df["sector"]):
        if len(selected_indices) >= n:
            break
        if bucket != "other" and strat_counts.get(bucket, 0) >= max_per_type:
            continue
        if sector != "diversified" and sector_counts.get(sector, 0) >= max_per_sector:
            continue
        selected_indices.append(idx)
        strat_counts[bucket] = strat_counts.get(bucket, 0) + 1
        sector_counts[sector] = sector_counts.get(sector, 0) + 1

    out = sorted_df.loc[selected_indices].reset_index(drop=True)

    if len(out) < n:
        code: WarningCode = "partial_portfolio" if len(out) else "empty_pool"
        return out, SelectionWarning(code=code, picked=len(out), requested=n)
    return out, None


def cap_violations(
    selected: pd.DataFrame,
    max_per_type: int,
    max_per_sector: int,
) -> list[str]:
    """Describe every strategy/sector bucket in *selected* that exceeds its cap.

    Uses the same exemptions as `pick_top`: the "other" strategy and the
    "diversified" sector are never capped.
    """
    problems: list[str] = []
    for bucket, count in selected["strategy"].value_counts().items():
        if bucket != "other" and count > max_per_type:
            problems.append(
                f"strategy '{bucket}' has {count} funds; the cap is {max_per_type}"
            )
    for sector, count in selected["sector"].value_counts().items():
        if sector != "diversified" and count > max_per_sector:
            problems.append(
                f"sector '{sector}' has {count} funds; the cap is {max_per_sector}"
            )
    return problems
