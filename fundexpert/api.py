"""FastAPI boundary for the local Fundexpert web application."""

from __future__ import annotations

import logging
import math
import os
import threading
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlsplit

import pandas as pd
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from fundexpert.build_profile import (
    BuildProfile,
    BuildProfileError,
    BuildProfileResponse,
    load_build_profile,
    save_build_profile,
)
from fundexpert.config import (
    DATA_ROOT,
    DEFAULT_INVESTOR_TYPE,
    HISTORY_DIR,
    DiversificationMode,
    FundScope,
    InvestorType,
    LLMConfig,
    LLMProvider,
    SelectionMode,
)
from fundexpert.data.bundle import (
    ActiveDataBundle,
    BundleValidationError,
    DataBundleManifest,
    load_bundle_frames,
    resolve_active_bundle,
)
from fundexpert.data.merge import merge_universe
from fundexpert.data.refresh import (
    DataRefreshBusyError,
    DataRefreshError,
    DataRefreshResult,
    refresh_universe,
)
from fundexpert.eligibility import filter_by_investor_type
from fundexpert.founders import available_founders
from fundexpert.fund_scope import FundScopeUnavailableError, filter_by_fund_scope
from fundexpert.history.store import save_run
from fundexpert.llm.client import LLMError, api_key_from_env, provider_spec
from fundexpert.pipeline import PipelineConfig, run_pipeline
from fundexpert.select.pick import SelectionWarning
from fundexpert.utils.rules import (
    CATEGORY_PATTERN,
    MAX_CATEGORY_LENGTH,
    MAX_CLASSIFICATION_RULES,
    MAX_EXCLUSION_RULES,
    MAX_KEYWORD_LENGTH,
    RulesError,
    UserRulesInvalidError,
    get_editable_rules,
    reload_rules,
    reset_editable_rules,
    save_editable_rules,
)
from fundexpert.utils.text import turkish_lower

logger = logging.getLogger(__name__)

Universe = Literal["tefas", "befas"]
Priority = Literal["low", "medium", "high"]
Horizon = Literal["short", "medium", "long"]

# The only names this API answers to; the port does not matter.
_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _is_loopback_origin(origin: str) -> bool:
    try:
        parts = urlsplit(origin)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and parts.hostname in _LOOPBACK_HOSTS


async def _reject_foreign_origin(request: Request) -> None:
    """Refuse a state-changing request that a page on another site sent.

    Browsers always send ``Origin`` with these methods, so a request without it
    comes from a script or a tool such as curl.
    """
    origin = request.headers.get("origin")
    if request.method in _SAFE_METHODS or origin is None or _is_loopback_origin(origin):
        return
    raise HTTPException(
        status_code=403,
        detail={
            "code": "FORBIDDEN_ORIGIN",
            "message": "Only pages served from this computer can change data.",
        },
    )


app = FastAPI(
    title="Fundexpert API",
    version="0.1.0",
    dependencies=[Depends(_reject_foreign_origin)],
)
# Stops DNS rebinding: a foreign name that resolves to 127.0.0.1 gets a 400.
app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=[f"[{host}]" if ":" in host else host for host in _LOOPBACK_HOSTS],
)


class GenerateRequest(BaseModel):
    """Strict public request contract for portfolio generation."""

    model_config = ConfigDict(extra="forbid", strict=True)

    universe: Universe
    fund_scope: FundScope = "open"
    investor_type: InvestorType = DEFAULT_INVESTOR_TYPE
    risk_level: Priority = "medium"
    horizon: Horizon = "medium"
    volume_priority: Priority = "medium"
    fee_priority: Priority = "medium"
    momentum_priority: Priority = "medium"
    n: int = Field(default=8, ge=1, le=20)
    diversification_mode: DiversificationMode = "balanced"
    max_per_type: int | None = Field(default=None, ge=1, le=20)
    max_per_sector: int | None = Field(default=None, ge=1, le=20)
    founder: str | None = Field(default=None, min_length=1, max_length=200)
    news_enabled: bool = False
    refresh_data: bool = False
    # False for runs the user did not ask for, such as the dashboard's first load.
    save_history: bool = True
    selection_mode: SelectionMode = "quant"
    llm_provider: LLMProvider = "openrouter"
    llm_model: str | None = Field(
        default=None, min_length=1, max_length=120, pattern=r"^[A-Za-z0-9._:/@-]+$"
    )


