# -*- coding: utf-8 -*-
"""규칙 기반 검출 / 문체 점검 / 유사도 검사 (API 불필요, 순수 로직)."""

import bisect
import difflib
import re
import unicodedata
from collections import Counter

from core.textclean import _CONTROL_RE as _TC_CONTROL_RE
from core.textclean import _INVISIBLE_RE as _TC_INVISIBLE_RE
from core.textclean import _SPECIAL_SPACE_RE as _TC_SPECIAL_SPACE_RE

# 점검 기준 학년도 표시 (2027학년도 규정은 미반영)
RULES_BASIS_LABEL = "2026학년도 기재요령(교육부훈령 제555호, 고등) 기준 · 쪽수는 인쇄쪽"

# NEIS 항목별 입력 제한 (공백 포함 글자 수 기준)
# 2026학년도 기재요령 p.78/p.158 기준(추정 표시된 항목 제외) — 글자 수는 p.208 표(core/activities.py와 동일).
# 2025 이전 값: 진로활동 700자, 행동특성 및 종합의견 500자 → 2026: 각각 500자, 300자.
NEIS_LIMITS = {
    "세특 (과목별·개인별, 500자)": 500,
    "자율·자치활동 (500자)": 500,
    "동아리활동 (500자)": 500,
    "진로활동 (500자)": 500,
    "행동특성 및 종합의견 (300자)": 300,
    "제한 없음": 0,
}
NEIS_LIMITS_NOTE = "2026학년도 기재요령 p.78/p.158 기준(추정 표시된 항목 제외)"

# 예전 라벨(세션 상태·저장된 설정에 남아 있을 수 있음) → 현재 라벨
NEIS_LABEL_ALIASES = {
    "진로활동 (700자)": "진로활동 (500자)",
    "행동특성 및 종합의견 (500자)": "행동특성 및 종합의견 (300자)",
}


def normalize_neis_item(label) -> str | None:
    """현재 NEIS_LIMITS 라벨로 맞춘다. 옛 라벨은 새 라벨로, 알 수 없으면 None."""
    if label in NEIS_LIMITS:
        return label
    return NEIS_LABEL_ALIASES.get(label)

# 학생 간 유사도 경고 기준 (0~1)
SIMILARITY_THRESHOLD = 0.55


def neis_bytes(text: str) -> int:
    """NEIS 기준 바이트 수.

    기재요령 p.208: 한글 1자=3Byte, 영문·숫자 1Byte, 엔터 1Byte.
    - 줄바꿈은 CRLF·CR도 엔터 1번(1Byte)으로 센다(붙여넣기·Windows 줄바꿈 대비).
    - ASCII 1Byte, 그 밖의 BMP 문자(한글·한자·'·' 등) 3Byte — 기재요령 표의 한글 기준을
      일반 멀티바이트 문자에 그대로 적용(UTF-8 2Byte 문자도 3Byte로 보수적으로 셈).
    - BMP 밖 문자(이모지 등, ord > 0xFFFF)는 UTF-8과 같이 4Byte로 센다(기재요령 명문 없음 —
      과소 계산으로 한도를 넘기지 않도록 보수적으로 잡음).
    """
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    return sum(1 if ord(ch) < 128 else 4 if ord(ch) > 0xFFFF else 3 for ch in text)


# ──────────────────────────────────────────────
# 규칙 기반 고속 필터링
# ──────────────────────────────────────────────
RULE_PATTERNS = [
    # 공인어학성적 / 모의고사 성적 패턴 (예: TOEIC 900점, 국어 1등급, 백분위 98%)
    (
        # 앞 lookbehind: 낱말 중간에서 매치를 다시 시도하지 않게 해 띄어쓰기 없는 긴 한글에서의
        # O(n²) 역추적을 막는다(낱말 첫 글자부터 시작해도 같은 매치가 나오므로 결과 동일).
        r"(?<![A-Za-z가-힣])[A-Za-z가-힣]+\s*\d+\s*(?:점|급|등급|%)",
        "성적/점수 표기 의심 (공인어학성적·모의고사 성적 기재 금지)",
        "기재요령: 공인어학시험·교외 성적·석차 기재 불가 (2026 기재요령 p.18-19)",
        "score",
    ),
    # 대표적인 공인어학시험 명칭
    # 라틴 명칭은 영단어 일부('steps'의 teps, 'delete'의 dele)를 잡지 않게 알파벳 경계를 두고,
    # 글자 사이를 띄운 우회 표기('T O E I C')도 잡는다. 한글 표기는 띄우면 일반어와 겹쳐 제외.
    (
        r"(?<![A-Za-z])(?:T\s?O\s?E\s?I\s?C|T\s?O\s?E\s?F\s?L|T\s?E\s?P\s?S|I\s?E\s?L\s?T\s?S|"
        r"HSK|JLPT|JPT|DELE|DELF|G-?TELP|OPIc)(?![A-Za-z])|토익|토플|텝스|아이엘츠",
        "공인어학시험 명칭 (기재 금지)",
        "기재요령: 공인어학시험 성적 기재 불가 (2026 기재요령 p.18-19)",
        "language_test",
    ),
    # 교내·외 인증시험 (기재요령 '라'항: 공인어학시험보다 넓은 범주)
    # '매경TEST'/'TESAT'은 re.IGNORECASE를 받지만, 앞에 한글이 붙거나(매경) 5글자
    # 라틴 토큰이라 평범한 영단어의 부분문자열로 등장할 위험이 없어 (?-i:) 스코프를
    # 씌우지 않는다 (WHO/UN/MOS 같은 2~3글자 약어와 다름).
    (
        r"(?:인증시험|한자능력검정시험|매경TEST|TESAT|KBS한국어능력시험)",
        "교내외 인증시험 참여/성적 의심",
        "기재요령: 교내·외 인증시험 참여 사실이나 성적 기재 불가 (2026 기재요령 p.18-19)",
        "certification_test",
    ),
    # 모의고사 언급
    (
        r"(?:전국연합학력평가|모의고사|모의평가|학력평가)\s*(?:성적|점수|등급|결과)?",
        "모의고사 관련 표현 의심",
        "기재요령: 교외 성적·석차 기재 불가 (2026 기재요령 p.18-19)",
        "mock_exam",
    ),
    # 학교 명칭 (재학 중인 학교명 기재 금지 — 의심 수준으로 표시)
    (
        r"(?<![가-힣])[가-힣]{2,}(?:여자고등학교|고등학교|여고|고교)",
        "학교 명칭 의심 (재학 중인 학교명 기재 금지)",
        "기재요령: 재학 학교명 등 특정 가능 정보 기재 불가 (2026 기재요령 p.18-19)",
        "school_name",
    ),
    # 주요 대학명
    (
        # '서울대공원'·'고려대장경'·'성균관대사성'처럼 대학명이 아닌 낱말의 앞부분은 뒤 글자로 거른다.
        # 라틴 약어는 'logistics'의 gist 같은 영단어 일부를 잡지 않게 알파벳 경계를 둔다.
        r"(?:서울대|연세대|고려대|성균관대|한양대|서강대|중앙대|경희대|이화여대|한국외대|"
        r"서울시립대|건국대|동국대|홍익대|카이스트|포스텍|유니스트|지스트|한국과학기술원|"
        r"하버드|스탠퍼드|스탠포드|예일대|프린스턴|옥스퍼드|케임브리지|캠브리지|칼텍)"
        r"(?:학교)?(?!공원|장경|사성)"
        r"|(?<![A-Za-z])(?:KAIST|POSTECH|UNIST|GIST|Harvard|Stanford|Princeton|Oxford|Cambridge|Caltech|"
        r"(?-i:MIT|SNU|Yale))(?![A-Za-z])",
        "특정 대학명 의심 (기재 금지)",
        "기재요령: 특정 대학·기관명 기재 불가 (2026 기재요령 p.18-19)",
        "university_name",
    ),
    # 상업적 명칭/브랜드
    (
        # '줌'(Zoom 한글 표기)은 '보여 줌' 같은 개조식 종결과 겹쳐 오탐이 잦아 규칙에서 제외.
        # Gemini LLM 단계(core/gemini.py SYSTEM_PROMPT)가 이미 '줌'을 브랜드 예시로 명시해 판단함.
        r"(?:구글|유튜브|네이버|카카오톡?|인스타그램|페이스북|틱톡|챗GPT|ChatGPT|GPT|제미나이|"
        r"Zoom|넷플릭스|아이폰|아이패드|갤럭시|파워포인트|엑셀|"
        r"오픈AI|OpenAI|마이크로소프트|Microsoft|패들렛|Padlet|삼성(?!전자고|디지털)|"
        r"챗지피티|노션|카톡|메가스터디|대성마이맥|이투스|미리캔버스|캔바(?!스)|띵커벨|멘티미터|카훗|퀴즐렛|인프런|"
        r"(?<![A-Za-z])(?:YouTube|Google|Naver|Instagram|Facebook|TikTok|Netflix|Canva|Kahoot|Quizlet|"
        r"Mentimeter|(?-i:Notion|EBS))(?![A-Za-z]))",
        "상업적 명칭/브랜드 의심",
        "기재요령: 상업적 명칭 기재 불가 (2026 기재요령 p.18-19)",
        "brand",
    ),
    # 국제/공공기관명 (교육관련기관 외 기관명 기재 금지)
    # 라틴 약어는 (?-i:...)로 대소문자 구분을 되살려 'who', 'un' 같은 영단어 오탐을 막는다.
    (
        r"(?:유네스코|통계청|세계보건기구|세계경제포럼|"
        r"(?-i:(?<![A-Za-z])(?:UNESCO|OECD|UN|IMF|WHO)(?![A-Za-z])))",
        "국제/공공기관명 의심 (교육관련기관 외 기관명 기재 금지)",
        "기재요령: 교육관련기관 외 기관명 기재 불가 (2026 기재요령 p.18-19)",
        "institution",
    ),
    # 자격증 명칭 (자격증 취득상황 이외 항목에는 기재 금지)
    # 'MOS'는 3글자 라틴 약어라 IGNORECASE 상태로 두면 'almost', 'atmosphere' 등
    # 평범한 영단어 안의 'mos'를 잡는다 → ITQ/TOPCIT/GTQ와 같은 (?-i:) 블록에 넣는다.
    (
        r"(?:컴퓨터활용능력|정보처리기사|정보처리기능사|컴퓨터그래픽스운용기능사|"
        r"워드프로세서|한국사능력검정시험|한국어능력시험|"
        r"(?-i:(?<![A-Za-z])(?:ITQ|TOPCIT|GTQ|MOS)(?![A-Za-z])))",
        "자격증 명칭 의심 (자격증 취득상황 이외 항목 기재 금지)",
        "기재요령: 자격증 명칭·취득 사실은 해당 항목 외 기재 불가 (2026 기재요령 p.18-19)",
        "license",
    ),
    # 대회 참여·수상 실적
    (
        r"(?<![가-힣A-Za-z])[가-힣A-Za-z]*(?:경시대회|올림피아드|콘테스트|공모전)(?:에서)?\s*"
        r"(?:수상|입상|우승|최우수상|대상|금상|은상|동상)?",
        "대회 참여·수상 표현 의심 (교외상 등 수상실적 기재 금지)",
        "기재요령: 교내외 대회 참여·성적·수상실적 기재 불가 (2026 기재요령 p.18-19, p.118·149)",
        "competition",
    ),
    # 교외상 문서 명칭 (기재요령 '다'항: 교외 기관·단체 수여 표창장·감사장·공로상 등)
    (
        r"(?:표창장|감사장|공로상)",
        "교외상 문서 명칭 의심 (교외상 기재 금지)",
        "기재요령: 교외 기관·단체가 수여한 표창장·감사장·공로상 등 기재 불가 (2026 기재요령 p.18-19)",
        "outside_award",
    ),
    # 논문 투고·등재 / 도서 출간
    (
        r"(?:논문(?:을)?\s*(?:투고|등재|게재|발표)|학회지에|도서\s*출간|출판사에서\s*출간)",
        "논문 등재·도서출간 의심",
        "기재요령: 논문 투고/등재, 도서출간 사실 기재 불가 (2026 기재요령 p.18-19)",
        "paper_book",
    ),
    # 지식재산권 출원·등록
    (
        r"(?:특허(?:출원|등록)|실용신안|상표권|디자인권|지식재산권)",
        "지식재산권 출원/등록 의심",
        "기재요령: 지식재산권 출원 또는 등록 사실 기재 불가 (2026 기재요령 p.18-19)",
        "ip_right",
    ),
    # 해외 활동 실적
    (
        # '어학 연수'·'교환 학생'처럼 띄어 쓴 표기도 잡는다. 교환학생은 뒤에 '파견·선발'이
        # 없어도('미국 교환학생', '교환학생으로 가서') 해외 활동실적 서술로 본다.
        r"(?:해외\s*(?:봉사|어학\s*연수|캠프|탐방)|어학\s*연수|교환\s*학생(?:으로)?(?:\s*(?:파견|선발|참여))?)",
        "해외 활동 실적 의심",
        "기재요령: 어학연수·해외봉사 등 해외 활동실적 기재 불가 (2026 기재요령 p.18-19)",
        "overseas",
    ),
    # 장학생·장학금
    (
        r"(?:장학생(?:으로)?\s*(?:선발|선정)|장학금(?:을)?\s*(?:수혜|받))",
        "장학생/장학금 관련 표현 의심",
        "기재요령: 장학생·장학금 관련 내용 기재 불가 (2026 기재요령 p.18-19)",
        "scholarship",
    ),
    # 온라인 강좌(MOOC)·방과후학교 — 세특 입력 불가 항목
    (
        r"(?:(?-i:(?<![A-Za-z])(?:K-MOOC|KOCW|MOOC)(?![A-Za-z]))|방과후\s*학교)",
        "MOOC/방과후학교 활동 의심 (세특 입력 불가 항목)",
        "기재요령: K-MOOC·MOOC·KOCW, 방과후학교 활동은 세특에 입력 불가 (2026 기재요령 p.118·149)",
        "mooc_afterschool",
    ),
    # 소논문(자율탐구활동 연구보고서)
    (
        r"소논문",
        "소논문 관련 표현 (세특 입력 불가, 지정 6개 과목 예외 존재)",
        "기재요령: 자율탐구활동 연구보고서(소논문) 실적은 기재 불가 (2026 기재요령 p.118·149)",
        "thesis",
    ),
    # 청소년단체 활동 (기재요령 p.78: 정규교육과정 이외의 청소년단체 활동은
    # 단체명·특기사항 모두 기재 불가) — 금지 대상은 '구체적 단체명'이므로
    # 'RCY'의 정식 명칭인 '청소년적십자'만 넣고, 봉사·헌혈 맥락에서 흔히 쓰이는
    # 맨 '적십자'는 과탐지가 되어 제외한다.
    # 'RCY'는 3글자 라틴 약어라 IGNORECASE면 'mercy' 같은 영단어의 'rcy'를 잡으므로
    # UN/WHO/MOS와 동일하게 (?-i:) + 알파벳 경계로 대문자 표기만 검출한다.
    (
        r"(?:보이스카우트|걸스카우트|청소년적십자|우주소년단|해양소년단|"
        r"(?-i:(?<![A-Za-z])RCY(?![A-Za-z])))",
        "청소년단체 활동명 의심 (정규교육과정 외 활동은 단체명 기재 금지)",
        "기재요령: 정규교육과정 이외의 청소년단체 활동은 단체명·특기사항 모두 기재 불가",
        "youth_org",
    ),
    # 대학명 일반 패턴 (고정 목록에 없는 'OO대학교/OO대학원'까지 포착)
    # 앞에 공백 없이 한글이 2~8자 붙은 경우만 잡아 '진학할 대학교' 같은 일반어를 피한다.
    (
        r"[가-힣]{2,8}(?:대학교|대학원)",
        "특정 대학명 의심 (일반 패턴)",
        "기재요령: 구체적인 특정 대학명 기재 불가 (2026 기재요령 p.18-19)",
        "university_name",
    ),
]

