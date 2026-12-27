import json
import os
import sys
from collections.abc import Callable, Iterable
from typing import Any

from fundexpert.config import DEFAULT_SCORING_CONFIG, LAST_RUN_FILE
from fundexpert.founders import founder_choices

UNIVERSE_CHOICES = ["tefas", "befas", "both"]
PRIORITY_CHOICES = ["low", "medium", "high"]
HORIZON_CHOICES = ["short", "medium", "long"]
ALL_FOUNDERS = "__all__"


def risk_choice_title(level: str) -> str:
    limit = DEFAULT_SCORING_CONFIG.risk_level_max_srri[level]
    return f"{level} (en fazla risk {limit})" if limit else f"{level} (sınır yok)"


def load_last_run_state() -> dict[str, Any]:
    if not LAST_RUN_FILE.exists():
        return {}
    try:
        return json.loads(LAST_RUN_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def save_last_run_state(answers: dict[str, Any]) -> None:
    import tempfile
    try:
        LAST_RUN_FILE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=LAST_RUN_FILE.parent, delete=False) as tmp:
            tmp.write(json.dumps(answers, ensure_ascii=False))
            tmp_name = tmp.name
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, LAST_RUN_FILE)
    except OSError:
        pass  # quality-of-life only — never fail the run on cache write errors


def prompt_user(
    last: dict[str, Any],
    founders_for: Callable[[str], Iterable[str]] = founder_choices,
) -> dict[str, Any] | None:
    """Run interactive prompts. Returns None if the user cancelled (Ctrl+C / Esc).

    ``founders_for`` supplies the founders offered for a universe. The CLI
    passes the founders present in the active data, so a founder with no
    current fund is never offered.
    """
    import questionary

    universe = questionary.select(
        "Fon evreni:", choices=UNIVERSE_CHOICES,
        default=last.get("universe", "tefas"),
    ).ask()
    if universe is None:
        return None

    selected_universes = ["tefas", "befas"] if universe == "both" else [universe]
    last_founders = last.get("founders", {})
    if not isinstance(last_founders, dict):
        last_founders = {}
    founders: dict[str, str | None] = {}
    for selected_universe in selected_universes:
        universe_founders = tuple(founders_for(selected_universe))
        last_founder = last_founders.get(selected_universe)
        founder = questionary.select(
            f"Kurucu ({selected_universe.upper()}):",
            choices=[
                questionary.Choice("Tümü", value=ALL_FOUNDERS),
                *[
                    questionary.Choice(name, value=name)
                    for name in universe_founders
                ],
            ],
            default=(
                last_founder
                if last_founder in universe_founders
                else ALL_FOUNDERS
            ),
        ).ask()
        if founder is None:
            return None
        founders[selected_universe] = None if founder == ALL_FOUNDERS else founder

    risk_level = questionary.select(
        "Risk seviyesi (seçilebilecek en yüksek fon riski, 1-7):",
        choices=[
            questionary.Choice(risk_choice_title(level), value=level)
            for level in PRIORITY_CHOICES
        ],
        default=last.get("risk_level", "medium"),
    ).ask()
    if risk_level is None:
        return None

    horizon = questionary.select(
        "Yatırım vadesi:",
        choices=HORIZON_CHOICES, default=last.get("horizon", "medium"),
    ).ask()
    if horizon is None:
        return None

    volume_priority = questionary.select(
        "Hacim değişimi önceliği:",
        choices=PRIORITY_CHOICES, default=last.get("volume_priority", "medium"),
    ).ask()
    if volume_priority is None:
        return None

    fee_priority = questionary.select(
        "Yönetim ücreti önceliği:",
        choices=PRIORITY_CHOICES, default=last.get("fee_priority", "medium"),
    ).ask()
    if fee_priority is None:
        return None

    momentum_priority = questionary.select(
        "Fon akışı (momentum) önceliği:",
        choices=PRIORITY_CHOICES, default=last.get("momentum_priority", "medium"),
    ).ask()
    if momentum_priority is None:
        return None

    n_raw = questionary.text(
        "Kaç fon istiyorsun (1-20)?",
        default=str(last.get("n", 5)),
        validate=lambda v: v.isdigit() and 1 <= int(v) <= 20,
    ).ask()
    if n_raw is None:
        return None

    return {
        "universe": universe,
        "founders": founders,
        "risk_level": risk_level,
        "horizon": horizon,
        "volume_priority": volume_priority,
        "fee_priority": fee_priority,
        "momentum_priority": momentum_priority,
        "n": int(n_raw),
    }


def ensure_utf8_stdio() -> None:
    """Force UTF-8 on stdout/stderr so Turkish characters render on any terminal."""
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
