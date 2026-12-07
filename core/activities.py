# -*- coding: utf-8 -*-
"""창의적 체험활동(자율·자치/동아리/진로) + 행동특성 및 종합의견 작성 항목 사전 (순수 데이터·로직).

쪽수 표기: 2026학년도 학교생활기록부 기재요령(고등학교) **인쇄쪽**(PDF 쪽 - 6), core/rulebook.py와 동일.
원문: star.moe.go.kr 2026 기재요령(고등) PDF (교육부훈령 제555호 반영), 2026-11-30 직접 텍스트 추출로 확인.
- p.18-19  학교생활기록부 작성 시 유의사항(모든 항목 기재불가 13종, 학교 식별 정보, 허위·과장, 생성형 AI)
- p.77-78  제13조(창의적 체험활동상황) ①-⑫ (청소년단체 ⑪, 학교스포츠클럽 ⑧⑨, 입력 주체 ⑫)
- p.79-83  창의적 체험활동 기재 방법(입력 가능 체험활동 조건, 해외 활동, 자율탐구 소논문, 단순 나열 지양)
- p.83     자율·자치활동 / p.83-85 동아리활동 / p.85 진로활동
- p.158-159 행동특성 및 종합의견
- p.208    영역별 입력 가능 최대 글자수(교육정보시스템, 2026.): 한글 1자=3Byte, 영문·숫자 1Byte, 엔터 1Byte
'inferred' 표시가 붙은 항목은 원문 문구를 직접 적용한 것이 아니라 취지에서 추론한 것이다.
"""

import re
from dataclasses import dataclass, field

from core.rules import RULE_PATTERNS, collect_style_issues, neis_bytes, rule_based_filter

GUIDE = "2026 기재요령(고등)"
BYTES_PER_HANGUL = 3  # p.208 ※ 한글 1자 = 3Byte


@dataclass(frozen=True)
class InputField:
    key: str
    label: str
    help: str = ""
    required: bool = False


@dataclass(frozen=True)
class Rule:
    text: str  # 프롬프트·UI에 보이는 금지/유의 문구
    source: str  # 근거(쪽수·조항)
    inferred: bool = False  # True = 원문 직접 규정이 아니라 취지 추론


@dataclass(frozen=True)
class ActivitySection:
    key: str
    name: str
    category: str  # core.gemini.CATEGORY_GUIDES 키와 동일
    limit_chars: int
    writer: str
    limit_source: str
    inputs: tuple[InputField, ...]
    guide: tuple[Rule, ...]
    forbidden: tuple[Rule, ...] = field(default_factory=tuple)

    @property
    def limit_bytes(self) -> int:
        return self.limit_chars * BYTES_PER_HANGUL

    @property
    def target_chars(self) -> int:
        """생성 목표 분량 = 한도의 90%."""
        return int(self.limit_chars * 0.9)


# ── 모든 항목 공통 금지 (p.18-19) ──
COMMON_FORBIDDEN: tuple[Rule, ...] = (
    Rule("공인어학시험(TOEIC·TOEFL·HSK·JLPT·한자능력검정 등) 참여 사실·성적·수상", f"{GUIDE} p.18 유의사항 3-가"),
    Rule("교과·비교과 교내·외 대회 참여 사실·성적·수상(대회를 '행사'로 바꿔 쓰는 편법 포함, 교내 수상은 수상경력에만)", f"{GUIDE} p.18 유의사항 3-나 / p.61"),
    Rule("교외 기관·단체(장)에게 받은 교외상(표창장·감사장·공로상 포함)", f"{GUIDE} p.18 유의사항 3-다"),
    Rule("교내·외 인증시험 참여 사실·성적", f"{GUIDE} p.18 유의사항 3-라"),
    Rule("모의고사·전국연합학력평가 성적(원점수·석차·등급·백분위 일체) 및 관련 교내 수상", f"{GUIDE} p.18 유의사항 3-마"),
    Rule("논문 학회지 투고·등재·학회 발표 사실, 도서 출간 사실", f"{GUIDE} p.18 유의사항 3-바·사"),
    Rule("지식재산권(특허·실용신안·상표·디자인) 출원·등록 사실", f"{GUIDE} p.18 유의사항 3-아"),
    Rule("어학연수·해외 봉사 등 해외 활동실적과 관련 내용", f"{GUIDE} p.18 유의사항 3-자"),
    Rule("부모(친인척 포함)의 사회·경제적 지위 암시(직종·직업·직장·직위명)", f"{GUIDE} p.18 유의사항 3-차"),
    Rule("장학생·장학금 관련 내용", f"{GUIDE} p.18 유의사항 3-카"),
    Rule("구체적인 특정 대학명, 기관명(기구·단체·조직), 상호명, 강사명 — 교육관련기관(교육부·교육청·교육지원청 및 소속·직속기관)은 예외, 학교 밖 교육기관은 '학교 밖 교육기관(유형)'으로 통칭", f"{GUIDE} p.19 유의사항 3-타 / p.80"),
    Rule("자격증 명칭·취득 사실(자격증 취득상황 항목 외 입력 불가)", f"{GUIDE} p.19 유의사항 3-파"),
    Rule("재학 고교를 알 수 있는 내용(학교명·재단명·학교 축제명·학교 별칭)", f"{GUIDE} p.19 유의사항 4"),
    Rule("항목과 무관한 내용, 단순 사실의 과장·부풀림, 사실과 다른 허위 내용(입력 자료에 없는 사실 지어내기 금지)", f"{GUIDE} p.19 유의사항 5-가"),
)

