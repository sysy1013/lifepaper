"""반복 명사구 lint (한 문장 안·이웃 문장 간 같은 명사구 되풀이) 테스트."""

import pytest

from core.aitell import HUMANIZE_RULES, ai_tell_report, repeated_noun_phrases
from core import gemini


def _np(rep):
    return [f for f in rep["findings"] if f["kind"] == "repeated_np"]


def test_live_example_detected():
    text = "수업 중 오차 원인을 스스로 되짚어 보며 오차 원인을 분석함."
    assert repeated_noun_phrases(text) == ["오차 원인"]
    found = _np(ai_tell_report(text))
    assert len(found) == 1
    assert found[0]["examples"] == ["오차 원인"]
    assert 0 < found[0]["weight"] <= 8
    assert "합치기" in found[0]["hint"]


def test_adjacent_sentence_two_word_phrase_detected():
    text = "실험 결과를 표로 정리함. 실험 결과를 바탕으로 가설을 고침."
    assert repeated_noun_phrases(text) == ["실험 결과"]


@pytest.mark.parametrize(
    "text",
    [
        "진자의 주기를 측정하고 결과를 그래프로 정리함. 측정값의 오차를 줄이려 실을 바꿔 다시 실험함.",
        "탄소 중립에 관심을 갖고 탄소 배출량을 조사함.",
        "자료를 찾아 읽고 자료의 출처를 확인함.",  # 조사·앞말 모두 다르면 넘김
        "빛의 굴절을 관찰하고 빛의 세기를 바꿔 다시 잼.",  # 한 글자 명사는 보지 않음
        "수학 시간에 수학 개념을 정리함.",  # 교과명 허용
        "모둠원과 역할을 나누고 모둠원의 의견을 모아 발표함.",  # 수업 맥락 기본어 허용
        "분석하는 방법을 익히고 다시 분석하는 과정을 거침.",  # 용언 관형형은 명사로 보지 않음
        "오차 원인을 되짚어 분석함.",
        "",
    ],
)
def test_normal_sentences_not_flagged(text):
    assert repeated_noun_phrases(text) == []
    assert not _np(ai_tell_report(text))


def test_not_across_distant_sentences():
    text = "실험 결과를 표로 정리함. 측정 도구를 바꿈. 실험 결과를 다시 비교함."
    assert repeated_noun_phrases(text) == []


def test_prompt_rule_merge_overlap():
    assert "같은 명사구는" in HUMANIZE_RULES and "하나로 합쳐" in HUMANIZE_RULES
    assert HUMANIZE_RULES in gemini.DRAFT_SYSTEM_PROMPT  # draft·refine(세특) 공용
    assert len(HUMANIZE_RULES.splitlines()) <= 20
