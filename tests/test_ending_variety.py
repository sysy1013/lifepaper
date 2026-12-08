# -*- coding: utf-8 -*-
"""종결 어미 연속·몰림 결정적 검사(ending_variety_reason)와 자동 다듬기·검증 연결."""
from core import gemini
from core.endings import (
    ending_variety_improved,
    ending_variety_reason,
    needs_polish,
    validate_polish,
)

MONO3 = "실험을 진행함. 결과를 확인함. 보고서를 완성함."
VARIED = (
    "실험 계획을 세우고 모둠원과 역할을 나눔. 측정한 값을 표로 정리하였음. "
    "오차가 생긴 까닭을 실의 흔들림에서 찾음. 발표에서 측정 방법의 한계를 설명함. "
    "받은 질문을 보고서 끝에 덧붙임."
)


def test_three_same_endings_flagged():
    why = ending_variety_reason(MONO3)
    assert "「~함」" in why and "3개 연달아" in why
    assert "몰림" in why  # 3문장 100% > 50%


def test_varied_text_passes():
    assert ending_variety_reason(VARIED) == ""


def test_two_in_a_row_allowed_but_share_checked():
    # 2연속은 허용, 4문장 중 2문장(50%)은 상한(50% 초과) 안
    assert ending_variety_reason("실험을 진행함. 결과를 확인함. 보고서를 씀. 발표 자료는 요약본임.") == ""
    # 3문장 중 2문장(67%)은 몰림
    assert "몰림" in ending_variety_reason("실험을 진행함. 결과를 확인함. 보고서를 씀.")
    # 5문장 이상이면 40% 초과 금지(3/5 = 60%)
    t = "계획을 세움. 실험을 진행함. 값을 기록함. 표를 만듦. 결과를 발표함."
    why = ending_variety_reason(t)
    assert "몰림" in why and "연달아" not in why


def test_short_text_not_flagged():
    assert ending_variety_reason("실험을 진행함.") == ""
    assert ending_variety_reason("실험을 진행함. 결과를 확인함.") == ""
    assert ending_variety_reason("") == ""


def test_reason_plain_words_no_jargon():
    why = ending_variety_reason(MONO3)
    for bad in ("Gemini", "토큰", "AI 모델", "프롬프트", "ending_key"):
        assert bad not in why


def test_needs_polish_triggers_on_monotone():
    assert needs_polish(MONO3)
    assert not needs_polish(VARIED)


def test_validate_polish_requires_variety_fix_and_keeps_facts():
    good = "실험을 진행하고 결과를 확인함. 보고서를 완성하였음."
    v = validate_polish(MONO3, good)
    assert v["ok"], v["reasons"]
    assert ending_variety_improved(MONO3, good)
    # 어미는 그대로 단조로움 → 실패
    same = "실험을 다시 진행함. 결과를 꼼꼼히 확인함. 보고서를 완성함."
    v2 = validate_polish(MONO3, same)
    assert not v2["ok"] and any("연속·몰림" in r for r in v2["reasons"])
    # 어미를 바꾸며 숫자·금지어를 만들면 실패
    v3 = validate_polish(MONO3, "실험을 3회 진행하고 결과를 확인함. 보고서를 완성하였음.")
    assert not v3["ok"] and any("숫자" in r for r in v3["reasons"])
    v4 = validate_polish(MONO3, "실험을 진행하고 결과를 확인함. 보고서 완성이 돋보임.")
    assert not v4["ok"]


def test_auto_polish_rewrites_monotone_draft_once(monkeypatch):
    calls = []
    monkeypatch.setattr(gemini, "_new_model", lambda *a, **k: object())

    def fake(llm, prompt, *a, **k):
        calls.append(prompt)
        return "실험을 진행하고 결과를 확인함. 보고서를 완성하였음."

    monkeypatch.setattr(gemini, "_gemini_text", fake)
    res = gemini.auto_polish_text(MONO3, "k")
    assert res["changed"] and res["calls"] == 1
    assert "종결 어미 연속·몰림" in calls[0]
    assert res["text"] == "실험을 진행하고 결과를 확인함. 보고서를 완성하였음."


def test_auto_polish_keeps_original_when_fix_fails(monkeypatch):
    monkeypatch.setattr(gemini, "_new_model", lambda *a, **k: object())
    monkeypatch.setattr(
        gemini, "_gemini_text", lambda *a, **k: "실험을 5회 진행하고 결과를 확인함. 보고서를 완성하였음."
    )
    res = gemini.auto_polish_text(MONO3, "k")
    assert not res["changed"] and res["text"] == MONO3 and res["calls"] == 2


def test_auto_polish_skips_varied(monkeypatch):
    monkeypatch.setattr(gemini, "_gemini_text", lambda *a, **k: (_ for _ in ()).throw(AssertionError))
    res = gemini.auto_polish_text(VARIED, "k")
    assert res["calls"] == 0 and res["text"] == VARIED
