# -*- coding: utf-8 -*-
"""공식 근거 규칙 사전 (순수 데이터 + 예외 판정 로직, API 불필요).

모든 점검(규칙 기반 기재금지 패턴·Gemini 심사 9개 기준·문체/서식/맞춤법 점검)은
rule_id로 이 사전에 연결되어, 오류 리포트에 '공식 근거'와 '예외 조건'을 함께 보여 준다.

쪽수 표기 원칙: 2026학년도 학교생활기록부 기재요령(고등학교) **인쇄쪽** 기준.
확인된 쪽수만 쓴다 — 모든 항목 기재불가 p.18-19, 세특 입력불가 p.118(1·2학년)/p.149(3학년),
한글·영문 표기 p.28, 생성형 AI p.19. 그 밖에는 쪽수 없이 조항명만 적는다.
"""

import re

GUIDE = "2026학년도 기재요령(고등)"
GUIDE_COMMON = f"{GUIDE} p.18-19 모든 항목 기재불가 사항"
GUIDE_SETEUK = f"{GUIDE} p.118·149 세특 입력불가 사항"
GUIDE_HANGUL = f"{GUIDE} p.28 한글 표기 원칙"
GUIDE_AI = f"{GUIDE} p.19 생성형 AI 활용 유의사항"
GUIDE_WRITING = f"{GUIDE} 서술형 입력 유의사항(특수문자·문단구분기호 지양, 명사형 종결)"

EDU_INSTITUTION_EXCEPTION = (
    "교육관련기관(교육부·소속기관, 시도교육청·직속기관, 교육지원청·소속기관) 기관명은 기재 가능"
)
BOOK_TITLE_EXCEPTION = "독서 도서명·저자명 속 대학명·기관명·상호명은 허용"
THESIS_SUBJECTS = (
    "수학과제 탐구",
    "사회문제 탐구",
    "융합과학 탐구",
    "과학과제 연구",
    "사회과제 연구",
    "윤리문제 탐구",
)
THESIS_EXCEPTION = (
    "소논문 작성 가능 과목(" + "·".join(THESIS_SUBJECTS) + ")은 "
    "실적(제목·연구주제·참여인원·소요시간) 제외 시 기재 가능(특기사항 서술)"
)
ENGLISH_EXCEPTION = (
    "외국인 성명, 도서명·저자명, 일반화된 영문 약어(CEO·PD·UCC·IT·TV·SNS·PPT·AI 등), 단위는 허용"
)

