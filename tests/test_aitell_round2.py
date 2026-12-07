# -*- coding: utf-8 -*-
"""AI 티 3차(창체·세특 서사 틀 제거): 프롬프트 덕목 목표 삭제, 변화 서사·진로 맺음·입력 복붙·
항목 상투어·문장 구조 획일 점검 (API 불필요)."""
import pytest

from core import gemini
from core.aitell import (
    CATEGORY_STOCK,
    HUMANIZE_RULES,
    NATURAL_STYLE_RULES,
    STYLE_CONTRAST_PAIRS_BY_SECTION,
    ai_tell_report,
    category_key,
    cross_section_overlap,
    example_overlap,
    source_copy,
    style_contrast_block,
    ungrounded_modifiers,
)

# 기존 테스트의 좋은 표본(라이브 0~16점대) — 새 점검이 오탐으로 점수를 올리면 안 된다.
NATURAL = (
    "학급 회의에서 사물함 정리 규칙 초안을 맡음. 반 전체 의견을 설문으로 모은 뒤 세 가지 안으로 나눠 "
    "칠판에 적고 장단점을 비교하게 함. 청소 당번을 두고 의견이 갈리자 요일별 시범 운영을 제안했고, "
    "2주 뒤 결과를 다시 논의하도록 회의 일정을 직접 챙김. 발표를 망설이던 학기 초와 달리 2학기에는 진행을 자청함."
)
GOOD = (
    "학급 회의에서 청소 당번 규칙 초안을 정리함. 반 전체 의견은 설문 2회로 모았음. "
    "의견이 갈리자 요일별 시범 운영을 제안했고 2주 뒤 결과를 다시 논의하도록 일정을 챙김. "
    "발표를 망설이던 태도에서 벗어나 회의 진행을 자청하는 변화가 드러남."
)
CLUB_GOOD = (
    "물의 끓는점 실험에서 온도계 읽는 일을 맡음. 측정값이 조마다 달라 같은 비커로 다시 재자고 제안함. "
    "부원 두 명과 기록표 양식을 고쳐 다음 주부터 그 양식을 씀."
)
NEW_KINDS = {"uniform_shape", "frame_opening", "career_closing", "category_stock", "source_copy"}


def _kinds(rep):
    return {f["kind"] for f in rep["findings"]}


def _titles(rep):
    return " ".join(f["title"] for f in rep["findings"])


# ── P0 a) 항목 작성 원칙에서 덕목 목표·서사 틀 삭제 ──
@pytest.mark.parametrize(
    "cat, banned",
    [
        ("자율·자치활동", ("리더십·협력·배려가 드러나는", "성장과 태도 변화에 초점")),
        ("동아리활동", ("지속성과 주도성이 드러나도록", "의미를 살린다", "심화 탐구")),
        ("진로활동", ("흐름으로 구성한다", "능동성")),
    ],
)
def test_category_guides_drop_virtue_goals(cat, banned):
    g = gemini.CATEGORY_GUIDES[cat]
    for b in banned:
        assert b not in g
    if cat != "동아리활동":
        assert "자료에 적혀 있을 때만" in g


def test_category_guides_new_wording():
    assert "덕목명은 쓰지 않는다" in gemini.CATEGORY_GUIDES["자율·자치활동"]
    assert "선언하지 않는다" in gemini.CATEGORY_GUIDES["동아리활동"]
    assert "없는 단계를 만들지 않는다" in gemini.CATEGORY_GUIDES["진로활동"]
    assert "희망 직업·학과로 끝맺지 않는다" in gemini.CATEGORY_GUIDES["진로활동"]


# ── P0 c) 세특 초안 진로 연결 ──
def test_draft_prompt_career_link_conditional():
    p = gemini.DRAFT_SYSTEM_PROMPT
    assert "희망 진로와 자연스럽게 연결" not in p
    assert "마지막 문장을 진로·학과 언급으로 끝내지 않는다" in p
    assert "자연스럽게 연결" not in gemini.CATEGORY_GUIDES["세특"]


# ── P0 d) HUMANIZE #1 할당제 제거, b) 변화 서술 금지 ──
def test_humanize_rule1_no_quota():
    lines = HUMANIZE_RULES.splitlines()
    r1 = next(l for l in lines if l.startswith("1."))
    assert "25자" not in r1 and "하나 이상" not in r1
    assert "내용에 따라 달라지게" in r1 and "정해진 개수·자리를 채우려고" in r1
    assert len(lines) <= 20
    assert any(l.startswith("16.") and "처음에는" in l and "점차" in l for l in lines)


