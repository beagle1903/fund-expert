import json
import math

import pandas as pd
import pytest

from fundexpert.config import LLMConfig
from fundexpert.llm.client import LLMError
from fundexpert.llm.picker import (
    ANSWER_SCHEMA,
    build_shortlist,
    build_user_message,
    llm_pick,
    validate_answer,
)
from fundexpert.select.pick import cap_violations, pick_top


def _scored(count=8):
    codes = [f"F{i:02d}" for i in range(count)]
    strategies = ["equity", "equity", "equity", "debt", "debt", "money_market", "other", "other"]
    sectors = ["technology", "technology", "diversified", "diversified",
               "diversified", "diversified", "diversified", "diversified"]
    return pd.DataFrame({
        "fon_kodu": codes,
        "fon_adi": [f"FUND {code}" for code in codes],
        "strategy": (strategies * 3)[:count],
        "sector": (sectors * 3)[:count],
        "score": [1.0 - i * 0.05 for i in range(count)],
        "risk": [3.0] * count,
        "R": [10.0 + i for i in range(count)],
        "applied_management_fee_pct": [1.5] * count,
        "aum_last": [1e9] * count,
        "aum_change_pct": [2.0] * count,
        "return_contrib": [0.3] * count,
        "volume_contrib": [0.2] * count,
        "fee_contrib": [0.2] * count,
        "momentum_contrib": [0.1] * count,
        "risk_penalty": [0.05] * count,
        "news_penalty": [0.0] * count,
    })


def _quant(scored, n=4, max_per_type=2, max_per_sector=2):
    selected, _ = pick_top(scored, n=n, max_per_type=max_per_type, max_per_sector=max_per_sector)
    return selected


def _picks(*items):
    return {"picks": [
        {"fon_kodu": code, "weight_pct": weight, "reason": f"why {code}"}
        for code, weight in items
    ]}


def _fake_chat(*answers):
    calls = []
    queue = list(answers)

    def chat(config, api_key, messages, schema):
        calls.append([dict(message) for message in messages])
        assert schema is ANSWER_SCHEMA
        answer = queue.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer, json.dumps(answer)

    return chat, calls


def _run(scored, chat, n=4, **config):
    return llm_pick(
        scored,
        _quant(scored, n=n),
        max_per_type=2,
        max_per_sector=2,
        settings={"risk_level": "medium"},
        config=LLMConfig(**config),
        api_key="key",
        chat=chat,
    )


def test_valid_answer_becomes_weighted_portfolio_with_reasons():
    scored = _scored()
    # Quant picks F00, F01, F03, F04; the LLM swaps F04 for F05.
    chat, calls = _fake_chat(_picks(("F00", 40), ("F03", 20), ("F05", 30), ("F01", 10)))

    result = _run(scored, chat)

    weighted = result.weighted
    assert list(weighted["fon_kodu"]) == ["F00", "F05", "F03", "F01"]
    assert list(weighted["display_weight_pct"]) == [40, 30, 20, 10]
    assert weighted["llm_reason"].iloc[0] == "why F00"
    assert {"score", "strategy", "sector", "return_contrib"} <= set(weighted.columns)
    assert result.meta["attempts"] == 1
    assert result.meta["model"] == "nvidia/nemotron-3.5-super-vl:free"
    assert result.meta["replaced"] == [{"fon_kodu": "F04", "fon_adi": "FUND F04"}]
    assert result.meta["added"] == [{"fon_kodu": "F05", "fon_adi": "FUND F05"}]
    assert len(calls) == 1


def test_invalid_answer_is_retried_with_the_problems():
    scored = _scored()
    bad = _picks(("F00", 50), ("F01", 50), ("F02", 5), ("ZZZ", 5))
    good = _picks(("F00", 25), ("F01", 25), ("F03", 25), ("F04", 25))
    chat, calls = _fake_chat(bad, good)

    result = _run(scored, chat)

    assert result.meta["attempts"] == 2
    retry_prompt = calls[1][-1]["content"]
    assert "'ZZZ' is not in the shortlist" in retry_prompt
    assert calls[1][-2]["role"] == "assistant"
    assert list(result.weighted["display_weight_pct"]) == [25, 25, 25, 25]


def test_unreadable_reply_is_retried():
    scored = _scored()
    good = _picks(("F00", 25), ("F01", 25), ("F03", 25), ("F04", 25))
    chat, calls = _fake_chat(LLMError(LLMError.INVALID_RESPONSE, "not JSON"), good)

    result = _run(scored, chat)

    assert result.meta["attempts"] == 2
    assert "could not be read" in calls[1][-1]["content"]