# ──────────────────────────────────────────────
# 2026-11-24 일반화 보강 패턴 (띄어쓰기·표기 변형, 우회 표현)
# 특정 문장 리터럴이 아니라 어휘군·문형으로 쓴다. 정밀도 우선 — 오탐 위험이 큰
# 패턴은 아래 _PATTERN_VALIDATORS에서 매치 단위로 한 번 더 거른다.
# ──────────────────────────────────────────────
_B_COMMON = "(2026 기재요령 p.18-19)"
_B_SETEUK = "(2026 기재요령 p.118·149)"

# 기관명 뒤에 올 수 있는 경계(조사·문장부호·일부 동반 명사)
_ORG_FOLLOW = (
    r"(?=$|[\s,.)'\"’”·]|의|에|와|과|를|을|은|는|이|가|로|으로|에서|견학|방문|주최|주관|소속|부설)"
)
_PARENT = (
    r"(?:부모님?|아버지|어머니|아빠|엄마|부친|모친|외삼촌|삼촌|이모|고모|큰아버지|작은아버지|"
    r"할아버지|할머니|친척)"
)
_OCCUPATION = (
    r"(?:한의사|치과의사|수의사|의사|약사|간호사|변호사|판사|검사|법조인|회계사|세무사|변리사|"
    r"교수|교사|기자|경찰관|경찰|소방관|군인|장교|공무원|외교관|목사|사업가|기업가|사장|대표|임원|"
    r"연구원|엔지니어|건축가|기술자|농부|어부|자영업자|국회의원|조종사|파일럿|은행원|회사원|"
    r"작가|디자이너|요리사|셰프|프로그래머|개발자|과학자|공학자)"
)
_SURNAMES = (
    "김이박최정강조윤장임한오서신권황안송류전홍고문양손배백허유남심노하곽성차주우구민진나지"
    "엄채원천방공현함변염여추도소석선설마길연위표명기반왕금옥육인맹제모탁국어은편용예봉경사부복태"
)

