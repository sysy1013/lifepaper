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


def check_draft(section, text: str, inputs: dict | None = None, custom_words=None) -> dict:
    """생성 결과 검사: 기재금지 패턴(core.rules) + 개조식 종결 + NEIS 한도(글자·Byte)."""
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
    return {
        "findings": findings,
        "style_endings": style,
        "chars": len(text or ""),
        "bytes": b,
        "limit_chars": limit_chars,
        "limit_bytes": limit_bytes,
        "over_limit": b > limit_bytes,
    }


def violation_lines(check: dict) -> list[str]:
    """check_draft 결과 → 수정 요청에 넣을 위반 설명 줄."""
    lines = [f"「{f['word']}」 — {f['reason']}" for f in check["findings"]]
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
