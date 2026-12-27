import shutil
import json
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import fundexpert.api as api
from fundexpert.build_profile import DEFAULT_BUILD_PROFILE, BuildProfileError
from fundexpert.data.refresh import DataRefreshError, DataRefreshResult
from fundexpert.fund_scope import OPEN_TO_PLATFORM_COLUMN
from fundexpert.history.store import load_last_run
from fundexpert.news.tavily import NewsSearchError
from fundexpert.utils import rules as rules_module


def _copy_universe(fixtures_dir: Path, data_root: Path, universe: str) -> Path:
    destination = data_root / universe
    destination.mkdir(parents=True)
    source_names = {
        "getiri.csv": "getiri_small.csv",
        "buyukluk.csv": "buyukluk_small.csv",
        "yonetim ucreti.csv": "yonetim_small.csv",
    }
    for target_name, source_name in source_names.items():
        shutil.copy2(fixtures_dir / source_name, destination / target_name)
    return destination


@pytest.fixture
def client(fixtures_dir, tmp_path, monkeypatch):
    data_root = tmp_path / "data"
    _copy_universe(fixtures_dir, data_root, "tefas")
    _copy_universe(fixtures_dir, data_root, "befas")
    monkeypatch.setattr(api, "DATA_ROOT", data_root)
    monkeypatch.setattr(api, "HISTORY_DIR", tmp_path / "runs")
    api.clear_candidate_cache()
    with TestClient(api.app, base_url="http://127.0.0.1") as test_client:
        yield test_client
    api.clear_candidate_cache()


@pytest.fixture
def user_rules_file():
    """The per-test user file that conftest points the rules module at."""
    return rules_module.SELECTION_RULES_FILE


_STATE_CHANGING_ENDPOINTS = [
    ("POST", "/api/generate"),
    ("POST", "/api/data-refresh"),
    ("PUT", "/api/build-profile"),
    ("PUT", "/api/selection-rules"),
    ("DELETE", "/api/selection-rules"),
]


def test_foreign_host_is_rejected_on_every_route(client):
    routes = [
        (method, route.path) for route in api.app.routes for method in route.methods
    ]
    assert set(_STATE_CHANGING_ENDPOINTS) <= set(routes)

    for method, path in [*routes, ("GET", "/no-such-path")]:
        response = client.request(
            method, path, headers={"Host": "attacker.example:8000"}
        )
        assert response.status_code == 400, (method, path)


@pytest.mark.parametrize(
    ("host", "status"),
    [
        ("127.0.0.1:8010", 200),
        ("localhost:8000", 200),
        ("LOCALHOST", 200),
        ("[::1]:8000", 200),
        ("127.0.0.1.attacker.example", 400),
        ("localhost.attacker.example:8000", 400),
        ("testserver", 400),
        ("", 400),
    ],
)
def test_only_loopback_hosts_are_accepted_on_any_port(client, host, status):
    response = client.get("/api/selection-rules", headers={"Host": host})

    assert response.status_code == status


def test_state_changing_endpoints_are_all_covered():
    assert sorted(_STATE_CHANGING_ENDPOINTS) == sorted(
        (method, route.path)
        for route in api.app.routes
        for method in route.methods - {"GET", "HEAD", "OPTIONS"}
    )


@pytest.mark.parametrize(
    "origin",
    [
        "https://attacker.example",
        "http://localhost.attacker.example:5173",
        "http://127.0.0.1@attacker.example",
        "ftp://127.0.0.1",
        "http://[bad",
        "null",
        "",
    ],
)
@pytest.mark.parametrize(("method", "path"), _STATE_CHANGING_ENDPOINTS)
def test_foreign_origin_cannot_change_state(client, monkeypatch, method, path, origin):
    def must_not_run(*args, **kwargs):
        raise AssertionError("the endpoint ran")

    for name in (
        "run_pipeline",
        "refresh_universe",
        "save_build_profile",
        "save_editable_rules",
        "reset_editable_rules",
    ):
        monkeypatch.setattr(api, name, must_not_run)
    bodies = {
        "/api/generate": {"universe": "tefas"},
        "/api/data-refresh": {"universe": "tefas"},
        "/api/build-profile": DEFAULT_BUILD_PROFILE,
        "/api/selection-rules": client.get("/api/selection-rules").json(),
    }

    response = client.request(
        method, path, json=bodies[path], headers={"Origin": origin}
    )

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "FORBIDDEN_ORIGIN"


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": "http://localhost:5173"},
        {"Origin": "http://127.0.0.1:5183"},
        {"Origin": "http://[::1]:5173"},
    ],
)
def test_loopback_or_missing_origin_can_change_state(client, headers):
    response = client.delete("/api/selection-rules", headers=headers)

    assert response.status_code == 200


def test_reads_do_not_check_the_origin(client):
    response = client.get(
        "/api/selection-rules", headers={"Origin": "https://attacker.example"}
    )

    assert response.status_code == 200


