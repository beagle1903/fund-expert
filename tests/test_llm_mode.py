"""LLM selection mode through the pipeline, API, CLI, renderer and history."""

import json
from datetime import datetime

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import fundexpert.api as api
from fundexpert.cli import main
from fundexpert.data.loader import load_universe
from fundexpert.data.merge import merge_universe
from fundexpert.history.store import load_last_run, save_run
from fundexpert.llm import picker
from fundexpert.llm.client import LLMError
from fundexpert.pipeline import PipelineConfig, PipelineResult, run_pipeline
from fundexpert.render.table import render_portfolio
from fundexpert.select.pick import SelectionWarning, pick_top
from tests.test_api import _copy_universe


def _cap_respecting_chat(config, api_key, messages, schema):
    """Stand-in LLM: picks by score within the caps, splits 100 in 5% units."""
    request = json.loads(messages[1]["content"])
    shortlist = pd.DataFrame(request["shortlist"]).rename(columns={"quant_score": "score"})
    caps = request["caps"]
    chosen, _ = pick_top(
        shortlist.iloc[::-1],  # reverse so ties and order differ from quant
        n=request["portfolio_size"],
        max_per_type=caps["max_funds_per_strategy"],
        max_per_sector=caps["max_funds_per_named_sector"],
    )
    units = [20 // len(chosen)] * len(chosen)
    units[0] += 20 - sum(units)
    answer = {"picks": [
        {"fon_kodu": code, "weight_pct": unit * 5, "reason": f"LLM liked {code}"}
        for code, unit in zip(chosen["fon_kodu"], units)
    ]}
    return answer, json.dumps(answer)


@pytest.fixture
def fake_llm(monkeypatch):
    monkeypatch.setattr(picker, "chat_json", _cap_respecting_chat)


def _candidates(fixtures_dir):
    return merge_universe(
        load_universe(
            fixtures_dir / "getiri_small.csv",
            fixtures_dir / "buyukluk_small.csv",
            fixtures_dir / "yonetim_small.csv",
        ),
        universe="tefas",
    )


def _config(**overrides):
    values = {
        "universe": "tefas",
        "risk_level": "medium",
        "horizon": "medium",
        "volume_priority": "medium",
        "fee_priority": "medium",
        "momentum_priority": "medium",
        "n": 6,
        "now": datetime(2026, 12, 5),
    }
    values.update(overrides)
    return PipelineConfig(**values)


# --- pipeline ---------------------------------------------------------------


def test_pipeline_llm_mode_returns_llm_weights_and_meta(fixtures_dir, fake_llm):
    candidates = _candidates(fixtures_dir)
    quant = run_pipeline(candidates, _config())
    result = run_pipeline(
        candidates,
        _config(selection_mode="llm", llm_api_key="key", validate_schemas=True),
    )

    weighted = result.weighted
    # The LLM must fill exactly as many slots as the caps let the quant pass fill.
    assert len(weighted) == len(quant.weighted) > 0
    assert result.header["warning"] == quant.header["warning"] == SelectionWarning(
        code="partial_portfolio", picked=len(weighted), requested=6
    )
    assert weighted["display_weight_pct"].sum() == 100
    assert (weighted["display_weight_pct"] % 5 == 0).all()
    assert weighted["llm_reason"].str.startswith("LLM liked").all()
    assert result.header["selection_mode"] == "llm"
    assert result.header["llm_provider"] == "openrouter"
    assert result.selection_meta["mode"] == "llm"
    assert result.selection_meta["shortlist_size"] >= len(weighted)


def test_pipeline_quant_mode_is_unchanged_by_default(fixtures_dir):
    candidates = _candidates(fixtures_dir)
    default = run_pipeline(candidates, _config())
    explicit = run_pipeline(candidates, _config(selection_mode="quant"))

    pd.testing.assert_frame_equal(default.weighted, explicit.weighted)
    assert "llm_reason" not in default.weighted.columns
    assert default.selection_meta == {"mode": "quant"}
    assert default.header["selection_mode"] == "quant"


def test_pipeline_rejects_unknown_selection_mode(fixtures_dir):
    with pytest.raises(ValueError, match="Unsupported selection mode"):
        run_pipeline(_candidates(fixtures_dir), _config(selection_mode="magic"))


def test_pipeline_llm_mode_without_key_fails_closed(fixtures_dir):
    with pytest.raises(LLMError) as exc_info:
        run_pipeline(_candidates(fixtures_dir), _config(selection_mode="llm"))
    assert exc_info.value.code == LLMError.KEY_MISSING


# --- API --------------------------------------------------------------------


@pytest.fixture
def client(fixtures_dir, tmp_path, monkeypatch):
    data_root = tmp_path / "data"
    _copy_universe(fixtures_dir, data_root, "tefas")
    monkeypatch.setattr(api, "DATA_ROOT", data_root)
    monkeypatch.setattr(api, "HISTORY_DIR", tmp_path / "runs")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    api.clear_candidate_cache()
    with TestClient(api.app, base_url="http://127.0.0.1") as test_client:
        yield test_client
    api.clear_candidate_cache()


def test_api_llm_mode_without_key_fails_before_refresh(client, monkeypatch):
    refreshed = []
    monkeypatch.setattr(api, "refresh_universe", lambda *a, **k: refreshed.append(a))

    response = client.post("/api/generate", json={
        "universe": "tefas", "selection_mode": "llm", "llm_provider": "ollama",
        "refresh_data": True,
    })

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "LLM_KEY_MISSING"
    assert "OLLAMA_API_KEY" in response.json()["detail"]["message"]
    assert refreshed == []


def test_api_llm_mode_returns_reasons_and_selection(client, monkeypatch, fake_llm):
    monkeypatch.setenv("OPENROUTER_API_KEY", "key")

    response = client.post("/api/generate", json={
        "universe": "tefas", "n": 4, "selection_mode": "llm", "llm_model": "vendor/model-1",
    })

    assert response.status_code == 200
    body = response.json()
    assert all(fund["reason"].startswith("LLM liked") for fund in body["weighted"])
    assert sum(fund["display_weight_pct"] for fund in body["weighted"]) == 100
    assert body["selection"]["mode"] == "llm"
    assert body["selection"]["model"] == "vendor/model-1"
    assert body["header"]["selection_mode"] == "llm"
    assert body["header"]["llm_model"] == "vendor/model-1"
    record = load_last_run("tefas", history_dir=api.HISTORY_DIR)
    assert record["selection_mode"] == "llm"
    assert record["picks"][0]["reason"].startswith("LLM liked")


@pytest.mark.parametrize(
    ("code", "status"),
    [(LLMError.UNAVAILABLE, 502), (LLMError.INVALID_RESPONSE, 502)],
)
def test_api_maps_llm_failures_to_typed_errors(client, monkeypatch, code, status):
    # An unreadable reply is retried, so its final message names the attempts.
    monkeypatch.setenv("OPENROUTER_API_KEY", "key")

    def fail(*_args):
        raise LLMError(code, "provider said no")

    monkeypatch.setattr(picker, "chat_json", fail)
    response = client.post("/api/generate", json={"universe": "tefas", "selection_mode": "llm"})

    assert response.status_code == status
    detail = response.json()["detail"]
    assert detail["code"] == code
    assert detail["message"].endswith("provider said no")


@pytest.mark.parametrize("model", ["", "bad model", "x" * 121])
def test_api_rejects_invalid_model_names(client, model):
    response = client.post("/api/generate", json={
        "universe": "tefas", "selection_mode": "llm", "llm_model": model,
    })
    assert response.status_code == 422


# --- CLI --------------------------------------------------------------------

_ANSWERS = {
    "universe": "tefas",
    "risk_level": "medium",
    "horizon": "medium",
    "volume_priority": "medium",
    "fee_priority": "medium",
    "momentum_priority": "medium",
    "n": 4,
}


@pytest.fixture
def cli_stubs(monkeypatch, tmp_path):
    monkeypatch.setattr("fundexpert.cli.HISTORY_DIR", tmp_path / "runs")
    monkeypatch.setattr("fundexpert.cli.prompt_user", lambda *_a, **_k: _ANSWERS)
    monkeypatch.setattr("fundexpert.cli.save_last_run_state", lambda _: None)
    monkeypatch.setattr("fundexpert.cli.load_candidates_for_universe", lambda *a: object())
    monkeypatch.setattr("fundexpert.cli.save_run", lambda *a, **k: None)
    monkeypatch.setattr("fundexpert.cli.render_portfolio", lambda *a, **k: None)


def test_cli_llm_without_key_exits_before_prompting(monkeypatch, capsys):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr("sys.argv", ["fundexpert", "--llm", "openrouter"])
    monkeypatch.setattr(
        "fundexpert.cli.prompt_user",
        lambda *_a, **_k: pytest.fail("should not prompt"),
    )
    assert main() == 2
    assert "OPENROUTER_API_KEY" in capsys.readouterr().err


def test_cli_llm_model_requires_llm(monkeypatch):
    monkeypatch.setattr("sys.argv", ["fundexpert", "--llm-model", "m"])
    with pytest.raises(SystemExit) as exc_info:
        main()
    assert exc_info.value.code == 2


def test_cli_passes_llm_settings_to_pipeline(monkeypatch, cli_stubs):
    monkeypatch.setenv("OLLAMA_API_KEY", "key")
    monkeypatch.setattr(
        "sys.argv", ["fundexpert", "--llm", "ollama", "--llm-model", "m:1"]
    )
    captured = []

    def fake_run_pipeline(candidates, config):
        captured.append(config)
        return PipelineResult(
            weighted=pd.DataFrame({"fon_kodu": ["AAA"], "display_weight_pct": [100]}),
            header={"warning": None},
            hits_for_render={},
            news_meta={"enabled": False},
        )

    monkeypatch.setattr("fundexpert.cli.run_pipeline", fake_run_pipeline)

    assert main() == 0
    assert captured[0].selection_mode == "llm"
    assert captured[0].llm_config.provider == "ollama"
    assert captured[0].llm_config.model == "m:1"
    assert captured[0].llm_api_key == "key"


def test_cli_reports_llm_failure(monkeypatch, cli_stubs, capsys):
    monkeypatch.setenv("OPENROUTER_API_KEY", "key")
    monkeypatch.setattr("sys.argv", ["fundexpert", "--llm", "openrouter"])

    def fail(candidates, config):
        raise LLMError(LLMError.UNAVAILABLE, "OpenRouter could not be reached")

    monkeypatch.setattr("fundexpert.cli.run_pipeline", fail)

    assert main() == 2
    assert "LLM seçimi başarısız (tefas): OpenRouter could not be reached" in capsys.readouterr().err


# --- renderer and history ------------------------------------------------------


def _llm_weighted():
    return pd.DataFrame({
        "fon_kodu": ["AAA", "BBB"],
        "fon_adi": ["ALPHA FON", "BETA FON"],
        "umbrella_type": ["Hisse", "Borçlanma"],
        "strategy": ["equity", "debt"],
        "sector": ["diversified", "diversified"],
        "risk": [4.0, 2.0],
        "display_weight_pct": [60, 40],
        "score": [0.8, 0.7],
        "return_contrib": [0.3, 0.3],
        "volume_contrib": [0.2, 0.2],
        "fee_contrib": [0.2, 0.1],
        "momentum_contrib": [0.1, 0.1],
        "risk_penalty": [0.0, 0.0],
        "news_penalty": [0.0, 0.0],
        "llm_reason": ["Strong returns.", "Low fee."],
    })


def _header():
    return {
        "timestamp": datetime(2026, 12, 5, 14, 0),
        "universe": "tefas",
        "candidate_total": 10,
        "candidate_kept": 9,
        "horizon": "medium",
        "risk_level": "medium",
        "volume_priority": "medium",
        "fee_priority": "medium",
        "n": 2,
        "selection_mode": "llm",
        "llm_provider": "openrouter",
        "llm_model": "vendor/model",
    }


def test_render_shows_llm_line_reasons_and_replaced(capsys):
    render_portfolio(
        _llm_weighted(),
        _header(),
        news=None,
        selection_meta={
            "mode": "llm",
            "provider": "openrouter",
            "model": "vendor/model",
            "attempts": 1,
            "shortlist_size": 6,
            "replaced": [{"fon_kodu": "CCC", "fon_adi": "C FON"}],
            "added": [{"fon_kodu": "BBB", "fon_adi": "BETA FON"}],
        },
    )
    out = capsys.readouterr().out
    assert "Seçim: LLM (openrouter / vendor/model)" in out
    assert "Strong returns." in out
    assert "LLM'in çıkardığı kantitatif seçimler: CCC" in out


def test_history_records_llm_mode_and_reasons(tmp_path):
    save_run(_llm_weighted(), _header(), history_dir=tmp_path)
    record = load_last_run("tefas", history_dir=tmp_path)
    assert record["selection_mode"] == "llm"
    assert record["llm_model"] == "vendor/model"
    assert [pick["reason"] for pick in record["picks"]] == ["Strong returns.", "Low fee."]
