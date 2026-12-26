"""Selection rules: read-only packaged defaults plus the user's own edits.

``fundexpert/rules.json`` ships with the package and is never written at run
time. ``SELECTION_RULES_FILE`` in the user's state directory holds only the
editable lists that differ from the defaults, and each saved list replaces the
default list as a whole because the first matching rule wins.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any

from fundexpert.config import SELECTION_RULES_FILE
from fundexpert.utils.text import turkish_lower, turkish_upper

DEFAULT_RULES_FILE = Path(__file__).resolve().parent.parent / "rules.json"
EDITABLE_RULE_KEYS = ("bucket_rules", "sector_rules", "exclusion_rules")

# Limits for user-edited rules, shared with the API request model.
MAX_CLASSIFICATION_RULES = 200
MAX_EXCLUSION_RULES = 100
MAX_KEYWORD_LENGTH = 120
MAX_CATEGORY_LENGTH = 40
CATEGORY_PATTERN = r"^[a-z][a-z0-9_]*$"

# Serializes reads and writes inside this process: Windows refuses to replace a
# file another thread has open.
_rules_file_lock = threading.Lock()


class RulesError(RuntimeError):
    """The selection rules cannot be read."""


class UserRulesInvalidError(RulesError):
    """The user's rules file is damaged; fixing or resetting it recovers."""


