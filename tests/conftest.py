from pathlib import Path

import pytest

from fundexpert.config import DEFAULT_NEWS_CONFIG
from fundexpert.utils import rules as rules_module

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def fixtures_dir() -> Path:
    return FIXTURES


@pytest.fixture(autouse=True)
def isolate_user_files(monkeypatch, tmp_path):
    """Never let a test touch the user's run history, news cache or selection rules."""
    monkeypatch.setattr("fundexpert.api.HISTORY_DIR", tmp_path / "runs")
    monkeypatch.setattr("fundexpert.cli.HISTORY_DIR", tmp_path / "runs")
    monkeypatch.setattr(DEFAULT_NEWS_CONFIG, "cache_dir", tmp_path / "news_cache")
    monkeypatch.setattr(
        rules_module, "SELECTION_RULES_FILE", tmp_path / "state" / "selection_rules.json"
    )
    rules_module.clear_rules_cache()
    yield
    rules_module.clear_rules_cache()