# ── 창의적 체험활동 3개 영역 공통 (p.79-83) ──
CREATIVE_COMMON_FORBIDDEN: tuple[Rule, ...] = (
    Rule("학교가 주최·주관하지 않은 외부기관(시민단체 포함)·대학 등이 주최한 체험활동이나 과정 이수 실적(학교교육계획·교육감 승인 학교 밖 교육·타 고교·교육관련기관 주최로 학교장 승인한 국내 활동만 입력 가능)", f"{GUIDE} p.80 ➊다"),
    Rule("해외에서 실시한 창의적 체험활동(정규교육과정 자율·자치활동은 시수만 인정, 특기사항 미입력)", f"{GUIDE} p.81 ➊마 ※"),
    Rule("자율탐구활동 산출물(소논문 포함) 실적 — 제목·연구 주제·참여 인원·소요 시간. 사교육 개입 없이 학교 안에서 학생 주도로 한 자율탐구는 특기사항(역량·과정)만 기재 가능, '탐구보고서'로 바꿔 쓰는 편법 금지", f"{GUIDE} p.82 ➊바"),
    Rule("개별적 특성이 드러나지 않는 활동 실적의 단순 나열", f"{GUIDE} p.82 ➌가 ※"),
    Rule("같은 활동 실적을 다른 영역에 중복 입력", f"{GUIDE} p.77 제13조② 해설"),
    Rule("방과후학교 활동(수강) 내용", f"{GUIDE} p.159 ➊나(다른 항목에 입력할 수 없는 내용 예시) / p.209 표", inferred=True),
    Rule("K-MOOC·MOOC·KOCW 등 온라인 공개강좌 수강 — 창체에 명문 열거는 없으나 외부기관 주최 활동 입력 불가 조건에 해당", f"{GUIDE} p.80 ➊다 취지(세특은 p.118·149 명문)", inferred=True),
)

_AUTONOMY = ActivitySection(
    key="autonomy",
    name="자율·자치활동",
    category="자율·자치활동",
    limit_chars=500,  # p.208: 자율·자치활동 특기사항(3학년은 자율활동) 500자
    writer="학급 담임교사",  # p.78 제13조⑫
    limit_source=f"{GUIDE} p.208 (3학년은 '자율활동', 동일 500자)",
    inputs=(
        InputField("activities", "활동 내용", "학급·학교 자치활동, 학교 주최 행사, 주제 탐구 활동 등 실제로 한 활동", True),
        InputField("role", "역할·임원", "맡은 역할. 임원이면 '전교/학년/학급' 구분과 재임기간(예: 1학기 학급 반장(2026.03.01.-2026.08.18.))"),
        InputField("observation", "교사 관찰 장면", "교사가 직접 본 구체적 행동·발언·산출물"),
        InputField("change", "변화·성장", "활동 과정에서 보인 태도·참여도·협력의 변화"),
    ),
    guide=(
        Rule("활동 결과 평가보다 활동 과정에서 드러난 개별 행동 특성·참여도·협력도·실제 역할 위주로 쓴다", f"{GUIDE} p.83 ➍가"),
        Rule("정규교육과정·학교교육계획에 따른 주제 탐구 활동·공동체 자치활동은 이 영역에 쓴다", f"{GUIDE} p.83 ➍나"),
        Rule("임원은 '전교·학년·학급'을 밝히고 재임기간을 괄호로 병기한다(입력 자료에 있는 기간만)", f"{GUIDE} p.83 ➍다"),
        Rule("정량 기록이 가능하면 횟수·시간을 적을 수 있다(예: 학급회의(월 1회))", f"{GUIDE} p.82 ➌나"),
    ),
    forbidden=(
        Rule("임원 재임기간·직위를 입력 자료 없이 지어내기", f"{GUIDE} p.83 ➍다 / p.19 유의사항 5-가", inferred=True),
    ),
)

