import os
import subprocess
import sys
import threading
import time
from datetime import datetime
from unittest.mock import patch

import pandas as pd
import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

from fundexpert.news.penalty import NewsSearchCounts, apply_negative_news_penalty
from fundexpert.news.tavily import NewsHit, NewsSearchError, NewsSearchTimeout
from fundexpert.config import NewsConfig


@pytest.fixture
def scored():
    """5 candidates ranked by quant score, descending."""
    return pd.DataFrame({
        "fon_kodu": ["A", "B", "C", "D", "E"],
        "fon_adi":  [
            "AK PORTFÖY HİSSE FON",
            "BNP PORTFÖY DEĞİŞKEN FON",
            "CORE PORTFÖY KARMA FON",
            "DENEME PORTFÖY FON SEPETİ FON",
            "EFG PORTFÖY HİSSE FON",
        ],
        "score":    [0.90, 0.80, 0.70, 0.60, 0.50],
    })


@pytest.fixture
def cache_dir(tmp_path):
    return tmp_path / "news_cache"


def _make_hit(title: str = "BAD") -> list[NewsHit]:
    return [NewsHit(title=title, url="https://x.com/p",
                    published=datetime(2026, 4, 30), source="x.com")]


def test_no_api_key_skips_news_pass_with_warning(scored, cache_dir, capsys):
    out, hits, counts = apply_negative_news_penalty(
        scored, top_k=3, api_key=None, news_config=NewsConfig(negative_news_keywords=("ceza",), negative_news_penalty=0.20, cache_dir=cache_dir),
    )
    pd.testing.assert_frame_equal(out, scored)
    assert hits == {}
    err = capsys.readouterr().err
    assert "TAVILY_API_KEY tanımlı değil" in err


def test_empty_api_key_string_also_skips(scored, cache_dir, capsys):
    out, hits, counts = apply_negative_news_penalty(
        scored, top_k=3, api_key="", news_config=NewsConfig(negative_news_keywords=("ceza",), negative_news_penalty=0.20, cache_dir=cache_dir),
    )
    assert hits == {}
    pd.testing.assert_frame_equal(out, scored)
    assert "TAVILY_API_KEY" in capsys.readouterr().err


def test_top_k_zero_returns_unchanged(scored, cache_dir):
    out, hits, counts = apply_negative_news_penalty(
        scored, top_k=0, api_key="k", news_config=NewsConfig(negative_news_keywords=("ceza",), negative_news_penalty=0.20, cache_dir=cache_dir),
    )
    pd.testing.assert_frame_equal(out, scored)
    assert hits == {}


def test_empty_dataframe_returns_unchanged(cache_dir):
    empty = pd.DataFrame(columns=["fon_kodu", "fon_adi", "score"])
    out, hits, counts = apply_negative_news_penalty(
        empty, top_k=5, api_key="k", news_config=NewsConfig(negative_news_keywords=("ceza",), negative_news_penalty=0.20, cache_dir=cache_dir),
    )
    assert len(out) == 0
    assert hits == {}


def test_only_top_k_funds_are_queried(scored, cache_dir):
    """Funds outside top_k must NOT trigger a Tavily call."""
    with patch("fundexpert.news.penalty.query_negative_news",
               return_value=[]) as mock:
        apply_negative_news_penalty(
        scored, top_k=2, api_key="k", news_config=NewsConfig(negative_news_keywords=("ceza",), negative_news_penalty=0.20, cache_dir=cache_dir),
        )
    assert mock.call_count == 2
    # The two highest-scoring rows are A (0.90) and B (0.80).
    queried_prefixes = [c.kwargs["company_prefix"] for c in mock.call_args_list]
    assert sorted(queried_prefixes) == ["AK PORTFÖY", "BNP PORTFÖY"]


def test_top_k_ties_are_broken_by_fund_code(cache_dir):
    tied = pd.DataFrame({
        "fon_kodu": ["B", "A"],
        "fon_adi": ["BETA PORTFÖY FON", "ALFA PORTFÖY FON"],
        "score": [0.8, 0.8],
    })
    with patch("fundexpert.news.penalty.query_negative_news", return_value=[]) as mock:
        apply_negative_news_penalty(
            tied,
            top_k=1,
            api_key="k",
            news_config=NewsConfig(
                negative_news_keywords=("ceza",),
                cache_dir=cache_dir,
                max_workers=1,
            ),
        )

    assert mock.call_count == 1
    assert mock.call_args.kwargs["company_prefix"] == "ALFA PORTFÖY"