def test_fails_closed_after_max_attempts():
    scored = _scored()
    bad = _picks(("F00", 100))
    chat, _ = _fake_chat(bad, bad)

    with pytest.raises(LLMError) as exc_info:
        _run(scored, chat)

    assert exc_info.value.code == LLMError.INVALID_RESPONSE
    assert "after 2 attempts" in str(exc_info.value)
    assert "Pick exactly 4 funds" in str(exc_info.value)


def test_transport_errors_are_not_retried():
    chat, calls = _fake_chat(LLMError(LLMError.UNAVAILABLE, "down"))
    with pytest.raises(LLMError) as exc_info:
        _run(_scored(), chat)
    assert exc_info.value.code == LLMError.UNAVAILABLE
    assert len(calls) == 1


def test_empty_quant_selection_skips_the_llm():
    scored = _scored().iloc[0:0]
    chat, calls = _fake_chat()
    result = _run(scored, chat)
    assert calls == []
    assert result.weighted.empty
    assert "display_weight_pct" in result.weighted.columns


def test_reason_is_truncated():
    scored = _scored()
    answer = _picks(("F00", 25), ("F01", 25), ("F03", 25), ("F04", 25))
    answer["picks"][0]["reason"] = "x" * 50
    chat, _ = _fake_chat(answer)
    result = _run(scored, chat, max_reason_chars=10)
    assert result.weighted.set_index("fon_kodu").loc["F00", "llm_reason"] == "x" * 10


def test_shortlist_keeps_quant_picks_outside_the_top_range():
    scored = _scored()
    quant = scored[scored["fon_kodu"].isin(["F00", "F07"])]
    shortlist = build_shortlist(scored, quant, n=2, multiplier=1)
    assert list(shortlist["fon_kodu"]) == ["F00", "F01", "F07"]


def test_user_message_is_json_and_hides_non_finite_numbers():
    scored = _scored(2)
    scored.loc[0, "R"] = math.nan
    message = json.loads(build_user_message(
        scored,
        required=2,
        max_per_type=2,
        max_per_sector=None,
        settings={"horizon": "long"},
        news_titles_by_code={"F01": ["Soruşturma"]},
    ))
    assert message["portfolio_size"] == 2
    assert message["investor_settings"] == {"horizon": "long"}
    assert message["shortlist"][0]["horizon_return_pct"] is None
    assert message["shortlist"][1]["negative_news"] == ["Soruşturma"]


@pytest.mark.parametrize(
    ("answer", "problem"),
    [
        ({"picks": "nope"}, 'must have a "picks" list'),
        ({"picks": ["F00"]}, "is not an object"),
        (_picks(("F00", 50), ("F00", 50)), "picked more than once"),
        (_picks(("F00", 33), ("F03", 67)), "multiple of 5"),
        (_picks(("F00", 0), ("F03", 100)), "at least 5"),
        (_picks(("F00", 50), ("F03", 45)), "add up to 95"),
        (_picks(("F00", 40), ("F03", 40), ("F04", 20)), "Pick exactly 2"),
        (_picks(("F00", 50), ("F01", 50)), "Cap broken: sector 'technology'"),
        ({"picks": [{"fon_kodu": "F00", "weight_pct": True, "reason": ""},
                    {"fon_kodu": "F03", "weight_pct": 95, "reason": ""}]}, "whole number"),
    ],
)
def test_validate_answer_reports_problems(answer, problem):
    _, problems = validate_answer(
        answer, _scored(), required=2, max_per_type=2, max_per_sector=1
    )
    assert any(problem in item for item in problems), problems


def test_validate_answer_normalizes_code_case_and_integral_floats():
    answer = {"picks": [
        {"fon_kodu": " f00 ", "weight_pct": 50.0, "reason": " ok "},
        {"fon_kodu": "F03", "weight_pct": 50, "reason": 7},
    ]}
    picks, problems = validate_answer(
        answer, _scored(), required=2, max_per_type=2, max_per_sector=2
    )
    assert problems == []
    assert picks[0] == {"fon_kodu": "F00", "weight_pct": 50, "reason": "ok"}
    assert picks[1]["reason"] == ""


def test_cap_violations_exempts_other_and_diversified():
    frame = pd.DataFrame({
        "strategy": ["other"] * 3 + ["equity"] * 3,
        "sector": ["diversified"] * 3 + ["gold"] * 3,
    })
    assert cap_violations(frame, max_per_type=2, max_per_sector=2) == [
        "strategy 'equity' has 3 funds; the cap is 2",
        "sector 'gold' has 3 funds; the cap is 2",
    ]
    assert cap_violations(frame, max_per_type=3, max_per_sector=None) == []