_CLUB = ActivitySection(
    key="club",
    name="동아리활동",
    category="동아리활동",
    limit_chars=500,  # p.208
    writer="해당 동아리 담당 교사",  # p.78 제13조⑫
    limit_source=f"{GUIDE} p.208 (자율동아리는 학년당 1개, 동아리명 포함 30자 이내 소개만: p.84)",
    inputs=(
        InputField("club_type", "동아리 유형", "정규교육과정 동아리 / 자율동아리 / 정규교육과정 이외 학교스포츠클럽", True),
        InputField("activities", "동아리 활동 내용", "동아리에서 실제로 한 활동·탐구·산출물", True),
        InputField("role", "개인 역할", "부원으로서 맡은 역할·기여"),
        InputField("observation", "교사 관찰 장면", "참여도·협력도·열성도가 드러난 구체적 장면"),
        InputField("change", "성장·변화", "활동 과정의 진보·태도 변화"),
    ),
    guide=(
        Rule("자기평가·상호평가·교사 관찰로 본 참여도·협력도·열성도·특별한 활동실적을 참고해 실제 활동과 역할 위주로 쓴다", f"{GUIDE} p.83 ➎가"),
        Rule("동아리 부서명·이수시간·유형 표기('(영어회화반)(34시간)', ': 자율동아리')는 시스템이 자동 표기하므로 본문에 되풀이하지 않는다", f"{GUIDE} p.84 ➎나 ※"),
        Rule("부득이 동아리를 바꾼 경우 동아리별로 따로 기록한다", f"{GUIDE} p.83 ➎가 ※"),
    ),
    forbidden=(
        Rule("고등학교 청소년단체 활동(보이스카우트·RCY 등): 단체명·특기사항 모두 입력 불가", f"{GUIDE} p.78 제13조⑪"),
        Rule("정규교육과정 이외 학교스포츠클럽: 클럽명만 입력, 특기사항 입력 불가 / 학교 밖에서 조직된 스포츠클럽 불인정", f"{GUIDE} p.78 제13조⑨ / p.85 ➎사·아5)"),
        Rule("자율동아리: 학년당 1개, 동아리명 포함 30자 이내 간단한 소개만(학기 중 구성한 자율동아리는 입력 불가)", f"{GUIDE} p.84 ➎다·라"),
        Rule("교외 동아리·학교 밖 단체 활동", f"{GUIDE} p.80 ➊다 / p.85 ➎아5) 취지", inferred=True),
    ),
)

_CAREER = ActivitySection(
    key="career",
    name="진로활동",
    category="진로활동",
    limit_chars=500,  # p.208 (2025 이전 700자 → 2026 500자, core.rules.NEIS_LIMITS와 동일)
    writer="학급 담임교사",  # p.78 제13조⑫
    limit_source=f"{GUIDE} p.208",
    inputs=(
        InputField("activities", "진로 탐색 활동", "학교 진로활동·진로 관련 체험·탐구 등 실제로 한 활동", True),
        InputField("interest", "관심 분야·진로희망", "참고용. 진로희망 자체는 별도 '희망분야' 칸에 입력(본문에 단정 기재하지 않음)"),
        InputField("counseling", "진로검사·상담 결과", "진로검사·진로상담에서 확인된 내용(교사·상담교사 관찰)"),
        InputField("change", "관심 변화·확장", "탐색 과정에서 바뀌거나 넓어진 관심"),
        InputField("observation", "교사 관찰 장면", "참여도·활동 의욕·태도 변화가 드러난 장면"),
    ),
    guide=(
        Rule("진로희망분야, 진로검사·상담 결과, 관심 분야, 진로희망 관련 활동 등 진로 특성이 드러나는 사항을 쓴다", f"{GUIDE} p.78 제13조⑥ / p.81 표"),
        Rule("특기·진로 관련 자질과 노력, 활동 참여도·의욕·태도 변화, 교사 상담·관찰·평가 내용을 실제 활동과 역할 위주로 쓴다", f"{GUIDE} p.85 ➏나"),
        Rule("학업·직업진로 계획서와 진로검사를 바탕으로 쓸 수 있다", f"{GUIDE} p.85 ➏다"),
        Rule("진로희망(희망분야·희망직업)은 특기사항 안의 별도 '희망분야' 칸에 입력되며 상급학교에 제공되지 않는다 → 본문 초안에 '희망분야' 줄을 넣지 않는다", f"{GUIDE} p.85 ➏가"),
    ),
    forbidden=(
        Rule("특정 대학·학과 진학 목표를 대학명과 함께 기재", f"{GUIDE} p.19 유의사항 3-타"),
        Rule("부모 직업과 엮은 진로 동기 서술(예: 가족의 직업을 보고 꿈을 가짐)", f"{GUIDE} p.18 유의사항 3-차"),
        Rule("대학·외부기관 주최 진로 캠프·강연·직업체험 기관명과 강사명", f"{GUIDE} p.19 유의사항 3-타 / p.80 ➊다"),
    ),
)