def test_matched_fund_loses_penalty_amount(scored, cache_dir):
    """Tavily returning a hit for one fund deducts exactly `penalty` from its score."""
    def fake_query(company_prefix, **_kw):
        return _make_hit() if company_prefix == "BNP PORTFÖY" else []
    with patch("fundexpert.news.penalty.query_negative_news", side_effect=fake_query):
        out, hits, counts = apply_negative_news_penalty(
        scored, top_k=5, api_key="k", news_config=NewsConfig(negative_news_keywords=("ceza",), negative_news_penalty=0.20, cache_dir=cache_dir),
        )
    # B (BNP PORTFÖY) had 0.80 → 0.60 after −0.20.
    assert out.loc[out["fon_kodu"] == "B", "score"].iloc[0] == pytest.approx(0.60)
    # All other rows unchanged.
    for code, expected in [("A", 0.90), ("C", 0.70), ("D", 0.60), ("E", 0.50)]:
        assert out.loc[out["fon_kodu"] == code, "score"].iloc[0] == pytest.approx(expected)
    assert list(hits.keys()) == ["B"]
    assert hits["B"][0].title == "BAD"
    assert out.loc[out["fon_kodu"] == "B", "news_penalty"].iloc[0] == pytest.approx(0.20)
    for code in ("A", "C", "D", "E"):
        assert out.loc[out["fon_kodu"] == code, "news_penalty"].iloc[0] == pytest.approx(0.0)


def test_news_pass_prunes_expired_cache_entries(scored, cache_dir):
    cache_dir.mkdir()
    expired = cache_dir / f"{'a' * 64}.json"
    expired.write_text("{}", encoding="utf-8")
    os.utime(expired, (0, 0))

    with patch("fundexpert.news.penalty.query_negative_news", return_value=[]):
        apply_negative_news_penalty(
            scored, top_k=1, api_key="k", news_config=NewsConfig(cache_dir=cache_dir),
        )

    assert not expired.exists()


def test_no_matches_returns_empty_hits_dict(scored, cache_dir):
    """When no fund has news hits, no penalties applied and dict is empty."""
    with patch("fundexpert.news.penalty.query_negative_news", return_value=[]):
        out, hits, counts = apply_negative_news_penalty(
        scored, top_k=5, api_key="k", news_config=NewsConfig(negative_news_keywords=("ceza",), negative_news_penalty=0.20, cache_dir=cache_dir),
        )
    pd.testing.assert_frame_equal(out, scored)
    assert hits == {}


def test_binary_penalty_one_or_many_hits_same_amount(scored, cache_dir):
    """1 hit and 5 hits both produce exactly one −0.20 deduction."""
    many_hits = [
        NewsHit(title=f"hit {i}", url=f"https://x/{i}",
                published=datetime(2026, 4, 30), source="x.com")
        for i in range(5)
    ]
    with patch("fundexpert.news.penalty.query_negative_news", return_value=many_hits):
        out, hits, counts = apply_negative_news_penalty(
        scored, top_k=1, api_key="k", news_config=NewsConfig(negative_news_keywords=("ceza",), negative_news_penalty=0.20, cache_dir=cache_dir),
        )
    assert out.loc[out["fon_kodu"] == "A", "score"].iloc[0] == pytest.approx(0.70)
    assert len(hits["A"]) == 5  # Hits dict still carries all of them for display.


def test_allowed_domains_and_exclusions_forwarded_to_tavily(scored, cache_dir):
    """Allowlist + issuer-exclusion config must reach query_negative_news."""
    with patch("fundexpert.news.penalty.query_negative_news",
               return_value=[]) as mock:
        apply_negative_news_penalty(
        scored, top_k=1, api_key="k", news_config=NewsConfig(negative_news_keywords=("ceza",), negative_news_penalty=0.20, cache_dir=cache_dir, domain_allowlist=("dunya.com", "kap.org.tr"), excluded_domain_substrings=("portfoy",)),
        )
    kwargs = mock.call_args.kwargs
    assert kwargs["allowed_domains"] == ("dunya.com", "kap.org.tr")
    assert kwargs["excluded_domain_substrings"] == ("portfoy",)


