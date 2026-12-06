# -*- coding: utf-8 -*-
"""core.endings: 어미 분포(aitell과 같은 판정)·사실 토큰·다듬기 검증 + aitell 번역투 린트."""
from core import aitell
from core.aitell import HUMANIZE_RULES, NATURAL_STYLE_RULES, ai_tell_report
from core.endings import (
    change_summary,
    ending_class,
    ending_key,
    ending_stats,
    fact_token_problems,
    fact_tokens,
    needs_polish,
    non_nominal_endings,
    split_sentences,
    validate_polish,
)

REP = (
    "학급 회의에서 청소 당번 규칙 초안을 정리함. 반 전체 의견을 설문 2회로 수집함. "
    "의견이 갈리자 요일별 시범 운영을 제안함. 2주 뒤 결과를 다시 논의하도록 일정을 관리함. "
    "발표를 망설이던 태도에서 벗어나 회의 진행을 자청함."
)
GOOD = (
    "학급 회의에서 청소 당번 규칙 초안을 정리함. 반 전체 의견은 설문 2회로 모았음. "
    "의견이 갈리자 요일별 시범 운영을 제안했고 2주 뒤 결과를 다시 논의하도록 일정을 챙김. "
    "발표를 망설이던 태도에서 벗어나 회의 진행을 자청하는 변화가 드러남."
)


def test_split_and_keys_match_aitell():
    sents = split_sentences(REP)
    assert sents == aitell._sentences(REP) and len(sents) == 5
    assert all(ending_key(s) == "함" for s in sents)
    assert ending_key("변화가 드러남") == "드러남"


def test_ending_class():
    assert ending_class("규칙을 정리함.") == "nominal:함"
    assert ending_class("관심을 넓혀 감.") == "nominal:감"
    assert ending_class("토론을 이끎.") == "nominal:끎"
    assert ending_class("태도가 돋보임.") == "compound:돋보임"
    assert ending_class("꾸준한 탐구 태도.") == "noun"
    assert ending_class("의견을 모았다.") == "plain"
    assert ending_class("") == ""


def test_ending_stats_consistent_with_aitell_finding():
    st = ending_stats(REP)
    assert st["top"] == "함" and st["top_count"] == 5 and st["ratio"] == 1.0
    assert st["repeated"] and "5/5문장" in st["detail"]
    rep_kinds = {f["kind"] for f in ai_tell_report(REP)["findings"]}
    assert ("repeated_ending" in rep_kinds) == st["repeated"]
    st2 = ending_stats(GOOD)
    assert not st2["repeated"] and st2["top_count"] == 1
    assert ending_stats("")["top_count"] == 0


def test_fact_tokens_and_problems():
    t = "실험을 3회 반복하고 'Python'으로 「급식 잔반 조사」를 정리함. 《비공개1》과 협력함."
    toks = fact_tokens(t)
    assert {"3", "Python", "급식 잔반 조사", "비공개1"} <= toks
    assert fact_token_problems(t, t) == []
    bad = t.replace("3회", "세 번").replace("「급식 잔반 조사」", "조사")
    probs = " ".join(fact_token_problems(t, bad))
    assert "「3」" in probs and "급식 잔반 조사" in probs
    assert "새로" not in probs
    added = t + " 5명과 함께함."
    assert "원문에 없는 숫자" in " ".join(fact_token_problems(t, added))


def test_non_nominal_endings():
    assert non_nominal_endings(REP) == 0
    assert non_nominal_endings("규칙을 정리했다. 의견을 모은다.") == 2


def test_validate_accepts_improvement():
    v = validate_polish(REP, GOOD, limit_chars=500)
    assert v["ok"], v["reasons"]
    assert v["after_score"] < v["before_score"]
    s = change_summary(v)
    assert "같은 어미 5→1회" in s and "AI 티 점수" in s


def test_validate_rejects_fact_change():
    bad = GOOD.replace("2회", "세 번").replace("2주", "3주")
    v = validate_polish(REP, bad, limit_chars=500)
    assert not v["ok"]
    assert any("빠짐" in r for r in v["reasons"]) and any("없는 숫자" in r for r in v["reasons"])


