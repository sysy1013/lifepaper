# -*- coding: utf-8 -*-
"""쪽을 넘어간 과목 잇기(cee4d94) — 테스트 설계팀 4관점.

(1) 경계값: 표시만/표시가 첫 그림/머리글 우선/같은 과목 머리글 반복/겹친 줄/3장 이상/빈·실패 중간 장
(2) 개인정보: 앞 장 꼬리(context_tail)는 가린 글만, 응답 토큰은 복원
(3) 비용·호출 수: 자동은 한 장씩, 다시 넣으면 캐시, 순서만 바꾸면 다시 읽지 않음
(4) 안내 문구: JOINED_NOTE 개수, PAGE_ORDER_HINT는 2장 이상일 때만

실제 API·비밀값 없음. 패턴은 tests/test_image_autotx_app.py를 따른다.
"""
import pytest
from _st_compat import state_keys

from core import gemini
from core.masking import apply_mask, extend_mask_map
from core.parsing import split_by_subject, subject_headers

from test_image_autotx_app import (  # noqa: F401  (fixture 재사용)
    _a, _b, _c, _click, _consent, _image_mode, _load, _rerun, _texts, _upload, make_app,
)

MARK = gemini.CONTINUE_MARK


# ── 순수 함수 ──
@pytest.fixture
def join():
    ns = _load(
        "_split_mark", "_join_transcripts",
        extra={"subject_headers": subject_headers, "CONTINUE_MARK": MARK},
    )
    return ns["_join_transcripts"]


@pytest.fixture
def tail_fn():
    ns = _load(
        "TX_CONTEXT_TAIL_CHARS", "_context_tail",
        extra={"apply_mask": apply_mask, "subject_headers": subject_headers},
    )
    return ns["_context_tail"]


# (1) 경계값 — 표시
def test_mark_without_prior_text_is_stripped_not_counted(join):
    st = {}
    assert join([f"{MARK} 탐구하고 정리함."], st) == "탐구하고 정리함."
    assert st["joined"] == 0


def test_mark_only_chunk_adds_nothing(join):
    st = {}
    assert join(["정보: 가.", MARK, f"  {MARK}  \n "], st) == "정보: 가."
    assert st["joined"] == 0


def test_mark_on_first_image_then_new_subject(join):
    st = {}
    out = join([f"{MARK} 앞 쪽에서 이어진 글.", "수학: 나."], st)
    assert out == "앞 쪽에서 이어진 글.\n\n수학: 나." and st["joined"] == 0
    assert MARK not in out


def test_mark_with_leading_whitespace_is_still_stripped(join):
    st = {}
    assert join(["정보: 가", f"\n  {MARK}나."], st) == "정보: 가 나." and st["joined"] == 1


def test_none_and_blank_chunks_are_skipped(join):
    st = {}
    assert join([None, "  ", "정보: 가", None, "\n\n", f"{MARK} 나"], st) == "정보: 가 나"
    assert st["joined"] == 1


# (1) 경계값 — 머리글 우선
def test_header_first_wins_over_mark(join):
    st = {}
    out = join(["국어: 가.", f"{MARK} 수학: 나.\n이어서 풂."], st)
    assert out == "국어: 가.\n\n수학: 나.\n이어서 풂." and st["joined"] == 0


def test_same_subject_header_repeated_on_next_page_gives_two_blocks(join):
    # 다음 쪽 첫머리에 같은 과목명이 다시 찍혀 있으면 머리글 규칙상 새 블록이 된다(현재 동작 고정).
    st = {}
    out = join(["화학Ⅰ: 산화 환원을", "화학Ⅰ: 탐구함."], st)
    assert out == "화학Ⅰ: 산화 환원을\n\n화학Ⅰ: 탐구함." and st["joined"] == 0
    assert [s for s, _ in split_by_subject(out)] == ["화학Ⅰ", "화학Ⅰ"]


def test_overlap_line_that_is_a_header_is_kept_once(join):
    # 1쪽 마지막 줄 = 2쪽 첫 줄 = '화학Ⅰ: 산화'(캡처가 겹침)
    out = join(["국어: 가.\n\n화학Ⅰ: 산화", "화학Ⅰ: 산화\n환원을 탐구함."])
    assert [s for s, _ in split_by_subject(out)] == ["국어", "화학Ⅰ"]
    assert out.count("화학Ⅰ: 산화") == 1


