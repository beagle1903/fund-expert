"""Tests for fundexpert.history.store."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

from fundexpert.config import HISTORY_MAX_RUNS
from fundexpert.history.store import load_last_run, save_run


def _make_selected() -> pd.DataFrame:
    return pd.DataFrame({
        "fon_kodu": ["AAK", "BBB"],
        "fon_adi":  ["AK PORTFÖY PARA PİYASASI", "BETA PORTFÖY HİSSE FON"],
        "umbrella_type": ["Para Piyasası", "Hisse Senedi"],
        "risk":          [2, 6],
        "display_weight_pct": [60.0, 40.0],
        "score":         [0.72, 0.55],
        "strategy":      ["para_piyasasi", "hisse"],
        "sector":        ["diversified", "diversified"],
    })


def _make_header(universe: str = "tefas") -> dict:
    return {
        "timestamp": datetime(2026, 5, 12, 10, 30),
        "universe": universe,
        "risk_level": "medium",
        "horizon": "medium",
        "volume_priority": "medium",
        "fee_priority": "medium",
        "n": 8,
        "candidate_total": 1000,
        "candidate_kept": 950,
        "warning": None,
        "excluded_horizon": 0,
    }


def test_save_run_creates_file(tmp_path):
    path = save_run(_make_selected(), _make_header(), history_dir=tmp_path)
    assert path.exists()
    assert path.suffix == ".json"


def test_save_run_filename_contains_universe_and_timestamp(tmp_path):
    path = save_run(_make_selected(), _make_header("befas"), history_dir=tmp_path)
    assert "befas" in path.name
    assert "2026-05-12" in path.name


def test_save_run_record_structure(tmp_path):
    path = save_run(_make_selected(), _make_header(), history_dir=tmp_path)
    record = json.loads(path.read_text(encoding="utf-8"))
    assert record["universe"] == "tefas"
    assert record["horizon"] == "medium"
    assert len(record["picks"]) == 2
    pick = record["picks"][0]
    assert pick["fon_kodu"] == "AAK"
    assert pick["weight_pct"] == 60
    assert isinstance(pick["score"], float)


def test_save_run_keeps_compare_fields_load_last_run_can_read(tmp_path):
    header = _make_header()
    header.update(
        founder="AK PORTFÖY YÖNETİMİ A.Ş.",
        momentum_priority="high",
        max_per_type=6,
        max_per_sector=4,
        data_snapshot={
            "universe": "tefas",
            "bundle_id": "tefas-20260502T110213Z",
            "source": "legacy",
            "exported_at": "2026-05-02T11:02:13",
            "imported_at": None,
            "row_count": 3,
        },
    )

    save_run(_make_selected(), header, history_dir=tmp_path)
    record = load_last_run("tefas", history_dir=tmp_path)

    assert record["founder"] == "AK PORTFÖY YÖNETİMİ A.Ş."
    assert record["momentum_priority"] == "high"
    assert record["max_per_type"] == 6
    assert record["max_per_sector"] == 4
    assert record["data_snapshot"]["bundle_id"] == "tefas-20260502T110213Z"
    assert record["picks"][0]["fon_kodu"] == "AAK"


def test_save_run_creates_history_dir_if_missing(tmp_path):
    nested = tmp_path / "does" / "not" / "exist"
    save_run(_make_selected(), _make_header(), history_dir=nested)
    assert nested.exists()


def test_load_last_run_returns_none_when_dir_missing(tmp_path):
    result = load_last_run("tefas", history_dir=tmp_path / "empty")
    assert result is None


def test_load_last_run_returns_none_when_no_matching_universe(tmp_path):
    save_run(_make_selected(), _make_header("tefas"), history_dir=tmp_path)
    result = load_last_run("befas", history_dir=tmp_path)
    assert result is None


def test_load_last_run_returns_most_recent(tmp_path):
    h1 = {**_make_header(), "timestamp": datetime(2026, 5, 1, 9, 0)}
    h2 = {**_make_header(), "timestamp": datetime(2026, 5, 12, 10, 30), "n": 9}
    save_run(_make_selected(), h1, history_dir=tmp_path)
    save_run(_make_selected(), h2, history_dir=tmp_path)
    result = load_last_run("tefas", history_dir=tmp_path)
    assert "2026-05-12" in result["timestamp"]


def test_load_last_run_filters_by_universe(tmp_path):
    save_run(_make_selected(), _make_header("tefas"), history_dir=tmp_path)
    save_run(_make_selected(), _make_header("befas"), history_dir=tmp_path)
    result = load_last_run("befas", history_dir=tmp_path)
    assert result["universe"] == "befas"


def test_load_last_run_returns_none_on_corrupt_json(tmp_path):
    corrupt = tmp_path / "2026-05-12_10-30-00_tefas.json"
    corrupt.write_text("not valid json", encoding="utf-8")
    result = load_last_run("tefas", history_dir=tmp_path)
    assert result is None

def test_older_run_saved_later_does_not_replace_latest(tmp_path):
    newer = {**_make_header(), "timestamp": datetime(2026, 5, 12, 10, 30, 5)}
    older = {**_make_header(), "timestamp": datetime(2026, 5, 12, 10, 30, 1), "n": 9}
    save_run(_make_selected(), newer, history_dir=tmp_path)
    save_run(_make_selected(), older, history_dir=tmp_path)

    result = load_last_run("tefas", history_dir=tmp_path)

    assert result["timestamp"].startswith("2026-05-12T10:30:05")


def test_same_second_runs_keep_separate_archive_files(tmp_path):
    first = {**_make_header(), "timestamp": datetime(2026, 5, 12, 10, 30, 0, 1)}
    second = {**_make_header(), "timestamp": datetime(2026, 5, 12, 10, 30, 0, 2), "n": 9}

    first_path = save_run(_make_selected(), first, history_dir=tmp_path)
    second_path = save_run(_make_selected(), second, history_dir=tmp_path)

    assert first_path != second_path
    assert first_path.exists()
    assert second_path.exists()
    assert load_last_run("tefas", history_dir=tmp_path)["timestamp"] == "2026-05-12T10:30:00.000002"


def test_save_run_ignores_oserror_on_replace_latest(tmp_path):
    from unittest.mock import patch
    import os
    original_replace = os.replace
    def mock_replace(src, dst):
        if "latest" in str(dst):
            raise OSError("Disk full")
        original_replace(src, dst)
        
    with patch("os.replace", side_effect=mock_replace):
        path = save_run(_make_selected(), _make_header(), history_dir=tmp_path)
    # the function should complete and return the path, catching the OSError
    assert path.exists()
    assert list(tmp_path.iterdir()) == [path]  # no temporary file left behind


# ---- unchanged results ----

_START = datetime(2026, 5, 12, 10, 30)
_SNAPSHOT = {"universe": "tefas", "bundle_id": "bundle-1", "row_count": 3}


def _header_at(minutes: int, universe: str = "tefas", **changes) -> dict:
    return {**_make_header(universe), "timestamp": _START + timedelta(minutes=minutes), **changes}


def _archives(history_dir: Path) -> list[str]:
    return sorted(p.name for p in history_dir.iterdir() if not p.name.startswith("latest_"))


def test_unchanged_result_is_not_saved_twice(tmp_path):
    first = save_run(_make_selected(), _header_at(0, data_snapshot=_SNAPSHOT), history_dir=tmp_path)
    second = save_run(_make_selected(), _header_at(5, data_snapshot=_SNAPSHOT), history_dir=tmp_path)

    assert second == first
    assert _archives(tmp_path) == [first.name]
    # --diff-last keeps comparing with the run that first gave this result.
    assert load_last_run("tefas", history_dir=tmp_path)["timestamp"] == _START.isoformat()


@pytest.mark.parametrize("changes", [
    {"risk_level": "high"},
    {"founder": "AK PORTFÖY YÖNETİMİ A.Ş."},
    {"data_snapshot": {**_SNAPSHOT, "bundle_id": "bundle-2"}},
])
def test_changed_settings_or_snapshot_are_saved(tmp_path, changes):
    base = {"founder": None, "data_snapshot": _SNAPSHOT}
    save_run(_make_selected(), _header_at(0, **base), history_dir=tmp_path)
    save_run(_make_selected(), _header_at(5, **{**base, **changes}), history_dir=tmp_path)

    assert len(_archives(tmp_path)) == 2


@pytest.mark.parametrize("column, values", [
    ("fon_kodu", ["AAK", "CCC"]),
    ("display_weight_pct", [55.0, 45.0]),
    ("score", [0.72, 0.56]),
])
def test_changed_picks_are_saved(tmp_path, column, values):
    save_run(_make_selected(), _header_at(0), history_dir=tmp_path)
    save_run(_make_selected().assign(**{column: values}), _header_at(5), history_dir=tmp_path)

    assert len(_archives(tmp_path)) == 2


def test_slow_older_run_does_not_replace_a_newer_unchanged_one(tmp_path):
    save_run(_make_selected(), _header_at(0), history_dir=tmp_path)
    save_run(_make_selected(), _header_at(10), history_dir=tmp_path)  # unchanged, so skipped
    save_run(_make_selected(), _header_at(7), history_dir=tmp_path)  # must not move the order back
    slow = save_run(_make_selected(), _header_at(8, n=9), history_dir=tmp_path)

    latest = load_last_run("tefas", history_dir=tmp_path)
    assert slow.exists()
    assert latest["n"] == 8
    assert latest["timestamp"] == _START.isoformat()

    # The result still counts as unchanged, and a really newer run replaces it.
    save_run(_make_selected(), _header_at(11), history_dir=tmp_path)
    assert len(_archives(tmp_path)) == 2
    save_run(_make_selected(), _header_at(12, n=9), history_dir=tmp_path)
    assert load_last_run("tefas", history_dir=tmp_path)["n"] == 9


def test_skipped_run_survives_a_failed_latest_update(tmp_path, monkeypatch):
    first = save_run(_make_selected(), _header_at(0), history_dir=tmp_path)

    def fail(src, dst):
        raise PermissionError("in use")

    monkeypatch.setattr("os.replace", fail)

    assert save_run(_make_selected(), _header_at(5), history_dir=tmp_path) == first
    assert len(list(tmp_path.iterdir())) == 2


def test_result_that_returns_after_a_different_one_is_saved(tmp_path):
    for minute, n in enumerate((8, 9, 8)):
        save_run(_make_selected(), _header_at(minute, n=n), history_dir=tmp_path)

    assert len(_archives(tmp_path)) == 3


def test_same_picks_in_the_other_universe_are_saved(tmp_path):
    save_run(_make_selected(), _header_at(0, "tefas"), history_dir=tmp_path)
    save_run(_make_selected(), _header_at(5, "befas"), history_dir=tmp_path)

    assert len(_archives(tmp_path)) == 2


def test_unchanged_result_is_saved_again_when_its_archive_is_gone(tmp_path):
    save_run(_make_selected(), _header_at(0), history_dir=tmp_path).unlink()
    path = save_run(_make_selected(), _header_at(5), history_dir=tmp_path)

    assert path.exists()
    assert _archives(tmp_path) == [path.name]


def test_unreadable_latest_does_not_block_a_save(tmp_path):
    (tmp_path / "latest_tefas.json").write_text("not valid json", encoding="utf-8")
    path = save_run(_make_selected(), _header_at(0), history_dir=tmp_path)

    assert path.exists()
    assert load_last_run("tefas", history_dir=tmp_path)["timestamp"] == _START.isoformat()


# ---- retention ----


def test_default_limit_is_the_documented_one():
    docs = Path(__file__).resolve().parent.parent
    assert HISTORY_MAX_RUNS == 500
    for name in ("README.md", "docs/conventions.md"):
        assert "newest 500 runs" in (docs / name).read_text(encoding="utf-8")


def test_retention_keeps_the_newest_runs_of_all_universes(tmp_path):
    for minute in range(6):
        universe = "befas" if minute % 2 else "tefas"
        save_run(_make_selected(), _header_at(minute, universe, n=minute + 1), history_dir=tmp_path, max_runs=3)

    assert _archives(tmp_path) == [
        "2026-05-12_10-33-00-000000_befas.json",
        "2026-05-12_10-34-00-000000_tefas.json",
        "2026-05-12_10-35-00-000000_befas.json",
    ]


def test_retention_never_prunes_latest_files(tmp_path):
    save_run(_make_selected(), _header_at(0, "befas"), history_dir=tmp_path, max_runs=1)
    save_run(_make_selected(), _header_at(5, "tefas"), history_dir=tmp_path, max_runs=1)

    assert _archives(tmp_path) == ["2026-05-12_10-35-00-000000_tefas.json"]
    assert (tmp_path / "latest_tefas.json").exists()
    assert load_last_run("befas", history_dir=tmp_path)["timestamp"] == _START.isoformat()


def test_retention_orders_old_and_duplicate_names_by_time(tmp_path):
    names = [
        "2026-05-12_09-00-00_tefas.json",  # written before names had microseconds
        "2026-05-12_09-00-00-000001_tefas.json",
        "2026-05-12_09-00-00-000001_2_tefas.json",
    ]
    for name in names:
        (tmp_path / name).write_text("{}", encoding="utf-8")

    path = save_run(_make_selected(), _header_at(0), history_dir=tmp_path, max_runs=3)

    assert _archives(tmp_path) == sorted([*names[1:], path.name])


def test_retention_leaves_files_it_did_not_name(tmp_path):
    foreign = [
        "notes.json",
        "2020-01-01_tefas.json",
        "2020-01-01_00-00-00_other.json",
        "2020-01-01_00-00-00_tefas.json.bak",
        "2020-13-45_00-00-00_tefas.json",
        "my_2020-01-01_00-00-00_tefas.json",
    ]
    for name in foreign:
        (tmp_path / name).write_text("{}", encoding="utf-8")

    path = save_run(_make_selected(), _header_at(0), history_dir=tmp_path, max_runs=1)

    assert _archives(tmp_path) == sorted([*foreign, path.name])


def test_failed_delete_does_not_fail_the_run_or_stop_the_others(tmp_path, monkeypatch, caplog):
    for minute in range(3):
        save_run(_make_selected(), _header_at(minute, n=minute + 1), history_dir=tmp_path)
    locked = "2026-05-12_10-31-00-000000_tefas.json"
    unlink = Path.unlink

    def fail_for_locked(self, missing_ok=False):
        if self.name == locked:
            raise PermissionError("in use")
        unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", fail_for_locked)
    path = save_run(_make_selected(), _header_at(9), history_dir=tmp_path, max_runs=1)

    assert _archives(tmp_path) == [locked, path.name]
    assert "1 old portfolio runs could not be deleted" in caplog.text


def test_file_deleted_by_another_process_is_not_reported(tmp_path, monkeypatch, caplog):
    save_run(_make_selected(), _header_at(0, n=1), history_dir=tmp_path)
    unlink = Path.unlink

    def lose_the_race(self, missing_ok=False):
        unlink(self)
        raise PermissionError("delete pending")

    monkeypatch.setattr(Path, "unlink", lose_the_race)
    path = save_run(_make_selected(), _header_at(9), history_dir=tmp_path, max_runs=1)

    assert _archives(tmp_path) == [path.name]
    assert not caplog.records


def test_failed_listing_does_not_fail_the_run(tmp_path, monkeypatch, caplog):
    def fail(self):
        raise PermissionError("denied")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "iterdir", fail)
        path = save_run(_make_selected(), _header_at(0), history_dir=tmp_path, max_runs=1)

    assert path.exists()
    assert "could not be listed" in caplog.text


# ---- concurrent saves ----


def test_concurrent_identical_runs_leave_one_record(tmp_path):
    with ThreadPoolExecutor(max_workers=8) as pool:
        paths = list(pool.map(
            lambda minute: save_run(_make_selected(), _header_at(minute), history_dir=tmp_path),
            range(16),
        ))

    assert len(set(paths)) == 1
    assert _archives(tmp_path) == [paths[0].name]


def test_concurrent_saves_and_pruning_keep_the_newest(tmp_path):
    def save(minute):
        universe = "befas" if minute % 2 else "tefas"
        return save_run(
            _make_selected(), _header_at(minute, universe, n=minute + 1), history_dir=tmp_path, max_runs=5
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(save, range(30)))

    assert _archives(tmp_path) == [
        f"2026-05-12_10-{30 + minute}-00-000000_{'befas' if minute % 2 else 'tefas'}.json"
        for minute in range(25, 30)
    ]
    assert load_last_run("tefas", history_dir=tmp_path)["n"] == 29
    assert load_last_run("befas", history_dir=tmp_path)["n"] == 30
    assert len(list(tmp_path.iterdir())) == 7  # no temporary files left behind
