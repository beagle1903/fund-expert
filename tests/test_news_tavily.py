import http.client
import io
import json
import os
import socket
import threading
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from fundexpert.news.tavily import (
    NewsHit,
    NewsSearchError,
    NewsSearchTimeout,
    build_query,
    prune_expired_cache,
    query_negative_news,
)


# ---- build_query --------------------------------------------------------

def test_build_query_combines_prefix_and_keywords():
    q = build_query("AK PORTFÖY", ("soruşturma", "iflas", "ceza"))
    assert q == '"Ak Portföy" soruşturma iflas ceza'


def test_build_query_empty_inputs_return_empty_string():
    assert build_query("", ("foo",)) == ""
    assert build_query("AK PORTFÖY", ()) == ""


# ---- query_negative_news (network mocked) -------------------------------

@pytest.fixture
def cache_dir(tmp_path):
    return tmp_path / "news_cache"


class _Resp(io.BytesIO):
    """A response body that can be read again on every `with urlopen(...)`."""
    def __enter__(self):
        self.seek(0)
        return self
    def __exit__(self, *_args):
        pass


def _fake_response(data: dict | list):
    return _Resp(json.dumps(data).encode("utf-8"))


def test_query_returns_parsed_hits_on_success(cache_dir):
    payload = {"results": [
        {
            "title": "AK PORTFÖY hakkında SPK soruşturması",
            "url": "https://www.dunya.com/finans/123",
            "published_date": "Thu, 30 Apr 2026 17:00:00 GMT",
            "content": "...",
        },
        {
            "title": "İkinci başlık",
            "url": "https://bigpara.hurriyet.com.tr/x",
            "published_date": "2026-04-29T08:15:00",
            "content": "... Ak Portföy için soruşturma ...",
        },
        {
            "title": "Tarihi okunamayan Ak Portföy soruşturması",
            "url": "https://www.dunya.com/finans/124",
            "published_date": "yesterday",
        },
    ]}
    with patch("urllib.request.urlopen", return_value=_fake_response(payload)):
        hits = query_negative_news(
            "AK PORTFÖY", ("soruşturma",), api_key="tvly-test",
            cache_dir=cache_dir,
        )
    assert [h.title for h in hits] == [
        "AK PORTFÖY hakkında SPK soruşturması", "İkinci başlık",
        "Tarihi okunamayan Ak Portföy soruşturması",
    ]
    assert hits[0].source == "dunya.com"
    assert hits[0].published == datetime(2026, 4, 30, 17, tzinfo=timezone.utc)
    assert hits[1].published == datetime(2026, 4, 29, 8, 15)
    assert hits[2].published is None


def test_query_skips_results_missing_title_or_url(cache_dir):
    """Defensive: malformed result entries are dropped, not crash the parse."""
    payload = {"results": [
        {"title": "", "url": "https://x", "published_date": "2026-01-01"},
        {"title": "Foo Portföy ceza", "url": "https://y/p", "published_date": "2026-01-02"},
        {"title": "No url", "url": "", "published_date": "2026-01-03"},
    ]}
    with patch("urllib.request.urlopen", return_value=_fake_response(payload)):
        hits = query_negative_news(
            "FOO PORTFÖY", ("ceza",), api_key="k", cache_dir=cache_dir,
        )
    assert len(hits) == 1
    assert hits[0].title == "Foo Portföy ceza"


def test_query_keeps_the_other_hits_when_a_result_has_null_fields(cache_dir):
    payload = {"results": [
        {"title": None, "url": "https://x", "content": "Ak Portföy ceza"},
        {"title": "Ak Portföy'e ceza", "url": "https://y", "content": None, "published_date": None},
        {"title": "Ak Portföy", "url": "https://z", "content": None},
    ]}
    with patch("urllib.request.urlopen", return_value=_fake_response(payload)):
        hits = query_negative_news("AK PORTFÖY", ("ceza",), "k", cache_dir)
    assert [h.title for h in hits] == ["Ak Portföy'e ceza"]


