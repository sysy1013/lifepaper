# -*- coding: utf-8 -*-
"""validate_polish·fact_token_problems 보강, AI 티 상투 표현, 분량 조절·정리·활동 보조 함수 (API 불필요)."""
import pytest

from core.activities import adjust_input_bounds
from core.aitell import ai_tell_report
from core.endings import fact_token_problems, needs_polish, validate_polish
from core.length import UNIT_CHARS, adjust_to_target, trim_to_limit
from core.textclean import clean_ai_text, strip_invisible


def test_violation_word_swap_fails():
    b = "서울대 교수의 강연을 듣고 실험을 3번 반복함. 결과를 표로 정리함. 오차 원인을 분석함. 보고서를 작성함."
    a = "연세대 교수의 강연을 듣고 실험을 3번 반복함. 결과를 표로 정리했고 오차 원인을 분석함. 보고서로 마무리함."
    v = validate_polish(b, a)
    assert not v["ok"] and any("연세대" in r for r in v["reasons"])


def test_number_boundary():
    probs = fact_token_problems("실험을 3회 반복함.", "실험을 30회 반복함.")
    assert any("빠짐" in p for p in probs) and any("30" in p for p in probs)
    assert fact_token_problems("3.5 값을 구함.", "값 3.5를 구함.") == []


def test_hangul_numerals_and_new_claims():
    assert fact_token_problems("실험을 반복함.", "실험을 열 차례 반복함.")
    assert any("열차례" in p for p in fact_token_problems("열 차례 측정함.", "여러 번 측정함."))
    # 빠진 개수 틀('세 가지')은 문체 정리로 허용
    assert fact_token_problems("세 가지 방법을 비교함.", "방법들을 비교함.") == []
    probs = fact_token_problems("발표를 마침.", "발표를 마치고 학회에서 칭찬받음.")
    assert any("학회" in p for p in probs)


AI_PARA = (
    "기후 변화 단원에서 탄소 배출 문제에 관심을 갖게 되는 계기가 됨. 단순히 교과서 내용을 암기하는 것에 그치지 않고 "
    "관련 자료를 찾아 분석하며 환경 보호의 중요성을 깨달음. 발표 과정에서 데이터 해석에 대한 통찰력을 보여줌. "
    "이 과정에서 탐구 역량과 문제 해결 능력이 향상되었음을 엿볼 수 있음."
)


def test_typical_ai_paragraph_needs_polish():
    rep = ai_tell_report(AI_PARA)
    labels = " ".join(f["title"] for f in rep["findings"])
    for key in ("계기가", "그치지", "중요성", "통찰", "엿볼", "역량", "보여줌"):
        assert key in labels
    assert rep["score"] >= 30 and needs_polish(AI_PARA)


def test_empty_original_no_ai_call():
    calls = []

    def fn(t, n):
        calls.append(n)
        return "지어낸 내용."

    res = adjust_to_target("   ", 300, UNIT_CHARS, fn)
    assert calls == [] and res["ok"] is False and res["text"].strip() == ""


def test_ellipsis_no_double_punct():
    text = "실험 결과를 비교하고 원인을 탐구함… 이후 보고서를 정리함."
    out, _how = trim_to_limit(text, 20, UNIT_CHARS)
    assert not out.endswith("….") and len(out) <= 20
    out2, _ = trim_to_limit("가나다 라마바사 아자차카 탐구함… 더하기", 16, UNIT_CHARS)
    assert "…." not in out2


def test_textclean_keeps_dates_and_code_marks():
    assert clean_ai_text("3. 15. 과학의 날 행사를 기획함.").startswith("3. 15.")
    assert clean_ai_text("1. 실험을 설계함.") == "실험을 설계함."
    assert "a**2" in clean_ai_text("면적은 a**2로 구함.")
    assert "__init__" in clean_ai_text("__init__ 메서드를 작성함.")
    assert clean_ai_text("**탐구**를 함.") == "탐구를 함."


def test_zwj_emoji_kept_whole():
    fam = chr(0x1F468) + chr(0x200D) + chr(0x1F469) + chr(0x200D) + chr(0x1F467)
    assert strip_invisible("가" + fam + "나" + chr(0x200B)) == "가" + fam + "나"
    assert strip_invisible("가" + chr(0x200D) + "나") == "가나"


@pytest.mark.parametrize(
    "base, by_bytes, exp",
    [
        (30, False, {"min_value": 30, "max_value": 3000, "default": 30}),
        (500, False, {"min_value": 100, "max_value": 3000, "default": 500}),
        (30, True, {"min_value": 90, "max_value": 9000, "default": 90}),
        (0, False, {"min_value": 100, "max_value": 3000, "default": 250}),
    ],
)
def test_adjust_input_bounds(base, by_bytes, exp):
    assert adjust_input_bounds(base, 250, by_bytes) == exp
