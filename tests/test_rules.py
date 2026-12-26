"""The user's selection rules on top of the packaged defaults."""

import json
import os
import tomllib
from pathlib import Path

import pandas as pd
import pytest

from fundexpert.select.strategy import bucket_from_names
from fundexpert.utils import rules as rules_module


@pytest.fixture
def user_file():
    path = rules_module.SELECTION_RULES_FILE
    path.parent.mkdir(parents=True)
    return path


@pytest.fixture
def default_file(monkeypatch, tmp_path):
    """Small defaults a test can change, as an update of the package would."""
    path = tmp_path / "default_rules.json"

    def write(**rules):
        path.write_text(json.dumps(rules, ensure_ascii=False), encoding="utf-8")

    write(
        bucket_rules=[["ALTIN", "precious_metals"], ["KATILIM", "participation"]],
        sector_rules=[["ENERJİ", "energy"]],
        exclusion_rules=["OKS"],
        cleanup_rules={"A": "B"},
    )
    monkeypatch.setattr(rules_module, "DEFAULT_RULES_FILE", path)
    rules_module.clear_rules_cache()
    return write


def _saved(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_defaults_are_declared_as_package_data():
    """Setuptools leaves rules.json out of a wheel unless it is declared."""
    root = Path(__file__).resolve().parent.parent
    config = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))

    assert "rules.json" in config["tool"]["setuptools"]["package-data"]["fundexpert"]


def test_only_edited_lists_are_saved_and_the_others_follow_new_defaults(
    default_file, user_file
):
    rules = rules_module.get_editable_rules()
    rules["bucket_rules"].reverse()

    rules_module.save_editable_rules(rules)

    edited = [["KATILIM", "participation"], ["ALTIN", "precious_metals"]]
    assert _saved(user_file) == {"bucket_rules": edited}

    default_file(
        bucket_rules=[["YENİ", "new"]],
        sector_rules=[["UZAY", "space"]],
        exclusion_rules=["OKS", "KAPALI"],
        cleanup_rules={"C": "D"},
    )
    rules_module.clear_rules_cache()

    assert rules_module.get_editable_rules() == {
        "bucket_rules": edited,
        "sector_rules": [["UZAY", "space"]],
        "exclusion_rules": ["OKS", "KAPALI"],
    }
    assert rules_module.get_sector_rules() == (("UZAY", "space"),)
    assert rules_module.get_cleanup_rules() == {"C": "D"}


def test_a_saved_list_replaces_the_default_order(user_file):
    names = pd.Series(["X PORTFÖY ALTIN KATILIM FONU"])
    assert bucket_from_names(names).tolist() == ["precious_metals"]
    rules = rules_module.get_editable_rules()
    rules["bucket_rules"].insert(0, ["KATILIM FONU", "participation"])

    rules_module.save_editable_rules(rules)

    assert bucket_from_names(names).tolist() == ["participation"]


def test_a_list_emptied_by_the_user_stays_empty(user_file):
    rules_module.save_editable_rules(
        {**rules_module.get_editable_rules(), "exclusion_rules": []}
    )

    assert _saved(user_file) == {"exclusion_rules": []}
    assert rules_module.get_exclusion_rules() == ()


def test_saving_the_defaults_again_removes_the_user_file(user_file):
    defaults = rules_module.get_editable_rules()
    rules_module.save_editable_rules({**defaults, "exclusion_rules": ["KAPALI"]})
    assert user_file.exists()

    rules_module.save_editable_rules(defaults)

    assert not user_file.exists()
    assert rules_module.get_exclusion_rules() == ("OKS",)


def test_reset_restores_the_defaults_and_clears_the_caches(user_file):
    before = rules_module.get_bucket_rules()
    rules_module.save_editable_rules(
        {**rules_module.get_editable_rules(), "bucket_rules": [["UZAY", "space"]]}
    )
    assert rules_module.get_bucket_rules() == (("UZAY", "space"),)

    rules_module.reset_editable_rules()

    assert not user_file.exists()
    assert rules_module.get_bucket_rules() == before
    # Nothing left to discard is not an error.
    rules_module.reset_editable_rules()