RULEBOOK: dict[str, dict] = {
    # ── 규칙 기반 기재금지 패턴 (core/rules.py RULE_PATTERNS) ──
    "score": {
        "title": "성적·점수 표기",
        "summary": "공인어학시험·인증시험·모의고사 성적(원점수·등급·백분위 등) 기재 불가",
        "exceptions": "체육 교과 세특의 PAPS 등급 등 기재요령이 허용한 경우는 예외",
        "source": GUIDE_COMMON,
    },
    "language_test": {
        "title": "공인어학시험",
        "summary": "공인어학시험 참여 사실·성적·수상 기재 불가",
        "exceptions": "",
        "source": GUIDE_COMMON,
    },
    "certification_test": {
        "title": "교내·외 인증시험",
        "summary": "교내·외 인증시험 참여 사실·성적 기재 불가",
        "exceptions": "",
        "source": GUIDE_COMMON,
    },
    "mock_exam": {
        "title": "모의고사·전국연합학력평가",
        "summary": "모의고사·전국연합학력평가 성적 및 관련 수상 기재 불가",
        "exceptions": "",
        "source": GUIDE_COMMON,
    },
    "school_name": {
        "title": "재학 학교 식별 정보",
        "summary": "학교명·재단명·학교 축제명·학교 별칭 등 재학 고교를 알 수 있는 내용 기재 불가",
        "exceptions": "인적·학적사항 등 기재요령이 정한 항목은 예외",
        "source": GUIDE_COMMON,
    },
    "university_name": {
        "title": "특정 대학명",
        "summary": "구체적 특정 대학명 기재 불가",
        "exceptions": BOOK_TITLE_EXCEPTION,
        "source": GUIDE_COMMON,
    },
    "brand": {
        "title": "상호명·상업적 명칭",
        "summary": "상호명·특정 브랜드 기재 불가",
        "exceptions": BOOK_TITLE_EXCEPTION,
        "source": GUIDE_COMMON,
    },
    "institution": {
        "title": "기관명(기구·단체·조직)",
        "summary": "교육관련기관 외 구체적 기관명 기재 불가",
        "exceptions": EDU_INSTITUTION_EXCEPTION + " / " + BOOK_TITLE_EXCEPTION,
        "source": GUIDE_COMMON,
    },
    "license": {
        "title": "자격증 명칭·취득 사실",
        "summary": "자격증 명칭·취득 사실은 '자격증 취득 및 국가직무능력표준 이수상황' 외 항목 기재 불가",
        "exceptions": "해당 항목(자격증 취득상황)에는 기재 가능",
        "source": GUIDE_COMMON,
    },
    "competition": {
        "title": "대회 참여·수상",
        "summary": "교내·외 대회 참여 사실·성적·수상 기재 불가(대회명을 행사로 바꾼 편법 기재 포함)",
        "exceptions": "교내 대회 수상은 '수상경력' 항목에만 기재",
        "source": GUIDE_COMMON + " / " + GUIDE_SETEUK,
    },
    "outside_award": {
        "title": "교외상",
        "summary": "교외 기관·단체(장)가 수여한 상(표창장·감사장·공로상 포함) 기재 불가",
        "exceptions": "",
        "source": GUIDE_COMMON,
    },
    "paper_book": {
        "title": "논문·도서 출간",
        "summary": "논문 학회지 투고·등재·학회 발표 사실, 도서 출간 사실 기재 불가",
        "exceptions": "",
        "source": GUIDE_COMMON,
    },
    "ip_right": {
        "title": "지식재산권",
        "summary": "특허·실용신안·상표·디자인 출원 또는 등록 사실 기재 불가",
        "exceptions": "",
        "source": GUIDE_COMMON,
    },
    "overseas": {
        "title": "해외 활동실적",
        "summary": "어학연수·해외봉사 등 해외 활동실적 기재 불가",
        "exceptions": "",
        "source": GUIDE_COMMON,
    },
    "scholarship": {
        "title": "장학생·장학금",
        "summary": "장학생·장학금 관련 내용 기재 불가",
        "exceptions": "",
        "source": GUIDE_COMMON,
    },
    "mooc_afterschool": {
        "title": "MOOC·방과후학교",
        "summary": "K-MOOC·MOOC·KOCW 등, 방과후학교 활동은 세특 입력 불가",
        "exceptions": "",
        "source": GUIDE_SETEUK,
    },
    "thesis": {
        "title": "연구보고서(소논문)",
        "summary": "연구보고서(소논문) 관련 사항은 세특 입력 불가",
        "exceptions": THESIS_EXCEPTION,
        "source": GUIDE_SETEUK,
    },
    "thesis_record": {
        "title": "연구보고서(소논문) 실적",
        "summary": "소논문 실적(제목·연구주제·참여인원·소요시간) 기재 불가 — 허용 6과목도 실적은 제외",
        "exceptions": "허용 6과목은 실적을 뺀 특기사항(과정·역량)만 서술 가능",
        "source": GUIDE_SETEUK,
    },
    "gifted_edu": {
        "title": "영재·발명교육",
        "summary": "영재·발명교육 수료 사항은 '영재·발명교육 기록사항'에만 기재(기관명 불가)",
        "exceptions": "",
        "source": f"{GUIDE} 영재·발명교육 기록사항",
    },
    "youth_org": {
        "title": "청소년단체 활동",
        "summary": "정규교육과정 이외의 청소년단체 활동은 단체명 기재 불가",
        "exceptions": "",
        "source": f"{GUIDE} 창의적 체험활동 청소년단체 활동 기재 원칙",
    },
    "parent_status": {
        "title": "부모 사회·경제적 지위",
        "summary": "부모(친인척 포함)의 사회·경제적 지위 암시(직종·직업·직장·직위명) 기재 불가",
        "exceptions": "",
        "source": GUIDE_COMMON,
    },
    "lecturer": {
        "title": "특정 강사명",
        "summary": "학생이 참여한 강의의 특정 강사명 기재 불가",
        "exceptions": "",
        "source": GUIDE_COMMON,
    },
    # ── 교사 판단 힌트 (core/rules.py HINT_PATTERNS) — 자동 판정하지 않고 '확인 필요'로 넘김 ──
    "hint_competition": {
        "title": "대회 암시(교사 판단)",
        "summary": "대회·경연·선발형 행사 참여를 암시 — 대회면 기재 불가, 수업 연계 활동이면 표현 수정",
        "exceptions": "",
        "source": GUIDE_COMMON + " 대회 참여 기재 불가(편법 기재 포함) — 해당 여부는 학교 확인",
        "judgment": True,
    },
    "hint_afterschool": {
        "title": "방과후 암시(교사 판단)",
        "summary": "정규 교육과정 외 강좌(방과후학교 등) 암시 — 방과후학교면 세특 입력 불가",
        "exceptions": "",
        "source": GUIDE_SETEUK + " — 해당 여부는 학교 확인",
        "judgment": True,
    },
    "hint_outside": {
        "title": "교외·수업 외 활동 암시(교사 판단)",
        "summary": "교외 기관·외부 강좌·온라인 강좌·축제 등 수업 외 활동 — 세특 영역 적합성 확인",
        "exceptions": "학교 밖 교육기관은 기관명 대신 유형으로 표기",
        "source": GUIDE_COMMON + " / " + GUIDE_SETEUK + " — 해당 여부는 학교 확인",
        "judgment": True,
    },
    "hint_parent": {
        "title": "가정 지위 암시(교사 판단)",
        "summary": "직종 분야·직장·가구 형태 등 부모(가정)의 사회·경제적 지위 암시 소지",
        "exceptions": "일반 통계·수업 주제로 다룬 경우는 해당 없음",
        "source": GUIDE_COMMON + " — 암시 정도는 학교 판단",
        "judgment": True,
    },
    "hint_certification": {
        "title": "자격·인증시험 암시(교사 판단)",
        "summary": "시험 합격·자격 취득 과정 서술 — 자격·인증시험이면 해당 항목 외 기재 불가",
        "exceptions": "자격증 취득상황 항목에는 기재 가능",
        "source": GUIDE_COMMON + " — 해당 여부는 학교 확인",
        "judgment": True,
    },
    "hint_private_edu": {
        "title": "사교육 언급(교사 판단)",
        "summary": "학원·교습소 등 사교육 언급 — 명문 금지 없음, 교사 관찰 근거·사교육 유발 우려 판단",
        "exceptions": "",
        "source": f"{GUIDE} 기재 원칙(교사 관찰 근거) — 명문 규정 없음, 학교 판단",
        "judgment": True,
    },
    "hint_brand": {
        "title": "상호 우회 묘사(교사 판단)",
        "summary": "상호명은 없지만 특정 서비스·업체가 사실상 특정되는 묘사",
        "exceptions": "",
        "source": GUIDE_COMMON + " 상호명 기재 불가 — 우회 묘사 금지 명문 없음, 교사 판단",
        "judgment": True,
    },
    "hint_genai": {
        "title": "생성형 AI 활용 서술(교사 판단)",
        "summary": "학생의 생성형 AI 활용 서술 — 학생 실제 수행·교사 관찰 근거 확인",
        "exceptions": "",
        "source": GUIDE_AI,
        "judgment": True,
    },
    "hint_mock_exam": {
        "title": "모의고사 언급(교사 판단)",
        "summary": "성적 표기 없이 모의고사를 언급 — 성적·등급·석차가 드러나면 기재 불가",
        "exceptions": "",
        "source": GUIDE_COMMON + " 모의고사 성적 기재 불가 — 단순 언급 여부는 교사 확인",
        "judgment": True,
    },
    "custom_word": {
        "title": "사용자 정의 금칙어",
        "summary": "교사가 등록한 금칙어(학교명·별칭·축제명 등)",
        "exceptions": "",
        "source": "사용자 정의 금칙어 (재학 학교 식별 정보 블라인드: " + GUIDE_COMMON + ")",
    },
    "gemini_other": {
        "title": "Gemini 문맥 심사",
        "summary": "Gemini가 문맥상 기재요령 위반 소지를 지적한 표현",
        "exceptions": "",
        "source": GUIDE_COMMON,
    },
    # ── 문체·서식·맞춤법 (core/rules.py collect_style_issues) ──
    "style_ending": {
        "title": "명사형 종결",
        "summary": "서술형 문장은 명사형 어미('~함', '~임')로 종결",
        "exceptions": "",
        "source": GUIDE_WRITING,
    },
    "style_repeat": {
        "title": "종결 어미 반복",
        "summary": "같은 종결 어미의 과도한 반복은 가독성을 떨어뜨림(권고)",
        "exceptions": "",
        "source": "문체 권고(공식 금지 사항 아님)",
    },
    "style_cliche": {
        "title": "상투적 표현",
        "summary": "구체적 행동·산출물 서술 권장(권고)",
        "exceptions": "",
        "source": "문체 권고(공식 금지 사항 아님)",
    },
    "quote_balance": {
        "title": "따옴표 짝",
        "summary": "여는 따옴표와 닫는 따옴표는 짝을 이뤄야 함",
        "exceptions": "",
        "source": "문장 부호(문체부 고시 제2014-39호) 큰따옴표·작은따옴표 항",
    },
    "bracket_balance": {
        "title": "괄호 짝",
        "summary": "여는 괄호와 닫는 괄호는 짝을 이뤄야 함",
        "exceptions": "",
        "source": "문장 부호(문체부 고시 제2014-39호) 소괄호 항",
    },
    "special_char": {
        "title": "특수문자·문단구분기호",
        "summary": "서술형 입력 시 특수문자·문단구분기호(번호) 지양",
        "exceptions": "",
        "source": GUIDE_WRITING,
    },
    "tilde": {
        "title": "물결표(~)",
        "summary": "특수기호 지양 — 범위는 '~' 대신 붙임표 '-'로 표기",
        "exceptions": "",
        "source": "문장 부호(문체부 고시 제2014-39호) 제17항(물결표 대신 붙임표 사용 가능) / "
        f"{GUIDE} 기간 표기 예시(2026.03.04.-2026.07.08.)",
    },
    "english": {
        "title": "한글 표기 원칙",
        "summary": "문자는 한글로 입력, 부득이한 경우만 영문",
        "exceptions": ENGLISH_EXCEPTION,
        "source": GUIDE_HANGUL,
    },
    "exaggeration": {
        "title": "허위·과장 표현",
        "summary": "단순 사실 과장·부풀림, 허위 기재 금지 — 직접 관찰 근거 확인",
        "exceptions": "교사가 직접 관찰한 구체적 근거가 있으면 표현을 구체화",
        "source": f"{GUIDE} 신뢰도 저하 행위 금지(과장·허위 기재) / {GUIDE_AI}",
    },
    "format_spaces": {
        "title": "연속 공백",
        "summary": "낱말 사이 공백은 한 칸",
        "exceptions": "",
        "source": "한글 맞춤법 제2항(문장의 각 단어는 띄어 씀) — 서식 점검",
    },
    "format_space_before_punct": {
        "title": "문장부호 앞 공백",
        "summary": "마침표·쉼표 등은 앞말에 붙여 씀",
        "exceptions": "",
        "source": "문장 부호(문체부 고시 제2014-39호) — 서식 점검",
    },
    "format_space_after_period": {
        "title": "마침표 뒤 공백 누락",
        "summary": "문장을 끝낸 마침표 뒤에는 한 칸 띄어 다음 문장을 씀",
        "exceptions": "소수점(3.5)·날짜(2026.3.)·영문 약어는 제외",
        "source": "문장 부호(문체부 고시 제2014-39호) — 서식 점검",
    },
    "format_double_punct": {
        "title": "중복 문장부호",
        "summary": "'..', ',,'처럼 같은 부호가 겹침",
        "exceptions": "줄임표(…, ……, ..., ......)는 제외",
        "source": "문장 부호(문체부 고시 제2014-39호) — 서식 점검",
    },
    "format_missing_period": {
        "title": "문장 끝 마침표 누락",
        "summary": "명사형 종결('~함', '~임') 문장 끝에 마침표가 없음(권고)",
        "exceptions": "추정(명문 규정 없음) — 기재요령에 마침표 의무 명문은 없어 권고로 표시",
        "source": "문장 부호(문체부 고시 제2014-39호) 마침표 항 — 서식 점검",
    },
    "spacing": {
        "title": "띄어쓰기(로컬 규칙)",
        "summary": "조사는 앞말에 붙여 쓰고, 열거의 '등'·부정 부사 '안'은 띄어 씀",
        "exceptions": "'평등·갈등·신호등·1등' 등 '등'으로 끝나는 한 낱말은 제외",
        "source": "한글 맞춤법(문체부 고시 제2017-12호) 제2항·제41항·제45항",
    },
    "spelling": {
        "title": "맞춤법(로컬 규칙)",
        "summary": "한글 맞춤법 근거가 분명한 흔한 오류",
        "exceptions": "",
        "source": "한글 맞춤법(문체부 고시 제2017-12호)",
    },
    "uncertain_char": {
        "title": "판독 불확실 글자",
        "summary": "이미지 전사 시 읽기 불확실한 글자(⟦?⟧)",
        "exceptions": "",
        "source": "이미지 전사 결과 — 원본 이미지와 대조 필요",
    },
    "proofread": {
        "title": "오탈자·맞춤법(Gemini)",
        "summary": "Gemini 맞춤법 검사가 지적한 표기 오류",
        "exceptions": "AI 판단이므로 교사가 최종 확인",
        "source": "한글 맞춤법(문체부 고시 제2017-12호) — AI 검사",
    },
}

