# -*- coding: utf-8 -*-
"""마스킹 강화 회귀 테스트 — detect_pii 오탐/누락, 단일 패스 치환, 변형 토큰 복원, NFKC."""

from core.masking import (
    apply_mask,
    build_mask_map,
    detect_pii,
    extend_mask_map,
    find_mask_word_conflicts,
    find_unrestored_tokens,
    remove_mask,
)
from core.privacy import KIND_EMAIL, KIND_PHONE, scan_identifying_risks

FW = lambda s: "".join(chr(ord(c) + 0xFEE0) if "0" <= c <= "9" else c for c in s)  # noqa: E731


# ── 1. detect_pii 오탐·누락 ──
def test_ordinary_words_across_two_texts_not_detected():
    a = "실험에서 오차를 줄이기 위해 자료를 조사해 신호의 세기를 비교함."
    b = "모둠 활동에서 오차를 분석하고 문헌을 조사해 신호의 의미를 정리함."
    found = detect_pii([a, b])
    for w in ("오차를", "조사해", "신호", "신호의", "오차", "정리함"):
        assert w not in found


def test_real_name_survives_30_template_texts():
    base = "자료를 조사해 오차를 줄이고 신호의 특성과 정확성을 이야기하며 전문가 의견을 정리함."
    texts = [base] * 30 + [base + " 홍길동은 실험을 주도함. 홍길동이 결과를 발표함."]
    found = detect_pii(texts)
    assert "홍길동" in found
    assert found == ["홍길동"]


def test_names_with_particles_detected():
    assert "홍길동" in detect_pii(["홍길동은 발표함. 홍길동이 정리함."])
    assert "김민수" in detect_pii(["김민수가 발표함. 김민수가 정리함."])


def test_soft_ending_name_needs_particle_or_context():
    # '지은'처럼 '은'으로 끝나는 이름: 조사 붙은 형태나 '학생' 문맥이 있으면 인정
    assert "김지은" in detect_pii(["김지은은 발표함. 김지은 정리함."])
    assert "김지은" in detect_pii(["김지은 학생은 성실함."])


def test_adjective_before_student_not_name():
    assert detect_pii(["성실한 학생으로 우수한 학생임."]) == []


def test_two_char_name_only_with_context():
    assert detect_pii(["이준 발표. 이준 정리. 신호 세기 신호 분석."]) == []
    assert "이준" in detect_pii(["이름: 이준"])
    assert "이준" in detect_pii(["이준 학생은 발표함."])


def test_common_3char_nouns_not_detected():
    t = "주인공의 정체성 이야기를 전문가 관점에서 이야기함. 주인공 정체성 장단점 정확성 신뢰성"
    assert detect_pii([t, t]) == []


def test_name_cap_prefers_context_over_frequency():
    names = ["김민수", "이서준", "박도윤", "최하준", "정시우", "강지호",
             "조예준", "윤주원", "장현우", "임건우", "한우진", "오선우"]
    texts = [f"{n} 학생은 탐구함." for n in names]
    found = detect_pii(texts)
    for n in names:
        assert n in found


# ── 2. 단일 패스 치환 (연쇄 오염 방지) ──
def test_no_cascade_when_word_is_token_substring():
    m = build_mask_map(["김민수", "공개"])
    masked = apply_mask("김민수 공개", m)
    assert masked == "《비공개1》 《비공개2》"
    assert remove_mask(masked, m) == "김민수 공개"


def test_digit_words_no_cascade():
    m = build_mask_map(["10101", "1"])
    text = "학번 10101, 1반"
    masked = apply_mask(text, m)
    assert "10101" not in masked
    assert remove_mask(masked, m) == text


def test_token_fragment_word_skipped_and_warned():
    m = build_mask_map(["비공개", "홍길동"])
    assert [w for w, _ in m] == ["홍길동"]
    warns = find_mask_word_conflicts(["비공개", "공개", "1", "홍길동"])
    assert any("비공개" in w for w in warns)
    assert any("'공개'" in w for w in warns)
    assert any("'1'" in w for w in warns)
    assert not any("홍길동" in w for w in warns)


def test_parentheses_around_token_preserved():
    m = build_mask_map(["20301"])
    text = "학생(20301)의 발표"
    assert remove_mask(apply_mask(text, m), m) == text


# ── 3. 변형 토큰 복원 ──
def test_mangled_tokens_restored():
    m = build_mask_map(["홍길동"])
    cases = {
        "《비공개 1》는 발표함": "홍길동는 발표함",
        "<<비공개1>>이 발표함": "홍길동이 발표함",
        "〈비공개1〉의 탐구": "홍길동의 탐구",
        "비공개1는 발표함": "홍길동는 발표함",
    }
    for src, want in cases.items():
        out = remove_mask(src, m)
        assert out == want, (src, out)
        assert find_unrestored_tokens(out) == []


def test_unknown_token_number_left_and_reported():
    m = build_mask_map(["홍길동"])
    out = remove_mask("《비공개7》 발표", m)
    assert out == "《비공개7》 발표"
    assert find_unrestored_tokens(out) == ["비공개7"]


def test_extend_mask_map_numbers_after_max_existing():
    base = [("홍길동", "《비공개5》")]
    extended, added = extend_mask_map(["김철수 학생이 발표함."], base)
    tokens = [t for _, t in extended]
    assert len(set(tokens)) == len(tokens)
    assert ("김철수", "《비공개6》") in extended


# ── 4. NFKC (전각·점 구분 전화번호, 전각 @) ──
def test_detect_fullwidth_and_dotted_phone_and_email():
    fw_phone = FW("010-1234-5678")
    at = chr(0xFF20)
    text = f"연락처 {fw_phone}, 010.1234.5678, 메일 kim{at}example.com"
    found = detect_pii([text])
    assert fw_phone in found  # 원문 표기 그대로 반환
    assert "010.1234.5678" in found
    assert f"kim{at}example.com" in found
    masked = apply_mask(text, build_mask_map(found))
    assert "1234" not in masked and "kim" not in masked


def test_phone_not_detected_inside_rrn():
    assert detect_pii(["주민등록번호 010101-3234567 확인"]) == ["010101-3234567"]


def test_privacy_scan_fullwidth_offsets():
    fw_phone = FW("010-1234-5678")
    text = f"연락 {fw_phone} 끝"
    risks = [r for r in scan_identifying_risks(text) if r["kind"] == KIND_PHONE]
    assert len(risks) == 1
    r = risks[0]
    assert text[r["start"]:r["end"]] == fw_phone == r["text"]
    at = chr(0xFF20)
    risks = scan_identifying_risks(f"메일 a{at}b.com")
    assert any(r["kind"] == KIND_EMAIL for r in risks)