def test_query_drops_results_that_do_not_name_the_company(cache_dir):
    """Live, exact_match returned such pages for "İş Portföy" among the first three."""
    others = [
        {"title": f"Güzellik uzmanına soruşturma {i}", "url": f"https://x/{i}",
         "content": "Ak Portföy değil, İş Yatırım da değil"}
        for i in range(4)
    ]
    named = [
        {"title": f"İş Portföy'e ceza {i}", "url": f"https://y/{i}"} for i in range(4)
    ]
    with patch("urllib.request.urlopen",
               return_value=_fake_response({"results": others + named})):
        hits = query_negative_news(
            "İŞ PORTFÖY", ("ceza", "soruşturma"), "k", cache_dir, max_results=3,
        )
    # Named results count wherever they rank, up to max_results.
    assert [h.url for h in hits] == ["https://y/0", "https://y/1", "https://y/2"]


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        url="https://api.tavily.com/search", code=code,
        msg="error", hdrs=None, fp=io.BytesIO(b"down"),
    )


@pytest.mark.parametrize("error", [
    _http_error(401),
    urllib.error.URLError("dns failed"),
    ConnectionResetError("reset"),
    http.client.IncompleteRead(b""),
])
def test_failed_query_raises_and_is_not_cached(cache_dir, caplog, error):
    """A failure must not look like "no negative news", now or on the next run."""
    with patch("urllib.request.urlopen", side_effect=error):
        with pytest.raises(NewsSearchError) as raised:
            query_negative_news("AK PORTFÖY", ("ceza",), "k", cache_dir)
    assert not isinstance(raised.value, NewsSearchTimeout)
    assert "Haber sorgusu başarısız" in caplog.text
    assert not cache_dir.exists()

    with patch("urllib.request.urlopen", return_value=_fake_response({"results": []})) as retry:
        assert query_negative_news("AK PORTFÖY", ("ceza",), "k", cache_dir) == []
    assert retry.call_count == 1


@pytest.mark.parametrize("error", [
    TimeoutError("timed out"),  # while reading
    urllib.error.URLError(TimeoutError("timed out")),  # while connecting
])
def test_query_reports_a_timeout_as_such(cache_dir, caplog, error):
    with patch("urllib.request.urlopen", side_effect=error):
        with pytest.raises(NewsSearchTimeout):
            query_negative_news("AK PORTFÖY", ("ceza",), "k", cache_dir)
    assert "Haber sorgusu başarısız" in caplog.text
    assert not cache_dir.exists()


@pytest.mark.parametrize("body", [
    b"not json {{", b"\xff\xfe", b"[]", b'{"detail": "error"}', b'{"results": null}',
    b'{"results": ["text"]}', b'{"results": [{"title": "ceza", "url": "https://x", "content": 5}]}',
])
def test_query_rejects_an_unusable_body(cache_dir, caplog, body):
    with patch("urllib.request.urlopen", return_value=_Resp(body)):
        with pytest.raises(NewsSearchError):
            query_negative_news("X PORTFÖY", ("dava",), "k", cache_dir)
    assert "başarısız" in caplog.text
    assert not cache_dir.exists()


def test_query_retries_a_temporary_error_after_a_backoff(cache_dir):
    responses = [_http_error(503), _http_error(429), _fake_response({"results": []})]
    with patch("urllib.request.urlopen", side_effect=responses), \
         patch("fundexpert.news.tavily.time.sleep") as sleep:
        assert query_negative_news("AK PORTFÖY", ("ceza",), "k", cache_dir) == []
    assert [call.args[0] for call in sleep.call_args_list] == [1, 2]


def test_deadline_cuts_the_request_timeout_and_skips_a_backoff_that_does_not_fit(cache_dir):
    with patch("ssl.create_default_context"), \
         patch("urllib.request.urlopen", side_effect=_http_error(503)) as urlopen, \
         patch("fundexpert.news.tavily.time.sleep") as sleep:
        with pytest.raises(NewsSearchError):
            query_negative_news("AK PORTFÖY", ("ceza",), "k", cache_dir,
                                timeout_seconds=10, deadline=time.monotonic() + 0.9)
    assert urlopen.call_count == 1
    assert 0 < urlopen.call_args.kwargs["timeout"] <= 0.9
    sleep.assert_not_called()