# ── 규칙 단독 판정 수준(rulebook 'definite' 필드) ──
# 규칙 기반 검출은 기본적으로 '주의'(→ 리포트 '확인 필요')다. 아래 rule_id는 검출 문구 자체가
# 기재요령 명문 금지에 바로 해당해(오탐 여지가 작음) AI 판단 없이도 '위반'(→ '기재 불가')으로 본다.
#   True     : 해당 rule_id 검출은 모두 위반
#   "정규식" : 검출 단어가 이 정규식에 맞을 때만 위반(수업 주제어로도 쓰이는 낱말 보호 —
#              예: '지식재산권의 종류 조사'는 주의, '특허 출원'은 위반)
# 대학·기관·상호명·성적 표기·대회·부모 직업 등 일반어와 겹치거나 예외(도서명·교육관련기관·
# PAPS·소논문 6과목)가 있는 규칙과 교사 판단 힌트는 넣지 않는다 → '확인 필요' 유지.
_DEFINITE_RULES: dict[str, "bool | str"] = {
    "language_test": True,
    "certification_test": True,
    "mock_exam": r"성적|점수|등급|결과|백분위",
    "ip_right": r"출원|등록|취득|획득|받|따",
    "paper_book": True,
    "scholarship": r"선발|선정|수혜|받|지급|수여|혜택|대상|추천|지원|감면|면제",
    "overseas": r"봉사|연수|캠프|홈스테이|인턴십|교환|탐방",
    "outside_award": True,
    "youth_org": True,
    "license": r"취득|획득|따|땄|합격|보유",
}
for _rid, _definite in _DEFINITE_RULES.items():
    RULEBOOK[_rid]["definite"] = _definite