def test_generate_returns_projected_contract_and_snapshot(client):
    response = client.post(
        "/api/generate", json={"universe": "tefas", "risk_level": "high"}
    )

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {
        "weighted",
        "header",
        "hits_for_render",
        "news_meta",
        "selection",
        "data_snapshot",
    }
    assert len(body["weighted"]) == 3
    assert sum(item["display_weight_pct"] for item in body["weighted"]) == 100
    assert set(body["weighted"][0]) == {
        "fon_kodu",
        "fon_adi",
        "strategy",
        "sector",
        "display_weight_pct",
        "score",
        "risk",
        "horizon_return_pct",
        "management_fee_pct",
        "aum_try",
        "breakdown",
        "reason",
    }
    assert all(item["reason"] is None for item in body["weighted"])
    alpha = next(item for item in body["weighted"] if item["fon_kodu"] == "AAA")
    assert alpha["horizon_return_pct"] == pytest.approx(((1.162**2 - 1) * 100 + 40.20) / 2)
    assert alpha["management_fee_pct"] == pytest.approx(1.5)
    assert alpha["aum_try"] == pytest.approx(34848271.36)
    assert body["selection"]["mode"] == "quant"
    assert body["header"]["selection_mode"] == "quant"
    breakdown = body["weighted"][0]["breakdown"]
    assert set(breakdown) == {
        "return_contrib",
        "volume_contrib",
        "fee_contrib",
        "momentum_contrib",
        "risk_penalty",
        "news_penalty",
    }
    reconstructed = (
        breakdown["return_contrib"]
        + breakdown["volume_contrib"]
        + breakdown["fee_contrib"]
        + breakdown["momentum_contrib"]
        - breakdown["risk_penalty"]
        - breakdown["news_penalty"]
    )
    assert reconstructed == pytest.approx(body["weighted"][0]["score"], abs=1e-6)
    assert body["data_snapshot"]["source"] == "legacy"
    assert body["data_snapshot"]["row_count"] == 3
    assert body["data_snapshot"]["exported_at"] == "2026-05-02T11:02:13"
    assert body["header"]["candidate_total"] == 3
    assert body["header"]["candidate_after_founder"] == 3
    assert body["header"]["founder"] is None


def test_project_portfolio_maps_missing_raw_figures_to_null():
    row = {
        "fon_kodu": "AAA",
        "fon_adi": "ALPHA FON",
        "strategy": "mixed",
        "sector": "diversified",
        "display_weight_pct": 100,
        "score": 0.5,
        "risk": float("nan"),
        "R": 12.5,
        "applied_management_fee_pct": float("inf"),
        "aum_last": float("nan"),
        "return_contrib": 0.3,
        "volume_contrib": 0.1,
        "fee_contrib": 0.1,
        "momentum_contrib": 0.0,
        "risk_penalty": 0.0,
        "news_penalty": 0.0,
    }

    (fund,) = api._project_portfolio(pd.DataFrame([row]))

    assert fund.horizon_return_pct == 12.5
    assert fund.management_fee_pct is None
    assert fund.aum_try is None
    assert fund.risk is None


def test_generate_refreshes_selected_universe_when_requested(client, monkeypatch):
    manifest = api.resolve_active_bundle("tefas", api.DATA_ROOT).manifest
    calls = []

    def refresh(universe, data_root, *, force):
        calls.append((universe, data_root, force))
        return DataRefreshResult(universe, False, manifest)

    monkeypatch.setattr(api, "refresh_universe", refresh)

    response = client.post(
        "/api/generate",
        json={"universe": "tefas", "refresh_data": True},
    )

    assert response.status_code == 200
    assert calls == [("tefas", api.DATA_ROOT, False)]


def test_generate_returns_safe_refresh_error(client, monkeypatch):
    def fail(*args, **kwargs):
        raise DataRefreshError("TEFAS web export is temporarily unavailable.")

    monkeypatch.setattr(api, "refresh_universe", fail)

    response = client.post(
        "/api/generate",
        json={"universe": "tefas", "refresh_data": True},
    )

    assert response.status_code == 503
    assert response.json() == {
        "detail": {
            "code": "REFRESH_FAILED",
            "message": "TEFAS web export is temporarily unavailable.",
        }
    }


def test_data_refresh_endpoint_returns_snapshot(client, monkeypatch):
    manifest = api.resolve_active_bundle("befas", api.DATA_ROOT).manifest

    monkeypatch.setattr(
        api,
        "refresh_universe",
        lambda *args, **kwargs: DataRefreshResult("befas", True, manifest),
    )

    response = client.post(
        "/api/data-refresh",
        json={"universe": "befas", "force": True},
    )

    assert response.status_code == 200
    assert response.json()["universe"] == "befas"
    assert response.json()["refreshed"] is True
    assert response.json()["snapshot"]["row_count"] == 3


def _keyword_index(rules: list[dict[str, str]]) -> dict[str, int]:
    return {rule["keyword"]: index for index, rule in enumerate(rules)}