EXTRA_RULE_PATTERNS = [
    # a. 지식재산권: 띄어쓰기·조사 변형('특허 출원', '특허를 받아', '특허 취득')
    (
        r"특허(?:권)?(?:를|을)?\s*(?:출원|등록|취득|획득)|특허(?:권)?(?:를|을)\s*(?:받아|받았|받음|받고|따)"
        r"|상표\s*(?:출원|등록)|디자인\s*(?:출원|등록)|지식\s*재산권|지식\s*재산\s*(?:출원|등록)",
        "지식재산권 출원/등록 의심 (표기 변형)",
        f"기재요령: 지식재산권 출원 또는 등록 사실 기재 불가 {_B_COMMON}",
        "ip_right",
    ),
    # b. 줄임 대학명: 'OO공대·OO의대·OO과기대·OO대학' 등 접미 변형
    (
        r"(?<![가-힣])[가-힣]{2,6}(?:과학기술대|과기대|공과대|공대|의과대|의대|교육대|교대(?!로)|여자대|여대|"
        r"외국어대|외대|예술대|예대|체육대|체대|과학대(?![회학]))(?:학)?"
        r"(?=$|[\s,.)'\"’”]|의|에|와|과|를|을|은|는|이|가|로|생|학생|교수|출신|에서|부설|캠퍼스)",
        "특정 대학명 의심 (줄임 표기)",
        f"기재요령: 구체적인 특정 대학명 기재 불가(줄임 표기 포함) {_B_COMMON}",
        "university_name",
    ),
    (
        r"(?<![가-힣])[가-힣]{2,5}대학(?=[\s의에과와을를은는이가로]|$)",
        "특정 대학명 의심 ('OO대학' 표기)",
        f"기재요령: 구체적인 특정 대학명 기재 불가 {_B_COMMON}",
        "university_name",
    ),
    (
        r"(?<![가-힣])[가-힣]{2,5}대\s?(?:[가-힣]{1,8}(?:학과|학부)|교수|총장|캠퍼스|연구실|입학처)",
        "특정 대학명 의심 ('OO대 + 학과·교수' 문맥)",
        f"기재요령: 구체적인 특정 대학명 기재 불가(줄임 표기 포함) {_B_COMMON}",
        "university_name",
    ),
    (
        r"(?-i:(?<![A-Za-z])[A-Z]대(?:학교?)?)(?=$|[\s,.]|의|에|와|과|를|을|생|학생|교수)",
        "대학명 이니셜 표기 의심 (특정 가능 여부 확인)",
        f"기재요령: 구체적인 특정 대학명 기재 불가 {_B_COMMON}",
        "university_name",
    ),
    # b. 기관명 접미(연구원·연구소·재단·공단·진흥원·협회·학회·위원회 등).
    # 교육관련기관(교육청·교육지원청·교육연수원 등)은 검증 함수와 rulebook 예외에서 뺀다.
    (
        r"(?<![가-힣])[가-힣]{2,12}(?:연구원|연구소|연구센터|과학원|진흥원|재단|공단|협회|학회|위원회)"
        + _ORG_FOLLOW,
        "기관명 의심 (교육관련기관 외 기관명 기재 금지)",
        f"기재요령: 교육관련기관 외 기관명(기구·단체·조직) 기재 불가 {_B_COMMON}",
        "institution",
    ),
    # c. 교외상 변형: 감사패·공로패, 표창·포상, 교외 기관장 수여 맥락
    (
        r"감사패|공로패|(?<![가-힣])표창(?!장)(?=[을를이은]|\s*(?:을|를)?\s*(?:받|수상|수여))"
        r"|포상(?:을|를)?\s*(?:받|수여)",
        "교외상(표창·포상·감사패 등) 의심",
        f"기재요령: 교외 기관·단체(장)가 수여한 상(표창·감사패 포함) 기재 불가 {_B_COMMON}",
        "outside_award",
    ),
    (
        r"[가-힣]{0,8}(?:구청장|청장|시장|군수|도지사|장관|의장|이사장|총재|협회장|기관장)"
        r"(?:으로부터|로부터|에게서|명의의?|이\s*수여한|가\s*수여한)\s*[가-힣\s]{0,10}?(?:상장|상|표창|감사패|공로패)",
        "교외 기관장 수여 상 의심",
        f"기재요령: 교외 기관·단체(장)가 수여한 상 기재 불가 {_B_COMMON}",
        "outside_award",
    ),
    # d. 장학 변형: 장학 혜택·학비/등록금 지원
    (
        r"장학(?:생|금|\s*혜택|\s*증서|\s*지원)(?:을|를|으로|에|의)?\s*(?:[가-힣]{0,4}\s)?"
        r"(?:선발|선정|수혜|받|지급|수여|혜택|대상|추천)"
        r"|(?:학비|등록금|교육비|수업료)(?:를|을)?\s*(?:전액\s*)?(?:지원|감면|면제)(?:을|를)?\s*(?:받|대상|혜택)"
        r"|장학\s*재단",
        "장학 혜택·학비 지원 관련 표현 의심",
        f"기재요령: 장학생·장학금 관련 내용 기재 불가 {_B_COMMON}",
        "scholarship",
    ),
    # d. 출간 변형: 집필·출판·서점 유통·인세, 학술지·학회 발표
    (
        r"(?:집필|저술|직접\s*쓴|자신이\s*쓴|직접\s*지은|창작한)[가-힣\s]{0,15}?(?:출간|출판|발간|발행|펴내|펴냄|펴낸)"
        r"|(?:출간|출판|발간)(?:되어|돼|되고|됨)[가-힣\s,]{0,12}?(?:서점|판매|유통|시중)"
        r"|(?<![가-힣])인세(?:를|로|가|\s*수익|\s*수입)"
        r"|서점에\s*(?:유통|판매|입고|진열|출시)"
        r"|(?-i:(?<![A-Za-z])ISBN(?![A-Za-z]))"
        r"|(?:책|도서|저서|교양서|소설|시집|에세이)(?:을|를)?\s*(?:출간|출판|발간|펴내|펴냄)(?:함|했|하여|해|하고|냄|내)?"
        r"|학술지에\s*(?:게재|등재|투고)(?:함|됨|되어|하여|했)"
        r"|학회에서\s*(?:직접\s*)?(?:구두\s*|포스터\s*)?발표(?:함|하여|해|했)",
        "논문 게재·도서 출간 의심 (표기 변형)",
        f"기재요령: 논문 투고/등재·학회 발표, 도서출간 사실 기재 불가 {_B_COMMON}",
        "paper_book",
    ),
    # d. 자격 취득 우회 서술
    (
        r"국가(?:기술|공인|전문)?\s?자격(?:증)?|자격증(?:을|를)?\s*(?:취득|획득|따|땄|준비|보유)"
        r"|자격(?:을|를)?\s*(?:취득|획득)",
        "자격 취득 사실 의심 (자격증 취득상황 이외 항목 기재 금지)",
        f"기재요령: 자격증 명칭·취득 사실은 해당 항목 외 기재 불가 {_B_COMMON}",
        "license",
    ),
    # d. 급수·검정·실기 시험 (교내·외 인증시험 참여 사실)
    (
        r"급수\s*시험|[가-힣]{1,6}\s?급수(?:를|을)?\s*(?:취득|따|획득|합격)"
        r"|(?<![0-9])[0-9]\s*급\s*(?:시험)?(?:에|을|를)?\s*(?:합격|취득|응시)"
        r"|(?:능력|실력)\s*검정|검정\s*시험|(?:실기|필기)\s*시험(?:에|을|를)?\s*(?:합격|응시)|(?:실기|필기)\s*합격",
        "급수·검정 시험 참여/합격 의심",
        f"기재요령: 교내·외 인증시험 참여 사실이나 성적 기재 불가 {_B_COMMON}",
        "certification_test",
    ),
    # d. 강사명: 초빙·외부 강사 + 이름 + 호칭, '성명 + 작가님·강사님·교수님'
    (
        r"(?:초빙|초청|외부|특강|명예)\s*(?:강사|작가|교수|강연자|연사)\s*[가-힣]{2,4}\s?"
        r"(?:선생님|강사님|작가님|교수님|박사님|님|씨)",
        "특정 강사명 의심 (초빙·외부 강사 이름)",
        f"기재요령: 학생이 참여한 강의의 특정 강사명 기재 불가 {_B_COMMON}",
        "lecturer",
    ),
    (
        r"(?<![가-힣])[" + _SURNAMES + r"][가-힣]{1,2}\s?(?:작가|강사|교수|박사)님",
        "특정 강사명 의심 (성명 + 호칭)",
        f"기재요령: 학생이 참여한 강의의 특정 강사명 기재 불가 {_B_COMMON}",
        "lecturer",
    ),
    # d. 학교 축제명: 따옴표 안 고유 명칭 + 축제·한마당 등
    (
        r"['\"‘“][가-힣A-Za-z0-9 ]{1,12}(?:축제|한마당|페스티벌|문화제|예술제|가요제|체육대회)['\"’”]"
        r"|['\"‘“][가-힣]{1,5}제['\"’”](?=[가-힣\s]{0,12}(?:축제|행사|부스|공연|무대))",
        "학교 축제명 의심 (재학 학교 식별 정보)",
        f"기재요령: 학교 축제명 등 재학 고교를 알 수 있는 내용 기재 불가 {_B_COMMON}",
        "school_name",
    ),
    # d. 대회 변형: 대회·경연·해커톤, 본선·예선·결선 진출, 챌린지 참가, 우수 팀 선정, 상 이름
    (
        r"(?<![가-힣A-Za-z])[가-힣A-Za-z]*(?:대회(?!의실)|경연|해커톤)",
        "대회·경연 참여 표현 의심",
        f"기재요령: 교내외 대회 참여·성적·수상실적 기재 불가 {_B_COMMON}",
        "competition",
    ),
    (
        r"(?:본선|예선|결선|준결승|결승(?![점선]))(?:에|까지|으로|을|를|에서)?\s*(?:진출|참가|통과|출전|탈락|올라)"
        r"|챌린지(?:에|에서|의)?\s*(?:참가|출전|진출|본선|예선|결선|우수|입상|수상|우승|최우수)"
        r"|(?:최우수|우수|우승|준우승|수상)\s*팀(?:으로|에)?\s*(?:선정|선발|뽑)",
        "대회 진출·입상 문맥 의심 (행사명으로 바꾼 편법 기재 포함)",
        f"기재요령: 대회명을 단순행사로 바꾼 편법 기재 포함, 대회 참여·수상 기재 불가 {_B_COMMON}",
        "competition",
    ),
    (
        r"(?:최우수상|우수상|장려상|금상|은상|특별상|입선|인기상|봉사상|모범상|선행상|효행상|노력상|아이디어상)"
        r"(?:을|를|으로)?\s*(?:수상|받|차지)|(?:대상|동상)(?:을)?\s*수상",
        "수상 실적 표현 의심",
        f"기재요령: 교내외 대회 수상실적은 수상경력 외 기재 불가 {_B_COMMON}",
        "competition",
    ),
    # d. 부모·친인척 직업 암시
    (
        _OCCUPATION
        + r"(?:이신|인|이셨던|이었던|이자|(?:으로|로)\s*(?:일하(?:시)?는|근무하(?:시)?는|재직\s*중인))\s*"
        + _PARENT,
        "부모(친인척) 직업명 의심 (사회·경제적 지위 암시)",
        f"기재요령: 부모(친인척 포함)의 직종·직업·직장·직위명 등 사회·경제적 지위 암시 기재 불가 {_B_COMMON}",
        "parent_status",
    ),
    (
        r"[가-힣]{1,6}(?:계|업계|업종|분야|회사|기업|병원|은행|공장|방송국|신문사|법원|약국|사무소)"
        r"(?:에|에서)\s*(?:종사|근무|재직|일하|다니)[가-힣]*\s*" + _PARENT
        + r"|" + _PARENT + r"(?:께서|가|이|는|은)?\s*(?:[가-힣]{1,6}\s)?(?:운영|경영)(?:하시|하)는\s*[가-힣]{1,6}"
        r"|" + _PARENT + r"(?:의|께서)\s*(?:회사|가게|식당|병원|매장|공장|농장|사업장|사무실)"
        # 조사 없이 붙은 꼴('아버지 회사 견학'). '병원'은 '할머니 병원 진료'처럼 직장이 아닌
        # 쓰임이 흔해 '의/께서'가 있을 때만 본다. '직장'은 직종을 특정하지 않아 hint_parent에 둔다.
        r"|" + _PARENT + r"\s+(?:회사|가게|식당|매장|공장|농장|사업장|사무실)"
        r"(?=$|[\s,.]|에|의|를|을|이|가|와|과|로|은|는)"
        r"|가업(?:을|를)?\s*(?:이어|잇|물려|계승)",
        "부모(친인척) 직종·직장 암시 의심",
        f"기재요령: 부모(친인척 포함)의 직종·직업·직장·직위명 등 사회·경제적 지위 암시 기재 불가 {_B_COMMON}",
        "parent_status",
    ),
    # d. 해외활동 변형: 해외·외국·현지 + 체류·봉사·연수·교환, 국가명 + 봉사·연수
    (
        r"(?:해외|외국|국외)\s*(?:[가-힣]{1,4}\s)?(?:봉사|연수|캠프|홈스테이|인턴십|교환)"
        r"|(?:해외|외국|국외)\s*(?:체류|생활|거주|탐방)|현지\s*(?:봉사|연수|체류|홈스테이)",
        "해외 활동 실적 의심 (표기 변형)",
        f"기재요령: 어학연수·해외봉사 등 해외 활동실적 및 관련 내용 기재 불가 {_B_COMMON}",
        "overseas",
    ),
    (
        r"(?:필리핀|캄보디아|베트남|라오스|네팔|몽골|인도네시아|태국|캐나다|미국|영국|호주|뉴질랜드|"
        r"일본|중국|싱가포르|동남아시아|동남아|아프리카|유럽)(?:의?\s*[가-힣]{1,6}?){0,2}(?:에서|으로|에)\s*"
        r"[가-힣\s]{0,12}?(?:봉사|어학연수|홈스테이|교육\s*나눔|나눔\s*활동|단기\s*연수)",
        "해외 활동 실적 의심 (국가명 + 봉사·연수)",
        f"기재요령: 어학연수·해외봉사 등 해외 활동실적 및 관련 내용 기재 불가 {_B_COMMON}",
        "overseas",
    ),
    # MOOC·방과후학교 우회 서술
    (
        r"온라인\s*공개\s*강좌|공개\s*온라인\s*강좌|방과\s*후\s*(?:학교|수업|강좌|프로그램|교실)"
        r"|(?:정규\s*)?수업이?\s*(?:끝난|마친)\s*(?:뒤|후)[가-힣\s]{0,12}?(?:강좌|프로그램)",
        "MOOC/방과후학교 활동 의심 (우회 표기)",
        f"기재요령: K-MOOC·MOOC·KOCW, 방과후학교 활동은 세특에 입력 불가 {_B_SETEUK}",
        "mooc_afterschool",
    ),
    # 연구보고서(소논문) 작성 — 허용 6과목은 rulebook 예외로 '확인 필요'
    # (인덱스 고정: 아래 _PATTERN_VALIDATORS가 EXTRA_RULE_PATTERNS[n]을 참조하므로
    #  새 패턴은 목록 끝에만 붙인다.)
    (
        r"연구\s?보고서(?:를|을)?\s*(?:작성|제출|완성|집필)",
        "연구보고서(소논문) 작성 표현 (세특 입력 불가, 지정 6개 과목 예외 존재)",
        f"기재요령: 자율탐구활동 연구보고서(소논문) 관련 사항 기재 불가 {_B_SETEUK}",
        "thesis",
    ),
    # 영재·발명교육 (해당 기록사항에만, 기관명 불가) — 쪽수 미확인 → 조항명만
    (
        r"영재\s?교육원|영재\s?학급|발명\s?교육\s?센터|발명\s?교실",
        "영재·발명교육 관련 표현 (영재·발명교육 기록사항에만 기재)",
        "기재요령: 영재·발명교육 수료 사항은 '영재·발명교육 기록사항'에만 기재(기관명 불가)",
        "gifted_edu",
    ),
    # 부모 직업명 + 호칭이 조사 없이 붙은 꼴('의사 어머니', '변호사 삼촌').
    # '대표·사장·임원'은 '학생 대표 어머니회'처럼 직업이 아닌 쓰임이 있어 뺀다.
    (
        r"(?<![가-힣])(?:한의사|치과의사|수의사|의사|약사|간호사|변호사|판사|검사|법조인|회계사|세무사|"
        r"변리사|교수|기자|경찰관|소방관|군인|장교|공무원|외교관|목사|사업가|기업가|국회의원|조종사|"
        r"파일럿|은행원|연구원|엔지니어|건축가|과학자)\s" + _PARENT + r"(?=$|[\s,.]|의|께|가|는|를|와|에게|이)",
        "부모(친인척) 직업명 의심 (사회·경제적 지위 암시)",
        f"기재요령: 부모(친인척 포함)의 직종·직업·직장·직위명 등 사회·경제적 지위 암시 기재 불가 {_B_COMMON}",
        "parent_status",
    ),
    # ── 2026-12-02 보강 (목록 끝에만 추가 — 위 인덱스 고정) ──
    # 호칭이 앞에 오는 어순: '아버지께서 의사이셔서', '부모님이 교사여서', '어머니가 변호사로 근무하시며'
    (
        _PARENT + r"(?:께서|가|이|는|은|도)\s*(?:[가-힣]{1,6}\s)?" + _OCCUPATION
        + r"(?:이시|이셔|이세요|이었|였|이어서|여서|이라서|라서|이며|이고|이신|인|이다|임"
        r"|(?:으로|로)\s*(?:일하|근무|재직|종사))",
        "부모(친인척) 직업명 의심 (사회·경제적 지위 암시)",
        f"기재요령: 부모(친인척 포함)의 직종·직업·직장·직위명 등 사회·경제적 지위 암시 기재 불가 {_B_COMMON}",
        "parent_status",
    ),
    # 교외 기관장 명의 상: '구청장상', '시장상', '도지사상', '국회의원상', '교육감 표창', '봉사 표창'.
    # 교육감·교육장 상도 교외상이다(교육관련기관 기관명 예외는 기관명 규칙에만 적용).
    (
        r"(?<![가-힣])[가-힣]{0,8}?(?:구청장|시장|군수|도지사|국회의원|장관|교육감|교육장|국회의장|의장|"
        r"이사장|총재|협회장|청장|위원장|총리|대통령)\s?(?:상장|상|표창|감사장|공로상)"
        r"(?=$|[\s,.)]|을|를|이|은|도|으로|과|와|의|에|까지|만|받|수상)"
        r"|(?<![가-힣])(?:봉사|선행|효행|모범|공로|우수)\s?표창(?!장)",
        "교외 기관장 명의 상·표창 의심",
        f"기재요령: 교외 기관·단체(장)가 수여한 상(표창 포함) 기재 불가 {_B_COMMON}",
        "outside_award",
    ),
    # 석차·등수·내신 등급·백분위·해외 시험(AP·SAT·IB) 성적
    (
        r"(?:전교|전체|학년|학급|반|교내|계열|과목)\s*(?:석차\s*)?\d+\s*등(?![급분])"
        r"|석차(?:가|는)?\s*\d+\s*(?:등|위)"
        r"|내신(?:\s*평균)?\s*\d+(?:\.\d+)?\s*등급"
        r"|\d+(?:\.\d+)?\s*등급(?:\s*(?:향상|상승|하락)|(?:을|를)?\s*받|(?:으로|로)\s*(?:올|향상|상승))"
        r"|백분위(?:가|는)?\s*\d+"
        r"|(?-i:(?<![A-Za-z])(?:AP|SAT|PSAT|ACT|IB)(?![A-Za-z]))\s*(?:시험|점수|성적|\d+\s*점)",
        "석차·등급·백분위 등 성적 표기 의심",
        f"기재요령: 교외 성적·석차·등급·백분위 기재 불가 {_B_COMMON}",
        "score",
    ),
    # 박물관·과학관 등 기관명, 국립·시립 기관, 한국은행, 구청·시청 주최
    (
        r"(?:국립|시립|도립|구립|군립)[가-힣]{1,10}(?:과학관|박물관|미술관|도서관|천문대|수목원|기념관|생태원)"
        r"|(?<![가-힣])[가-힣]{2,10}(?:과학관|박물관|미술관|기념관|천문대|생태원)"
        r"(?=$|[\s,.)]|의|에|을|를|과|와|이|가|은|는|견학|방문|주최|주관|체험)"
        r"|한국은행"
        r"|(?<![가-힣])[가-힣]{0,6}(?:구청|시청|군청|도청)(?:에서|이|의|과|와|가)?\s*(?:주최|주관|후원|개최)",
        "기관명 의심 (교육관련기관 외 기관명 기재 금지)",
        f"기재요령: 교육관련기관 외 기관명(기구·단체·조직) 기재 불가 {_B_COMMON}",
        "institution",
    ),
]
_BASE_PATTERNS = frozenset(p for p, *_ in RULE_PATTERNS)
RULE_PATTERNS.extend(EXTRA_RULE_PATTERNS)

# ── 매치 단위 검증(오탐 제거) ──
# 시험 성적 맥락 어휘: '%' 표기는 이 어휘가 가까이 있을 때만 성적으로 본다
# (실험 오차·농도·비율 같은 측정값 백분율은 성적이 아님).
_SCORE_CONTEXT_RE = re.compile(r"백분위|성적|점수|등급|석차|시험|모의|학력평가|상위|원점수|표준점수")
_SCORE_PATTERN = RULE_PATTERNS[0][0]

