"""Persist portfolio run records for drift tracking."""

import contextlib
import json
import logging
import os
import re
import tempfile
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from fundexpert.config import HISTORY_MAX_RUNS

logger = logging.getLogger(__name__)

_ARCHIVE_STEM_FORMAT = "%Y-%m-%d_%H-%M-%S-%f"
# Names _archive_path produces, plus the older ones without microseconds.
# Pruning deletes nothing else, so latest_<universe>.json never matches.
_ARCHIVE_NAME = re.compile(
    r"(\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})(?:-(\d{6}))?(?:_(\d+))?_(?:tefas|befas)\.json",
    re.ASCII,
)

_save_locks_guard = threading.Lock()
_save_locks: dict[tuple[str, str], threading.Lock] = {}


def _save_lock(history_dir: Path, universe: str) -> threading.Lock:
    key = (str(history_dir), universe)
    with _save_locks_guard:
        lock = _save_locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _save_locks[key] = lock
        return lock


def _archive_path(history_dir: Path, ts: datetime, universe: str) -> Path:
    stem = ts.strftime(_ARCHIVE_STEM_FORMAT)
    path = history_dir / f"{stem}_{universe}.json"
    duplicate = 2
    while path.exists():
        path = history_dir / f"{stem}_{duplicate}_{universe}.json"
        duplicate += 1
    return path


def _archive_sort_key(name: str) -> tuple[datetime, int] | None:
    """Return the (timestamp, duplicate number) in an archive name, or None for any other file."""
    match = _ARCHIVE_NAME.fullmatch(name)
    if match is None:
        return None
    stem, micros, duplicate = match.groups()
    try:
        ts = datetime.strptime(f"{stem}-{micros or '000000'}", _ARCHIVE_STEM_FORMAT)
    except ValueError:
        return None
    return ts, int(duplicate or 1)


def _prune_archives(history_dir: Path, max_runs: int) -> None:
    """Delete the oldest archived runs beyond *max_runs*, counted over all universes.

    Never raises on disk errors: what could not be deleted is retried after the next save.
    """
    try:
        archives = [
            (key, path)
            for path in history_dir.iterdir()
            if (key := _archive_sort_key(path.name)) is not None
        ]
    except OSError as exc:
        logger.warning("Old portfolio runs could not be listed for pruning: %s", exc)
        return
    archives.sort(reverse=True)
    failed = 0
    for _, path in archives[max_runs:]:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            # Another process may have deleted it at the same moment.
            failed += path.exists()
    if failed:
        logger.warning("%d old portfolio runs could not be deleted.", failed)


def _write_atomic(path: Path, payload: str) -> None:
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        tmp.write(payload)
        tmp_name = tmp.name
    try:
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, path)
    except OSError:
        # Pruning ignores temporary files, so do not leave one behind.
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def _read_latest(latest_path: Path) -> tuple[dict[str, Any], datetime, datetime] | None:
    """Return the latest record, when it was saved, and when its result last came up."""
    try:
        record = json.loads(latest_path.read_text(encoding="utf-8"))
        saved_at = datetime.fromisoformat(record["timestamp"])
        return record, saved_at, datetime.fromisoformat(record.get("last_seen", record["timestamp"]))
    except (OSError, KeyError, TypeError, ValueError):
        return None


def _without_times(record: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in record.items() if key not in ("timestamp", "last_seen")}


def save_run(
    selected: pd.DataFrame,
    header: dict[str, Any],
    history_dir: Path,
    max_runs: int = HISTORY_MAX_RUNS,
) -> Path:
    """Save the current run to <history_dir>/YYYY-MM-DD_HH-MM-SS-ffffff_<universe>.json.

    A run that differs from latest_<universe>.json only in its timestamp is not
    saved again; latest_<universe>.json only notes its time as last_seen. Either
    way, only the newest *max_runs* archived runs are kept.

    Returns the path of the run written or, when nothing was, of the archive
    with the latest run's timestamp. May raise on serialization or disk errors; caller should wrap in try/except.
    A slower save with an older timestamp does not replace latest_<universe>.json.
    """
    history_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    ts = header["timestamp"]
    universe = header["universe"]
    with _save_lock(history_dir, universe):
        path = _write_run(selected, header, history_dir, ts, universe)
    _prune_archives(history_dir, max_runs)
    return path


def _write_run(
    selected: pd.DataFrame,
    header: dict[str, Any],
    history_dir: Path,
    ts: datetime,
    universe: str,
) -> Path:
    record: dict[str, Any] = {
        "timestamp": ts.isoformat(),
        "universe": header["universe"],
        "risk_level": header["risk_level"],
        "horizon": header["horizon"],
        "volume_priority": header["volume_priority"],
        "fee_priority": header["fee_priority"],
        "n": header["n"],
    }
    for key in (
        "fund_scope",
        "investor_type",
        "founder",
        "momentum_priority",
        "max_per_type",
        "max_per_sector",
        "data_snapshot",
        "selection_mode",
        "llm_provider",
        "llm_model",
    ):
        if key in header:
            record[key] = header[key]
    has_reasons = "llm_reason" in selected.columns
    record["picks"] = [
        {
            "fon_kodu": str(r["fon_kodu"]),
            "fon_adi": str(r["fon_adi"]),
            "score": float(r["score"]),
            "weight_pct": int(r["display_weight_pct"]),
            "risk": int(r["risk"]) if pd.notna(r["risk"]) else None,
            "strategy": str(r.get("strategy", "")),
            "sector": str(r.get("sector", "")),
            **({"reason": str(r["llm_reason"])} if has_reasons else {}),
        }
        for _, r in selected.iterrows()
    ]
    payload = json.dumps(record, ensure_ascii=False, indent=2)
    latest_path = history_dir / f"latest_{universe}.json"
    latest = _read_latest(latest_path)
    if latest is not None:
        latest_record, saved_at, last_seen = latest
        latest_archive = history_dir / f"{saved_at.strftime(_ARCHIVE_STEM_FORMAT)}_{universe}.json"
        # Compare as JSON, the form the saved record has. The archive may have
        # been pruned while latest_<universe>.json stayed; then save again.
        if (
            _without_times(json.loads(payload)) == _without_times(latest_record)
            and latest_archive.exists()
        ):
            if ts > last_seen:
                # Keeps a slower, older run that finishes later from replacing this one.
                seen = {**latest_record, "last_seen": ts.isoformat()}
                with contextlib.suppress(OSError):
                    _write_atomic(latest_path, json.dumps(seen, ensure_ascii=False, indent=2))
            return latest_archive

    path = _archive_path(history_dir, ts, universe)
    _write_atomic(path, payload)

    if latest is None or latest[2] <= ts:
        try:
            _write_atomic(latest_path, payload)
        except OSError:
            pass

    return path


def load_last_run(universe: str, history_dir: Path) -> dict[str, Any] | None:
    """Return the most recent saved run record for *universe*, or None."""
    if not history_dir.exists():
        return None

    latest_path = history_dir / f"latest_{universe}.json"
    if latest_path.exists():
        try:
            return json.loads(latest_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass

    # Fallback to globbing
    candidates = [p for p in history_dir.glob(f"*_{universe}.json") if not p.name.startswith("latest_")]
    candidates.sort(reverse=True)
    if not candidates:
        return None
    try:
        return json.loads(candidates[0].read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
