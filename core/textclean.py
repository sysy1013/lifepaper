# -*- coding: utf-8 -*-
"""AI 출력 텍스트 정리 (순수 로직, API 불필요).

두 단계로 나눈다.
- strip_invisible(s): 눈에 보이지 않는 서식·제어 유니코드(제로폭 문자, 양방향 제어, 태그 문자,
  이형 선택자 등)를 지운다. 텍스트 워터마크·복사 잡음의 운반 수단이 될 수 있는 문자들이다.
  보이는 글자는 하나도 바꾸지 않으므로 JSON 응답·이미지 전사처럼 원문 대조가 필요한
  경로에도 안전하다 → core/gemini._gemini_text가 모든 응답에 적용한다.
- clean_ai_text(s): strip_invisible + 특수 공백 정규화 + NFC + 마크다운 흔적 제거 +
  둥근 따옴표 직선화 + 연속 공백 정리. 생기부 본문(초안·수정본·분량 조절 결과)에만 쓴다.

정직한 범위: 이 정리는 '보이지 않는 문자·서식 잔재'를 없앨 뿐이며, 통계적 워터마크나
AI 판별기를 무력화한다고 보장하지 않는다. 2026 기재요령 p.19: 생성형 AI로 윤문한 내용은
최종 입력 전 교사가 허위·과장 여부와 유의사항 준수를 직접 확인해야 한다.
"""

import re
import unicodedata

# ── 1) 지울 문자: 보이지 않는 서식(Cf)·제어 문자 ──
_INVISIBLE_RANGES: tuple[tuple[int, int], ...] = (
    (0x00AD, 0x00AD),  # SOFT HYPHEN
    (0x034F, 0x034F),  # COMBINING GRAPHEME JOINER
    (0x061C, 0x061C),  # ARABIC LETTER MARK
    (0x180E, 0x180E),  # MONGOLIAN VOWEL SEPARATOR
    (0x200B, 0x200F),  # ZWSP, ZWNJ, ZWJ, LRM, RLM
    (0x202A, 0x202E),  # 양방향 임베딩·오버라이드
    (0x2060, 0x2064),  # WORD JOINER, 보이지 않는 수학 연산자
    (0x2066, 0x2069),  # 양방향 격리
    (0x206A, 0x206F),  # 폐기된 서식 문자
    (0x3164, 0x3164),  # HANGUL FILLER (보이지 않는 한글 채움 문자)
    (0xFE00, 0xFE0F),  # 이형 선택자 VS1-16
    (0xFEFF, 0xFEFF),  # BOM / ZWNBSP
    (0xFFA0, 0xFFA0),  # HALFWIDTH HANGUL FILLER
    (0xFFF0, 0xFFFC),  # Specials 블록(대체 문자 U+FFFD는 데이터 손실 표시라 남김)
    (0xE0000, 0xE007F),  # 태그 문자
    (0xE0100, 0xE01EF),  # 이형 선택자 보충 VS17-256
)

def _char_class(ranges) -> str:
    """코드포인트 범위 목록 → 정규식 문자 클래스 (소스에 특수 문자를 직접 쓰지 않으려고 숫자로 만든다)."""
    return (
        "["
        + "".join(
            f"\\U{a:08X}" if a == b else f"\\U{a:08X}-\\U{b:08X}" for a, b in ranges
        )
        + "]"
    )


_INVISIBLE_RE = re.compile(_char_class(_INVISIBLE_RANGES))
# C0/C1 제어 문자 중 \t \n \r 이외
_CONTROL_RE = re.compile(r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F-\x9F]")

# ── 2) 보통 공백으로 바꿀 특수 공백 ──
# NBSP(00A0), OGHAM(1680), EN QUAD-HAIR SPACE(2000-200A), NNBSP(202F), MMSP(205F), 전각 공백(3000)
_SPECIAL_SPACES = (
    (0x00A0, 0x00A0),
    (0x1680, 0x1680),
    (0x2000, 0x200A),
    (0x202F, 0x202F),
    (0x205F, 0x205F),
    (0x3000, 0x3000),
)
_SPECIAL_SPACE_RE = re.compile(_char_class(_SPECIAL_SPACES))
# NEL(0085), LINE SEPARATOR(2028), PARAGRAPH SEPARATOR(2029) -> 줄바꿈
_LINE_SEP_RE = re.compile(_char_class(((0x0085, 0x0085), (0x2028, 0x2029))))