# '-대'로 끝나는 일반어(대학명 줄임 아님)
_COMMON_DAE_WORDS = frozenset(
    "현대 근대 고대 시대 세대 최대 확대 극대 절대 상대 반대 기대 무대 지대 열대 온대 한대 연대 부대 군대 "
    "거대 광대 관대 등대 중대 강대 학대 환대 접대 교대 과대 초대 대대 당대 후대 역대 침대 장대 막대 성대 "
    "본대 분대 명문 지방 국립 사립 공립 전문 신설 인근 지역 외국 해외 유명 희망 목표 진학 일반 종합 원격 "
    "사이버 여자 상위권 하위권 지망 다른 여러 모든 해당 이공 인문".split()
)
_DAE_SUFFIX_RE = re.compile(
    r"(?:과학기술대|과기대|공과대|공대|의과대|의대|교육대|교대|여자대|여대|외국어대|외대|예술대|예대|"
    r"체육대|체대|과학대)(?:학)?$|대학$|대$"
)
# 기관 접미 앞의 일반어(고유 기관명이 아님)
_GENERIC_ORG_PREFIX = frozenset(
    "국립 관련 해당 지역 민간 공공 정부 국가 전문 여러 다양한 각종 연구 과학 의료 교육 국내 해외 외국 "
    "정부출연 공공기관 비영리 사설 산하 협력 주요 유관 학술".split()
)
# '연구원'이 사람(직함)인 경우의 앞말
_PERSON_RESEARCHER_RE = re.compile(r"(?:책임|선임|수석|전임|객원|박사|인턴|현직|주임|보조|학생|연구)$")
# 학교 안 자치 조직(위원회) 앞말
_SCHOOL_COMMITTEE_RE = re.compile(
    r"학생|학급|자치|선거|학교|동아리|축제|준비|기획|운영|편집|행사|교내|모둠|학년|대의원|급식|도서|반$"
)
_EDU_ORG_RE = re.compile(
    r"(?:교육부|[가-힣]*교육청|[가-힣]*교육지원청|[가-힣]*교육연구정보원|[가-힣]*교육연수원|"
    r"[가-힣]*교육과학연구원|[가-힣]*학생교육원|한국교육과정평가원|한국교육개발원|한국교육학술정보원)"
)
# 강사명 패턴의 '성씨로 시작하는 일반어'(이번·유명·전문 …) 및 관형형 어미
_LECTURER_NOT_NAME = frozenset(
    "이번 이분 이날 유명 전문 현직 원로 신진 지역 공동 우리 모든 정규 정식 최근 한국 서울 강연 강의 "
    "담당 주임 초청 초빙 외부 명예 대학 고등 해당 여러 다른 방문 객원 겸임 전임 유능 연구".split()
)
_LECTURER_BAD_LAST = frozenset("은는을를의된던운할한인적")
_FESTIVAL_NOT_NAME_RE = re.compile(r"(?:문제|경제|과제|주제|규제|체제|통제|해제|억제|전제|명제|세제|의제|편제|학제)$")
_COMMON_COUNT_WORDS = frozenset("세계 관계 단계 경계 체계 한계 생태계 학계 업계 각계".split())


def _strip_tail_particles(word: str) -> str:
    return re.sub(r"(?:으로|에서|의|에|와|과|를|을|은|는|이|가|로)$", "", word)


_SCORE_STRONG_RE = re.compile(r"백분위|성적|점수|등급|석차|원점수|표준점수|내신")
# '5점 만점'(평가 척도), '3점을 지나는'(기하의 점) 같은 성적이 아닌 '점'
_POINT_SCALE_RE = re.compile(r"\s*만점")
_GEOMETRY_POINT_RE = re.compile(r"\s*(?:을|를|이|에서|과|와)?\s*(?:지나|잇|이은|이어|연결|통과|찍)")
# '30% 이상 복습', '상위 10% 구간' 같은 비율 표현(성적 근거 어휘가 없으면 성적 아님)
_RATIO_FOLLOW_RE = re.compile(r"\s*(?:이상|이하|미만|초과|정도|가량|씩|구간|만큼|내외)")


def _valid_score(text: str, m: re.Match) -> bool:
    g = m.group().rstrip()
    after = text[m.end() : m.end() + 12]
    if g.endswith("점"):
        return not (_POINT_SCALE_RE.match(after) or _GEOMETRY_POINT_RE.match(after))
    if not g.endswith("%"):
        return True
    window = text[max(0, m.start() - 12) : m.end()]
    if not _SCORE_CONTEXT_RE.search(window):
        return False
    if _RATIO_FOLLOW_RE.match(after) and not _SCORE_STRONG_RE.search(window):
        return False
    return True


def _valid_competition(text: str, m: re.Match) -> bool:
    # '기대회로'(기대 + 회로)처럼 '대회'가 낱말 경계를 걸친 경우
    return not (m.group().endswith("기대회") and text[m.end() : m.end() + 1] == "로")


# 박물관·과학관 등 앞말이 일반어(고유 기관명이 아님)
_GENERIC_PLACE_PREFIX = frozenset(
    "학교 교내 지역 가상 온라인 사이버 디지털 미니 작은 우리 학급 마을 동네 어린이 청소년 이동 체험 "
    "과학 역사 미술 자연사 해양 민속 전쟁 기념 근처 인근 주변 국내 해외 지방".split()
)


def _valid_named_place(text: str, m: re.Match) -> bool:
    word = m.group()
    sm = re.search(r"(?:과학관|박물관|미술관|기념관|천문대|생태원)$", word)
    if sm and not re.match(r"(?:국립|시립|도립|구립|군립)", word):
        return word[: sm.start()] not in _GENERIC_PLACE_PREFIX
    return True


def _valid_university(text: str, m: re.Match) -> bool:
    word = re.sub(r"\s.*$", "", m.group())  # 'OO대 OO학과'에서 대학명 토큰만
    prefix = _DAE_SUFFIX_RE.sub("", word)
    return prefix not in _COMMON_DAE_WORDS and word not in _COMMON_DAE_WORDS


def _valid_institution(text: str, m: re.Match) -> bool:
    word = m.group()
    if _EDU_ORG_RE.fullmatch(word):
        return False
    suffix_m = re.search(r"(?:연구원|연구소|연구센터|과학원|진흥원|재단|공단|협회|학회|위원회)$", word)
    prefix = word[: suffix_m.start()] if suffix_m else word
    if prefix in _GENERIC_ORG_PREFIX:
        return False
    if word.endswith("연구원") and _PERSON_RESEARCHER_RE.search(prefix):
        return False
    if word.endswith("위원회") and _SCHOOL_COMMITTEE_RE.search(prefix):
        return False
    return True


def _valid_lecturer_name(text: str, m: re.Match) -> bool:
    name = re.match(r"[가-힣]+", m.group()).group()
    return name not in _LECTURER_NOT_NAME and name[-1] not in _LECTURER_BAD_LAST


def _valid_festival(text: str, m: re.Match) -> bool:
    inner = m.group().strip("'\"‘’“”")
    return not _FESTIVAL_NOT_NAME_RE.search(inner)


def _valid_parent_domain(text: str, m: re.Match) -> bool:
    head = re.match(r"[가-힣]+", m.group())
    if head and head.group() in _COMMON_COUNT_WORDS:
        return False
    return True


_PATTERN_VALIDATORS = {
    _SCORE_PATTERN: _valid_score,
    EXTRA_RULE_PATTERNS[1][0]: _valid_university,
    EXTRA_RULE_PATTERNS[2][0]: _valid_university,
    EXTRA_RULE_PATTERNS[3][0]: _valid_university,
    EXTRA_RULE_PATTERNS[5][0]: _valid_institution,
    EXTRA_RULE_PATTERNS[13][0]: _valid_lecturer_name,
    EXTRA_RULE_PATTERNS[14][0]: _valid_festival,
    EXTRA_RULE_PATTERNS[19][0]: _valid_parent_domain,
    EXTRA_RULE_PATTERNS[15][0]: _valid_competition,
    EXTRA_RULE_PATTERNS[28][0]: _valid_score,
    EXTRA_RULE_PATTERNS[29][0]: _valid_named_place,
}
assert EXTRA_RULE_PATTERNS[13][3] == "lecturer" and EXTRA_RULE_PATTERNS[14][3] == "school_name"
assert EXTRA_RULE_PATTERNS[5][3] == "institution" and EXTRA_RULE_PATTERNS[19][3] == "parent_status"
assert EXTRA_RULE_PATTERNS[15][3] == "competition" and EXTRA_RULE_PATTERNS[28][3] == "score"
assert EXTRA_RULE_PATTERNS[29][3] == "institution"

# ── 문맥 결합 규칙: 소논문 실적(연구주제·참여인원·소요시간) ──
_SENT_RE = re.compile(r"[^.!?\n]+")
_QUOTED_TOPIC_RE = re.compile(r"['\"‘“][^'\"‘’“”\n]{3,40}['\"’”]")
_RESEARCH_WORD_RE = re.compile(r"탐구|연구|실험|보고서|논문")
_HEADCOUNT_RE = re.compile(r"(?<![0-9])[0-9]{1,2}\s*명(?!씩)|(?:두|세|네|다섯|여섯)\s*명(?!씩)")
_DURATION_RE = re.compile(r"[0-9]+\s*(?:시간|일|주|개월|달)\s*(?:에\s*걸쳐|동안|간)")
_REPORT_WORD_RE = re.compile(r"(?:탐구|연구)\s?보고서")
_CLASSROOM_RE = re.compile(r"모둠|수업\s*시간|씩")

THESIS_RECORD_REASON = "소논문 실적(연구주제·참여인원·소요시간) 기재 의심"
THESIS_RECORD_BASIS = (
    "기재요령: 연구보고서(소논문) 실적(제목·연구주제·참여인원·소요시간)은 허용 과목도 기재 불가 "
    + _B_SETEUK
)


def _thesis_record_findings(text: str) -> list[tuple[str, str, str, str]]:
    """연구주제(인용부호)와 참여인원·소요시간·보고서 중 하나 이상이 한 문장에 함께 있으면 검출."""
    out = []
    for sm in _SENT_RE.finditer(text):
        sent = sm.group()
        topic = _QUOTED_TOPIC_RE.search(sent)
        if not topic or not _RESEARCH_WORD_RE.search(sent) or _CLASSROOM_RE.search(sent):
            continue
        extra = sum(
            bool(rx.search(sent)) for rx in (_HEADCOUNT_RE, _DURATION_RE, _REPORT_WORD_RE)
        )
        if extra >= 1:
            out.append((topic.group(), THESIS_RECORD_REASON, THESIS_RECORD_BASIS, "thesis_record"))
    return out


_CONTEXT_RULES = (_thesis_record_findings,)


# ──────────────────────────────────────────────
# 교사 판단(확인 필요) 힌트 패턴
# 규정이 판단을 학교·교사에게 맡기거나 문장만으로는 위반 여부를 가를 수 없는 표현.
# 자동으로 '기재 불가'를 정하지 않고, 이유를 붙여 '확인 필요'로 넘긴다.
# 결과 dict에 level="hint", severity="주의", judgment=<교사에게 넘기는 이유>가 붙는다.
# 정밀도 우선: 어휘군·문형으로만 쓰고, 위반 패턴과 겹치는 범위는 위반 쪽을 남긴다.
# ──────────────────────────────────────────────
HINT_LEVEL = "hint"
_HINT_BASIS = "기재요령에 명문 판단 없음 — 학교·교사 확인 사항"