SEVERITY_DEFINITE = "위반"
SEVERITY_CHECK = "주의"

# 점검 기준 표시 (core.rules가 단일 원천 — 화면 캡션용으로 다시 내보냄)
from core.rules import RULES_BASIS_LABEL  # noqa: E402

# ── 기재요령에 직접 명문이 없어 규정 취지로 판단하는 규칙 → 근거 앞에 표시 ──
NO_EXPLICIT_PREFIX = "[명문 없음·취지 판단]"
NO_EXPLICIT_RULES = frozenset({"hint_private_edu", "hint_brand", "format_missing_period"})
for _rid in NO_EXPLICIT_RULES:
    _src = RULEBOOK[_rid]["source"]
    if not _src.startswith(NO_EXPLICIT_PREFIX):
        RULEBOOK[_rid]["source"] = f"{NO_EXPLICIT_PREFIX} {_src}"
    RULEBOOK[_rid]["explicit"] = False

# ── 판단 기준(decide): 교사가 '유지할지 / 지울지' 정할 때 보는 조건 + 기재요령 쪽수 ──
_P_COMMON = "기재요령 p.18-19"
_P_SETEUK = "기재요령 p.118·149"
_DECIDE: dict[str, str] = {
    "competition": (
        "유지 가능: 수업 중 모둠 발표·토론처럼 순위·시상 없는 활동의 과정·역량만 서술 / "
        "삭제: 교내·외 대회 참여·성적·수상 사실이 드러나면 삭제(교내 수상은 '수상경력' 항목에만) "
        f"— {_P_COMMON}, {_P_SETEUK}"
    ),
    "hint_competition": (
        "유지 가능: 정규 수업 안 활동이고 선발·순위·시상이 없으면 '수업 활동'으로 표현을 고쳐 유지 / "
        "삭제: 대회·경연·공모전(이름을 행사·프로그램으로 바꾼 경우 포함)이면 삭제 "
        f"— {_P_COMMON}"
    ),
    "mooc_afterschool": (
        "유지 가능: 정규 교과 수업 시간에 한 활동이면 유지 / "
        f"삭제: 방과후학교·K-MOOC·MOOC·KOCW 활동이면 세특에서 삭제 — {_P_SETEUK}"
    ),
    "hint_afterschool": (
        "유지 가능: 정규 교육과정(교과 수업·창체 시간) 안 활동으로 확인되면 유지 / "
        f"삭제: 방과후학교 강좌로 확인되면 세특에서 삭제 — {_P_SETEUK}"
    ),
    "hint_outside": (
        "유지 가능: 학교 교육계획에 따른 활동이고 기관명 대신 유형('지역 연구기관')으로 쓰면 유지 / "
        "삭제: 교외 기관·외부 강좌·온라인 강좌 실적이거나 기관명이 드러나면 삭제·일반화 "
        f"— {_P_COMMON}, {_P_SETEUK}"
    ),
    "parent_status": (
        "유지 가능: 해당 없음(부모·친인척 직업·직장·직위는 암시만으로도 불가) / "
        f"삭제: 부모·친인척의 직종·직업·직장·직위가 드러나면 삭제 — {_P_COMMON}"
    ),
    "hint_parent": (
        "유지 가능: 일반 통계·수업 주제로 다룬 경우(특정 가정과 무관) / "
        f"삭제: 학생 가정의 직종·직장·경제 형편이 추정되면 삭제 — {_P_COMMON}"
    ),
    "hint_certification": (
        "유지 가능: 수업 중 형성평가·단원 평가처럼 자격·인증과 무관한 평가 / "
        "삭제: 자격·인증·급수 시험 참여·합격 서술이면 삭제(자격증 취득상황 항목에만 기재) "
        f"— {_P_COMMON}"
    ),
    "hint_private_edu": (
        "유지 가능: 교사가 직접 관찰한 학교 안 활동 중심으로 바꾸면 유지 / "
        "삭제: 학원·교습소·과외 등 사교육 활동이 성장 근거로 쓰였으면 삭제 "
        "— 명문 규정 없음(기재 원칙: 교사 관찰 근거·사교육 유발 우려 취지)"
    ),
    "brand": (
        "유지 가능: 독서 도서명·저자명 속 상호명(『』《》 표기)은 허용 / "
        "삭제: 상호명·브랜드·서비스명은 삭제하고 일반명('검색 엔진', '동영상 플랫폼')으로 바꿈 "
        f"— {_P_COMMON}"
    ),
    "hint_brand": (
        "유지 가능: 일반 범주('검색 서비스', '영상 공유 사이트')로 특정 업체가 드러나지 않으면 유지 / "
        "삭제: 묘사만으로 특정 업체·서비스가 사실상 특정되면 일반화 "
        f"— 우회 묘사 명문 없음, 상호명 금지({_P_COMMON}) 취지"
    ),
    "hint_genai": (
        "유지 가능: 학생이 실제 수행한 탐구 과정에서 도구로 쓴 사실을 교사가 관찰한 경우 / "
        "삭제: AI가 만든 결과물을 학생 성과처럼 서술하거나 관찰 근거가 없으면 삭제 "
        "— 기재요령 p.19"
    ),
    "hint_mock_exam": (
        "유지 가능: 성적·등급·석차 없이 학습 계획·태도만 서술하면 '모의고사' 낱말을 빼고 유지 / "
        f"삭제: 모의고사 성적·등급·석차·결과가 드러나면 삭제 — {_P_COMMON}"
    ),
}
for _rid, _txt in _DECIDE.items():
    RULEBOOK[_rid]["decide"] = _txt