def test_different_header_on_new_page_still_new_block(join):
    st = {}
    out = join(["국어: 가.\n\n화학Ⅰ: 산화", "물리학Ⅰ: 힘\n운동을 탐구함."], st)
    assert [s for s, _ in split_by_subject(out)] == ["국어", "화학Ⅰ", "물리학Ⅰ"]
    assert st["joined"] == 0


def test_stray_mark_mid_text_is_removed(join):
    st = {}
    out = join(["정보: 가를", f"읽고 {MARK} 정리함.\n{MARK}\n다음 줄 {MARK}"], st)
    assert MARK not in out
    assert out == "정보: 가를 읽고 정리함.\n\n다음 줄"
    assert st["joined"] == 1
    assert join([f"정보: 가{MARK}{MARK}나"]) == "정보: 가 나"


# (1) 경계값 — 겹친 줄
def test_overlap_only_chunk_adds_nothing(join):
    st = {}
    assert join(["정보: 가\n끝 줄", f"{MARK} 끝 줄"], st) == "정보: 가\n끝 줄"
    assert st["joined"] == 0


def test_overlap_compares_stripped_lines(join):
    st = {}
    assert join(["정보: 가\n  겹친 줄  ", f"{MARK}  겹친 줄 \n다음."], st) == "정보: 가\n  겹친 줄 다음."
    assert st["joined"] == 1


def test_overlap_not_removed_when_only_similar(join):
    st = {}
    out = join(["정보: 가\n겹친 줄", "겹친  줄\n다음."], st)  # 공백 수가 다르면 다른 줄
    assert out == "정보: 가\n겹친 줄 겹친  줄\n다음." and st["joined"] == 1


def test_legit_repeated_identical_line_is_dropped_known_tradeoff(join):
    # 실제로 같은 문장이 쪽 끝·다음 쪽 첫 줄에 두 번 있으면 한 번만 남는다(현재 규칙의 한계, 고정).
    st = {}
    out = join(["정보: 가\n- 실험함.", "- 실험함.\n- 정리함."], st)
    assert out.count("- 실험함.") == 1 and st["joined"] == 1


def test_overlap_only_checks_first_line(join):
    out = join(["정보: 가\n줄1\n줄2", "줄1\n줄2\n줄3"])
    assert out == "정보: 가\n줄1\n줄2 줄1\n줄2\n줄3"


# (1) 경계값 — 여러 장
def test_three_plus_pages_chain(join):
    st = {}
    out = join(["정보: 가", f"{MARK} 나", f"{MARK} 다", "수학: 라", "이어진 마"], st)
    assert out == "정보: 가 나 다\n\n수학: 라 이어진 마" and st["joined"] == 3
    assert [s for s, _ in split_by_subject(out)] == ["정보", "수학"]


def test_empty_middle_page_joins_across(join):
    st = {}
    assert join(["정보: 가", "", f"{MARK} 나"], st) == "정보: 가 나" and st["joined"] == 1


def test_join_is_order_sensitive(join):
    a, b = "국어: 시.\n\n화학Ⅰ: 산화", f"{MARK} 환원."
    assert join([a, b]) != join([b, a])
    assert join([b, a]).startswith("환원.")


# (2) 개인정보 — 꼬리
def test_tail_never_contains_detected_name_anywhere(tail_fn):
    prev = "이름: 박서연\n국어: " + "가나다 " * 70 + "\n화학Ⅰ: 학생 박서연은 산화를 탐구"
    mmap, found = extend_mask_map([prev], [])
    assert "박서연" in found
    t = tail_fn(prev, mmap)
    assert "박서연" not in t and "서연" not in t
    assert "(마지막 과목: 화학Ⅰ)" in t


def test_tail_short_text_is_fully_masked(tail_fn):
    prev = "정보: 학생 박서연은 탐구함."
    mmap, _ = extend_mask_map([prev], [])
    t = tail_fn(prev, mmap)
    assert "박서연" not in t and "《비공개" in t
    assert t.startswith("(마지막 과목: 정보)\n…")


def test_tail_masks_sidebar_word_even_without_context(tail_fn):
    # 사이드바 등록 단어(기준 맵)는 문맥 근거 없이도 가린다
    prev = "정보: 한빛반 친구들과 탐구함."
    t = tail_fn(prev, [("한빛반", "《비공개1》")])
    assert "한빛반" not in t and "《비공개1》" in t