class ScoreBreakdown(BaseModel):
    return_contrib: float
    volume_contrib: float
    fee_contrib: float
    momentum_contrib: float
    risk_penalty: float
    news_penalty: float


class PortfolioFund(BaseModel):
    fon_kodu: str
    fon_adi: str
    strategy: str
    sector: str
    display_weight_pct: int
    score: float
    risk: int | None
    horizon_return_pct: float | None
    management_fee_pct: float | None
    aum_try: float | None
    breakdown: ScoreBreakdown
    reason: str | None = None


class DataSnapshot(BaseModel):
    universe: Universe
    bundle_id: str
    source: str
    exported_at: datetime
    imported_at: datetime | None
    row_count: int


class DataFileStatus(BaseModel):
    filename: str
    exported_at: datetime
    reported_rows: int
    actual_rows: int
    sha256: str


class UniverseDataStatus(BaseModel):
    universe: Universe
    available: bool
    snapshot: DataSnapshot | None = None
    files: list[DataFileStatus] = Field(default_factory=list)
    error: dict[str, str] | None = None


class DataStatusResponse(BaseModel):
    universes: list[UniverseDataStatus]


class DataRefreshRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    universe: Universe
    force: bool = False


class DataRefreshResponse(BaseModel):
    universe: Universe
    refreshed: bool
    snapshot: DataSnapshot


class FounderOption(BaseModel):
    name: str
    fund_count: int


class FoundersResponse(BaseModel):
    universe: Universe
    fund_scope: FundScope
    investor_type: InvestorType
    founders: list[FounderOption]