def test_expired_deadline_sends_no_request_and_stays_quiet(cache_dir, caplog):
    with patch("urllib.request.urlopen", side_effect=AssertionError("called!")):
        with pytest.raises(NewsSearchTimeout):
            query_negative_news("AK PORTFÖY", ("ceza",), "k", cache_dir,
                                deadline=time.monotonic() - 1)
    assert caplog.text == ""


def test_trickling_response_stops_at_the_deadline(cache_dir):
    """Each byte restarts the socket timeout, so only the deadline can end this."""
    server = socket.create_server(("127.0.0.1", 0))
    stop = threading.Event()
    sent = []

    def trickle():
        connection, _ = server.accept()
        with connection:
            connection.recv(65536)
            connection.sendall(b"HTTP/1.0 200 OK\r\n\r\n")
            while not stop.wait(0.05):
                try:
                    connection.sendall(b" ")
                    sent.append(1)
                except OSError:
                    return

    thread = threading.Thread(target=trickle, daemon=True)
    thread.start()
    real_urlopen = urllib.request.urlopen
    url = f"http://127.0.0.1:{server.getsockname()[1]}/"
    started = time.monotonic()
    try:
        with patch("ssl.create_default_context"), \
             patch("urllib.request.urlopen",
                   side_effect=lambda req, timeout, **_kw: real_urlopen(url, timeout=timeout)):
            with pytest.raises(NewsSearchTimeout):
                query_negative_news("AK PORTFÖY", ("ceza",), "k", cache_dir,
                                    timeout_seconds=10, deadline=started + 1)
        assert 1 <= time.monotonic() - started < 5
    finally:
        stop.set()
        thread.join(5)
        server.close()
    assert len(sent) > 1  # the body was still arriving when the search gave up
    assert not cache_dir.exists()


def test_query_warns_on_exactly_5mb_response(cache_dir, caplog):
    with patch("urllib.request.urlopen", return_value=_Resp(b" " * (5 * 1024 * 1024))):
        with patch("json.loads", return_value={"results": []}):
            query_negative_news("AK PORTFÖY", ("ceza",), api_key="k", cache_dir=cache_dir)
    assert "exactly 5MB" in caplog.text


def test_query_raises_valueerror_on_non_https(cache_dir):
    with patch("urllib.request.Request") as mock_req:
        mock_req.return_value.full_url = "http://api.tavily.com/search"
        with pytest.raises(ValueError, match="Sadece HTTPS desteklenir"):
            query_negative_news("FOO", ("ceza",), api_key="k", cache_dir=cache_dir)


def test_query_skips_when_prefix_or_keywords_empty(cache_dir):
    """No network call when query would be empty."""
    with patch("urllib.request.urlopen", side_effect=AssertionError("called!")):
        assert query_negative_news("", ("ceza",), "k", cache_dir) == []
        assert query_negative_news("AK PORTFÖY", (), "k", cache_dir) == []


def test_query_uses_cache_within_ttl(cache_dir):
    """Second call within TTL must not hit the network."""
    payload = {"results": [
        {"title": "T", "url": "https://x.com/1", "published_date": "2026-01-01"},
    ]}
    with patch("urllib.request.urlopen", return_value=_fake_response(payload)) as mock:
        first = query_negative_news(
            "AK PORTFÖY", ("ceza",), "k", cache_dir, ttl_seconds=3600,
        )
        second = query_negative_news(
            "AK PORTFÖY", ("ceza",), "k", cache_dir, ttl_seconds=3600,
        )
    assert mock.call_count == 1
    assert [h.title for h in first] == [h.title for h in second]


def test_query_refetches_when_cache_expired(cache_dir):
    """Cache entries older than TTL trigger a fresh fetch."""
    payload = {"results": [
        {"title": "T", "url": "https://x.com/1", "published_date": "2026-01-01"},
    ]}
    with patch("urllib.request.urlopen", return_value=_fake_response(payload)) as mock:
        query_negative_news("AK PORTFÖY", ("ceza",), "k", cache_dir, ttl_seconds=1)
        time.sleep(1.1)
        query_negative_news("AK PORTFÖY", ("ceza",), "k", cache_dir, ttl_seconds=1)
    assert mock.call_count == 2

