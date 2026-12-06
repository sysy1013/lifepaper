# -*- coding: utf-8 -*-
"""AI 티 2차: 역량형 맺음·근거 없는 수식어·덕목명·동사 겹쳐쓰기·문체 예시 베낌 + 다듬기 연동 (API 불필요)."""
import pytest

from core import gemini
from core.aitell import (
    HUMANIZE_RULES,
    STYLE_CONTRAST_BLOCK,
    STYLE_CONTRAST_PAIRS,
    ai_tell_report,
    example_overlap,
    ungrounded_modifiers,
)
from core.endings import needs_polish, validate_polish

# 분석가 표본 A·B (마지막 문장이 앞 내용을 묶어 '역량'으로 평가)
SAMPLE_A = (
    "기후 위기 단원에서 탄소 순환 모형을 직접 그려 보며 수업에 참여함. 해양 산성화 자료를 찾아 수온 변화와 "
    "연결해 구체적으로 정리함. 발표에서 원인과 결과를 명확히 구분해 설명함. "
    "환경 문제를 과학·사회·경제 측면에서 다각도로 조망하는 역량이 드러남."
)
SAMPLE_B = (
    "확률과 통계 수업에서 주사위 실험 결과를 표로 정리함. 이론값과 실험값의 차이를 정확히 비교하고 원인을 "
    "꼼꼼히 분석함. 표본 크기를 늘려 다시 실험하며 오차가 줄어드는 과정을 확인함. "
    "자료를 근거로 불확실성을 수학적으로 다루는 역량이 드러남."
)

NATURAL = (
    "학급 회의에서 사물함 정리 규칙 초안을 맡음. 반 전체 의견을 설문으로 모은 뒤 세 가지 안으로 나눠 "
    "칠판에 적고 장단점을 비교하게 함. 청소 당번을 두고 의견이 갈리자 요일별 시범 운영을 제안했고, "
    "2주 뒤 결과를 다시 논의하도록 회의 일정을 직접 챙김. 발표를 망설이던 학기 초와 달리 2학기에는 진행을 자청함."
)
GOOD = (
    "학급 회의에서 청소 당번 규칙 초안을 정리함. 반 전체 의견은 설문 2회로 모았음. "
    "의견이 갈리자 요일별 시범 운영을 제안했고 2주 뒤 결과를 다시 논의하도록 일정을 챙김. "
    "발표를 망설이던 태도에서 벗어나 회의 진행을 자청하는 변화가 드러남."
)
REP = (
    "학급 회의에서 청소 당번 규칙 초안을 정리함. 반 전체 의견을 설문 2회로 수집함. "
    "의견이 갈리자 요일별 시범 운영을 제안함. 2주 뒤 결과를 다시 논의하도록 일정을 관리함. "
    "발표를 망설이던 태도에서 벗어나 회의 진행을 자청함."
)

NEW_LABELS = ("평가 부사", "덕목명", "추상 한자어", "동사 겹쳐쓰기")


def _kinds(text):
    return {f["kind"] for f in ai_tell_report(text)["findings"]}


def _titles(text):
    return " ".join(f["title"] for f in ai_tell_report(text)["findings"])


@pytest.mark.parametrize("sample", [SAMPLE_A, SAMPLE_B], ids=["A", "B"])
def test_analyst_samples_flagged(sample):
    r = ai_tell_report(sample)
    assert "summary_closing" in _kinds(sample)
    cap = [f for f in r["findings"] if f["kind"] == "summary_closing"]
    assert cap[0]["weight"] == 10 and "역량" in cap[0]["detail"]
    assert r["score"] >= 40 and r["level"] in ("보통", "높음")
    assert needs_polish(sample)


def test_summary_closing_only_last_sentence_and_understanding_form():
    assert "summary_closing" not in _kinds("역량이 드러남. 자료를 표로 정리함.")
    assert "summary_closing" in _kinds("실험 값을 표로 정리함. 이 과정에서 굴절 원리를 바르게 이해함.")
    assert "summary_closing" in _kinds("실험 값을 표로 정리함. 이를 통해 결론을 세움.")


@pytest.mark.parametrize("text", [NATURAL, GOOD, REP])
def test_good_sentences_do_not_trigger_new_rules(text):
    titles = _titles(text)
    assert not any(lbl in titles for lbl in NEW_LABELS)
    assert "summary_closing" not in _kinds(text) and "example_copy" not in _kinds(text)


def test_new_stock_regexes():
    assert "덕목명" in _titles("발표 순서를 조율하며 책임감을 보임. 자료를 정리함.")
    assert "추상 한자어" in _titles("지역 문제를 조망함. 자료를 정리함.")
    assert "동사 겹쳐쓰기" in _titles("설문 결과를 분석하고 검토함. 표로 옮김.")
    assert "동사 겹쳐쓰기" not in _titles("설문 결과를 조사하고 정리함. 표로 옮김.")
    # 평가 부사는 묶어서 1회 허용
    assert "평가 부사" not in _titles("자료를 꼼꼼히 정리함. 표로 옮김.")
    assert "평가 부사" in _titles("자료를 꼼꼼히 정리함. 결과를 정확히 옮김.")


def test_ungrounded_modifiers():
    draft = "실험 값을 정확히 측정하고 미세한 차이를 정량적으로 비교함. 끝까지 기록함."
    assert ungrounded_modifiers(draft, "실험 값을 측정하고 차이를 비교함") == [
        "정확히",
        "미세한",
        "정량적으로",
        "끝까지",
    ]
    # 입력에 같은 어간이 있으면 근거 있음
    assert ungrounded_modifiers(draft, "정확하게 측정, 미세 차이, 정량 비교, 끝까지 기록") == []
    # 입력이 없으면 판단하지 않음
    assert ungrounded_modifiers(draft, "") == [] and ungrounded_modifiers(draft, None) == []


