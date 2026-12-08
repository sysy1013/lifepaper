# -*- coding: utf-8 -*-
"""AppTest: 세션 누적 비용이 초안 생성 직후 같은 실행에서 사이드바에 보이는지, 사고 설정 재시도 안내,
세특 초안 결과의 AI 티 점검(입력 원문·진로 연결).

Gemini 호출부는 모두 가짜 — 실제 API는 부르지 않는다. 가짜 함수가 core.gemini의 사용량 기록 함수를
직접 불러 app의 track_usage 장부에 토큰이 쌓이게 한다.
"""
import os

import pytest

from core import gemini
from core.appkit import MODE_DRAFT

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_APP_PY = os.path.join(ROOT, "app.py")
FAKE_KEY = "test-" + "not-a-real-key"
COST_LINE = "이번 세션 AI 사용 비용"

PERF = "산과 염기의 중화 반응 실험에서 지시약 색 변화로 당량점을 찾고 오차 원인을 분석함."
DRAFT = (
    "산과 염기의 중화 반응 실험에서 지시약 색 변화를 관찰하여 당량점을 찾아냄. "
    "색이 변하는 시점을 파악하여 당량점을 결정하고 이를 바탕으로 오차 원인을 되짚어 분석함. "
    "실험 결과를 정리하고 이를 바탕으로 얻은 결과 데이터를 친구들에게 설명함."
)


class _Meta:
    prompt_token_count = 1000
    candidates_token_count = 200
    thoughts_token_count = 300
    total_token_count = 1500
    cached_content_token_count = 0


class _Resp:
    usage_metadata = _Meta()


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


def _fake_draft(fallback: bool):
    def fake(*a, **k):
        gemini._record_usage("gemini-3.6-flash", _Resp())
        if fallback:
            gemini._record_thinking_fallback("gemini-3.6-flash")
        return DRAFT

    return fake


def _sidebar_captions(at) -> str:
    return " ".join(str(c.value) for c in at.sidebar.caption)


def _gen(at):
    at.toggle(key="auto_polish").set_value(False).run()
    mode = next(r for r in at.radio if MODE_DRAFT in r.options)
    mode.set_value(MODE_DRAFT).run()
    at.text_input(key="major").input("화학공학과").run()
    at.text_area(key="performance_text").input(PERF).run()
    for cb in at.checkbox:
        if "이대로 AI에 보냅니다" in str(cb.label) and not cb.value:
            cb.check()
    at.run()
    assert COST_LINE not in _sidebar_captions(at)  # 호출 전에는 비용 줄 없음
    next(b for b in at.button if "초안 생성" in str(b.label)).click().run()


@pytest.mark.parametrize("fallback", [False, True])
def test_cost_visible_same_run_after_draft(make_app, monkeypatch, fallback):
    monkeypatch.setattr(gemini, "generate_draft_with_gemini", _fake_draft(fallback))
    at = make_app()
    _in_root(lambda: _gen(at))
    assert not at.exception
    assert at.session_state["draft_text"] == DRAFT
    side = _sidebar_captions(at)
    # 생성 버튼을 누른 바로 그 실행에서 사이드바에 비용 줄이 보인다(st.rerun 없이).
    assert COST_LINE in side
    assert ("설정 없이 다시 시도됨" in side) is fallback


def test_seteuk_ai_tell_uses_inputs(make_app, monkeypatch):
    monkeypatch.setattr(gemini, "generate_draft_with_gemini", _fake_draft(False))
    at = make_app()
    _in_root(lambda: _gen(at))
    assert not at.exception
    exp = [e for e in at.expander if "AI 티 점검" in str(e.label)]
    assert exp, "세특 초안 결과에 AI 티 점검 펼침이 없음"
    body = " ".join(str(m.value) for m in exp[0].markdown)
    assert "당량점" in body  # 이웃 문장 명사 반복
    assert "바탕으로" in body  # '바탕으로' 2회
