# -*- coding: utf-8 -*-
"""외부 전송 PII 센티널 E2E.

google-genai Client를 녹화용 가짜로 바꿔 끼우고(실제 네트워크 없음), 마스킹을 켠 상태에서
검토·초안·재생성(refine)·창체 초안·다듬기·이미지 전사본 대조(OCR 텍스트) 경로를 돌린 뒤
Gemini로 나간 모든 contents·system_instruction에 학생 이름·학번·학교명·연락처가 한 번도
들어가지 않았는지 확인한다.

센티널(모두 가상):
- 등록 단어(사이드바 '가릴 단어'): 학생 이름 봉다솜, 학교명 해오름빛고등학교
- 자동 탐지: 학번 20417, 전화 010-2741-8836, 이름표 '이름: 윤채아'
"""
import os
_APP_PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")  # streamlit≥1.62: 상대경로는 호출 파일 기준
import re

import pytest

from core import gemini
from core.masking import apply_mask, build_mask_map, extend_mask_map

REG_NAME = "봉다솜"
REG_SCHOOL = "해오름빛고등학교"
AUTO_ID = "20417"
AUTO_PHONE = "010-2741-8836"
AUTO_NAME = "윤채아"
REGISTERED = [REG_NAME, REG_SCHOOL]
SENTINELS = [REG_NAME, REG_SCHOOL, AUTO_ID, AUTO_PHONE, AUTO_NAME]

PERF = (
    f"이름: {AUTO_NAME} (학번 {AUTO_ID}, 연락처 {AUTO_PHONE})\n"
    f"{REG_SCHOOL} 2학년 {REG_NAME} 학생은 빗면 실험에서 수레의 가속도를 측정하고 "
    "마찰을 줄이는 방법을 비교함."
)
SELF_EVAL = (
    f"{REG_NAME}은 같은 조건에서 다섯 번 반복 측정했다. {AUTO_NAME}와 함께 오차 원인을 "
    "공기 저항과 바퀴 마찰로 나누어 정리했다."
)
DRAFT_REPLY = (
    "빗면 실험에서 수레의 가속도를 측정하고 마찰을 줄이는 방법을 비교함. 같은 조건에서 반복 "
    "측정해 오차를 줄였으며, 측정값과 이론값의 차이를 공기 저항과 바퀴 마찰로 나누어 설명함."
)


# ── 녹화용 가짜 Client ──
class _Resp:
    def __init__(self, text):
        self.text = text
        self.usage_metadata = None


def _texts_of(obj) -> list[str]:
    """contents/system_instruction에서 사람이 읽는 문자열을 모두 뽑는다 (이미지 bytes 제외)."""
    out: list[str] = []
    if obj is None:
        return out
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, (bytes, bytearray)):
        return out
    if isinstance(obj, (list, tuple)):
        for x in obj:
            out.extend(_texts_of(x))
        return out
    text = getattr(obj, "text", None)
    if isinstance(text, str):
        out.append(text)
    parts = getattr(obj, "parts", None)
    if parts:
        out.extend(_texts_of(parts))
    return out


_TOKEN_RE = re.compile(r"《비공개\d+》")


class _Recorder:
    def __init__(self):
        self.payloads: list[str] = []
        self.log: list[tuple[int, str, str]] = []
        self.calls = 0

    def reply_for(self, config, contents=None) -> str:
        if getattr(config, "response_mime_type", None) == "application/json":
            return "[]"
        system = str(getattr(config, "system_instruction", "") or "")
        if "전사(轉寫)" in system:
            # 전사 결과(OCR)는 이미지에서 온 실제 글자 — 센티널이 그대로 들어 있다.
            return PERF
        # 실제 모델처럼 자료의 마스킹 토큰(학생 지칭)을 본문에 한 번씩 되돌려 쓴다.
        # → 복원된 초안에 이름이 다시 나타나고, 이후 재생성 경로가 이를 다시 가리는지 검증된다.
        tokens = list(dict.fromkeys(_TOKEN_RE.findall("\n".join(_texts_of(contents)))))
        tail = "".join(f" {t}의 측정 자료를 정리함." for t in tokens)
        return DRAFT_REPLY + tail