def test_prune_deletes_only_expired_cache_entries(cache_dir):
    cache_dir.mkdir()
    expired, fresh = cache_dir / f"{'a' * 64}.json", cache_dir / f"{'b' * 64}.json"
    foreign = cache_dir / "notes.json"
    for path in (expired, fresh, foreign):
        path.write_text("{}", encoding="utf-8")
    old = time.time() - 7200
    for path in (expired, foreign):
        os.utime(path, (old, old))

    prune_expired_cache(cache_dir, ttl_seconds=3600)

    assert sorted(cache_dir.iterdir()) == sorted([fresh, foreign])


def test_prune_ignores_a_missing_directory_and_delete_errors(cache_dir):
    prune_expired_cache(cache_dir, ttl_seconds=3600)
    cache_dir.mkdir()
    for letter in "abc":
        entry = cache_dir / f"{letter * 64}.json"
        entry.write_text("{}", encoding="utf-8")
        os.utime(entry, (0, 0))

    with patch("pathlib.Path.unlink", side_effect=PermissionError("in use")) as unlink:
        prune_expired_cache(cache_dir, ttl_seconds=3600)

    assert unlink.call_count == 3  # one locked entry does not stop the others


def test_cache_read_ignores_oserror_and_jsondecodeerror(cache_dir):
    from unittest.mock import patch
    # create a corrupt cache file
    cache_dir.mkdir(parents=True, exist_ok=True)
    with patch("pathlib.Path.read_text", side_effect=OSError("locked")):
        # If read_text throws OSError, it should gracefully fall back to network
        payload = {"results": []}
        with patch("urllib.request.urlopen", return_value=_fake_response(payload)) as mock:
            query_negative_news("AK PORTFÖY", ("ceza",), "k", cache_dir)
            assert mock.call_count == 1
    
    [entry] = cache_dir.iterdir()
    entry.write_text("not json", encoding="utf-8")
    payload = {"results": []}
    with patch("urllib.request.urlopen", return_value=_fake_response(payload)) as mock:
        query_negative_news("AK PORTFÖY", ("ceza",), "k", cache_dir)
        assert mock.call_count == 1


def test_news_hit_to_render_dict_round_trip():
    h = NewsHit(title="t", url="https://x.com/p", published=datetime(2026, 1, 1),
                source="x.com")
    d = h.to_render_dict()
    assert d["title"] == "t"
    assert d["url"] == "https://x.com/p"
    assert d["source"] == "x.com"
    assert d["published"] == datetime(2026, 1, 1)


def test_news_hit_to_render_dict_omits_published_when_none():
    h = NewsHit(title="t", url="https://x.com/p", published=None, source="x.com")
    d = h.to_render_dict()
    assert "published" not in d


# ---- request and cache key ----------------------------------------------

def test_request_matches_the_tavily_reference_and_keeps_the_key_in_the_header(cache_dir):
    with patch("urllib.request.urlopen",
               return_value=_fake_response({"results": [
                   {"title": "ceza", "url": "https://dunya.com/a"}]})) as urlopen:
        before = date.today()
        query_negative_news(
            "AK PORTFÖY", ("ceza", "dava"), "tvly-secret", cache_dir,
            max_age_days=30, max_results=3, allowed_domains=("dunya.com",),
        )
    request = urlopen.call_args.args[0]
    payload = json.loads(request.data)
    assert payload.pop("start_date") in {
        (day - timedelta(days=30)).isoformat() for day in (before, date.today())
    }
    assert payload == {
        "query": '"Ak Portföy" ceza dava',
        "search_depth": "basic",
        "max_results": 20,
        "exact_match": True,
        "filter_by_published_date": True,
        "include_domains": ["dunya.com"],
    }
    assert request.full_url == "https://api.tavily.com/search"
    assert request.get_method() == "POST"
    # Unredirected headers are not sent on to a redirect target.
    assert request.unredirected_hdrs == {"Authorization": "Bearer tvly-secret"}
    assert request.headers == {
        "Content-type": "application/json", "User-agent": "fundexpert/0.1 (+local)",
    }
    [entry] = cache_dir.iterdir()
    assert "tvly-secret" not in entry.read_text(encoding="utf-8")


