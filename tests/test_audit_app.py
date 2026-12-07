# -*- coding: utf-8 -*-
"""AppTest: 분량 맞추기(실측·상한 보장)·버튼 상태 안내·자기평가서/수행평가 이미지 입력.

Gemini 호출부(core.gemini.*)는 모두 가짜로 바꿔 실제 API는 부르지 않는다.
"""
import io
import os
from _st_compat import state_keys
_APP_PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")  # streamlit≥1.62: 상대경로는 호출 파일 기준

import pytest

from core.appkit import MODE_DRAFT

from core import gemini
from core.rules import neis_bytes

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKE_KEY = "test-" + "not-a-real-key"
SENT = "실험 결과를 분석하여 그래프로 정리하고 개선 방안을 발표함."
LONG = " ".join(f"{i}차 활동에서 {SENT}" for i in range(40))  # 세특 500자/1500B 초과
RISKY = "수원시 장안구 하천의 수질을 조사하고 결과를 정리함."


def _png() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (40, 20), "white").save(buf, format="PNG")
    return buf.getvalue()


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

    def make(key=FAKE_KEY):
        def go():
            at = AppTest.from_file(_APP_PY, default_timeout=120)
            # 빈 키도 명시적으로 넣어 로컬 secrets.toml의 실제 키가 쓰이지 않게 한다.
            at.secrets["GEMINI_API_KEY"] = key
            at.session_state["auth_ok"] = True
            at.run()
            return at

        return _in_root(go)

    return make


def _run(at, fn):
    return _in_root(lambda: fn(at))


def _btn(at, text):
    return next(b for b in at.button if text in str(b.label))


def _captions(at) -> str:
    return " ".join(str(c.value) for c in at.caption)


def _mode2(at):
    mode = next(r for r in at.radio if MODE_DRAFT in r.options)
    mode.set_value(MODE_DRAFT).run()


def _ack_all(at):
    """현재 화면의 위험 신호 확인 체크를 모두 켠다(게이트 대상 본문이 있을 때)."""
    for cb in at.checkbox:
        if "위험 신호를 확인했고" in str(cb.label) and not cb.value:
            cb.check()
    at.run()


# ── 단일 분량 맞추기 ──
def test_single_adjust_bytes_never_exceeds_limit(make_app, monkeypatch):
    calls = []

    def fake_adjust(text, target, api_key, **kw):
        calls.append(target)
        return text  # 전혀 못 줄이는 AI

    monkeypatch.setattr(gemini, "adjust_length_with_gemini", fake_adjust)
    at = make_app()

    def go(at):
        at.radio(key="len_unit").set_value("NEIS 바이트 (한글 3B)").run()
        _mode2(at)
        at.session_state["draft_text"] = LONG
        at.run()
        # 화면 맨 위 분량 기준(바이트 · 세특 500자 = 1500B)이 기본 목표가 되고 별도 기준 라디오는 없다.
        assert at.number_input(key="len_b_draft").value == 1500
        assert not any(r.key == "unit_draft" for r in at.radio)
        _ack_all(at)
        _btn(at, "목표 분량으로 줄이기").click().run()  # 초과 → 줄이기 버튼만 보임(라벨 변경)

    _run(at, go)
    assert not at.exception
    assert len(calls) == 3  # 실측 후 재시도
    out = at.session_state["draft_text"]
    assert neis_bytes(out) <= 1500 and out.endswith(".")
    assert LONG.startswith(out)  # 문장 경계에서 덜어냄(지어내지 않음)
    msgs = " ".join(str(s.value) for s in at.success)
    assert "목표 1,500B → 결과" in msgs and "✓" in msgs
    assert any("되돌리기" in str(b.label) for b in at.button)


def test_single_adjust_default_follows_item_chars(make_app):
    at = make_app()

    def go(at):
        _mode2(at)
        at.session_state["draft_text"] = LONG
        at.run()
        assert at.number_input(key="len_draft").value == 500
        # 창체 항목을 고르면 전용 작성 화면으로 바뀌고 그 한도(2026 진로 500자)를 따른다.
        at.radio(key="act_sec_choice").set_value("진로활동").run()
        assert at.session_state["neis_item"] == "진로활동 (500자)"
        at.session_state["act_sec_draft_text_career"] = LONG
        at.run()
        assert at.number_input(key="len_act_sec_career").value == 500

    _run(at, go)
    assert not at.exception


def test_single_adjust_error_is_shown(make_app, monkeypatch):
    def boom(*a, **k):
        raise ConnectionError("network down")

    monkeypatch.setattr(gemini, "adjust_length_with_gemini", boom)
    at = make_app()

    def go(at):
        _mode2(at)
        at.session_state["draft_text"] = LONG
        at.run()
        _ack_all(at)
        _btn(at, "목표 분량으로 줄이기").click().run()  # 초과 → 줄이기 버튼만 보임(라벨 변경)

    _run(at, go)
    assert not at.exception
    assert any("분량 조절 실패" in str(e.value) for e in at.error)
    assert at.session_state["draft_text"] == LONG


