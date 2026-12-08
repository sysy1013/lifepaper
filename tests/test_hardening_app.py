# -*- coding: utf-8 -*-
"""AppTest: 암호 fail-closed·실패 제한, 세션 모델 전달, 편집칸 동기화, 일괄 조기 중단,
빈 파일 오류, 모드 전환 입력 보존. Gemini는 모두 가짜(실제 API 호출 없음)."""
import os
from _st_compat import state_keys
_APP_PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")  # streamlit≥1.62: 상대경로는 호출 파일 기준

import pytest

from core import gemini
from core.appkit import DRAFT_EDIT_LABEL, MODE_DRAFT, MODE_KEY, MODE_REVIEW

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKE_KEY = "test-" + "not-a-real-key"


def _in_root(fn):
    old = os.getcwd()
    os.chdir(ROOT)
    try:
        return fn()
    finally:
        os.chdir(old)


def _new(auth=True, password=None, key=FAKE_KEY):
    pytest.importorskip("streamlit.testing.v1")
    from streamlit.testing.v1 import AppTest

    def go():
        at = AppTest.from_file(_APP_PY, default_timeout=120)
        at.secrets["GEMINI_API_KEY"] = key
        if password is not None:
            at.secrets["APP_PASSWORD"] = password
        if auth:
            at.session_state["auth_ok"] = True
        at.run()
        return at

    return _in_root(go)


def _run(at, fn):
    return _in_root(lambda: fn(at))


def _btn(at, text):
    return next(b for b in at.button if text in str(b.label))


def _ack_all(at):
    for cb in at.checkbox:
        if "이대로 AI에 보냅니다" in str(cb.label) and not cb.value:
            cb.check()
    at.run()


# ── SEC1 ──
def test_password_fail_closed_when_required(monkeypatch):
    monkeypatch.setenv("LP_REQUIRE_AUTH", "1")
    at = _new(auth=False, password="")
    assert not at.exception
    assert any("관리자 설정 필요" in str(e.value) for e in at.error)
    assert not any(MODE_DRAFT in r.options for r in at.radio)


def test_password_open_locally_without_password(monkeypatch):
    monkeypatch.delenv("LP_REQUIRE_AUTH", raising=False)
    at = _new(auth=False, password="")
    assert not at.exception
    assert any(MODE_DRAFT in r.options for r in at.radio)


def test_password_wrong_then_right(monkeypatch):
    monkeypatch.delenv("LP_REQUIRE_AUTH", raising=False)
    at = _new(auth=False, password="pw-" + "correct")
    _run(at, lambda a: a.text_input(key="app_password_input").input("wrong").run())
    assert any("올바르지 않습니다" in str(e.value) for e in at.error)
    assert at.session_state["_auth_limiter"]["fails"] == 1
    assert not at.session_state["app_password_input"]  # 입력값을 남기지 않음
    _run(at, lambda a: a.text_input(key="app_password_input").input("pw-" + "correct").run())
    assert not at.exception
    assert at.session_state["auth_ok"] is True
    assert "app_password_input" not in state_keys(at)
    assert any(MODE_DRAFT in r.options for r in at.radio)
    # h1 헤더는 한 번만
    h1 = [m for m in at.markdown if '<h1 class="lp-hero-title"' in str(m.value)]
    assert len(h1) == 1


# ── SEC3 ──
def test_session_model_passed_to_gemini(monkeypatch):
    seen = []

    def fake_review(text, major, key, words, mask_map, **kw):
        seen.append(kw.get("model"))
        return []

    monkeypatch.setattr(gemini, "review_text_masked", fake_review)
    at = _new()
    choice = list(gemini.MODEL_CHOICES)[-1]

    def go(at):
        at.sidebar.selectbox(key="model_choice").set_value(choice).run()
        at.radio(key="review_input_method").set_value("붙여넣기").run()
        at.text_area(key="input_text").input("실험 결과를 정리함.").run()
        _ack_all(at)
        _btn(at, "금지 표현 찾기").click().run()

    _run(at, go)
    assert not at.exception
    assert seen and seen[-1] == gemini.MODEL_CHOICES[choice]
    assert at.session_state["model_name"] == gemini.MODEL_CHOICES[choice]


# ── BUG1 ──
def test_mode_switch_keeps_inputs():
    at = _new()

    def go(at):
        at.radio(key="review_input_method").set_value("붙여넣기").run()
        at.text_area(key="input_text").input("보존될 본문").run()
        at.radio(key=MODE_KEY).set_value(MODE_DRAFT).run()
        at.text_area(key="performance_text").input("수행평가 메모").run()
        at.radio(key=MODE_KEY).set_value(MODE_REVIEW).run()
        assert at.text_area(key="input_text").value == "보존될 본문"
        at.radio(key=MODE_KEY).set_value(MODE_DRAFT).run()
        assert at.text_area(key="performance_text").value == "수행평가 메모"

    _run(at, go)
    assert not at.exception


# ── BUG3 ──
def test_draft_textarea_edits_propagate():
    at = _new()

    def go(at):
        at.radio(key=MODE_KEY).set_value(MODE_DRAFT).run()
        at.session_state["draft_text"] = "원래 초안을 작성함."
        at.run()
        ta = at.text_area(key="draft_edit")
        assert ta.label == DRAFT_EDIT_LABEL
        ta.input("교사가 고친 초안임.").run()

    _run(at, go)
    assert not at.exception
    assert at.session_state["draft_text"] == "교사가 고친 초안임."


# ── SEC4: 일괄 조기 중단 ──
def test_batch_draft_aborts_on_credit_error(monkeypatch):
    calls = []

    def boom(*a, **k):
        calls.append(1)
        raise gemini.GeminiCreditError("credit exhausted")

    monkeypatch.setattr(gemini, "generate_draft_with_gemini", boom)
    at = _new()

    def go(at):
        at.radio(key=MODE_KEY).set_value(MODE_DRAFT).run()
        at.text_area(key="performance_text").input("잔반 데이터를 분석함.").run()
        files = [(f"s{i}.txt", f"자기평가 {i}".encode(), "text/plain") for i in range(10)]
        at.file_uploader(key="eval_files").set_value(files).run()
        _ack_all(at)
        _btn(at, "초안 생성").click().run()

    _run(at, go)
    assert not at.exception
    batch = at.session_state["batch_drafts"]
    assert len(batch) == 10 and all(b["error"] for b in batch)
    assert len(calls) <= 4  # 동시 작업 수(BATCH_WORKERS) 이하만 실제 호출
    assert any("조기 중단" in str(w.value) for w in at.warning)


# ── SEC5: 빈 파일 ──
def test_empty_file_marked_error(monkeypatch):
    monkeypatch.setattr(gemini, "analyze_with_gemini", lambda *a, **k: [])
    at = _new()

    def go(at):
        at.file_uploader(key="review_files").set_value(
            [
                ("a.txt", "실험 결과를 그래프로 정리함.".encode(), "text/plain"),
                ("b.txt", b"   ", "text/plain"),
            ]
        ).run()
        _ack_all(at)
        _btn(at, "금지 표현 찾기").click().run()

    _run(at, go)
    assert not at.exception
    b = next(x for x in at.session_state["batch_review"] if x["name"] == "b")
    assert b["error"] == "빈 파일"
    assert any("빈 파일" in str(e.value) for e in at.error)