_BEHAVIOR = ActivitySection(
    key="behavior",
    name="행동특성 및 종합의견",
    category="행동특성 및 종합의견",
    limit_chars=300,  # p.208 (2025 이전 500자 → 2026 300자, core.rules.NEIS_LIMITS와 동일)
    writer="학급 담임교사",  # p.158 제16조①
    limit_source=f"{GUIDE} p.208",
    inputs=(
        InputField("traits", "행동특성 관찰", "1년간 학습·행동·인성 전반에서 지속적으로 관찰한 특성", True),
        InputField("episodes", "구체적 사례", "특성이 드러난 구체적 장면"),
        InputField("growth", "성장·발전 가능성", "학년 동안의 성장 정도·발전 가능성"),
        InputField(
            "evidence",
            "누가기록 근거",
            "부정적 특성을 쓸 때만: 날짜·장면이 적힌 누가기록(비워 두면 부정적 특성은 쓰지 않음)",
        ),
    ),
    guide=(
        Rule("학년 동안 지속적으로 관찰한 행동특성을 바탕으로 학생을 총체적으로 이해할 수 있는 종합의견을 문장으로 쓴다", f"{GUIDE} p.158 제16조①"),
        Rule("성장 정도·특기사항·발전 가능성을 고려해 학생의 성장을 지원하는 교육적 관점으로 쓴다", f"{GUIDE} p.158"),
        Rule("부정적 행동특성은 구체적 누가기록 근거가 있을 때만, 구체적으로 드러나게 쓴다(입력 자료에 없으면 쓰지 않음)", f"{GUIDE} p.158 ※"),
    ),
    forbidden=(
        Rule("다른 항목에 입력할 수 없는 내용(방과후학교 활동 등)", f"{GUIDE} p.159 ➊나"),
        Rule("영재교육기관(영재학교·영재학급·영재교육원) 수료 관련 내용(세특에 입력)", f"{GUIDE} p.159 ➊라"),
    ),
)

SECTIONS: dict[str, ActivitySection] = {
    s.key: s for s in (_AUTONOMY, _CLUB, _CAREER, _BEHAVIOR)
}
CREATIVE_SECTION_KEYS = ("autonomy", "club", "career")

CLUB_TYPE_REGULAR = "정규교육과정 동아리"
CLUB_TYPE_SELF = "자율동아리"
CLUB_TYPE_SPORTS = "정규교육과정 이외 학교스포츠클럽"
CLUB_TYPES = (CLUB_TYPE_REGULAR, CLUB_TYPE_SELF, CLUB_TYPE_SPORTS)
SELF_CLUB_LIMIT_CHARS = 30  # p.84 ➎다 ※ 동아리명과 공백 포함 30자 이내


class ActivityNotAllowed(ValueError):
    """기재요령상 특기사항을 쓸 수 없는 경우(예: 정규교육과정 이외 학교스포츠클럽)."""


def get_section(section: "str | ActivitySection") -> ActivitySection:
    """key('autonomy'·'club'·'career'·'behavior') 또는 한글명/카테고리명으로 항목을 찾는다."""
    if isinstance(section, ActivitySection):
        return section
    s = (section or "").strip()
    if s in SECTIONS:
        return SECTIONS[s]
    for sec in SECTIONS.values():
        if s in (sec.name, sec.category):
            return sec
    # 라벨 부분 문자열 매칭 ('자율·자치활동 (500자)', '자율활동' 등)
    if "행동특성" in s:
        return _BEHAVIOR
    if "자율" in s or "자치" in s:
        return _AUTONOMY
    if "동아리" in s:
        return _CLUB
    if "진로" in s:
        return _CAREER
    raise KeyError(f"알 수 없는 작성 항목: {section!r}")


def forbidden_rules(section) -> list[Rule]:
    """항목별 금지 규칙 전체(공통 + 창체 공통 + 항목 고유)."""
    sec = get_section(section)
    rules = list(COMMON_FORBIDDEN)
    if sec.key in CREATIVE_SECTION_KEYS:
        rules += list(CREATIVE_COMMON_FORBIDDEN)
    rules += list(sec.forbidden)
    return rules