def test_selection_rules_endpoint_projects_editable_rules(client):
    response = client.get("/api/selection-rules")

    assert response.status_code == 200
    body = response.json()
    assert body["bucket_rules"][0] == {
        "keyword": "HİSSE SENEDİ",
        "category": "equity",
    }
    assert body["sector_rules"][0] == {
        "keyword": "TEKNOLOJİ",
        "category": "tech",
    }
    assert body["exclusion_rules"] == ["OKS"]
    assert "cleanup_rules" not in body


def test_selection_rules_keep_live_keyword_priority(client):
    """Specific asset-class and sector keywords stay ahead of the audited fallbacks."""
    response = client.get("/api/selection-rules")

    assert response.status_code == 200
    body = response.json()
    assert "cleanup_rules" not in body
    strategy = _keyword_index(body["bucket_rules"])
    sector = _keyword_index(body["sector_rules"])

    assert strategy["KİRA SERTİFİKASI"] == strategy["KİRA SERTİFİKALARI"] + 1
    assert strategy["KİRA SERTİFİKASI"] < strategy["KATILIM"]
    assert strategy["FON SEPETI"] == strategy["FON SEPETİ"] + 1
    assert strategy["FON SEPETI"] < strategy["SERBEST"]
    assert strategy["DEĞIŞKEN"] == strategy["DEĞİŞKEN"] + 1
    assert strategy["DEĞIŞKEN"] < strategy["SERBEST"]
    assert strategy["GÜMÜŞ"] < strategy["FON SEPETI"]
    assert strategy["PARA PİYASASI"] < strategy["SERBEST"]
    assert strategy["HİSSE SENEDİ"] < strategy["SERBEST"]
    assert strategy["STANDART"] < strategy["KATILIM"]
    assert strategy["YAŞAM DÖNGÜSÜ"] < strategy["KATILIM"]
    assert strategy["SERBEST"] < strategy["KATILIM"]
    assert body["bucket_rules"][strategy["SERBEST"]]["category"] == "unconstrained"
    assert body["bucket_rules"][strategy["STANDART"]]["category"] == "standard"
    assert body["bucket_rules"][strategy["YAŞAM DÖNGÜSÜ"]]["category"] == "lifecycle"
    assert body["bucket_rules"][strategy["KATILIM"]]["category"] == "participation"

    assert sector["FİNANS"] < sector["BANKA ENDEKS"] < sector["GAYRİMENKUL"]
    assert sector["İNŞAAT"] + 1 == sector["EMLAK SEKTÖRÜ"]
    assert sector["TARIM"] < sector["SÜRDÜRÜLEBİLİR"]
    assert sector["SÜRDÜRÜLEBİLİR"] < sector["İKLİM"]
    assert body["sector_rules"][sector["BANKA ENDEKS"]]["category"] == "finance"
    assert body["sector_rules"][sector["EMLAK SEKTÖRÜ"]]["category"] == "real_estate"
    assert body["sector_rules"][sector["SÜRDÜRÜLEBİLİR"]]["category"] == "sustainability"
    assert body["sector_rules"][sector["İKLİM"]]["category"] == "sustainability"
    assert body["sector_rules"][sector["EMTİA"]]["category"] == "commodities"
    assert body["sector_rules"][sector["TEMETTÜ"]]["category"] == "dividend"
    assert body["exclusion_rules"] == ["OKS"]

    assert "QNB SAĞLIK HAYAT" in next(iter(rules_module.get_cleanup_rules()))


def test_build_profile_endpoint_reads_and_saves_plugin_profile(
    client, tmp_path, monkeypatch
):
    state_dir = tmp_path / "plugin-state"
    monkeypatch.setenv("FUND_EXPERT_STATE_DIR", str(state_dir))

    initial = client.get("/api/build-profile")

    assert initial.status_code == 200
    assert initial.json()["source"] == "default_template"
    assert initial.json()["profile"]["fund_count"] == 6
    assert initial.json()["profile_path"] == str(
        (state_dir / "profiles" / "default.json").resolve()
    )

    payload = initial.json()["profile"]
    payload["fund_count"] = 8
    saved = client.put("/api/build-profile", json=payload)

    assert saved.status_code == 200
    assert saved.json()["source"] == "saved"
    assert saved.json()["profile"]["fund_count"] == 8
    assert json.loads(
        (state_dir / "profiles" / "default.json").read_text(encoding="utf-8")
    )["fund_count"] == 8
    assert client.get("/api/build-profile").json()["source"] == "saved"


def test_build_profile_endpoint_rejects_invalid_contract(client):
    payload = json.loads(json.dumps(DEFAULT_BUILD_PROFILE))
    payload["fund_count"] = 21

    response = client.put("/api/build-profile", json=payload)

    assert response.status_code == 422


