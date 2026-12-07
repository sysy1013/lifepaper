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


# ── 이웃 문장 '같은 명사+같은 조사' 반복 (라이브 관찰: 화학I 당량점) ──
LIVE_DRAFT = (
    "산과 염기의 중화 반응 실험에서 지시약 색 변화를 관찰하여 당량점을 찾아냄. "
    "색이 변하는 시점을 파악하여 당량점을 결정하고 이를 바탕으로 오차 원인을 되짚어 분석함. "
    "실험 결과를 정리하고 이를 바탕으로 얻은 결과 데이터를 친구들에게 설명함."
)
LIVE_SOURCE = (
    "산과 염기의 중화 반응 실험에서 지시약 색 변화로 당량점을 찾고 오차 원인을 분석함. "
    "실험 결과를 친구들에게 설명하며 역할을 나눠 자료를 정리함."
)


def test_adjacent_same_noun_same_josa_detected():
    assert "당량점" in repeated_noun_phrases(LIVE_DRAFT)
    assert "당량점" in repeated_noun_phrases(LIVE_DRAFT, LIVE_SOURCE)  # 입력엔 1회뿐
    rep = ai_tell_report(LIVE_DRAFT, source=LIVE_SOURCE)
    assert _np(rep) and "당량점" in _np(rep)[0]["examples"]
    # '바탕으로' 2회 → 상투 표현 지적
    assert any("바탕으로" in f["title"] for f in rep["findings"] if f["kind"] == "stock_phrase")


@pytest.mark.parametrize(
    "text, source",
    [
        ("당량점을 찾음. 당량점을 다시 잼.", "당량점을 찾음. 당량점을 다시 잼"),  # 입력에 같은 횟수
        ("그래프를 그림. 그래프의 축을 고침.", None),  # 조사가 다름
        ("빛의 굴절을 봄. 빛의 세기를 잼.", None),  # 1자 명사
        ("화학의 개념을 정리함. 화학의 쓰임을 찾음.", None),  # 교과 허용목록
        ("당량점을 찾음. 지시약을 바꿈. 당량점을 다시 잼.", None),  # 이웃이 아님
    ],
)
def test_adjacent_noun_false_positive_guards(text, source):
    assert repeated_noun_phrases(text, source) == []


def test_humanize_rule_no_restating():
    assert "'이를 바탕으로'로 받아 되풀이하지 않는다" in HUMANIZE_RULES