class ClassificationRule(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    keyword: str = Field(min_length=1, max_length=MAX_KEYWORD_LENGTH)
    category: str = Field(
        min_length=1, max_length=MAX_CATEGORY_LENGTH, pattern=CATEGORY_PATTERN
    )

    @field_validator("keyword")
    @classmethod
    def normalize_keyword(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Keyword cannot be blank.")
        return normalized


class SelectionRules(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    bucket_rules: list[ClassificationRule] = Field(max_length=MAX_CLASSIFICATION_RULES)
    sector_rules: list[ClassificationRule] = Field(max_length=MAX_CLASSIFICATION_RULES)
    exclusion_rules: list[str] = Field(max_length=MAX_EXCLUSION_RULES)

    @field_validator("exclusion_rules")
    @classmethod
    def normalize_exclusions(cls, values: list[str]) -> list[str]:
        normalized = [value.strip() for value in values]
        if any(not value for value in normalized):
            raise ValueError("Exclusion keywords cannot be blank.")
        if any(len(value) > MAX_KEYWORD_LENGTH for value in normalized):
            raise ValueError(
                f"Exclusion keywords can have at most {MAX_KEYWORD_LENGTH} characters."
            )
        return normalized

    @model_validator(mode="after")
    def reject_duplicate_keywords(self) -> "SelectionRules":
        groups = (
            ("strategy", [rule.keyword for rule in self.bucket_rules]),
            ("sector", [rule.keyword for rule in self.sector_rules]),
            ("exclusion", self.exclusion_rules),
        )
        for label, values in groups:
            normalized = [turkish_lower(value) for value in values]
            if len(normalized) != len(set(normalized)):
                raise ValueError(f"Duplicate {label} keywords are not allowed.")
        return self


class PortfolioHeader(BaseModel):
    timestamp: datetime
    universe: Universe
    fund_scope: FundScope
    investor_type: InvestorType = DEFAULT_INVESTOR_TYPE
    # Qualified-investor-only (Serbest) funds the investor type removed.
    excluded_qualified_only: int = 0
    candidate_total: int
    candidate_after_founder: int
    candidate_kept: int
    founder: str | None
    horizon: Horizon
    risk_level: Priority
    volume_priority: Priority
    fee_priority: Priority
    momentum_priority: Priority
    n: int
    warning: SelectionWarning | None
    excluded_horizon: int
    # Highest SRRI value the risk level allows (None: no limit), and how many
    # funds above it or without a rating were removed.
    max_risk: int | None = None
    excluded_risk: int = 0
    selection_mode: SelectionMode = "quant"
    llm_provider: LLMProvider | None = None
    llm_model: str | None = None


class NewsHitResponse(BaseModel):
    title: str
    url: str
    source: str
    published: datetime | None = None


class DisplacedFundResponse(BaseModel):
    fon_kodu: str
    fon_adi: str
    score_pre: float
    score_post: float
    hits: list[NewsHitResponse]


class NewsMetaResponse(BaseModel):
    enabled: bool
    key_present: bool | None = None
    top_k: int | None = None
    total_hits: int = 0
    # Searches, not funds: one search covers every fund of the same company.
    # searches_failed includes searches_timed_out.
    searches_total: int = 0
    searches_failed: int = 0
    searches_timed_out: int = 0
    displaced: list[DisplacedFundResponse] = Field(default_factory=list)


class FundRef(BaseModel):
    fon_kodu: str
    fon_adi: str


class SelectionMetaResponse(BaseModel):
    mode: SelectionMode
    provider: LLMProvider | None = None
    model: str | None = None
    attempts: int = 0
    shortlist_size: int = 0
    replaced: list[FundRef] = Field(default_factory=list)
    added: list[FundRef] = Field(default_factory=list)


class GenerateResponse(BaseModel):
    weighted: list[PortfolioFund]
    header: PortfolioHeader
    hits_for_render: dict[str, list[NewsHitResponse]]
    news_meta: NewsMetaResponse
    selection: SelectionMetaResponse
    data_snapshot: DataSnapshot


_LLM_ERROR_STATUS = {
    LLMError.KEY_MISSING: 503,
    LLMError.UNAVAILABLE: 502,
    LLMError.INVALID_RESPONSE: 502,
}


def _llm_http_error(exc: LLMError) -> HTTPException:
    return HTTPException(
        status_code=_LLM_ERROR_STATUS.get(exc.code, 502),
        detail={"code": exc.code, "message": str(exc)},
    )


@dataclass(frozen=True)
class _CachedCandidates:
    fingerprint: str
    candidates: pd.DataFrame
    manifest: DataBundleManifest


class DataUnavailableError(RuntimeError):
    """Internal marker for invalid or unavailable local data."""


_cache: dict[str, _CachedCandidates] = {}
_cache_lock = threading.Lock()


def clear_candidate_cache() -> None:
    """Clear the process-local data cache, primarily for tests and tooling."""
    with _cache_lock:
        _cache.clear()


def _refresh_data(
    universe: Universe,
    *,
    force: bool = False,
) -> DataRefreshResult:
    try:
        result = refresh_universe(
            universe,
            DATA_ROOT,
            force=force,
        )
    except DataRefreshBusyError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "REFRESH_BUSY",
                "message": "Another data refresh is already running.",
            },
        ) from exc
    except DataRefreshError as exc:
        logger.warning("Data refresh failed for %s.", universe, exc_info=True)
        raise HTTPException(
            status_code=503,
            detail={
                "code": "REFRESH_FAILED",
                "message": str(exc),
            },
        ) from exc
    if result.refreshed:
        clear_candidate_cache()
    return result


def _load_candidates(bundle: ActiveDataBundle) -> pd.DataFrame:
    frames = load_bundle_frames(bundle)
    return merge_universe(frames, universe=bundle.manifest.universe)


def get_cached_candidates(universe: Universe) -> tuple[pd.DataFrame, DataBundleManifest]:
    """Return candidates keyed by the complete active-bundle fingerprint."""
    try:
        active = resolve_active_bundle(universe, DATA_ROOT)
    except (BundleValidationError, OSError, UnicodeError, ValueError) as exc:
        raise DataUnavailableError(f"Data for {universe} is unavailable.") from exc

    with _cache_lock:
        cached = _cache.get(universe)
        if cached is not None and cached.fingerprint == active.fingerprint:
            return cached.candidates, cached.manifest

    try:
        candidates = _load_candidates(active)
    except (BundleValidationError, OSError, UnicodeError, ValueError, KeyError) as exc:
        raise DataUnavailableError(f"Data for {universe} is unavailable.") from exc

    entry = _CachedCandidates(
        fingerprint=active.fingerprint,
        candidates=candidates,
        manifest=active.manifest,
    )
    with _cache_lock:
        _cache[universe] = entry
    return entry.candidates, entry.manifest


def _scoped_candidates(
    candidates: pd.DataFrame,
    fund_scope: FundScope,
    universe: Universe,
    investor_type: InvestorType,
) -> pd.DataFrame:
    """Return the funds a run with this scope and investor type may pick from."""
    try:
        scoped = filter_by_fund_scope(candidates, fund_scope, universe)
    except FundScopeUnavailableError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "FUND_SCOPE_UNAVAILABLE",
                "message": (
                    f"The local {universe.upper()} data cannot serve this fund scope. "
                    "Refresh the data and try again."
                ),
            },
        ) from exc
    eligible, _ = filter_by_investor_type(scoped, investor_type)
    return eligible