# ── P1 h) 대체 어미 틱 ──
def test_prompt_ending_examples_use_source_verbs():
    r2 = next(l for l in HUMANIZE_RULES.splitlines() if l.startswith("2."))
    p3 = next(l for l in gemini.POLISH_SYSTEM_PROMPT.splitlines() if l.startswith("3. 개조식"))
    for block in (r2, gemini.ENDING_RULES, p3):
        assert "조사함·만듦·물음·고침" in block
    assert "이끎" not in r2 and "눈에 띔" not in r2
    assert "이끎" not in gemini.ENDING_RULES and "눈에 띔" not in p3


def test_nunetteum_and_ikkeum_tics():
    one = "자료를 표로 정리한 점이 눈에 띔. 발표 순서를 정함."
    two = "자료를 표로 정리한 점이 눈에 띔. 발표 순서를 바꾼 점이 눈에 띔. 회의를 이끎. 토론을 이끎."
    assert "눈에 띔" not in _titles(ai_tell_report(one))
    t = _titles(ai_tell_report(two))
    assert "「눈에 띔」" in t and "「이끎」" in t
    # '~한 점이 눈에 띔'은 띄어 써도 한 어미로 센다
    from core.aitell import _ending

    assert _ending("정리한 점이 눈에 띔") == "눈에띔"


# ── P2 j) 활동 프롬프트: HUMANIZE만, 상투어 목록 병합 ──
@pytest.mark.parametrize("section", ["autonomy", "club", "career", "behavior"])
def test_activity_prompt_humanize_only(section):
    inputs = {"club_type": "정규교육과정 동아리"} if section == "club" else {}
    p = gemini.build_activity_system_prompt(section, inputs)
    assert HUMANIZE_RULES in p and NATURAL_STYLE_RULES not in p
    assert p.count("[사람이 쓴 듯한 문장 원칙]") == 1


def test_stock_list_merged_into_humanize():
    r4 = next(l for l in HUMANIZE_RULES.splitlines() if l.startswith("4."))
    for label in ("이를 통해", "함양", "계기가", "관심을 가짐"):
        assert label in r4, label


# ── P2 k) 항목별 문체 대조 예시 ──
@pytest.mark.parametrize("section", ["autonomy", "club", "career"])
def test_section_contrast_block_injected(section):
    inputs = {"club_type": "정규교육과정 동아리"} if section == "club" else {}
    p = gemini.build_activity_system_prompt(section, inputs)
    block = style_contrast_block(section)
    assert block and block in p
    bad, good = STYLE_CONTRAST_PAIRS_BY_SECTION[section][0]
    assert bad in p and good in p


def test_behavior_has_no_section_contrast():
    assert style_contrast_block("behavior") == ""
    p = gemini.build_activity_system_prompt("behavior", {})
    assert "[이 항목의 문체 대조 예시" not in p


def test_section_examples_checked_for_copy():
    good = STYLE_CONTRAST_PAIRS_BY_SECTION["autonomy"][0][1]
    assert example_overlap("회의록을 씀. " + good)
    assert "example_copy" in _kinds(ai_tell_report("회의록을 씀. " + good))
    assert example_overlap(good, source=good) == []


# ── P0 b) 변화 칸이 비면 사용자 프롬프트에 금지 안내 ──
def test_user_prompt_change_empty_note():
    p = gemini.build_activity_user_prompt("autonomy", {"activities": "학급 회의 진행"})
    assert "[변화 서술 금지]" in p and "'변화·성장' 칸이 비어 있다" in p
    p2 = gemini.build_activity_user_prompt("career", {"activities": "직업 인터뷰"})
    assert "'관심 변화·확장' 칸이 비어 있다" in p2
    p3 = gemini.build_activity_user_prompt(
        "autonomy", {"activities": "학급 회의 진행", "change": "2학기에 진행을 자청함"}
    )
    assert "[변화 서술 금지]" not in p3
    assert "[변화 서술 금지]" not in gemini.build_activity_user_prompt("behavior", {"traits": "성실함"})


def test_change_narrative_ungrounded():
    draft = "처음에는 발표를 망설였으나 점차 회의 진행을 맡으며 변화를 보임."
    src = "학급 회의 진행을 맡음"
    found = ungrounded_modifiers(draft, src)
    assert "처음에는" in found and "점차" in found and any(w.startswith("변화를") for w in found)
    # 입력에 같은 어간이 있으면 근거 있음
    assert ungrounded_modifiers(draft, "처음에는 발표를 망설임. 점점 나아짐. 태도 변화가 있음") == []
    assert ungrounded_modifiers(draft, None) == []


