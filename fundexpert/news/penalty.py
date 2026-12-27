"""Apply the negative-news penalty to the top-K candidates by quant score.

Sits between ``score_candidates`` and ``pick_top``. For each of the top-K
funds (by quant score), issues a Tavily query for negative news; if any
result returns, subtracts a fixed penalty from that fund's score so it's
less likely to be picked.

This module is the *only* news entry point the rest of the pipeline knows
about. It encapsulates:
- the "skip everything if no API key" branch
- the top-K bound (we never query the full universe)
- the Tavily call (delegated to ``tavily.query_negative_news``)
- the time limit for the whole pass and the count of failed searches
- the score adjustment
- the per-fund hit dict for the renderer
"""

from __future__ import annotations

import logging
import queue
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

import pandas as pd

from fundexpert.news.match import extract_company_prefix
from fundexpert.news.tavily import (
    NewsHit,
    NewsSearchError,
    NewsSearchTimeout,
    prune_expired_cache,
    query_negative_news,
)
from fundexpert.config import NewsConfig

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class NewsSearchCounts:
    """How the searches of one news pass ended.

    These count searches, not funds: one search covers every top-K fund of the
    same company. ``failed`` is every search without a usable answer, so it
    includes ``timed_out``: the ones that ran out of time.
    """

    total: int = 0
    failed: int = 0
    timed_out: int = 0


def _run_searches(
    prefixes: list[str],
    search: Callable[[str], list[NewsHit]],
    max_workers: int,
    deadline: float,
) -> dict[str, list[NewsHit] | Exception]:
    """Search every prefix in parallel and return what finished by the deadline.

    A prefix missing from the result was still running or queued. This uses
    daemon threads because a ThreadPoolExecutor waits for its threads, both when
    its ``with`` block ends and when Python exits, so one stalled search could
    hold up the run. After the deadline queued searches never start, and a
    running one stops at its next socket timeout or deadline check.
    """
    waiting: queue.SimpleQueue[str] = queue.SimpleQueue()
    finished: queue.SimpleQueue[tuple[str, list[NewsHit] | Exception]] = queue.SimpleQueue()
    for prefix in prefixes:
        waiting.put(prefix)

    def work() -> None:
        while time.monotonic() < deadline:
            try:
                prefix = waiting.get_nowait()
            except queue.Empty:
                return
            try:
                outcome: list[NewsHit] | Exception = search(prefix)
            except Exception as e:
                outcome = e
            finished.put((prefix, outcome))

    for _ in range(min(max_workers, len(prefixes))):
        threading.Thread(target=work, name="news-search", daemon=True).start()

    outcomes: dict[str, list[NewsHit] | Exception] = {}
    while len(outcomes) < len(prefixes):
        try:
            prefix, outcome = finished.get(timeout=max(0.0, deadline - time.monotonic()))
        except queue.Empty:
            if time.monotonic() < deadline:
                continue  # Windows can end a timed wait a few milliseconds early
            break
        outcomes[prefix] = outcome
    return outcomes


def apply_negative_news_penalty(
    scored: pd.DataFrame,
    top_k: int,
    api_key: str | None,
    news_config: NewsConfig,
) -> tuple[pd.DataFrame, dict[str, list[NewsHit]], NewsSearchCounts]:
    """Penalise the top-K rows of ``scored`` for negative-news hits.

    Returns ``(adjusted_df, hits_by_fon_kodu, counts)``. ``adjusted_df`` has the
    same shape as ``scored`` with the score column adjusted in place for
    matched funds. ``hits_by_fon_kodu`` only contains entries for funds
    that returned at least one Tavily hit. ``counts`` says how many searches
    ran and how many of them failed.

    The pass returns within ``news_config.total_time_limit_seconds``. Failed
    and timed-out searches leave their funds' scores alone, while hits that did
    arrive still cost the penalty, so a partial pass can change the picks.

    If ``api_key`` is None or empty, the function logs a warning to stderr
    and returns ``scored`` unchanged with no hits and zero counts. This is the
    offline / missing-key path and is the most common failure mode.

    Funds outside the top-K are never queried. Their scores and the order
    of the returned DataFrame are otherwise untouched.
    """
    if not api_key:
        print(
            "Haber taraması atlandı: TAVILY_API_KEY tanımlı değil.",
            file=sys.stderr,
        )
        return scored, {}, NewsSearchCounts()

    if top_k <= 0 or scored.empty:
        return scored, {}, NewsSearchCounts()

    deadline = time.monotonic() + news_config.total_time_limit_seconds

    # Identify the top-K candidate indices by score (deterministic tie-breaking).
    top_indices = scored.sort_values(["score", "fon_kodu"], ascending=[False, True]).head(top_k).index

    hits_by_code: dict[str, list[NewsHit]] = {}
    adjusted = scored.copy()

    fon_adi_col = adjusted["fon_adi"]
    fon_kodu_col = adjusted["fon_kodu"]
    score_col = adjusted["score"]

    prefix_to_indices = {}
    for idx in top_indices:
        # The founder groups every spelling of a company's fund titles into one search.
        kurucu = adjusted.at[idx, "kurucu"] if "kurucu" in adjusted.columns else None
        prefix = extract_company_prefix(kurucu) or extract_company_prefix(fon_adi_col.at[idx])
        if prefix:
            prefix_to_indices.setdefault(prefix, []).append((
                idx, fon_kodu_col.at[idx], score_col.at[idx]
            ))

    def _query_for_prefix(prefix: str) -> list[NewsHit]:
        return query_negative_news(
            company_prefix=prefix,
            keywords=news_config.negative_news_keywords,
            api_key=api_key,
            cache_dir=news_config.cache_dir,
            ttl_seconds=news_config.cache_ttl_seconds,
            max_age_days=news_config.max_age_days,
            max_results=news_config.max_results_per_fund,
            timeout_seconds=news_config.query_timeout_seconds,
            allowed_domains=news_config.domain_allowlist,
            excluded_domain_substrings=news_config.excluded_domain_substrings,
            deadline=deadline,
        )

    # Before the queries, so it cannot race with the entries they write.
    prune_expired_cache(news_config.cache_dir, news_config.cache_ttl_seconds)

    outcomes = _run_searches(
        list(prefix_to_indices), _query_for_prefix, news_config.max_workers, deadline
    )
    unanswered = len(prefix_to_indices) - len(outcomes)
    updates = []
    failed = timed_out = unanswered
    for prefix, funds in prefix_to_indices.items():
        outcome = outcomes.get(prefix)
        if isinstance(outcome, Exception):
            failed += 1
            timed_out += isinstance(outcome, NewsSearchTimeout)
            if not isinstance(outcome, NewsSearchError):  # those are already logged
                print(f"Uyarı: Haber sorgusu sırasında hata oluştu: {outcome}", file=sys.stderr)
        elif outcome:
            for idx, code, score in funds:
                updates.append((idx, float(score) - news_config.negative_news_penalty, str(code), outcome))

    for idx, new_score, code, hits in updates:
        adjusted.at[idx, "score"] = new_score
        if "news_penalty" not in adjusted.columns:
            adjusted["news_penalty"] = 0.0
        adjusted.at[idx, "news_penalty"] = news_config.negative_news_penalty
        hits_by_code[code] = hits

    if timed_out and time.monotonic() >= deadline:
        logger.warning(
            "Haber taraması %g saniyelik süre sınırına ulaştı; %d arama zaman aşımına uğradı.",
            news_config.total_time_limit_seconds, timed_out,
        )

    counts = NewsSearchCounts(total=len(prefix_to_indices), failed=failed, timed_out=timed_out)
    return adjusted, hits_by_code, counts
