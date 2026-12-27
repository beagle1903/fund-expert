"""Tavily search API client for the optional negative-news pass.

Issues per-company queries like
    "Ak Portföy" soruşturma dolandırıcılık ...
restricted to the last N days, and keeps the results that name the company
and contain a negative keyword. A small disk cache lets repeated runs
within the TTL skip the network entirely. A search that gets no usable
answer raises ``NewsSearchError``, so it never looks like "no negative
news"; ``penalty.py`` counts it and the portfolio run goes on. This module
is the *only* place fundexpert touches the network at runtime.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import logging
import os
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path

from fundexpert.news.match import mentions_keyword, names_company, news_name

# Request and response fields: https://docs.tavily.com/documentation/api-reference/endpoint/search
_TAVILY_ENDPOINT = "https://api.tavily.com/search"
# The most Tavily returns; a search costs the same credit for any number.
_RESULTS_PER_SEARCH = 20
_USER_AGENT = "fundexpert/0.1 (+local)"
_CACHE_NAME = re.compile(r"[0-9a-f]{64}\.json")
_MAX_RESPONSE_BYTES = 5 * 1024 * 1024

logger = logging.getLogger(__name__)


class NewsSearchError(Exception):
    """A search got no usable answer, which is not the same as finding no news."""


class NewsSearchTimeout(NewsSearchError):
    """The search ran out of time: its own request timeout or the pass deadline."""


@dataclass(frozen=True)
class NewsHit:
    """A single negative-news hit returned by Tavily for a fund."""

    title: str
    url: str
    published: datetime | None
    source: str

    def to_render_dict(self) -> dict:
        """Shape expected by render.table.render_portfolio's news footer."""
        out = {"title": self.title, "url": self.url, "source": self.source}
        if self.published is not None:
            out["published"] = self.published
        return out


def build_query(company_prefix: str, keywords: tuple[str, ...]) -> str:
    """Quote the company name for ``exact_match`` and add the keywords.

    Both only steer the search: Tavily documents no ``OR``, and in practice
    ``exact_match`` also returns pages without the phrase. ``_post_tavily``
    checks that a result has the name and a keyword.
    """
    if not company_prefix or not keywords:
        return ""
    return f'"{news_name(company_prefix)}" {" ".join(keywords)}'


def _build_payload(query: str, max_age_days: int,
                   allowed_domains: tuple[str, ...]) -> dict:
    payload: dict = {
        "query": query,
        "search_depth": "basic",
        "max_results": _RESULTS_PER_SEARCH,
        "exact_match": True,
        "start_date": (date.today() - timedelta(days=max_age_days)).isoformat(),
        # Without this, Tavily also returns pages it has no date for, however old.
        "filter_by_published_date": True,
    }
    if allowed_domains:
        payload["include_domains"] = list(allowed_domains)
    return payload


def _domain_of(url: str) -> str:
    """Extract a short source label from a URL (e.g. www.dunya.com → dunya.com)."""
    try:
        host = urllib.parse.urlparse(url).hostname or ""
    except ValueError:
        return ""
    return host.removeprefix("www.")


def _parse_published(raw: str | None) -> datetime | None:
    """Tavily documents "Tue, 11 Mar 2025 17:00:00 GMT"; the cache holds ISO dates."""
    if not raw:
        return None
    for parse in (datetime.fromisoformat, parsedate_to_datetime):
        try:
            return parse(raw)
        except (ValueError, TypeError):
            continue
    return None


def _cache_key(payload: dict, keywords: tuple[str, ...], max_results: int,
               excluded_domain_substrings: tuple[str, ...]) -> str:
    """Hash the whole request (it holds no API key) and the client-side filters,
    so changing any setting invalidates old entries."""
    parts = [payload, keywords, max_results, sorted(excluded_domain_substrings)]
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode("utf-8")).hexdigest()