# ── 일괄 분량 맞추기 (검토 모드) ──
def test_batch_review_bulk_fit_updates_table_and_textarea(make_app, monkeypatch):
    monkeypatch.setattr(gemini, "analyze_with_gemini", lambda *a, **k: [])
    monkeypatch.setattr(
        gemini, "adjust_length_with_gemini", lambda text, target, key, **kw: text[: target]
    )
    at = make_app()

    def go(at):
        method = next(
            r for r in at.radio if any(str(o).startswith("파일 올리기") for o in r.options)
        )
        method.set_value(next(o for o in method.options if str(o).startswith("파일 올리기"))).run()
        at.file_uploader(key="review_files").set_value(
            [
                ("a.txt", LONG.encode("utf-8"), "text/plain"),
                ("b.txt", "실험 결과를 그래프로 정리함.".encode("utf-8"), "text/plain"),
            ]
        ).run()
        _ack_all(at)
        _btn(at, "금지 표현 찾기").click().run()
        _ack_all(at)
        btn = _btn(at, "분량 초과 학생 일괄 맞추기 (1명)")
        assert not btn.disabled
        btn.click().run()

    _run(at, go)
    assert not at.exception
    a = next(b for b in at.session_state["batch_review"] if b["name"] == "a")
    assert len(a["revised"]) <= 500 and a["length_note"]
    # 요약표가 수정본 기준으로 다시 계산되어 '이내'로 바뀐다(예전엔 원문 기준이라 그대로였다).
    df = at.dataframe[0].value
    assert "분량 본문" in df.columns
    assert df.loc[df["학생(파일명)"] == "a", "분량"].iloc[0] == "이내"
    # key가 있는 수정본 text_area도 새 값을 보여 준다.
    assert at.text_area(key="batch_revised_a").value == a["revised"]
    assert any("일괄 맞추기 되돌리기" in str(b.label) for b in at.button)
    _run(at, lambda at: _btn(at, "일괄 맞추기 되돌리기").click().run())
    a = next(b for b in at.session_state["batch_review"] if b["name"] == "a")
    assert "revised" not in a


# ── 버튼 옆 상태 안내 ──
def test_gate_reason_next_to_disabled_button(make_app):
    at = make_app()

    def go(at):
        method = next(r for r in at.radio if "붙여넣기" in r.options)
        method.set_value("붙여넣기").run()
        at.text_area(key="input_text").input(RISKY).run()

    _run(at, go)
    assert _btn(at, "금지 표현 찾기").disabled
    assert "위험 신호 확인 체크 필요" in _captions(at)


def test_no_key_status_and_rules_only_review(make_app, monkeypatch):
    def must_not_call(*a, **k):
        raise AssertionError("Gemini must not be called without a key")

    monkeypatch.setattr(gemini, "analyze_with_gemini", must_not_call)
    at = make_app(key="")

    def go(at):
        method = next(r for r in at.radio if "붙여넣기" in r.options)
        method.set_value("붙여넣기").run()
        at.text_area(key="input_text").input("TOEIC 900점을 취득함.").run()
        assert "AI 키 없음" in _captions(at)
        _ack_all(at)
        _btn(at, "금지 표현 찾기").click().run()

    _run(at, go)
    assert not at.exception
    res = at.session_state["review_result"]
    assert res["ai_ok"] is False and res["findings"]


def test_key_error_status_shown_after_auth_failure(make_app, monkeypatch):
    def boom(*a, **k):
        raise PermissionError("401 UNAUTHENTICATED")

    monkeypatch.setattr(gemini, "analyze_with_gemini", boom)
    at = make_app()

    def go(at):
        method = next(r for r in at.radio if "붙여넣기" in r.options)
        method.set_value("붙여넣기").run()
        at.text_area(key="input_text").input("실험 결과를 정리함.").run()
        assert "AI 키 오류" not in _captions(at)
        _btn(at, "금지 표현 찾기").click().run()

    _run(at, go)
    assert not at.exception
    assert "AI 키 오류 — 관리자 확인" in _captions(at)


