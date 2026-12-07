# -*- coding: utf-8 -*-
"""분량 늘리기 발견성·가드·자동 보정(순수 함수, AI 호출은 가짜 함수)."""
import pytest

from core.endings import length_guard_reason
from core.length import (
    ACTION_EXPAND,
    ACTION_OK,
    ACTION_SHRINK,
    UNIT_BYTES,
    UNIT_CHARS,
    adjust_to_target,
    auto_expand,
    auto_expand_note,
    length_action,
    length_header,
    measure,
    short_input_tip,
    source_rich_enough,
)

SENT = "실험 결과를 그래프로 정리하고 오차 원인을 분석함."
SHORT = SENT  # 27자 남짓
SOURCE = (
    "수행평가: 진자의 주기를 측정하는 실험을 설계함. 실험 결과를 그래프로 정리하고 오차 원인을 분석함. "
    "실의 길이를 바꾸어 다섯 번 반복 측정함. 모둠 발표에서 측정 방법의 한계를 설명함. "
    "교사 메모: 후속으로 공기 저항의 영향을 조사하겠다고 계획서를 제출함."
)
GROUNDED = (
    SENT + " 실의 길이를 바꾸어 다섯 번 반복 측정함. 모둠 발표에서 측정 방법의 한계를 설명함."
)


# ── 버튼 노출 조건 ──
@pytest.mark.parametrize(
    "cur,target,want",
    [
        (400, 500, ACTION_EXPAND),  # 80% < 92%
        (459, 500, ACTION_EXPAND),  # 하한(460) 바로 아래
        (460, 500, ACTION_OK),
        (500, 500, ACTION_OK),
        (501, 500, ACTION_SHRINK),
        (10, 0, ACTION_OK),  # 목표 없음 → 버튼 없음
    ],
)
def test_length_action(cur, target, want):
    assert length_action(cur, target) == want


def test_length_header_and_tips():
    assert length_header(380, 500, UNIT_CHARS) == "📏 분량 — 현재 380자 / 목표 500자 (76%)"
    assert length_header(1200, 1500, UNIT_BYTES) == "📏 분량 — 현재 1,200B / 목표 1,500B (80%)"
    tip = short_input_tip(320, UNIT_CHARS)
    assert "320자" in tip and "탐구 과정" in tip and "다시 만들어" in tip
    # 교사 안내문에 모델명·토큰 같은 용어를 쓰지 않는다
    for bad in ("Gemini", "토큰", "AI 모델", "프롬프트"):
        assert bad not in tip
    assert auto_expand_note(480, UNIT_CHARS) == "입력 내용 안에서 분량을 480자로 보강했어요"


# ── 가드 ──
def test_length_guard_reason():
    # 원문·입력에 있는 내용만 늘림 → 통과
    assert length_guard_reason(SHORT, GROUNDED, SOURCE) == ""
    # 입력에 없던 평가 부사
    assert "수식어" in length_guard_reason(SHORT, SHORT + " 꼼꼼하게 기록함.", SOURCE)
    # 입력에 없던 숫자·성과
    assert "숫자" in length_guard_reason(SHORT, SHORT + " 측정을 12번 반복함.", SOURCE)
    assert "사실" in length_guard_reason(SHORT, SHORT + " 교내 대회에서 수상함.", SOURCE)
    # 줄이기로 빠진 숫자는 문제 아님
    assert length_guard_reason(GROUNDED, SENT, SOURCE) == ""
    # 입력에 있던 수식어는 근거 있음
    assert length_guard_reason(SHORT, SHORT + " 꼼꼼하게 기록함.", SOURCE + " 꼼꼼하게 기록함") == ""


def _seq(*outs):
    calls = []

    def fn(text, ask):
        calls.append(ask)
        return outs[min(len(calls) - 1, len(outs) - 1)]

    return fn, calls


def test_adjust_reject_drops_candidate_and_picks_grounded():
    target = measure(GROUNDED, UNIT_CHARS) + 2
    bad = GROUNDED + " 꼼꼼하게"  # 더 길지만 가드 탈락
    fn, calls = _seq(bad, GROUNDED)
    res = adjust_to_target(
        SHORT, target, UNIT_CHARS, fn, reject_fn=lambda a: length_guard_reason(SHORT, a, SOURCE)
    )
    assert res["text"] == GROUNDED and res["ok"]
    assert len(calls) == 2 and len(res["rejected"]) == 1


