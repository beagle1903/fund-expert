"""Top-level CLI: prompts → run_pipeline → render."""

import argparse
import os
import sys
from datetime import datetime
from typing import Any

from fundexpert.config import (
    DATA_ROOT,
    DEFAULT_NEWS_CONFIG,
    HISTORY_DIR,
    LEGACY_FUND_SCOPE,
    SELECTION_RULES_FILE,
    LLMConfig,
)
from fundexpert.data.loader import load_candidates_for_universe
from fundexpert.data.refresh import DataRefreshError, refresh_universe
from fundexpert.eligibility import filter_by_investor_type
from fundexpert.founders import available_founders
from fundexpert.fund_scope import filter_by_fund_scope
from fundexpert.history.store import load_last_run, save_run
from fundexpert.llm.client import LLMError, api_key_from_env, provider_spec
from fundexpert.pipeline import run_pipeline, PipelineConfig
from fundexpert.render.diff import render_diff
from fundexpert.render.table import render_portfolio
from fundexpert.select.pick import SelectionWarning, WarningCode
from fundexpert.ui import ensure_utf8_stdio, load_last_run_state, prompt_user, save_last_run_state
from fundexpert.utils.rules import RulesError, UserRulesInvalidError, reload_rules

_WARNING_TEXT: dict[WarningCode, str] = {
    "empty_pool": "Aday havuzu boş{pool_limit} — portföy oluşturulamadı.",
    "partial_portfolio": (
        "İstenen {requested} fon yerine {picked} fon seçildi — "
        "fon sayısını {risk_limit}aday havuzu veya strateji/sektör limitleri sınırladı."
    ),
}


def _warning_text(warning: SelectionWarning, header: dict[str, Any]) -> str:
    # Name the risk limit only when it removed funds; otherwise it is not a cause.
    max_risk = header["max_risk"] if header.get("excluded_risk") else None
    return _WARNING_TEXT[warning.code].format(
        picked=warning.picked,
        requested=warning.requested,
        pool_limit=f" (en fazla risk {max_risk})" if max_risk else "",
        risk_limit=f"risk sınırı (en fazla {max_risk}), " if max_risk else "",
    )


class _CliDataError(RuntimeError):
    """A data problem already worded for the user; ends the run with exit code 2."""


def _cap_value(value: str) -> int:
    parsed = int(value)
    if not 1 <= parsed <= 20:
        raise argparse.ArgumentTypeError("cap must be between 1 and 20")
    return parsed


