import json
import os
import shutil
from datetime import datetime
from pathlib import Path

import pytest

from fundexpert.data import bundle as bundle_module
from fundexpert.data.loader import OPEN_CODES_FILENAME
from fundexpert.data.bundle import (
    BUNDLE_FILENAMES,
    BundleValidationError,
    load_bundle_frames,
    publish_bundle,
    resolve_active_bundle,
    validate_bundle,
)


def _copy_bundle(fixtures_dir: Path, destination: Path) -> Path:
    destination.mkdir(parents=True)
    source_names = {
        "getiri.csv": "getiri_small.csv",
        "buyukluk.csv": "buyukluk_small.csv",
        "yonetim ucreti.csv": "yonetim_small.csv",
    }
    for target_name, source_name in source_names.items():
        shutil.copy2(fixtures_dir / source_name, destination / target_name)
    return destination


def _replace(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def test_validate_bundle_builds_manifest(fixtures_dir, tmp_path):
    bundle_dir = _copy_bundle(fixtures_dir, tmp_path / "candidate")

    manifest = validate_bundle(bundle_dir, "tefas")

    assert manifest.universe == "tefas"
    assert manifest.source == "manual"
    assert manifest.row_count == 3
    assert manifest.exported_at == datetime(2026, 5, 2, 11, 2, 13)
    assert manifest.bundle_id.startswith("20260502T110213-")
    assert {item.filename for item in manifest.files} == set(BUNDLE_FILENAMES)
    assert all(len(item.sha256) == 64 for item in manifest.files)


def test_validate_bundle_rejects_missing_file(fixtures_dir, tmp_path):
    bundle_dir = _copy_bundle(fixtures_dir, tmp_path / "candidate")
    (bundle_dir / "buyukluk.csv").unlink()

    with pytest.raises(BundleValidationError, match="Required file is missing"):
        validate_bundle(bundle_dir, "tefas")


def test_validate_bundle_rejects_reported_count_mismatch(fixtures_dir, tmp_path):
    bundle_dir = _copy_bundle(fixtures_dir, tmp_path / "candidate")
    _replace(bundle_dir / "getiri.csv", "Toplam Kayıt Sayısı:,3", "Toplam Kayıt Sayısı:,4")

    with pytest.raises(BundleValidationError, match="reports 4 rows but contains 3"):
        validate_bundle(bundle_dir, "tefas")


def test_validate_bundle_rejects_code_set_mismatch(fixtures_dir, tmp_path):
    bundle_dir = _copy_bundle(fixtures_dir, tmp_path / "candidate")
    _replace(bundle_dir / "buyukluk.csv", "AAA,ALPHA", "ZZZ,ALPHA")

    with pytest.raises(BundleValidationError, match="fund-code set does not match"):
        validate_bundle(bundle_dir, "tefas")


def test_validate_bundle_rejects_duplicate_codes(fixtures_dir, tmp_path):
    bundle_dir = _copy_bundle(fixtures_dir, tmp_path / "candidate")
    _replace(bundle_dir / "getiri.csv", "BBB,BETA", "AAA,BETA")

    with pytest.raises(BundleValidationError, match="duplicate fund codes"):
        validate_bundle(bundle_dir, "tefas")


def test_validate_bundle_rejects_timestamp_skew(fixtures_dir, tmp_path):
    bundle_dir = _copy_bundle(fixtures_dir, tmp_path / "candidate")
    _replace(
        bundle_dir / "getiri.csv",
        "02.05.2026 11:01:58",
        "02.05.2026 10:01:58",
    )

    with pytest.raises(BundleValidationError, match="more than 30 minutes"):
        validate_bundle(bundle_dir, "tefas")


def test_validate_bundle_rejects_invalid_numeric_value(fixtures_dir, tmp_path):
    bundle_dir = _copy_bundle(fixtures_dir, tmp_path / "candidate")
    _replace(bundle_dir / "getiri.csv", '"4,50"', "not-a-number")

    with pytest.raises(BundleValidationError, match="invalid numeric values"):
        validate_bundle(bundle_dir, "tefas")


def test_resolve_active_bundle_supports_legacy_layout(fixtures_dir, tmp_path):
    _copy_bundle(fixtures_dir, tmp_path / "data" / "tefas")

    active = resolve_active_bundle("tefas", tmp_path / "data")

    assert active.path == tmp_path / "data" / "tefas"
    assert active.manifest.source == "legacy"
    assert active.manifest.imported_at is None


def test_publish_bundle_activates_immutable_version(fixtures_dir, tmp_path):
    staged = _copy_bundle(fixtures_dir, tmp_path / "candidate")
    imported_at = datetime(2026, 7, 26, 12, 30)

    manifest = publish_bundle(
        staged,
        "tefas",
        tmp_path / "data",
        source="browser",
        now=imported_at,
    )
    active = resolve_active_bundle("tefas", tmp_path / "data")

    pointer = json.loads(
        (tmp_path / "data" / "tefas" / "current.json").read_text(encoding="utf-8")
    )
    assert pointer["bundle_id"] == manifest.bundle_id
    assert active.path.name == manifest.bundle_id
    assert active.manifest.source == "browser"
    assert active.manifest.imported_at == imported_at
    assert staged.is_dir()


def test_failed_publication_keeps_current_pointer(fixtures_dir, tmp_path):
    valid = _copy_bundle(fixtures_dir, tmp_path / "valid")
    first = publish_bundle(valid, "tefas", tmp_path / "data")
    pointer_path = tmp_path / "data" / "tefas" / "current.json"
    pointer_before = pointer_path.read_bytes()

    invalid = _copy_bundle(fixtures_dir, tmp_path / "invalid")
    (invalid / "getiri.csv").unlink()
    with pytest.raises(BundleValidationError):
        publish_bundle(invalid, "tefas", tmp_path / "data")

    assert pointer_path.read_bytes() == pointer_before
    assert resolve_active_bundle("tefas", tmp_path / "data").manifest.bundle_id == first.bundle_id


def test_tampered_active_bundle_is_rejected(fixtures_dir, tmp_path):
    staged = _copy_bundle(fixtures_dir, tmp_path / "candidate")
    manifest = publish_bundle(staged, "tefas", tmp_path / "data")
    active_file = (
        tmp_path
        / "data"
        / "tefas"
        / "bundles"
        / manifest.bundle_id
        / "getiri.csv"
    )
    active_file.write_text(
        active_file.read_text(encoding="utf-8").replace("ALPHA", "ALTERED", 1),
        encoding="utf-8",
    )

    with pytest.raises(BundleValidationError, match="immutable ID"):
        resolve_active_bundle("tefas", tmp_path / "data")


def _write_open_codes(bundle_dir: Path, *codes: str, reported: int | None = None) -> None:
    rows = "".join(f"{code}\n" for code in codes)
    count = len(codes) if reported is None else reported
    (bundle_dir / OPEN_CODES_FILENAME).write_text(
        "Dışa Aktarım Tarihi:,02.05.2026 11:02:13\n"
        f"Toplam Kayıt Sayısı:,{count}\n\nFon Kodu\n{rows}",
        encoding="utf-8-sig",
    )


def test_open_codes_are_published_tracked_and_loaded(fixtures_dir, tmp_path):
    staged = _copy_bundle(fixtures_dir, tmp_path / "candidate")
    without_open_codes = validate_bundle(staged, "tefas")
    _write_open_codes(staged, "AAA", "BBB")

    published = publish_bundle(staged, "tefas", tmp_path / "data")
    active = resolve_active_bundle("tefas", tmp_path / "data")

    assert published.has_open_codes
    assert not without_open_codes.has_open_codes
    assert published.bundle_id != without_open_codes.bundle_id
    assert published.row_count == 3
    assert OPEN_CODES_FILENAME in {item.filename for item in active.manifest.files}
    assert load_bundle_frames(active).open_codes == frozenset({"AAA", "BBB"})


def test_bundle_without_open_codes_loads_none(fixtures_dir, tmp_path):
    staged = _copy_bundle(fixtures_dir, tmp_path / "candidate")
    publish_bundle(staged, "tefas", tmp_path / "data")

    active = resolve_active_bundle("tefas", tmp_path / "data")

    assert load_bundle_frames(active).open_codes is None


def test_active_bundle_rejects_tampered_open_codes(fixtures_dir, tmp_path):
    staged = _copy_bundle(fixtures_dir, tmp_path / "candidate")
    _write_open_codes(staged, "AAA", "BBB")
    published = publish_bundle(staged, "tefas", tmp_path / "data")

    bundle_dir = tmp_path / "data" / "tefas" / "bundles" / published.bundle_id
    _write_open_codes(bundle_dir, "AAA", "BBB", "CCC")

    with pytest.raises(BundleValidationError):
        resolve_active_bundle("tefas", tmp_path / "data")


@pytest.mark.parametrize(
    ("codes", "reported", "message"),
    [
        (("AAA", "ZZZ"), None, "lists codes missing"),
        ((), None, "lists no fund codes"),
        (("AAA", "AAA"), None, "duplicate fund codes"),
        (("AAA",), 2, "reports 2 rows but contains 1"),
    ],
)
def test_validate_bundle_rejects_invalid_open_codes(
    fixtures_dir, tmp_path, codes, reported, message
):
    bundle_dir = _copy_bundle(fixtures_dir, tmp_path / "candidate")
    _write_open_codes(bundle_dir, *codes, reported=reported)

    with pytest.raises(BundleValidationError, match=message):
        validate_bundle(bundle_dir, "tefas")


def _publish_first_then_stage_second(fixtures_dir: Path, tmp_path: Path) -> tuple[str, Path]:
    """Activate one bundle and return its ID plus a different staged candidate."""
    first = publish_bundle(
        _copy_bundle(fixtures_dir, tmp_path / "first"), "tefas", tmp_path / "data"
    )
    second = _copy_bundle(fixtures_dir, tmp_path / "second")
    _replace(second / "getiri.csv", "ALPHA", "ALTERED")
    return first.bundle_id, second


def _assert_publish_recovers(
    tmp_path: Path, monkeypatch, first_id: str, staged: Path, bundles_after_failure: set[str]
) -> None:
    """The first bundle stays active, nothing temporary is left, and a retry works."""
    universe_dir = tmp_path / "data" / "tefas"
    assert resolve_active_bundle("tefas", tmp_path / "data").fingerprint == first_id
    assert {path.name for path in (universe_dir / "bundles").iterdir()} == bundles_after_failure
    assert {path.name for path in universe_dir.iterdir()} == {"bundles", "current.json"}

    monkeypatch.undo()
    retried = publish_bundle(staged, "tefas", tmp_path / "data")

    assert retried.bundle_id != first_id
    assert resolve_active_bundle("tefas", tmp_path / "data").fingerprint == retried.bundle_id


def test_copy_failure_keeps_active_bundle(fixtures_dir, tmp_path, monkeypatch):
    first_id, staged = _publish_first_then_stage_second(fixtures_dir, tmp_path)
    real_copy = shutil.copy2

    def fail_on_second_file(source, target):
        if Path(source).name == "buyukluk.csv":
            raise OSError("disk full")
        return real_copy(source, target)

    monkeypatch.setattr(bundle_module.shutil, "copy2", fail_on_second_file)
    with pytest.raises(OSError, match="disk full"):
        publish_bundle(staged, "tefas", tmp_path / "data")

    _assert_publish_recovers(tmp_path, monkeypatch, first_id, staged, {first_id})


def test_source_changed_during_copy_keeps_active_bundle(fixtures_dir, tmp_path, monkeypatch):
    first_id, staged = _publish_first_then_stage_second(fixtures_dir, tmp_path)
    real_copy = shutil.copy2

    def copy_changed_content(source, target):
        real_copy(source, target)
        if Path(source).name == "getiri.csv":
            _replace(Path(target), "ALTERED", "CHANGED")

    monkeypatch.setattr(bundle_module.shutil, "copy2", copy_changed_content)
    with pytest.raises(BundleValidationError, match="changed while it was being published"):
        publish_bundle(staged, "tefas", tmp_path / "data")

    _assert_publish_recovers(tmp_path, monkeypatch, first_id, staged, {first_id})


@pytest.mark.parametrize("failing_step", ["directory", "pointer"])
def test_replace_failure_keeps_active_bundle(fixtures_dir, tmp_path, monkeypatch, failing_step):
    first_id, staged = _publish_first_then_stage_second(fixtures_dir, tmp_path)
    second_id = validate_bundle(staged, "tefas").bundle_id
    real_replace = os.replace

    def fail_on_step(source, target):
        step = "pointer" if Path(target).name == "current.json" else "directory"
        if step == failing_step:
            raise PermissionError(f"{step} is locked")
        return real_replace(source, target)

    monkeypatch.setattr(bundle_module.os, "replace", fail_on_step)
    with pytest.raises(PermissionError, match=f"{failing_step} is locked"):
        publish_bundle(staged, "tefas", tmp_path / "data")

    # A pointer failure leaves the complete new version on disk, just not active.
    published = {first_id} if failing_step == "directory" else {first_id, second_id}
    _assert_publish_recovers(tmp_path, monkeypatch, first_id, staged, published)
