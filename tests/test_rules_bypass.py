# -*- coding: utf-8 -*-
"""2026-12-02 보강: 부모 직업 어순·교외 기관장 상·입력 정규화 우회·성적 패턴·기관/대학/상호명,
검출 위치(spans)와 오류 리포트 연결, 규칙 단독 판정 수준(rulebook 'definite'). API 불필요."""
import pytest

from core.report import VERDICT_BANNED, VERDICT_CHECK, build_issue_report
from core.review import rule_findings_for_review, rules_only_review
from core.rulebook import rules_only_severity
from core.rules import neis_bytes, rule_based_filter, style_check

ZW = chr(0x200B)
FULLWIDTH_TOEIC = "".join(chr(ord(c) + 0xFEE0) for c in "TOEIC")


def _ids(text):
    return {f["rule_id"] for f in rule_based_filter(text, include_hints=False)}


@pytest.mark.parametrize(
    "text, rid",
    [
        ("아버지가 의사로 일하셔서 의학에 관심을 가짐.", "parent_status"),
        ("아버지께서 의사이셔서 병원 이야기를 자주 들음.", "parent_status"),
        ("부모님이 교사여서 교육에 관심이 많음.", "parent_status"),
        ("어머니가 변호사로 근무하시며 들려준 사례를 조사함.", "parent_status"),
        ("아버지 회사 견학에서 공정을 관찰함.", "parent_status"),
        ("구청장상을 받음.", "outside_award"),
        ("시장상 수상.", "outside_award"),
        ("도지사상을 받은 경험.", "outside_award"),
        ("국회의원상을 수상함.", "outside_award"),
        ("교육감 표창을 받음.", "outside_award"),
        ("봉사 표창을 받음.", "outside_award"),
        ("어학 연수 경험을 살림.", "overseas"),
        ("교환 학생으로 지내며 배움.", "overseas"),
        ("미국 교환학생 경험을 발표함.", "overseas"),
        ("서울" + ZW + "대 진학을 목표로 함.", "university_name"),
        (FULLWIDTH_TOEIC + " 900점을 받음.", "language_test"),
        ("T O E I C 공부를 함.", "language_test"),
        ("特許 출원을 함.", "ip_right"),
        ("전교 1등을 함.", "score"),
        ("석차 3등을 기록함.", "score"),
        ("내신 1.2등급 유지.", "score"),
        ("2등급 향상을 이룸.", "score"),
        ("백분위 98을 받음.", "score"),
        ("AP 시험을 준비함.", "score"),
        ("SAT 1500점.", "score"),
        ("IB 시험 과목을 공부함.", "score"),
        ("한국과학기술원 연구실을 방문함.", "university_name"),
        ("국립과천과학관 견학.", "institution"),
        ("국립중앙박물관에서 관람함.", "institution"),
        ("한국은행 경제 교육에 참여함.", "institution"),
        ("구청 주최 행사에 참가함.", "institution"),
        ("하버드 강의를 들음.", "university_name"),
        ("MIT 공개 강의.", "university_name"),
        ("Harvard 강연.", "university_name"),
        ("SNU 캠프.", "university_name"),
        ("YouTube 영상을 봄.", "brand"),
        ("Google 문서로 작성.", "brand"),
        ("챗지피티를 활용함.", "brand"),
        ("노션으로 정리함.", "brand"),
        ("카톡으로 공유함.", "brand"),
        ("메가스터디 강의를 들음.", "brand"),
        ("EBS 강의를 수강함.", "brand"),
    ],
)
def test_new_detections(text, rid):
    assert rid in _ids(text), (text, rule_based_filter(text, include_hints=False))


