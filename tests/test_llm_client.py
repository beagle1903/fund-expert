import io
import json
import urllib.error
from unittest.mock import patch

import pytest

from fundexpert.config import LLMConfig
from fundexpert.llm import client
from fundexpert.llm.client import (
    LLMError,
    api_key_from_env,
    chat_json,
    parse_json_content,
    resolve_model,
)

SCHEMA = {"type": "object", "properties": {"picks": {"type": "array"}}}
MESSAGES = [{"role": "user", "content": "hi"}]


class _Response:
    def __init__(self, payload):
        self._raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()

    def read(self, _limit):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def _http_error(code):
    return urllib.error.HTTPError("https://x", code, "err", {}, io.BytesIO(b""))


def _capture(responses):
    sent = []

    def fake_urlopen(request, timeout, context):
        sent.append((request, timeout))
        result = responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return _Response(result)

    return sent, fake_urlopen


def test_missing_key_fails_before_any_request():
    with patch.object(client.urllib.request, "urlopen") as urlopen:
        with pytest.raises(LLMError) as exc_info:
            chat_json(LLMConfig(provider="ollama"), None, MESSAGES, SCHEMA)
    assert exc_info.value.code == LLMError.KEY_MISSING
    assert "OLLAMA_API_KEY" in str(exc_info.value)
    urlopen.assert_not_called()


def test_openrouter_request_uses_strict_json_schema_and_reads_choices():
    reply = {"choices": [{"message": {"content": '{"picks": []}'}}]}
    sent, fake = _capture([reply])
    with patch.object(client.urllib.request, "urlopen", fake):
        answer, raw = chat_json(LLMConfig(model="vendor/model"), "key", MESSAGES, SCHEMA)

    request, timeout = sent[0]
    body = json.loads(request.data)
    assert request.full_url == "https://openrouter.ai/api/v1/chat/completions"
    assert request.get_header("Authorization") == "Bearer key"
    assert body["model"] == "vendor/model"
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["strict"] is True
    assert body["response_format"]["json_schema"]["schema"] == SCHEMA
    assert timeout == LLMConfig().timeout_seconds
    assert answer == {"picks": []}
    assert raw == '{"picks": []}'


def test_ollama_request_omits_structured_outputs_and_streaming():
    sent, fake = _capture([{"message": {"content": '{"picks": []}'}}])
    with patch.object(client.urllib.request, "urlopen", fake):
        answer, _ = chat_json(LLMConfig(provider="ollama"), "key", MESSAGES, SCHEMA)

    request, _ = sent[0]
    body = json.loads(request.data)
    assert request.full_url == "https://ollama.com/api/chat"
    assert body["model"] == "gpt-oss:120b"
    assert body["stream"] is False
    # Ollama Cloud rejects structured outputs; the prompt asks for JSON instead.
    assert "format" not in body
    assert answer == {"picks": []}


def test_transient_http_error_is_retried_once(monkeypatch):
    monkeypatch.setattr(client.time, "sleep", lambda _s: None)
    reply = {"choices": [{"message": {"content": '{"picks": []}'}}]}
    sent, fake = _capture([_http_error(503), reply])
    with patch.object(client.urllib.request, "urlopen", fake):
        answer, _ = chat_json(LLMConfig(), "key", MESSAGES, SCHEMA)
    assert len(sent) == 2
    assert answer == {"picks": []}


@pytest.mark.parametrize(
    "failure",
    [_http_error(401), urllib.error.URLError("offline"), TimeoutError("slow")],
)
def test_transport_failures_are_unavailable(monkeypatch, failure):
    monkeypatch.setattr(client.time, "sleep", lambda _s: None)
    _, fake = _capture([failure])
    with patch.object(client.urllib.request, "urlopen", fake):
        with pytest.raises(LLMError) as exc_info:
            chat_json(LLMConfig(), "key", MESSAGES, SCHEMA)
    assert exc_info.value.code == LLMError.UNAVAILABLE


def test_persistent_server_error_is_unavailable(monkeypatch):
    monkeypatch.setattr(client.time, "sleep", lambda _s: None)
    _, fake = _capture([_http_error(502), _http_error(502)])
    with patch.object(client.urllib.request, "urlopen", fake):
        with pytest.raises(LLMError) as exc_info:
            chat_json(LLMConfig(), "key", MESSAGES, SCHEMA)
    assert "HTTP 502" in str(exc_info.value)


@pytest.mark.parametrize(
    "payload",
    [
        b"not json",
        {"choices": []},
        {"choices": [{"message": {"content": "   "}}]},
        {"choices": [{"message": {"content": "[1, 2]"}}]},
    ],
)
def test_unusable_replies_are_invalid_response(payload):
    _, fake = _capture([payload])
    with patch.object(client.urllib.request, "urlopen", fake):
        with pytest.raises(LLMError) as exc_info:
            chat_json(LLMConfig(), "key", MESSAGES, SCHEMA)
    assert exc_info.value.code == LLMError.INVALID_RESPONSE


def test_oversized_reply_is_rejected(monkeypatch):
    monkeypatch.setattr(client, "_MAX_RESPONSE_BYTES", 10)
    _, fake = _capture([{"choices": [{"message": {"content": "{}"}}]}])
    with patch.object(client.urllib.request, "urlopen", fake):
        with pytest.raises(LLMError, match="too large"):
            chat_json(LLMConfig(), "key", MESSAGES, SCHEMA)


def test_parse_json_content_accepts_code_fence():
    assert parse_json_content('```json\n{"picks": []}\n```') == {"picks": []}


def test_parse_json_content_accepts_prose_around_the_object():
    reply = 'Here is the portfolio:\n{"picks": [{"fon_kodu": "A"}]}\nDone.'
    assert parse_json_content(reply) == {"picks": [{"fon_kodu": "A"}]}


@pytest.mark.parametrize("reply", ["no braces here", "} backwards {"])
def test_parse_json_content_rejects_replies_without_an_object(reply):
    with pytest.raises(LLMError, match="not valid JSON"):
        parse_json_content(reply)


def test_parse_json_content_rejects_invalid_json():
    with pytest.raises(LLMError, match="not valid JSON"):
        parse_json_content("{oops")


def test_only_https_endpoints_are_called():
    with pytest.raises(ValueError, match="HTTPS"):
        client._post("http://example.com", {}, "key", 1)


def test_resolve_model_prefers_override():
    assert resolve_model(LLMConfig(provider="ollama", model="m:1")) == "m:1"
    assert resolve_model(LLMConfig()) == "nvidia/nemotron-3.5-super-vl:free"


def test_unknown_provider_is_rejected():
    with pytest.raises(ValueError, match="Unsupported LLM provider"):
        resolve_model(LLMConfig(provider="other"))  # type: ignore[arg-type]


def test_api_key_from_env_ignores_blank(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "  ")
    assert api_key_from_env("openrouter") is None
    monkeypatch.setenv("OPENROUTER_API_KEY", " k ")
    assert api_key_from_env("openrouter") == "k"