# ── P0 c) 진로 맺음 ──
def test_career_closing_needs_source():
    text = "직업 인터뷰 질문지를 씀. 근무 시간 항목을 따로 묻기로 바꿈. 이를 바탕으로 간호 분야 진로를 구체화함."
    # source 없으면 판단하지 않는다(기존 호출 호환)
    assert "career_closing" not in _kinds(ai_tell_report(text))
    rep = ai_tell_report(text, source="직업 인터뷰 질문지 작성, 근무 시간 질문 추가")
    f = [x for x in rep["findings"] if x["kind"] == "career_closing"]
    assert f and f[0]["weight"] == 6
    # 입력 자료에 진로 근거가 있으면 지적하지 않는다
    assert "career_closing" not in _kinds(ai_tell_report(text, source="진로 인터뷰 활동, 간호"))


def test_career_closing_major_terms_and_false_positive_guard():
    text = "측정값을 다시 잼. 기록표를 고침. 결과를 건축 설계와 연결해 정리함."
    assert "career_closing" in _kinds(ai_tell_report(text, source="측정, 기록표", major="건축학과"))
    assert "career_closing" not in _kinds(ai_tell_report(text, source="측정, 기록표, 건축", major="건축학과"))
    # '과학과의' 같은 교과 나열은 학과로 보지 않는다
    t2 = "실험을 함. 결과를 표로 정리함. 수학과 과학과의 연결을 발표함."
    assert "career_closing" not in _kinds(ai_tell_report(t2, source="실험"))
    # 마지막 문장이 아니면 보지 않는다
    t3 = "진로 탐색 주간에 인터뷰를 함. 질문지를 두 번 고침."
    assert "career_closing" not in _kinds(ai_tell_report(t3, source="인터뷰"))


# ── P1 e) 입력 복붙 ──
def test_source_copy_strict_and_loose():
    src_self = "나는 친구들과 함께 학급 게시판을 새로 꾸미는 일을 맡아서 열심히 했다"
    draft = "친구들과 함께 학급 게시판을 새로 꾸미는 일을 맡아 날짜별 칸을 나눔."
    hits = source_copy(draft, {"학생 자기평가서": src_self})
    assert hits and hits[0][0] == "학생 자기평가서" and "학급 게시판을 새로 꾸미는" in hits[0][1]
    # 교사 관찰 메모는 6어절 겹침은 허용(8어절부터)
    assert source_copy(draft, {"교사 관찰 장면": src_self}) == []
    rep = ai_tell_report(draft, sources={"학생 자기평가서": src_self})
    f = [x for x in rep["findings"] if x["kind"] == "source_copy"]
    assert f and "행동·대상만 남기고 새로 쓰기" in f[0]["hint"]
    assert source_copy(draft, None) == [] and source_copy("", {"a": src_self}) == []


def test_source_copy_short_overlap_ok():
    assert source_copy("학급 게시판을 꾸밈. 칸을 나눔.", {"활동 내용": "학급 게시판을 꾸미는 일"}) == []


# ── P1 f) 새 상투어 + 항목별 상투어 ──
def test_new_stock_phrases():
    t = _titles(ai_tell_report("환경 문제에 관심을 가지고 자료를 찾음. 열정을 보임."))
    assert "관심을 가짐" in t and "열정/열의" in t
    # '바탕으로'는 세특 사실 문장에 1회는 정상(허용 0→1) — 2회부터 지적한다.
    assert "바탕으로" not in _titles(ai_tell_report("설문 결과를 바탕으로 안을 만듦. 게시함."))
    assert "바탕으로" in _titles(
        ai_tell_report("설문 결과를 바탕으로 안을 만듦. 의견을 바탕으로 고쳐 게시함.")
    )


@pytest.mark.parametrize(
    "cat, text",
    [
        ("자율·자치활동", "학급 분위기를 밝게 만들며 공동체 의식을 키움. 회의를 진행함."),
        ("동아리활동", "부원들과 협력하여 실험을 함. 탐구 의지를 드러냄."),
        ("진로활동", "직업 탐색으로 시야를 넓힘. 꿈을 구체화함."),
    ],
)
def test_category_stock(cat, text):
    assert "category_stock" in _kinds(ai_tell_report(text, cat))
    assert "category_stock" not in _kinds(ai_tell_report(text))  # 기존 시그니처 호환


def test_category_key_mapping():
    assert category_key("자율·자치활동") == category_key("autonomy") == category_key("자율활동") == "autonomy"
    assert category_key("동아리활동") == "club" and category_key("career") == "career"
    assert category_key("행동특성 및 종합의견") is None and category_key("세특") is None
    assert category_key(None) is None
    assert set(CATEGORY_STOCK) == {"autonomy", "club", "career"}