# ── 3) 마크다운 흔적 ──
_FENCE_LINE_RE = re.compile(r"^[ \t]*```[^\n]*$\n?", re.MULTILINE)
_HEADING_RE = re.compile(r"^[ \t]*#{1,6}[ \t]+", re.MULTILINE)
# 번호 목록 '1. ' — 단, 날짜 표기('3. 15. 과학의 날')의 월 숫자는 지우지 않는다.
_BULLET_RE = re.compile(
    r"^[ \t]*(?:[-*+•▪◦]|\d{1,2}[.)](?![ \t]*\d{1,2}\.(?:[ \t]|$)))[ \t]+", re.MULTILINE
)
# 굵게 표시. 'a**2'(거듭제곱)·'__init__'(식별자)처럼 영숫자에 붙은 기호는 서식이 아니다.
_ID = r"A-Za-z0-9_"
_BOLD_RE = re.compile(
    rf"(?<![{_ID}*])\*\*(?=\S)(.+?)(?<=\S)\*\*(?![{_ID}*])"
    rf"|(?<![{_ID}])__(?![{_ID}]+__)(?=\S)(.+?)(?<=\S)__(?![{_ID}])",
    re.DOTALL,
)
_STRAY_MARK_RE = re.compile(rf"(?<![{_ID}])(?:\*\*|__)(?![{_ID}])|`")
_HR_RE = re.compile(r"^[ \t]*(?:-{3,}|\*{3,}|_{3,})[ \t]*$\n?", re.MULTILINE)

# ── 4) 따옴표 ──
# 201C-201F 큰따옴표류 → ", 2018-201B 작은따옴표류 → '
_QUOTE_MAP = {cp: '"' for cp in range(0x201C, 0x2020)} | {
    cp: "'" for cp in range(0x2018, 0x201C)
}

_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")
_TRAILING_SPACE_RE = re.compile(r"[ \t]+$", re.MULTILINE)
_LEADING_SPACE_RE = re.compile(r"^[ \t]+", re.MULTILINE)
_MANY_NEWLINES_RE = re.compile(r"\n{3,}")


def find_invisible(s: str) -> list[tuple[int, str]]:
    """보이지 않는 서식·제어 문자의 (위치, 'U+XXXX 이름') 목록 (교사 안내·테스트용)."""
    out = []
    for m in _INVISIBLE_RE.finditer(s or ""):
        ch = m.group()
        out.append((m.start(), f"U+{ord(ch):04X} {unicodedata.name(ch, 'UNKNOWN')}"))
    for m in _CONTROL_RE.finditer(s or ""):
        out.append((m.start(), f"U+{ord(m.group()):04X} CONTROL"))
    return sorted(out)


# 이모지 ZWJ 묶음('가족' 이모지 등)·이형 선택자가 붙은 이모지·키캡: 안의 ZWJ(U+200D)·VS16(U+FE0F)만
# 지우면 이모지가 여러 개로 쪼개져 보이므로 묶음째 그대로 둔다(생기부 본문의 이모지 자체는
# core.rules 특수문자 점검이 지적한다).
_EMOJI_BASE = _char_class(((0x2600, 0x27BF), (0x2B00, 0x2BFF), (0x1F000, 0x1FAFF)))
_EMOJI_MOD = _char_class(((0xFE0F, 0xFE0F), (0x1F3FB, 0x1F3FF)))
_ZWJ = _char_class(((0x200D, 0x200D),))
_EMOJI_PROTECT_RE = re.compile(
    rf"{_EMOJI_BASE}{_EMOJI_MOD}*(?:{_ZWJ}{_EMOJI_BASE}{_EMOJI_MOD}*)+"
    rf"|{_EMOJI_BASE}{_char_class(((0xFE0F, 0xFE0F),))}"
    rf"|[0-9#*]{_char_class(((0xFE0F, 0xFE0F),))}?{_char_class(((0x20E3, 0x20E3),))}"
)
_ZWJ_OR_VS16 = (chr(0x200D), chr(0xFE0F))


