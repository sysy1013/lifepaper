# -*- coding: utf-8 -*-
"""공통 전송 게이트(render_risk_gate)·자동 마스킹 끔·모두 지우기 AppTest."""
import os
from _st_compat import state_keys
_APP_PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")  # streamlit≥1.62: 상대경로는 호출 파일 기준

import pytest

from core.appkit import MODE_DRAFT

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 실제 키 형식이 아닌 테스트 전용 값
FAKE_KEY = "test-" + "not-a-real-key"
RISKY = "수원시 장안구 하천의 수질을 조사하고 결과를 정리함."


@pytest.fixture
def app():
    pytest.importorskip("streamlit.testing.v1")
    from streamlit.testing.v1 import AppTest

    old = os.getcwd()
    os.chdir(ROOT)
    try:
        at = AppTest.from_file(_APP_PY, default_timeout=60)
        at.secrets["GEMINI_API_KEY"] = FAKE_KEY
        at.session_state["auth_ok"] = True
        at.run()
        yield at
    finally:
        os.chdir(old)


def _btn(at, text):
    return next(b for b in at.button if text in str(b.label))


def _paste(at, text):
    method = next(r for r in at.radio if "붙여넣기" in r.options)
    method.set_value("붙여넣기").run()
    at.text_area(key="input_text").input(text).run()


def test_single_review_gate_unchanged(app):
    _paste(app, RISKY)
    assert _btn(app, "금지 표현 찾기").disabled
    app.checkbox(key="risk_ack").check().run()
    assert not _btn(app, "금지 표현 찾기").disabled


def test_pre_review_proofread_follows_review_gate(app):
    _paste(app, RISKY)
    assert _btn(app, "오탈자 검사 실행").disabled
    app.checkbox(key="risk_ack").check().run()
    assert not _btn(app, "오탈자 검사 실행").disabled


def test_auto_mask_off_forces_gate_even_without_risk(app):
    _paste(app, "실험 결과를 분석해 그래프로 정리함.")
    assert not _btn(app, "금지 표현 찾기").disabled
    app.toggle(key="auto_mask").set_value(False).run()
    assert any("자동 마스킹이 꺼져" in str(w.value) for w in app.warning)
    assert _btn(app, "금지 표현 찾기").disabled
    app.checkbox(key="risk_ack").check().run()
    assert not _btn(app, "금지 표현 찾기").disabled


def test_draft_generation_gate(app):
    mode = next(r for r in app.radio if MODE_DRAFT in r.options)
    mode.set_value(MODE_DRAFT).run()
    app.text_area(key="performance_text").input(RISKY).run()
    assert _btn(app, "초안 생성").disabled
    app.checkbox(key="risk_ack_draft").check().run()
    assert not _btn(app, "초안 생성").disabled


def test_draft_post_tools_are_gated(app):
    mode = next(r for r in app.radio if MODE_DRAFT in r.options)
    mode.set_value(MODE_DRAFT).run()
    app.session_state["draft_text"] = RISKY
    app.run()
    for label in ("피드백 반영하여 다시 쓰기", "품질 진단 실행", "오탈자 검사 실행", "목표 분량까지 늘리기"):
        # 짧은 초안 → 분량 버튼은 '늘리기' 하나만 보인다(라벨 변경, 게이트는 동일)
        assert _btn(app, label).disabled, label
    app.checkbox(key="risk_ack_refine").check().run()
    assert not _btn(app, "피드백 반영하여 다시 쓰기").disabled
    # 의도 변경(위험 확인 이어받기): 같은 학생·같은 위험 항목(지역명)은 한 번 확인하면 다른
    # 버튼도 다시 묻지 않는다(이전: 표면마다 따로 확인). 상세 불변식은 test_risk_ack_ledger.py.
    assert not _btn(app, "품질 진단 실행").disabled


def test_clear_all_removes_history_undo_and_cache(app):
    app.session_state["history"] = [{"time": "t", "label": "x", "content": "본문"}]
    app.session_state["_upload_text_cache"] = {("id", 1): "본문"}
    app.session_state["draft_text"] = "초안"
    app.run()
    app.button(key="clear_all").click().run()
    left = set(state_keys(app))
    assert "history" not in left or not app.session_state["history"]
    assert "_upload_text_cache" not in left
    assert not any(str(k).startswith(("_undo", "undo_")) for k in left)
    assert "draft_text" not in left


def test_public_pc_notice_visible(app):
    texts = [str(m.value) for m in app.markdown]
    assert any("탭을 닫아도 서버 메모리에 일정 시간 남을 수 있으니" in t for t in texts)