def forbidden_hints(section) -> list[str]:
    """프롬프트·UI용 금지 사항 문구 목록 ('문구 (근거)' 형식, 추론은 [추론] 표시)."""
    return [
        f"{r.text} ({r.source}{', 추론' if r.inferred else ''})" for r in forbidden_rules(section)
    ]


def guide_lines(section) -> list[str]:
    """항목별 작성 원칙 문구 목록 ('문구 (근거)')."""
    return [f"{r.text} ({r.source})" for r in get_section(section).guide]


# 모든 RULE_PATTERNS rule_id는 p.18-19 공통 금지이거나(대부분) 창체에도 금지가 확인된 항목이라
# 네 항목 모두에 적용한다. 세특 전용 근거로 적힌 두 항목의 창체 적용 근거:
#   thesis/thesis_record: 창체 자율탐구 소논문 실적 기재 불가 p.82
#   mooc_afterschool: 방과후학교 p.159(다른 항목 입력 불가 내용), MOOC는 p.80 취지(추론)
#   youth_org: 고등학교 청소년단체 단체명·특기사항 입력 불가 p.78 제13조⑪
ALL_RULE_IDS: frozenset[str] = frozenset(r for *_x, r in RULE_PATTERNS) | {"thesis_record"}


def applicable_rule_ids(section) -> frozenset[str]:
    """이 항목의 생성 후 검사에 적용하는 core.rules rule_id 집합."""
    get_section(section)
    return ALL_RULE_IDS


def effective_limit_chars(section, inputs: dict | None = None) -> int:
    """입력(동아리 유형 등)을 반영한 실제 글자 한도. 스포츠클럽(정규 외)은 ActivityNotAllowed."""
    sec = get_section(section)
    if sec.key == "club":
        club_type = ((inputs or {}).get("club_type") or "").strip()
        if club_type == CLUB_TYPE_SPORTS or "스포츠클럽" in club_type:
            raise ActivityNotAllowed(
                "정규교육과정 이외 학교스포츠클럽은 동아리활동에 클럽명만 입력하고 특기사항은 "
                f"입력하지 않습니다({GUIDE} p.78 제13조⑨, p.85)."
            )
        if club_type == CLUB_TYPE_SELF or club_type.startswith("자율"):
            return SELF_CLUB_LIMIT_CHARS
    return sec.limit_chars


def is_self_club(section, inputs: dict | None) -> bool:
    if get_section(section).key != "club":
        return False
    club_type = str((inputs or {}).get("club_type") or "").strip()
    return club_type == CLUB_TYPE_SELF or club_type.startswith("자율")


def assert_school_allowed(section, inputs: dict | None, guide_active: bool | None = None) -> None:
    """본교 지침이 켜져 있으면 자율동아리 생성을 막는다(ActivityNotAllowed, AI 호출 전)."""
    if is_self_club(section, inputs) and _guide_active(guide_active):
        from core.schoolguide import SELF_CLUB_BLOCKED_MESSAGE

        raise ActivityNotAllowed(SELF_CLUB_BLOCKED_MESSAGE)


ADJUST_MIN_CHARS = 100  # 분량 조절 UI 글자 수 입력 기본 하한
ADJUST_MAX_CHARS = 3000
ADJUST_MIN_BYTES = 300  # 바이트 입력 기본 하한
ADJUST_MAX_BYTES = 9000


def adjust_input_bounds(base_chars: int, current: int = 0, by_bytes: bool = False) -> dict:
    """분량 조절 입력칸의 {min_value, max_value, default} (단위: by_bytes면 Byte, 아니면 글자).

    항목 한도(base_chars)가 UI 기본 하한보다 작으면(자율동아리 30자 = 90Byte) 하한을 한도로 낮춰
    기본값이 한도를 넘지 않게 한다 — 하한 = min(기본 하한, 한도), 기본값 = 한도(없으면 현재 분량).
    """
    base = int(base_chars or 0)
    if by_bytes:
        lo, hi = ADJUST_MIN_BYTES, ADJUST_MAX_BYTES
        base = base * BYTES_PER_HANGUL
    else:
        lo, hi = ADJUST_MIN_CHARS, ADJUST_MAX_CHARS
    if base:
        lo = max(min(lo, base), 1)
    default = min(max(base or int(current or 0), lo), hi)
    return {"min_value": lo, "max_value": hi, "default": default}