def _safe_number(value: Any) -> float:
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError("Portfolio output contains a non-finite score.")
    return numeric


def _optional_number(value: Any) -> float | None:
    if value is None or pd.isna(value):
        return None
    numeric = float(value)
    return numeric if math.isfinite(numeric) else None


def _project_portfolio(weighted: pd.DataFrame) -> list[PortfolioFund]:
    projected: list[PortfolioFund] = []
    has_reasons = "llm_reason" in weighted.columns
    for _, row in weighted.iterrows():
        risk = None if pd.isna(row["risk"]) else int(row["risk"])
        projected.append(
            PortfolioFund(
                fon_kodu=str(row["fon_kodu"]),
                fon_adi="" if pd.isna(row["fon_adi"]) else str(row["fon_adi"]),
                strategy=str(row["strategy"]),
                sector=str(row["sector"]),
                display_weight_pct=int(row["display_weight_pct"]),
                score=_safe_number(row["score"]),
                risk=risk,
                horizon_return_pct=_optional_number(row.get("R")),
                management_fee_pct=_optional_number(row.get("applied_management_fee_pct")),
                aum_try=_optional_number(row.get("aum_last")),
                breakdown=ScoreBreakdown(
                    return_contrib=_safe_number(row["return_contrib"]),
                    volume_contrib=_safe_number(row["volume_contrib"]),
                    fee_contrib=_safe_number(row["fee_contrib"]),
                    momentum_contrib=_safe_number(row["momentum_contrib"]),
                    risk_penalty=_safe_number(row["risk_penalty"]),
                    news_penalty=_safe_number(row["news_penalty"]),
                ),
                reason=str(row["llm_reason"]) if has_reasons else None,
            )
        )
    return projected


def _status_for(universe: Universe) -> UniverseDataStatus:
    try:
        manifest = resolve_active_bundle(universe, DATA_ROOT).manifest
    except (BundleValidationError, OSError, UnicodeError, ValueError, KeyError, TypeError):
        logger.warning("Data status unavailable for %s.", universe, exc_info=True)
        return UniverseDataStatus(
            universe=universe,
            available=False,
            error={
                "code": "DATA_UNAVAILABLE",
                "message": f"Data for {universe.upper()} is unavailable or invalid.",
            },
        )

    return UniverseDataStatus(
        universe=universe,
        available=True,
        snapshot=DataSnapshot.model_validate(manifest.to_snapshot_dict()),
        files=[DataFileStatus.model_validate(item.to_dict()) for item in manifest.files],
    )


def _project_selection_rules(raw_rules: dict[str, Any]) -> SelectionRules:
    return SelectionRules(
        bucket_rules=[
            ClassificationRule(keyword=keyword, category=category)
            for keyword, category in raw_rules.get("bucket_rules", [])
        ],
        sector_rules=[
            ClassificationRule(keyword=keyword, category=category)
            for keyword, category in raw_rules.get("sector_rules", [])
        ],
        exclusion_rules=raw_rules.get("exclusion_rules", []),
    )


def _serialize_selection_rules(rules: SelectionRules) -> dict[str, Any]:
    return {
        "bucket_rules": [
            [rule.keyword, rule.category] for rule in rules.bucket_rules
        ],
        "sector_rules": [
            [rule.keyword, rule.category] for rule in rules.sector_rules
        ],
        "exclusion_rules": rules.exclusion_rules,
    }


@app.get("/api/data-status", response_model=DataStatusResponse)
def get_data_status() -> DataStatusResponse:
    return DataStatusResponse(universes=[_status_for("tefas"), _status_for("befas")])


