# -*- coding: utf-8 -*-
"""화면 캡처·사진으로 넣기: 세션 동의 1회·자동 글자 읽기·편집본 보호·비우기·이력 원문 미저장.

- AppTest(slow): 실제 app.py 경로. 글자 읽기 호출(core.gemini.transcribe_images_with_gemini)은 가짜로 바꾼다.
- 빠른 테스트: Ctrl+V 보조 스크립트(JS)는 AppTest로 돌릴 수 없어 문자열·구조만 본다
  (상자 key 선택자·업로더 선택자·외부 호출 없음). 프롬프트의 ⟦?⟧ 규칙 문구도 본다.
"""
import ast
import hashlib
import io
import os
import re

import pytest
from _st_compat import state_keys

from core import gemini
from core.appkit import MODE_DRAFT

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_APP_PY = os.path.join(ROOT, "app.py")
FAKE_KEY = "test-" + "not-a-real-key"
IMG = "화면 캡처·사진으로 넣기"


# ── 빠른 테스트: app.py에서 함수만 꺼내 실행 ──
def _app_src() -> str:
    with open(_APP_PY, encoding="utf-8") as f:
        return f.read()


def _load(*names, extra=None):
    src = _app_src()
    tree = ast.parse(src)
    ns = {"re": re, "hashlib": hashlib}
    ns.update(extra or {})
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id in names for t in node.targets
        ):
            exec(compile(ast.Module([node], []), _APP_PY, "exec"), ns)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in names:
            exec(compile(ast.Module([node], []), _APP_PY, "exec"), ns)
    return ns


def test_paste_shim_targets_zone_and_uploader_only():
    ns = _load("_ZONE_KEY_RE", "paste_shim_js")
    js = ns["paste_shim_js"]("eval_img_zone")
    assert js.startswith("<script>") and js.endswith("</script>")
    assert "st-key-eval_img_zone" in js  # 해당 상자만 등록
    assert 'input[type="file"]' in js and "stFileUploaderDropzoneInput" in js  # 선택자 + 폴백
    assert "DataTransfer" in js and "dispatchEvent(new Event('change'" in js
    assert "input.disabled" in js  # 동의 전(잠긴 업로더)에는 넣지 않음
    assert "addEventListener('paste'" in js
    low = js.lower()
    for bad in (
        "fetch(", "xmlhttprequest", "sendbeacon", "websocket", "http:", "https:",
        "console.", "localstorage", "sessionstorage", "indexeddb", "postmessage", "eval(",
        "filereader", "createobjecturl", "document.cookie",
    ):
        assert bad not in low, bad
    # 다른 상자 key는 들어 있지 않다
    assert "st-key-img_zone'" not in js.replace("st-key-eval_img_zone", "")
    with pytest.raises(ValueError):
        ns["paste_shim_js"]("bad'); alert(1); ('")


def test_paste_shim_ignores_other_inputs():
    ns = _load("_ZONE_KEY_RE", "paste_shim_js")
    js = ns["paste_shim_js"]("img_zone")
    # 상자 밖에서 다른 입력칸(채팅 붙여넣기·글 상자)에 커서가 있으면 건드리지 않는다.
    assert "if(editable(act))return;" in js
    assert "e.defaultPrevented" in js


def test_sources_sig_order_independent_and_content_sensitive():
    ns = _load("sources_sig")

    class F:
        def __init__(self, name, data):
            self.name, self.size, self._d = name, len(data), data

        def getvalue(self):
            return self._d

    a, b = F("a.png", b"111"), F("b.png", b"222")
    sig = ns["sources_sig"]
    assert sig([]) == ""
    assert sig([a, b]) == sig([b, a])
    assert sig([a]) != sig([F("a.png", b"112")])


def test_transcript_summary_counts():
    from core.ocr import count_uncertain

    ns = _load("_SUBJECT_LINE_RE", "transcript_summary", extra={"count_uncertain": count_uncertain})
    n_subj, n_chars, n_unsure = ns["transcript_summary"]("국어: 가나⟦?⟧다\n\n(1학기)수학: 라마")
    assert (n_subj, n_unsure) == (2, 1) and n_chars > 0


def test_prompts_ignore_uncertain_mark_and_join_pages():
    rule = gemini.UNCERTAIN_MARK_RULE
    assert "⟦?⟧는 판독 불가 표시이므로 오탈자·금지어로 보고하지 않는다" in rule
    assert rule in gemini.SYSTEM_PROMPT
    assert rule in gemini.PROOFREAD_SYSTEM_PROMPT
    assert "앞 장에서 이어지는 과목" in gemini.TRANSCRIBE_SYSTEM_PROMPT
    assert "이어 붙인다" in gemini.TRANSCRIBE_SYSTEM_PROMPT