def _read_default_rules() -> dict[str, Any]:
    try:
        rules = json.loads(DEFAULT_RULES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RulesError("The default selection rules cannot be read.") from exc
    if not isinstance(rules, dict):
        raise RulesError("The default selection rules are not a JSON object.")
    return rules


def _validated_keyword(key: str, value: Any) -> str:
    keyword = value.strip() if isinstance(value, str) else ""
    if not keyword or len(keyword) > MAX_KEYWORD_LENGTH:
        raise UserRulesInvalidError(
            f"{key} needs keywords of 1 to {MAX_KEYWORD_LENGTH} characters."
        )
    return keyword


def _validated_rule(key: str, rule: Any) -> list[str]:
    if not isinstance(rule, list) or len(rule) != 2:
        raise UserRulesInvalidError(f"{key} needs [keyword, category] pairs.")
    keyword, category = rule
    if (
        not isinstance(category, str)
        or len(category) > MAX_CATEGORY_LENGTH
        or re.fullmatch(CATEGORY_PATTERN, category) is None
    ):
        raise UserRulesInvalidError(
            f"{key} needs lower-case categories separated by underscores."
        )
    return [_validated_keyword(key, keyword), category]


def _validated_list(key: str, value: Any) -> list[Any]:
    """Return one saved list, held to the same rules the API applies on save."""
    limit = MAX_EXCLUSION_RULES if key == "exclusion_rules" else MAX_CLASSIFICATION_RULES
    if not isinstance(value, list) or len(value) > limit:
        raise UserRulesInvalidError(f"{key} must be a list of at most {limit} rules.")
    if key == "exclusion_rules":
        rules: list[Any] = [_validated_keyword(key, item) for item in value]
        keywords = rules
    else:
        rules = [_validated_rule(key, item) for item in value]
        keywords = [keyword for keyword, _ in rules]
    if len({turkish_lower(keyword) for keyword in keywords}) != len(keywords):
        raise UserRulesInvalidError(f"{key} contains duplicate keywords.")
    return rules


def _read_user_rules() -> dict[str, Any]:
    """Return the lists the user edited; empty when nothing was saved."""
    try:
        # utf-8-sig: some Windows editors add a byte order mark to a hand edit.
        saved = json.loads(SELECTION_RULES_FILE.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise RulesError("The saved selection rules cannot be read.") from exc
    except ValueError as exc:
        raise UserRulesInvalidError("The file is not valid UTF-8 JSON.") from exc
    if not isinstance(saved, dict):
        raise UserRulesInvalidError("The file is not a JSON object.")
    # A copy of an old rules.json carries cleanup_rules. They always come from
    # the package, so they are ignored; any other unknown key is likely a typo.
    if set(saved) - {*EDITABLE_RULE_KEYS, "cleanup_rules"}:
        raise UserRulesInvalidError("The file contains unknown keys.")
    return {
        key: _validated_list(key, saved[key]) for key in EDITABLE_RULE_KEYS if key in saved
    }


def _read_rules_json() -> dict[str, Any]:
    """Return the active rules: the defaults with the user's lists on top."""
    with _rules_file_lock:
        return {**_read_default_rules(), **_read_user_rules()}


@lru_cache(maxsize=1)
def _load_rules_json() -> dict[str, Any]:
    return _read_rules_json()


def clear_rules_cache() -> None:
    """Make subsequent rule reads observe the latest on-disk configuration."""
    _load_rules_json.cache_clear()
    get_bucket_rules.cache_clear()
    get_sector_rules.cache_clear()
    get_exclusion_rules.cache_clear()
    get_cleanup_rules.cache_clear()


def reload_rules() -> None:
    """Load the rules from disk again, raising RulesError when they are unusable.

    Called before a run, so it uses what another process saved and a damaged
    file is reported instead of being hidden by the cache.
    """
    clear_rules_cache()
    _load_rules_json()


def get_editable_rules() -> dict[str, Any]:
    """Return the selection rules exposed by the web UI, fresh from disk."""
    rules = _read_rules_json()
    return {key: rules.get(key, []) for key in EDITABLE_RULE_KEYS}


def save_editable_rules(rules: dict[str, Any]) -> None:
    """Atomically save the lists that differ from the defaults.

    Raises UserRulesInvalidError instead of replacing a damaged file, which only
    ``reset_editable_rules`` may discard.
    """
    with _rules_file_lock:
        defaults = _read_default_rules()
        _read_user_rules()
        edited = {
            key: rules[key]
            for key in EDITABLE_RULE_KEYS
            if rules[key] != defaults.get(key, [])
        }
        if edited:
            _write_user_rules(edited)
        else:
            SELECTION_RULES_FILE.unlink(missing_ok=True)
    clear_rules_cache()


def reset_editable_rules() -> None:
    """Discard the user's edits, damaged or not, and go back to the defaults."""
    with _rules_file_lock:
        # Keep the edits when there are no usable defaults to go back to.
        _read_default_rules()
        SELECTION_RULES_FILE.unlink(missing_ok=True)
    clear_rules_cache()


def _write_user_rules(edited: dict[str, Any]) -> None:
    SELECTION_RULES_FILE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=SELECTION_RULES_FILE.parent,
            delete=False,
            newline="\n",
        ) as temporary:
            temporary_path = Path(temporary.name)
            json.dump(edited, temporary, ensure_ascii=False, indent=2)
            temporary.write("\n")
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_path, SELECTION_RULES_FILE)
    except Exception:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise


def _classification_rules(key: str) -> tuple[tuple[str, str], ...]:
    """Return ``(keyword, category)`` pairs with Turkish-uppercased keywords.

    Fund names are Turkish-uppercased before matching, so the keyword must be
    too: a plain case-insensitive comparison does not fold i/İ or ı/I.
    """
    rules = _load_rules_json()
    return tuple(
        (turkish_upper(keyword), category) for keyword, category in rules.get(key, [])
    )


@lru_cache(maxsize=1)
def get_bucket_rules() -> tuple[tuple[str, str], ...]:
    return _classification_rules("bucket_rules")

@lru_cache(maxsize=1)
def get_sector_rules() -> tuple[tuple[str, str], ...]:
    return _classification_rules("sector_rules")

@lru_cache(maxsize=1)
def get_exclusion_rules() -> tuple[str, ...]:
    rules = _load_rules_json()
    return tuple(rules.get("exclusion_rules", []))

@lru_cache(maxsize=1)
def get_cleanup_rules() -> dict[str, str]:
    rules = _load_rules_json()
    return rules.get("cleanup_rules", {})
