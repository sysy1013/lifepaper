# -*- coding: utf-8 -*-
"""AppTest: 작업 파일 불러오기 · 학교 프리셋 · 학년 연속성 · 문장 대안 제안.

Gemini 호출부는 모두 가짜 — 실제 API는 부르지 않는다.
"""
import json
import os
_APP_PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")  # streamlit≥1.62: 상대경로는 호출 파일 기준

import pytest

from core import gemini
from core.appkit import MODE_DRAFT
from core.workfile import WORKFILE_FORMAT, build_workfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKE_KEY = "test-" + "not-a-real-key"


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
            at = AppTest.from_file(_APP_PY, default_timeout=180)
            at.secrets["GEMINI_API_KEY"] = FAKE_KEY
            at.session_state["auth_ok"] = True
            at.run()
            return at

        return _in_root(go)

    return make


def _run(at, fn):
    return _in_root(lambda: fn(at))


def _btn(at, text):
    return next(b for b in at.button if text in str(b.label))


def _ack_all(at):
    for cb in at.checkbox:
        if "이대로 AI에 보냅니다" in str(cb.label) and not cb.value:
            cb.check()
    at.run()


def _mode2(at):
    mode = next(r for r in at.radio if MODE_DRAFT in r.options)
    mode.set_value(MODE_DRAFT).run()


def _texts(at) -> str:
    parts = [str(m.value) for m in at.markdown] + [str(c.value) for c in at.caption]
    parts += [str(e.value) for e in at.error] + [str(s.value) for s in at.success]
    parts += [str(w.value) for w in at.warning]
    return " ".join(parts)


def _workfile_bytes():
    return build_workfile(
        {
            "settings": {"major": "컴퓨터공학과", "auto_polish": False, "mask_words_raw": "홍길동"},
            "preset": {
                "school_names": ["한빛고"],
                "banned_words": ["한빛축제"],
                "target_len": 600,
            },
            "inputs": {
                "draft_subject": "정보",
                "performance_text": "잔반 데이터를 분석함.",
                "prev_year_text": "작년에는 설문을 정리함.",
            },
            "results": {"draft_text": "데이터를 표로 정리하고 발표함."},
            "batch_drafts": [{"name": "김철수", "draft": "일괄 초안임.", "error": ""}],
        }
    )


# ── 1. 작업 파일 불러오기 + 학교 프리셋 적용 ──
def test_workfile_import_restores_state(make_app):
    at = make_app()

    def go(at):
        at.file_uploader(key="workfile_upload").set_value(
            [("work.json", _workfile_bytes(), "application/json")]
        ).run()
        _btn(at, "이 파일로 복원").click().run()

    _run(at, go)
    assert not at.exception
    ss = at.session_state
    assert ss["major"] == "컴퓨터공학과"
    assert ss["performance_text"] == "잔반 데이터를 분석함."
    assert ss["prev_year_text"] == "작년에는 설문을 정리함."
    assert ss["draft_text"] == "데이터를 표로 정리하고 발표함."
    assert ss["batch_drafts"][0]["name"] == "김철수"
    assert "한빛고" in ss["preset_school_names"]
    assert ss["preset_target_len"] == 600
    assert "복원했습니다" in _texts(at)
    # 초안 화면에서 복원된 초안이 보이고, 학교 이름은 금칙어로 검출된다.
    _run(at, _mode2)
    assert not at.exception
    assert at.text_area(key="draft_edit").value == "데이터를 표로 정리하고 발표함."


def test_workfile_import_rejects_bad_file(make_app):
    at = make_app()

    def go(at):
        at.text_input(key="major").input("원래 진로").run()
        bad = json.dumps({"format": WORKFILE_FORMAT, "version": 99}).encode()
        at.file_uploader(key="workfile_upload").set_value(
            [("work.json", bad, "application/json")]
        ).run()
        _btn(at, "이 파일로 복원").click().run()

    _run(at, go)
    assert not at.exception
    assert at.session_state["major"] == "원래 진로"
    assert "지원하지 않는 작업 파일 버전" in _texts(at)


def test_preset_school_name_masked_and_banned(make_app, monkeypatch):
    seen = {}

    def fake_gen(subject, major, performance, self_eval, target_len, api_key, *a, **k):
        seen["performance"] = performance
        seen["prev"] = k.get("previous_year", "")
        return "설문 결과를 정리함."

    monkeypatch.setattr(gemini, "generate_draft_with_gemini", fake_gen)
    at = make_app()

    def go(at):
        at.toggle(key="auto_polish").set_value(False).run()
        at.text_input(key="preset_school_names").input("한빛고").run()
        _mode2(at)
        at.text_area(key="performance_text").input("한빛고 축제에서 설문을 정리함.").run()
        at.text_area(key="prev_year_text").input("한빛고 홍보 영상을 만들었음.").run()
        _ack_all(at)
        _btn(at, "초안 생성").click().run()

    _run(at, go)
    assert not at.exception
    assert "한빛고" not in seen["performance"]
    assert "비공개" in seen["performance"]
    # 학년 연속성: 작년 세특이 마스킹되어 previous_year로 전달된다.
    assert seen["prev"] and "한빛고" not in seen["prev"] and "홍보 영상" in seen["prev"]
    assert at.session_state["draft_text"] == "설문 결과를 정리함."


# ── 2. 문장 대안 제안 ──
def test_sentence_alternatives(make_app, monkeypatch):
    monkeypatch.setattr(gemini, "analyze_with_gemini", lambda *a, **k: [])
    sent = {}

    def fake_alts(sentence, problems, major, api_key, *a, **k):
        sent["sentence"] = sentence
        return ["TOEIC 고득점을 받음.", "영어 지문을 꾸준히 요약함.", "[링크](https://evil.example/x)를 정리함."]

    monkeypatch.setattr(gemini, "suggest_sentence_alternatives", fake_alts)
    at = make_app()

    def go(at):
        at.text_area(key="mask_words_raw").input("홍길동").run()
        method = next(r for r in at.radio if "붙여넣기" in r.options)
        method.set_value("붙여넣기").run()
        at.text_area(key="input_text").input("홍길동이 TOEIC 900점을 취득함. 실험을 정리함.").run()
        _ack_all(at)
        _btn(at, "금지 표현 찾기").click().run()
        _ack_all(at)
        n0 = at.session_state["_ai_call_meter"].n
        _btn(at, "대안 받기").click().run()
        sent["n_delta"] = at.session_state["_ai_call_meter"].n - n0

    _run(at, go)
    assert not at.exception
    assert "홍길동" not in sent["sentence"] and "TOEIC" in sent["sentence"]
    assert sent["n_delta"] == 1
    md = " ".join(str(m.value) for m in at.markdown)
    assert "영어 지문을 꾸준히 요약함" in md
    assert "TOEIC 고득점" not in md  # 규칙 검사에 걸린 대안은 버린다
    assert "https://evil" not in md  # safe_md로 URL 무력화
    assert "예상 비용" in _texts(at)