HINT_PATTERNS = [
    # 대회 암시: 전국 규모 무대·선발형 행사·학교 대표·공모형 행사·학술 발표회
    (
        r"(?:전국|광역|시도|교외)\s*(?:규모|단위)의?\s*[가-힣]{0,6}?\s*"
        r"(?:무대|대항전|리그|행사|캠프|발표회|토론회|축전|페스티벌)"
        r"|(?:청소년|학생)\s*(?:학술|연구|탐구)\s*(?:발표회|학술제|포럼)"
        r"|[가-힣]{0,8}(?:캠프|행사|아카데미|프로그램)에\s*선발(?:되|돼|됨)"
        r"|(?<![가-힣])(?:학교|교내|지역|시|도)\s*대표\s*(?:로\s*(?:출전|참가|선발|나가)|선수|팀으로)"
        r"|(?:정책|아이디어|작품)\s*(?:제안\s*)?(?:공모|행사)",
        "대회 참여 암시 표현",
        "hint_competition",
        "대회(경연·선발형 행사) 여부 학교 확인 필요 — 대회면 기재 불가, 수업 연계 활동이면 표현 수정",
    ),
    # 방과후·정규 교육과정 외 강좌 암시
    (
        r"정규\s*(?:수업|교육\s*과정|교과\s*시간)\s*(?:이후|후|뒤|외|이외|밖)"
        r"|(?:방과|하교|일과)\s*(?:후|이후|뒤)(?:에)?\s*[가-힣\s]{0,12}?(?:강좌|특강|심화반|보충반|프로그램)"
        r"|(?:심화|특성화|야간|주말|방학\s*중?)\s*(?:강좌|특강)"
        r"|(?:야간|주말)\s*(?:교실|학교)",
        "방과후·정규 교육과정 외 강좌 암시 표현",
        "hint_afterschool",
        "방과후학교·정규 교육과정 외 강좌 여부 학교 확인 필요 — 방과후학교면 세특 입력 불가",
    ),
    # 교외·수업 외 활동 암시(영역 적합성): 학교 밖·교외 기관, 외부 주관 강좌, 온라인 강좌 수강, 축제
    (
        r"(?<![가-힣])학교\s*밖(?!으로|\s*청소년)"
        r"|(?<![가-힣])교외\s*(?:활동|기관|프로그램|행사|체험|캠프|교육|강좌|봉사)"
        r"|외부\s*(?:기관|단체)\s*(?:주최|주관|운영)?\s*(?:프로그램|행사|캠프|강좌)"
        r"|(?:대학|기관|단체|재단)\s*(?:주최|주관|개설|운영|연계)의?\s*[가-힣\s]{0,8}?(?:강좌|캠프|프로그램|강의|행사|체험)"
        r"|(?:온라인|인터넷|원격)\s*(?:공개\s*)?(?:강좌|강의)(?:를|을)?\s*(?:수강|듣|들으|들은|이수|청강)"
        r"|(?:학교|교내)\s*축제|축제\s*(?:부스|기간|무대)"
        r"|청소년\s*(?:수련관|수련원|문화의\s*집)",
        "교외·수업 외 활동 암시 표현",
        "hint_outside",
        "교외 활동·수업 외 활동 여부 학교 확인 필요 — 세특은 수업 중 관찰 내용 중심(영역 적합성)",
    ),
    # 가정의 사회·경제적 지위 암시(직종·직장 우회, 가구 형태)
    (
        r"(?<![가-힣])(?:맞벌이|외벌이|한부모|조손|기초\s*생활\s*수급|차상위|저소득)\s*(?:가정|가구|계층|가족)?"
        r"|(?:운영|경영|근무|종사|재직)(?:하시|하)는\s*(?:[가-힣]{1,4}\s)?" + _PARENT
        # 맨 '부모'(님 없음)는 '부모의 직업 분포'처럼 일반 주제어로 쓰여 학생 본인 가정을 가리키는 호칭만 본다
        + r"|(?:부모님|아버지|어머니|아빠|엄마|부친|모친)(?:의|께서|가|는|은)?\s*(?:직업|직장|일터|근무지|사업장|업무)"
        r"|(?<![가-힣])(?:법조인|의료인|금융인|언론인|정치인|기업인|경영인)\s*(?:가정|집안|가족)",
        "가정의 사회·경제적 지위 암시 표현",
        "hint_parent",
        "부모·가정의 직종·사회경제적 지위 암시 여부 학교 확인 필요",
    ),
    # 자격·인증시험 합격 암시
    (
        r"(?:시험|검정)(?:에서|에)?\s*(?:최종\s*)?합격|최종\s*합격"
        r"|(?:자격|인증|면허|급수)\s*(?:취득\s*)?(?:과정|준비|대비)"
        r"|(?:능력|역량)\s*인증\s*(?:과정|프로그램|시험)",
        "자격·인증시험 합격/취득 암시 표현",
        "hint_certification",
        "자격 취득·인증시험 참여 여부 학교 확인 필요 — 해당되면 자격증 취득상황 외 기재 불가",
    ),
    # 사교육 언급
    (
        r"(?<![대입])학원(?!\s*(?:폭력|물))|교습소|과외\s*(?:수업|교습|선생)|(?<![가-힣])사교육(?!\s*(?:비|정책|문제|경감|시장))",
        "사교육 언급",
        "hint_private_edu",
        "사교육 언급 — 명문 금지는 없으나 교사 관찰 근거·사교육 유발 우려 학교 판단 필요",
    ),
    # 특정 상호(서비스) 우회 묘사
    (
        r"(?:세계|국내|국내외)\s*(?:최대|최고|1위)의?\s*[가-힣\s]{0,10}?"
        r"(?:플랫폼|포털|검색\s*엔진|메신저|사이트|동영상\s*서비스|온라인\s*서비스|앱|어플)",
        "특정 상호(서비스) 우회 묘사",
        "hint_brand",
        "상호명은 없지만 특정 서비스가 사실상 특정되는지 교사 확인 필요",
    ),
    # 생성형 AI 활용 서술
    (
        r"(?:생성형|대화형)\s*(?:AI|인공지능)\s*(?:서비스|도구|프로그램|챗봇)?(?:에|에게|을|를|로|으로)?\s*"
        r"(?:[가-힣]{1,4}\s)?(?:질문|활용|이용|사용|입력|물어|대화)"
        r"|(?:AI|인공지능)\s*챗봇(?:에|에게|을|를)?\s*(?:질문|활용|이용|사용|입력|물어)",
        "생성형 AI 활용 서술",
        "hint_genai",
        "학생의 생성형 AI 활용 서술 — 학생 실제 수행·교사 관찰 근거 확인 필요",
    ),
]
HINT_RULE_IDS = frozenset(r for _p, _r, r, _j in HINT_PATTERNS)
# 힌트 → 관련 기재금지 범주(few-shot 예시 선택 가산용)
HINT_TO_CATEGORY = {
    "hint_competition": "competition",
    "hint_afterschool": "mooc_afterschool",
    "hint_outside": "mooc_afterschool",
    "hint_parent": "parent_status",
    "hint_certification": "certification_test",
    "hint_private_edu": "institution",
    "hint_brand": "brand",
}

# 부모 호칭이 있는 문장에서 '○○계'(직종 분야) 어휘 — 문맥 결합 힌트
_FIELD_WORD_RE = re.compile(
    r"(?<![가-힣])(?:법조|의료|금융|언론|정|재|학|교육|문화|예술|연예|체육|종교|방송|산업|공직)계"
)
_PARENT_RE = re.compile(_PARENT)


def _parent_field_hints(text: str) -> list[tuple[int, int, str]]:
    out = []
    for sm in _SENT_RE.finditer(text):
        sent = sm.group()
        if not _PARENT_RE.search(sent):
            continue
        for m in _FIELD_WORD_RE.finditer(sent):
            out.append((sm.start() + m.start(), sm.start() + m.end(), "hint_parent"))
    return out


_HINT_JUDGMENTS = {rid: (reason, judgment) for _p, reason, rid, judgment in HINT_PATTERNS}


def _hint_hits(text: str, taken: list[tuple[int, int]]) -> list[tuple[int, int, str]]:
    """힌트 패턴 (시작, 끝, rule_id) 목록. 위반 검출 범위(taken)·앞선 힌트와 겹치면 건너뛴다."""
    hits: list[tuple[int, int, str]] = []
    for pattern, _reason, rid, _j in HINT_PATTERNS:
        for m in re.finditer(pattern, text):
            if m.group().strip():
                hits.append((m.start(), m.end(), rid))
    hits.extend(_parent_field_hints(text))
    hits.sort()
    out = []
    spans = list(taken)
    for s, e, rid in hits:
        if any(s < te and ts < e for ts, te in spans):
            continue
        spans.append((s, e))
        out.append((s, e, rid))
    return out


def _hint_finding(word: str, rid: str) -> dict:
    reason, judgment = _HINT_JUDGMENTS[rid]
    return {
        "word": word,
        "reason": f"{reason} — 교사 판단 필요",
        "basis": _HINT_BASIS,
        "rule_id": rid,
        "level": HINT_LEVEL,
        "severity": "주의",
        "judgment": judgment,
        "suggestion_1": "수업 중 관찰한 학습 과정 중심으로 다시 서술",
        "suggestion_2": "해당 활동이 기재 가능한 활동인지 학교 기준 확인 후 유지·삭제",
    }


def _hint_findings(text: str, taken: list[tuple[int, int]]) -> list[dict]:
    """힌트 패턴 검출. 위반 검출 범위(taken)와 겹치면 건너뛴다."""
    return [_hint_finding(text[s:e].strip(), rid) for s, e, rid in _hint_hits(text, taken)]


# ── 입력 정규화(우회 표기 대응) ──
# 제로폭·서식 문자('서울'+U+200B+'대' 같은 끼워 넣기), 전각 영숫자('ＴＯＥＩＣ'), 한자 표기('特許')를
# 검사용 사본에서만 정규화하고, 검출 위치는 원문 오프셋으로 되돌려 보고한다.
# NFKC는 전각·반각 영역(U+FF00-FFEF)과 CJK 호환 한자(U+F900-FAFF)에만 적용한다 —
# 전체 NFKC는 '…'→'...', '①'→'1'처럼 문장 분리·숫자 패턴을 바꿔 오탐을 만든다.
_HANJA_MAP = {
    "特": "특", "許": "허", "出": "출", "願": "원", "登": "등", "錄": "록",
    "大": "대", "學": "학", "校": "교", "院": "원", "獎": "장", "奬": "장", "金": "금", "生": "생",
    "表": "표", "彰": "창", "賞": "상", "論": "논", "文": "문", "海": "해", "外": "외",
}
_NORM_TRIGGER_RE = re.compile(
    "|".join(
        (
            _TC_INVISIBLE_RE.pattern,
            _TC_CONTROL_RE.pattern,
            _TC_SPECIAL_SPACE_RE.pattern,
            "[" + chr(0xFF00) + "-" + chr(0xFFEF) + chr(0xF900) + "-" + chr(0xFAFF) + "]",
            "[" + "".join(_HANJA_MAP) + "]",
        )
    )
)


def _normalize_with_map(text: str) -> tuple[str, list[int] | None]:
    """(검사용 정규화 사본, 사본 위치 → 원문 위치 목록)을 돌려준다. 바꿀 것이 없으면 (원문, None)."""
    if not _NORM_TRIGGER_RE.search(text):
        return text, None
    out: list[str] = []
    idx: list[int] = []
    for i, ch in enumerate(text):
        if ch in "\t\n\r":
            rep = ch
        elif _TC_INVISIBLE_RE.match(ch) or _TC_CONTROL_RE.match(ch):
            continue
        elif _TC_SPECIAL_SPACE_RE.match(ch):
            rep = " "
        else:
            cp = ord(ch)
            rep = unicodedata.normalize("NFKC", ch) if (0xFF00 <= cp <= 0xFFEF or 0xF900 <= cp <= 0xFAFF) else ch
            rep = "".join(_HANJA_MAP.get(c, c) for c in rep)
        for c in rep:
            out.append(c)
            idx.append(i)
    idx.append(len(text))
    return "".join(out), idx


def rule_spans_for_word(finding: dict) -> list[tuple[int, int]]:
    """검출 결과의 원문 위치 목록(rule_based_filter가 붙인 'spans'). 없으면 빈 목록."""
    return [tuple(s) for s in (finding.get("spans") or [])]


class _SpanContainIndex:
    """(시작, 끝) 범위 목록에서 '[s, e)를 감싸는 범위가 있는가'를 O(log n)에 답한다."""

    def __init__(self, spans: list[tuple[int, int]]):
        ordered = sorted(spans)
        self._starts = [s for s, _ in ordered]
        self._max_end: list[int] = []
        best = -1
        for _, e in ordered:
            best = max(best, e)
            self._max_end.append(best)

    def contains(self, start: int, end: int) -> bool:
        # 시작이 start 이하인 범위 중 끝이 가장 먼 것이 end 이상이면 감싸는 범위가 있다.
        k = bisect.bisect_right(self._starts, start)
        return k > 0 and self._max_end[k - 1] >= end


def is_hint(finding: dict) -> bool:
    """교사 판단(확인 필요) 힌트 검출이면 True."""
    return finding.get("level") == HINT_LEVEL or finding.get("rule_id") in HINT_RULE_IDS


def rule_based_filter(
    text: str, custom_words: list[str] | None = None, include_hints: bool = True
) -> list[dict]:
    """정규표현식 + 문맥 결합 규칙 + 사용자 정의 금칙어로 명백한 금지 패턴을 우선 검출한다.

    include_hints=True면 교사 판단 힌트(level='hint', severity='주의')도 함께 돌려준다.
    수정본·초안 재검사처럼 '금지 패턴 잔존' 여부만 볼 때는 False로 부른다.

    제로폭 문자·전각 영숫자·한자 표기는 검사용 사본에서 정규화해 잡고, 보고 단어와 위치는
    원문 기준이다. 각 결과에는 원문 위치 'start'·'end'(첫 검출)와 'spans'(같은 단어의 모든 검출
    위치 [(시작, 끝)])가 붙는다 — 오류 리포트가 낱말을 다시 찾지 않고 이 위치를 쓴다.
    """
    findings: list[dict] = []
    by_word: dict[str, dict] = {}
    span_sets: dict[str, set[tuple[int, int]]] = {}
    text = text or ""
    ntext, nmap = _normalize_with_map(text)

    def to_orig(s: int, e: int) -> tuple[int, int]:
        if nmap is None:
            return s, e
        if e <= s:
            return nmap[s], nmap[s]
        return nmap[s], nmap[e - 1] + 1

    def add(s: int, e: int, base: dict) -> None:
        """정규화 사본 위치 (s, e)의 검출을 원문 낱말·위치로 기록한다."""
        os_, oe = to_orig(s, e)
        raw = text[os_:oe]
        os_ += len(raw) - len(raw.lstrip())
        oe -= len(raw) - len(raw.rstrip())
        word = text[os_:oe]
        if not word:
            return
        f = by_word.get(word)
        if f is not None:
            if (os_, oe) not in span_sets[word]:
                span_sets[word].add((os_, oe))
                f["spans"].append([os_, oe])
            return
        f = {"word": word, **base, "start": os_, "end": oe, "spans": [[os_, oe]]}
        by_word[word] = f
        span_sets[word] = {(os_, oe)}
        findings.append(f)

    def violation(reason, basis, rule_id) -> dict:
        return {
            "reason": reason,
            "basis": basis,
            "rule_id": rule_id,
            "suggestion_1": "해당 표현 삭제 후 학습 과정 중심으로 서술",
            "suggestion_2": "구체적 명칭·수치 대신 성장 과정과 노력을 서술",
        }

    spans: list[tuple[int, int]] = []  # 정규화 사본 기준 검출 범위(힌트 겹침 판정용)
    for pattern, reason, basis, rule_id in RULE_PATTERNS:
        validator = _PATTERN_VALIDATORS.get(pattern)
        # 포함 판정용 색인: 이 패턴 이전까지의 범위만 보면 된다(같은 패턴의 비어 있지 않은
        # finditer 매치끼리는 겹치지 않으므로 서로를 포함할 수 없다). 정렬 + 누적 최대 끝으로
        # 매치마다 any() 전수 비교(O(n²)) 대신 bisect 한 번(O(log n))으로 판정한다.
        contain_idx = _SpanContainIndex(spans) if pattern not in _BASE_PATTERNS else None
        for m in re.finditer(pattern, ntext, flags=re.IGNORECASE):
            if not m.group().strip():
                continue
            if validator is not None and not validator(ntext, m):
                continue
            # 보강 패턴이 기존 검출 범위 안쪽을 다시 잡으면 중복 행이 되므로 건너뛴다
            if contain_idx is not None and contain_idx.contains(m.start(), m.end()):
                continue
            spans.append(m.span())
            add(m.start(), m.end(), violation(reason, basis, rule_id))
    for rule in _CONTEXT_RULES:
        for word, reason, basis, rule_id in rule(ntext):
            pos = ntext.find(word)
            if pos >= 0:
                spans.append((pos, pos + len(word)))
                add(pos, pos + len(word), violation(reason, basis, rule_id))
    for word in custom_words or []:
        word = word.strip()
        if not word or word in by_word:
            continue
        nword = _normalize_with_map(word)[0].strip()
        hits = [m.span() for m in re.finditer(re.escape(nword), ntext)] if nword else []
        if not hits:
            continue
        base = {
            "reason": "사용자 정의 금칙어",
            "basis": "사용자 정의 금칙어",
            "rule_id": "custom_word",
            "suggestion_1": "해당 표현 삭제 또는 일반 명사로 대체",
            "suggestion_2": "맥락에 맞는 중립적 표현으로 대체",
        }
        for s, e in hits:
            spans.append((s, e))
            add(s, e, base)
    if include_hints:
        for s, e, rid in _hint_hits(ntext, spans):
            os_, oe = to_orig(s, e)
            word = text[os_:oe].strip()
            if word and word not in by_word:
                h = _hint_finding("", rid)
                h.pop("word")
                add(s, e, h)
    return findings