def test_build_profile_endpoint_returns_safe_read_error(
    client, tmp_path, monkeypatch
):
    state_dir = tmp_path / "plugin-state"
    profile_path = state_dir / "profiles" / "default.json"
    profile_path.parent.mkdir(parents=True)
    profile_path.write_text('{"private": "sensitive"}', encoding="utf-8")
    monkeypatch.setenv("FUND_EXPERT_STATE_DIR", str(state_dir))

    response = client.get("/api/build-profile")

    assert response.status_code == 503
    assert response.json() == {
        "detail": {
            "code": "BUILD_PROFILE_UNAVAILABLE",
            "message": "Build-plugin profile is unavailable or invalid.",
        }
    }
    assert "sensitive" not in response.text


def test_build_profile_endpoint_returns_safe_write_error(client, monkeypatch):
    monkeypatch.setattr(
        api,
        "save_build_profile",
        lambda profile: (_ for _ in ()).throw(
            BuildProfileError("sensitive path")
        ),
    )

    response = client.put("/api/build-profile", json=DEFAULT_BUILD_PROFILE)

    assert response.status_code == 500
    assert response.json() == {
        "detail": {
            "code": "BUILD_PROFILE_SAVE_FAILED",
            "message": "Build-plugin profile could not be saved.",
        }
    }
    assert "sensitive path" not in response.text


def test_selection_rules_update_writes_the_user_file_and_not_the_package(
    client, user_rules_file
):
    packaged = rules_module.DEFAULT_RULES_FILE.read_bytes()
    cleanup = rules_module.get_cleanup_rules()
    payload = {
        "bucket_rules": [
            {"keyword": "YENİ STRATEJİ", "category": "custom_strategy"},
        ],
        "sector_rules": [
            {"keyword": "UZAY", "category": "space"},
        ],
        "exclusion_rules": ["OKS", "KAPALI"],
    }

    response = client.put("/api/selection-rules", json=payload)

    assert response.status_code == 200
    assert response.json() == payload
    assert client.get("/api/selection-rules").json() == payload
    assert json.loads(user_rules_file.read_text(encoding="utf-8")) == {
        "bucket_rules": [["YENİ STRATEJİ", "custom_strategy"]],
        "sector_rules": [["UZAY", "space"]],
        "exclusion_rules": ["OKS", "KAPALI"],
    }
    assert rules_module.DEFAULT_RULES_FILE.read_bytes() == packaged
    assert rules_module.get_cleanup_rules() == cleanup
    assert rules_module.get_bucket_rules() == (
        ("YENİ STRATEJİ", "custom_strategy"),
    )


def test_selection_rules_update_without_edits_saves_nothing(client, user_rules_file):
    """The defaults survive the round trip, so an untouched list is never pinned."""
    payload = client.get("/api/selection-rules").json()

    response = client.put("/api/selection-rules", json=payload)

    assert response.status_code == 200
    assert not user_rules_file.exists()


def test_selection_rules_reset_returns_the_defaults(client, user_rules_file):
    defaults = client.get("/api/selection-rules").json()
    client.put("/api/selection-rules", json={**defaults, "exclusion_rules": ["KAPALI"]})
    assert rules_module.get_exclusion_rules() == ("KAPALI",)

    response = client.delete("/api/selection-rules")

    assert response.status_code == 200
    assert response.json() == defaults
    assert client.get("/api/selection-rules").json() == defaults
    assert not user_rules_file.exists()
    assert rules_module.get_exclusion_rules() == ("OKS",)


def test_damaged_user_rules_are_reported_and_only_reset_replaces_them(
    client, user_rules_file, monkeypatch
):
    defaults = client.get("/api/selection-rules").json()
    # A run fills the rule caches; the damage below must still be noticed.
    assert client.post("/api/generate", json={"universe": "tefas"}).status_code == 200
    user_rules_file.parent.mkdir(parents=True)
    user_rules_file.write_text('{"bucket_rules": [', encoding="utf-8")
    refreshed = []
    monkeypatch.setattr(api, "_refresh_data", refreshed.append)

    responses = [
        client.get("/api/selection-rules"),
        client.put("/api/selection-rules", json=defaults),
        client.post("/api/generate", json={"universe": "tefas", "refresh_data": True}),
    ]

    for response in responses:
        assert response.status_code == 503
        detail = response.json()["detail"]
        assert detail["code"] == "USER_RULES_INVALID"
        assert "~/.fundexpert/selection_rules.json" in detail["message"]
        assert "not valid UTF-8 JSON" in detail["message"]
        assert str(user_rules_file.parent) not in response.text
    assert refreshed == []
    assert user_rules_file.read_text(encoding="utf-8") == '{"bucket_rules": ['

    assert client.delete("/api/selection-rules").json() == defaults
    assert client.post("/api/generate", json={"universe": "tefas"}).status_code == 200