def input_text_present(section, inputs: dict | None) -> bool:
    """club_type 같은 선택값을 빼고 실제 서술 자료가 하나라도 있으면 True."""
    sec = get_section(section)
    return any(
        str((inputs or {}).get(f.key) or "").strip() for f in sec.inputs if f.key != "club_type"
    )


# ── 항목별 NEIS 한도 (p.208, 한글 1자 = 3Byte) ──
# 봉사·독서는 현재 작성 경로가 없어 한도표로만 둔다(검사 함수 neis_item_limit로 조회).
NEIS_ITEM_LIMITS: dict[str, tuple[int, int]] = {
    "behavior": (300, 900),
    "autonomy": (500, 1500),
    "club": (500, 1500),
    "career": (500, 1500),
    "subject": (500, 1500),
    "self_club": (SELF_CLUB_LIMIT_CHARS, SELF_CLUB_LIMIT_CHARS * BYTES_PER_HANGUL),
    "volunteer": (50, 150),
    "reading": (250, 750),  # 독서: 공통 250자 (과목별 500자 표기는 교사 확인)
}
# 공통과목(1·2학기 세특을 합산 500자로 입력) — 과목명에 이 낱말이 있으면 합산 경고
COMMON_SUBJECT_KEYWORDS = ("공통국어", "공통수학", "공통영어", "통합사회", "통합과학", "한국사", "과학탐구실험")
COMMON_SUBJECT_WARNING = "공통과목은 1·2학기 세특을 합산 500자(1500Byte) 이내로 입력합니다 — 학기별 분량 교사 확인"


def neis_item_limit(item: str) -> tuple[int, int]:
    """(글자, Byte) 한도. 알 수 없는 항목은 세특 기준."""
    return NEIS_ITEM_LIMITS.get(item, NEIS_ITEM_LIMITS["subject"])


def is_common_subject(subject: str) -> bool:
    s = "".join(str(subject or "").split())
    return any(k in s for k in COMMON_SUBJECT_KEYWORDS)


# ── 본교 지침 검사(결정적, 지침 본문을 쓰지 않음) ──
SELF_CLUB_WORD = "자율동아리"
SCHOOL_SELF_CLUB_REASON = "본교 지침: 자율동아리는 기재하지 않음 → 해당 내용 삭제"
SCHOOL_NEGATIVE_REASON = "본교 지침: 누가기록 근거 없는 부정적 행동특성 → 빼거나 성장 중심 표현으로"
# 2026-12-07 오탐 정리: '불량 식품'·'불량품'(물건), '다투는 친구들을 중재'(말린 쪽),
# '게으르지 않고'·'나태해지지 않도록'(부정 서술)은 부정적 특성이 아니다.
NEGATIVE_TRAIT_RE = re.compile(
    r"(?:산만|불성실|미제출|"
    r"(?:다툼|다투)(?![^.!?\n]{0,20}?(?:중재|말리|말려|화해))|"
    r"소극적|무단|태만|나태|무책임|반항|무례|폭언|게으르|"
    r"지각(?!\s*(?:변동|판|운동|능력|심리|과정))|결석이\s*잦|"
    r"불량(?!\s*(?:식품|품|률|화소|채권|배터리|부품|제품)))"
    r"(?![가-힣]{0,3}지\s*(?:않|말))"
)


def negative_traits(text: str) -> list[str]:
    return list(dict.fromkeys(m.group() for m in NEGATIVE_TRAIT_RE.finditer(text or "")))


def school_issues(section_key: str | None, text: str, inputs: dict | None, guide_active: bool) -> list[dict]:
    """본교 결정 위반(지침이 켜졌을 때만): 자율동아리 기재, 근거 없는 부정적 행동특성(행특)."""
    if not guide_active:
        return []
    out: list[dict] = []
    if SELF_CLUB_WORD in (text or ""):
        out.append({"rule_id": "school_self_club", "word": SELF_CLUB_WORD, "reason": SCHOOL_SELF_CLUB_REASON})
    if section_key == "behavior" and not str((inputs or {}).get("evidence") or "").strip():
        for w in negative_traits(text):
            out.append({"rule_id": "school_negative", "word": w, "reason": SCHOOL_NEGATIVE_REASON})
    return out


def format_issues(text: str) -> list[dict]:
    """특수문자·물결표·문단 번호 + 영문 표기(한글 표기 원칙) — 수정 루프 대상."""
    from core.rules import _check_english_usage_issues, _check_special_characters_issues

    out = []
    for i in _check_special_characters_issues(text or "")[0] + _check_english_usage_issues(text or "")[0]:
        out.append({"rule_id": i["rule_id"], "word": i["word"], "reason": i["problem"]})
    return out