def test_consent_key_not_kept_on_clear_all():
    src = _app_src()
    m = re.search(r"CLEAR_KEEP_KEYS = frozenset\(\{([^}]*)\}\)", src)
    assert m and "IMG_CONSENT" not in m.group(1) and "_img_consent" not in m.group(1)


# ── AppTest ──
def _png(color="white") -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (40, 20), color).save(buf, format="PNG")
    return buf.getvalue()


def _in_root(fn):
    old = os.getcwd()
    os.chdir(ROOT)
    try:
        return fn()
    finally:
        os.chdir(old)


@pytest.fixture
def calls(monkeypatch):
    rec = {"n": 0, "reply": "정보: 본문을 읽음.", "fail": False}

    def fake(parts, key, **kw):
        rec["n"] += 1
        if rec["fail"]:
            raise ConnectionError("down")
        return rec["reply"]

    monkeypatch.setattr(gemini, "transcribe_images_with_gemini", fake)
    monkeypatch.setattr(gemini, "verify_transcription_with_gemini", lambda *a, **k: [])
    return rec


@pytest.fixture
def make_app():
    pytest.importorskip("streamlit.testing.v1")
    from streamlit.testing.v1 import AppTest

    def make(key=FAKE_KEY):
        def go():
            at = AppTest.from_file(_APP_PY, default_timeout=120)
            at.secrets["GEMINI_API_KEY"] = key
            at.session_state["auth_ok"] = True
            at.run()
            return at

        return _in_root(go)

    return make


def _image_mode(at):
    def go():
        at.radio(key="review_input_method").set_value(IMG).run()

    _in_root(go)


def _consent(at, key="image_consent"):
    _in_root(lambda: at.checkbox(key=key).check().run())


def _upload(at, *files, key="image_files"):
    _in_root(lambda: at.file_uploader(key=key).set_value(list(files)).run())


def _rerun(at):
    _in_root(lambda: at.run())


def _texts(at, name) -> str:
    return "\n".join(str(e.value) for e in getattr(at, name))


def test_disabled_before_consent(make_app, calls):
    at = make_app()
    _image_mode(at)
    assert at.file_uploader(key="image_files").disabled
    assert at.toggle(key="image_camera_on").disabled
    assert at.button(key="btn_transcribe").disabled
    assert "먼저 ①을 체크해 주세요" in _texts(at, "info")
    assert calls["n"] == 0


def test_auto_transcribe_once_and_not_on_rerun(make_app, calls):
    at = make_app()
    _image_mode(at)
    _consent(at)
    _upload(at, ("a.png", _png(), "image/png"))
    assert not at.exception
    assert calls["n"] == 1
    assert at.session_state["image_transcript"] == "정보: 본문을 읽음."
    assert "그림 1장 들어갔습니다" in _texts(at, "success")
    assert "읽은 글이 아래에 나옵니다" in _texts(at, "caption")
    # 같은 그림으로 다시 그려도 다시 부르지 않는다
    _rerun(at)
    _rerun(at)
    assert calls["n"] == 1
    # 버튼은 '다시 읽기'(강제)로 남는다
    btn = at.button(key="btn_transcribe")
    assert "다시 읽기" in str(btn.label) and not btn.disabled
    _in_root(lambda: btn.click().run())
    assert calls["n"] == 2


def test_failed_auto_transcribe_is_not_retried(make_app, calls):
    calls["fail"] = True
    at = make_app()
    _image_mode(at)
    _consent(at)
    _upload(at, ("a.png", _png(), "image/png"))
    assert not at.exception
    assert calls["n"] == 1
    assert any("AI 응답을 받지 못했어요" in str(e.value) for e in at.error)
    _rerun(at)
    _rerun(at)
    assert calls["n"] == 1
    assert "image_transcript" not in state_keys(at)


def test_teacher_edit_is_protected_from_auto_overwrite(make_app, calls):
    at = make_app()
    _image_mode(at)
    _consent(at)
    _upload(at, ("a.png", _png(), "image/png"))
    assert calls["n"] == 1
    _in_root(lambda: at.text_area(key="image_transcript").input("정보: 교사가 고친 글.").run())
    calls["reply"] = "정보: 새 그림 글."
    _upload(at, ("a.png", _png(), "image/png"), ("b.png", _png("black"), "image/png"))
    assert calls["n"] == 1  # 고친 글은 자동으로 덮어쓰지 않는다
    assert at.session_state["image_transcript"] == "정보: 교사가 고친 글."
    btn = at.button(key="btn_transcribe")
    assert "새 그림으로 다시 읽기" in str(btn.label)
    _in_root(lambda: btn.click().run())
    assert calls["n"] == 2
    assert at.session_state["image_transcript"] == "정보: 새 그림 글."