@pytest.fixture
def recorder(monkeypatch):
    rec = _Recorder()

    class _Models:
        def generate_content(self, model=None, contents=None, config=None):
            rec.calls += 1
            sent = _texts_of(contents) + _texts_of(getattr(config, "system_instruction", None))
            rec.payloads.extend(sent)
            rec.log.append((rec.calls, str(getattr(config, "system_instruction", ""))[:40], "\n".join(sent)))
            return _Resp(rec.reply_for(config, contents))

    class _Client:
        def __init__(self, api_key=None, **kw):
            self.models = _Models()

    gemini.clear_client_cache()
    monkeypatch.setattr(gemini.genai, "Client", _Client)
    # time.sleep은 패치하지 않는다: 전역 time 모듈이라 AppTest 대기 루프가 바쁜 대기가 된다.
    # (가짜 응답은 실패하지 않아 재시도 백오프가 일어나지 않음)
    yield rec
    gemini.clear_client_cache()


def _assert_clean(rec: _Recorder, sentinels=SENTINELS):
    assert rec.calls > 0, "Gemini 호출이 한 번도 없었다 — 경로가 실행되지 않음"
    leaks = sorted({s for s in sentinels for p in rec.payloads if s in p})
    where = []
    for n, system, text in rec.log:
        for s in sentinels:
            i = text.find(s)
            if i >= 0:
                where.append(f"call#{n} [{system!r}] {s}: ...{text[max(0, i - 60): i + 30]!r}")
    assert not leaks, f"외부 전송 내용에 PII 센티널 노출: {leaks}\n" + "\n".join(where[:8])


def _send_map(texts):
    """앱과 같은 방식: 등록 단어 맵 + 전송 텍스트 자동 탐지(extend_mask_map)."""
    mmap, _auto = extend_mask_map(texts, build_mask_map(REGISTERED), True)
    return mmap


# ── 전제: 센티널이 마스킹 맵에 모두 잡힌다 ──
# 회귀: 한글이 바로 붙은 학번('20417의'·'20417번')도 잡는다(유니코드 \b 대신 숫자 경계).
@pytest.mark.parametrize("text", ["학번 20417의 실험", "20417번 학생 발표"])
def test_student_id_followed_by_hangul_is_detected(text):
    mmap = _send_map([text])
    assert AUTO_ID in {w for w, _ in mmap}


def test_sentinels_all_covered_by_mask_map():
    mmap = _send_map([PERF, SELF_EVAL])
    words = {w for w, _ in mmap}
    for s in SENTINELS:
        assert s in words, f"{s}가 마스킹 맵에 없음"
    masked = apply_mask(PERF + "\n" + SELF_EVAL, mmap)
    assert not any(s in masked for s in SENTINELS)


# ── 검토 ──
def test_review_masked_sends_no_pii(recorder):
    mmap = _send_map([PERF, REG_SCHOOL])
    gemini.review_text_masked(PERF, f"{REG_SCHOOL} 진학 희망", "k", [REG_SCHOOL], mmap)
    _assert_clean(recorder)


def test_review_masked_multi_sends_no_pii(recorder):
    segs = [("물리학", PERF), ("화학", SELF_EVAL)]
    mmap = _send_map([PERF, SELF_EVAL])
    gemini.review_text_masked_multi(segs, "기계공학", "k", [], mmap)
    _assert_clean(recorder)


# ── 초안 + 재생성 (앱 단일 초안 경로와 같은 순서) ──
def test_draft_then_refine_sends_no_pii(recorder):
    mmap = _send_map([PERF, SELF_EVAL, "물리학", "기계공학"])
    m = lambda s: apply_mask(s, mmap)  # noqa: E731
    draft = gemini.generate_draft_with_gemini(
        m("물리학"), m("기계공학"), m(PERF), m(SELF_EVAL), 450, "k",
        style_examples=[m(f"{REG_NAME} 학생은 꼼꼼함.")], observations=m(f"{AUTO_NAME} 발표 주도"),
    )
    ctx = {"subject": m("물리학"), "performance": m(PERF), "self_eval": m(SELF_EVAL)}
    feedback = f"{REG_NAME}이 다섯 번 반복한 점을 더 써 줘"
    rmap = _send_map([draft, feedback])
    # 앱은 재생성 맵을 (초안·피드백)으로 다시 만들지만 등록 단어는 항상 포함된다.
    gemini.refine_draft_with_gemini(apply_mask(draft, rmap), apply_mask(feedback, rmap), 450, "k", context=ctx)
    _assert_clean(recorder)


def test_polish_masked_sends_no_pii_even_on_retry(recorder):
    # 응답이 검증을 통과하지 못해 재시도(실패 사유 포함)까지 가는 경로
    text = f"{REG_NAME}은 실험을 설계함. {REG_NAME}은 자료를 정리함. {REG_SCHOOL} 과학실에서 측정함."
    mmap = _send_map([text])
    gemini.polish_natural_masked(text, "k", mmap, limit_chars=500, custom_words=[REG_SCHOOL])
    _assert_clean(recorder)


