# -*- coding: utf-8 -*-
"""그림 읽기 → '확인했어요, 입력칸에 추가' 흐름 + 환각(그림에 없는 글) 의심 경고.

- 빠른 테스트: 복사 안내 문구, 입력칸 잇기(_append_transcript), 글자 수 상한·되풀이 휴리스틱,
  읽기 프롬프트 강화 문구.
- AppTest(slow): 추가 버튼, 같은 글 두 번 추가 방지, '비우고 다음 장' 뒤 입력칸 유지, 경고 표시.
실제 API·비밀값 없음. 패턴은 tests/test_image_autotx_app.py를 따른다.
"""
import io

import pytest

from core import gemini
from core.ocr import (
    TX_CHARS_PER_IMAGE_MAX,
    TX_CHARS_PER_IMAGE_MIN,
    repeated_sentences,
    transcript_char_cap,
    transcript_too_long,
)
from core.parsing import subject_headers

from test_image_autotx_app import (  # noqa: F401  (fixture 재사용)
    IMG, _a, _app_src, _b, _click, _consent, _image_mode, _in_root, _load, _texts, _upload,
    calls, make_app,
)

MARK = gemini.CONTINUE_MARK


def _png(w, h) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (w, h), "white").save(buf, format="PNG")
    return buf.getvalue()


# ── 빠른 테스트: 안내 문구 ──
def test_copy_first_hint_text_and_placement():
    ns = _load("COPY_FIRST_HINT")
    hint = ns["COPY_FIRST_HINT"]
    assert "글을 복사할 수 있다면 그게 제일 정확해요" in hint
    assert "Ctrl+C" in hint and "Ctrl+V" in hint and "복사가 안 될 때만 캡처" in hint
    src = _app_src()
    # 입력 방식 라디오보다 먼저(입력 영역 맨 위) 보인다
    i_hint = src.index("st.info(COPY_FIRST_HINT)")
    i_radio = src.index('key="review_input_method"')
    assert i_hint < i_radio


def test_button_and_warning_labels():
    ns = _load(
        "ADD_TO_INPUT_LABEL", "NEXT_PAGE_LABEL", "ADDED_NOTE", "TX_TOO_LONG_WARNING",
        "TX_REPEAT_WARNING",
    )
    assert "확인했어요, 입력칸에 추가" in ns["ADD_TO_INPUT_LABEL"]
    assert "비우고 다음 장" in ns["NEXT_PAGE_LABEL"]
    assert ns["ADDED_NOTE"].format(n=2).endswith("그림 2장 추가됨 · 이어진 곳이 맞는지 눈으로 확인하세요")
    assert "읽은 글이 그림보다 훨씬 길어요. 그림에 없는 내용이 섞였는지 확인하세요." in ns["TX_TOO_LONG_WARNING"]
    assert "{n}" in ns["TX_REPEAT_WARNING"]


def test_transcribe_prompt_forbids_invention():
    p = gemini.TRANSCRIBE_SYSTEM_PROMPT
    assert "그림에 보이는 글자만 옮긴다" in p and "그림에 없는 내용은 절대 만들지 않는다" in p
    assert "추측·보충·요약" in p and "다른 과목 만들기" in p
    assert "같은 문장을 되풀이해 쓰지 않는다" in p
    assert "아무것도 출력하지 않는다(빈 결과)" in p


def test_transcribe_instruction_and_temperature(monkeypatch):
    seen = {}

    class _Models:
        def generate_content(self, **k):
            seen.update(k)

            class R:
                text = "정보: 본문"

            return R()

    class _C:
        def __init__(self, api_key=None):
            self.models = _Models()

    monkeypatch.setattr("core.gemini.time.sleep", lambda *a, **k: None)
    monkeypatch.setattr(gemini.genai, "Client", _C)
    gemini.transcribe_images_with_gemini([(b"x", "image/png")], "k")
    assert seen["config"].temperature == 0
    instr = seen["contents"][-1]
    assert "없는 내용은 만들지 말 것" in instr and "안 보이면 비워 둘 것" in instr


