# -*- coding: utf-8 -*-
"""화면 캡처·사진으로 넣기: 학생별 동의·자동 글자 읽기(그림별 캐시·증분)·편집본 보호·비우기·이력 라벨만.

- AppTest(slow): 실제 app.py 경로. 글자 읽기 호출(core.gemini.transcribe_images_with_gemini)은 가짜로 바꾼다.
- 빠른 테스트: 순수 함수(서명·요약·잇기·개인정보 판정)와 프롬프트 문구, 붙여넣기 보조 JS 미사용을 본다.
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
from core.masking import find_context_names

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


def _func_src(name: str) -> str:
    src = _app_src()
    node = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == name)
    return ast.get_source_segment(src, node)


def test_no_paste_shim_js():
    # 업로더가 Ctrl+V를 직접 받으므로 붙여넣기 보조 JS는 두지 않는다.
    src = _app_src()
    for gone in ("paste_shim_js", "_render_paste_shim", "_ZONE_KEY_RE", "__lpPasteShim", "img_zone"):
        assert gone not in src, gone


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


def test_transcript_summary_counts_subjects_like_split_by_subject():
    from core.ocr import count_uncertain
    from core.parsing import subject_headers

    ns = _load(
        "transcript_summary",
        extra={"count_uncertain": count_uncertain, "subject_headers": subject_headers},
    )
    ts = ns["transcript_summary"]
    n_subj, n_chars, n_unsure = ts("국어: 가나⟦?⟧다\n\n(1학기)수학: 라마")
    assert (n_subj, n_unsure) == (2, 1) and n_chars > 0
    # '탐구 주제:' 같은 본문 소제목은 과목으로 세지 않는다(split_by_subject 규칙과 같음)
    assert ts("정보: 데이터를 다룸.\n탐구 주제: 정렬 알고리즘\n핵심 개념: 비교")[0] == 1


def _join_fn():
    from core.parsing import subject_headers

    ns = _load(
        "_split_mark", "_join_transcripts",
        extra={"subject_headers": subject_headers, "CONTINUE_MARK": gemini.CONTINUE_MARK},
    )
    return ns["_join_transcripts"]


def test_join_transcripts_keeps_order_and_continuation():
    join = _join_fn()
    assert join(["정보: 가.", "수학: 나."]) == "정보: 가.\n\n수학: 나."
    # 다음 장이 과목명 없이 시작하면(표시가 없어도) 앞 과목 끝에 공백 한 칸으로 잇는다
    assert join(["정보: 가", "이어지는 글.", ""]) == "정보: 가 이어지는 글."


def test_join_continuation_mark_overlap_and_new_block():
    join = _join_fn()
    st = {}
    # [이어짐] 조각은 표시를 떼고 마지막 블록에 붙는다
    out = join(["국어: 가.\n\n화학Ⅰ: 산화 환원을 탐구하고", "[이어짐] 결과를 정리함."], st)
    assert out == "국어: 가.\n\n화학Ⅰ: 산화 환원을 탐구하고 결과를 정리함." and st["joined"] == 1
    assert "[이어짐]" not in out
    # 과목명으로 시작하면 표시가 있어도 새 블록(과목 머리글을 앞 줄에 묻지 않는다)
    assert join(["화학Ⅰ: 가.", "[이어짐] 물리학Ⅰ: 나."], st) == "화학Ⅰ: 가.\n\n물리학Ⅰ: 나."
    assert st["joined"] == 0
    # 겹쳐 찍힌 줄(앞 조각 마지막 줄 = 새 조각 첫 줄)은 한 번만
    out = join(["화학Ⅰ: 첫 줄\n겹친 줄", "[이어짐] 겹친 줄\n다음 내용."], st)
    assert out == "화학Ⅰ: 첫 줄\n겹친 줄 다음 내용." and st["joined"] == 1
    # 겹친 줄을 빼면 새 과목으로 시작하는 경우는 새 블록
    assert join(["화학Ⅰ: 가\n끝 줄", "끝 줄\n수학: 나."], st) == "화학Ⅰ: 가\n끝 줄\n\n수학: 나."
    # 첫 조각(앞 글 없음)은 표시만 뗀다
    assert join(["[이어짐] 정보: 가."], st) == "정보: 가." and st["joined"] == 0


def test_join_then_split_by_subject_gives_one_chemistry_block():
    from core.parsing import split_by_subject

    join = _join_fn()
    text = join(["국어: 시를 읽음.\n\n화학Ⅰ: 산화 환원 반응을", "탐구하고 결과를 정리함.\n\n수학: 풂."])
    segs = split_by_subject(text)
    assert [s for s, _ in segs] == ["국어", "화학Ⅰ", "수학"]
    assert dict(segs)["화학Ⅰ"] == "산화 환원 반응을 탐구하고 결과를 정리함."


def test_context_tail_is_masked_and_short():
    from core.masking import apply_mask, extend_mask_map
    from core.parsing import subject_headers

    ns = _load(
        "TX_CONTEXT_TAIL_CHARS", "_context_tail",
        extra={"apply_mask": apply_mask, "subject_headers": subject_headers},
    )
    tail_fn = ns["_context_tail"]
    prev = "국어: " + "가나다 " * 80 + "\n\n화학Ⅰ: 학생 박서연은 산화 환원 반응을 탐구하고"
    mmap, found = extend_mask_map([prev], [])
    assert "박서연" in found
    tail = tail_fn(prev, mmap)
    assert "박서연" not in tail and "《비공개" in tail
    assert "(마지막 과목: 화학Ⅰ)" in tail and tail.endswith("탐구하고")
    assert len(tail) <= ns["TX_CONTEXT_TAIL_CHARS"] + 30
    assert tail_fn("", mmap) == ""
    # 자른 자리가 가림 표시 중간이면 반쪽 표시를 남기지 않는다
    prev2 = "정보: 박서연 " + "라" * 196
    m2 = [("박서연", "《비공개1》")]
    t2 = tail_fn(prev2, m2)
    assert "비공개" not in t2 and "》" not in t2 and "박서" not in t2


def test_prompts_uncertain_mark_and_transcribe_rules():
    rule = gemini.UNCERTAIN_MARK_RULE
    proof = gemini.UNCERTAIN_MARK_PROOF_RULE
    assert "⟦?⟧는 판독 불가 표시이므로 오탈자·금지어로 보고하지 않는다" in proof
    # 검토용: 표시가 든 낱말이 기관·상호·인명일 수 있으면 원문 그대로 '주의'로 보고
    assert proof in rule and "기관·상호·인명" in rule and '"주의"' in rule and "word" in rule
    assert rule in gemini.SYSTEM_PROMPT
    # 오탈자 검사용은 그대로(표시를 오류로 내지 않음만)
    assert proof in gemini.PROOFREAD_SYSTEM_PROMPT
    assert "기관·상호·인명" not in gemini.PROOFREAD_SYSTEM_PROMPT
    p = gemini.TRANSCRIBE_SYSTEM_PROMPT
    assert "화면 폭 때문에 생긴 줄바꿈은 공백 없이 이어 붙인다" in p
    assert "공백이 실제로" in p
    assert "과목명이 보이지 않을 때만" in p and "과목명이 보이면 새 블록" in p
    assert "겹쳐 찍힌 줄" in p and "한 번만" in p
    assert '"(1학기)"·"(2학기)" 형태로만' in p
    assert "학년 표기 줄·문서 제목 줄도 옮기지 않는다" in p
    assert "틀린 듯한 글자도 바르게 고쳐 읽지 말고 보이는 대로" in p
    assert "앞 장에서 이어지는 과목은 과목명을 다시 쓰지 말고" not in p
    # 한 장씩 읽을 때의 앞 장 문맥 규칙도 규칙 8과 같은 기준(과목명 유무·겹친 줄 한 번만)
    c = gemini.TRANSCRIBE_CONTEXT_RULE
    assert gemini.CONTINUE_MARK == "[이어짐]" and gemini.CONTINUE_MARK in c
    assert "과목명이 보이지 않으면" in c and "과목명이 보이면 새 과목 블록" in c
    assert "겹쳐 찍힌 줄은 한 번만" in c and "문맥 자체는 출력하지 않는다" in c


def test_clear_keep_keys_hold_limits_not_consent():
    src = _app_src()
    m = re.search(r"CLEAR_KEEP_KEYS = frozenset\(\{([^}]*)\}\)", src)
    assert m
    body = m.group(1)
    assert "IMG_CONSENT" not in body and "_img_consent" not in body
    for key in ("AUTO_TX_COUNT_KEY", "AUTO_TX_OFF_KEY", "TX_TOTAL_KEY"):
        assert key in body, key


def test_new_student_does_not_keep_consent_but_releases_auto_off():
    keep = _func_src("new_student_keep_keys")
    assert "IMG_CONSENT_SESSION_KEY" not in keep
    assert "IMG_NONCE_KEY" in keep
    assert "ss.pop(AUTO_TX_OFF_KEY" in _func_src("new_student_session")


# ── 이름 탐지: '학생' 뒤 이름 ──
@pytest.mark.parametrize(
    "text",
    ["박서연 학생은 실험을 설계함.", "학생 박서연은 실험을 설계함.", "OOO 학생 박서연은 실험을 설계함."],
)
def test_context_names_catch_name_after_title(text):
    assert "박서연" in find_context_names([text])


@pytest.mark.parametrize(
    "text",
    [
        "이해를 돕기 위해 자료를 만듦.",
        "학생 이해를 돕기 위해 자료를 만듦.",
        "학생 정보를 정리함.",
        "학생 주도성을 키우는 활동.",
        "학생 성취도를 분석함.",
    ],
)
def test_context_names_after_title_false_positives(text):
    assert find_context_names([text]) == []


def _pii_fn():
    from core.masking import find_context_names as fcn
    from core.privacy import (
        KIND_EMAIL, KIND_PHONE, KIND_RRN, KIND_SCHOOL, KIND_STUDENT_NO, scan_identifying_risks,
    )

    ns = _load(
        "_PII_SEEN_KINDS", "transcript_shows_pii",
        extra={
            "KIND_EMAIL": KIND_EMAIL, "KIND_PHONE": KIND_PHONE, "KIND_RRN": KIND_RRN,
            "KIND_SCHOOL": KIND_SCHOOL, "KIND_STUDENT_NO": KIND_STUDENT_NO,
            "scan_identifying_risks": scan_identifying_risks, "find_context_names": fcn,
        },
    )
    return ns["transcript_shows_pii"]


def test_transcript_shows_pii_uses_strong_signals_only():
    pii = _pii_fn()
    # 성씨+글자 2회 반복(약한 신호)만으로는 자동 읽기를 멈추지 않는다
    assert not pii("정보: 정다운 표현을 고민함. 정다운 문장을 씀.")
    assert not pii("")
    assert pii("이름: 박서연\n정보: 탐구함.")
    assert pii("정보: 학생 박서연은 탐구함.")
    assert pii("정보: 학번 10203 탐구함.")
    assert pii("정보: 연락처 010-1234-5678")


# ── AppTest ──
def _png(color="white") -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (40, 20), color).save(buf, format="PNG")
    return buf.getvalue()


def _a():
    return ("a.png", _png(), "image/png")


def _b():
    return ("b.png", _png("black"), "image/png")


def _c():
    return ("c.png", _png("red"), "image/png")


def _in_root(fn):
    old = os.getcwd()
    os.chdir(ROOT)
    try:
        return fn()
    finally:
        os.chdir(old)


@pytest.fixture
def calls(monkeypatch):
    """가짜 글자 읽기. replies가 있으면 호출 순서대로 꺼내 쓰고, 없으면 reply."""
    rec = {"n": 0, "reply": "정보: 본문을 읽음.", "replies": [], "fail": False, "parts": [], "ctx": []}

    def fake(parts, key, **kw):
        rec["n"] += 1
        rec["parts"].append(len(list(parts)))
        rec["ctx"].append(kw.get("context_tail"))
        if rec["fail"]:
            raise ConnectionError("down")
        if rec["replies"]:
            return rec["replies"].pop(0)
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


def _uploader(at, prefix=""):
    """현재 그려진 업로더(비우기·새 학생 뒤에는 key 뒤에 번호가 붙는다)."""
    base = f"{prefix}image_files"
    return next(u for u in at.file_uploader if u.key == base or str(u.key).startswith(base + "_"))


def _upload(at, *files, prefix=""):
    _in_root(lambda: _uploader(at, prefix).set_value(list(files)).run())


def _rerun(at):
    _in_root(lambda: at.run())


def _click(at, key):
    _in_root(lambda: at.button(key=key).click().run())


def _texts(at, name) -> str:
    return "\n".join(str(e.value) for e in getattr(at, name))


def _draft_screen(at):
    def go():
        mode = next(r for r in at.radio if MODE_DRAFT in r.options)
        mode.set_value(MODE_DRAFT).run()

    _in_root(go)


def test_disabled_before_consent(make_app, calls):
    at = make_app()
    _image_mode(at)
    assert at.file_uploader(key="image_files").disabled
    assert at.toggle(key="image_camera_on").disabled
    assert at.button(key="btn_transcribe").disabled
    assert "먼저 1단계에 체크해 주세요" in _texts(at, "info")
    # 같은 안내를 버튼 옆에 또 적지 않는다
    assert "체크하고 그림을 넣으면" not in _texts(at, "caption")
    assert at.file_uploader(key="image_files").label == "캡처·사진·스캔 PDF (10개까지)"
    assert calls["n"] == 0


def test_consent_off_sends_nothing(make_app, calls):
    at = make_app()
    _image_mode(at)
    _consent(at)
    _upload(at, _a())
    assert calls["n"] == 1
    _in_root(lambda: at.checkbox(key="image_consent").uncheck().run())
    assert at.file_uploader(key="image_files").disabled
    assert at.button(key="btn_transcribe").disabled
    # streamlit 1.68+: AppTest가 비활성 위젯 조작 자체를 거부(브라우저와 동일) → 그것도 '차단'으로 인정.
    # 1.59–1.62: 값은 들어가지만 앱이 보내지 않아야 한다(아래 calls 검사).
    try:
        _upload(at, _a(), _b())
    except Exception as e:  # streamlit.testing.v1.errors.AppTestError
        assert "disabled" in str(e), e
    _rerun(at)
    assert calls["n"] == 1


def test_auto_transcribe_once_and_not_on_rerun(make_app, calls):
    at = make_app()
    _image_mode(at)
    _consent(at)
    _upload(at, _a())
    assert not at.exception
    assert calls["n"] == 1
    assert at.session_state["image_transcript"] == "정보: 본문을 읽음."
    assert "그림 1장 들어갔습니다" in _texts(at, "success")
    assert "읽은 글이 아래에 나옵니다" in _texts(at, "caption")
    assert "확실하지 않은 곳 없음" in _texts(at, "caption")
    # 같은 그림으로 다시 그려도 다시 부르지 않는다
    _rerun(at)
    _rerun(at)
    assert calls["n"] == 1
    # 버튼은 '다시 읽기'(강제)로 남는다 — 캐시를 무시하고 1회
    btn = at.button(key="btn_transcribe")
    assert "다시 읽기" in str(btn.label) and not btn.disabled
    _click(at, "btn_transcribe")
    assert calls["n"] == 2
    # 연타: 같은 그림이면 다시 부르지 않고 안내만
    _click(at, "btn_transcribe")
    assert calls["n"] == 2
    assert "방금 다시 읽었어요" in _texts(at, "info")
    assert at.session_state["_tx_total_count"] == 2
    assert at.session_state["_auto_tx_count"] == 1


def test_failed_auto_transcribe_is_not_retried(make_app, calls):
    calls["fail"] = True
    at = make_app()
    _image_mode(at)
    _consent(at)
    _upload(at, _a())
    assert not at.exception
    assert calls["n"] == 1
    assert any("읽지 못했어요. 「글자 읽기」 버튼을 다시 눌러 보세요." in str(e.value) for e in at.error)
    _rerun(at)
    _rerun(at)
    assert calls["n"] == 1
    assert "image_transcript" not in state_keys(at)


def test_incremental_auto_reads_only_new_files_in_order(make_app, calls):
    calls["replies"] = ["정보: 가를 읽음.", "수학: 나를 풂."]
    at = make_app()
    _image_mode(at)
    _consent(at)
    _upload(at, _a())
    assert calls["n"] == 1 and calls["parts"] == [1]
    _upload(at, _a(), _b())
    # 이미 보낸 a는 다시 보내지 않고 b 한 장만 보낸다
    assert calls["n"] == 2 and calls["parts"] == [1, 1]
    assert at.session_state["image_transcript"] == "정보: 가를 읽음.\n\n수학: 나를 풂."
    # 세 번째 그림을 앞에 끼워 넣어도 새 그림 한 장만 보내고, 넣은 순서대로 잇는다
    calls["replies"] = ["국어: 다를 씀."]
    _upload(at, _c(), _a(), _b())
    assert calls["n"] == 3 and calls["parts"] == [1, 1, 1]
    assert at.session_state["image_transcript"] == "국어: 다를 씀.\n\n정보: 가를 읽음.\n\n수학: 나를 풂."


def test_page_break_subject_joined_with_masked_context(make_app, calls):
    # 2쪽 끝~3쪽 첫머리로 넘어간 화학Ⅰ: 두 장을 함께 넣으면 한 장씩 읽되 앞 장 끝을 문맥으로 보낸다
    calls["replies"] = [
        "국어: 시를 읽음.\n\n화학Ⅰ: 학생 박서연은 산화 환원 반응을",
        "[이어짐] 탐구하고 결과를 정리함.\n\n수학: 풂.",
    ]
    at = make_app()
    _image_mode(at)
    _consent(at)
    _upload(at, _a(), _b())
    assert not at.exception
    assert calls["n"] == 2 and calls["parts"] == [1, 1]
    # 첫 그림은 문맥 없이(예전과 같음), 둘째 그림은 가린 꼬리를 함께
    assert calls["ctx"][0] is None
    ctx = calls["ctx"][1]
    assert ctx and "화학Ⅰ" in ctx and "산화 환원 반응을" in ctx
    assert "박서연" not in ctx and "《비공개" in ctx
    tx = at.session_state["image_transcript"]
    assert tx == "국어: 시를 읽음.\n\n화학Ⅰ: 학생 박서연은 산화 환원 반응을 탐구하고 결과를 정리함.\n\n수학: 풂."
    assert "쪽을 넘어간 과목 1곳" in _texts(at, "caption")
    assert "쪽 순서대로 넣어 주세요" in _texts(at, "caption")
    from core.parsing import split_by_subject

    assert [s for s, _ in split_by_subject(tx)] == ["국어", "화학Ⅰ", "수학"]


def test_unmarked_headless_page_still_joined(make_app, calls):
    # 모델이 [이어짐]을 안 붙여도 첫 줄이 과목 머리글이 아니면 잇는다
    calls["replies"] = ["화학Ⅰ: 산화 환원 반응을", "탐구함."]
    at = make_app()
    _image_mode(at)
    _consent(at)
    _upload(at, _a(), _b())
    assert at.session_state["image_transcript"] == "화학Ⅰ: 산화 환원 반응을 탐구함."
    assert at.session_state["tx_joined"] == 1


def test_teacher_edit_is_protected_from_auto_overwrite(make_app, calls):
    at = make_app()
    _image_mode(at)
    _consent(at)
    _upload(at, _a())
    assert calls["n"] == 1
    _in_root(lambda: at.text_area(key="image_transcript").input("정보: 교사가 고친 글.").run())
    calls["reply"] = "정보: 새 그림 글."
    _upload(at, _a(), _b())
    assert calls["n"] == 1  # 고친 글은 자동으로 덮어쓰지 않는다
    assert at.session_state["image_transcript"] == "정보: 교사가 고친 글."
    btn = at.button(key="btn_transcribe")
    assert "새 그림으로 다시 읽기" in str(btn.label)
    _click(at, "btn_transcribe")
    # 수동은 캐시를 무시하고 넣은 그림 전체를 한 번에 읽는다
    assert calls["n"] == 2 and calls["parts"][-1] == 2
    assert at.session_state["image_transcript"] == "정보: 새 그림 글."


def test_emptied_transcript_does_not_block_new_auto_read(make_app, calls):
    calls["replies"] = ["정보: 가.", "수학: 나."]
    at = make_app()
    _image_mode(at)
    _consent(at)
    _upload(at, _a())
    _in_root(lambda: at.text_area(key="image_transcript").input("").run())
    _upload(at, _a(), _b())
    assert calls["n"] == 2 and calls["parts"] == [1, 1]
    assert "직접 고친 글을 지키려고" not in _texts(at, "info")
    assert at.session_state["image_transcript"] == "정보: 가.\n\n수학: 나."


def test_auto_limit_falls_back_to_button(make_app, calls):
    at = make_app()
    _image_mode(at)
    at.session_state["_auto_tx_count"] = 30
    _consent(at)
    _upload(at, _a())
    assert calls["n"] == 0
    assert "자동 읽기(30번)를 다 썼어요" in _texts(at, "info")
    btn = at.button(key="btn_transcribe")
    assert not btn.disabled
    _click(at, "btn_transcribe")
    assert calls["n"] == 1
    assert at.session_state["_auto_tx_count"] == 30  # 수동은 자동 상한에 세지 않음
    assert at.session_state["_tx_total_count"] == 1  # 전체 상한에는 센다


def test_auto_limit_boundary_29_to_30(make_app, calls):
    at = make_app()
    _image_mode(at)
    at.session_state["_auto_tx_count"] = 29
    _consent(at)
    _upload(at, _a())
    assert calls["n"] == 1
    assert at.session_state["_auto_tx_count"] == 30
    _upload(at, _a(), _b())
    assert calls["n"] == 1
    assert "자동 읽기(30번)를 다 썼어요" in _texts(at, "info")


def test_pre_call_failure_is_not_counted(make_app, calls):
    at = make_app()
    _image_mode(at)
    _consent(at)
    _upload(at, ("bad.png", b"not an image", "image/png"))
    assert not at.exception
    assert calls["n"] == 0
    assert "이미지 파일을 열 수 없습니다" in _texts(at, "error")
    keys = state_keys(at)
    for k in ("_auto_tx_count", "_tx_total_count"):
        assert k not in keys or at.session_state[k] == 0, k


def test_total_limit_blocks_auto_and_manual(make_app, calls):
    at = make_app()
    _image_mode(at)
    at.session_state["_tx_total_count"] = 60
    _consent(at)
    _upload(at, _a())
    assert calls["n"] == 0
    assert "그림 읽기(60번)를 다 썼어요" in _texts(at, "info")
    _click(at, "btn_transcribe")
    assert calls["n"] == 0


def test_pii_seen_warns_stops_auto_and_requires_recheck(make_app, calls):
    calls["reply"] = "이름: 김민준\n학번: 10203\n정보: 데이터 탐구를 함."
    at = make_app()
    _image_mode(at)
    _consent(at)
    _upload(at, _a())
    assert calls["n"] == 1
    err = _texts(at, "error")
    assert "그림에 이름이 보였어요. 이미 전송됐어요" in err
    assert "가린 그림을 올린 뒤 「글자 읽기」를 눌러 주세요" in err
    assert at.session_state["_auto_tx_off"] is True
    # 이후 새 그림은 자동으로 읽지 않는다(버튼으로만)
    _upload(at, _a(), _b())
    assert calls["n"] == 1
    assert "자동 읽기를 멈췄어요" in _texts(at, "info")
    # 수동 다시 읽기·비교하기는 '가린 그림' 확인 체크 전에는 막힌다
    assert at.button(key="btn_transcribe").disabled
    assert at.button(key="btn_verify_transcript").disabled
    cb = at.checkbox(key="pii_recheck")
    assert "가린 그림인지 확인했습니다" in str(cb.label)
    _in_root(lambda: cb.check().run())
    assert not at.button(key="btn_transcribe").disabled
    calls["reply"] = "정보: 데이터 탐구를 함."
    _click(at, "btn_transcribe")
    assert calls["n"] == 2


def test_history_stores_label_only(make_app, calls):
    calls["reply"] = "이름: 박서연\n학번: 20417\n연락처 010-1234-5678\n정보: 탐구를 함."
    at = make_app()
    _image_mode(at)
    _consent(at)
    _upload(at, _a())
    hist = at.session_state["history"]
    assert hist and hist[-1]["label"].startswith("그림에서 읽음")
    assert hist[-1]["content"].startswith("그림에서 읽음 · 과목 ")
    for h in hist:
        body = str(h.get("content", "")) + str(h.get("label", ""))
        for raw in ("박서연", "20417", "010-1234-5678", "탐구를 함"):
            assert raw not in body, raw


def test_consent_shared_across_screens_and_cache_reused(make_app, calls):
    at = make_app()
    _image_mode(at)
    _consent(at)
    _upload(at, _a())
    assert calls["n"] == 1
    assert at.session_state["_img_consent_session"] is True
    mode1_sig = at.session_state["auto_tx_sig"]

    _draft_screen(at)
    _in_root(lambda: at.radio(key="eval_input_method").set_value(IMG).run())
    assert not at.exception
    assert at.checkbox(key="eval_image_consent").value is True
    assert not at.file_uploader(key="eval_image_files").disabled
    # 같은 그림을 다른 화면에 넣으면 캐시를 써서 다시 보내지 않는다
    _upload(at, _a(), prefix="eval_")
    assert calls["n"] == 1
    assert at.session_state["eval_image_transcript"] == "정보: 본문을 읽음."
    # 다른 그림은 그 화면에만 들어간다(모드1 값은 그대로)
    calls["reply"] = "국어: 자기평가."
    _upload(at, _b(), prefix="eval_")
    assert calls["n"] == 2
    assert at.session_state["eval_image_transcript"] == "국어: 자기평가."
    assert at.session_state["image_transcript"] == "정보: 본문을 읽음."
    assert at.session_state["auto_tx_sig"] == mode1_sig
    assert at.session_state["eval_auto_tx_sig"] != mode1_sig

    # 수행평가 자료(act_) 화면도 같은 캐시를 쓰고 서로 섞이지 않는다
    def act():
        at.radio(key="activity_input_method").set_value(IMG).run()

    _in_root(act)
    _upload(at, _a(), prefix="act_")
    assert calls["n"] == 2
    assert at.session_state["act_image_transcript"] == "정보: 본문을 읽음."
    assert at.session_state["eval_image_transcript"] == "국어: 자기평가."


def test_clear_all_resets_consent_bumps_nonce_keeps_limits(make_app, calls):
    at = make_app()
    _image_mode(at)
    _consent(at)
    _upload(at, _a())
    assert calls["n"] == 1
    at.session_state["_auto_tx_off"] = True
    before = int(at.session_state["_img_widget_nonce"]) if "_img_widget_nonce" in state_keys(at) else 0
    _click(at, "clear_all")
    keys = state_keys(at)
    assert "_img_consent_session" not in keys
    assert at.session_state["_img_widget_nonce"] == before + 1
    assert at.session_state["_auto_tx_count"] == 1
    assert at.session_state["_auto_tx_off"] is True
    assert "_img_tx_cache" not in keys
    _image_mode(at)
    assert at.checkbox(key="image_consent").value is False
    up = _uploader(at)
    assert up.disabled and up.key == f"image_files_{before + 1}"
    _rerun(at)
    assert calls["n"] == 1  # 브라우저에 남은 그림이 다시 전송되지 않는다


def test_clear_button_removes_images_on_all_screens(make_app, calls):
    at = make_app()
    _image_mode(at)
    _consent(at)
    _upload(at, _a())
    assert at.session_state["image_transcript"]
    at.session_state["eval_image_transcript"] = "자기평가 읽은 글"
    at.session_state["eval_pasted_imgs"] = ["x"]
    at.session_state["act_auto_tx_sig"] = "s"
    _click(at, "btn_image_clear")
    assert not at.exception
    ss = at.session_state
    keys = state_keys(at)
    for k in (
        "image_transcript", "image_previews", "auto_tx_sig", "auto_tx_last", "_image_parts_cache",
        "_img_tx_cache", "eval_image_transcript", "eval_pasted_imgs", "act_auto_tx_sig",
    ):
        assert k not in keys, k
    assert ss["pasted_imgs"] == []
    # 업로더는 새 key로 다시 그려져 비어 있다. 동의는 그대로.
    assert any(str(u.key).startswith("image_files_") for u in at.file_uploader)
    assert at.checkbox(key="image_consent").value is True
    assert calls["n"] == 1


def test_new_student_drops_images_and_consent_releases_auto_off(make_app, calls):
    at = make_app()
    _image_mode(at)
    _consent(at)
    _upload(at, _a())
    at.session_state["_auto_tx_off"] = True
    before = int(at.session_state["_img_widget_nonce"]) if "_img_widget_nonce" in state_keys(at) else 0
    _click(at, "btn_new_student")
    keys = state_keys(at)
    for k in ("image_transcript", "auto_tx_sig", "image_previews", "_img_consent_session",
              "_auto_tx_off", "_img_tx_cache"):
        assert k not in keys, k
    assert at.session_state["_auto_tx_count"] == 1  # 상한 카운트는 유지
    assert at.session_state["_img_widget_nonce"] == before + 1
    _image_mode(at)
    assert at.checkbox(key="image_consent").value is False
    assert _uploader(at).disabled
    assert calls["n"] == 1


def test_verify_button_and_table_labels(make_app, calls):
    at = make_app()
    _image_mode(at)
    _consent(at)
    _upload(at, _a())
    btn = at.button(key="btn_verify_transcript")
    assert "그림과 읽은 글 비교하기" in str(btn.label)
    _click(at, "btn_verify_transcript")
    assert "그림과 비교한 결과 다른 곳을 찾지 못했습니다" in _texts(at, "success")