def decide_guidance(rule_id: str) -> str:
    """rule_id의 '유지 가능 / 삭제 조건' 판단 기준 문구(없으면 빈 문자열)."""
    return (RULEBOOK.get(rule_id) or {}).get("decide", "")


def has_explicit_clause(rule_id: str) -> bool:
    """기재요령 명문 조항에 직접 근거하는 규칙이면 True ([명문 없음·취지 판단] 표시 규칙은 False)."""
    return rule_id not in NO_EXPLICIT_RULES


# ── 심사 기준 9가지 (Gemini 심사 프롬프트와 같은 순서) — 사이드바 '심사 기준 보기'용 ──
REVIEW_CRITERIA: list[dict] = [
    {"no": 1, "title": "상업적 명칭·특정 브랜드", "page": "p.18-19"},
    {"no": 2, "title": "교외상·대회 참여·수상 실적", "page": "p.18-19"},
    {"no": 3, "title": "특정 대학·기관·강사명(교육관련기관 예외)", "page": "p.18-19"},
    {"no": 4, "title": "부모 직업·사회경제적 지위 암시", "page": "p.18-19"},
    {"no": 5, "title": "해외 활동(어학연수·해외 봉사 등)", "page": "p.18-19"},
    {"no": 6, "title": "논문·출판·지식재산권 실적", "page": "p.18-19"},
    {"no": 7, "title": "장학생·장학금 관련 내용", "page": "p.18-19"},
    {"no": 8, "title": "재학 학교 명칭(학교 식별 정보)", "page": "p.18-19"},
    {
        "no": 9,
        "title": "정규 교육과정 밖 실적(자격증·인증시험·청소년단체·영재교육·MOOC·방과후학교·소논문 실적)",
        "page": "p.18-19 · p.118·149",
    },
]