@app.post("/api/data-refresh", response_model=DataRefreshResponse)
def refresh_data(req: DataRefreshRequest) -> DataRefreshResponse:
    result = _refresh_data(
        req.universe,
        force=req.force,
    )
    return DataRefreshResponse(
        universe=req.universe,
        refreshed=result.refreshed,
        snapshot=DataSnapshot.model_validate(result.manifest.to_snapshot_dict()),
    )


@app.get("/api/founders", response_model=FoundersResponse)
def get_founders(
    universe: Universe,
    fund_scope: FundScope = "open",
    investor_type: InvestorType = DEFAULT_INVESTOR_TYPE,
) -> FoundersResponse:
    try:
        candidates, _ = get_cached_candidates(universe)
    except DataUnavailableError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "DATA_UNAVAILABLE",
                "message": f"Data for {universe.upper()} is unavailable or invalid.",
            },
        ) from exc
    scoped = _scoped_candidates(candidates, fund_scope, universe, investor_type)
    return FoundersResponse(
        universe=universe,
        fund_scope=fund_scope,
        investor_type=investor_type,
        founders=[
            FounderOption.model_validate(founder)
            for founder in available_founders(scoped)
        ],
    )


def _rules_http_error(exc: Exception) -> HTTPException:
    logger.warning("Selection rules are unavailable.", exc_info=exc)
    if isinstance(exc, UserRulesInvalidError):
        detail = {
            "code": "USER_RULES_INVALID",
            "message": (
                "Your saved selection rules (~/.fundexpert/selection_rules.json) "
                f"are damaged. {exc} Fix the file, or reset to the defaults "
                "in Edit Selection Rules."
            ),
        }
    else:
        detail = {
            "code": "RULES_UNAVAILABLE",
            "message": "Selection rules are unavailable or invalid.",
        }
    return HTTPException(status_code=503, detail=detail)


@app.get("/api/selection-rules", response_model=SelectionRules)
def get_selection_rules() -> SelectionRules:
    try:
        return _project_selection_rules(get_editable_rules())
    except (RulesError, ValueError, TypeError) as exc:
        raise _rules_http_error(exc) from exc


@app.get("/api/build-profile", response_model=BuildProfileResponse)
def get_build_profile() -> BuildProfileResponse:
    """Return the validated profile consumed by the build-portfolio plugin."""

    try:
        profile, profile_path, source = load_build_profile()
    except BuildProfileError as exc:
        logger.warning("Build-plugin profile is unavailable.", exc_info=True)
        raise HTTPException(
            status_code=503,
            detail={
                "code": "BUILD_PROFILE_UNAVAILABLE",
                "message": "Build-plugin profile is unavailable or invalid.",
            },
        ) from exc
    return BuildProfileResponse(
        profile=profile,
        profile_path=str(profile_path),
        source=source,
    )


@app.put("/api/build-profile", response_model=BuildProfileResponse)
def update_build_profile(req: BuildProfile) -> BuildProfileResponse:
    """Atomically replace the profile consumed by the build-portfolio plugin."""

    try:
        profile, profile_path = save_build_profile(req)
    except BuildProfileError as exc:
        logger.exception("Build-plugin profile could not be saved.")
        raise HTTPException(
            status_code=500,
            detail={
                "code": "BUILD_PROFILE_SAVE_FAILED",
                "message": "Build-plugin profile could not be saved.",
            },
        ) from exc
    return BuildProfileResponse(
        profile=profile,
        profile_path=str(profile_path),
        source="saved",
    )


@app.put("/api/selection-rules", response_model=SelectionRules)
def update_selection_rules(req: SelectionRules) -> SelectionRules:
    try:
        save_editable_rules(_serialize_selection_rules(req))
        return _project_selection_rules(get_editable_rules())
    except RulesError as exc:
        raise _rules_http_error(exc) from exc
    except (OSError, ValueError, TypeError) as exc:
        logger.exception("Selection rules could not be saved.")
        raise HTTPException(
            status_code=500,
            detail={
                "code": "RULES_SAVE_FAILED",
                "message": "Selection rules could not be saved.",
            },
        ) from exc


