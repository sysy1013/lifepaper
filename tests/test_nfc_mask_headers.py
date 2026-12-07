# -*- coding: utf-8 -*-
"""재현 고정: NFD 입력·CRLF·느슨한 토큰 복원 훼손·이메일 정규식 성능·과목 헤더 앞 본문/소제목 오인."""

import time
import unicodedata

from core.length import UNIT_BYTES, UNIT_CHARS, measure
from core.masking import (
    _EMAIL_PATTERN,
    apply_mask,
    build_mask_map,
    detect_pii,
    find_unrestored_tokens,
    remove_mask,
)
from core.parsing import _clean_extracted, read_uploaded_file, split_by_subject
from core.review import build_rules_only_result
from core.rules import neis_bytes, rule_based_filter
from core.textclean import normalize_input


def NFD(s: str) -> str:
    return unicodedata.normalize("NFD", s)


class _Upload:
    def __init__(self, name: str, data: bytes):
        self.name = name
        self._data = data

    def getvalue(self) -> bytes:
        return self._data


# ── 1) NFD(맥 조합형) 입력 ──
def test_nfd_text_is_masked_with_nfc_registered_name():
    t = NFD("이름: 김민수. 김민수는 발표를 주도함.")
    m = build_mask_map(["김민수"])
    out = apply_mask(t, m)
    assert "김민수" not in out and NFD("김민수") not in out
    assert out.count("《비공개1》") == 2


def test_nfd_registered_word_masks_nfc_text():
    m = build_mask_map([NFD("김민수")])
    assert apply_mask("김민수가 정리함.", m) == "《비공개1》가 정리함."


def test_nfd_detect_pii_name_then_mask():
    t = NFD("이름: 김민수. 김민수는 발표를 주도함.")
    names = detect_pii([t])
    assert "김민수" in names
    assert "김민수" not in unicodedata.normalize("NFC", apply_mask(t, build_mask_map(names)))


def test_nfd_input_normalized_rules_and_lengths_match_nfc():
    nfc = "토익 900점을 받았고 서울대학교 탐방함."
    nfd = NFD(nfc)
    assert nfd != nfc
    fixed = normalize_input(nfd)
    assert fixed == nfc
    want = sorted(f["word"] for f in rule_based_filter(nfc))
    assert len(want) == 3
    assert sorted(f["word"] for f in rule_based_filter(fixed)) == want
    assert len(fixed) == len(nfc)
    assert neis_bytes(fixed) == neis_bytes(nfc)
    # 분량 측정은 정규화 전 NFD 본문도 NFC와 같게 잰다.
    assert measure(nfd, UNIT_CHARS) == measure(nfc, UNIT_CHARS)
    assert measure(nfd, UNIT_BYTES) == measure(nfc, UNIT_BYTES)


def test_uploaded_nfd_file_is_nfc():
    nfc = "토익 900점을 받았고 서울대학교 탐방함."
    out = read_uploaded_file(_Upload("a.txt", NFD(nfc).encode("utf-8")))
    assert str(out) == nfc


# ── 2) CRLF ──
def test_clean_extracted_crlf_to_lf():
    assert _clean_extracted("가나\r\n다라\r마바") == "가나\n다라\n마바"
    out = read_uploaded_file(_Upload("a.txt", "가나\r\n다라".encode("utf-8")))
    assert str(out) == "가나\n다라" and len(out) == 5


# ── 3) 원문 '비공개 N'을 이름으로 바꾸지 않음 ──
def test_original_bare_bigonggae_number_not_restored_to_name():
    m = [("김민수", "《비공개1》"), ("박지영", "《비공개2》")]
    src = "토론을 비공개 2회 진행하고 김민수가 정리함."
    out = remove_mask(apply_mask(src, m), m)
    assert out == src
    assert "박지영" not in out
    # 붙여 쓴 '비공개2회'(단위 명사)도 건드리지 않는다.
    src2 = "토론을 비공개2회 진행함."
    assert remove_mask(apply_mask(src2, m), m) == src2


def test_mangled_attached_tokens_still_restored():
    m = build_mask_map(["홍길동"])
    assert remove_mask("비공개1는 발표함", m) == "홍길동는 발표함"
    assert remove_mask("비공개1》이 발표함", m) == "홍길동이 발표함"
    assert remove_mask("비공개1, 발표", m) == "홍길동, 발표"
    # 띄어 쓴 변형은 복원하지 않고 경고로 남긴다.
    out = remove_mask("비공개 1 발표", m)
    assert find_unrestored_tokens(out) == ["비공개 1"]


# ── 4) 이메일 정규식 성능 ──
def test_email_regex_linear_on_long_alnum_run():
    s = "a1" * 20000
    t0 = time.perf_counter()
    assert _EMAIL_PATTERN.findall(s) == []
    assert time.perf_counter() - t0 < 0.1


def test_email_regex_still_matches():
    assert _EMAIL_PATTERN.findall("연락 abc.d_e@ex-ample.co.kr 로") == ["abc.d_e@ex-ample.co.kr"]


# ── 5) 첫 과목 헤더 앞 본문·소제목 오인 ──
def test_subheadings_not_treated_as_subjects_and_findings_kept():
    t = "유네스코 강연을 듣고 토익 900점 받음.\n탐구 질문: 탄소세는 효과적인가.\n핵심 개념: 외부효과를 정리함."
    segs = split_by_subject(t)
    assert segs == [("", t)]
    r = build_rules_only_result(t, segs, [], [])
    got = {f["word"] for f in r["findings"]}
    want = {f["word"] for f in rule_based_filter(t)}
    assert want and want <= got


def test_preamble_before_first_subject_kept():
    t = "토익 900점 받음.\n국어: 시를 낭송함.\n수학: 함수를 탐구함."
    segs = split_by_subject(t)
    assert segs[0] == ("", "토익 900점 받음.")
    assert [s for s, _ in segs[1:]] == ["국어", "수학"]
    r = build_rules_only_result(t, segs, [], [])
    got = {f["word"] for f in r["findings"]}
    assert {f["word"] for f in rule_based_filter(t)} <= got


def test_preamble_segment_report_ranges():
    from core.report import build_issue_report

    t = "토익 900점 받음.\n국어: 시를 낭송함.\n수학: 함수를 탐구함."
    segs = split_by_subject(t)
    r = build_rules_only_result(t, segs, [], [])
    rows = build_issue_report(t, r["findings"], subject_segments=segs)
    toeic = [row for row in rows if "토익" in row["word"]]
    assert toeic and all(row["start"] is not None and row["start"] < t.index("국어") for row in toeic)


def test_subject_with_label_tail_rejected_but_real_subjects_split():
    t = "국어: 시를 읽음.\n과학 탐구 질문: 왜 그런가.\n수학: 함수를 탐구함."
    segs = split_by_subject(t)
    assert [s for s, _ in segs] == ["국어", "수학"]
    assert "과학 탐구 질문: 왜 그런가." in segs[0][1]