def review_criteria_lines() -> list[str]:
    """REVIEW_CRITERIA를 '1. 제목 (p.18-19)' 형식 줄 목록으로."""
    return [f"{c['no']}. {c['title']} ({c['page']})" for c in REVIEW_CRITERIA]


def review_criteria_markdown() -> str:
    """사이드바 expander에 그대로 넣을 마크다운(심사 기준 9가지 + 쪽수 기준 안내)."""
    head = f"**심사 기준 ({len(REVIEW_CRITERIA)}가지)** — {RULES_BASIS_LABEL}"
    return head + "\n" + "\n".join(review_criteria_lines())


def rules_only_severity(rule_id: str, word: str) -> str:
    """규칙 기반 검출 하나의 기본 심각도. rulebook 'definite'에 맞으면 '위반', 아니면 '주의'."""
    entry = RULEBOOK.get(rule_id) or {}
    definite = entry.get("definite")
    if not definite or entry.get("judgment"):
        return SEVERITY_CHECK
    if definite is True or re.search(definite, word or ""):
        return SEVERITY_DEFINITE
    return SEVERITY_CHECK


# Gemini 심사 9개 기준 → rule_id (reason/basis 문자열의 키워드로 매핑)
_GEMINI_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("소논문", "thesis"),
    ("연구보고서", "thesis"),
    ("MOOC", "mooc_afterschool"),
    ("KOCW", "mooc_afterschool"),
    ("방과후", "mooc_afterschool"),
    ("상업", "brand"),
    ("브랜드", "brand"),
    ("교외상", "outside_award"),
    ("대회", "competition"),
    ("수상", "competition"),
    ("대학", "university_name"),
    ("강사", "lecturer"),
    ("기관", "institution"),
    ("부모", "parent_status"),
    ("해외", "overseas"),
    ("논문", "paper_book"),
    ("출판", "paper_book"),
    ("특허", "ip_right"),
    ("장학", "scholarship"),
    ("학교 명칭", "school_name"),
    ("학교명", "school_name"),
    ("어학", "language_test"),
    ("모의고사", "mock_exam"),
    ("성적", "score"),
    ("점수", "score"),
)