def test_unreadable_default_rules_are_not_blamed_on_the_user(
    client, user_rules_file, monkeypatch, tmp_path
):
    payload = client.get("/api/selection-rules").json()
    client.put("/api/selection-rules", json={**payload, "exclusion_rules": ["KAPALI"]})
    monkeypatch.setattr(rules_module, "DEFAULT_RULES_FILE", tmp_path / "missing.json")

    for response in (
        client.get("/api/selection-rules"),
        client.delete("/api/selection-rules"),
        client.post("/api/generate", json={"universe": "tefas"}),
    ):
        assert response.status_code == 503
        assert response.json()["detail"]["code"] == "RULES_UNAVAILABLE"
    # Reset has nothing to go back to, so it keeps the edits.
    assert user_rules_file.exists()


def test_selection_rules_reset_returns_safe_delete_error(client, monkeypatch):
    def fail():
        raise OSError("sensitive path")

    monkeypatch.setattr(api, "reset_editable_rules", fail)

    response = client.delete("/api/selection-rules")

    assert response.status_code == 500
    assert response.json()["detail"]["code"] == "RULES_RESET_FAILED"
    assert "sensitive path" not in response.text


def test_selection_rules_update_rejects_duplicate_keywords(
    client, user_rules_file
):
    payload = {
        "bucket_rules": [
            {"keyword": "ALTIN", "category": "precious_metals"},
            {"keyword": "altın", "category": "other"},
        ],
        "sector_rules": [],
        "exclusion_rules": [],
    }

    response = client.put("/api/selection-rules", json=payload)

    assert response.status_code == 422
    assert "Duplicate strategy keywords" in response.text
    assert not user_rules_file.exists()


def test_selection_rules_update_rejects_an_exclusion_the_file_could_not_hold(
    client, user_rules_file
):
    payload = client.get("/api/selection-rules").json()
    payload["exclusion_rules"] = ["X" * (rules_module.MAX_KEYWORD_LENGTH + 1)]

    response = client.put("/api/selection-rules", json=payload)

    assert response.status_code == 422
    assert "at most 120 characters" in response.text
    assert not user_rules_file.exists()


def test_selection_rules_update_returns_safe_write_error(
    client, monkeypatch
):
    monkeypatch.setattr(
        api,
        "save_editable_rules",
        lambda rules: (_ for _ in ()).throw(OSError("sensitive path")),
    )
    payload = client.get("/api/selection-rules").json()

    response = client.put("/api/selection-rules", json=payload)

    assert response.status_code == 500
    assert response.json() == {
        "detail": {
            "code": "RULES_SAVE_FAILED",
            "message": "Selection rules could not be saved.",
        }
    }
    assert "sensitive path" not in response.text


def test_founders_and_generate_use_active_universe_specific_options(
    client, monkeypatch
):
    candidates, manifest = api.get_cached_candidates("tefas")
    candidates = candidates.copy()
    ak = "AK PORTFÖY YÖNETİMİ A.Ş."
    ata = "ATA PORTFÖY YÖNETİMİ A.Ş."
    candidates["kurucu"] = [ak, ata, ak]
    monkeypatch.setattr(
        api, "get_cached_candidates", lambda universe: (candidates, manifest)
    )

    options_response = client.get("/api/founders?universe=tefas")
    generate_response = client.post(
        "/api/generate",
        json={"universe": "tefas", "founder": ak, "n": 2},
    )

    assert options_response.status_code == 200
    assert options_response.json()["founders"] == [
        {"name": ak, "fund_count": 2},
        {"name": ata, "fund_count": 1},
    ]
    assert generate_response.status_code == 200
    body = generate_response.json()
    assert body["header"]["candidate_total"] == 3
    assert body["header"]["candidate_after_founder"] == 2
    assert body["header"]["founder"] == ak


def test_generate_reports_a_partial_portfolio_as_code_and_numbers(client):
    body = client.post("/api/generate", json={"universe": "tefas", "n": 8}).json()

    picked = len(body["weighted"])
    assert 0 < picked < 8
    assert body["header"]["warning"] == {
        "code": "partial_portfolio",
        "picked": picked,
        "requested": 8,
    }


def test_generate_reports_an_empty_pool_as_code_and_numbers(client, monkeypatch):
    candidates, manifest = api.get_cached_candidates("tefas")
    candidates = candidates.assign(applied_management_fee_pct=float("nan"))
    monkeypatch.setattr(
        api, "get_cached_candidates", lambda universe: (candidates, manifest)
    )

    response = client.post("/api/generate", json={"universe": "tefas", "n": 8})

    assert response.status_code == 200
    body = response.json()
    assert body["weighted"] == []
    assert body["header"]["warning"] == {
        "code": "empty_pool",
        "picked": 0,
        "requested": 8,
    }


def test_generate_reports_the_risk_limit_and_what_it_removed(client):
    low = client.post("/api/generate", json={"universe": "tefas", "risk_level": "low"}).json()
    high = client.post("/api/generate", json={"universe": "tefas", "risk_level": "high"}).json()

    # Fixture risk ratings: AAA 4, BBB 6, CCC 2.
    assert [fund["fon_kodu"] for fund in low["weighted"]] == ["CCC"]
    assert (low["header"]["max_risk"], low["header"]["excluded_risk"]) == (3, 2)
    assert (high["header"]["max_risk"], high["header"]["excluded_risk"]) == (None, 0)


