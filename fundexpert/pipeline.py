from datetime import datetime
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from fundexpert.config import (
    DiversificationMode,
    DEFAULT_INVESTOR_TYPE,
    FundScope,
    InvestorType,
    LEGACY_FUND_SCOPE,
    ScoringConfig,
    SelectionConfig,
    DEFAULT_SCORING_CONFIG,
    DEFAULT_SELECTION_CONFIG,
    NewsConfig,
    DEFAULT_NEWS_CONFIG,
    LLMConfig,
    DEFAULT_LLM_CONFIG,
    SelectionMode,
    resolve_diversification_caps,
)
from fundexpert.llm.picker import llm_pick
from fundexpert.news.penalty import NewsSearchCounts, apply_negative_news_penalty
from fundexpert.scoring.horizon import apply_horizon
from fundexpert.scoring.score import score_candidates
from fundexpert.news.report import compute_displaced_funds
from fundexpert.select.pick import pick_top
from fundexpert.select.sector import sector_from_names
from fundexpert.select.strategy import bucket_from_names
from fundexpert.select.weights import compute_weights
from fundexpert.data.merge import clean_candidates
from fundexpert.founders import filter_by_founder, validate_founder
from fundexpert.eligibility import filter_by_investor_type, filter_by_max_risk
from fundexpert.fund_scope import filter_by_fund_scope
from fundexpert.utils.text import turkish_upper_series


@dataclass
class PipelineConfig:
    universe: str
    risk_level: str
    horizon: str
    volume_priority: str
    fee_priority: str
    momentum_priority: str
    n: int
    now: datetime
    diversification_mode: DiversificationMode = "balanced"
    max_per_type: int | None = None
    max_per_sector: int | None = None
    founder: str | None = None
    # None keeps the universe's LEGACY_FUND_SCOPE (CLI and other non-web callers).
    fund_scope: FundScope | None = None
    # "retail" (default) drops qualified-investor-only (Serbest) funds.
    investor_type: InvestorType = DEFAULT_INVESTOR_TYPE
    news_enabled: bool = False
    news_api_key: str | None = None
    validate_schemas: bool = False
    scoring_config: ScoringConfig = field(default_factory=lambda: DEFAULT_SCORING_CONFIG)
    selection_config: SelectionConfig = field(default_factory=lambda: DEFAULT_SELECTION_CONFIG)
    news_config: NewsConfig = field(default_factory=lambda: DEFAULT_NEWS_CONFIG)
    # "llm" hands the final pick and weights to an LLM (see fundexpert/llm/).
    selection_mode: SelectionMode = "quant"
    llm_config: LLMConfig = field(default_factory=lambda: DEFAULT_LLM_CONFIG)
    llm_api_key: str | None = None


@dataclass
class PipelineResult:
    weighted: pd.DataFrame
    header: dict[str, Any]
    hits_for_render: dict[str, list]
    news_meta: dict[str, Any]
    selection_meta: dict[str, Any] = field(default_factory=lambda: {"mode": "quant"})


