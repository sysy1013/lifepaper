# -*- coding: utf-8 -*-
"""AppTest: 'AI 티 줄이기' 사이드바 토글·자동 적용 안내·'✍️ 어미 다듬기' 버튼(게이트·되돌리기).

Gemini 호출부는 모두 가짜 — 실제 API는 부르지 않는다.
"""
import os
_APP_PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")  # streamlit≥1.62: 상대경로는 호출 파일 기준

import pytest

from core.appkit import MODE_DRAFT

from core import gemini

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKE_KEY = "test-" + "not-a-real-key"
ACT = "학급 회의에서 청소 당번 규칙을 정리하고 시범 운영을 제안함."
REP = (
    "학급 회의에서 청소 당번 규칙 초안을 정리함. 반 전체 의견을 설문 2회로 수집함. "
    "의견이 갈리자 요일별 시범 운영을 제안함. 2주 뒤 결과를 다시 논의하도록 일정을 관리함. "
    "발표를 망설이던 태도에서 벗어나 회의 진행을 자청함."
)
GOOD = (
    "학급 회의에서 청소 당번 규칙 초안을 정리함. 반 전체 의견은 설문 2회로 모았음. "
    "의견이 갈리자 요일별 시범 운영을 제안했고 2주 뒤 결과를 다시 논의하도록 일정을 챙김. "
    "발표를 망설이던 태도에서 벗어나 회의 진행을 자청하는 변화가 드러남."
)
NOTE_OK = "어미 자동 다양화 적용됨 (같은 어미 5→1회 · AI 티 점수 28→0)"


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


def _ack_all(at):
    for cb in at.checkbox:
        if "이대로 AI에 보냅니다" in str(cb.label) and not cb.value:
            cb.check()
    at.run()


def _captions(at) -> str:
    return " ".join(str(c.value) for c in at.caption)


def _fake_polish(calls):
    def fake(text, api_key, *, limit_chars=None, custom_words=None, mask_map=None, **kw):
        calls.append({"text": text, "limit": limit_chars, "map": list(mask_map or [])})
        return {
            "text": GOOD,
            "changed": True,
            "before_stats": {},
            "after_stats": {},
            "note": NOTE_OK,
            "calls": 1,
            "reasons": [],
        }

    return fake


def _act_result(text=REP, note=""):
    return lambda *a, **k: {
        "text": text,
        "repaired": False,
        "violations": [],
        "notice": "안내 p.19",
        "endings_diversified": bool(note),
        "endings_note": note,
        "_auto": k.get("auto_diversify"),
    }


# ── 사이드바 토글 ──
def test_sidebar_toggle_default_on(make_app):
    at = make_app()
    tg = at.toggle(key="auto_polish")
    assert tg.value is True
    assert "문장 다듬기" in str(tg.label) and "AI 호출 1회 추가" in str(tg.label)


@pytest.mark.parametrize("on", [True, False])
def test_activity_passes_toggle(make_app, monkeypatch, on):
    seen = {}

    def fake(*a, **k):
        seen["auto"] = k.get("auto_diversify")
        return _act_result(GOOD, NOTE_OK if on else "")(*a, **k)

    monkeypatch.setattr(gemini, "generate_activity_draft_masked", fake)
    at = make_app()

    def go(at):
        if not on:
            at.toggle(key="auto_polish").set_value(False).run()
        _mode2(at)
        at.radio(key="act_sec_choice").set_value("자율·자치활동").run()
        at.text_area(key="act_sec_in_autonomy_activities").set_value(ACT).run()
        _btn(at, "초안 생성").click().run()

    _run(at, go)
    assert not at.exception
    assert seen["auto"] is on
    assert ("어미 자동 다양화 적용됨" in _captions(at)) is on


def test_activity_caption_when_skipped(make_app, monkeypatch):
    monkeypatch.setattr(
        gemini, "generate_activity_draft_masked", _act_result(REP, "어미 자동 다양화 생략(검증 실패)")
    )
    at = make_app()

    def go(at):
        _mode2(at)
        at.radio(key="act_sec_choice").set_value("자율·자치활동").run()
        at.text_area(key="act_sec_in_autonomy_activities").set_value(ACT).run()
        _btn(at, "초안 생성").click().run()

    _run(at, go)
    assert not at.exception
    assert "생략(검증 실패)" in _captions(at)


# ── 수동 '🔗 문장 이어 다듬기' (창체) ──
def test_activity_manual_polish_with_undo(make_app, monkeypatch):
    monkeypatch.setattr(gemini, "generate_activity_draft_masked", _act_result(REP, ""))
    calls = []
    monkeypatch.setattr(gemini, "polish_natural", _fake_polish(calls))
    at = make_app()

    def go(at):
        _mode2(at)
        at.radio(key="act_sec_choice").set_value("자율·자치활동").run()
        at.text_area(key="act_sec_in_autonomy_activities").set_value(ACT).run()
        _btn(at, "초안 생성").click().run()
        _btn(at, "문장 이어 다듬기").click().run()

    _run(at, go)
    assert not at.exception
    assert calls and calls[0]["text"] == REP and calls[0]["limit"] == 500
    assert at.session_state["act_sec_draft_text_autonomy"] == GOOD
    assert at.text_area(key="act_sec_edit_autonomy").value == GOOD
    assert "어미 자동 다양화 적용됨" in _captions(at)

    _run(at, lambda a: _btn(a, "되돌리기").click().run())
    assert at.session_state["act_sec_draft_text_autonomy"] == REP