# ── P1 i) 덕목명+발휘·실천 ──
def test_virtue_exercise_regex():
    for s in ("모둠에서 리더십을 발휘함.", "공동체 의식을 실천함.", "친구에게 배려를 보여 줌.", "협력이 보여짐."):
        assert "덕목명" in _titles(ai_tell_report(s + " 자료를 정리함.")), s
    assert "덕목명" not in _titles(ai_tell_report("부원과 협력하여 표를 만듦. 자료를 정리함."))


# ── P1 g) 문장 구조 획일 ──
def test_uniform_shape():
    t = (
        "자료를 찾아 읽으며 핵심을 정리함. 모둠원과 의견을 나누며 순서를 정함. "
        "발표 자료를 만들며 그림을 넣음. 질문을 받으며 답을 보탬."
    )
    rep = ai_tell_report(t)
    f = [x for x in rep["findings"] if x["kind"] == "uniform_shape"]
    assert f and f[0]["weight"] == 6
    # 연결어미 없는 짧은 사실 나열은 이 점검 대상이 아님(길이 점검이 맡음)
    plain = "자료를 찾음. 순서를 정함. 그림을 넣음. 답을 보탬."
    assert "uniform_shape" not in _kinds(ai_tell_report(plain))
    # '위해·통해'는 연결어미로 세지 않는다
    from core.aitell import _clause_shape

    assert _clause_shape("발표를 위해 자료를 찾음") == 0


def test_frame_opening():
    t = "국어 시간에 시를 읽음. 토론 활동에서 반론을 맡음. 발표 과정에서 자료를 고침. 질문을 받음."
    rep = ai_tell_report(t)
    f = [x for x in rep["findings"] if x["kind"] == "frame_opening"]
    assert f and f[0]["count"] == 3
    assert "frame_opening" not in _kinds(ai_tell_report("국어 시간에 시를 읽음. 반론을 맡음. 자료를 고침."))


# ── P2 l) 길이 균일 ──
def test_uniform_length_ratio_condition():
    # 변동계수 0.2~0.25 사이 + 최장/최단 1.8배 미만이면 지적
    import statistics

    from core.aitell import _sentences

    def body(n):
        return "가" * (n - 1) + "함"

    text = ". ".join(body(n) for n in (10, 11, 12, 17)) + "."
    lens = [len(s) for s in _sentences(text)]
    cv = statistics.pstdev(lens) / statistics.mean(lens)
    assert 0.2 <= cv < 0.25 and max(lens) / min(lens) < 1.8
    assert "uniform_length" in _kinds(ai_tell_report(text))
    # 최장/최단 대비가 크면(1.8배 이상) 지적하지 않는다
    text2 = ". ".join(body(n) for n in (8, 10, 11, 12, 16)) + "."
    lens2 = [len(s) for s in _sentences(text2)]
    assert statistics.pstdev(lens2) / statistics.mean(lens2) >= 0.2 and max(lens2) / min(lens2) >= 1.8
    assert "uniform_length" not in _kinds(ai_tell_report(text2))


# ── 좋은 표본 회귀: 새 점검이 오탐하지 않음 ──
@pytest.mark.parametrize("text", [NATURAL, GOOD, CLUB_GOOD])
def test_good_samples_no_new_findings(text):
    base = ai_tell_report(text)
    assert not (_kinds(base) & NEW_KINDS)
    for cat in ("자율·자치활동", "동아리활동", "진로활동"):
        rep = ai_tell_report(text, cat, source=text, sources={"활동 내용": "청소 당번"})
        assert not (_kinds(rep) & NEW_KINDS), cat
        assert rep["score"] <= 16


def test_activity_ai_tell_wiring():
    inputs = {
        "activities": "직업 인터뷰 질문지를 쓰고 근무 시간 질문을 따로 넣음",
        "interest": "",
    }
    text = "직업 인터뷰 질문지를 씀. 근무 시간 질문을 따로 넣음. 이 경험으로 간호 분야 진로를 구체화함."
    rep = gemini._activity_ai_tell("career", text, inputs, "간호학과")
    kinds = _kinds(rep)
    assert "career_closing" in kinds and "category_stock" in kinds


# ── cross_section_overlap (순수 함수) ──
def test_cross_section_overlap():
    texts = {
        "자율": "학급 회의에서 청소 당번 규칙 초안을 정리함.",
        "동아리": "동아리 회의에서 청소 당번 규칙 초안을 다시 씀.",
        "진로": "직업 인터뷰를 함.",
    }
    hits = cross_section_overlap(texts)
    assert ("자율", "동아리", "청소 당번 규칙") in hits
    assert not any("진로" in (a, b) for a, b, _ in hits)
    assert cross_section_overlap({}) == [] and cross_section_overlap(None) == []