def main() -> int:
    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(prog="fundexpert")
    parser.add_argument(
        "--news", action="store_true",
        help="Tavily ile olumsuz haber taraması (gerekli: TAVILY_API_KEY env var)",
    )
    parser.add_argument(
        "--diversification",
        choices=("strict", "balanced", "relaxed"),
        default="balanced",
        help="Çeşitlendirme: strict, balanced veya relaxed",
    )
    parser.add_argument(
        "--max-per-type", type=_cap_value, default=None,
        help="Seçilen modu geçersiz kılan strateji başına maksimum fon sayısı",
    )
    parser.add_argument(
        "--max-per-sector", type=_cap_value, default=None,
        help="Seçilen modu geçersiz kılan sektör başına maksimum fon sayısı",
    )
    parser.add_argument(
        "--qualified-investor", action="store_true",
        help="Nitelikli yatırımcıya özel Serbest fonları da değerlendir",
    )
    parser.add_argument(
        "--diff-last", action="store_true",
        help="Önceki run ile portföy karşılaştırması göster",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Portföyden önce güncel TEFAS/BEFAS CSV paketini indir",
    )
    parser.add_argument(
        "--force-refresh",
        action="store_true",
        help="Bugün indirilmiş veri olsa da yeniden indir",
    )
    parser.add_argument(
        "--llm",
        choices=("openrouter", "ollama"),
        default=None,
        help=(
            "Fonları ve ağırlıkları LLM seçsin (OpenRouter: OPENROUTER_API_KEY, "
            "Ollama Cloud: OLLAMA_API_KEY env var)"
        ),
    )
    parser.add_argument(
        "--llm-model",
        default=None,
        help="--llm ile kullanılacak model (varsayılan: sağlayıcının varsayılanı)",
    )
    args = parser.parse_args()
    if args.llm_model and not args.llm:
        parser.error("--llm-model yalnızca --llm ile kullanılabilir")

    llm_api_key = None
    if args.llm:
        llm_api_key = api_key_from_env(args.llm)
        if llm_api_key is None:
            spec = provider_spec(args.llm)
            print(
                f"LLM seçimi için {spec.api_key_env} ortam değişkeni gerekli ({spec.label}).",
                file=sys.stderr,
            )
            return 2

    try:
        reload_rules()
    except UserRulesInvalidError as exc:
        print(
            f"Kayıtlı seçim kuralları bozuk ({SELECTION_RULES_FILE}): {exc} "
            "Dosyayı düzeltin veya varsayılan kurallara dönmek için silin.",
            file=sys.stderr,
        )
        return 2
    except RulesError as exc:
        print(f"Seçim kuralları okunamadı: {exc}", file=sys.stderr)
        return 2

    investor_type = "qualified" if args.qualified_investor else "retail"
    now = datetime.now()
    candidates_by_universe: dict[str, Any] = {}

    def prepare(universe: str) -> Any:
        """Refresh (when asked) and load one universe once; reuse it afterwards."""
        if universe in candidates_by_universe:
            return candidates_by_universe[universe]
        if args.refresh or args.force_refresh:
            try:
                refresh = refresh_universe(
                    universe,
                    DATA_ROOT,
                    force=args.force_refresh,
                    now=now,
                )
            except DataRefreshError as exc:
                raise _CliDataError(
                    f"Veri yenileme başarısız ({universe.upper()}): {exc}"
                ) from exc
            state = "yenilendi" if refresh.refreshed else "zaten güncel"
            print(
                f"Veri ({universe.upper()}): {state} "
                f"[{refresh.manifest.bundle_id}]",
                file=sys.stderr,
            )
        try:
            candidates = load_candidates_for_universe(universe, DATA_ROOT)
        except (OSError, UnicodeError, ValueError, KeyError) as exc:
            hint = "" if args.refresh or args.force_refresh else " --refresh ile güncel veriyi indirmeyi deneyin."
            raise _CliDataError(
                f"Veri yüklenemedi ({universe.upper()}): {exc}{hint}"
            ) from exc
        candidates_by_universe[universe] = candidates
        return candidates

    def founders_in_data(universe: str) -> list[str]:
        """Founders with at least one fund the CLI's scope and investor type allow."""
        scoped = filter_by_fund_scope(
            prepare(universe), LEGACY_FUND_SCOPE[universe], universe
        )
        scoped, _ = filter_by_investor_type(scoped, investor_type)
        return [str(founder["name"]) for founder in available_founders(scoped)]

    last = load_last_run_state()
    try:
        answers = prompt_user(last, founders_for=founders_in_data)
    except KeyboardInterrupt:
        answers = None
    except _CliDataError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if answers is None:
        print("İptal edildi.", file=sys.stderr)
        return 130
    save_last_run_state(answers)

    news_api_key = os.environ.get(DEFAULT_NEWS_CONFIG.api_key_env) if args.news else None

    universes_to_run = (
        ["tefas", "befas"] if answers["universe"] == "both" else [answers["universe"]]
    )

    # Refresh and load every universe before the first portfolio is printed.
    try:
        for universe in universes_to_run:
            prepare(universe)
    except _CliDataError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    for u in universes_to_run:
        candidates = candidates_by_universe[u]
        config = PipelineConfig(
            universe=u,
            risk_level=answers["risk_level"],
            horizon=answers["horizon"],
            volume_priority=answers["volume_priority"],
            fee_priority=answers["fee_priority"],
            momentum_priority=answers["momentum_priority"],
            n=answers["n"],
            diversification_mode=args.diversification,
            max_per_type=args.max_per_type,
            max_per_sector=args.max_per_sector,
            founder=answers.get("founders", {}).get(u),
            investor_type=investor_type,
            now=now,
            news_enabled=args.news,
            news_api_key=news_api_key,
            selection_mode="llm" if args.llm else "quant",
            llm_config=LLMConfig(provider=args.llm or "openrouter", model=args.llm_model),
            llm_api_key=llm_api_key,
        )
        try:
            result = run_pipeline(
                candidates=candidates,
                config=config,
            )
        except LLMError as exc:
            print(f"LLM seçimi başarısız ({u}): {exc}", file=sys.stderr)
            return 2
        warning = result.header.get("warning")
        if warning is not None:
            print(f"Uyarı ({u}): {_warning_text(warning, result.header)}", file=sys.stderr)

        # Load previous run BEFORE saving current (so we retrieve the old one).
        previous_run = load_last_run(u, history_dir=HISTORY_DIR) if args.diff_last else None

        try:
            save_run(result.weighted, result.header, history_dir=HISTORY_DIR)
        except OSError as e:
            print(f"Uyarı: Tarihçe kaydedilemedi: {e}", file=sys.stderr)

        render_portfolio(
            result.weighted,
            result.header,
            news=result.hits_for_render or None,
            news_meta=result.news_meta,
            selection_meta=result.selection_meta,
        )

        if args.diff_last:
            if previous_run is None:
                print("(Karşılaştırma: daha önce kaydedilmiş run bulunamadı.)", file=sys.stderr)
            else:
                render_diff(result.weighted, previous_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