# ── 빠른 테스트: 입력칸 잇기 ──
@pytest.fixture
def append():
    ns = _load(
        "_split_mark", "_join_transcripts", "_append_transcript",
        extra={"subject_headers": subject_headers, "CONTINUE_MARK": MARK},
    )
    return ns["_append_transcript"]


def test_append_empty_box_takes_transcript(append):
    assert append("", "정보: 가.") == "정보: 가."
    assert append("   \n", f"{MARK} 정보: 가.") == "정보: 가."


def test_append_new_subject_after_blank_line(append):
    st = {}
    assert append("정보: 가.", "수학: 나.", st) == "정보: 가.\n\n수학: 나." and st["joined"] == 0


def test_append_page_break_subject_joins_and_dedupes(append):
    st = {}
    out = append("국어: 가.\n\n화학Ⅰ: 산화 환원을", f"{MARK} 탐구함.", st)
    assert out == "국어: 가.\n\n화학Ⅰ: 산화 환원을 탐구함." and st["joined"] == 1
    # 겹쳐 찍힌 줄은 한 번만
    out = append("화학Ⅰ: 첫 줄\n겹친 줄", "겹친 줄\n수학: 나.", st)
    assert out == "화학Ⅰ: 첫 줄\n겹친 줄\n\n수학: 나."


def test_append_plain_text_uses_blank_line(append):
    # 과목 머리글이 없는 글(행특 등)은 이어 붙이지 않고 빈 줄 뒤에 둔다
    assert append("성실하게 참여함.", "친구를 도움.") == "성실하게 참여함.\n\n친구를 도움."


def test_append_empty_transcript_keeps_box(append):
    assert append("정보: 가.\n", "  ") == "정보: 가."


# ── 빠른 테스트: 환각 의심 휴리스틱 ──
def test_char_cap_scales_with_image_area_and_is_bounded():
    small = transcript_char_cap([(_png(100, 50), "image/png")])
    assert small == TX_CHARS_PER_IMAGE_MIN  # 아주 작은 조각도 하한은 허용
    mid = transcript_char_cap([(_png(1000, 500), "image/png")])
    assert mid == 1000 * 500 // 250
    big = transcript_char_cap([(_png(3000, 3000), "image/png")])
    assert big == TX_CHARS_PER_IMAGE_MAX
    # 여러 장은 더한다
    assert transcript_char_cap([(_png(1000, 500), "image/png")] * 2) == 2 * mid


def test_char_cap_skips_pdf_and_unreadable():
    assert transcript_char_cap([(b"%PDF-1.4", "application/pdf")]) is None
    assert transcript_char_cap([(_png(100, 50), "image/png"), (b"%PDF", "application/pdf")]) is None
    assert transcript_char_cap([(b"not an image", "image/png")]) is None
    assert transcript_char_cap([]) is None


def test_too_long_counts_non_space_only():
    assert not transcript_too_long("가" * 300, 300)
    assert transcript_too_long("가" * 301, 300)
    # 공백·줄바꿈은 세지 않는다
    assert not transcript_too_long("가 " * 300 + "\n" * 50, 300)
    assert not transcript_too_long("가" * 10_000, None)  # 상한 모름 → 경고 안 함


def test_normal_screenshot_does_not_warn():
    # 1200x800 NEIS 캡처에 세특 1,500자 정도는 정상 — 오탐 없어야 한다
    cap = transcript_char_cap([(_png(1200, 800), "image/png")])
    text = "정보: " + "데이터를 수집하고 분석하여 결과를 발표함. " * 70
    assert not transcript_too_long(text, cap)


def test_repeated_sentences_detects_loops():
    s = "산화 환원 반응을 탐구하고 결과를 보고서로 정리하여 발표함."
    assert repeated_sentences(f"화학Ⅰ: {s} {s}") == 1
    # 마침표 없는 같은 덩어리 연속 반복
    run = "실험 설계를 반복하며 변인을 통제하고 "
    assert repeated_sentences("정보: " + run * 3) >= 1