def test_generate_rejects_founder_outside_active_universe(client):
    response = client.post(
        "/api/generate",
        json={
            "universe": "befas",
            "fund_scope": "all",
            "founder": "AK PORTFÖY YÖNETİMİ A.Ş.",
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "INVALID_FOUNDER"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("universe", "invalid"),
        ("risk_level", "extreme"),
        ("horizon", "annual"),
        ("volume_priority", "urgent"),
        ("fee_priority", "urgent"),
        ("momentum_priority", "urgent"),
        ("n", 0),
        ("n", 21),
        ("n", "8"),
        ("n", True),
        ("diversification_mode", "unlimited"),
        ("max_per_type", 0),
        ("max_per_type", 21),
        ("max_per_type", "3"),
        ("max_per_sector", 0),
        ("max_per_sector", 21),
        ("max_per_sector", True),
    ],
)
def test_generate_rejects_invalid_fields(client, field, value):
    payload = {"universe": "tefas", field: value}

    response = client.post("/api/generate", json=payload)

    assert response.status_code == 422


def test_generate_passes_mode_and_optional_caps_to_pipeline(client, monkeypatch):
    captured = {}
    real_run_pipeline = api.run_pipeline

    def capture(candidates, config):
        captured["config"] = config
        return real_run_pipeline(candidates, config)

    monkeypatch.setattr(api, "run_pipeline", capture)
    response = client.post(
        "/api/generate",
        json={
            "universe": "tefas",
            "n": 12,
            "diversification_mode": "relaxed",
            "max_per_type": 6,
        },
    )

    assert response.status_code == 200
    assert captured["config"].diversification_mode == "relaxed"
    assert captured["config"].max_per_type == 6
    assert captured["config"].max_per_sector is None