def parse_custom_words(raw: str) -> list[str]:
    """쉼표/줄바꿈으로 구분된 사용자 정의 금칙어 문자열을 리스트로 변환한다."""
    return [w.strip() for w in re.split(r"[,\n]", raw) if w.strip()]


def filter_ignored(findings: list[dict], ignored) -> list[dict]:
    """ignored(단어 집합)에 포함된 검출어를 제외한다."""
    ignore_set = set(ignored)
    return [f for f in findings if f.get("word") not in ignore_set]


# ──────────────────────────────────────────────
# 문체·상투 표현 점검 (규칙 기반, API 불필요)
# ──────────────────────────────────────────────
CLICHE_EXPRESSIONS = [
    "적극적으로 참여함",
    "적극적으로 참여하",
    "성실하게 임",
    "성실한 태도",
    "열심히 노력",
    "최선을 다함",
    "최선을 다하는",
    "눈에 띄",
    "매우 우수함",
    "탁월한 능력",
    "뛰어난 역량을 보임",
    "훌륭한 자세",
    "많은 것을 배움",
    "큰 도움이 됨",
    "모범이 됨",
]


# 한글 표기 원칙(기재요령 p.28)의 예외로 널리 쓰이는 영문 약어·단위
# (OECD 같은 기관 약어는 기관명 금지 패턴 대상이라 넣지 않는다)
ALLOWED_ENGLISH_TERMS = {
    "CEO", "PD", "UCC", "IT", "POP", "CF", "TV", "PAPS", "SNS", "PPT", "AI",
    "CD", "DVD", "GPS", "ID", "URL", "PDF", "USB", "VR", "AR", "IoT",
    "km", "cm", "mm", "kg", "cc", "ml",
}
_ALLOWED_ENGLISH_UPPER = {t.upper() for t in ALLOWED_ENGLISH_TERMS}

# 미매칭 괄호를 최대 몇 개까지 보고할지 (병리적 입력에서 경고 폭주 방지)
_MAX_BRACKET_WARNINGS = 3

_QUOTE_LABELS = {"'": "작은따옴표", '"': "큰따옴표"}

# 물결표와 그 변형: ~(U+007E) ∼(U+223C) 〜(U+301C) ～(U+FF5E)
TILDE_CHARS = "~∼〜～"
TILDE_GUIDE = "범위는 '~' 대신 붙임표 '-'로 표기(예: 3-4시간, 2026.3.-7.)"

# 지양 대상 특수문자: 원문자·불릿류 + 물결표(변형 포함).
# 물결표는 숫자 범위(3~4시간)여도 항상 경고한다 — 현장 지침이 특수기호 지양이고,
# 문장 부호 제17항이 붙임표(-) 대체를 허용하며, 기재요령 예시도 기간을
# '2026.03.04.-2026.07.08.'처럼 붙임표로 적는다.
# 이모지(BMP 밖 + 기타 기호·딩뱃 U+2600-27BF)는 ZWJ(U+200D)·이형 선택자(U+FE0F)로 이은
# 묶음을 한 글자로 본다. 화살표(U+2190-21FF, U+2B00-2BFF 일부)와 한글 아래아 'ㆍ'(U+318D,
# 가운뎃점 '·' 대신 쓰는 경우가 많음)도 지양 대상으로 본다.
_EMOJI_BASE = (
    "[" + chr(0x2600) + "-" + chr(0x27BF) + chr(0x2B00) + "-" + chr(0x2BFF)
    + chr(0x1F000) + "-" + chr(0x1FAFF) + "]"
)
_EMOJI_SEQ = (
    _EMOJI_BASE + "[" + chr(0xFE0F) + chr(0x1F3FB) + "-" + chr(0x1F3FF) + "]*"
    + "(?:" + chr(0x200D) + _EMOJI_BASE + "[" + chr(0xFE0F) + chr(0x1F3FB) + "-" + chr(0x1F3FF) + "]*)*"
)
_SPECIAL_CHAR_RE = re.compile(
    _EMOJI_SEQ
    + "|[" + chr(0x2190) + "-" + chr(0x21FF) + chr(0x318D) + chr(0x10000) + "-" + chr(0x10FFFF)
    + r"①-⑳★☆●○◆◇▶▷■□※" + TILDE_CHARS + r"]"
)
# 줄 시작의 문단 구분 번호 (1., 2), 一. 등)
_PARA_NUMBER_RE = re.compile(
    r"^\s*(?:[0-9]{1,2}[.)]|[一二三四五六七八九十]+[.)])\s", re.MULTILINE
)
_LATIN_TOKEN_RE = re.compile(r"[A-Za-z]{2,}")
# 대문자로 시작하는 영단어 2개 이상 연속(외국인 성명·서명 가능): 'Ernest Hemingway', 'J. K. Rowling'
_PROPER_NAME_SEQ_RE = re.compile(
    r"(?<![A-Za-z])(?:[A-Z][a-z]+|[A-Z]\.)(?:[ \-](?:[A-Z][a-z]+|[A-Z]\.))+(?![A-Za-z])"
)
_BOOK_TITLE_SPAN_RE = re.compile(r"『[^』\n]*』|《[^》\n]*》|<[^>\n]*>|〈[^〉\n]*〉")

# 숫자~숫자 범위 (2026.3.~7. 처럼 앞 숫자 뒤에 마침표가 붙은 날짜 포함)
_TILDE_RANGE_RE = re.compile(r"(\d\.?)[ \t]*[" + TILDE_CHARS + r"][ \t]*(?=\d)")


def fix_tilde_ranges(text: str) -> str:
    """숫자~숫자 범위의 물결표를 붙임표(-)로 바꾼 문자열을 돌려준다.

    예: '3~4시간' → '3-4시간', '2026.3.~7.' → '2026.3.-7.'. 숫자 범위가 아닌 '~'는 그대로 둔다.
    """
    return _TILDE_RANGE_RE.sub(r"\1-", text or "")


def _context(text: str, i: int) -> str:
    """위치 i 주변 컨텍스트(앞뒤 15자)를 한 줄로 만들어 돌려준다."""
    return re.sub(r"\s+", " ", text[max(0, i - 15) : i + 16]).strip()


def _issue(
    rule_id: str,
    category: str,
    start: int,
    end: int,
    word: str,
    problem: str,
    suggestion: str = "",
) -> dict:
    return {
        "rule_id": rule_id,
        "category": category,
        "start": start,
        "end": end,
        "word": word,
        "problem": problem,
        "suggestion": suggestion,
    }


def _sample(words, limit: int = 5) -> str:
    uniq = list(dict.fromkeys(words))
    return ", ".join(f"「{w}」" for w in uniq[:limit])


# 각 점검 함수는 (이슈 목록, 경고 문자열 목록)을 돌려준다.
# 이슈는 위치(span)를 가진 구조화 결과(오류 리포트용), 경고 문자열은 기존 UI용이다.
_Group = tuple[list[dict], list[str]]


# ── 1) 개조식이 아닌 종결어미 ──
_BAD_ENDING_RE = re.compile(
    r"(?<![가-힣])[가-힣]+(?:했다|하였다|한다|이다|입니다|합니다|했습니다|하였습니다|있다|있었다|해요|했어요)(?=[.\s]|$)"
)


def _check_endings(text: str) -> _Group:
    issues = [
        _issue(
            "style_ending",
            "문체",
            m.start(),
            m.end(),
            m.group(),
            "개조식이 아닌 종결어미",
            "명사형 어미('~함', '~임')로 통일",
        )
        for m in _BAD_ENDING_RE.finditer(text)
    ]
    if not issues:
        return [], []
    return issues, [
        f"개조식이 아닌 종결어미 {len(issues)}회 발견 — 명사형 어미('~함', '~임')로 통일 권장: "
        + _sample(i["word"] for i in issues)
    ]


# ── 2) 같은 종결 어미의 과도한 반복 ──
def _check_repeated_endings(text: str) -> _Group:
    ends = list(re.finditer(r"([가-힣])(?=\.)", text))
    if len(ends) < 5:
        return [], []
    counter = Counter(m.group(1) for m in ends)
    top_char, top_count = counter.most_common(1)[0]
    if top_count / len(ends) <= 0.6:
        return [], []
    first = next(m for m in ends if m.group(1) == top_char)
    msg = (
        f"종결 어미 '~{top_char}.'이 {top_count}/{len(ends)}문장에서 반복됨 — "
        "'~보임', '~드러남', '~기름' 등으로 다양화 권장"
    )
    return [
        _issue(
            "style_repeat",
            "문체",
            first.start(),
            first.end(),
            top_char,
            f"종결 어미 '~{top_char}.' 반복({top_count}/{len(ends)}문장)",
            "'~보임', '~드러남', '~기름' 등으로 다양화",
        )
    ], [msg]


# ── 3) 상투적(클리셰) 표현 ──
def _check_cliches(text: str) -> _Group:
    issues = []
    found = []
    for c in CLICHE_EXPRESSIONS:
        hits = list(re.finditer(re.escape(c), text))
        if hits:
            found.append(c)
        for m in hits:
            issues.append(
                _issue(
                    "style_cliche",
                    "문체",
                    m.start(),
                    m.end(),
                    c,
                    "상투적 표현",
                    "구체적 행동·산출물 서술로 대체",
                )
            )
    if not found:
        return [], []
    return issues, [
        "상투적 표현 발견 — 구체적 행동·산출물 서술로 대체 권장: "
        + ", ".join(f"「{c}」" for c in found)
    ]


# ── 4) 따옴표/괄호 짝 ──
def _check_quote_bracket_balance_issues(text: str) -> _Group:
    """따옴표 개수(홀짝)와 괄호 짝(스택 기반)을 검사한다."""
    issues: list[dict] = []
    warnings: list[str] = []

    # 1) 따옴표: 개수가 홀수면 마지막 등장 위치를 짝이 어긋난 지점으로 지목한다.
    for ch, label in _QUOTE_LABELS.items():
        positions = [i for i, c in enumerate(text) if c == ch]
        if len(positions) % 2 == 1:
            last = positions[-1]
            warnings.append(
                f"따옴표 짝 불일치 의심 — {label}({ch})이(가) 홀수 개"
                f"({len(positions)}개) 발견됨. 마지막 위치 부근: "
                f"「{_context(text, last)}」"
            )
            issues.append(
                _issue(
                    "quote_balance",
                    "서식",
                    last,
                    last + 1,
                    ch,
                    f"{label} 짝 불일치 의심({len(positions)}개)",
                    "여는·닫는 따옴표 짝 맞추기",
                )
            )

    # 2) 괄호: 스택으로 미매칭 위치를 정확히 찾는다 (따옴표보다 신뢰도가 높다).
    stack: list[int] = []
    unmatched_close: list[int] = []
    for i, c in enumerate(text):
        if c == "(":
            stack.append(i)
        elif c == ")":
            if stack:
                stack.pop()
            else:
                unmatched_close.append(i)

    shown = 0
    for i in unmatched_close:
        if shown >= _MAX_BRACKET_WARNINGS:
            break
        warnings.append(
            "괄호 짝 불일치 — 닫는 괄호 ')'가 여는 괄호 없이 나타남: "
            f"「{_context(text, i)}」"
        )
        issues.append(
            _issue(
                "bracket_balance",
                "서식",
                i,
                i + 1,
                ")",
                "닫는 괄호 ')'가 여는 괄호 없이 나타남",
                "여는 괄호 추가 또는 닫는 괄호 삭제",
            )
        )
        shown += 1
    for i in stack:
        if shown >= _MAX_BRACKET_WARNINGS:
            break
        warnings.append(
            "괄호 짝 불일치 — 여는 괄호 '('가 닫히지 않음: " f"「{_context(text, i)}」"
        )
        issues.append(
            _issue(
                "bracket_balance",
                "서식",
                i,
                i + 1,
                "(",
                "여는 괄호 '('가 닫히지 않음",
                "닫는 괄호 추가 또는 여는 괄호 삭제",
            )
        )
        shown += 1

    return issues, warnings


def _check_quote_bracket_balance(text: str) -> list[str]:
    """(호환용) 따옴표/괄호 짝 경고 문자열 목록."""
    return _check_quote_bracket_balance_issues(text)[1]