_OFFICER_RE = re.compile(r"부회장|부반장|회장|반장|대의원|임원")
# 직책이 아닌 쓰임: '학생회장 선거·후보', '회장단', '총회장·대회장·전시회장'(장소) — 2026-12-07
_OFFICER_NOT_TITLE_AFTER_RE = re.compile(r"단|\s*(?:선거|후보|선출|입후보|공약)")
_OFFICER_VENUE_PREV = frozenset("총대람시악표주론")
_OFFICER_SCOPE_RE = re.compile(r"(?:전교|학년|학급)\s*(?:학생회?\s*)?$")
_TENURE_RE = re.compile(
    r"^\s*\(\s*(\d{4}\.\s?\d{2}\.\s?\d{2}\.)\s*-\s*(\d{4}\.\s?\d{2}\.\s?\d{2}\.)\s*\)"
)
OFFICER_WARNING = (
    "임원 표기 교사 확인: '전교·학년·학급 + 직책(YYYY.MM.DD.-YYYY.MM.DD.)' 형식이 아니거나 "
    "재임기간이 입력 자료에 없음 — 「{word}」"
)


def officer_warnings(text: str, source: str = "") -> list[str]:
    """임원 낱말이 (전교|학년|학급)+직책+(재임기간) 형식이고 기간이 입력 자료에 있는지 (경고만)."""
    text = text or ""
    src = "".join(str(source or "").split())
    out: list[str] = []
    for m in _OFFICER_RE.finditer(text):
        if _OFFICER_NOT_TITLE_AFTER_RE.match(text, m.end()):
            continue
        if m.group() == "회장" and m.start() > 0 and text[m.start() - 1] in _OFFICER_VENUE_PREV:
            continue
        scope_ok = bool(_OFFICER_SCOPE_RE.search(text[max(0, m.start() - 8) : m.start()]))
        t = _TENURE_RE.match(text[m.end() : m.end() + 40])
        dates_ok = bool(t) and all("".join(d.split()) in src for d in t.groups())
        if not (scope_ok and dates_ok):
            w = OFFICER_WARNING.format(word=m.group())
            if w not in out:
                out.append(w)
    return out


def _source_text(inputs: dict | None) -> str:
    return "\n".join(str(v) for v in (inputs or {}).values() if isinstance(v, str))


def _guide_active(guide_active) -> bool:
    if guide_active is not None:
        return bool(guide_active)
    try:
        from core import schoolguide

        return schoolguide.is_active()
    except Exception:
        return False


def check_draft(
    section, text: str, inputs: dict | None = None, custom_words=None, *, guide_active: bool | None = None
) -> dict:
    """생성 결과 검사: 기재금지 패턴(core.rules) + 개조식 종결 + 특수문자·영문 + 본교 결정 + NEIS 한도.

    guide_active(None이면 현재 호출 문맥의 본교 지침 켜짐 여부): 본교 결정 검사를 넣을지.
    warnings(임원 표기)는 교사 확인용이라 수정 요청(violation_lines)에는 넣지 않는다.
    """
    sec = get_section(section)
    limit_chars = effective_limit_chars(sec, inputs)
    limit_bytes = limit_chars * BYTES_PER_HANGUL
    rule_ids = applicable_rule_ids(sec)
    findings = [
        f
        for f in rule_based_filter(text or "", custom_words or [], include_hints=False)
        if f.get("rule_id") in rule_ids or f.get("rule_id") == "custom_word"
    ]
    style = [i for i in collect_style_issues(text or "") if i.get("rule_id") == "style_ending"]
    b = neis_bytes(text or "")
    over = b > limit_bytes
    # 자율동아리는 '공백 포함 30자 이내'(p.84) — 바이트(90)만 보면 영문·숫자가 섞인 31자 이상이 통과한다
    if is_self_club(sec, inputs) and len(text or "") > SELF_CLUB_LIMIT_CHARS:
        over = True
    return {
        "findings": findings,
        "style_endings": style,
        "format": format_issues(text),
        "school": school_issues(sec.key, text, inputs, _guide_active(guide_active)),
        "warnings": officer_warnings(text, _source_text(inputs)),
        "chars": len(text or ""),
        "bytes": b,
        "limit_chars": limit_chars,
        "limit_bytes": limit_bytes,
        "over_limit": over,
    }


