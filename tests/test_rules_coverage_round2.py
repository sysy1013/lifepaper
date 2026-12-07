# -*- coding: utf-8 -*-
"""규칙 커버리지 2차 보강(2026-12-07) — 놓침 잡기 + 오탐 줄이기.

각 신규·수정 패턴마다 양성(잡아야 함)과 음성(잡으면 안 됨) 예시를 함께 둔다.
"""
import pytest

from core.activities import (
    CLUB_TYPE_SELF,
    check_draft,
    negative_traits,
    officer_warnings,
)
from core.rules import _check_english_usage_issues, rule_based_filter


def _ids(text):
    return {f["rule_id"] for f in rule_based_filter(text)}


def _words(text, rid):
    return [f["word"] for f in rule_based_filter(text) if f["rule_id"] == rid]


# ── 1) 학교명 줄임꼴 ──
@pytest.mark.parametrize(
    "text, word",
    [
        ("한빛고 학생회 활동에 참여함.", "한빛고"),
        ("2026학년도 한빛고 축제를 기획함.", "한빛고"),
        ("한빛고의 전통을 조사함.", "한빛고"),
        ("대원고 체육대회 응원을 준비함.", "대원고"),
    ],
)
def test_school_short_name_caught(text, word):
    assert word in _words(text, "school_name")


@pytest.mark.parametrize("text", ["OO고 학생회장으로 활동함.", "○○고 축제에서 공연함.", "OO고등학교 학생으로서 노력함."])
def test_school_placeholder_flagged(text):
    assert "school_name" in _ids(text)


@pytest.mark.parametrize(
    "text",
    [
        "자료를 정리하고 학생회에 전달함.",
        "의견을 모으고 축제 부스를 운영함.",
        "최고의 결과를 얻음.",
        "참고 자료를 정리함.",
        "비판적 사고의 중요성을 깨달음.",
        "창고에서 물품을 정리함.",
        "광고의 표현 전략을 분석함.",
        "연구 보고에서 결론을 도출함.",
    ],
)
def test_school_short_name_negative(text):
    assert "school_name" not in _ids(text)


# ── 2) 기업·기관 상호, NGO ──
@pytest.mark.parametrize(
    "text, rid",
    [
        ("현대자동차 공장을 견학함.", "brand"),
        ("LG사이언스파크를 방문함.", "brand"),
        ("SK하이닉스 직무를 조사함.", "brand"),
        ("LG전자 연구원과 면담함.", "brand"),
        ("한국전력공사 직업체험에 참여함.", "brand"),
        ("대한적십자사 헌혈 캠페인에 참여함.", "institution"),
        ("굿네이버스 나눔 캠페인에 참여함.", "institution"),
        ("유니세프 캠페인을 홍보함.", "institution"),
        ("월드비전 모금 활동을 함.", "institution"),
        ("YMCA 프로그램에 참여함.", "institution"),
        ("서울교통공사 직무 체험에 참여함.", "institution"),
        ("한빛전자 본사를 견학함.", "brand"),
    ],
)
def test_company_and_ngo_caught(text, rid):
    assert rid in _ids(text)


def test_good_neighbors_not_brand_naver():
    assert "brand" not in _ids("굿네이버스 나눔 캠페인에 참여함.")
    assert "brand" in _ids("네이버 지식백과를 검색함.")


@pytest.mark.parametrize(
    "text",
    [
        "백두산 화산 활동을 조사함.",
        "도로 공사 현장의 소음을 측정함.",
        "기업 본사를 방문해 직무를 조사함.",
        "skill 향상을 위해 노력함.",
        "적십자 정신을 주제로 발표함.",
    ],
)
def test_company_and_ngo_negative(text):
    ids = _ids(text)
    assert "brand" not in ids and "institution" not in ids


# ── 3) 강사명 ──
@pytest.mark.parametrize(
    "text",
    ["홍길동 작가의 특강을 들음.", "김민수 박사의 강연을 들음.", "김 교수님의 강의를 들음.", "박지훈 변호사의 법률 특강을 들음."],
)
def test_lecturer_name_caught(text):
    assert "lecturer" in _ids(text)


@pytest.mark.parametrize(
    "text",
    [
        "이 교수님의 강의를 듣고 질문함.",
        "한 작가의 강연을 들음.",
        "심리학 교수의 강의를 들음.",
        "이번에 작가의 특강을 들음.",
        "인권 변호사의 강연을 요약함.",
        "유명 작가의 강연을 들음.",
        "전문가 강사의 특강을 들음.",
    ],
)
def test_lecturer_name_negative(text):
    assert "lecturer" not in _ids(text)