def test_activity_draft_masked_sends_no_pii(recorder):
    inputs = {
        "activities": f"{REG_SCHOOL} 학급 자치회에서 {REG_NAME} 학생이 회의록을 정리함. 학번 {AUTO_ID}.",
        "observation": f"이름: {AUTO_NAME} — 회의 진행을 도움. 연락처 {AUTO_PHONE}",
    }
    mmap = _send_map(list(inputs.values()))
    gemini.generate_activity_draft_masked(
        "autonomy", inputs, "교육학", [], "k", mmap, custom_words=[REG_SCHOOL], auto_diversify=True
    )
    _assert_clean(recorder)


def test_summary_proofread_adjust_rewrite_send_no_pii(recorder):
    mmap = _send_map([PERF])
    masked = apply_mask(PERF, mmap)
    gemini.summarize_activity_with_gemini(masked, "k", subject="물리학")
    gemini.proofread_with_gemini(masked, "k")
    gemini.adjust_length_with_gemini(masked, 300, "k", retry=False)
    _assert_clean(recorder)


# ── 이미지 → 전사본(OCR 텍스트) → 대조·검토 ──
def test_ocr_transcript_paths_send_no_text_pii(recorder):
    parts = [(b"\x89PNG fake", "image/png")]
    transcript = gemini.transcribe_images_with_gemini(parts, "k")
    assert REG_NAME in transcript  # 전사 결과는 원문 그대로(로컬)
    recorder.payloads.clear()  # 전사 요청은 이미지뿐이라 텍스트 PII 없음 — 이후 전송만 본다
    mmap = _send_map([transcript])
    gemini.verify_transcription_with_gemini(parts, transcript, "k", mmap)
    gemini.review_text_masked(transcript, "", "k", [], mmap)
    _assert_clean(recorder)


# ── 앱 E2E (AppTest): 실제 app.py 경로로 마스킹이 켜진 채 전송되는지 ──
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKE_KEY = "test-" + "not-a-real-key"


def _in_root(fn):
    old = os.getcwd()
    os.chdir(ROOT)
    try:
        return fn()
    finally:
        os.chdir(old)


def _app():
    pytest.importorskip("streamlit.testing.v1")
    from streamlit.testing.v1 import AppTest

    def go():
        at = AppTest.from_file(_APP_PY, default_timeout=180)
        at.secrets["GEMINI_API_KEY"] = FAKE_KEY
        at.session_state["auth_ok"] = True
        at.run()
        return at

    return _in_root(go)


def _ack_all(at):
    for cb in at.checkbox:
        if "이대로 AI에 보냅니다" in str(cb.label) and not cb.value:
            cb.check()
    at.run()


def _btn(at, text):
    return next(b for b in at.button if text in str(b.label))


@pytest.mark.slow
def test_app_review_paste_sends_no_pii(recorder):
    at = _app()

    def go(at):
        at.text_area(key="mask_words_raw").input(", ".join(REGISTERED)).run()
        at.radio(key="review_input_method").set_value("붙여넣기").run()
        at.text_area(key="input_text").input(PERF + "\n" + SELF_EVAL).run()
        _ack_all(at)
        _btn(at, "금지 표현 찾기").click().run()

    _in_root(lambda: go(at))
    assert not at.exception
    _assert_clean(recorder)


@pytest.mark.slow
# 회귀: 재생성 맵은 생성 맵(draft_context_map)을 기준으로 확장 → 생성 때 자동 탐지된 이름(이름표 1회)이
# 복원된 초안에 1번만 남아도 가리고, draft_context 토큰도 같은 단어로 복원된다.
def test_app_draft_and_refine_sends_no_pii(recorder):
    from core.appkit import MODE_DRAFT, MODE_KEY

    at = _app()

    def go(at):
        at.text_area(key="mask_words_raw").input(", ".join(REGISTERED)).run()
        at.toggle(key="auto_polish").set_value(False).run()
        at.radio(key=MODE_KEY).set_value(MODE_DRAFT).run()
        at.text_input(key="draft_subject").input("물리학").run()
        at.text_area(key="performance_text").input(PERF).run()
        at.text_area(key="observations_text").input(f"{AUTO_NAME} 발표 주도, 학번 {AUTO_ID}").run()
        _ack_all(at)
        _btn(at, "초안 생성").click().run()
        assert at.session_state["draft_text"], "초안이 만들어지지 않음"
        at.text_area(key="draft_feedback").input(f"{REG_NAME}이 반복 측정한 점을 더 써 줘").run()
        _ack_all(at)
        _btn(at, "피드백 반영하여 다시 쓰기").click().run()

    _in_root(lambda: go(at))
    assert not at.exception
    _assert_clean(recorder)