def test_fund_with_empty_company_prefix_is_skipped(cache_dir):
    """A fund whose name is empty-ish shouldn't generate a Tavily call."""
    df = pd.DataFrame({
        "fon_kodu": ["A", "B"],
        "fon_adi":  ["", "REAL PORTFÖY FON"],
        "score":    [0.99, 0.50],
    })
    with patch("fundexpert.news.penalty.query_negative_news",
               return_value=[]) as mock:
        apply_negative_news_penalty(
        df, top_k=5, api_key="k", news_config=NewsConfig(negative_news_keywords=("ceza",), negative_news_penalty=0.20, cache_dir=cache_dir),
        )
    # Only the second fund had a real prefix; only it gets queried.
    assert mock.call_count == 1
    assert mock.call_args.kwargs["company_prefix"] == "REAL PORTFÖY"


def _queried_prefixes(df, cache_dir):
    with patch("fundexpert.news.penalty.query_negative_news", return_value=[]) as mock:
        _, _, counts = apply_negative_news_penalty(
            df, top_k=len(df), api_key="k", news_config=NewsConfig(cache_dir=cache_dir),
        )
    assert counts.total == mock.call_count
    return sorted(call.kwargs["company_prefix"] for call in mock.call_args_list)


def test_one_query_per_founder_however_the_titles_spell_it(cache_dir):
    df = pd.DataFrame({
        "fon_kodu": ["A", "B", "C", "D"],
        "fon_adi": ["AZIMUT PORTFÖY KAR PAYI FONU", "AZİMUT PORTFÖY KARMA FON",
                    "AZİMUT PYŞ BİRİNCİ HİSSE FONU", "AK PORTFÖY FON"],
        "kurucu": ["AZİMUT PORTFÖY YÖNETİMİ A.Ş."] * 3 + ["AK PORTFÖY YÖNETİMİ A.Ş."],
        "score": [0.9, 0.8, 0.7, 0.6],
    })
    assert _queried_prefixes(df, cache_dir) == ["AK PORTFÖY", "AZİMUT PORTFÖY"]


@pytest.mark.parametrize("missing", [None, pd.NA, float("nan")])
def test_a_missing_founder_falls_back_to_the_fund_name(cache_dir, missing):
    df = pd.DataFrame({
        "fon_kodu": ["A", "B", "C"],
        "fon_adi": ["AK PORTFÖY HİSSE FON", "AK PORTFÖY KARMA FON", "YENİ PORTFÖY FON"],
        "kurucu": pd.Series(["AK PORTFÖY YÖNETİMİ A.Ş.", missing, missing], dtype=object),
        "score": [0.9, 0.8, 0.7],
    })
    # B shares the search of A, so the founder still gets a single query.
    assert _queried_prefixes(df, cache_dir) == ["AK PORTFÖY", "YENİ PORTFÖY"]


def test_network_exception_is_caught_gracefully(scored, cache_dir, capsys):
    with patch("fundexpert.news.penalty.query_negative_news", side_effect=Exception("Network down")):
        out, hits, counts = apply_negative_news_penalty(
        scored, top_k=5, api_key="k", news_config=NewsConfig(negative_news_keywords=("ceza",), negative_news_penalty=0.20, cache_dir=cache_dir),
        )
    pd.testing.assert_frame_equal(out, scored)
    assert hits == {}
    err = capsys.readouterr().err
    assert "Network down" in err
    assert counts == NewsSearchCounts(total=5, failed=5, timed_out=0)


def test_clean_pass_counts_searches_without_failures(scored, cache_dir):
    with patch("fundexpert.news.penalty.query_negative_news", return_value=[]):
        _, hits, counts = apply_negative_news_penalty(
            scored, top_k=5, api_key="k", news_config=NewsConfig(cache_dir=cache_dir),
        )
    assert hits == {}
    assert counts == NewsSearchCounts(total=5, failed=0, timed_out=0)


def test_failed_searches_are_counted_and_arrived_hits_still_apply(scored, cache_dir):
    def fake_query(company_prefix, **_kw):
        if company_prefix == "AK PORTFÖY":
            raise NewsSearchError("HTTP 401")
        if company_prefix == "CORE PORTFÖY":
            raise NewsSearchTimeout("timed out")
        return _make_hit() if company_prefix == "BNP PORTFÖY" else []

    with patch("fundexpert.news.penalty.query_negative_news", side_effect=fake_query):
        out, hits, counts = apply_negative_news_penalty(
            scored, top_k=5, api_key="k", news_config=NewsConfig(cache_dir=cache_dir),
        )

    # The failed count includes the search that timed out.
    assert counts == NewsSearchCounts(total=5, failed=2, timed_out=1)
    assert list(hits) == ["B"]
    assert list(out["score"]) == pytest.approx([0.90, 0.60, 0.70, 0.60, 0.50])