@pytest.mark.parametrize(
    "text",
    [
        "고려대장경의 제작 과정을 조사함.",
        "성균관대사성의 역할을 탐구함.",
        "출력 기대회로를 설계함.",
        "대회의실에서 토론함.",
        "좌표평면 위 3점을 지나는 원의 방정식을 구함.",
        "통계에서 상위 10% 구간을 계산함.",
        "배운 내용의 30% 이상 복습함.",
        "자기평가 5점 만점 평가에서 꾸준히 개선함.",
        "서울대공원에서 동물 행동을 관찰함.",
        "logistics 개념을 정리함.",
        "the steps to delete",
        "어머니가 학부모 대표로 활동함.",
        "할머니 병원 진료에 동행함.",
        "영상을 시청함.",
        "학교 과학관에서 실험함.",
        "전통시장 상인을 인터뷰함.",
        "시장 상황을 분석함.",
        "캔바스에 그림을 그림.",
    ],
)
def test_no_false_positive(text):
    assert rule_based_filter(text, include_hints=False) == []


def test_findings_carry_original_spans():
    text = "서울" + ZW + "대 진학, 서울" + ZW + "대 탐방."
    f = rule_based_filter(text, include_hints=False)[0]
    assert f["word"] == "서울" + ZW + "대"
    assert f["start"] == 0 and f["end"] == 4
    assert [tuple(s) for s in f["spans"]] == [(0, 4), (9, 13)]
    for s, e in f["spans"]:
        assert text[s:e] == f["word"]


def test_report_uses_spans_not_substring():
    # '대회의실'의 '대회'는 규칙이 제외했으므로 리포트 행이 생기면 안 된다.
    text = "대회의실에서 회의함. 토론 대회에 참가함."
    rows = build_issue_report(text, rule_based_filter(text))
    comp = [r for r in rows if r["rule_id"] == "competition"]
    assert comp and all(text[r["start"] : r["end"]] == "대회" for r in comp)
    assert all(r["start"] > text.index("토론") for r in comp)


def test_report_rechecks_rules_when_spans_missing():
    text = "대회의실에서 회의함. 토론 대회에 참가함."
    findings = [{k: v for k, v in f.items() if k not in ("spans", "start", "end")}
                for f in rule_based_filter(text)]
    rows = [r for r in build_issue_report(text, findings) if r["rule_id"] == "competition"]
    assert len(rows) == 1 and rows[0]["start"] > text.index("토론")


def test_review_definite_rules_are_banned():
    text = "TOEIC 900점을 받고 특허 출원을 함. 구글 문서를 씀. 지식재산권의 종류를 조사함."
    items = {f["word"]: f for f in rule_findings_for_review(text, [])}
    assert items["TOEIC"]["severity"] == "위반"
    assert items["특허 출원"]["severity"] == "위반"
    assert items["구글"]["severity"] == "주의"
    assert items["지식재산권"]["severity"] == "주의"
    rows = build_issue_report(text, list(items.values()))
    verdict = {r["word"]: r["verdict"] for r in rows if r["category"] == "기재금지"}
    assert verdict["TOEIC"] == VERDICT_BANNED and verdict["구글"] == VERDICT_CHECK


def test_rules_only_severity_hints_stay_check():
    assert rules_only_severity("hint_competition", "전국 규모 대회") == "주의"
    assert rules_only_severity("score", "TOEIC 900점") == "주의"
    assert rules_only_severity("language_test", "TOEIC") == "위반"


def test_masked_review_drops_spans():
    mask = [("홍길동", "《비공개1》")]
    out = rules_only_review("홍길동은 토론 대회에 참가함.", [], mask)
    assert out and all("spans" not in f for f in out)


def test_neis_bytes_crlf_and_astral():
    assert neis_bytes("가\r\n나") == neis_bytes("가\n나") == 7
    assert neis_bytes(chr(0x1F600)) == 4
    assert neis_bytes("a가") == 4


def test_special_chars_emoji_arrow_araea():
    zwj_family = chr(0x1F468) + chr(0x200D) + chr(0x1F469) + chr(0x200D) + chr(0x1F467)
    for t in ("실험 결과 " + chr(0x2192) + " 결론", "국어" + chr(0x318D) + "수학", "좋음 " + chr(0x1F600), zwj_family):
        assert any("특수문자" in w for w in style_check(t)), t
