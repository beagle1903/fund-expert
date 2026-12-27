from datetime import datetime

import pandas as pd
import pytest

from fundexpert.data.loader import load_universe
from fundexpert.data.merge import merge_universe
from fundexpert.eligibility import filter_by_investor_type, filter_by_max_risk
from fundexpert.pipeline import PipelineConfig, run_pipeline
from tests.live_data import requires_live_data


def _candidates() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "fon_kodu": ["AAA", "BBB", "CCC"],
            "fon_adi": ["A SERBEST FON", "B HİSSE SENEDİ FONU", "C FONU"],
            "umbrella_type": ["Serbest Şemsiye Fonu", "Hisse Senedi Şemsiye Fonu", None],
        }
    )


def test_retail_drops_serbest_umbrella_funds_and_counts_them():
    kept, removed = filter_by_investor_type(_candidates(), "retail")

    assert kept["fon_kodu"].tolist() == ["BBB", "CCC"]
    assert removed == 1


def test_serbest_match_is_turkish_case_insensitive():
    candidates = pd.DataFrame(
        {"fon_kodu": ["AAA"], "fon_adi": ["A FONU"], "umbrella_type": ["serbest şemsiye fonu"]}
    )

    kept, removed = filter_by_investor_type(candidates, "retail")

    assert kept.empty
    assert removed == 1


def test_categorical_umbrella_with_a_blank_falls_back_to_the_fund_name():
    # The loader reads the umbrella column as a category; blanks must not crash.
    candidates = pd.DataFrame(
        {
            "fon_kodu": ["AAA", "BBB", "CCC"],
            "fon_adi": ["A SERBEST (TL) FON", "B FONU", "C FONU"],
            "umbrella_type": pd.Categorical([None, None, "Serbest Şemsiye Fonu"]),
        }
    )

    kept, removed = filter_by_investor_type(candidates, "retail")

    assert kept["fon_kodu"].tolist() == ["BBB"]
    assert removed == 2


def test_qualified_keeps_every_fund():
    kept, removed = filter_by_investor_type(_candidates(), "qualified")

    assert kept["fon_kodu"].tolist() == ["AAA", "BBB", "CCC"]
    assert removed == 0


def test_unknown_investor_type_fails():
    with pytest.raises(ValueError, match="investor type"):
        filter_by_investor_type(_candidates(), "pro")


def _config(**overrides) -> PipelineConfig:
    values = {
        "universe": "tefas",
        "risk_level": "medium",
        "horizon": "medium",
        "volume_priority": "medium",
        "fee_priority": "medium",
        "momentum_priority": "medium",
        "n": 3,
        "now": datetime(2026, 11, 2),
    }
    values.update(overrides)
    return PipelineConfig(**values)


def _pipeline_candidates(fixtures_dir) -> pd.DataFrame:
    frames = load_universe(
        getiri_path=fixtures_dir / "getiri_small.csv",
        buyukluk_path=fixtures_dir / "buyukluk_small.csv",
        yonetim_path=fixtures_dir / "yonetim_small.csv",
    )
    candidates = merge_universe(frames, "tefas")
    candidates["umbrella_type"] = candidates["umbrella_type"].cat.add_categories(
        ["Serbest Şemsiye Fonu"]
    )
    candidates.loc[candidates["fon_kodu"] == "AAA", "umbrella_type"] = "Serbest Şemsiye Fonu"
    return candidates


def test_pipeline_defaults_to_retail_and_reports_the_removed_count(fixtures_dir):
    result = run_pipeline(_pipeline_candidates(fixtures_dir), _config(risk_level="high"))

    assert set(result.weighted["fon_kodu"]) == {"BBB", "CCC"}
    assert result.header["investor_type"] == "retail"
    assert result.header["excluded_qualified_only"] == 1
    assert result.header["candidate_total"] == 2


def test_pipeline_qualified_opt_in_may_pick_serbest_funds(fixtures_dir):
    result = run_pipeline(
        _pipeline_candidates(fixtures_dir), _config(investor_type="qualified")
    )

    assert "AAA" in set(result.weighted["fon_kodu"])
    assert result.header["investor_type"] == "qualified"
    assert result.header["excluded_qualified_only"] == 0


@requires_live_data
def test_default_real_tefas_run_holds_no_serbest_fund():
    from fundexpert.config import DATA_ROOT
    from fundexpert.data.loader import load_candidates_for_universe

    candidates = load_candidates_for_universe("tefas", DATA_ROOT)

    retail = run_pipeline(candidates, _config(n=8, fund_scope="open", validate_schemas=True))
    qualified = run_pipeline(
        candidates, _config(n=8, fund_scope="open", investor_type="qualified", validate_schemas=True)
    )

    assert not retail.weighted["umbrella_type"].astype(str).str.contains("Serbest").any()
    assert retail.header["excluded_qualified_only"] > 0
    assert qualified.header["excluded_qualified_only"] == 0


@pytest.mark.parametrize(
    ("max_risk", "kept", "removed"),
    [(3, ["A", "B"], 3), (5, ["A", "B", "C"], 2), (None, ["A", "B", "C", "D", "E"], 0)],
)
def test_filter_by_max_risk_keeps_the_limit_and_drops_unrated_funds(max_risk, kept, removed):
    candidates = pd.DataFrame(
        {"fon_kodu": list("ABCDE"), "risk": [1.0, 3.0, 4.0, 7.0, float("nan")]}
    )

    within, excluded = filter_by_max_risk(candidates, max_risk)

    assert within["fon_kodu"].tolist() == kept
    assert excluded == removed


@pytest.mark.parametrize(
    ("level", "max_risk", "codes", "excluded"),
    [("low", 3, {"CCC"}, 2), ("medium", 5, {"AAA", "CCC"}, 1), ("high", None, {"AAA", "BBB", "CCC"}, 0)],
)
def test_pipeline_never_picks_above_the_risk_level_limit(
    fixtures_dir, level, max_risk, codes, excluded
):
    # Fixture risk ratings: AAA 4, BBB 6, CCC 2.
    result = run_pipeline(
        _pipeline_candidates(fixtures_dir),
        _config(risk_level=level, investor_type="qualified"),
    )

    assert set(result.weighted["fon_kodu"]) == codes
    assert result.header["max_risk"] == max_risk
    assert result.header["excluded_risk"] == excluded
    assert result.header["candidate_kept"] == len(codes)


@requires_live_data
@pytest.mark.parametrize("universe", ["tefas", "befas"])
@pytest.mark.parametrize(("level", "max_risk"), [("low", 3), ("medium", 5)])
def test_real_run_stays_within_the_risk_limit(universe, level, max_risk):
    from fundexpert.config import DATA_ROOT
    from fundexpert.data.loader import load_candidates_for_universe

    candidates = load_candidates_for_universe(universe, DATA_ROOT)
    result = run_pipeline(
        candidates,
        _config(
            universe=universe,
            risk_level=level,
            horizon="long",
            n=20,
            # Few strategies hold low-risk funds, so strict caps push the picks to the limit.
            diversification_mode="strict",
            validate_schemas=True,
        ),
    )

    assert not result.weighted.empty
    assert (result.weighted["risk"] <= max_risk).all()