@pytest.mark.parametrize("api_key", ["tvly-secret\n", "tvly-secret\u201d"])
def test_a_key_that_no_header_can_carry_is_not_quoted_in_the_error(cache_dir, caplog, api_key):
    with patch("urllib.request.urlopen", side_effect=AssertionError("called!")):
        with pytest.raises(NewsSearchError) as raised:
            query_negative_news("AK PORTFÖY", ("ceza",), api_key, cache_dir)
    assert "header" in caplog.text
    assert "tvly-secret" not in caplog.text + str(raised.value)


@pytest.mark.parametrize("changed", [
    {"max_age_days": 7},
    {"max_results": 5},
    {"keywords": ("dava",)},
    {"keywords": ("suç", "duyurusu")},  # the same query text
    {"allowed_domains": ("dunya.com",)},
    {"excluded_domain_substrings": ("portfoy",)},
])
def test_a_changed_setting_misses_the_cache(cache_dir, changed):
    settings = {"keywords": ("ceza",), "max_age_days": 30, "max_results": 3}
    if changed.get("keywords") == ("suç", "duyurusu"):
        settings["keywords"] = ("suç duyurusu",)
    with patch("urllib.request.urlopen",
               return_value=_fake_response({"results": []})) as urlopen:
        for run in (settings, settings | changed, settings):
            query_negative_news("AK PORTFÖY", api_key="k", cache_dir=cache_dir, **run)
    assert urlopen.call_count == 2  # the third run reads the first entry


# ---- domain allowlist + issuer exclusion --------------------------------

def _capturing_urlopen(payload: dict, captured: dict):
    """urlopen side_effect that records the POSTed JSON body for assertions."""
    def fake(req, **_kw):
        captured["body"] = json.loads(req.data.decode("utf-8"))
        return _fake_response(payload)
    return fake


def test_query_passes_allowed_domains_to_tavily(cache_dir):
    """Non-empty allowlist must appear as include_domains in the POST body."""
    captured: dict = {}
    payload = {"results": []}
    with patch("urllib.request.urlopen",
               side_effect=_capturing_urlopen(payload, captured)):
        query_negative_news(
            "AK PORTFÖY", ("ceza",), api_key="k", cache_dir=cache_dir,
            allowed_domains=("dunya.com", "kap.org.tr"),
        )
    assert captured["body"]["include_domains"] == ["dunya.com", "kap.org.tr"]


def test_query_omits_include_domains_when_allowlist_empty(cache_dir):
    """Empty allowlist must not add include_domains (Tavily searches all)."""
    captured: dict = {}
    payload = {"results": []}
    with patch("urllib.request.urlopen",
               side_effect=_capturing_urlopen(payload, captured)):
        query_negative_news(
            "AK PORTFÖY", ("ceza",), api_key="k", cache_dir=cache_dir,
            allowed_domains=(),
        )
    assert "include_domains" not in captured["body"]


def test_query_filters_excluded_domain_substrings(cache_dir):
    """Hits whose hostname contains an excluded substring are dropped client-side."""
    payload = {"results": [
        {"title": "Ak Portföy ceza", "url": "https://www.dunya.com/x",
         "published_date": "2026-04-30"},
        {"title": "Ak Portföy ceza (issuer)", "url": "https://www.isportfoy.com.tr/x",
         "published_date": "2026-04-30"},
        {"title": "Ak Portföy ceza (other issuer)", "url": "https://akportfoy.com.tr/y",
         "published_date": "2026-04-30"},
    ]}
    with patch("urllib.request.urlopen", return_value=_fake_response(payload)):
        hits = query_negative_news(
            "AK PORTFÖY", ("ceza",), api_key="k", cache_dir=cache_dir,
            excluded_domain_substrings=("portfoy",),
        )
    assert [h.source for h in hits] == ["dunya.com"]


