# -*- coding: utf-8 -*-
"""AppTest: 분량 늘리기 버튼 노출·가드·부족 안내 + 초안 생성 뒤 자동 분량 보정(단일·일괄).

Gemini 호출부는 모두 가짜 — 실제 API는 부르지 않는다.
"""
import os

import pytest

from core import gemini
from core.appkit import MODE_DRAFT

_APP_PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKE_KEY = "test-" + "not-a-real-key"

SHORT = "실험 결과를 그래프로 정리하고 오차 원인을 분석함."
SOURCE = (
    "진자의 주기를 측정하는 실험을 모둠별로 설계함. 실험 결과를 그래프로 정리하고 오차 원인을 분석함. "
    "실의 길이를 바꾸어 다섯 번 반복 측정함. 모둠 발표에서 측정 방법의 한계를 설명함. "
    "추의 질량은 주기와 관계가 없음을 표로 비교해 보임. 초시계 대신 영상 프레임으로 시간을 재는 방법을 제안함. "
    "보고서에 측정 조건과 변인 통제 과정을 적음. 발표 뒤 받은 질문을 정리해 보고서 끝에 덧붙임. "
    "후속으로 공기 저항의 영향을 조사하겠다고 계획서를 제출함. 모둠원과 역할을 나누어 기록과 분석을 맡음. "
    "측정값이 튀는 회차를 따로 표시하고 원인을 실의 흔들림으로 추정함. 진폭을 작게 유지해야 하는 이유를 "
    "교과서 식과 연결해 설명함. 다른 모둠의 결과와 비교하여 차이가 나는 까닭을 토의함. "
    "실험 장치를 고정하는 받침대를 직접 만들어 흔들림을 줄임."
)  # 공백 제외 250자 이상(목표 500자의 절반) — 자동 보정 조건 충족
GROUNDED = (
    SHORT + " 실의 길이를 바꾸어 다섯 번 반복 측정함. 모둠 발표에서 측정 방법의 한계를 설명함."
)
# 수식어만 섞인 결과는 그 낱말만 지워 살리므로(length_repair), 탈락 예시는 지어낸 숫자로 둔다.
UNGROUNDED = SHORT + " 측정을 12번 반복함."


def _in_root(fn):
    old = os.getcwd()
    os.chdir(ROOT)
    try:
        return fn()
    finally:
        os.chdir(old)


@pytest.fixture
def make_app():
    pytest.importorskip("streamlit.testing.v1")
    from streamlit.testing.v1 import AppTest

    def make():
        def go():
            at = AppTest.from_file(_APP_PY, default_timeout=120)
            at.secrets["GEMINI_API_KEY"] = FAKE_KEY
            at.session_state["auth_ok"] = True
            at.run()
            return at

        return _in_root(go)

    return make


def _run(at, fn):
    return _in_root(lambda: fn(at))


def _mode2(at):
    mode = next(r for r in at.radio if MODE_DRAFT in r.options)
    mode.set_value(MODE_DRAFT).run()


def _btn(at, text):
    return next(b for b in at.button if text in str(b.label))


def _labels(at) -> list[str]:
    return [str(b.label) for b in at.button]


def _ack_all(at):
    for cb in at.checkbox:
        if "이대로 AI에 보냅니다" in str(cb.label) and not cb.value:
            cb.check()
    at.run()


def _fake_adjust(out, calls):
    def fake(text, target, api_key, **kw):
        calls.append(target)
        return out

    return fake


# ── 결과 화면: 버튼 하나만, 현재/목표 % 제목 ──
def test_short_draft_shows_expand_button_only(make_app):
    at = make_app()

    def go(at):
        _mode2(at)
        at.session_state["draft_text"] = SHORT
        at.run()

    _run(at, go)
    assert not at.exception
    labels = _labels(at)
    assert any("목표 분량까지 늘리기" in x for x in labels)
    assert not any("목표 분량으로 줄이기" in x for x in labels)
    heads = " ".join(str(m.value) for m in at.markdown)
    assert f"📏 분량 — 현재 {len(SHORT)}자 / 목표 500자" in heads
    assert at.number_input(key="len_draft").label.startswith("최대 분량(상한)")


def test_long_draft_shows_shrink_button_only(make_app):
    at = make_app()

    def go(at):
        _mode2(at)
        at.session_state["draft_text"] = " ".join([SHORT] * 30)
        at.run()

    _run(at, go)
    labels = _labels(at)
    assert any("목표 분량으로 줄이기" in x for x in labels)
    assert not any("목표 분량까지 늘리기" in x for x in labels)


def test_manual_expand_short_result_shows_tip(make_app, monkeypatch):
    calls = []
    monkeypatch.setattr(gemini, "adjust_length_with_gemini", _fake_adjust(GROUNDED, calls))
    at = make_app()

    def go(at):
        _mode2(at)
        at.text_area(key="performance_text").input(SOURCE).run()
        at.session_state["draft_text"] = SHORT
        at.run()
        _ack_all(at)
        _btn(at, "목표 분량까지 늘리기").click().run()

    _run(at, go)
    assert not at.exception
    assert len(calls) == 3  # 기존 호출 상한 유지
    assert at.session_state["draft_text"] == GROUNDED
    infos = " ".join(str(i.value) for i in at.info)
    assert f"입력 자료가 적어 {len(GROUNDED)}자까지 늘렸어요" in infos and "아래 질문" in infos
    assert any("이 내용을 넣어 다시 만들기" in x for x in _labels(at))
    assert any("되돌리기" in x for x in _labels(at))