def _strip_plain(s: str) -> str:
    return _CONTROL_RE.sub("", _INVISIBLE_RE.sub("", s))


def strip_invisible(s: str) -> str:
    """보이지 않는 서식·제어 문자만 지운다 (보이는 글자는 그대로, 이모지 ZWJ 묶음은 통째로 유지)."""
    if not s:
        return s or ""
    if not any(c in s for c in _ZWJ_OR_VS16):
        return _strip_plain(s)
    out, last = [], 0
    for m in _EMOJI_PROTECT_RE.finditer(s):
        out.append(_strip_plain(s[last : m.start()]))
        out.append(m.group())
        last = m.end()
    out.append(_strip_plain(s[last:]))
    return "".join(out)


def normalize_spaces(s: str) -> str:
    """NBSP·전각 공백 등 특수 공백 → 보통 공백, 줄/문단 구분자 → 줄바꿈, CRLF → LF."""
    s = (s or "").replace("\r\n", "\n").replace("\r", "\n")
    s = _LINE_SEP_RE.sub("\n", s)
    return _SPECIAL_SPACE_RE.sub(" ", s)


def normalize_input(s: str | None) -> str:
    """사용자 입력(붙여넣기·업로드) 정규화: 조합형(NFD, 맥) 한글 → 완성형(NFC), CRLF/CR → LF.

    NFD 한글은 '김'이 자모 3글자로 쪼개져 마스킹·규칙 검출이 실패하고 글자 수·바이트가
    2~3배로 과대 계산된다. 보이는 글자는 바뀌지 않는다.
    """
    if not s:
        return ""
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return unicodedata.normalize("NFC", s)


def strip_markdown(s: str) -> str:
    """코드 펜스·제목 기호·글머리표·번호·굵게 표시 등 마크다운 흔적을 지운다.

    근거: 2026 기재요령 서술형 입력 유의사항 — 특수문자·문단구분 기호(번호) 지양, 명사형 종결.
    """
    s = _FENCE_LINE_RE.sub("", s or "")
    s = _HR_RE.sub("", s)
    s = _HEADING_RE.sub("", s)
    s = _BULLET_RE.sub("", s)
    s = _BOLD_RE.sub(lambda m: m.group(1) if m.group(1) is not None else m.group(2), s)
    return _STRAY_MARK_RE.sub("", s)


def straighten_quotes(s: str) -> str:
    """둥근 따옴표를 곧은 따옴표로 바꾼다.

    inferred: 기재요령에 따옴표 모양 의무 규정은 없다. 둥근 따옴표는 NEIS에서 3Byte라
    곧은 따옴표(1Byte)가 분량에 유리하고, core.rules 따옴표 짝 점검이 곧은 따옴표 기준이라 통일한다.
    """
    return (s or "").translate(_QUOTE_MAP)


def collapse_spaces(s: str) -> str:
    """연속 공백 한 칸으로, 줄 앞뒤 공백 제거, 빈 줄 3개 이상 → 1개(문단 구분 유지)."""
    s = _MULTI_SPACE_RE.sub(" ", s or "")
    s = _TRAILING_SPACE_RE.sub("", s)
    s = _LEADING_SPACE_RE.sub("", s)
    return _MANY_NEWLINES_RE.sub("\n\n", s).strip()


def clean_ai_text(s: str, *, straighten: bool = True, markdown: bool = True) -> str:
    """생기부 본문용 AI 출력 정리 (보이지 않는 문자·특수 공백·마크다운·따옴표·연속 공백)."""
    if not s:
        return s or ""
    s = strip_invisible(s)
    s = normalize_spaces(s)
    s = unicodedata.normalize("NFC", s)
    s = strip_invisible(s)  # NFC 이후에도 남을 수 있는 서식 문자 재확인
    if markdown:
        s = strip_markdown(s)
    if straighten:
        s = straighten_quotes(s)
    return collapse_spaces(s)