def test_adjust_all_rejected_expand_keeps_original():
    fn, calls = _seq(SHORT + " 정확하게 측정함.")
    res = adjust_to_target(
        SHORT, 300, UNIT_CHARS, fn, reject_fn=lambda a: length_guard_reason(SHORT, a, SOURCE)
    )
    assert res["text"] == SHORT and not res["ok"]
    assert len(calls) == 3  # 호출 상한 그대로
    assert res["rejected"] and res["short"]
    assert "입력에 없던 표현" in res["note"]


def test_adjust_all_rejected_shrink_trims_original_locally():
    long = " ".join([SENT] * 6)
    fn, _ = _seq("짧게 정확하게 함.")
    target = measure(SENT, UNIT_CHARS) * 3 + 2
    res = adjust_to_target(long, target, UNIT_CHARS, fn, reject_fn=lambda a: "x" if "정확" in a else "")
    assert measure(res["text"], UNIT_CHARS) <= target and long.startswith(res["text"])
    assert res["trimmed"] and res["rejected"]


def test_adjust_expand_short_result_marks_short():
    mid = SENT + " 실의 길이를 바꾸어 다섯 번 반복 측정함."
    fn, _ = _seq(mid)
    res = adjust_to_target(SHORT, 400, UNIT_CHARS, fn)
    assert res["text"] == mid and not res["ok"] and res["short"]
    assert "지어내지 않고" in res["note"]


def test_adjust_expand_never_picks_shorter_than_original():
    fn, _ = _seq("정리함.")
    res = adjust_to_target(GROUNDED, 400, UNIT_CHARS, fn)
    assert res["text"] == GROUNDED and res["short"]


# ── 자동 보정 ──
def _guard(before):
    return lambda a: length_guard_reason(before, a, SOURCE)


def test_auto_expand_success_one_call():
    target = measure(GROUNDED, UNIT_CHARS) + 3
    fn, calls = _seq(GROUNDED)
    res = auto_expand(SHORT, target, UNIT_CHARS, fn, source=SOURCE, reject_fn=_guard(SHORT))
    assert res["applied"] and res["text"] == GROUNDED and res["reason"] == ""
    assert len(calls) == 1


def test_auto_expand_guard_rejected_keeps_original():
    fn, calls = _seq(SHORT + " 철저하게 12번 반복함.")
    res = auto_expand(SHORT, 120, UNIT_CHARS, fn, source=SOURCE, reject_fn=_guard(SHORT))
    assert not res["applied"] and res["text"] == SHORT and res["reason"] == "rejected"
    assert len(calls) <= 3


def test_auto_expand_thin_source_skips_call():
    fn, calls = _seq(GROUNDED)
    res = auto_expand(SHORT, 500, UNIT_CHARS, fn, source="진자 실험함.", reject_fn=_guard(SHORT))
    assert res["reason"] == "thin_source" and not calls
    assert not source_rich_enough(SHORT, "", 500, UNIT_CHARS)


def test_auto_expand_off_and_not_short():
    fn, calls = _seq(GROUNDED)
    assert auto_expand(SHORT, 120, UNIT_CHARS, fn, source=SOURCE, enabled=False)["reason"] == "off"
    n = measure(GROUNDED, UNIT_CHARS)
    assert auto_expand(GROUNDED, n, UNIT_CHARS, fn, source=SOURCE)["reason"] == "not_short"
    assert not calls


def test_auto_expand_error_keeps_original():
    def boom(text, ask):
        raise ConnectionError("down")

    res = auto_expand(SHORT, 120, UNIT_CHARS, boom, source=SOURCE)
    assert res["reason"] == "error" and res["text"] == SHORT


def test_auto_expand_bytes_unit():
    target = measure(GROUNDED, UNIT_BYTES) + 6
    fn, _ = _seq(GROUNDED)
    res = auto_expand(SHORT, target, UNIT_BYTES, fn, source=SOURCE, reject_fn=_guard(SHORT))
    assert res["applied"] and res["final"] <= target