def test_manual_expand_guard_rejects_ungrounded(make_app, monkeypatch):
    calls = []
    monkeypatch.setattr(gemini, "adjust_length_with_gemini", _fake_adjust(UNGROUNDED, calls))
    at = make_app()

    def go(at):
        _mode2(at)
        at.text_area(key="performance_text").input(SOURCE).run()
        at.session_state["draft_text"] = SHORT
        at.run()
        _ack_all(at)
        _btn(at, "목표 분량까지 늘리기").click().run()

    _run(at, go)
    assert not at.exception
    assert at.session_state["draft_text"] == SHORT
    warns = " ".join(str(w.value) for w in at.warning)
    assert "입력에 없던 표현" in warns


# ── 초안 생성 한 번으로 자동 분량 보정 ──
def _gen(at, source=SOURCE, auto=True):
    at.toggle(key="auto_polish").set_value(False).run()  # 다듬기 호출과 분리
    if not auto:
        at.checkbox(key="auto_expand").uncheck().run()
    _mode2(at)
    at.text_area(key="performance_text").input(source).run()
    _ack_all(at)
    _btn(at, "초안 생성").click().run()


def test_auto_expand_success_with_undo(make_app, monkeypatch):
    monkeypatch.setattr(gemini, "generate_draft_with_gemini", lambda *a, **k: SHORT)
    calls = []
    monkeypatch.setattr(gemini, "adjust_length_with_gemini", _fake_adjust(GROUNDED, calls))
    at = make_app()
    _run(at, _gen)
    assert not at.exception
    assert 1 <= len(calls) <= 3  # 초안 1건당 추가 호출 1~3회
    assert at.session_state["draft_text"] == GROUNDED
    infos = " ".join(str(i.value) for i in at.info)
    assert f"입력 내용 안에서 분량을 {len(GROUNDED)}자로 보강했어요" in infos
    _run(at, lambda a: a.button(key="undo_draft").click().run())
    assert at.session_state["draft_text"] == SHORT
    assert "보강했어요" not in " ".join(str(i.value) for i in at.info)


def test_auto_expand_guard_keeps_original(make_app, monkeypatch):
    monkeypatch.setattr(gemini, "generate_draft_with_gemini", lambda *a, **k: SHORT)
    calls = []
    monkeypatch.setattr(gemini, "adjust_length_with_gemini", _fake_adjust(UNGROUNDED, calls))
    at = make_app()
    _run(at, _gen)
    assert not at.exception
    assert at.session_state["draft_text"] == SHORT
    assert "보강했어요" not in " ".join(str(i.value) for i in at.info)


def test_auto_expand_skipped_when_input_thin(make_app, monkeypatch):
    monkeypatch.setattr(gemini, "generate_draft_with_gemini", lambda *a, **k: SHORT)
    calls = []
    monkeypatch.setattr(gemini, "adjust_length_with_gemini", _fake_adjust(GROUNDED, calls))
    at = make_app()
    _run(at, lambda a: _gen(a, source="진자 주기를 측정하고 결과를 정리함."))
    assert not at.exception
    assert not calls and at.session_state["draft_text"] == SHORT


def test_auto_expand_off(make_app, monkeypatch):
    monkeypatch.setattr(gemini, "generate_draft_with_gemini", lambda *a, **k: SHORT)
    calls = []
    monkeypatch.setattr(gemini, "adjust_length_with_gemini", _fake_adjust(GROUNDED, calls))
    at = make_app()
    _run(at, lambda a: _gen(a, auto=False))
    assert not at.exception
    assert not calls and at.session_state["draft_text"] == SHORT


def test_auto_expand_batch(make_app, monkeypatch):
    monkeypatch.setattr(gemini, "generate_draft_with_gemini", lambda *a, **k: SHORT)
    calls = []
    monkeypatch.setattr(gemini, "adjust_length_with_gemini", _fake_adjust(GROUNDED, calls))
    at = make_app()

    def go(at):
        at.toggle(key="auto_polish").set_value(False).run()
        _mode2(at)
        at.text_area(key="performance_text").input(SOURCE).run()
        at.file_uploader(key="eval_files").set_value(
            [("a.txt", "자기평가 a".encode(), "text/plain"), ("b.txt", "자기평가 b".encode(), "text/plain")]
        ).run()
        _ack_all(at)
        _btn(at, "초안 생성").click().run()

    _run(at, go)
    assert not at.exception
    batch = at.session_state["batch_drafts"]
    assert [b["draft"] for b in batch] == [GROUNDED, GROUNDED]
    assert all("보강했어요" in b.get("expand_note", "") for b in batch)
    assert len(calls) <= 6  # 학생당 최대 3회
