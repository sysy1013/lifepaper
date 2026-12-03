# -*- coding: utf-8 -*-
"""규칙 점검 성능 예산 회귀 테스트 — 띄어쓰기 없는 긴 한글에서 정규식 역추적 폭주 방지 등."""

import time

import pytest

from core import rules
from core.report import build_issue_report
from core.rules import (
    _SpanContainIndex,
    _check_endings,
    _check_spacing,
    find_similar_pairs,
    rule_based_filter,
)

LONG_RUNS = ["가" * 10000, "가1" * 5000, "학생" * 5000]
BUDGET = 1.0  # 초 (이전: '가'*4000에서 rule_based_filter 6.7s, _check_spacing 3.8s)


def _timed(fn, *args):
    fn(*args)  # 정규식 컴파일 비용 제외용 예열
    t = time.perf_counter()
    fn(*args)
    return time.perf_counter() - t


@pytest.mark.parametrize("text", LONG_RUNS, ids=["ga", "ga1", "haksaeng"])
@pytest.mark.parametrize(
    "fn", [rule_based_filter, _check_spacing, _check_endings], ids=lambda f: f.__name__
)
def test_long_unspaced_hangul_within_budget(fn, text):
    assert _timed(fn, text) < BUDGET


def test_issue_report_long_text_within_budget():
    text = "가" * 10000
    findings = rule_based_filter(text)
    assert _timed(build_issue_report, text, findings) < BUDGET * 2


def test_anchored_patterns_still_match_mid_sentence():
    # 낱말 경계 lookbehind 추가 후에도 기존 검출이 유지되는지
    found = {f["word"] for f in rule_based_filter("영어 독해 TOEIC 900점을 취득함. 전국수학경시대회 금상을 받음.")}
    assert any("900점" in w for w in found)
    assert any("경시대회" in w for w in found)
    issues = rules.collect_style_issues("실험을 수행했다. 결과를 정리한다.")
    assert issues  # 종결어미 경고 유지


def test_span_contain_index_matches_bruteforce():
    import random

    rnd = random.Random(0)
    spans = [(s, s + rnd.randint(1, 30)) for s in (rnd.randint(0, 500) for _ in range(200))]
    idx = _SpanContainIndex(spans)
    for _ in range(2000):
        a = rnd.randint(0, 530)
        b = a + rnd.randint(1, 20)
        brute = any(s <= a and b <= e for s, e in spans)
        assert idx.contains(a, b) == brute
    assert not _SpanContainIndex([]).contains(0, 1)


def test_similar_pairs_prefilter_keeps_near_duplicates():
    base = (
        "과학 탐구 실험에서 변인을 통제하여 산화 환원 반응의 속도를 측정하고, "
        "측정 오차의 원인을 분석하여 실험 설계를 개선하는 모습을 보임. "
        "모둠 토의에서 자료 해석의 근거를 제시하며 결론을 정리함."
    )
    other = (
        "문학 작품을 읽고 인물의 심리 변화를 시대적 배경과 연결하여 해석함. "
        "비평문 쓰기에서 자신의 관점을 논리적으로 전개하고 친구들의 의견을 경청함."
    )
    items = [
        ("A", base),
        ("B", base.replace("보임", "보였음").replace("정리함", "정리하였음")),
        ("C", other),
        ("D", other + " 독서 토론에서 발표함."),
    ]
    pairs = find_similar_pairs(items)
    names = {frozenset(p[:2]) for p in pairs}
    assert frozenset({"A", "B"}) in names
    assert frozenset({"C", "D"}) in names
    assert frozenset({"A", "C"}) not in names


def test_similar_pairs_short_texts_skip_prefilter():
    # 20자 미만은 3-gram 거르개를 쓰지 않으므로 기존 ratio() 판정 그대로
    pairs = find_similar_pairs([("A", "탐구 보고서 작성"), ("B", "탐구 보고서 발표")])
    assert len(pairs) == 1


def test_similar_pairs_30_students_within_budget():
    import random

    rnd = random.Random(1)
    syll = [chr(0xAC00 + i * 28) for i in range(0, 19 * 21, 7)]
    items = []
    for i in range(30):
        words = ["".join(rnd.choice(syll) for _ in range(rnd.randint(2, 4))) for _ in range(250)]
        items.append((f"s{i}", " ".join(words) + "함."))
    t = time.perf_counter()
    find_similar_pairs(items)
    assert time.perf_counter() - t < 3.0
