# -*- coding: utf-8 -*-
"""AppTest: 문구·신뢰·정보 구조(IA) 개편 회귀 테스트.

- 첫 사용 빈 상태 카드의 '예시 문장으로 체험하기'가 붙여넣기 칸을 채우는지
- 찾은 항목이 없을 때 '보장 아님' 안내가 보이는지
- 근거·심사 기준·AI 판단 안내 문구가 있는지
- 이미지 동의 체크박스가 항상 보이고 실행을 막는지
- 모드 라디오 라벨을 숨겨도 key='mode'로 찾고 바꿀 수 있는지
실제 API는 부르지 않는다(core.gemini.analyze_with_gemini를 가짜로 바꿈).
"""
import os
_APP_PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")  # streamlit≥1.62: 상대경로는 호출 파일 기준

import pytest

from core import gemini
from core.appkit import MODE_GUIDE, MODE_KEY, MODE_OPTIONS

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 실제 키 형식이 아닌 테스트 전용 값
FAKE_KEY = "test-" + "not-a-real-key"
CLEAN = "실험 결과를 분석해 그래프로 정리함."
RISKY_RULE = "TOEIC 900점을 취득하고 실험 결과를 정리함."


def _in_root(fn):
    old = os.getcwd()
    os.chdir(ROOT)
    try:
        return fn()
    finally:
        os.chdir(old)


@pytest.fixture
def make_app(monkeypatch):
    pytest.importorskip("streamlit.testing.v1")
    from streamlit.testing.v1 import AppTest

    monkeypatch.setattr(gemini, "analyze_with_gemini", lambda *a, **k: [])

    def make(key=FAKE_KEY, paid=None):
        def go():
            at = AppTest.from_file(_APP_PY, default_timeout=120)
            at.secrets["GEMINI_API_KEY"] = key
            at.secrets["PAID_KEY"] = bool(paid)
            at.session_state["auth_ok"] = True
            at.run()
            return at

        return _in_root(go)

    return make


def _btn(at, text):
    return next(b for b in at.button if text in str(b.label))


def _texts(at, *colls) -> str:
    out = []
    for name in colls:
        out += [str(e.value) for e in getattr(at, name)]
    return "\n".join(out)


def _paste_and_run(at, text):
    def go():
        at.radio(key="review_input_method").set_value("붙여넣기").run()
        at.text_area(key="input_text").input(text).run()
        _btn(at, "금지 표현 찾기").click().run()

    _in_root(go)


# ── 1. 빈 상태 카드 · 예시 문장 ──
def test_empty_state_example_fills_textarea(make_app):
    at = make_app()
    assert any("① 붙여넣기/파일" in str(m.value) for m in at.markdown)
    _in_root(lambda: at.button(key="btn_try_example").click().run())
    assert not at.exception
    assert at.radio(key="review_input_method").value == "붙여넣기"
    val = at.text_area(key="input_text").value
    assert val and "TOEIC" in val
    # 입력이 생기면 빈 상태 카드는 사라진다
    assert not any(b.key == "btn_try_example" for b in at.button)


# ── 2. 찾은 항목 없음 안내 ──
def test_no_findings_message(make_app):
    at = make_app()
    _paste_and_run(at, CLEAN)
    assert not at.exception
    ok = _texts(at, "success")
    assert "규칙·AI 점검에서 찾은 항목이 없습니다" in ok
    assert "보장은 아니니" in ok and "교사가 확인" in ok
    # 결과 요약 줄(지표)이 맨 위에 있다
    labels = [str(m.label) for m in at.metric]
    assert "위반" in labels and "확인 필요" in labels and "오탈자" in labels


# ── 3. 근거·심사 기준·AI 판단 안내 ──
def test_source_and_criteria_copy_present(make_app):
    at = make_app()
    md = _texts(at, "markdown")
    assert "심사 기준 (" in md
    try:
        from core import rules  # noqa: F401

        has_core_criteria = any(
            hasattr(__import__(m, fromlist=["x"]), "REVIEW_CRITERIA")
            for m in ("core.rules", "core.rulebook", "core.report", "core.review")
        )
    except Exception:
        has_core_criteria = False
    if not has_core_criteria:
        assert "심사 기준 (9가지)" in md and "MOOC" in md and "p.118·149" in md
    assert any("⚙️ 고급 설정" in str(e.label) for e in at.expander)

    _paste_and_run(at, RISKY_RULE)
    assert not at.exception
    caps = _texts(at, "caption")
    assert "'AI 판단' 행은" in caps and "쪽수" in caps
    assert "기재요령" in caps  # RULES_BASIS_LABEL


def test_paid_key_notice_is_conditional(make_app):
    at = make_app(paid=False)
    md = _texts(at, "markdown")
    assert "관리자에게 키 유형 확인" in md and "결제 활성(유료) 키" not in md
    at2 = make_app(paid=True)
    assert "결제 활성(유료) 키" in _texts(at2, "markdown")


def test_no_key_message_has_no_secrets_path(make_app):
    at = make_app(key="")
    errs = _texts(at, "error")
    assert "AI 기능이 꺼져 있습니다. 관리자에게 문의해 주세요." in errs
    assert "secrets.toml" not in errs


# ── 4. 이미지 동의 체크박스 (항상 보이고 실행을 막음) ──
def test_image_consent_checkbox_present_and_gating(make_app):
    at = make_app()
    _in_root(lambda: at.radio(key="review_input_method").set_value("화면 캡처·사진으로 넣기").run())
    assert not at.exception
    cb = at.checkbox(key="image_consent")
    assert cb.value is False
    assert "가려지지 않아요" in _texts(at, "warning")
    assert any(str(e.label) == "자세히" for e in at.expander)
    assert at.button(key="btn_transcribe").disabled
    assert at.file_uploader(key="image_files").disabled
    assert "먼저 1단계에 체크해 주세요" in _texts(at, "info")

    _in_root(lambda: at.checkbox(key="image_consent").check().run())
    assert at.checkbox(key="image_consent").value is True
    assert "먼저 1단계에 체크해 주세요" not in _texts(at, "info")
    # 이미지가 없으면 동의해도 실행할 수 없다
    assert at.button(key="btn_transcribe").disabled


# ── 5. 모드 라디오: 라벨 숨김 + key로 접근 ──
def test_mode_radio_hidden_label_addressable_by_key(make_app):
    at = make_app()
    r = at.radio(key=MODE_KEY)
    assert list(r.options) == list(MODE_OPTIONS)
    vis = r.proto.label_visibility
    assert vis.DESCRIPTOR.fields_by_name["value"].enum_type.values_by_number[
        vis.value
    ].name == "COLLAPSED"
    _in_root(lambda: r.set_value(MODE_GUIDE).run())
    assert not at.exception
    md = _texts(at, "markdown")
    assert "스캔본은" in md and "철자가 같은 표현만" in md and "상한 이내가 될 때까지 재시도" in md