def run_pipeline(
    candidates: pd.DataFrame,
    config: PipelineConfig,
) -> PipelineResult:
    """Run the full data → score → select pipeline for a single universe.

    `PipelineResult.weighted` holds the picks with their scores and weights,
    `header` the run settings and candidate counts, and `selection_meta` how
    the picks were chosen (quant or LLM).

    When `news_enabled` is False, `hits_for_render` is always {} and
    `news_meta` is `{"enabled": False}`. When True, the news pass runs against
    the top-K candidates (K = `NewsConfig.query_top_k_multiplier` * n);
    `hits_for_render` holds the matched articles for any of the
    *finally-picked* funds, and `news_meta` carries metadata about the pass
    (key_present, top_k, total_hits, searches_total, searches_failed,
    searches_timed_out, displaced). The `searches_*` values count searches,
    not funds; see NewsSearchCounts.
    """
    if config.universe not in ("tefas", "befas"):
        raise ValueError(
            f"run_pipeline accepts 'tefas' or 'befas', got {config.universe!r}. "
            "Use main()'s 'both' option for dual-portfolio output."
        )
    max_per_type, max_per_sector = resolve_diversification_caps(
        config.n,
        config.diversification_mode,
        max_per_type=config.max_per_type,
        max_per_sector=config.max_per_sector,
    )
    fund_scope = config.fund_scope or LEGACY_FUND_SCOPE[config.universe]
    candidates = filter_by_fund_scope(candidates, fund_scope, config.universe)
    candidates, excluded_qualified_only = filter_by_investor_type(
        candidates, config.investor_type
    )
    total = len(candidates)

    if config.founder is not None:
        validate_founder(config.founder, config.universe)
    candidates = filter_by_founder(candidates, config.founder)
    candidate_after_founder = len(candidates)
    if config.founder is not None and candidate_after_founder == 0:
        raise ValueError(
            f"No candidates remain for founder {config.founder!r} in {config.universe}."
        )

    # Drop funds with a missing fee or an excluded name; apply_horizon drops short history.
    candidates = clean_candidates(candidates)

    horizoned, excluded_horizon = apply_horizon(candidates, config.horizon, config.scoring_config)

    max_risk = config.scoring_config.risk_level_max_srri[config.risk_level]
    horizoned, excluded_risk = filter_by_max_risk(horizoned, max_risk)

    scored = score_candidates(
        horizoned,
        volume_priority=config.volume_priority,
        fee_priority=config.fee_priority,
        momentum_priority=config.momentum_priority,
        risk_level=config.risk_level,
        scoring_config=config.scoring_config,
        validate_schema=config.validate_schemas,
    )
    scored_fon_adi_upper = turkish_upper_series(scored["fon_adi"])
    scored = scored.assign(
        strategy=bucket_from_names(scored_fon_adi_upper),
        sector=sector_from_names(scored_fon_adi_upper),
    )

    if config.validate_schemas:
        from fundexpert.schemas import ScoredCandidatesSchema
        scored = ScoredCandidatesSchema.validate(scored)

    # Optional news pass: query Tavily for top-K candidates by quant score,
    # subtract a fixed penalty for any with negative-news hits. Penalty is
    # applied *before* pick_top so picks actually shift.
    hits_by_code: dict[str, list] = {}
    search_counts = NewsSearchCounts()
    scored_pre = scored  # snapshot for counterfactual pick_top
    if config.news_enabled:
        scored, hits_by_code, search_counts = apply_negative_news_penalty(
            scored,
            top_k=config.n * config.news_config.query_top_k_multiplier,
            api_key=config.news_api_key,
            news_config=config.news_config,
        )

    selected, warning = pick_top(
        scored, n=config.n, max_per_type=max_per_type, max_per_sector=max_per_sector,
    )
    selection_meta: dict[str, Any] = {"mode": "quant"}
    if config.selection_mode == "llm":
        # The quant picks set the portfolio size the caps allow and stay in
        # the LLM shortlist; the LLM then chooses the funds and their weights.
        llm_selection = llm_pick(
            scored,
            selected,
            max_per_type=max_per_type,
            max_per_sector=max_per_sector,
            settings={
                "universe": config.universe,
                "risk_level": config.risk_level,
                "horizon": config.horizon,
                "volume_priority": config.volume_priority,
                "fee_priority": config.fee_priority,
                "momentum_priority": config.momentum_priority,
                "founder": config.founder,
            },
            config=config.llm_config,
            api_key=config.llm_api_key,
            news_titles_by_code={
                code: [hit.title for hit in hits] for code, hits in hits_by_code.items()
            },
        )
        weighted = llm_selection.weighted
        selection_meta = llm_selection.meta
    elif config.selection_mode == "quant":
        weighted = compute_weights(selected, config.selection_config)
    else:
        raise ValueError(f"Unsupported selection mode: {config.selection_mode!r}.")

    if config.validate_schemas:
        from fundexpert.schemas import SelectedPortfolioSchema
        weighted = SelectedPortfolioSchema.validate(weighted)

    # Project hits down to just the picked funds for the renderer.
    picked_codes = set(weighted["fon_kodu"].astype(str))
    hits_for_render = {
        code: [hit.to_render_dict() for hit in hits]
        for code, hits in hits_by_code.items()
        if code in picked_codes
    }

    # Compute "displaced" funds: those that would have been picked without the
    # news penalty but got pushed out by it. Only meaningful when news is on
    # and at least one fund got hits — otherwise pre/post pick_top runs are
    # identical by construction.
    displaced: list[dict[str, Any]] = []
    if config.news_enabled and hits_by_code and config.selection_mode == "quant":
        displaced = compute_displaced_funds(
            scored_pre=scored_pre,
            picked_codes=picked_codes,
            hits_by_code=hits_by_code,
            n=config.n,
            max_per_type=max_per_type,
            max_per_sector=max_per_sector,
            penalty=config.news_config.negative_news_penalty,
        )

    header = {
        "timestamp": config.now,
        "universe":  config.universe,
        "fund_scope": fund_scope,
        "investor_type": config.investor_type,
        "excluded_qualified_only": excluded_qualified_only,
        "candidate_total": total,
        "candidate_after_founder": candidate_after_founder,
        "candidate_kept":  len(horizoned),
        "founder": config.founder,
        "horizon":  config.horizon,
        "risk_level": config.risk_level,
        "volume_priority": config.volume_priority,
        "fee_priority": config.fee_priority,
        "momentum_priority": config.momentum_priority,
        "n": config.n,
        "max_per_type": max_per_type,
        "max_per_sector": max_per_sector,
        "warning": warning,
        "excluded_horizon": excluded_horizon,
        "max_risk": max_risk,
        "excluded_risk": excluded_risk,
        "selection_mode": config.selection_mode,
    }
    if config.selection_mode == "llm":
        header["llm_provider"] = selection_meta["provider"]
        header["llm_model"] = selection_meta["model"]

    if not config.news_enabled:
        news_meta: dict[str, Any] = {"enabled": False}
    else:
        news_meta = {
            "enabled": True,
            "key_present": bool(config.news_api_key),
            "top_k": config.news_config.query_top_k_multiplier * config.n,
            "total_hits": len(hits_by_code),
            "searches_total": search_counts.total,
            "searches_failed": search_counts.failed,
            "searches_timed_out": search_counts.timed_out,
            "displaced": displaced,
        }

    return PipelineResult(
        weighted=weighted,
        header=header,
        hits_for_render=hits_for_render,
        news_meta=news_meta,
        selection_meta=selection_meta,
    )