def test_cleanup_rules_in_the_user_file_are_ignored_and_dropped(user_file):
    """A copy of an old rules.json is a valid user file."""
    copied = _saved(rules_module.DEFAULT_RULES_FILE)
    cleanup = copied["cleanup_rules"]
    copied["cleanup_rules"] = {"X": "Y"}
    copied["exclusion_rules"] = ["KAPALI"]
    user_file.write_text(json.dumps(copied, ensure_ascii=False), encoding="utf-8")

    assert rules_module.get_cleanup_rules() == cleanup
    assert rules_module.get_exclusion_rules() == ("KAPALI",)

    rules_module.save_editable_rules(rules_module.get_editable_rules())

    assert _saved(user_file) == {"exclusion_rules": ["KAPALI"]}


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        ("", "not valid UTF-8 JSON"),
        ('{"exclusion_rules": ["OKS"', "not valid UTF-8 JSON"),
        ("[]", "not a JSON object"),
        ('{"bucket_rule": []}', "unknown keys"),
        ('{"bucket_rules": null}', "bucket_rules must be a list"),
        ('{"exclusion_rules": "OKS"}', "exclusion_rules must be a list"),
        ('{"bucket_rules": [["ALTIN"]]}', "pairs"),
        ('{"bucket_rules": ["AB"]}', "pairs"),
        ('{"bucket_rules": [["ALTIN", 1]]}', "categories"),
        ('{"sector_rules": [["ALTIN", "Precious Metals"]]}', "categories"),
        # A blank keyword would match, or exclude, every fund.
        ('{"bucket_rules": [[" ", "equity"]]}', "keywords of 1 to"),
        ('{"exclusion_rules": [""]}', "keywords of 1 to"),
        ('{"exclusion_rules": [1]}', "keywords of 1 to"),
        ('{"exclusion_rules": ["KATILIM", "katılım"]}', "duplicate"),
    ],
)
def test_a_damaged_user_file_is_never_replaced_by_the_defaults(
    user_file, content, reason
):
    defaults = _saved(rules_module.DEFAULT_RULES_FILE)
    user_file.write_text(content, encoding="utf-8")

    with pytest.raises(rules_module.UserRulesInvalidError, match=reason):
        rules_module.reload_rules()
    with pytest.raises(rules_module.UserRulesInvalidError):
        rules_module.get_bucket_rules()
    with pytest.raises(rules_module.UserRulesInvalidError):
        rules_module.save_editable_rules(defaults)
    assert user_file.read_text(encoding="utf-8") == content

    rules_module.reset_editable_rules()

    assert rules_module.get_exclusion_rules() == tuple(defaults["exclusion_rules"])


def test_a_byte_order_mark_from_a_windows_editor_is_accepted(user_file):
    user_file.write_text('{"exclusion_rules": ["KAPALI"]}', encoding="utf-8-sig")

    assert rules_module.get_exclusion_rules() == ("KAPALI",)


def test_a_user_file_in_another_encoding_is_reported(user_file):
    user_file.write_bytes('{"exclusion_rules": ["KATILIM ŞİRKETİ"]}'.encode("cp1254"))

    with pytest.raises(rules_module.UserRulesInvalidError, match="UTF-8"):
        rules_module.reload_rules()


def test_an_unreadable_user_file_is_not_called_damaged(user_file):
    user_file.mkdir()

    with pytest.raises(rules_module.RulesError) as error:
        rules_module.reload_rules()

    assert not isinstance(error.value, rules_module.UserRulesInvalidError)


def test_defaults_that_are_not_an_object_are_reported(monkeypatch, tmp_path):
    path = tmp_path / "rules.json"
    path.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(rules_module, "DEFAULT_RULES_FILE", path)

    with pytest.raises(rules_module.RulesError, match="default selection rules"):
        rules_module.reload_rules()


def test_reload_picks_up_what_another_process_saved(user_file):
    assert rules_module.get_exclusion_rules() == ("OKS",)
    user_file.write_text('{"exclusion_rules": ["KAPALI"]}', encoding="utf-8")

    rules_module.reload_rules()

    assert rules_module.get_exclusion_rules() == ("KAPALI",)


def test_a_failed_save_keeps_the_previous_file(user_file, monkeypatch):
    rules = rules_module.get_editable_rules()
    rules_module.save_editable_rules({**rules, "exclusion_rules": ["KAPALI"]})
    before = user_file.read_bytes()

    def refuse(*_args):
        raise PermissionError("in use")

    monkeypatch.setattr(os, "replace", refuse)
    with pytest.raises(PermissionError):
        rules_module.save_editable_rules({**rules, "exclusion_rules": ["OKS", "X"]})

    assert user_file.read_bytes() == before
    assert list(user_file.parent.iterdir()) == [user_file]