def test_activity_manual_polish_risk_gate(make_app, monkeypatch):
    risky = "수원시 장안구 하천 정화 활동을 계획함. " + REP
    monkeypatch.setattr(gemini, "generate_activity_draft_masked", _act_result(risky, ""))
    calls = []
    monkeypatch.setattr(gemini, "polish_natural", _fake_polish(calls))
    at = make_app()

    def go(at):
        _mode2(at)
        at.radio(key="act_sec_choice").set_value("자율·자치활동").run()
        at.text_area(key="act_sec_in_autonomy_activities").set_value(ACT).run()
        _btn(at, "초안 생성").click().run()
        assert _btn(at, "문장 이어 다듬기").disabled
        at.checkbox(key="act_sec_autonomy_polish_risk_ack").check().run()
        assert not _btn(at, "문장 이어 다듬기").disabled

    _run(at, go)
    assert not at.exception
    assert not calls


def test_activity_manual_polish_error_is_safe(make_app, monkeypatch):
    monkeypatch.setattr(gemini, "generate_activity_draft_masked", _act_result(REP, ""))

    def boom(*a, **k):
        raise ConnectionError("network down")

    monkeypatch.setattr(gemini, "polish_natural", boom)
    at = make_app()

    def go(at):
        _mode2(at)
        at.radio(key="act_sec_choice").set_value("자율·자치활동").run()
        at.text_area(key="act_sec_in_autonomy_activities").set_value(ACT).run()
        _btn(at, "초안 생성").click().run()
        _btn(at, "문장 이어 다듬기").click().run()

    _run(at, go)
    assert not at.exception
    assert "AI 응답을 받지 못했어요" in " ".join(str(e.value) for e in at.error)
    assert at.session_state["act_sec_draft_text_autonomy"] == REP


# ── 교과 세특: 단일·2버전·일괄 자동 적용 + 수동 버튼 ──
def _gen_seteuk(at, dual=False, toggle=True):
    if not toggle:
        at.toggle(key="auto_polish").set_value(False).run()
    _mode2(at)
    at.text_input(key="major").input("통계학과").run()
    at.text_area(key="performance_text").input("잔반 데이터를 분석함.").run()
    if dual:
        at.toggle(key="dual_draft").set_value(True).run()
    _ack_all(at)
    _btn(at, "초안 생성").click().run()


def test_seteuk_single_auto(make_app, monkeypatch):
    monkeypatch.setattr(gemini, "generate_draft_with_gemini", lambda *a, **k: REP)
    calls = []
    monkeypatch.setattr(gemini, "polish_natural", _fake_polish(calls))
    at = make_app()
    _run(at, _gen_seteuk)
    assert not at.exception
    assert len(calls) == 1 and calls[0]["text"] == REP and calls[0]["limit"] == 500
    assert at.session_state["draft_text"] == GOOD
    assert "어미 자동 다양화 적용됨" in _captions(at)


def test_seteuk_single_toggle_off(make_app, monkeypatch):
    monkeypatch.setattr(gemini, "generate_draft_with_gemini", lambda *a, **k: REP)
    calls = []
    monkeypatch.setattr(gemini, "polish_natural", _fake_polish(calls))
    at = make_app()
    _run(at, lambda a: _gen_seteuk(a, toggle=False))
    assert not at.exception
    assert not calls and at.session_state["draft_text"] == REP
    assert "어미 자동 다양화" not in _captions(at)


def test_seteuk_dual_auto(make_app, monkeypatch):
    monkeypatch.setattr(gemini, "generate_draft_with_gemini", lambda *a, **k: REP)
    calls = []
    monkeypatch.setattr(gemini, "polish_natural", _fake_polish(calls))
    at = make_app()
    _run(at, lambda a: _gen_seteuk(a, dual=True))
    assert not at.exception
    assert len(calls) == 2
    assert at.session_state["draft_variants"] == [GOOD, GOOD]
    assert _captions(at).count("어미 자동 다양화 적용됨") >= 2


def test_seteuk_batch_auto(make_app, monkeypatch):
    monkeypatch.setattr(gemini, "generate_draft_with_gemini", lambda *a, **k: REP)
    calls = []
    monkeypatch.setattr(gemini, "polish_natural", _fake_polish(calls))
    at = make_app()

    def go(at):
        _mode2(at)
        at.text_area(key="performance_text").input("잔반 데이터를 분석함.").run()
        at.file_uploader(key="eval_files").set_value(
            [("a.txt", "자기평가 a".encode(), "text/plain"), ("b.txt", "자기평가 b".encode(), "text/plain")]
        ).run()
        _ack_all(at)
        _btn(at, "초안 생성").click().run()

    _run(at, go)
    assert not at.exception
    assert len(calls) == 2
    batch = at.session_state["batch_drafts"]
    assert [b["draft"] for b in batch] == [GOOD, GOOD]
    assert all(b["polish_note"] == NOTE_OK for b in batch)


def test_seteuk_manual_polish_and_undo_and_clear(make_app, monkeypatch):
    monkeypatch.setattr(gemini, "generate_draft_with_gemini", lambda *a, **k: REP)
    calls = []
    monkeypatch.setattr(gemini, "polish_natural", _fake_polish(calls))
    at = make_app()

    def go(at):
        _gen_seteuk(at, toggle=False)
        assert not calls
        _btn(at, "문장 이어 다듬기").click().run()

    _run(at, go)
    assert not at.exception
    assert len(calls) == 1 and at.session_state["draft_text"] == GOOD
    assert at.session_state["draft_manual_polish_note"] == NOTE_OK
    _run(at, lambda a: _btn(a, "되돌리기").click().run())
    assert at.session_state["draft_text"] == REP

    _run(at, lambda a: a.button(key="clear_all").click().run())
    assert not at.exception
    for k in ("draft_text", "draft_manual_polish_note", "draft_polish_note"):
        assert k not in at.session_state
    assert at.toggle(key="auto_polish").value is True