def test_auto_limit_falls_back_to_button(make_app, calls):
    at = make_app()
    _image_mode(at)
    at.session_state["_auto_tx_count"] = 30
    _consent(at)
    _upload(at, ("a.png", _png(), "image/png"))
    assert calls["n"] == 0
    assert "자동 읽기(30번)를 다 썼어요" in _texts(at, "info")
    btn = at.button(key="btn_transcribe")
    assert not btn.disabled
    _in_root(lambda: btn.click().run())
    assert calls["n"] == 1
    assert at.session_state["_auto_tx_count"] == 30  # 수동은 상한에 세지 않음


def test_pii_seen_warns_and_stops_auto(make_app, calls):
    calls["reply"] = "이름: 김민준\n학번: 10203\n정보: 데이터 탐구를 함."
    at = make_app()
    _image_mode(at)
    _consent(at)
    _upload(at, ("a.png", _png(), "image/png"))
    assert calls["n"] == 1
    assert "그림에 이름이 보였어요. 이미 전송됐어요" in _texts(at, "error")
    assert at.session_state["_auto_tx_off"] is True
    # 이력에는 가리지 않은 원문을 남기지 않는다
    hist = at.session_state["history"]
    assert hist and hist[-1]["label"].startswith("이미지 글자 읽기")
    assert "김민준" not in hist[-1]["content"] and "10203" not in hist[-1]["content"]
    # 이후 새 그림은 자동으로 읽지 않는다(버튼으로만)
    _upload(at, ("a.png", _png(), "image/png"), ("b.png", _png("black"), "image/png"))
    assert calls["n"] == 1
    assert "자동 읽기를 멈췄어요" in _texts(at, "info")


def test_history_never_stores_raw_transcript(make_app, calls):
    calls["reply"] = "이름: 박서연\n정보: 탐구를 함."
    at = make_app()
    _image_mode(at)
    _consent(at)
    _upload(at, ("a.png", _png(), "image/png"))
    hist = at.session_state["history"]
    assert all("박서연" not in str(h.get("content", "")) for h in hist)


def test_consent_shared_across_screens(make_app, calls):
    at = make_app()
    _image_mode(at)
    _consent(at)
    assert at.session_state["_img_consent_session"] is True

    def go():
        mode = next(r for r in at.radio if MODE_DRAFT in r.options)
        mode.set_value(MODE_DRAFT).run()
        at.radio(key="eval_input_method").set_value(IMG).run()

    _in_root(go)
    assert not at.exception
    assert at.checkbox(key="eval_image_consent").value is True
    assert not at.file_uploader(key="eval_image_files").disabled


def test_clear_all_resets_consent(make_app, calls):
    at = make_app()
    _image_mode(at)
    _consent(at)
    _in_root(lambda: at.button(key="clear_all").click().run())
    assert "_img_consent_session" not in state_keys(at)
    _image_mode(at)
    assert at.checkbox(key="image_consent").value is False
    assert at.file_uploader(key="image_files").disabled


def test_clear_button_removes_images_and_transcript(make_app, calls):
    at = make_app()
    _image_mode(at)
    _consent(at)
    _upload(at, ("a.png", _png(), "image/png"))
    assert at.session_state["image_transcript"]
    _in_root(lambda: at.button(key="btn_image_clear").click().run())
    assert not at.exception
    ss = at.session_state
    keys = state_keys(at)
    for k in ("image_transcript", "image_previews", "auto_tx_sig", "auto_tx_last", "_image_parts_cache"):
        assert k not in keys, k
    assert ss["pasted_imgs"] == []
    # 업로더는 새 key로 다시 그려져 비어 있다. 동의는 그대로.
    assert any(str(u.key).startswith("image_files_") for u in at.file_uploader)
    assert at.checkbox(key="image_consent").value is True
    assert calls["n"] == 1


def test_new_student_drops_images_keeps_consent(make_app, calls):
    at = make_app()
    _image_mode(at)
    _consent(at)
    _upload(at, ("a.png", _png(), "image/png"))
    _in_root(lambda: at.button(key="btn_new_student").click().run())
    ss = at.session_state
    keys = state_keys(at)
    for k in ("image_transcript", "auto_tx_sig", "image_previews"):
        assert k not in keys, k
    assert ss["_img_consent_session"] is True
    _image_mode(at)
    assert at.checkbox(key="image_consent").value is True
    assert calls["n"] == 1