def test_needs_polish_with_source():
    text = "학급 회의에서 규칙 초안을 꼼꼼히 정리함. 설문 2회로 의견을 모았음."
    assert not needs_polish(text)
    assert needs_polish(text, source="학급 회의 규칙 초안 정리, 설문 2회")
    assert not needs_polish(text, source="규칙 초안을 꼼꼼하게 정리함")


def test_validate_rejects_new_modifier_unless_grounded():
    added = GOOD.replace("일정을 챙김", "일정을 꼼꼼히 챙김")
    v = validate_polish(REP, added, limit_chars=500)
    assert not v["ok"] and any("「꼼꼼히」" in r for r in v["reasons"])
    v2 = validate_polish(REP, added, limit_chars=500, source="일정을 꼼꼼하게 챙김")
    assert not any("수식어" in r for r in v2["reasons"]), v2["reasons"]


LONG = (
    "확률과 통계 수업에서 주사위를 60번 던진 결과를 표로 정리함. 이론값과 실험값의 차이를 비교하고 원인을 찾아 "
    "발표 자료에 적음. 표본 크기를 600번으로 늘려 다시 실험하며 오차가 줄어드는 과정을 확인함. "
    "모둠원이 놓친 기록 실수를 찾아 표를 고쳐 다시 계산함. 자료를 근거로 불확실성을 다루는 역량이 드러남."
)
LONG_CUT = LONG.rsplit(" 자료를 근거로", 1)[0]


def test_asymmetric_tolerance_allows_summary_deletion():
    shrink = 1 - len(LONG_CUT) / len(LONG)
    assert 0.08 < shrink < 0.20
    v = validate_polish(LONG, LONG_CUT, limit_chars=500)
    assert v["ok"], v["reasons"]
    too_short = LONG_CUT.rsplit(" 모둠원이", 1)[0]
    assert 1 - len(too_short) / len(LONG) > 0.20
    v2 = validate_polish(LONG, too_short, limit_chars=500)
    assert not v2["ok"] and any("-20%" in r for r in v2["reasons"])


def test_example_overlap_and_copy_finding():
    good_ex = STYLE_CONTRAST_PAIRS[1][1]
    assert example_overlap(good_ex)
    assert "example_copy" in _kinds("실험을 정리함. " + good_ex)
    # 입력 자료에도 있는 어구면 베낀 것이 아님
    assert example_overlap(good_ex, source=good_ex) == []
    assert example_overlap(NATURAL) == []


def test_prompt_constants():
    assert STYLE_CONTRAST_BLOCK in gemini.DRAFT_SYSTEM_PROMPT
    assert "낱말·소재 사용 금지" in STYLE_CONTRAST_BLOCK
    assert len(STYLE_CONTRAST_PAIRS) == 4
    assert HUMANIZE_RULES in gemini.DRAFT_SYSTEM_PROMPT
    for no in ("13.", "14.", "15."):
        assert no in HUMANIZE_RULES
    assert "1번 이하" in gemini.ENDING_RULES and "소양" in gemini.ENDING_RULES
    assert "역량이라는 낱말로 이름 붙이지" in gemini.DRAFT_SYSTEM_PROMPT
    assert "역량·깊이 같은 평가어 대신" in gemini.CATEGORY_GUIDES["세특"]
    assert "자료에 적혀 있을 때만" in gemini.CATEGORY_GUIDES["진로활동"]
    assert "근거 사례로 신뢰" in gemini.CATEGORY_GUIDES["행동특성 및 종합의견"]


# ── 다듬기 연동 (가짜 Gemini) ──
class _Stub:
    def __init__(self, system_instruction):
        self.system_instruction = system_instruction


@pytest.fixture
def fake(monkeypatch):
    state = {"outputs": [], "calls": []}

    def make_model(api_key, system_instruction, *a, **k):
        return _Stub(system_instruction)

    def text(model, prompt, *a, **k):
        state["calls"].append(prompt)
        return state["outputs"].pop(0)

    monkeypatch.setattr(gemini, "_make_model", make_model)
    monkeypatch.setattr(gemini, "_gemini_text", text)
    return state


def test_polish_deletes_summary_closing_with_shrink_note(fake):
    fake["outputs"] = [LONG_CUT]
    res = gemini.polish_natural(LONG, "k", limit_chars=500)
    assert res["changed"] and res["text"] == LONG_CUT
    assert "줄어듦" in res["note"]
    prompt = fake["calls"][0]
    assert "[맺음 문장]" in prompt and "새 내용으로 채우지" in prompt
    assert "-20%" in prompt


def test_auto_polish_lists_ungrounded_modifiers(fake):
    text = "학급 회의에서 규칙 초안을 꼼꼼히 정리함. 설문 2회로 의견을 모았음."
    fixed = "학급 회의에서 규칙 초안을 정리함. 설문 2회로 의견을 모았음."
    assert gemini.auto_polish_text(text, "k", limit_chars=500)["calls"] == 0
    fake["outputs"] = [fixed]
    res = gemini.auto_polish_text(text, "k", limit_chars=500, source="규칙 초안 정리, 설문 2회")
    assert res["calls"] == 1 and res["changed"] and res["text"] == fixed
    prompt = fake["calls"][0]
    assert "[입력 자료에 없는 수식어" in prompt and "「꼼꼼히」" in prompt
    assert "규칙 초안 정리, 설문 2회" not in prompt  # 입력 자료 자체는 보내지 않음
