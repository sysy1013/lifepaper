# -*- coding: utf-8 -*-
"""core/textclean: 보이지 않는 유니코드·특수 공백·마크다운 정리 + Gemini 출력 경로 적용.

보이지 않는 문자는 소스에 직접 쓰지 않고 chr()로 만든다(편집 도구가 지울 수 있어서).
"""
import unicodedata

import pytest

from core import gemini
from core.textclean import (
    clean_ai_text,
    collapse_spaces,
    find_invisible,
    normalize_spaces,
    strip_invisible,
    strip_markdown,
    straighten_quotes,
)

INVISIBLE_CODEPOINTS = [
    0x200B, 0x200C, 0x200D, 0x200E, 0x200F,  # 제로폭·방향 표시
    0x202A, 0x202B, 0x202C, 0x202D, 0x202E,  # 양방향 임베딩·오버라이드
    0x2060, 0x2061, 0x2064,  # WORD JOINER 등
    0x2066, 0x2067, 0x2068, 0x2069,  # 양방향 격리
    0xFEFF,  # BOM
    0x00AD,  # SOFT HYPHEN
    0xFE00, 0xFE0F,  # 이형 선택자
    0xE0001, 0xE0041, 0xE007F,  # 태그 문자
    0xE0100,  # 이형 선택자 보충
    0xFFF9, 0xFFFC,  # Specials
    0x3164,  # HANGUL FILLER
]
SPECIAL_SPACES = [0x00A0, 0x2000, 0x2005, 0x200A, 0x202F, 0x205F, 0x3000]


@pytest.mark.parametrize("cp", INVISIBLE_CODEPOINTS)
def test_strip_invisible_removes_each_codepoint(cp):
    s = "탐구" + chr(cp) + "활동함."
    assert strip_invisible(s) == "탐구활동함."
    assert clean_ai_text(s) == "탐구활동함."


def test_strip_invisible_keeps_visible_text_exactly():
    s = "“인용”과 ‘강조’, 3~4시간, 《비공개1》, 탐구함.\n둘째 문단"
    assert strip_invisible(s) == s


def test_strip_invisible_removes_control_chars_but_keeps_newline_tab():
    s = "가" + chr(0x07) + "나\t다\n라" + chr(0x1B)
    assert strip_invisible(s) == "가나\t다\n라"


def test_replacement_char_is_kept():
    assert strip_invisible("가" + chr(0xFFFD)) == "가" + chr(0xFFFD)


@pytest.mark.parametrize("cp", SPECIAL_SPACES)
def test_special_spaces_become_normal_space(cp):
    assert clean_ai_text("자료를" + chr(cp) + "정리함.") == "자료를 정리함."


def test_line_separators_become_newline():
    s = "첫 문장임." + chr(0x2028) + "둘째 문장임." + chr(0x2029) + "셋째임."
    assert normalize_spaces(s) == "첫 문장임.\n둘째 문장임.\n셋째임."


def test_nfc_normalization_composes_decomposed_hangul():
    decomposed = unicodedata.normalize("NFD", "탐구함.")
    assert decomposed != "탐구함."
    assert clean_ai_text(decomposed) == "탐구함."


def test_strip_markdown_removes_bold_headings_bullets_numbers_fences():
    s = "```\n## 제목\n**굵은** 서술함.\n- 글머리 항목임.\n* 별표 항목임.\n1. 번호 항목임.\n```"
    out = clean_ai_text(s)
    assert "**" not in out and "#" not in out and "```" not in out
    assert out.splitlines() == ["제목", "굵은 서술함.", "글머리 항목임.", "별표 항목임.", "번호 항목임."]


def test_strip_markdown_keeps_dates_and_hyphen_ranges():
    s = "2026.03.04.-2026.07.08. 기간 활동함. 3-4시간 참여함."
    assert strip_markdown(s) == s


def test_straighten_quotes():
    s = chr(0x201C) + "왜" + chr(0x201D) + " " + chr(0x2018) + "어떻게" + chr(0x2019)
    assert straighten_quotes(s) == "\"왜\" '어떻게'"


def test_clean_ai_text_can_keep_quotes_and_markdown():
    s = chr(0x201C) + "인용" + chr(0x201D) + " **강조**"
    assert clean_ai_text(s, straighten=False, markdown=False) == s


def test_collapse_spaces_keeps_one_blank_line_between_paragraphs():
    s = "  첫 문단임.   끝.  \n\n\n\n  둘째 문단임.  "
    assert collapse_spaces(s) == "첫 문단임. 끝.\n\n둘째 문단임."


def test_find_invisible_reports_positions_and_names():
    s = "가" + chr(0x200B) + "나" + chr(0xE0041)
    found = find_invisible(s)
    assert [p for p, _ in found] == [1, 3]
    assert "ZERO WIDTH SPACE" in found[0][1]


def test_clean_empty_inputs():
    assert clean_ai_text("") == ""
    assert clean_ai_text(None) == ""
    assert strip_invisible(None) == ""


# ── Gemini 출력 경로 적용 ──
class _Resp:
    def __init__(self, text):
        self.text = text


class _StubModel:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.prompts = []

    def generate_content(self, prompt, model_name=None):
        self.prompts.append(prompt)
        return _Resp(self.outputs.pop(0))


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr("core.gemini.time.sleep", lambda *a, **k: None)


ZW = chr(0x200B)
TAG = chr(0xE0041)


def test_gemini_text_strips_invisible_on_every_response():
    model = _StubModel([ZW + "정상" + TAG + " 응답" + chr(0xFEFF)])
    assert gemini._gemini_text(model, "p") == "정상 응답"


def test_gemini_text_invisible_only_response_counts_as_empty_and_retries():
    model = _StubModel([ZW + chr(0xFEFF), "두 번째 응답"])
    assert gemini._gemini_text(model, "p") == "두 번째 응답"


def test_gemini_json_keeps_visible_quotes_for_exact_matching():
    word = chr(0x201C) + "의사인 아버지" + chr(0x201D)
    import json

    model = _StubModel([ZW + json.dumps([{"word": word}], ensure_ascii=False)])
    assert gemini._gemini_json(model, "p")[0]["word"] == word


def test_generate_draft_output_is_cleaned(monkeypatch):
    model = _StubModel(["**탐구**" + ZW + " 과정을" + chr(0xA0) + chr(0xA0) + "정리함."])
    monkeypatch.setattr("core.gemini._make_model", lambda *a, **k: model)
    out = gemini.generate_draft_with_gemini("과학", "", "실험", "", 500, "fake-key")
    assert out == "탐구 과정을 정리함."


def test_refine_and_adjust_outputs_are_cleaned(monkeypatch):
    model = _StubModel(["- 수정" + TAG + "함.", "## 조절" + ZW + "함."])
    monkeypatch.setattr("core.gemini._make_model", lambda *a, **k: model)
    assert gemini.refine_draft_with_gemini("초안", "줄여", 10, "fake-key") == "수정함."
    assert gemini.adjust_length_with_gemini("원문입니다", 4, "fake-key") == "조절함."


def test_rewrite_output_is_cleaned(monkeypatch):
    model = _StubModel([chr(0xFEFF) + "**수정본**" + ZW + "임."])
    monkeypatch.setattr("core.gemini._make_model", lambda *a, **k: model)
    out = gemini.rewrite_with_gemini("원문", [], "", "fake-key")
    assert out == "수정본임."
