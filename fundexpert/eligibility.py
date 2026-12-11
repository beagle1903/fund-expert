"""Drop funds the chosen investor type is not allowed to buy."""

from __future__ import annotations

import pandas as pd

from fundexpert.config import InvestorType
from fundexpert.utils.text import turkish_upper_series

# Serbest funds are sold only to qualified investors (nitelikli yatırımcı).
QUALIFIED_ONLY_UMBRELLA_KEYWORD = "SERBEST"


def is_qualified_only(candidates: pd.DataFrame) -> pd.Series:
    """Mark funds whose umbrella or name says Serbest.

    The name also counts so a fund with a blank umbrella cannot slip through.
    """
    # turkish_upper_series maps NaN to "" and accepts the loader's categorical column.
    umbrella = turkish_upper_series(candidates["umbrella_type"])
    name = turkish_upper_series(candidates["fon_adi"])
    keyword = QUALIFIED_ONLY_UMBRELLA_KEYWORD
    return umbrella.str.contains(keyword, regex=False) | name.str.contains(keyword, regex=False)


def filter_by_investor_type(
    candidates: pd.DataFrame,
    investor_type: InvestorType,
) -> tuple[pd.DataFrame, int]:
    """Return the funds ``investor_type`` may buy and how many were removed."""
    if investor_type == "qualified":
        return candidates, 0
    if investor_type != "retail":
        raise ValueError(f"Unsupported investor type: {investor_type!r}.")
    qualified_only = is_qualified_only(candidates)
    return candidates[~qualified_only], int(qualified_only.sum())