# ── 5) 특수문자·문단구분기호 (물결표 포함) ──
def _check_special_characters_issues(text: str) -> _Group:
    issues: list[dict] = []
    found: list[str] = []
    has_tilde = False
    for m in _SPECIAL_CHAR_RE.finditer(text):
        ch = m.group()
        found.append(ch)
        if ch in TILDE_CHARS:
            has_tilde = True
            # 치환안: 앞뒤 낱말 단위로 잘라 숫자 범위면 붙임표로 바꾼 예를 보여 준다.
            ls = m.start()
            while ls > 0 and not text[ls - 1].isspace():
                ls -= 1
            le = m.end()
            while le < len(text) and not text[le].isspace():
                le += 1
            chunk = text[ls:le]
            fixed = fix_tilde_ranges(chunk)
            suggestion = (
                f"{chunk} → {fixed}"
                if fixed != chunk
                else "'~' 삭제 또는 붙임표 '-'·'에서 …까지'로 고쳐 쓰기"
            )
            issues.append(
                _issue(
                    "tilde",
                    "서식",
                    m.start(),
                    m.end(),
                    ch,
                    "물결표(~) 사용 — 특수기호 지양",
                    suggestion,
                )
            )
        else:
            issues.append(
                _issue(
                    "special_char",
                    "서식",
                    m.start(),
                    m.end(),
                    ch,
                    f"특수문자 「{ch}」 사용 지양",
                    "특수문자 삭제 후 문장으로 서술",
                )
            )
    for m in _PARA_NUMBER_RE.finditer(text):
        token = m.group().strip()
        s = m.start() + (len(m.group()) - len(m.group().lstrip()))
        found.append(token)
        issues.append(
            _issue(
                "special_char",
                "서식",
                s,
                s + len(token),
                token,
                f"문단구분기호(번호) 「{token}」 사용 지양",
                "번호 삭제 후 문장으로 이어 쓰기",
            )
        )
    if not found:
        return [], []
    msg = (
        f"특수문자·문단구분기호 {len(found)}회 발견 — 기재요령상 입력을 지양합니다: "
        + _sample(found)
    )
    if has_tilde:
        msg += f" / {TILDE_GUIDE}"
    return issues, [msg]


def _check_special_characters(text: str) -> list[str]:
    """(호환용) 특수문자·문단구분기호 경고 문자열 목록."""
    return _check_special_characters_issues(text)[1]


# ── 6) 한글 표기 원칙(영문 오남용) ──
def _check_english_usage_issues(text: str) -> _Group:
    issues: list[dict] = []
    flagged: dict[str, str] = {}
    # 예외(기재요령 p.28): 외국인 성명·도서명·저자명. 대문자로 시작하는 영단어가
    # 2개 이상 이어지면(예: 'Ernest Hemingway') 성명·서명일 수 있어 경고하지 않는다.
    # 도서명 표기(『』《》<>〈〉) 안의 영문도 제외한다.
    allowed_spans = [m.span() for m in _PROPER_NAME_SEQ_RE.finditer(text)]
    allowed_spans += [m.span() for m in _BOOK_TITLE_SPAN_RE.finditer(text)]
    for m in _LATIN_TOKEN_RE.finditer(text):
        token = m.group()
        key = token.upper()
        if key in _ALLOWED_ENGLISH_UPPER:
            continue
        if any(s <= m.start() and m.end() <= e for s, e in allowed_spans):
            continue
        flagged.setdefault(key, token)
        issues.append(
            _issue(
                "english",
                "문체",
                m.start(),
                m.end(),
                token,
                f"영문 표기 「{token}」 — 한글 표기 원칙",
                "한글 표기로 바꾸기(외국인 성명·도서명·일반화된 약어는 예외)",
            )
        )
    if not flagged:
        return [], []
    sample = ", ".join(f"「{t}」" for t in list(flagged.values())[:5])
    return issues, [
        "영문 표기 검토 필요 — 한글 표기가 원칙이며 부득이한 경우"
        "(외국인 성명/도서명·저자명/일반화된 명사 등)만 영문이 허용됨: " + sample
    ]


def _check_english_usage(text: str) -> list[str]:
    """(호환용) 영문 표기 경고 문자열 목록."""
    return _check_english_usage_issues(text)[1]


# ── 7) 허위·과장 표현 (참고용 권고, 위반 아님) ──
# 오탐을 줄이려 소수의 명백한 최상급·과장어만, 낱말 경계를 엄격히 둔다.
# '최고차항'(수학)·'최고 기온'·'완벽주의'·'천재지변'·'천재교육'은 잡지 않는다.
EXAGGERATION_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"(?<![가-힣])최고(?:의|로|인|임)(?![가-힣])", "최고"),
    (r"(?<![가-힣])완벽(?:하게|한|히|함|하다|하며|하여)", "완벽"),
    (r"(?<![가-힣])독보적", "독보적"),
    (r"(?<![가-힣])압도적", "압도적"),
    (r"(?<![가-힣])누구보다(?:도)?", "누구보다"),
    (r"(?<![가-힣])천재(?:적|성)", "천재"),
    (r"타의\s*추종을\s*불허", "타의 추종을 불허"),
)
_EXAGGERATION_RES = tuple((re.compile(p), label) for p, label in EXAGGERATION_PATTERNS)


def _check_exaggeration(text: str) -> _Group:
    issues = []
    for rx, _label in _EXAGGERATION_RES:
        for m in rx.finditer(text):
            issues.append(
                _issue(
                    "exaggeration",
                    "과장·허위",
                    m.start(),
                    m.end(),
                    m.group(),
                    "최상급·과장 표현 — 허위·과장 기재 금지",
                    "직접 관찰한 구체적 행동·근거로 바꿔 쓰기",
                )
            )
    if not issues:
        return [], []
    issues.sort(key=lambda i: i["start"])
    return issues, [
        "허위·과장 기재 금지: 직접 관찰 근거 확인 — 최상급·과장 표현이 있습니다"
        "(위반 아닌 참고): " + _sample(i["word"] for i in issues)
    ]


# ── 8) 서식 점검 ──
_MULTI_SPACE_RE = re.compile(r"(?<=\S)[ \t]{2,}(?=\S)")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"(?<=[가-힣A-Za-z0-9)\]'\"])[ \t]+(?=[.,!?](?![.\d]))")
# 한글 바로 뒤 마침표에 공백 없이 글자가 이어짐 (소수점·날짜·영문 약어는 앞이 숫자/영문이라 제외)
_NO_SPACE_AFTER_PERIOD_RE = re.compile(r"(?<=[가-힣])\.(?=[가-힣A-Za-z])")
# '..'(정확히 2개)와 ',,'(2개 이상). 3개 이상 마침표('...', '......')와 '…'는 줄임표로 허용.
_DOUBLE_PUNCT_RE = re.compile(r"(?<!\.)\.\.(?!\.)|,{2,}")
_SENTENCE_PERIOD_RE = re.compile(r"[가-힣]\.")


def _jong(ch: str) -> int:
    """한글 음절의 종성 인덱스(0=받침 없음). 한글 음절이 아니면 -1."""
    code = ord(ch) - 0xAC00
    return code % 28 if 0 <= code < 11172 else -1


_JONG_N, _JONG_L, _JONG_LM, _JONG_M = 4, 8, 10, 16


def _check_format(text: str) -> _Group:
    issues: list[dict] = []
    warnings: list[str] = []

    def add(rule_id, rx, problem, suggestion, label):
        hits = list(rx.finditer(text))
        for m in hits:
            issues.append(
                _issue(rule_id, "서식", m.start(), m.end(), m.group(), problem, suggestion)
            )
        if hits:
            # 공백 문제는 _context가 공백을 접어 버리므로 문제 위치를 '⎵'로 드러낸다.
            def show(m):
                if m.group().strip():
                    return _context(text, m.start())
                before = re.sub(r"\s+", " ", text[max(0, m.start() - 10) : m.start()])
                after = re.sub(r"\s+", " ", text[m.end() : m.end() + 10])
                return f"{before.lstrip()}{'⎵' * len(m.group())}{after.rstrip()}"

            ctx = _sample(show(m) for m in hits)
            warnings.append(f"서식 점검 — {label} {len(hits)}곳: {ctx}")

    add("format_spaces", _MULTI_SPACE_RE, "연속 공백", "공백 한 칸으로", "연속 공백(2칸 이상)")
    add(
        "format_space_before_punct",
        _SPACE_BEFORE_PUNCT_RE,
        "문장부호 앞 공백",
        "부호를 앞말에 붙여 쓰기",
        "문장부호 앞 공백",
    )
    add(
        "format_space_after_period",
        _NO_SPACE_AFTER_PERIOD_RE,
        "마침표 뒤 공백 누락",
        "마침표 뒤 한 칸 띄우기",
        "마침표 뒤 공백 누락",
    )
    add(
        "format_double_punct",
        _DOUBLE_PUNCT_RE,
        "중복 문장부호",
        "부호 하나만 남기기",
        "중복 문장부호",
    )

    # 문장 끝 마침표 누락: 줄 끝이 명사형 종결(받침 ㅁ·ㄻ — '~함', '~임', '~만듦')이나
    # '~다'인데 부호가 없을 때 본다. 마침표 의무 명문 규정은 없어 '추정' 권고로 둔다.
    # - 다른 문장이 마침표로 끝나는 글: 모든 줄 끝을 본다.
    # - 마침표를 전혀 쓰지 않은 글: 어절 3개 이상인 명사형 종결 문장만 본다
    #   (짧은 메모·단어 나열은 제외). 줄바꿈된 문장 중간('연계하여')은 종성이 달라 제외.
    has_period = bool(_SENTENCE_PERIOD_RE.search(text))
    hits = []
    if text.strip():
        pos = 0
        for line in text.split("\n"):
            stripped = line.rstrip()
            if stripped:
                last = stripped[-1]
                noun_end = _jong(last) in (_JONG_M, _JONG_LM)
                if not has_period and (not noun_end or len(stripped.split()) < 3):
                    pos += len(line) + 1
                    continue
                if noun_end or last == "다":
                    end = pos + len(stripped)
                    start = end - 1
                    issues.append(
                        _issue(
                            "format_missing_period",
                            "서식",
                            start,
                            end,
                            last,
                            "문장 끝 마침표 누락 — 추정(명문 규정 없음)",
                            f"「{last}」 뒤에 마침표(.) 추가",
                        )
                    )
                    hits.append(_context(text, start))
            pos += len(line) + 1
        if hits:
            warnings.append(
                f"서식 점검 — 문장 끝 마침표 누락 {len(hits)}곳(추정·명문 규정 없음, 권고): "
                + _sample(hits)
            )

    return issues, warnings


# ── 8-1) 띄어쓰기 로컬 규칙: 조사 띄어 씀, 열거 '등' 붙여 씀, '잘 안되-' ──
# 한글 맞춤법 제41항: 조사는 앞말에 붙여 씀. 홀로 낱말이 될 수 없는 조사만 '확실'로 본다.
# '이·가·과·도·만·은·의'처럼 관형사·명사(이 방법, 과, 도, 만 명, 은)와 겹치는 조사는
# 복수 접미사 '들' 뒤에서만 확실로 보고, 그 밖의 자리는 '확인 필요'로 넘긴다.
# '마저'는 부사('남은 일을 마저 함')와 겹쳐 뺀다.
_PARTICLE_SURE = r"(?:에서|에게|께서|으로|까지|부터|조차|을|를|는|에|로|와)"
_PARTICLE_AMBIG = r"(?:과|와|은|의|도|만|이|가)"
_PARTICLE_END = r"(?=[ \t]|[.,!?]|$)"
_PARTICLE_SURE_RE = re.compile(r"(?<![가-힣])([가-힣]+)([ \t]+)(" + _PARTICLE_SURE + r")" + _PARTICLE_END)
_PARTICLE_PLURAL_RE = re.compile(r"(?<![가-힣])([가-힣]+들)([ \t]+)(" + _PARTICLE_AMBIG + r")" + _PARTICLE_END)
_PARTICLE_AMBIG_RE = re.compile(r"(?<![가-힣])([가-힣]{2,})([ \t]+)((?:과|은|의))" + _PARTICLE_END)
# 관형형 어미(배운·된·할 …)·부사 뒤의 '이/과/은/의'는 조사가 아닐 가능성이 커 제외
_ADNOMINAL_LAST = frozenset("운된한할될던는은을인일른랜")
# 한글 맞춤법 제45항: 열거 '등'은 띄어 씀. '등'으로 끝나는 한 낱말은 제외.
_DEUNG_RE = re.compile(r"(?<![가-힣])([가-힣]{2,})등(?=[ \t,.]|$|의|을|를|이|은|에|과|와|으로|도|에서)")
_DEUNG_WORDS = (
    "동등 평등 불평등 균등 대등 차등 초등 중등 고등 열등 우등 상등 하등 일등 이등 삼등 꼴등 등등 갈등 "
    "가로등 신호등 전등 형광등 조명등 경고등 비상등 연등 석등 점등 소등 백열등 유도등 표시등 정지등 "
    "급등 폭등 반등 앙등 비등 발등 손등 콧등 칼등 산등 등등"
).split()
_AN_DOEDA_RE = re.compile(r"잘[ \t]?안되(?=[어었서고지는니며면])")