def test_query_drops_hits_outside_the_allowlist(cache_dir):
    """Tavily gets the allowlist, but the returned URLs are checked again."""
    urls = [
        "https://dunya.com/a",
        "https://www.DUNYA.com/b",
        "https://ekonomi.dunya.com/c",
        "https://notdunya.com/d",
        "https://dunya.com.attacker.example/e",
        "https://attacker.example/dunya.com",
        "https://dunya.com@attacker.example/f",
        "https://attacker.example\\@dunya.com/g",
        "javascript://dunya.com/%0aalert(1)",
    ]
    payload = {"results": [{"title": "Ak Portföy ceza", "url": url} for url in urls]}
    with patch("urllib.request.urlopen", return_value=_fake_response(payload)):
        hits = query_negative_news(
            "AK PORTFÖY", ("ceza",), api_key="k", cache_dir=cache_dir,
            allowed_domains=("dunya.com",),
        )
    assert [h.url for h in hits] == urls[:3]


def test_excluded_substrings_match_case_insensitive(cache_dir):
    """Substring match is case-insensitive so PORTFOY/Portfoy/portföy all hit."""
    payload = {"results": [
        {"title": "X ceza A", "url": "https://AKPORTFOY.COM.TR/x",
         "published_date": "2026-04-30"},
        {"title": "X ceza B", "url": "https://www.dunya.com/y",
         "published_date": "2026-04-30"},
    ]}
    with patch("urllib.request.urlopen", return_value=_fake_response(payload)):
        hits = query_negative_news(
            "X", ("ceza",), api_key="k", cache_dir=cache_dir,
            excluded_domain_substrings=("portfoy",),
        )
    assert [h.source for h in hits] == ["dunya.com"]


def test_cache_key_differs_per_allowlist(cache_dir):
    """Same query + different allowlists must not share a cache entry."""
    payload = {"results": [
        {"title": "T", "url": "https://www.dunya.com/1",
         "published_date": "2026-01-01"},
    ]}
    with patch("urllib.request.urlopen",
               return_value=_fake_response(payload)) as mock:
        query_negative_news("AK PORTFÖY", ("ceza",), "k", cache_dir,
                            allowed_domains=("a.com",))
        query_negative_news("AK PORTFÖY", ("ceza",), "k", cache_dir,
                            allowed_domains=("b.com",))
    assert mock.call_count == 2


def test_query_filters_out_hits_missing_keywords(cache_dir):
    """Client-side filter drops hits that don't actually contain any of the keywords."""
    payload = {"results": [
        {"title": "Foo ceza", "url": "https://x", "published_date": "2026-01-01", "content": "ceza yedi"},
        {"title": "Foo", "url": "https://y", "published_date": "2026-01-01", "content": "hello world"},
        {"title": "Another match", "url": "https://z", "published_date": "2026-01-01", "content": "FOO SORUŞTURMA"},
    ]}
    from unittest.mock import patch
    with patch("urllib.request.urlopen", return_value=_fake_response(payload)):
        hits = query_negative_news(
            "FOO", ("ceza", "soruşturma"), api_key="k", cache_dir=cache_dir,
        )
    assert len(hits) == 2
    assert hits[0].title == "Foo ceza"
    assert hits[1].title == "Another match"

def test_keyword_validation_is_turkish_case_insensitive(cache_dir):
    """Client-side filter handles Turkish I/ı correctly when checking keywords."""
    payload = {"results": [
        {"title": "Foo dolandırıcılık", "url": "https://x", "published_date": "2026-01-01", "content": "dolandırıcı"},
        {"title": "DOLANDIRICILIK", "url": "https://y", "published_date": "2026-01-01", "content": "Foo"},
        {"title": "İFLAS", "url": "https://z", "published_date": "2026-01-01", "content": "Foo iflas etti"},
    ]}
    from unittest.mock import patch
    with patch("urllib.request.urlopen", return_value=_fake_response(payload)):
        hits = query_negative_news(
            "FOO", ("dolandırıcılık", "iflas"), api_key="k", cache_dir=cache_dir,
        )
    assert len(hits) == 3