def test_repeated_sentences_no_false_positive():
    assert repeated_sentences("") == 0
    # 짧은 같은 문장(관용 표현)은 반복으로 보지 않는다
    assert repeated_sentences("국어: 성실히 참여함.\n\n수학: 성실히 참여함.") == 0
    # 과목명만 같고 내용이 다르면 아님
    assert repeated_sentences(
        "(1학기)정보: 정렬 알고리즘의 시간 복잡도를 비교하여 정리함.\n\n"
        "(2학기)정보: 그래프 탐색 알고리즘을 구현하고 성능을 측정함."
    ) == 0
    # 줄긋기는 제외
    assert repeated_sentences("-" * 120) == 0


# ── AppTest(slow) ──
def test_add_button_appends_to_input_box_and_next_page_keeps_it(make_app, calls):
    calls["replies"] = ["국어: 가를 읽음.\n\n화학Ⅰ: 산화 환원을", "[이어짐] 탐구함.\n\n수학: 풂."]
    at = make_app()
    _image_mode(at)
    _consent(at)
    _upload(at, _a())
    assert calls["n"] == 1
    assert "확인했어요, 입력칸에 추가" in str(at.button(key="btn_tx_add").label)
    _click(at, "btn_tx_add")
    assert not at.exception
    assert at.session_state["input_text"] == "국어: 가를 읽음.\n\n화학Ⅰ: 산화 환원을"
    assert "그림 1장 추가됨 · 이어진 곳이 맞는지 눈으로 확인하세요" in _texts(at, "success")
    # 같은 글은 두 번 넣지 않는다(버튼 잠김)
    assert at.button(key="btn_tx_add").disabled
    # 비우고 다음 장: 그림·읽은 글만 비우고 입력칸은 그대로
    _click(at, "btn_tx_next")
    assert "image_transcript" not in at.session_state
    assert at.session_state["input_text"] == "국어: 가를 읽음.\n\n화학Ⅰ: 산화 환원을"
    # 다음 장 읽기 → 추가: 쪽을 넘어간 과목은 앞 과목에 이어 붙는다
    _consent_if_needed(at)
    _upload(at, _b())
    assert calls["n"] == 2
    _click(at, "btn_tx_add")
    assert at.session_state["input_text"] == (
        "국어: 가를 읽음.\n\n화학Ⅰ: 산화 환원을 탐구함.\n\n수학: 풂."
    )
    assert "[이어짐]" not in at.session_state["input_text"]


def _consent_if_needed(at):
    cb = at.checkbox(key="image_consent")
    if not cb.value:
        _consent(at)


def test_box_text_used_for_review_input_when_filled(make_app, calls):
    at = make_app()
    _image_mode(at)
    _consent(at)
    _upload(at, _a())
    # 입력칸이 비었으면 예전처럼 읽은 글이 보인다(입력칸 안내 없음)
    assert "검토는 아래 입력칸의 글로 합니다" not in _texts(at, "caption")
    _click(at, "btn_tx_add")
    assert at.text_area(key="input_text").value == "정보: 본문을 읽음."
    assert "검토는 아래 입력칸의 글로 합니다" in _texts(at, "caption")


def test_hallucination_warning_shown_but_not_blocking(make_app, calls):
    # 40x20 그림(상한 300자)에 1,000자 넘는 글 → 경고만, 추가 버튼은 그대로 쓸 수 있다
    calls["reply"] = "정보: " + "가나다라마바사아자차" * 100
    at = make_app()
    _image_mode(at)
    _consent(at)
    _upload(at, _a())
    assert "읽은 글이 그림보다 훨씬 길어요" in _texts(at, "warning")
    assert not at.button(key="btn_tx_add").disabled
    assert not at.button(key="btn_run_review").disabled


def test_normal_transcript_has_no_hallucination_warning(make_app, calls):
    at = make_app()
    _image_mode(at)
    _consent(at)
    _upload(at, _a())
    w = _texts(at, "warning")
    assert "그림보다 훨씬 길어요" not in w and "되풀이" not in w


def test_copy_hint_visible_on_review_screen(make_app, calls):
    at = make_app()
    assert "글을 복사할 수 있다면 그게 제일 정확해요" in _texts(at, "info")
    _image_mode(at)
    assert "글을 복사할 수 있다면 그게 제일 정확해요" in _texts(at, "info")
    assert IMG