# ── 자기평가서 이미지 입력 ──
def test_self_eval_image_feeds_draft(make_app, monkeypatch):
    seen = {}
    monkeypatch.setattr(
        gemini, "transcribe_images_with_gemini", lambda parts, key, **kw: "자기평가: 데이터 분석 탐구를 함."
    )

    def fake_draft(*a, **k):
        seen["self_eval"] = a[3]
        return "데이터 분석 탐구를 수행함."

    monkeypatch.setattr(gemini, "generate_draft_with_gemini", fake_draft)
    at = make_app()

    def go(at):
        _mode2(at)
        at.radio(key="eval_input_method").set_value("이미지로 읽기").run()
        assert _btn(at, "텍스트로 옮기기").disabled  # 동의 전
        assert "Win+Shift+S" in _captions(at)
        at.checkbox(key="eval_image_consent").check().run()
        at.file_uploader(key="eval_image_files").set_value(("e.png", _png(), "image/png")).run()
        _btn(at, "텍스트로 옮기기").click().run()
        assert at.text_area(key="eval_image_transcript").value.startswith("자기평가")
        at.text_area(key="eval_image_transcript").input("자기평가: 데이터 분석 탐구를 함. 교사 수정").run()
        at.text_input(key="major").input("통계학과").run()
        _ack_all(at)
        _btn(at, "초안 생성").click().run()

    _run(at, go)
    assert not at.exception
    assert any("읽어 낸 글을 자기평가서로" in str(s.value) for s in at.success)
    assert "교사 수정" in seen["self_eval"]  # 편집한 전사본이 초안 경로로 간다
    assert at.session_state["draft_text"]
    # 모두 지우기로 이미지 관련 세션 키가 사라진다.
    _run(at, lambda at: at.button(key="clear_all").click().run())
    for k in ("eval_image_transcript", "eval_image_previews", "_image_parts_cache"):
        assert k not in state_keys(at)


def test_self_eval_image_transcribe_failure(make_app, monkeypatch):
    def boom(*a, **k):
        raise ConnectionError("down")

    monkeypatch.setattr(gemini, "transcribe_images_with_gemini", boom)
    at = make_app()

    def go(at):
        _mode2(at)
        at.radio(key="eval_input_method").set_value("이미지로 읽기").run()
        at.checkbox(key="eval_image_consent").check().run()
        at.file_uploader(key="eval_image_files").set_value(("e.png", _png(), "image/png")).run()
        _btn(at, "텍스트로 옮기기").click().run()

    _run(at, go)
    assert not at.exception
    assert any("AI 응답을 받지 못했어요" in str(e.value) for e in at.error)
    assert "eval_image_transcript" not in state_keys(at)


def test_activity_image_summary(make_app, monkeypatch):
    monkeypatch.setattr(
        gemini,
        "transcribe_images_with_gemini",
        lambda parts, key, **kw: "보고서: 급식 잔반량 데이터를 수집하고 표로 정리한 뒤 캠페인을 제안함.",
    )
    monkeypatch.setattr(
        gemini, "summarize_activity_with_gemini", lambda text, key, subject="", **kw: "요약: 잔반 분석"
    )
    at = make_app()

    def go(at):
        _mode2(at)
        at.radio(key="activity_input_method").set_value("이미지로 읽기").run()
        assert _btn(at, "요약 만들기").disabled
        at.checkbox(key="act_image_consent").check().run()
        at.file_uploader(key="act_image_files").set_value(("r.png", _png(), "image/png")).run()
        at.button(key="btn_act_transcribe").click().run()
        _ack_all(at)
        btn = _btn(at, "요약 만들기")
        assert not btn.disabled
        btn.click().run()

    _run(at, go)
    assert not at.exception
    assert at.session_state["activity_summary"] == "요약: 잔반 분석"


def test_mode1_image_keys_unchanged(make_app, monkeypatch):
    monkeypatch.setattr(gemini, "transcribe_images_with_gemini", lambda parts, key, **kw: "정보: 본문.")
    at = make_app()

    def go(at):
        method = next(r for r in at.radio if any("이미지로 읽기" in str(o) for o in r.options))
        method.set_value(next(o for o in method.options if "이미지로 읽기" in str(o))).run()
        at.checkbox(key="image_consent").check().run()
        at.file_uploader(key="image_files").set_value(("a.png", _png(), "image/png")).run()
        at.button(key="btn_transcribe").click().run()

    _run(at, go)
    assert not at.exception
    assert at.session_state["image_transcript"] == "정보: 본문."
    assert at.button(key="btn_verify_transcript") is not None


def test_batch_draft_failure_shows_reason_and_disables_empty_post(make_app, monkeypatch):
    def boom(*a, **k):
        raise PermissionError("401 UNAUTHENTICATED")

    monkeypatch.setattr(gemini, "generate_draft_with_gemini", boom)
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
    errs = " ".join(str(e.value) for e in at.error)
    assert "2건 생성 실패" in errs and "401" in errs
    assert _btn(at, "전체 품질 진단 (0명)").disabled
    assert _btn(at, "전체 오탈자 검사 (0명)").disabled
    assert "AI 키 오류" in _captions(at)
