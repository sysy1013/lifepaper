# -*- coding: utf-8 -*-
"""core/aitell: 교사용 'AI 티' 문체 점검 (결정적 규칙)."""
from core.aitell import AI_FINAL_CHECK_NOTICE, NATURAL_STYLE_RULES, STOCK_PHRASES, ai_tell_report

NATURAL = (
    "학급 회의에서 사물함 정리 규칙 초안을 맡음. 반 전체 의견을 설문으로 모은 뒤 세 가지 안으로 나눠 "
    "칠판에 적고 장단점을 비교하게 함. 청소 당번을 두고 의견이 갈리자 요일별 시범 운영을 제안했고, "
    "2주 뒤 결과를 다시 논의하도록 회의 일정을 직접 챙김. 발표를 망설이던 학기 초와 달리 2학기에는 진행을 자청함."
)

AI_LIKE = (
    "다양한 활동에 적극적으로 참여함. 이를 통해 공동체 역량을 기름. "
    "또한 리더십을 함양하는 모습을 보임. 다양한 의견을 적극적으로 수렴하는 모습을 보임. "
    "또한 배려심을 기르는 모습을 보임. 앞으로의 성장이 기대됨."
)


def _kinds(report):
    return {f["kind"] for f in report["findings"]}


def test_report_shape_and_notice():
    r = ai_tell_report(NATURAL)
    assert set(r) == {"score", "level", "findings", "hints", "stats", "notice"}
    assert r["notice"] == AI_FINAL_CHECK_NOTICE
    assert "p.19" in r["notice"] and "판별" in r["notice"]
    assert r["stats"]["sentences"] == 4


def test_natural_text_scores_low():
    r = ai_tell_report(NATURAL)
    assert r["level"] == "낮음"
    assert r["score"] < 20


def test_ai_like_text_scores_high_with_concrete_hints():
    r = ai_tell_report(AI_LIKE)
    assert r["level"] == "높음"
    assert {"stock_phrase", "repeated_ending", "platitude_closing"} <= _kinds(r)
    assert any("이를 통해" in h for h in r["hints"])
    assert any(h.startswith("같은 어미") and "「~보임」" in h for h in r["hints"])


def test_repeated_ending_hint_format():
    text = "자료를 정리함. 발표를 준비함. 질문에 답함. 결과를 비교함. 오류를 찾아냄."
    r = ai_tell_report(text)
    hints = [h for h in r["hints"] if h.startswith("같은 어미")]
    assert hints and hints[0].startswith("같은 어미 4회 반복:")


def test_stock_phrase_threshold_allows_single_use_of_soft_words():
    # '다양한'은 1회 허용, 2회부터 지적
    assert "stock_phrase" not in _kinds(ai_tell_report("다양한 자료를 모아 표로 정리함."))
    r = ai_tell_report("다양한 자료를 모음. 다양한 방법을 시도해 봄.")
    assert any(f["kind"] == "stock_phrase" and "다양한" in f["title"] for f in r["findings"])


def test_scaffold_numbering_detected():
    r = ai_tell_report("첫째, 자료를 모음. 둘째, 표로 정리함. 셋째, 발표함.")
    assert any("첫째" in f["title"] for f in r["findings"])


def test_uniform_sentence_length_detected():
    text = "가나다라마바사아자함. 가나다라마바사아자함. 가나다라마바사아자임. 가나다라마바사아자봄."
    assert "uniform_length" in _kinds(ai_tell_report(text))


def test_repeated_ngram_detected():
    text = "실험 결과를 정리하여 발표함. 이후 실험 결과를 정리하여 보고함. 마지막에 그래프를 그림."
    r = ai_tell_report(text)
    assert any(f["kind"] == "repeated_ngram" and "실험 결과를 정리하여" in f["detail"] for f in r["findings"])


def test_repeated_opening_detected():
    text = "학급에서 회의를 이끎. 학급에서 규칙을 만듦. 학급에서 청소를 맡음."
    assert "repeated_opening" in _kinds(ai_tell_report(text))


def test_platitude_closing_only_checks_last_sentence():
    assert "platitude_closing" not in _kinds(ai_tell_report("앞으로의 계획을 세움. 계획표를 매주 고쳐 씀."))
    assert "platitude_closing" in _kinds(ai_tell_report("계획표를 매주 고쳐 씀. 앞으로의 발전이 기대됨."))


def test_dash_detected():
    assert "dash" in _kinds(ai_tell_report("자료를 모음" + chr(0x2014) + "그리고 정리함."))


def test_deterministic_and_empty():
    assert ai_tell_report(AI_LIKE) == ai_tell_report(AI_LIKE)
    r = ai_tell_report("")
    assert r["score"] == 0 and r["findings"] == [] and r["level"] == "낮음"
    assert ai_tell_report(None)["score"] == 0


def test_score_capped_at_100():
    assert ai_tell_report(AI_LIKE * 5)["score"] <= 100


def test_decimal_and_dates_do_not_split_sentences():
    r = ai_tell_report("농도 3.5배 차이를 확인함. 2026.03.04.-2026.07.08. 기간에 활동함.")
    assert r["stats"]["sentences"] == 2


def test_natural_style_rules_mentions_stock_phrases_and_limits():
    assert "이를 통해" in NATURAL_STYLE_RULES
    assert "첫째" in NATURAL_STYLE_RULES
    assert "입력 자료에 있는 것만" in NATURAL_STYLE_RULES
    assert len(STOCK_PHRASES) >= 15


def test_filler_adverbs_are_flagged_but_plain_words_are_not():
    from core.aitell import ai_tell_report

    bad = "표로 일목요연하게 정리함. 자료를 체계적으로 점검함."
    titles = " ".join(f["title"] for f in ai_tell_report(bad)["findings"])
    assert "일목요연" in titles and "체계적" in titles

    ok = "표로 직무별 요건을 정리함. 비교 기준을 세워 점검함."
    titles_ok = " ".join(f["title"] for f in ai_tell_report(ok)["findings"])
    assert "일목요연" not in titles_ok and "체계적" not in titles_ok