def test_tail_cut_in_middle_of_token_leaves_no_fragment(tail_fn):
    for pad in range(185, 200):
        prev = "정보: 박서연 " + "라" * pad
        t = tail_fn(prev, [("박서연", "《비공개1》")]).replace("《비공개1》", "")
        # 온전한 토큰은 괜찮고, 반쪽 토큰·이름 조각은 없어야 한다
        assert "》" not in t and "《" not in t and "공개" not in t and "서연" not in t, pad


def test_tail_without_header_has_no_subject_line(tail_fn):
    assert tail_fn("그냥 이어진 글.", []) == "…그냥 이어진 글."
    assert tail_fn("   ", []) == ""


def test_tail_masks_school_name(tail_fn):
    prev = "정보: 서울한빛고등학교 과학 동아리에서 탐구함."
    mmap, _ = extend_mask_map([prev], [])
    t = tail_fn(prev, mmap)
    assert "서울한빛고등학교" not in t and "한빛" not in t and "《학교》" in t
    # 약칭 + 학교 단서도
    t2 = tail_fn("정보: 한빛고 축제에서 발표함.", [])
    assert "한빛고" not in t2 and "《학교》 축제" in t2


# ── AppTest ──
@pytest.fixture
def calls(monkeypatch):
    """가짜 글자 읽기. replies 항목이 예외면 그 호출에서 던진다."""
    rec = {"n": 0, "reply": "정보: 본문을 읽음.", "replies": [], "parts": [], "ctx": []}

    def fake(parts, key, **kw):
        rec["n"] += 1
        rec["parts"].append(len(list(parts)))
        rec["ctx"].append(kw.get("context_tail"))
        r = rec["replies"].pop(0) if rec["replies"] else rec["reply"]
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(gemini, "transcribe_images_with_gemini", fake)
    monkeypatch.setattr(gemini, "verify_transcription_with_gemini", lambda *a, **k: [])
    return rec


def _ready(make_app):
    at = make_app()
    _image_mode(at)
    _consent(at)
    return at


# (1)+(3) 3장 연쇄: 한 장씩, 둘째·셋째는 앞까지 이은 글의 꼬리를 문맥으로
def test_app_three_page_chain(make_app, calls):
    calls["replies"] = ["정보: 가를 읽고", f"{MARK} 나를 정리하고", f"{MARK} 다를 발표함."]
    at = _ready(make_app)
    _upload(at, _a(), _b(), _c())
    assert not at.exception
    assert calls["n"] == 3 and calls["parts"] == [1, 1, 1]
    assert calls["ctx"][0] is None
    assert "가를 읽고" in calls["ctx"][1] and "(마지막 과목: 정보)" in calls["ctx"][1]
    assert "가를 읽고 나를 정리하고" in calls["ctx"][2]
    assert at.session_state["image_transcript"] == "정보: 가를 읽고 나를 정리하고 다를 발표함."
    assert at.session_state["tx_joined"] == 2
    assert "쪽을 넘어간 과목 2곳" in _texts(at, "caption")


def test_app_empty_middle_page(make_app, calls):
    calls["replies"] = ["정보: 가를", "", f"{MARK} 읽음."]
    at = _ready(make_app)
    _upload(at, _a(), _b(), _c())
    assert calls["n"] == 3
    assert "가를" in calls["ctx"][2]
    assert at.session_state["image_transcript"] == "정보: 가를 읽음."
    assert at.session_state["tx_joined"] == 1


def test_app_failed_middle_page_then_recovers_incrementally(make_app, calls):
    calls["replies"] = ["정보: 가를", ConnectionError("down")]
    at = _ready(make_app)
    _upload(at, _a(), _b(), _c())
    assert not at.exception
    assert calls["n"] == 2  # 실패한 뒤 셋째 장은 보내지 않는다
    assert "image_transcript" not in state_keys(at)
    _rerun(at)
    assert calls["n"] == 2  # 같은 묶음으로 다시 부르지 않음
    # 그림 묶음이 바뀌면 캐시된 a는 다시 보내지 않고 b·c만
    _upload(at, _a())
    assert calls["n"] == 2
    calls["replies"] = [f"{MARK} 읽고", f"{MARK} 정리함."]
    _upload(at, _a(), _b(), _c())
    assert calls["n"] == 4 and calls["parts"] == [1, 1, 1, 1]
    assert "가를" in calls["ctx"][2]
    assert at.session_state["image_transcript"] == "정보: 가를 읽고 정리함."


