from pathlib import Path

import pytest

from fundexpert.config import DEFAULT_NEWS_CONFIG

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def fixtures_dir() -> Path:
    return FIXTURES


@pytest.fixture(autouse=True)
def isolate_user_files(monkeypatch, tmp_path):
    """Never let a test write to, or prune, the user's run history or news cache."""
    monkeypatch.setattr("fundexpert.api.HISTORY_DIR", tmp_path / "runs")
    monkeypatch.setattr("fundexpert.cli.HISTORY_DIR", tmp_path / "runs")
    monkeypatch.setattr(DEFAULT_NEWS_CONFIG, "cache_dir", tmp_path / "news_cache")
