from dataclasses import FrozenInstanceError
from datetime import datetime

import pytest

from fundexpert import config, ui
from fundexpert.pipeline import PipelineConfig


def test_priority_weights_match_spec():
    assert config.DEFAULT_SCORING_CONFIG.priority_weights == {"low": 0.10, "medium": 0.30, "high": 0.60}


def test_risk_level_lambdas_match_spec():
    # Keyed by desired risk level: "low" → big penalty (wants safe funds),
    # "high" → tiny penalty (wants risky funds).
    assert config.DEFAULT_SCORING_CONFIG.risk_level_lambdas == {"low": 0.60, "medium": 0.25, "high": 0.05}


def test_horizon_buckets_match_spec():
    assert config.DEFAULT_SCORING_CONFIG.horizon_buckets == {
        "short":  ("ret_1m", "ret_3m"),
        "medium": ("ret_6m", "ret_1y"),
        "long":   ("ret_3y", "ret_5y"),
    }


def test_weight_epsilon():
    assert config.DEFAULT_SELECTION_CONFIG.weight_epsilon == 0.01


@pytest.mark.parametrize(
    ("shared", "field"),
    [
        (config.DEFAULT_SCORING_CONFIG, "priority_weights"),
        (config.DEFAULT_SELECTION_CONFIG, "weight_epsilon"),
        (config.DEFAULT_NEWS_CONFIG, "cache_dir"),
    ],
)
def test_shared_default_configs_cannot_be_reassigned(shared, field):
    with pytest.raises(FrozenInstanceError):
        setattr(shared, field, None)


def test_default_pipeline_config_uses_the_isolated_news_cache(tmp_path):
    """Guards the conftest patch: a news test must never reach the real cache."""
    run = PipelineConfig(
        universe="tefas", risk_level="medium", horizon="medium", volume_priority="medium",
        fee_priority="medium", momentum_priority="medium", n=8, now=datetime(2026, 5, 2),
    )
    assert run.news_config.cache_dir == tmp_path / "news_cache"


def test_last_run_answers_use_the_isolated_file(tmp_path):
    """Guards the conftest patch: a CLI test must never overwrite the user's saved answers."""
    assert ui.LAST_RUN_FILE == tmp_path / "state" / "last.json"


@pytest.mark.parametrize(
    ("mode", "n", "expected"),
    [
        ("strict", 1, 2),
        ("strict", 11, 2),
        ("strict", 12, 2),
        ("strict", 15, 2),
        ("strict", 16, 2),
        ("strict", 20, 2),
        ("balanced", 1, 2),
        ("balanced", 11, 2),
        ("balanced", 12, 3),
        ("balanced", 15, 3),
        ("balanced", 16, 4),
        ("balanced", 20, 4),
        ("relaxed", 1, 3),
        ("relaxed", 11, 3),
        ("relaxed", 12, 4),
        ("relaxed", 15, 4),
        ("relaxed", 16, 5),
        ("relaxed", 20, 5),
    ],
)
def test_resolve_diversification_caps_schedule(mode, n, expected):
    assert config.resolve_diversification_caps(n, mode) == (expected, expected)


def test_resolve_diversification_caps_applies_independent_overrides():
    assert config.resolve_diversification_caps(
        16,
        "balanced",
        max_per_type=7,
    ) == (7, 4)
    assert config.resolve_diversification_caps(
        12,
        "relaxed",
        max_per_sector=6,
    ) == (4, 6)


@pytest.mark.parametrize(
    ("n", "mode", "max_per_type", "max_per_sector"),
    [
        (0, "balanced", None, None),
        (21, "balanced", None, None),
        (8, "unknown", None, None),
        (8, "balanced", 0, None),
        (8, "balanced", None, 21),
    ],
)
def test_resolve_diversification_caps_rejects_invalid_inputs(
    n, mode, max_per_type, max_per_sector
):
    with pytest.raises(ValueError):
        config.resolve_diversification_caps(
            n,
            mode,
            max_per_type=max_per_type,
            max_per_sector=max_per_sector,
        )


def test_every_risk_level_has_a_limit_entry():
    scoring = config.DEFAULT_SCORING_CONFIG
    assert scoring.risk_level_max_srri == {"low": 3, "medium": 5, "high": None}
    assert scoring.risk_level_max_srri.keys() == scoring.risk_level_lambdas.keys()
