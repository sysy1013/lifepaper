# -*- coding: utf-8 -*-
"""core.length — 분량 맞추기(실측·재시도·로컬 다듬기) 단위 테스트 (AI 호출 없음)."""

import pytest

from core.length import (
    UNIT_BYTES,
    UNIT_CHARS,
    adjust_to_target,
    measure,
    summary_line,
    trim_to_limit,
)
from core.rules import neis_bytes

SENT = "학급 문제를 조사하여 해결 방안을 발표함."  # 한글 위주 문장


def _text(n_sent: int) -> str:
    return " ".join(f"{i}번째로 {SENT}" for i in range(n_sent))


def _make_fn(outputs):
    """호출 순서대로 outputs를 돌려주는 가짜 adjust_fn. 호출 기록을 남긴다."""
    calls = []

    def fn(text, ask):
        calls.append(ask)
        out = outputs[min(len(calls) - 1, len(outputs) - 1)]
        return out(ask) if callable(out) else out

    return fn, calls


def test_measure_units():
    assert measure("가a", UNIT_CHARS) == 2
    assert measure("가a", UNIT_BYTES) == 4


def test_already_in_band_no_call():
    t = _text(10)
    fn, calls = _make_fn([""])
    res = adjust_to_target(t, measure(t, UNIT_BYTES), UNIT_BYTES, fn)
    assert res["ok"] and res["tries"] == 0 and calls == []


def test_too_long_always_falls_back_to_local_trim_under_hard_limit():
    long_text = _text(40)
    target = 1500
    fn, calls = _make_fn([long_text])  # AI가 전혀 줄이지 못함
    res = adjust_to_target(long_text, target, UNIT_BYTES, fn, max_tries=3)
    assert len(calls) == 3
    assert res["final_bytes"] <= target
    assert res["final_bytes"] == neis_bytes(res["text"])
    assert res["trimmed"] is True
    assert res["text"].endswith(".")
    # 문장 경계에서 잘렸는지 — 결과는 원문 앞부분과 일치
    assert long_text.startswith(res["text"])
    assert res["ok"]


def test_retry_corrects_char_target_from_actual_result():
    src = _text(40)
    target = 1500

    # 모델이 요청보다 20% 길게 쓰는 경향 — 두 번째 요청은 줄어야 한다.
    def biased(ask):
        n = int(ask * 1.2)
        return (src * 3)[:n].rstrip() + "."

    fn, calls = _make_fn([biased])
    res = adjust_to_target(src, target, UNIT_BYTES, fn, max_tries=3)
    assert len(calls) >= 2
    assert calls[1] < calls[0]
    assert res["final_bytes"] <= target


def test_too_short_never_fabricates():
    src = _text(3)  # 짧은 원문
    short_out = _text(4)
    fn, calls = _make_fn([short_out])
    res = adjust_to_target(src, 1500, UNIT_BYTES, fn, max_tries=3)
    assert res["ok"] is False
    assert res["text"] == short_out  # 로컬에서 덧붙이지 않음
    assert "지어내지" in res["note"]
    assert res["final_bytes"] <= 1500


def test_oscillating_picks_best_feasible():
    src = _text(40)
    target = 1500
    too_long = _text(40)
    too_short = _text(5)
    fn, calls = _make_fn([too_long, too_short, too_long])
    res = adjust_to_target(src, target, UNIT_BYTES, fn, max_tries=3)
    assert len(calls) == 3
    assert res["final_bytes"] <= target
    # 다듬은 긴 결과가 너무 짧은 결과보다 목표에 가까우므로 선택
    assert res["final_bytes"] > neis_bytes(too_short)


def test_success_on_second_try_chars():
    src = _text(30)
    target = 500
    good = src[:480].rstrip()
    fn, calls = _make_fn([src, good])
    res = adjust_to_target(src, target, UNIT_CHARS, fn)
    assert res["ok"] and res["tries"] == 2 and res["text"] == good


def test_first_call_error_propagates_later_error_uses_best():
    src = _text(40)

    def boom(text, ask):
        raise RuntimeError("x")

    with pytest.raises(RuntimeError):
        adjust_to_target(src, 1500, UNIT_BYTES, boom)

    state = {"n": 0}

    def once_then_fail(text, ask):
        state["n"] += 1
        if state["n"] == 1:
            return _text(40)
        raise RuntimeError("x")

    res = adjust_to_target(src, 1500, UNIT_BYTES, once_then_fail)
    assert res["final_bytes"] <= 1500 and res["tries"] == 1


def test_trim_never_mid_word_and_keeps_period():
    one = "가나다라 마바사아 자차카타 파하가나 다라마바 사아자차 카타파하 끝맺음함"  # 마침표 없음
    out, how = trim_to_limit(one, 40, UNIT_BYTES)
    assert out.endswith(".")
    body = out[:-1]
    assert one.startswith(body)
    assert one[len(body)] == " "  # 낱말 경계에서 잘림
    assert neis_bytes(out) <= 40
    assert how


def test_trim_decimal_not_sentence_end():
    t = "평균 3.5배 향상됨. 두 번째 문장이 매우 길게 이어지며 끝남."
    out, _ = trim_to_limit(t, neis_bytes("평균 3.5배 향상됨.") + 2, UNIT_BYTES)
    assert out == "평균 3.5배 향상됨."


def test_summary_line():
    res = {"unit": UNIT_BYTES, "final": 1488, "ok": True, "note": ""}
    assert summary_line(1500, res) == "목표 1,500B → 결과 1,488B ✓"
    res2 = {"unit": UNIT_CHARS, "final": 300, "ok": False, "note": "짧음"}
    assert "⚠️" in summary_line(500, res2) and "짧음" in summary_line(500, res2)


def test_adjust_length_uses_no_thinking_and_single_call_without_retry(monkeypatch):
    from core import gemini

    seen = {"thinking": None, "calls": 0}

    def fake_make_model(api_key, system_prompt, **kw):
        seen["thinking"] = kw.get("thinking", True)
        return object()

    def fake_text(model, prompt):
        seen["calls"] += 1
        return "아주 짧음."  # 목표와 크게 달라도 retry=False면 추가 호출이 없어야 한다

    monkeypatch.setattr(gemini, "_make_model", fake_make_model)
    monkeypatch.setattr(gemini, "_gemini_text", fake_text)
    out = gemini.adjust_length_with_gemini("원문이 꽤 길게 적혀 있는 문장입니다.", 200, "k", retry=False)
    assert out and seen["thinking"] is False and seen["calls"] == 1