def test_lecturer_with_honorific_reported_once():
    # '홍길동 작가님'(기존 패턴)과 '홍길동 작가님의 특강'(신규) — 같은 rule 포함 관계는 한 행
    words = _words("홍길동 작가님의 특강을 들음.", "lecturer")
    assert len(words) == 1


# ── 4) 사교육 힌트 ──
@pytest.mark.parametrize(
    "text",
    ["인강을 들으며 복습함.", "과외를 받으며 공부함.", "미적분을 선행 학습함.", "입시 컨설팅을 받음.",
     "방문 학습지로 연산을 익힘.", "개인 레슨을 받으며 연습함."],
)
def test_private_edu_hint(text):
    assert "hint_private_edu" in _ids(text)


@pytest.mark.parametrize("text", ["활동 학습지를 작성함.", "개인강의 자료를 정리함.", "과외 활동 시간을 조사함."])
def test_private_edu_negative(text):
    assert "hint_private_edu" not in _ids(text)


# ── 5) 해외활동 ──
@pytest.mark.parametrize(
    "text",
    ["필리핀 봉사를 다녀옴.", "캐나다에서 지내며 영어를 익힘.", "미국에서 1년간 거주하며 문화를 익힘.", "호주에서 살았던 경험이 아니라 호주에서 살면서 배움."],
)
def test_overseas_caught(text):
    assert "overseas" in _ids(text)


@pytest.mark.parametrize(
    "text",
    ["미국에서 살던 이민자의 삶을 다룬 소설을 읽음.", "중국의 인구 정책을 조사함.", "인도 보행 환경을 조사함."],
)
def test_overseas_negative(text):
    assert "overseas" not in _ids(text)


def test_overseas_life_article_is_hint():
    ids = _ids("해외 생활 적응 문제를 다룬 기사를 읽음.")
    assert "overseas" not in ids and "hint_outside" in ids


# ── 6) 부모 직업 어순 변형 ──
@pytest.mark.parametrize(
    "text",
    [
        "아버지께서 의사이셨기에 의학에 관심을 가짐.",
        "어머니가 교장이셔서 학교 운영에 관심을 가짐.",
        "어머니의 직업인 간호사를 보며 진로를 정함.",
        "아버지 병원에서 일손을 도우며 환자를 관찰함.",
        "교감이신 아버지의 조언을 들음.",
    ],
)
def test_parent_status_caught(text):
    assert "parent_status" in _ids(text)


@pytest.mark.parametrize(
    "text",
    ["할머니 병원 진료에 동행함.", "교장 선생님의 훈화를 요약함.", "부모님과 정서적 교감을 나눔."],
)
def test_parent_status_negative(text):
    assert "parent_status" not in _ids(text)


# ── 7) 수상·장학·저자·MOOC·EBS·내신·청소년단체·외부체험 ──
@pytest.mark.parametrize(
    "text, rid",
    [
        ("과학 행사에서 입상함.", "competition"),
        ("글짓기에서 대상을 받음.", "competition"),
        ("장학생으로 뽑힘.", "scholarship"),
        ("제1저자로 논문을 작성함.", "paper_book"),
        ("공저자로 참여함.", "paper_book"),
        ("KMOOC 강좌를 수강함.", "mooc_afterschool"),
        ("k-mooc 강좌를 수강함.", "mooc_afterschool"),
        ("ebs 강의를 들음.", "brand"),
        ("내신 1.2를 유지함.", "score"),
        ("스카우트 대원으로 활동함.", "youth_org"),
        ("청소년 적십자 단원으로 봉사함.", "youth_org"),
        ("대학 연구실에서 실험을 체험함.", "hint_outside"),
        ("기업 인턴십에 참여함.", "hint_outside"),
        ("독서 골든벨에 참여함.", "hint_competition"),
    ],
)
def test_award_misc_caught(text, rid):
    assert rid in _ids(text)


@pytest.mark.parametrize(
    "text, rid",
    [
        ("연구 대상을 받아들임.", "competition"),
        ("동상의 재질을 조사함.", "competition"),
        ("내신 1학기 성적 산출 방식을 조사함.", "score"),
        ("스카우트 제의를 받은 선수의 기사를 읽음.", "youth_org"),
        ("celebs 문화를 조사함.", "brand"),
    ],
)
def test_award_misc_negative(text, rid):
    assert rid not in _ids(text)


# ── 8) '대회' 오탐 ──
@pytest.mark.parametrize("text", ["체육대회에서 계주를 맡음.", "단합대회를 기획함.", "운동회 준비를 도움."])
def test_school_event_is_hint_not_violation(text):
    ids = _ids(text)
    assert "competition" not in ids and "hint_competition" in ids