def rule_id_for_finding(finding: dict) -> str:
    """검출 결과(dict)의 rule_id를 돌려준다. 없으면 reason/basis 키워드로 추정한다."""
    rid = finding.get("rule_id")
    if rid in RULEBOOK:
        return rid
    if finding.get("reason") == "사용자 정의 금칙어":
        return "custom_word"
    blob = f"{finding.get('reason', '')} {finding.get('basis', '')}"
    for kw, rid in _GEMINI_KEYWORDS:
        if kw in blob:
            return rid
    return "gemini_other"


# ── 예외 판정 ──
# 교육관련기관: 교육부·(시도)교육청·교육지원청 및 그 소속·직속기관
_EDU_INSTITUTION_RE = re.compile(
    r"(?:교육부|[가-힣]*교육청|[가-힣]*교육지원청|[가-힣]*교육연구정보원|[가-힣]*교육연수원|"
    r"[가-힣]*교육과학연구원|[가-힣]*학생교육원|한국교육과정평가원|한국교육개발원|한국교육학술정보원)"
)

# 도서명 표기: 『…』, 「…」(책·작품), <…>, 《…》 안에 있는 표현
_BOOK_TITLE_RE = re.compile(r"『[^』\n]*』|《[^》\n]*》|<[^>\n]*>|〈[^〉\n]*〉")