def _hostname(url: str) -> str:
    try:
        return (urllib.parse.urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def _is_excluded(url: str, substrings: tuple[str, ...]) -> bool:
    if not substrings:
        return False
    host = _hostname(url)
    return any(s.lower() in host for s in substrings)


def _is_allowed(url: str, domains: tuple[str, ...]) -> bool:
    """Whether the URL is on one of the domains or a subdomain; no domains allows all."""
    if not domains:
        return True
    # Browsers read "\\" as "/", so they can see another host than urlparse does.
    if "\\" in url or not url.lower().startswith(("https://", "http://")):
        return False
    host = _hostname(url)
    return any(host == d.lower() or host.endswith(f".{d.lower()}") for d in domains)


def _read_cache(cache_dir: Path, key: str, ttl_seconds: int) -> list[NewsHit] | None:
    """Return cached hits if the cache entry exists and is fresh; else None."""
    path = cache_dir / f"{key}.json"
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    queried_at = payload.get("queried_at", 0)
    if time.time() - queried_at > ttl_seconds:
        return None
    return [
        NewsHit(
            title=item["title"],
            url=item["url"],
            published=_parse_published(item.get("published")),
            source=item["source"],
        )
        for item in payload.get("hits", [])
    ]


def prune_expired_cache(cache_dir: Path, ttl_seconds: int) -> None:
    """Delete cache entries older than the TTL, which are never read again."""
    cutoff = time.time() - ttl_seconds
    for path in cache_dir.glob("*.json"):
        try:
            if _CACHE_NAME.fullmatch(path.name) and path.stat().st_mtime < cutoff:
                path.unlink(missing_ok=True)
        except OSError as e:
            logger.info("News cache entry could not be pruned: %s", e)


def _write_cache(cache_dir: Path, key: str, hits: list[NewsHit]) -> None:
    try:
        cache_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = cache_dir / f"{key}.json"
        with tempfile.NamedTemporaryFile("w", delete=False, dir=cache_dir, encoding="utf-8") as tmp:
            json.dump({
                "queried_at": time.time(),
                "hits": [
                    {
                        "title": h.title,
                        "url": h.url,
                        "published": h.published.isoformat() if h.published else None,
                        "source": h.source,
                    }
                    for h in hits
                ],
            }, tmp, ensure_ascii=False)
            tmp_name = tmp.name
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, path)
    except OSError as e:
        logger.info("News cache write failed: %s", e)


def _seconds_left(deadline: float | None) -> float:
    """Seconds until the ``time.monotonic()`` deadline; infinite without one."""
    return float("inf") if deadline is None else deadline - time.monotonic()


def _read_body(resp: http.client.HTTPResponse, deadline: float | None) -> bytes:
    """Read the response, giving up at the deadline.

    The socket timeout restarts with every received byte, so a server that
    trickles data would never trip it. ``read1`` returns after each receive,
    which lets the deadline be checked in between.
    """
    body = bytearray()
    while len(body) < _MAX_RESPONSE_BYTES:
        if _seconds_left(deadline) <= 0:
            raise TimeoutError("news pass time limit reached")
        chunk = resp.read1(_MAX_RESPONSE_BYTES - len(body))
        if not chunk:
            break
        body += chunk
    return bytes(body)


def _post_tavily(payload: dict, api_key: str, timeout_seconds: int,
                 company_prefix: str, keywords: tuple[str, ...],
                 deadline: float | None = None) -> list[NewsHit]:
    """Tavily POST with retries. Raises one of ``_SEARCH_FAILURES`` on failure."""
    # http.client would reject such a key with an error that quotes it.
    if not (api_key.isascii() and api_key.isprintable()):
        raise NewsSearchError("API key has characters that a header cannot carry")
    req = urllib.request.Request(
        _TAVILY_ENDPOINT,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "User-Agent": _USER_AGENT,
        },
    )
    # Unredirected: urllib would send a normal header on to a redirect target.
    req.add_unredirected_header("Authorization", f"Bearer {api_key}")
    if not req.full_url.startswith("https://"):
        raise ValueError(f"Sadece HTTPS desteklenir, verilen URL: {req.full_url}")
    
    import ssl
    context = ssl.create_default_context()
    max_retries = 2
    for attempt in range(max_retries + 1):
        seconds_left = _seconds_left(deadline)
        if seconds_left <= 0:
            raise TimeoutError("news pass time limit reached")
        try:
            with urllib.request.urlopen(
                req, timeout=min(timeout_seconds, seconds_left), context=context
            ) as resp:
                raw_data = _read_body(resp, deadline)
                if len(raw_data) == _MAX_RESPONSE_BYTES:
                    logger.warning("Tavily response exactly 5MB, likely truncated.")
                data = json.loads(raw_data.decode("utf-8"))
            break
        except urllib.error.HTTPError as e:
            backoff = 2 ** attempt
            if (
                e.code in (429, 500, 502, 503, 504)
                and attempt < max_retries
                and backoff < _seconds_left(deadline)
            ):
                time.sleep(backoff)
                continue
            raise

    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        raise NewsSearchError("response has no result list")

    valid_results = []
    for r in data["results"]:
        # Tavily can return empty fields for an exact match.
        title = (r.get("title") or "").strip()
        url = r.get("url") or ""
        content = r.get("content") or ""
        if not title or not url:
            continue
            
        # Tavily also returns pages about other companies, or without bad news.
        text = title + " " + content
        if not (names_company(text, company_prefix) and mentions_keyword(text, keywords)):
            continue
            
        valid_results.append(
            NewsHit(
                title=title,
                url=url,
                published=_parse_published(r.get("published_date")),
                source=_domain_of(url),
            )
        )
    return valid_results