def test_validate_rejects_length_and_limit():
    longer = GOOD + " 회의록을 정리하며 반 친구들의 의견 차이를 꼼꼼하게 비교한 점이 눈에 띔."
    v = validate_polish(REP, longer, limit_chars=500)
    assert not v["ok"] and any("+8%" in r for r in v["reasons"])
    v2 = validate_polish(REP, GOOD, limit_chars=100)
    assert not v2["ok"] and any("한도 초과" in r for r in v2["reasons"])
    # 원문이 이미 한도를 넘었으면 원문보다 늘지만 않으면 된다(한도 사유 없음)
    short = (
        "학급 회의에서 청소 당번 규칙 초안을 정리함. 반 전체 의견을 설문 2회로 모았음. "
        "의견이 갈리자 요일별 시범 운영을 제안했고 2주 뒤 다시 논의하도록 일정을 챙김. "
        "발표를 망설였으나 회의 진행을 자청하는 변화가 드러남."
    )
    v3 = validate_polish(REP, short, limit_chars=100)
    assert v3["ok"], v3["reasons"]


def test_validate_rejects_violation_increase_and_bad_endings():
    viol = GOOD.replace("반 전체 의견은", "토익 900점 학생 의견은")
    v = validate_polish(REP, viol, limit_chars=500)
    assert any("기재 금지" in r for r in v["reasons"])
    custom = validate_polish(REP, GOOD.replace("학급 회의", "한빛고 회의"), custom_words=["한빛고"])
    assert any("기재 금지" in r for r in custom["reasons"])
    plain = GOOD.replace("모았음", "모았다")
    v2 = validate_polish(REP, plain, limit_chars=500)
    assert any("개조식이 아닌 종결" in r for r in v2["reasons"])


def test_validate_rejects_no_improvement_and_empty():
    assert not validate_polish(REP, REP)["ok"]
    assert "빈 결과" in validate_polish(REP, "  ")["reasons"]
    still = REP.replace("수집함.", "모두 수집함.")
    v = validate_polish(REP, still, limit_chars=500)
    assert any("같은 어미 반복이 줄지 않음" in r for r in v["reasons"])


def test_needs_polish():
    assert needs_polish(REP)
    assert not needs_polish(GOOD)
    assert not needs_polish("")


# ── aitell 번역투 린트 (약한 가중치) ──
def test_translationese_findings_weak_weight():
    t = (
        "환경 문제에 대해 조사함. 기후 변화에 대해 토론함. 실험에 의해 결과가 확인되어짐. "
        "탐구에 있어 자료를 정리함."
    )
    rep = ai_tell_report(t)
    tr = [f for f in rep["findings"] if f["kind"] == "translationese"]
    labels = " ".join(f["title"] for f in tr)
    assert "~에 대해" in labels and "~에 의해" in labels and "이중 피동" in labels and "~에 있어" in labels
    assert all(f["weight"] <= 3 for f in tr)


def test_translationese_allowances_and_no_false_positive():
    # 한 번은 허용(~에 대해, ~를 통해), '이를 통해'는 상투 표현 쪽에서만 센다.
    rep = ai_tell_report("주제에 대해 조사함. 이를 통해 결론을 정리함. 지역 하천이 되어 지역 사회가 바뀜.")
    kinds = [(f["kind"], f["title"]) for f in rep["findings"]]
    assert not any(k == "translationese" for k, _ in kinds)
    rep2 = ai_tell_report("세 가지 안을 냄. 두 가지 방법을 비교함.")
    assert any("N개의" in f["title"] for f in rep2["findings"])


def test_humanize_rules_block():
    lines = HUMANIZE_RULES.splitlines()
    assert len(lines) <= 20
    for kw in ("사실 추가 금지", "개조식 명사형 종결", "바이트", "기재 금지", "이를 통해", "덕담", "번역투", "피동"):
        assert kw in HUMANIZE_RULES, kw
    assert "~에 대해" in NATURAL_STYLE_RULES