@app.delete("/api/selection-rules", response_model=SelectionRules)
def reset_selection_rules() -> SelectionRules:
    """Discard the user's rule edits and return the defaults."""

    try:
        reset_editable_rules()
        return _project_selection_rules(get_editable_rules())
    except RulesError as exc:
        raise _rules_http_error(exc) from exc
    except (OSError, ValueError, TypeError) as exc:
        logger.exception("Selection rules could not be reset.")
        raise HTTPException(
            status_code=500,
            detail={
                "code": "RULES_RESET_FAILED",
                "message": "Selection rules could not be reset.",
            },
        ) from exc


@app.post("/api/generate", response_model=GenerateResponse)
def generate_portfolio(req: GenerateRequest) -> GenerateResponse:
    llm_api_key = None
    if req.selection_mode == "llm":
        # Fail before any refresh or scoring when the provider has no key.
        llm_api_key = api_key_from_env(req.llm_provider)
        if llm_api_key is None:
            spec = provider_spec(req.llm_provider)
            raise _llm_http_error(LLMError(
                LLMError.KEY_MISSING,
                f"{spec.label} needs an API key in the {spec.api_key_env} environment variable.",
            ))

    # Also before any refresh: a run must not fall back to other rules.
    try:
        reload_rules()
    except RulesError as exc:
        raise _rules_http_error(exc) from exc

    if req.refresh_data:
        _refresh_data(req.universe)

    try:
        candidates, manifest = get_cached_candidates(req.universe)
    except DataUnavailableError as exc:
        logger.warning("Portfolio generation has no usable %s data.", req.universe, exc_info=True)
        raise HTTPException(
            status_code=503,
            detail={
                "code": "DATA_UNAVAILABLE",
                "message": f"Data for {req.universe.upper()} is unavailable or invalid.",
            },
        ) from exc

    scoped = _scoped_candidates(
        candidates, req.fund_scope, req.universe, req.investor_type
    )

    if req.founder is not None:
        valid_founders = {
            str(founder["name"]) for founder in available_founders(scoped)
        }
        if req.founder not in valid_founders:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "INVALID_FOUNDER",
                    "message": (
                        f"Founder is not available in the active "
                        f"{req.universe.upper()} data for this fund scope and investor type."
                    ),
                },
            )

    config = PipelineConfig(
        universe=req.universe,
        fund_scope=req.fund_scope,
        investor_type=req.investor_type,
        risk_level=req.risk_level,
        horizon=req.horizon,
        volume_priority=req.volume_priority,
        fee_priority=req.fee_priority,
        momentum_priority=req.momentum_priority,
        n=req.n,
        diversification_mode=req.diversification_mode,
        max_per_type=req.max_per_type,
        max_per_sector=req.max_per_sector,
        founder=req.founder,
        now=datetime.now(),
        news_enabled=req.news_enabled,
        news_api_key=os.environ.get("TAVILY_API_KEY") if req.news_enabled else None,
        selection_mode=req.selection_mode,
        llm_config=LLMConfig(provider=req.llm_provider, model=req.llm_model),
        llm_api_key=llm_api_key,
    )

    try:
        result = run_pipeline(candidates, config)
        weighted = _project_portfolio(result.weighted)
        header = PortfolioHeader.model_validate(result.header)
        hits = {
            code: [NewsHitResponse.model_validate(hit) for hit in items]
            for code, items in result.hits_for_render.items()
        }
        news_meta = NewsMetaResponse.model_validate(result.news_meta)
        selection = SelectionMetaResponse.model_validate(result.selection_meta)
    except LLMError as exc:
        logger.warning("LLM selection failed: %s", exc)
        raise _llm_http_error(exc) from exc
    except Exception as exc:
        logger.exception("Unexpected portfolio generation failure.")
        raise HTTPException(
            status_code=500,
            detail={
                "code": "INTERNAL_ERROR",
                "message": "Portfolio generation failed unexpectedly.",
            },
        ) from exc

    if req.save_history:
        history_header = dict(result.header)
        history_header["data_snapshot"] = manifest.to_snapshot_dict()
        try:
            save_run(result.weighted, history_header, history_dir=HISTORY_DIR)
        except OSError:
            logger.warning("Portfolio history could not be saved.", exc_info=True)

    return GenerateResponse(
        weighted=weighted,
        header=header,
        hits_for_render=hits,
        news_meta=news_meta,
        selection=selection,
        data_snapshot=DataSnapshot.model_validate(manifest.to_snapshot_dict()),
    )