def test_counts_are_searches_not_funds(cache_dir):
    same_company = pd.DataFrame({
        "fon_kodu": ["A", "B"],
        "fon_adi": ["AK PORTFÖY HİSSE FON", "AK PORTFÖY KARMA FON"],
        "score": [0.9, 0.8],
    })
    with patch("fundexpert.news.penalty.query_negative_news",
               side_effect=NewsSearchError("HTTP 401")):
        _, _, counts = apply_negative_news_penalty(
            same_company, top_k=2, api_key="k", news_config=NewsConfig(cache_dir=cache_dir),
        )
    assert counts == NewsSearchCounts(total=1, failed=1, timed_out=0)


def test_stalled_searches_end_at_the_time_limit(scored, cache_dir, caplog):
    """The pass returns on time, keeps what arrived and never starts queued searches."""
    release = threading.Event()
    started = []

    def fake_query(company_prefix, **_kw):
        started.append(company_prefix)
        if company_prefix == "AK PORTFÖY":
            return _make_hit()
        release.wait(30)
        return _make_hit("too late")

    config = NewsConfig(cache_dir=cache_dir, max_workers=2, total_time_limit_seconds=0.5)
    try:
        with patch("fundexpert.news.penalty.query_negative_news", side_effect=fake_query):
            begin = time.monotonic()
            out, hits, counts = apply_negative_news_penalty(
                scored, top_k=5, api_key="k", news_config=config,
            )
            elapsed = time.monotonic() - begin
            release.set()
            for thread in threading.enumerate():
                if thread.name == "news-search":
                    thread.join(5)
    finally:
        release.set()

    assert 0.5 <= elapsed < 5
    assert counts == NewsSearchCounts(total=5, failed=4, timed_out=4)
    assert list(hits) == ["A"]
    assert list(out["score"]) == pytest.approx([0.70, 0.80, 0.70, 0.60, 0.50])
    assert len(started) == 3  # one answered, two stalled, two never started
    assert "4 arama zaman aşımına uğradı" in caplog.text


def test_stalled_search_does_not_hold_up_python_exit():
    """ThreadPoolExecutor threads are joined at exit; these must not be."""
    script = """
import threading, time
import fundexpert.news.penalty as penalty
begin = time.monotonic()
outcomes = penalty._run_searches(
    ["A"], lambda prefix: threading.Event().wait(120), 1, begin + 0.2)
assert outcomes == {}
print("returned", flush=True)
"""
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert "returned" in result.stdout

@settings(
    max_examples=30,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(
    lower_score=st.floats(
        min_value=-1.0,
        max_value=1.0,
        allow_nan=False,
        allow_infinity=False,
    ),
    initial_lead=st.floats(
        min_value=0.001,
        max_value=0.25,
        allow_nan=False,
        allow_infinity=False,
    ),
    inversion_margin=st.floats(
        min_value=0.001,
        max_value=0.25,
        allow_nan=False,
        allow_infinity=False,
    ),
)
def test_news_penalty_monotonicity(
    lower_score,
    initial_lead,
    inversion_margin,
    cache_dir,
):
    """A penalty larger than F1's lead must invert its ordering with F2."""
    penalty = initial_lead + inversion_margin
    generated = pd.DataFrame({
        "fon_kodu": ["F1", "F2"],
        "fon_adi": ["ALFA PORTFÖY FON", "BETA PORTFÖY FON"],
        "score": [lower_score + initial_lead, lower_score],
    })

    def fake_query(company_prefix, **_kw):
        return _make_hit() if company_prefix == "ALFA PORTFÖY" else []

    with patch("fundexpert.news.penalty.query_negative_news", side_effect=fake_query):
        out, _, _ = apply_negative_news_penalty(
            generated,
            top_k=2,
            api_key="k",
            news_config=NewsConfig(
                negative_news_keywords=("ceza",),
                negative_news_penalty=penalty,
                cache_dir=cache_dir,
                max_workers=1,
            ),
        )

    f1_score = out.loc[out["fon_kodu"] == "F1", "score"].iloc[0]
    f2_score = out.loc[out["fon_kodu"] == "F2", "score"].iloc[0]
    assert generated.loc[0, "score"] > generated.loc[1, "score"]
    assert f1_score < f2_score