def test_generate_writes_run_the_cli_history_loader_can_read(client):
    response = client.post(
        "/api/generate",
        json={
            "universe": "tefas",
            "momentum_priority": "high",
            "n": 12,
            "diversification_mode": "relaxed",
            "max_per_type": 6,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {
        "weighted",
        "header",
        "hits_for_render",
        "news_meta",
        "selection",
        "data_snapshot",
    }
    record = load_last_run("tefas", history_dir=api.HISTORY_DIR)
    assert record is not None
    assert [pick["fon_kodu"] for pick in record["picks"]] == [
        fund["fon_kodu"] for fund in body["weighted"]
    ]
    assert record["momentum_priority"] == "high"
    assert record["founder"] is None
    assert record["max_per_type"] == 6
    assert record["max_per_sector"] == 4
    assert record["data_snapshot"]["bundle_id"] == body["data_snapshot"]["bundle_id"]
    assert record["universe"] == "tefas"
    assert record["n"] == 12


def test_generate_reports_failed_news_searches(client, monkeypatch):
    def failing_query(**_kwargs):
        raise NewsSearchError("HTTP 401")

    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test")
    monkeypatch.setattr("fundexpert.news.penalty.query_negative_news", failing_query)

    response = client.post("/api/generate", json={"universe": "tefas", "news_enabled": True})

    assert response.status_code == 200
    news_meta = response.json()["news_meta"]
    assert news_meta["total_hits"] == 0
    assert news_meta["searches_total"] > 0
    assert news_meta["searches_failed"] == news_meta["searches_total"]
    assert news_meta["searches_timed_out"] == 0


def test_generate_skips_history_when_the_client_opts_out(client):
    payload = {"universe": "tefas"}

    automatic = client.post("/api/generate", json={**payload, "save_history": False})
    assert automatic.status_code == 200
    assert not api.HISTORY_DIR.exists()

    # A run the user starts is saved, once per result.
    for _ in range(2):
        requested = client.post("/api/generate", json=payload)
        assert requested.json()["weighted"] == automatic.json()["weighted"]
    archived = [p for p in api.HISTORY_DIR.iterdir() if not p.name.startswith("latest_")]
    assert len(archived) == 1


def test_generate_returns_portfolio_when_history_write_fails(client, monkeypatch):
    def fail_save(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(api, "save_run", fail_save)

    response = client.post("/api/generate", json={"universe": "tefas"})

    assert response.status_code == 200
    assert response.json()["header"]["universe"] == "tefas"
    assert load_last_run("tefas", history_dir=api.HISTORY_DIR) is None


def test_generate_rejects_extra_fields(client):
    response = client.post(
        "/api/generate",
        json={"universe": "tefas", "unexpected": "value"},
    )

    assert response.status_code == 422


def test_generate_returns_safe_503_for_missing_data(client, monkeypatch, tmp_path):
    monkeypatch.setattr(api, "DATA_ROOT", tmp_path / "missing")
    api.clear_candidate_cache()

    response = client.post("/api/generate", json={"universe": "tefas"})

    assert response.status_code == 503
    assert response.json() == {
        "detail": {
            "code": "DATA_UNAVAILABLE",
            "message": "Data for TEFAS is unavailable or invalid.",
        }
    }


def test_generate_returns_safe_500_for_unexpected_pipeline_error(client, monkeypatch):
    def fail_pipeline(*args, **kwargs):
        raise RuntimeError("sensitive internal detail")

    monkeypatch.setattr(api, "run_pipeline", fail_pipeline)

    response = client.post("/api/generate", json={"universe": "tefas"})

    assert response.status_code == 500
    assert response.json() == {
        "detail": {
            "code": "INTERNAL_ERROR",
            "message": "Portfolio generation failed unexpectedly.",
        }
    }
    assert "sensitive" not in response.text


def test_data_status_reports_availability_and_file_provenance(client):
    response = client.get("/api/data-status")

    assert response.status_code == 200
    statuses = {item["universe"]: item for item in response.json()["universes"]}
    assert statuses["tefas"]["available"] is True
    assert statuses["befas"]["available"] is True
    assert statuses["tefas"]["snapshot"]["row_count"] == 3
    assert len(statuses["tefas"]["files"]) == 3
    assert all(len(item["sha256"]) == 64 for item in statuses["tefas"]["files"])


def test_data_status_keeps_other_universe_available(client, monkeypatch, tmp_path, fixtures_dir):
    data_root = tmp_path / "partial"
    _copy_universe(fixtures_dir, data_root, "tefas")
    monkeypatch.setattr(api, "DATA_ROOT", data_root)

    response = client.get("/api/data-status")

    statuses = {item["universe"]: item for item in response.json()["universes"]}
    assert statuses["tefas"]["available"] is True
    assert statuses["befas"] == {
        "universe": "befas",
        "available": False,
        "snapshot": None,
        "files": [],
        "error": {
            "code": "DATA_UNAVAILABLE",
            "message": "Data for BEFAS is unavailable or invalid.",
        },
    }


def test_deleted_file_invalidates_cache_instead_of_serving_stale_data(
    client, monkeypatch
):
    first = client.post("/api/generate", json={"universe": "tefas"})
    assert first.status_code == 200
    data_root = api.DATA_ROOT
    (data_root / "tefas" / "getiri.csv").unlink()

    second = client.post("/api/generate", json={"universe": "tefas"})

    assert second.status_code == 503


def test_changed_bundle_fingerprint_refreshes_cached_candidates(client):
    payload = {
        "universe": "tefas",
        "n": 3,
        "max_per_type": 20,
        "max_per_sector": 20,
    }
    first = client.post("/api/generate", json=payload)
    assert first.status_code == 200
    first_id = first.json()["data_snapshot"]["bundle_id"]

    path = api.DATA_ROOT / "tefas" / "getiri.csv"
    path.write_text(
        path.read_text(encoding="utf-8").replace("ALPHA FON", "OMEGA FON", 1),
        encoding="utf-8",
    )
    second = client.post("/api/generate", json=payload)

    assert second.status_code == 200
    assert second.json()["data_snapshot"]["bundle_id"] != first_id
    names = {item["fon_adi"] for item in second.json()["weighted"]}
    assert "OMEGA FON" in names


def _with_open_codes(monkeypatch, universe, open_flags, founders=None):
    candidates, manifest = api.get_cached_candidates(universe)
    candidates = candidates.copy()
    candidates[OPEN_TO_PLATFORM_COLUMN] = open_flags
    if founders is not None:
        candidates["kurucu"] = founders
    monkeypatch.setattr(
        api, "get_cached_candidates", lambda requested: (candidates, manifest)
    )


@pytest.mark.parametrize("universe", ["tefas", "befas"])
def test_generate_defaults_to_open_funds_and_all_widens_the_pool(
    client, monkeypatch, universe
):
    _with_open_codes(monkeypatch, universe, [True, True, False])

    request = {"universe": universe, "n": 2, "risk_level": "high"}
    default = client.post("/api/generate", json=request)
    widened = client.post("/api/generate", json={**request, "fund_scope": "all"})

    assert default.status_code == 200
    assert default.json()["header"]["fund_scope"] == "open"
    assert default.json()["header"]["candidate_total"] == 2
    assert {fund["fon_kodu"] for fund in default.json()["weighted"]} == {"AAA", "BBB"}
    assert widened.status_code == 200
    assert widened.json()["header"]["fund_scope"] == "all"
    assert widened.json()["header"]["candidate_total"] == 3


def test_generate_records_fund_scope_in_history(client, monkeypatch):
    _with_open_codes(monkeypatch, "befas", [True, True, False])

    response = client.post(
        "/api/generate", json={"universe": "befas", "fund_scope": "all", "n": 2}
    )

    assert response.status_code == 200
    assert load_last_run("befas", history_dir=api.HISTORY_DIR)["fund_scope"] == "all"


def test_changing_scope_stays_on_the_once_per_day_refresh_check(client, monkeypatch):
    _with_open_codes(monkeypatch, "tefas", [True, True, False])
    manifest = api.resolve_active_bundle("tefas", api.DATA_ROOT).manifest
    calls = []

    def refresh(universe, data_root, *, force):
        calls.append((universe, force))
        return DataRefreshResult(universe, False, manifest)

    monkeypatch.setattr(api, "refresh_universe", refresh)

    for scope in ("open", "all"):
        response = client.post(
            "/api/generate",
            json={"universe": "tefas", "fund_scope": scope, "refresh_data": True, "n": 2},
        )
        assert response.status_code == 200

    assert calls == [("tefas", False), ("tefas", False)]


def test_founders_follow_the_selected_scope(client, monkeypatch):
    ak = "AK PORTFÖY YÖNETİMİ A.Ş."
    ata = "ATA PORTFÖY YÖNETİMİ A.Ş."
    _with_open_codes(monkeypatch, "tefas", [True, True, False], [ak, ak, ata])

    open_response = client.get("/api/founders?universe=tefas")
    all_response = client.get("/api/founders?universe=tefas&fund_scope=all")
    closed_founder = client.post(
        "/api/generate", json={"universe": "tefas", "founder": ata, "n": 1}
    )

    assert open_response.json()["fund_scope"] == "open"
    assert open_response.json()["founders"] == [{"name": ak, "fund_count": 2}]
    assert all_response.json()["founders"] == [
        {"name": ak, "fund_count": 2},
        {"name": ata, "fund_count": 1},
    ]
    assert closed_founder.status_code == 422
    assert closed_founder.json()["detail"]["code"] == "INVALID_FOUNDER"


@pytest.mark.parametrize(
    ("universe", "scope"),
    [("tefas", "all"), ("befas", "open")],
)
def test_bundle_without_open_codes_fails_closed_for_other_scope(client, universe, scope):
    generate = client.post(
        "/api/generate", json={"universe": universe, "fund_scope": scope}
    )
    founders = client.get(f"/api/founders?universe={universe}&fund_scope={scope}")

    for response in (generate, founders):
        assert response.status_code == 503
        assert response.json()["detail"]["code"] == "FUND_SCOPE_UNAVAILABLE"


def test_generate_rejects_unknown_fund_scope(client):
    response = client.post(
        "/api/generate", json={"universe": "tefas", "fund_scope": "closed"}
    )

    assert response.status_code == 422


def _with_serbest_fund(monkeypatch, universe, founders=None):
    candidates, manifest = api.get_cached_candidates(universe)
    candidates = candidates.copy()
    candidates["umbrella_type"] = candidates["umbrella_type"].astype(str)
    candidates.loc[candidates["fon_kodu"] == "AAA", "umbrella_type"] = "Serbest Şemsiye Fonu"
    if founders is not None:
        candidates["kurucu"] = founders
    monkeypatch.setattr(
        api, "get_cached_candidates", lambda requested: (candidates, manifest)
    )


def test_generate_drops_serbest_funds_for_retail_by_default(client, monkeypatch):
    _with_serbest_fund(monkeypatch, "tefas")

    retail = client.post("/api/generate", json={"universe": "tefas", "n": 3})
    qualified = client.post(
        "/api/generate",
        json={"universe": "tefas", "investor_type": "qualified", "n": 3},
    )

    assert retail.status_code == 200
    assert retail.json()["header"]["investor_type"] == "retail"
    assert retail.json()["header"]["excluded_qualified_only"] == 1
    assert "AAA" not in {fund["fon_kodu"] for fund in retail.json()["weighted"]}
    assert qualified.status_code == 200
    assert qualified.json()["header"]["investor_type"] == "qualified"
    assert qualified.json()["header"]["excluded_qualified_only"] == 0
    assert "AAA" in {fund["fon_kodu"] for fund in qualified.json()["weighted"]}
    assert load_last_run("tefas", history_dir=api.HISTORY_DIR)["investor_type"] == "qualified"


def test_founders_follow_the_investor_type(client, monkeypatch):
    ak = "AK PORTFÖY YÖNETİMİ A.Ş."
    ata = "ATA PORTFÖY YÖNETİMİ A.Ş."
    _with_serbest_fund(monkeypatch, "tefas", [ata, ak, ak])

    retail = client.get("/api/founders?universe=tefas")
    qualified = client.get("/api/founders?universe=tefas&investor_type=qualified")
    serbest_only_founder = client.post(
        "/api/generate", json={"universe": "tefas", "founder": ata, "n": 1}
    )

    assert retail.json()["investor_type"] == "retail"
    assert retail.json()["founders"] == [{"name": ak, "fund_count": 2}]
    assert {founder["name"] for founder in qualified.json()["founders"]} == {ak, ata}
    assert serbest_only_founder.status_code == 422
    assert serbest_only_founder.json()["detail"]["code"] == "INVALID_FOUNDER"


def test_generate_rejects_unknown_investor_type(client):
    response = client.post(
        "/api/generate", json={"universe": "tefas", "investor_type": "pro"}
    )

    assert response.status_code == 422