def is_education_institution(word: str) -> bool:
    """교육관련기관명(기재 가능 예외)이면 True."""
    return bool(_EDU_INSTITUTION_RE.fullmatch((word or "").strip()))


def inside_book_title(text: str, start: int, end: int) -> bool:
    """text[start:end]가 도서명 표기(『』《》<>〈〉) 안에 있으면 True."""
    for m in _BOOK_TITLE_RE.finditer(text or ""):
        if m.start() < start and end <= m.end():
            return True
    return False


def is_thesis_subject(subject: str) -> bool:
    """소논문 작성 가능 6과목이면 True (공백 차이는 무시)."""
    norm = re.sub(r"\s+", "", subject or "")
    return any(norm == re.sub(r"\s+", "", s) for s in THESIS_SUBJECTS)


PAPS_EXCEPTION = "체육 관련 교과 세특에는 PAPS 등급 입력 가능"
_PAPS_RE = re.compile(r"PAPS|팝스|학생건강체력평가", re.IGNORECASE)
_PE_SUBJECT_RE = re.compile(r"체육|스포츠|운동")


def is_paps_grade(word: str, text: str, start: int) -> bool:
    """검출어가 등급 표기이고 바로 앞(30자 이내)이나 검출어 안에 PAPS 언급이 있으면 True."""
    if "등급" not in (word or ""):
        return False
    if _PAPS_RE.search(word):
        return True
    if start is None or start < 0:
        return bool(_PAPS_RE.search(text or ""))
    return bool(_PAPS_RE.search((text or "")[max(0, start - 30) : start]))


def is_pe_subject(subject: str) -> bool:
    """체육 관련 교과(체육·스포츠·운동 포함 과목명)이면 True."""
    return bool(_PE_SUBJECT_RE.search(subject or ""))


def apply_exceptions(
    rule_id: str, verdict: str, word: str, text: str, start: int, end: int, subject: str
) -> tuple[str, str, bool]:
    """예외 조건을 반영해 (판정, 예외 안내, 제외 여부)를 돌려준다.

    - 교육관련기관명: 기관명 규칙에서 제외(기재 가능)
    - 도서명 속 기관·대학·상호명: 제외(허용)
    - 소논문 가능 6과목의 '소논문' 검출: '확인 필요'로 낮추고 예외 문구 표시
    """
    entry = RULEBOOK.get(rule_id, {})
    exception = entry.get("exceptions", "")
    if rule_id in ("institution", "gemini_other") and is_education_institution(word):
        return verdict, EDU_INSTITUTION_EXCEPTION, True
    if rule_id in ("institution", "university_name", "brand") and inside_book_title(
        text, start, end
    ):
        return verdict, BOOK_TITLE_EXCEPTION, True
    if rule_id == "thesis" and is_thesis_subject(subject):
        return "확인 필요", THESIS_EXCEPTION, False
    if rule_id == "score" and is_paps_grade(word, text, start):
        if is_pe_subject(subject):
            return verdict, PAPS_EXCEPTION, True
        # 과목을 모르면 확정하지 않고 확인 필요로 낮춘다 (체육 관련 교과만 허용)
        return "확인 필요", PAPS_EXCEPTION, False
    return verdict, exception, False