# (2) 개인정보: 꼬리는 가린 글, 응답에 남은 토큰은 복원
def test_app_context_tail_masked_and_token_restored(make_app, calls):
    calls["replies"] = [
        "이름: 박서연\n정보: 학생 박서연은 산화 환원을",
        f"{MARK} 《비공개1》이 탐구함.",
    ]
    at = _ready(make_app)
    _upload(at, _a(), _b())
    ctx = calls["ctx"][1]
    assert ctx and "박서연" not in ctx and "《비공개1》" in ctx
    tx = at.session_state["image_transcript"]
    assert "박서연이 탐구함." in tx and "《비공개" not in tx
    # 이름이 보였으므로 이후 자동 읽기 중단
    assert at.session_state["_auto_tx_off"] is True


def test_app_first_page_never_gets_context(make_app, calls):
    at = _ready(make_app)
    _upload(at, _a())
    assert calls["ctx"] == [None]


# (3) 비용·호출 수
def test_app_readd_hits_cache_and_restores_join(make_app, calls):
    calls["replies"] = ["정보: 가를", f"{MARK} 읽음."]
    at = _ready(make_app)
    _upload(at, _a(), _b())
    assert calls["n"] == 2
    _upload(at, _a())
    assert calls["n"] == 2 and at.session_state["image_transcript"] == "정보: 가를"
    assert at.session_state["tx_joined"] == 0
    assert "쪽을 넘어간 과목" not in _texts(at, "caption")
    _upload(at, _a(), _b())
    assert calls["n"] == 2  # 캐시
    assert at.session_state["image_transcript"] == "정보: 가를 읽음."
    assert at.session_state["tx_joined"] == 1


def test_app_duplicate_image_sent_once(make_app, calls):
    at = _ready(make_app)
    _upload(at, _a(), ("a2.png", _a()[1], "image/png"))
    assert calls["n"] == 1


def test_app_reorder_does_not_reread_and_force_reads_all_at_once(make_app, calls):
    calls["replies"] = ["정보: 가를", f"{MARK} 읽음."]
    at = _ready(make_app)
    _upload(at, _a(), _b())
    before = at.session_state["image_transcript"]
    _upload(at, _b(), _a())
    # 서명이 순서와 무관 → 자동으로 다시 읽지 않고 이전 글을 그대로 둔다(안내로 '다시 읽기' 유도)
    assert calls["n"] == 2
    assert at.session_state["image_transcript"] == before
    assert "쪽 순서대로 넣어 주세요" in _texts(at, "caption")
    calls["reply"] = "정보: 전체를 한 번에 읽음."
    _click(at, "btn_transcribe")
    assert calls["n"] == 3 and calls["parts"][-1] == 2 and calls["ctx"][-1] is None
    assert at.session_state["image_transcript"] == "정보: 전체를 한 번에 읽음."
    assert "쪽을 넘어간 과목" not in _texts(at, "caption")  # 강제 읽기 뒤 잇기 표시 지움


# (4) 문구
def test_app_page_order_hint_only_with_two_or_more(make_app, calls):
    at = _ready(make_app)
    _upload(at, _a())
    assert "쪽 순서대로 넣어 주세요" not in _texts(at, "caption")
    _upload(at, _a(), _b())
    assert "쪽 순서대로 넣어 주세요" in _texts(at, "caption")


def test_app_joined_note_absent_when_nothing_joined(make_app, calls):
    calls["replies"] = ["정보: 가.", "수학: 나."]
    at = _ready(make_app)
    _upload(at, _a(), _b())
    assert at.session_state["tx_joined"] == 0
    caps = _texts(at, "caption")
    assert "쪽을 넘어간 과목" not in caps and "이어 붙임" not in caps


def test_app_joined_note_text_and_summary(make_app, calls):
    calls["replies"] = ["정보: 가", "나"]
    at = _ready(make_app)
    _upload(at, _a(), _b())
    caps = _texts(at, "caption")
    assert "🔗 쪽을 넘어간 과목 1곳을 앞 쪽에 이어 붙였어요" in caps
    assert "쪽을 넘어간 과목 1곳 이어 붙임" in caps


def test_joined_note_and_hint_constants():
    ns = _load("JOINED_NOTE", "PAGE_ORDER_HINT")
    assert ns["JOINED_NOTE"].format(n=3).count("3곳") == 1
    assert "{n}" in ns["JOINED_NOTE"]
    assert "다시 읽기" in ns["PAGE_ORDER_HINT"]