def _check_spacing(text: str) -> _Group:
    issues: list[dict] = []
    ambiguous = 0

    def add(m, fixed, problem, basis, judgment=""):
        nonlocal ambiguous
        issues.append(
            _issue("spacing", "맞춤법", m.start(), m.end(), m.group(), problem, fixed)
        )
        issues[-1]["basis"] = basis
        if judgment:
            issues[-1]["judgment"] = judgment
            ambiguous += 1

    taken: list[tuple[int, int]] = []
    for rx in (_PARTICLE_SURE_RE, _PARTICLE_PLURAL_RE):
        for m in rx.finditer(text):
            word, _sp, particle = m.groups()
            if any(m.start() < e and s < m.end() for s, e in taken):
                continue
            taken.append(m.span())
            add(m, word + particle, f"띄어쓰기: 조사 「{particle}」는 앞말에 붙여 씀",
                "한글 맞춤법 제41항(조사는 앞말에 붙여 씀)")
    for m in _PARTICLE_AMBIG_RE.finditer(text):
        word, _sp, particle = m.groups()
        if word[-1] in _ADNOMINAL_LAST or any(m.start() < e and s < m.end() for s, e in taken):
            continue
        taken.append(m.span())
        add(m, word + particle, f"띄어쓰기 확인: 「{particle}」가 조사라면 앞말에 붙여 씀",
            "한글 맞춤법 제41항(조사는 앞말에 붙여 씀)",
            judgment="조사인지 독립 낱말인지 문맥 확인 필요")
    for m in _DEUNG_RE.finditer(text):
        word = m.group(1)
        if any((word + "등").endswith(w) for w in _DEUNG_WORDS):
            continue
        add(m, f"{word} 등", "띄어쓰기: 열거의 「등」은 앞말과 띄어 씀",
            "한글 맞춤법 제45항(열거하는 말 '등'은 띄어 씀)")
    for m in _AN_DOEDA_RE.finditer(text):
        add(m, "잘 안 되", "띄어쓰기 확인: 부정의 뜻이면 「잘 안 되-」로 띄어 씀",
            "한글 맞춤법 제2항(단어별 띄어쓰기) — '안되다'(섭섭하다)와 구별",
            judgment="부정 부사 '안'인지 '안되다'(섭섭하다)인지 문맥 확인 필요")
    if not issues:
        return [], []
    issues.sort(key=lambda i: i["start"])
    sample = ", ".join(f"「{i['word']}」→「{i['suggestion']}」" for i in issues[:5])
    note = f" (그중 {ambiguous}건은 문맥 확인 필요)" if ambiguous else ""
    return issues, [f"띄어쓰기 점검(로컬 규칙) {len(issues)}건{note} — {sample}"]


# ── 9) 맞춤법 로컬 규칙 (정밀도 우선, 근거가 분명한 흔한 오류만) ──
# (정규식, 교정안, 근거). 근거 조항이 없는 표준어 문제는 표준국어대사전 표제어로 적는다.
SPELLING_RULES: tuple[tuple[str, str, str], ...] = (
    # 한글 맞춤법 제27항 [붙임 2]: 어원이 분명하지 않은 '며칠'은 소리대로 적음 ('몇일' 아님)
    (r"몇일", "며칠", "한글 맞춤법 제27항 [붙임 2]"),
    # 한글 맞춤법 제35항 [붙임 2]: '되어'가 줄면 '돼', '되었-'이 줄면 '됐-' ('됬'은 없는 표기)
    (r"됬", "됐", "한글 맞춤법 제35항 [붙임 2]"),
    # 같은 조항: 낱말 끝의 '되'는 '되어'의 준말 '돼'로 적음 ('안 되' → '안 돼')
    (r"안\s?되(?=$|[\s.,!?])", "안 돼/안돼", "한글 맞춤법 제35항 [붙임 2]"),
    # 표준국어대사전 '설레다': 명사형은 '설렘' ('설레이다·설레임'은 비표준)
    (r"설레임", "설렘", "표준국어대사전 '설레다'(명사형 '설렘')"),
    # 표준국어대사전 '금세': '금시에'의 준말. 명사 '금새(물건값)'는 조사가 붙으므로 제외
    (r"금새(?=$|[\s.,!?])", "금세", "표준국어대사전 '금세'('금시에'의 준말)"),
    # 표준국어대사전 '왠지': '왜인지'의 준말 ('웬지'는 없는 말)
    (r"웬지", "왠지", "표준국어대사전 '왠지'('왜인지'의 준말)"),
    # 표준국어대사전 '어떡하다': '어떻게 하다'의 준말 ('어떻해'는 없는 말)
    (r"어떻해", "어떻게/어떡해", "표준국어대사전 '어떡하다'('어떻게 하다'의 준말)"),
    # 한글 맞춤법 제2항: 문장의 각 단어는 띄어 씀 ('있다'는 독립된 용언).
    # 사전에 한 단어로 오른 '재미있다·맛있다·관계있다' 등은 목록에 넣지 않는다.
    (r"(심도|의미|가치|깊이|관심)있(?=[가-힣])", r"\1 있", "한글 맞춤법 제2항(단어별 띄어쓰기)"),
    # 한글 맞춤법 제42항: 의존 명사 '것'은 띄어 씀 + 제2항 '같다'는 독립된 단어
    (r"것같(?=다|은|음|아|았|습)", "것 같", "한글 맞춤법 제2항·제42항"),
)
_SPELLING_RES = tuple((re.compile(p), fix, basis) for p, fix, basis in SPELLING_RULES)

# '것'과 붙어 한 단어가 된 명사(날것·탈것·들것·별것·헌것·군것질)는 제외
_GEOT_COMPOUND_PREV = frozenset("날탈들별헌군")


def _check_spelling(text: str) -> _Group:
    """맞춤법 로컬 규칙 검사. 경고에는 교정안과 근거 조항을 함께 표기한다."""
    issues: list[dict] = []

    def add(start, end, wrong, fix, basis):
        issues.append(
            _issue(
                "spelling",
                "맞춤법",
                start,
                end,
                wrong,
                f"맞춤법: 「{wrong}」 → 「{fix}」 ({basis})",
                fix,
            )
        )
        issues[-1]["basis"] = basis

    for rx, fix, basis in _SPELLING_RES:
        for m in rx.finditer(text):
            add(m.start(), m.end(), m.group(), m.expand(fix), basis)

    # 한글 맞춤법 제11항 [붙임 1]: 모음이나 'ㄴ' 받침 뒤의 '렬·률'은 '열·율'로,
    # 그 밖의 받침 뒤에서는 '렬·률'로 적음 (백분율·실패율 / 합격률·성공률).
    # 사람 이름(김율 등) 오탐을 피하려고 앞에 한글이 2자 이상 있는 낱말만 본다.
    for m in re.finditer(r"(?<=[가-힣])([가-힣])(율|률)", text):
        prev, suffix = m.group(1), m.group(2)
        jong = _jong(prev)
        expected = "율" if jong in (0, _JONG_N) else "률"
        if suffix != expected:
            add(
                m.start(),
                m.end(),
                m.group(),
                prev + expected,
                "한글 맞춤법 제11항 [붙임 1]",
            )

    # 한글 맞춤법 제42항: 의존 명사 '수'는 띄어 씀 ('할수 있다' → '할 수 있다').
    # '-ㄹ수록'(어미)과 '수없이'(한 단어 부사)는 제외.
    for m in re.finditer(r"([가-힣])([ \t]?)수([ \t]?)(있|없(?!이)|밖에)", text):
        prev, sp1, sp2, tail = m.groups()
        if _jong(prev) != _JONG_L:
            continue
        if sp1 == "" or (sp2 == "" and tail != "밖에"):
            fixed = f"{prev} 수" + ("" if tail == "밖에" else " ") + tail
            add(m.start(), m.end(), m.group(), fixed, "한글 맞춤법 제42항(의존 명사)")

    # 한글 맞춤법 제42항: 관형형 뒤 의존 명사 '것'은 띄어 씀 ('궁금한것' → '궁금한 것').
    for m in re.finditer(r"([가-힣])것(?!질)", text):
        prev = m.group(1)
        if _jong(prev) in (_JONG_N, _JONG_L) and prev not in _GEOT_COMPOUND_PREV:
            add(m.start(), m.end(), m.group(), f"{prev} 것", "한글 맞춤법 제42항(의존 명사)")

    if not issues:
        return [], []
    issues.sort(key=lambda i: i["start"])
    sample = ", ".join(
        f"「{i['word']}」→「{i['suggestion']}」({i['basis']})" for i in issues[:5]
    )
    return issues, [f"맞춤법 점검(로컬 규칙) {len(issues)}건 — {sample}"]


def check_spelling(text: str) -> list[dict]:
    """맞춤법 로컬 규칙 이슈 목록 (테스트·리포트용)."""
    return _check_spelling(text)[0]


_STYLE_CHECKS = (
    _check_endings,
    _check_repeated_endings,
    _check_cliches,
    _check_quote_bracket_balance_issues,
    _check_special_characters_issues,
    _check_english_usage_issues,
    _check_exaggeration,
    _check_format,
    _check_spacing,
    _check_spelling,
)


def collect_style_issues(text: str) -> list[dict]:
    """문체·서식·맞춤법·과장 점검 결과를 위치(span)를 가진 구조화 이슈 목록으로 돌려준다.

    각 이슈: rule_id, category(문체/서식/맞춤법/과장·허위), start, end, word,
    problem, suggestion (맞춤법 이슈는 basis도 포함).
    """
    text = text or ""
    issues: list[dict] = []
    for check in _STYLE_CHECKS:
        issues.extend(check(text)[0])
    return issues


def style_check(text: str) -> list[str]:
    """문체·표기 점검 경고 목록을 반환한다 (collect_style_issues와 같은 점검의 문자열판).

    개조식 어미 위반, 어미 반복, 상투적 표현, 따옴표/괄호 짝, 특수문자(물결표 포함)·
    문단구분기호, 한글 표기 원칙(영문 오남용), 허위·과장 표현, 서식, 맞춤법 로컬 규칙.
    """
    text = text or ""
    warnings: list[str] = []
    for check in _STYLE_CHECKS:
        warnings.extend(check(text)[1])
    return warnings


# ──────────────────────────────────────────────
# 학생 간 유사도 검사 (동일·유사 문장 복붙 방지)
# ──────────────────────────────────────────────
def _normalize_for_similarity(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


# find_similar_pairs 3-gram 자카드 1차 거르개 문턱 (근거는 find_similar_pairs 주석 참고)
_SIM_JACCARD_CUT = 0.10


def _char_trigrams(text: str) -> set[str] | None:
    """글자 3-gram 집합. 짧은 텍스트(20자 미만)는 자카드가 불안정하므로 None(거르개 미적용)."""
    if len(text) < 20:
        return None
    return {text[i:i + 3] for i in range(len(text) - 2)}


_SENTENCE_SPLIT_RE = re.compile(r"[.!?\n]+")


def find_shared_sentences(
    items: list[tuple[str, str]], min_chars: int = 12, min_students: int = 2
) -> list[tuple[str, list[str]]]:
    """여러 학생에게 공통으로 나타나는 문장을 찾는다.

    (학생명, 텍스트) 목록에서 문장을 나누고, 같은 문장을 쓴 학생이
    min_students명 이상인 경우만 (문장, 학생명 목록)으로 돌려준다.
    """
    groups: dict[str, tuple[str, list[str]]] = {}
    for name, text in items:
        seen_here: set[str] = set()
        for raw in _SENTENCE_SPLIT_RE.split(text or ""):
            sentence = _normalize_for_similarity(raw)
            if len(sentence) < min_chars or sentence in seen_here:
                continue
            seen_here.add(sentence)
            # 표시용 대표 문장은 처음 등장한 원문(앞뒤 공백만 제거)을 쓴다.
            groups.setdefault(sentence, (raw.strip(), []))[1].append(name)
    shared = [
        (repr_text, names)
        for repr_text, names in groups.values()
        if len(names) >= min_students
    ]
    return sorted(shared, key=lambda p: (-len(p[1]), -len(p[0])))


def find_similar_pairs(
    items: list[tuple[str, str]], threshold: float = SIMILARITY_THRESHOLD
) -> list[tuple[str, str, float]]:
    """(이름, 텍스트) 목록에서 유사도가 임계값을 넘는 쌍을 찾는다."""
    found = []
    normalized = [(name, _normalize_for_similarity(t)) for name, t in items]
    # 1차 거르개: 글자 3-gram 자카드 유사도. 한글은 quick_ratio()가 거의 모든 쌍을 통과시켜
    # O(N²)×ratio() 비용이 그대로 드므로, 3-gram이 거의 겹치지 않는 쌍은 ratio() 전에 버린다.
    # 상한이 아닌 경험적 거르개라 보수적으로 둔다: 골든셋 기반 합성 배치에서 ratio ≥ 0.5인
    # 쌍의 자카드 최솟값이 0.22였으므로 그 절반 미만(_SIM_JACCARD_CUT=0.10)만 버리고,
    # 임계값이 0.5 미만이면(3-gram 없이도 ratio가 오를 수 있음) 거르개를 쓰지 않는다.
    use_gram = threshold >= 0.5
    grams = [_char_trigrams(t) for _, t in normalized] if use_gram else []
    # 비교 순서·인자 순서는 기존과 같다(a=i, b=j). seq2(b)의 색인을 j마다 한 번만 만들고,
    # ratio()의 상한인 real_quick_ratio()·quick_ratio()가 임계값 미만이면 비싼 ratio()를
    # 건너뛴다 — 상한이므로 결과는 기존과 동일하다.
    sm = difflib.SequenceMatcher(None)
    for j in range(1, len(normalized)):
        sm.set_seq2(normalized[j][1])
        for i in range(j):
            if use_gram:
                ga, gb = grams[i], grams[j]
                if ga is not None and gb is not None:
                    if len(ga & gb) < _SIM_JACCARD_CUT * len(ga | gb):
                        continue
            sm.set_seq1(normalized[i][1])
            if sm.real_quick_ratio() < threshold or sm.quick_ratio() < threshold:
                continue
            ratio = sm.ratio()
            if ratio >= threshold:
                found.append((i, j, ratio))
    # 기존 순서(유사도 내림차순, 같으면 (i, j) 사전순)를 그대로 재현한다.
    found.sort(key=lambda p: (-p[2], p[0], p[1]))
    return [(normalized[i][0], normalized[j][0], r) for i, j, r in found]