def check_seteuk(
    text: str,
    *,
    subject: str = "",
    limit_chars: int = 500,
    source: str = "",
    custom_words=None,
    guide_active: bool | None = None,
) -> dict:
    """세특 초안 검사(check_draft와 같은 모양): 소논문 실적 포함 기재금지 + 종결 + 특수문자·영문 +
    본교 결정(자율동아리) + NEIS 한도 + 공통과목 합산 경고 + 임원 표기 경고."""
    limit_chars = int(limit_chars or NEIS_ITEM_LIMITS["subject"][0])
    b = neis_bytes(text or "")
    warnings = officer_warnings(text, source)
    if is_common_subject(subject):
        warnings.append(COMMON_SUBJECT_WARNING)
    return {
        "findings": rule_based_filter(text or "", custom_words or [], include_hints=False),
        "style_endings": [
            i for i in collect_style_issues(text or "") if i.get("rule_id") == "style_ending"
        ],
        "format": format_issues(text),
        "school": school_issues(None, text, None, _guide_active(guide_active)),
        "warnings": warnings,
        "chars": len(text or ""),
        "bytes": b,
        "limit_chars": limit_chars,
        "limit_bytes": limit_chars * BYTES_PER_HANGUL,
        "over_limit": b > limit_chars * BYTES_PER_HANGUL,
    }


def violation_lines(check: dict) -> list[str]:
    """check_draft·check_seteuk 결과 → 수정 요청에 넣을 위반 설명 줄."""
    lines = [f"「{f['word']}」 — {f['reason']}" for f in check["findings"]]
    lines += [f"「{f['word']}」 — {f['reason']}" for f in check.get("school") or []]
    fmt = check.get("format") or []
    if fmt:
        words = ", ".join(dict.fromkeys(f"「{f['word']}」" for f in fmt[:8]))
        lines.append(
            f"표기 문제 {len(fmt)}곳: {words} → 특수문자·물결표·번호 없이, 영문은 한글 표기로"
            "(범위는 붙임표 '-')"
        )
    if check["style_endings"]:
        words = ", ".join(f"「{i['word']}」" for i in check["style_endings"][:5])
        lines.append(f"개조식이 아닌 종결어미 {len(check['style_endings'])}곳: {words} → 명사형 어미로")
    if check["over_limit"]:
        lines.append(
            f"분량 초과: 현재 {check['chars']}자({check['bytes']}Byte) → "
            f"{check['limit_chars']}자({check['limit_bytes']}Byte) 이내로 줄이기"
        )
    return lines


# ── 합성(가상) 문체 예시 — 실제 학생 자료 아님. 문체·구성만 참고용 ──
SYNTHETIC_STYLE_EXAMPLES: dict[str, tuple[str, ...]] = {
    "autonomy": (
        "학급 환경 개선 회의에서 사물함 정리 규칙 초안을 맡아 반 전체 의견을 설문으로 모은 뒤 세 가지 안으로 "
        "정리해 제시함. 청소 당번을 두고 의견이 갈리자 요일별 시범 운영을 제안했고, 2주 뒤 결과를 다시 논의하도록 "
        "회의 일정을 직접 챙김. 1학기 초에는 발표를 망설였으나 2학기 회의에서는 진행을 자청해 발언 순서를 조율할 "
        "만큼 달라짐.",
    ),
    "club": (
        "교내 하천 수질을 주제로 한 조사에서 채수 지점을 정하고 측정 일지를 관리하는 일을 맡음. 비가 온 다음 날 "
        "탁도가 크게 달라지는 것을 발견하고 측정 날짜를 강수 기록과 나란히 적자고 제안해 부원들의 기록 방식을 "
        "바꿈. 결과 발표 때는 예상과 어긋난 측정값을 숨기지 않고 원인 후보를 함께 제시함.",
    ),
    "career": (
        "학교 진로 탐색 주간에 관심 직업의 하루 일과를 조사하며 처음에는 연봉과 근무 환경만 비교하다가, 면담 "
        "질문지를 고치는 과정에서 그 일에 필요한 태도와 공부로 관심을 옮김. 진로 상담에서는 한 분야만 고집하기보다 "
        "관련 분야 두 가지를 함께 살펴보겠다는 계획을 스스로 세움.",
    ),
    "behavior": (
        "맡은 일을 미루지 않고 마감 전에 확인을 요청하는 습관이 있음. 모둠 과제에서 의견이 엇갈릴 때 각자의 근거를 "
        "칠판에 적어 비교하자고 제안해 갈등을 줄임. 2학기에는 학습 계획표를 스스로 고쳐 가며 쓰기 시작함.",
    ),
}


def default_style_examples(section) -> list[str]:
    """항목별 합성 문체 예시 (실제 학생 자료 없음). style_examples 인자로 넘겨 쓴다."""
    return list(SYNTHETIC_STYLE_EXAMPLES.get(get_section(section).key, ()))