_SEARCH_FAILURES = (
    OSError,  # includes URLError, HTTPError, TimeoutError and dropped connections
    http.client.HTTPException,
    json.JSONDecodeError,
    UnicodeDecodeError,
    AttributeError,  # a result item of the wrong shape
    TypeError,
    NewsSearchError,
)


def _is_timeout(error: Exception) -> bool:
    # urllib wraps a timeout while connecting, but not one while reading.
    return isinstance(error, TimeoutError) or isinstance(
        getattr(error, "reason", None), TimeoutError
    )


def query_negative_news(
    company_prefix: str,
    keywords: tuple[str, ...],
    api_key: str,
    cache_dir: Path,
    ttl_seconds: int = 3600,
    max_age_days: int = 30,
    max_results: int = 3,
    timeout_seconds: int = 10,
    allowed_domains: tuple[str, ...] = (),
    excluded_domain_substrings: tuple[str, ...] = (),
    deadline: float | None = None,
) -> list[NewsHit]:
    """Search Tavily for negative news that names the company.

    Returns up to `max_results` hits from the last `max_age_days` days.
    Empty prefix or empty keywords → ``[]``. An empty list always means the
    search worked and found nothing: any failure (HTTP, JSON, timeout)
    raises ``NewsSearchError``, or ``NewsSearchTimeout`` when time ran out.
    Only successful responses are cached on disk, under ``cache_dir`` for
    ``ttl_seconds``.

    `deadline` is a ``time.monotonic()`` value. Requests, retries and backoff
    are cut to the time left before it.

    `allowed_domains` is forwarded to Tavily as ``include_domains`` —
    server-side restriction to trusted news outlets — and checked again on
    the returned URLs. Empty tuple → no restriction (broad search).
    `excluded_domain_substrings` is applied client-side: any hit whose
    hostname contains one of the substrings (case-insensitive) is dropped.
    Used as defense-in-depth against issuer-owned domains (e.g.
    ``*portfoy*``) slipping through.
    """
    query = build_query(company_prefix, keywords)
    if not query:
        return []

    payload = _build_payload(query, max_age_days, allowed_domains)
    key = _cache_key(payload, keywords, max_results, excluded_domain_substrings)
    cached = _read_cache(cache_dir, key, ttl_seconds)
    if cached is not None:
        return cached

    try:
        hits = _post_tavily(
            payload, api_key,
            timeout_seconds=timeout_seconds,
            company_prefix=company_prefix,
            keywords=keywords,
            deadline=deadline,
        )
    except _SEARCH_FAILURES as e:
        # After the deadline nobody waits for this search any more, and the
        # pass reports it itself.
        if _seconds_left(deadline) > 0:
            logger.warning("Haber sorgusu başarısız (%s): %s", company_prefix, e)
        error_type = NewsSearchTimeout if _is_timeout(e) else NewsSearchError
        raise error_type(str(e)) from e

    hits = [
        h for h in hits
        if _is_allowed(h.url, allowed_domains)
        and not _is_excluded(h.url, excluded_domain_substrings)
    ][:max_results]

    _write_cache(cache_dir, key, hits)
    return hits
