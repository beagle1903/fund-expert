"""Tunable constants for fundexpert. One file changes calibrate everything."""

import os
from pathlib import Path
from typing import Literal

from dataclasses import dataclass

@dataclass(frozen=True)
class ScoringConfig:
    priority_weights: dict[str, float]
    risk_level_lambdas: dict[str, float]
    # Highest SRRI value each risk level may pick; None means no limit.
    risk_level_max_srri: dict[str, int | None]
    horizon_buckets: dict[str, tuple[str, ...]]

# Length in years of each cumulative return column a horizon bucket can use.
RETURN_PERIOD_YEARS: dict[str, float] = {
    "ret_1m": 1 / 12,
    "ret_3m": 1 / 4,
    "ret_6m": 1 / 2,
    "ret_1y": 1,
    "ret_3y": 3,
    "ret_5y": 5,
}

@dataclass(frozen=True)
class SelectionConfig:
    weight_epsilon: float
    weight_step_pct: int

DEFAULT_SCORING_CONFIG = ScoringConfig(
    priority_weights={
        "low": 0.10,
        "medium": 0.30,
        "high": 0.60,
    },
    risk_level_lambdas={
        "low": 0.60,
        "medium": 0.25,
        "high": 0.05,
    },
    risk_level_max_srri={
        "low": 3,
        "medium": 5,
        "high": None,
    },
    horizon_buckets={
        "short":  ("ret_1m", "ret_3m"),
        "medium": ("ret_6m", "ret_1y"),
        "long":   ("ret_3y", "ret_5y"),
    }
)

DEFAULT_SELECTION_CONFIG = SelectionConfig(
    weight_epsilon=0.01,
    weight_step_pct=5,
)

# --- Selection constants ------------------------------------------------------

DiversificationMode = Literal["strict", "balanced", "relaxed"]
FundScope = Literal["open", "all"]
# "retail" drops qualified-investor-only (Serbest) funds before scoring.
InvestorType = Literal["retail", "qualified"]
DEFAULT_INVESTOR_TYPE: InvestorType = "retail"

# Each universe's fixed scope before fund_scope existed. Callers that do not
# choose a scope stay on it, and it is all a bundle without open codes can serve.
LEGACY_FUND_SCOPE: dict[str, FundScope] = {"tefas": "open", "befas": "all"}

_DIVERSIFICATION_CAPS: dict[DiversificationMode, tuple[int, int, int]] = {
    "strict": (2, 2, 2),
    "balanced": (2, 3, 4),
    "relaxed": (3, 4, 5),
}


def resolve_diversification_caps(
    n: int,
    mode: DiversificationMode = "balanced",
    *,
    max_per_type: int | None = None,
    max_per_sector: int | None = None,
) -> tuple[int, int]:
    if not 1 <= n <= 20:
        raise ValueError("Portfolio size must be between 1 and 20.")
    if mode not in _DIVERSIFICATION_CAPS:
        raise ValueError(f"Unsupported diversification mode: {mode!r}.")
    for name, value in (
        ("max_per_type", max_per_type),
        ("max_per_sector", max_per_sector),
    ):
        if value is not None and not 1 <= value <= 20:
            raise ValueError(f"{name} must be between 1 and 20.")

    band = 0 if n <= 11 else 1 if n <= 15 else 2
    derived = _DIVERSIFICATION_CAPS[mode][band]
    return (
        derived if max_per_type is None else max_per_type,
        derived if max_per_sector is None else max_per_sector,
    )

MAX_CSV_SIZE_BYTES: int = 50 * 1024 * 1024


@dataclass(frozen=True)
class NewsConfig:
    api_key_env: str = "TAVILY_API_KEY"
    query_top_k_multiplier: int = 3
    max_age_days: int = 30
    max_results_per_fund: int = 3
    query_timeout_seconds: int = 10
    # Limit for the whole pass, retries and backoff included. Searches still
    # unanswered when it expires count as timed out.
    total_time_limit_seconds: float = 30.0
    negative_news_keywords: tuple[str, ...] = (
        "soruşturma", "dolandırıcılık", "iflas", "dava",
        "ceza", "fesih", "şikayet", "suç duyurusu",
    )
    negative_news_penalty: float = 0.20
    domain_allowlist: tuple[str, ...] = (
        "kap.org.tr",
        "spk.gov.tr",
        "dunya.com",
        "bloomberght.com",
        "ekonomim.com",
        "paraanaliz.com",
        "fortuneturkey.com",
        "bigpara.hurriyet.com.tr",
        "ntv.com.tr",
        "haberturk.com",
        "sozcu.com.tr",
        "cumhuriyet.com.tr",
        "t24.com.tr",
        "aa.com.tr",
        "reuters.com",
    )
    excluded_domain_substrings: tuple[str, ...] = ("portfoy", "portföy")
    cache_dir: Path = Path.home() / ".fundexpert" / "news_cache"
    cache_ttl_seconds: int = 3600
    max_workers: int = 25

DEFAULT_NEWS_CONFIG = NewsConfig()

# --- LLM selection mode --------------------------------------------------------

SelectionMode = Literal["quant", "llm"]
LLMProvider = Literal["openrouter", "ollama"]


@dataclass(frozen=True)
class LLMConfig:
    """Opt-in LLM selection. The quant scorer still builds the shortlist."""

    provider: LLMProvider = "openrouter"
    # None picks the provider's default model (see fundexpert/llm/client.py).
    model: str | None = None
    # Shortlist = top (multiplier * N) by quant score, plus the quant picks.
    shortlist_multiplier: int = 3
    timeout_seconds: int = 120
    # Total LLM calls per run: the first answer plus retries with the errors.
    max_attempts: int = 2
    temperature: float = 0.2
    max_reason_chars: int = 300


DEFAULT_LLM_CONFIG = LLMConfig()

# --- Paths -------------------------------------------------------------------

LAST_RUN_FILE: Path = Path.home() / ".fundexpert" / "last.json"

# The user's edits to the selection rules. The defaults are the read-only
# fundexpert/rules.json in the package (see fundexpert/utils/rules.py).
SELECTION_RULES_FILE: Path = Path.home() / ".fundexpert" / "selection_rules.json"

HISTORY_DIR: Path = Path.home() / ".fundexpert" / "runs"
# Archived runs kept in HISTORY_DIR, all universes together. The
# latest_<universe>.json files come on top and are never pruned.
HISTORY_MAX_RUNS: int = 500

DATA_ROOT: Path = Path(os.environ.get("FUNDEXPERT_DATA_DIR", Path(__file__).resolve().parent.parent / "data"))