@pytest.mark.parametrize(
    "text",
    ["토론 대회 형식으로 수업을 진행함.", "경연 방식으로 발표함.", "세계 대회 우승 선수의 인터뷰 기사를 읽음.",
     "국제대회 개최 효과를 다룬 기사를 분석함."],
)
def test_competition_negative(text):
    assert "competition" not in _ids(text)


@pytest.mark.parametrize("text", ["전국 대회에 출전함.", "교내 과학 탐구 대회에서 입상함.", "세계 대회에 출전함."])
def test_competition_still_caught(text):
    assert "competition" in _ids(text)


# ── 9) 영문 표기 허용 ──
@pytest.mark.parametrize(
    "text",
    ["DNA 구조와 RNA 전사를 비교함.", "pH 측정과 LED 회로를 설계함.", "CO2 농도를 측정함.", "H2SO4 와 반응을 관찰함.",
     "MBTI 결과를 분석함.", "GDP와 ESG 지표를 비교함.", "STEAM 수업에서 3D 모델을 만듦."],
)
def test_english_allowed_terms(text):
    assert _check_english_usage_issues(text)[0] == []


@pytest.mark.parametrize("text, token", [("NaCl 결정을 관찰함.", "NaCl"), ("teamwork 역량을 키움.", "teamwork"), ("CO 표기를 씀.", "CO")])
def test_english_still_flagged(text, token):
    assert token in [i["word"] for i in _check_english_usage_issues(text)[0]]


# ── 10) 기타 오탐 ──
def test_license_system_negative():
    assert "license" not in _ids("국가 자격 제도를 조사함.")
    assert "license" not in _ids("자격 취득 요건을 정리함.")
    assert "license" in _ids("국가 자격증을 취득함.")


def test_mock_exam_without_score_is_hint():
    ids = _ids("모의고사 대비 학습 계획을 세움.")
    assert "mock_exam" not in ids and "hint_mock_exam" in ids
    assert "mock_exam" in _ids("모의고사 성적이 향상됨.")
    assert "mock_exam" in _ids("모의고사에서 2등급을 받음.")


def test_upper_percent_not_score_without_context():
    assert "score" not in _ids("상위 10% 안에 드는 집중력을 보임.")
    assert "score" in _ids("성적 상위 10% 안에 듦.")


def test_outside_award_containment_dedup():
    words = _words("시장 표창을 받음.", "outside_award")
    assert words == ["시장 표창"]


def test_containment_dedup_keeps_other_rule_ids():
    ids = _ids("TOEIC 900점을 받음.")
    assert {"score", "language_test"} <= ids


# ── 11) activities: 부정 특성·임원·자율동아리 ──
@pytest.mark.parametrize(
    "text",
    ["불량 식품의 위험성을 조사함.", "불량품 판별 기준을 세움.", "다투는 친구들을 중재함.",
     "게으르지 않고 꾸준히 노력함.", "나태해지지 않도록 계획을 세움.", "산만하지 않게 정리함."],
)
def test_negative_trait_false_positive(text):
    assert negative_traits(text) == []


@pytest.mark.parametrize("text", ["수업 중 산만한 모습을 보임.", "친구와 자주 다툼.", "과제를 미제출함.", "불량한 태도를 보임."])
def test_negative_trait_still_caught(text):
    assert negative_traits(text)


@pytest.mark.parametrize(
    "text",
    ["학생회장 선거에서 공약 발표를 도움.", "회장단 회의에 참석함.", "총회장 정리를 맡음.", "학급 임원 선거 진행을 도움.",
     "대회장 안전 점검을 도움."],
)
def test_officer_warning_negative(text):
    assert officer_warnings(text) == []


def test_officer_warning_still_warns():
    assert officer_warnings("학급 회장으로 활동함.")


def test_self_club_over_30_chars_with_ascii():
    # 31자: 영문·숫자가 섞여 바이트(90)는 안 넘어도 글자 수 30자 초과
    text = "AI 2026 로봇 코딩 동아리에서 센서 제어를 익힘 abc"
    assert len(text) > 30
    r = check_draft("club", text, {"club_type": CLUB_TYPE_SELF}, guide_active=False)
    assert r["bytes"] <= r["limit_bytes"]
    assert r["over_limit"] is True


def test_self_club_within_30_chars_ok():
    text = "로봇 코딩 동아리에서 센서 제어를 익힘"
    r = check_draft("club", text, {"club_type": CLUB_TYPE_SELF}, guide_active=False)
    assert r["over_limit"] is False
