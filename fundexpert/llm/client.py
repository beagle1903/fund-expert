"""Minimal JSON chat client for OpenRouter and Ollama Cloud.

Both providers are called over HTTPS with a Bearer API key read from the
environment. Every failure is raised as `LLMError` with a stable code so the
CLI and the API can fail closed with a clear message; nothing here falls back
to another provider or to the quant picks.
"""

from __future__ import annotations

import json
import os
import re
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from fundexpert.config import LLMConfig, LLMProvider

_USER_AGENT = "fundexpert/0.1 (+local)"
_MAX_RESPONSE_BYTES = 2 * 1024 * 1024
_RETRY_STATUSES = (429, 500, 502, 503, 504)


@dataclass(frozen=True)
class ProviderSpec:
    label: str
    endpoint: str
    api_key_env: str
    default_model: str


PROVIDERS: dict[str, ProviderSpec] = {
    "openrouter": ProviderSpec(
        label="OpenRouter",
        endpoint="https://openrouter.ai/api/v1/chat/completions",
        api_key_env="OPENROUTER_API_KEY",
        default_model="nvidia/nemotron-3.5-super-vl:free",
    ),
    "ollama": ProviderSpec(
        label="Ollama Cloud",
        endpoint="https://ollama.com/api/chat",
        api_key_env="OLLAMA_API_KEY",
        default_model="gpt-oss:120b",
    ),
}


class LLMError(RuntimeError):
    """An LLM selection failure. `code` is one of the LLM_* codes below."""

    KEY_MISSING = "LLM_KEY_MISSING"
    UNAVAILABLE = "LLM_UNAVAILABLE"
    INVALID_RESPONSE = "LLM_INVALID_RESPONSE"

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def provider_spec(provider: LLMProvider) -> ProviderSpec:
    try:
        return PROVIDERS[provider]
    except KeyError:
        raise ValueError(f"Unsupported LLM provider: {provider!r}.") from None


def resolve_model(config: LLMConfig) -> str:
    return config.model or provider_spec(config.provider).default_model


def api_key_from_env(provider: LLMProvider) -> str | None:
    value = os.environ.get(provider_spec(provider).api_key_env, "").strip()
    return value or None


def _request_body(
    config: LLMConfig,
    messages: list[dict[str, str]],
    schema: dict[str, Any],
) -> dict[str, Any]:
    model = resolve_model(config)
    if config.provider == "openrouter":
        return {
            "model": model,
            "messages": messages,
            "temperature": config.temperature,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "fund_selection", "strict": True, "schema": schema},
            },
        }
    # Ollama Cloud does not support structured outputs (`format`), so the
    # prompt asks for JSON and parse_json_content + validate_answer check it.
    return {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {"temperature": config.temperature},
    }


def _message_content(provider: LLMProvider, payload: Any) -> str:
    try:
        if provider == "openrouter":
            content = payload["choices"][0]["message"]["content"]
        else:
            content = payload["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise LLMError(
            LLMError.INVALID_RESPONSE,
            "The LLM reply did not contain a message.",
        ) from None
    if not isinstance(content, str) or not content.strip():
        raise LLMError(LLMError.INVALID_RESPONSE, "The LLM reply was empty.")
    return content


_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)


def parse_json_content(content: str) -> dict[str, Any]:
    """Parse the model's JSON answer.

    Providers without schema enforcement may wrap the object in a code fence
    or a sentence, so fall back to the outermost {...} span.
    """
    text = content.strip()
    fenced = _FENCE.match(text)
    if fenced:
        text = fenced.group(1)
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        try:
            if start == -1 or end <= start:
                raise json.JSONDecodeError("no object", text, 0)
            parsed = json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            raise LLMError(
                LLMError.INVALID_RESPONSE, "The LLM reply was not valid JSON."
            ) from None
    if not isinstance(parsed, dict):
        raise LLMError(LLMError.INVALID_RESPONSE, "The LLM reply was not a JSON object.")
    return parsed


def _post(url: str, body: dict[str, Any], api_key: str, timeout: int) -> Any:
    if not url.startswith("https://"):
        raise ValueError(f"Only HTTPS endpoints are allowed, got {url!r}.")
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": _USER_AGENT,
            "X-Title": "fundexpert",
        },
        method="POST",
    )
    context = ssl.create_default_context()
    attempts = 2
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
                raw = response.read(_MAX_RESPONSE_BYTES + 1)
            break
        except urllib.error.HTTPError as exc:
            if exc.code in _RETRY_STATUSES and attempt + 1 < attempts:
                time.sleep(2)
                continue
            raise
    if len(raw) > _MAX_RESPONSE_BYTES:
        raise LLMError(LLMError.INVALID_RESPONSE, "The LLM reply was too large.")
    return json.loads(raw.decode("utf-8"))


def chat_json(
    config: LLMConfig,
    api_key: str | None,
    messages: list[dict[str, str]],
    schema: dict[str, Any],
) -> tuple[dict[str, Any], str]:
    """Send *messages* and return (parsed JSON answer, raw answer text)."""
    spec = provider_spec(config.provider)
    if not api_key:
        raise LLMError(
            LLMError.KEY_MISSING,
            f"{spec.label} needs an API key in the {spec.api_key_env} environment variable.",
        )
    body = _request_body(config, messages, schema)
    try:
        payload = _post(spec.endpoint, body, api_key, config.timeout_seconds)
    except urllib.error.HTTPError as exc:
        raise LLMError(
            LLMError.UNAVAILABLE,
            f"{spec.label} returned HTTP {exc.code} for model {body['model']!r}.",
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise LLMError(
            LLMError.UNAVAILABLE, f"{spec.label} could not be reached: {exc}."
        ) from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise LLMError(
            LLMError.INVALID_RESPONSE, f"{spec.label} returned a non-JSON response."
        ) from exc
    content = _message_content(config.provider, payload)
    return parse_json_content(content), content
