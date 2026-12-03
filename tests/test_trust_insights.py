# -*- coding: utf-8 -*-
"""신뢰도 표시(규칙/AI)·판단 기준·심사 기준 목록, diffview, 유사 문장, 어미 차트, 관찰 반영,
마스킹 UX, 일괄 도우미, NEIS 일괄 붙여넣기 보고 테스트 (API 불필요)."""

import random
import time

from core.appkit import (
    BATCH_FILTER_MODES,
    batch_summary_rows,
    failed_indices,
    filter_batch_rows,
    merge_retry_results,
)
from core.diffview import DEL_CLASS, INS_CLASS, diff_html, diff_ops, diff_stats
from core.export import neis_paste_report, neis_paste_report_batch
from core.insights import (
    find_near_duplicate_sentences,
    is_observation_covered,
    repeated_endings_chart_data,
    uncovered_observations,
)
from core.masking import extend_mask_map, filter_auto_words, register_roster_names
from core.report import (
    DETECT_AI,
    DETECT_RULE,
    REPORT_COLUMNS,
    SOURCE_AI,
    SOURCE_RULE,
    VERDICT_BANNED,
    build_issue_report,
    count_ai_rows,
    report_table_rows,
    summarize_report,
)
from core.review import detect_label
from core.rulebook import (
    NO_EXPLICIT_PREFIX,
    RULEBOOK,
    RULES_BASIS_LABEL,
    REVIEW_CRITERIA,
    decide_guidance,
    has_explicit_clause,
    review_criteria_lines,
    review_criteria_markdown,
)
from core.rules import rule_based_filter


# ── 1. 신뢰도 표시 ──
def test_report_columns_keep_old_prefix_and_append_new():
    assert REPORT_COLUMNS[:9] == ("줄", "문장", "과목", "구분", "원문", "오류 내용", "수정 제안", "근거", "판정")
    assert REPORT_COLUMNS[-2:] == ("검출", "판단 기준")


def test_ai_rows_labeled_and_verdict_key_unchanged():
    text = "구글 문서로 정리함. TOEIC 공부함."
    findings = [
        {"word": "구글", "reason": "상업적 명칭", "severity": "위반", "source": "Gemini 심사"},
        {"word": "TOEIC", "rule_id": "language_test", "severity": "위반", "source": "규칙 기반",
         "reason": "공인어학시험"},
    ]
    rows = build_issue_report(text, findings)
    g = next(r for r in rows if r["word"] == "구글")
    t = next(r for r in rows if r["word"] == "TOEIC")
    assert g["verdict"] == VERDICT_BANNED and g["source"] == SOURCE_AI and g["detect"] == DETECT_AI
    assert t["verdict"] == VERDICT_BANNED and t["source"] == SOURCE_RULE and t["detect"] == DETECT_RULE
    table = report_table_rows(rows)
    gt = next(v for v, r in zip(table, rows) if r["word"] == "구글")
    tt = next(v for v, r in zip(table, rows) if r["word"] == "TOEIC" and r["category"] == "기재금지")
    assert gt["판정"] == "기재 불가(AI 판단)" and gt["검출"] == "AI 판단"
    assert tt["판정"] == "기재 불가" and tt["검출"] == "규칙"
    assert count_ai_rows(rows) == 1
    # 종합 판정은 기계 키(verdict) 기준이라 AI 행도 기재 불가로 센다
    assert f"{VERDICT_BANNED} 2건" in summarize_report(rows)


def test_ai_check_label_and_proofread_ai():
    rows = build_issue_report(
        "통계청 자료를 봄.",
        [{"word": "통계청", "reason": "기관명", "severity": "주의", "source": "Gemini 심사"}],
        proofread_items=[{"wrong": "봄", "correct": "보았음"}],
    )
    tab = report_table_rows(rows)
    assert any(r["판정"].startswith("확인 필요(AI 판단)") for r in tab)
    pr = [r for r in rows if r["rule_id"] == "proofread"]
    assert pr and pr[0]["source"] == SOURCE_AI


def test_rule_findings_without_source_are_rule():
    text = "학원에서 배운 내용을 정리함."
    rows = build_issue_report(text, rule_based_filter(text))
    hint = [r for r in rows if r["rule_id"] == "hint_private_edu"]
    assert hint and hint[0]["source"] == SOURCE_RULE
    assert hint[0]["basis"].startswith(NO_EXPLICIT_PREFIX)
    assert "유지 가능" in hint[0]["criteria"] and "삭제" in hint[0]["criteria"]
    assert report_table_rows(hint)[0]["판단 기준"] == hint[0]["criteria"]


def test_detect_label_review():
    assert detect_label({"word": "x", "source": "Gemini 심사"}) == "AI 판단"
    assert detect_label({"word": "x", "source": "규칙 기반"}) == "규칙"
    assert detect_label({"word": "x", "reason": "사용자 정의 금칙어"}) == "규칙"


def test_decide_guidance_for_hint_rules_with_pages():
    for rid in ("competition", "hint_competition", "mooc_afterschool", "hint_afterschool",
                "hint_private_edu", "parent_status", "hint_parent", "brand", "hint_brand"):
        g = decide_guidance(rid)
        assert "유지 가능" in g and "삭제" in g, rid
    assert "p.18-19" in decide_guidance("competition")
    assert "p.118" in decide_guidance("hint_afterschool")
    assert decide_guidance("no_such_rule") == ""


def test_no_explicit_prefix_rules():
    for rid in ("hint_private_edu", "hint_brand", "format_missing_period"):
        assert RULEBOOK[rid]["source"].startswith(NO_EXPLICIT_PREFIX)
        assert RULEBOOK[rid]["source"].count(NO_EXPLICIT_PREFIX) == 1
        assert not has_explicit_clause(rid)
    assert not RULEBOOK["score"]["source"].startswith(NO_EXPLICIT_PREFIX)
    assert has_explicit_clause("score")


def test_review_criteria_nine_with_pages():
    assert len(REVIEW_CRITERIA) == 9
    assert [c["no"] for c in REVIEW_CRITERIA] == list(range(1, 10))
    assert all(c["page"] for c in REVIEW_CRITERIA)
    lines = review_criteria_lines()
    assert lines[0].startswith("1. ") and "(p.18-19)" in lines[0]
    md = review_criteria_markdown()
    assert "9가지" in md and RULES_BASIS_LABEL in md
    assert RULES_BASIS_LABEL == "2026학년도 기재요령(교육부훈령 제555호, 고등) 기준 · 쪽수는 인쇄쪽"


# ── 2. diffview ──
def test_diff_html_marks_changes():
    h = diff_html("성실하게 참여함. 발표를 잘함.", "성실하게 참여함. 발표를 논리적으로 함.")
    assert f'class="{DEL_CLASS}"' in h and f'class="{INS_CLASS}"' in h
    assert "논리적으로" in h and h.startswith('<div class="lp-diff"')


def test_diff_identical_has_no_marks():
    h = diff_html("같은 문장임.", "같은 문장임.")
    assert "<del" not in h and "<ins" not in h
    s = diff_stats("같은 문장임.", "같은 문장임.")
    assert s["changed"] == 0 and s["ratio"] == 1.0


def test_diff_ops_reconstruct_both_texts():
    a = "첫 문장임. 둘째 문장임.\n셋째 줄임."
    b = "첫 문장임. 바뀐 둘째 문장임.\n셋째 줄임. 추가함."
    ops = diff_ops(a, b)
    assert "".join(x for _t, x, _y in ops) == a
    assert "".join(y for _t, _x, y in ops) == b


XSS = [
    "<script>alert(1)</script>",
    '<img src=x onerror="alert(1)">',
    "\"><svg onload=alert(1)>",
    "<a href='javascript:alert(1)'>x</a>",
    "&lt;script&gt;",
    "</del><script>x</script><del>",
]


def test_diff_html_escapes_xss_payloads():
    for p in XSS:
        for a, b in ((p, "안전한 문장임."), ("안전한 문장임.", p), (p, p + " 추가"), ("앞 " + p, p)):
            h = diff_html(a, b)
            assert "<script" not in h.lower()
            assert "<img" not in h.lower() and "<svg" not in h.lower() and "<a " not in h.lower()
            assert "onerror=\"" not in h and "onload=" not in h.replace("onload=alert", "")
            # 남는 태그는 div/del/ins 뿐
            import re
            tags = set(re.findall(r"</?([a-zA-Z]+)", h))
            assert tags <= {"div", "del", "ins"}, (p, tags)
    assert "&amp;lt;script&amp;gt;" in diff_html("", "&lt;script&gt;")


def test_diff_html_no_inline_style_option():
    h = diff_html("가 나", "가 다", inline_style=False)
    assert "style=" not in h


def test_diff_stats_counts():
    s = diff_stats("가나다라", "가나다라마")
    assert s["chars_before"] == 4 and s["chars_after"] == 5
    assert s["inserted"] >= 1 and 0 < s["ratio"] < 1


# ── 3. 유사 문장 ──
def test_near_duplicate_across_students():
    items = [
        ("학생A", "환경 문제를 주제로 자료를 조사하고 발표 자료를 체계적으로 구성함. 다른 문장임."),
        ("학생B", "환경 문제를 주제로 자료를 조사하고 발표 자료를 체계적으로 구성하였음. 별개의 서술임."),
        ("학생C", "수학 함수의 그래프 개형을 분석하여 친구들에게 설명하는 활동을 함."),
    ]
    out = find_near_duplicate_sentences(items)
    assert out and {out[0]["a"], out[0]["b"]} == {"학생A", "학생B"}
    assert 0.6 <= out[0]["score"] <= 1
    assert set(out[0]) == {"a", "b", "sentence_a", "sentence_b", "score"}


def test_near_duplicate_skips_same_item_and_short():
    same = "환경 문제를 주제로 자료를 조사하고 발표 자료를 체계적으로 구성함."
    assert find_near_duplicate_sentences([("A", same + " " + same.replace("구성함", "구성하였음"))]) == []
    assert find_near_duplicate_sentences([("A", "짧은 문장임."), ("B", "짧은 문장임.")]) == []


def test_near_duplicate_sections_and_dicts():
    s = "탐구 보고서를 작성하며 변인 통제의 중요성을 스스로 깨달음."
    out = find_near_duplicate_sentences([("A", "세특", s), {"name": "B", "section": "진로", "text": s}])
    assert out and out[0]["a"] == "A · 세특" and out[0]["b"] == "B · 진로" and out[0]["score"] == 1.0


def test_near_duplicate_matches_bruteforce():
    rnd = random.Random(7)
    vocab = ["환경", "문제", "자료", "조사", "발표", "구성", "탐구", "실험", "분석", "토론", "정리", "설명"]
    items = []
    for i in range(12):
        sents = [" ".join(rnd.choice(vocab) for _ in range(8)) + "함." for _ in range(3)]
        items.append((f"S{i}", " ".join(sents)))
    fast = find_near_duplicate_sentences(items, threshold=0.5, max_pairs=10**6)
    # 무차별 비교와 결과 집합이 같아야 한다
    from core.insights import _SPLIT_RE, _grams, _norm_sentence
    sents = []
    for idx, (_n, t) in enumerate(items):
        seen = set()
        for raw in _SPLIT_RE.split(t):
            s = _norm_sentence(raw)
            if len(s.replace(" ", "")) < 15 or s in seen:
                continue
            seen.add(s)
            sents.append((idx, s, _grams(s)))
    brute = set()
    for i in range(len(sents)):
        for j in range(i + 1, len(sents)):
            if sents[i][0] == sents[j][0]:
                continue
            a, b = sents[i][2], sents[j][2]
            if len(a & b) / len(a | b) >= 0.5:
                brute.add(frozenset({(sents[i][0], sents[i][1]), (sents[j][0], sents[j][1])}))
    got = {
        frozenset({(int(d["a"][1:]), d["sentence_a"]), (int(d["b"][1:]), d["sentence_b"])})
        for d in fast
    }
    assert got == brute


def test_near_duplicate_perf_60x10():
    rnd = random.Random(1)
    syll = [chr(c) for c in range(0xAC00, 0xAC00 + 400)]
    items = []
    for i in range(60):
        sents = ["".join(rnd.choice(syll) for _ in range(40)) + "함." for _ in range(10)]
        items.append((f"학생{i}", " ".join(sents)))
    # 일부 학생은 공통 문장을 갖게 한다
    common = "공통으로 들어간 아주 긴 문장으로 여러 학생에게 반복 기재된 내용임."
    for i in range(0, 60, 6):
        items[i] = (items[i][0], items[i][1] + " " + common)
    t0 = time.perf_counter()
    out = find_near_duplicate_sentences(items)
    assert time.perf_counter() - t0 < 1.0
    assert len(out) == 45  # 10명 공통 문장 → C(10,2)


# ── 3b. 어미 차트 ──
def test_repeated_endings_chart_data():
    d = repeated_endings_chart_data("자료를 조사함. 발표를 함. 토론에 참여함. 성장이 돋보임.")
    assert d["counts"]["함"] == 3 and d["top"] == "함"
    assert d["ending_rows"][0] == {"어미": "~함", "횟수": 3}
    assert len(d["lengths"]) == d["sentences"] == 4
    assert d["length_rows"][0]["문장"] == 1
    d2 = repeated_endings_chart_data(["가나를 함.", "다라를 함."])
    assert d2["counts"] == {"함": 2}
    assert repeated_endings_chart_data("")["lengths"] == []


# ── 4. 관찰 반영 ──
def test_uncovered_observations():
    memo = "- 광합성 실험에서 3회 반복 측정\n- 토론에서 반대 측 논거를 정리\n- 'CRISPR' 기사 요약 발표"
    draft = "광합성 실험을 3회 반복 측정하여 오차를 줄임. 토론에서 반대 측 논거를 체계적으로 정리함."
    assert uncovered_observations(memo, draft) == ["- 'CRISPR' 기사 요약 발표"]
    assert uncovered_observations(memo.splitlines(), draft + " CRISPR 기사를 요약해 발표함.") == []


def test_observation_number_must_match():
    assert not is_observation_covered("실험 5회 반복", "실험을 3회 반복함.")
    assert is_observation_covered("실험 3회 반복", "실험을 3회 반복함.")
    assert is_observation_covered("   ", "아무 내용")
    assert uncovered_observations("", "초안") == []


# ── 5. 마스킹 UX ──
def test_filter_auto_words():
    assert filter_auto_words(["김철수", "이영희", "10203"], ["이영희 "]) == ["김철수", "10203"]
    assert filter_auto_words(["김철수"], None) == ["김철수"]


def test_extend_mask_map_exclude():
    texts = ["이름: 김민준. 김민준은 성실함. 연락처 010-1234-5678"]
    m1, d1 = extend_mask_map(texts, [])
    assert "김민준" in d1
    m2, d2 = extend_mask_map(texts, [], exclude=["김민준"])
    assert "김민준" not in d2 and all(w != "김민준" for w, _ in m2)
    assert "010-1234-5678" in d2


def test_register_roster_names():
    names = ["김철수", "10203 이영희", "3반_박민수_세특.txt", "C:/x/y/최지우.hwp", "학생 명단", "김철수", "비공개"]
    assert register_roster_names(names) == ["김철수", "이영희", "박민수", "최지우"]
    assert register_roster_names(None) == []


# ── 6. 일괄 도우미 ──
def test_failed_and_merge():
    res = [{"name": "a", "error": ""}, None, {"name": "c", "error": "429"}, ValueError("x")]
    assert failed_indices(res) == [1, 2, 3]
    merged = merge_retry_results(res, {1: {"name": "b", "error": ""}, 9: {"x": 1}, "2": {"name": "c", "error": ""}})
    assert failed_indices(merged) == [3] and res[1] is None and len(merged) == 4


def test_batch_summary_and_filter():
    batch = [
        {"name": "A", "text": "가" * 10, "findings": [{"word": "x"}], "quality": {"scores": [{"score": 4}, {"score": 5}]},
         "proofread": []},
        {"name": "B", "text": "나" * 30, "revised": "나" * 25, "findings": []},
        {"name": "C", "text": "다" * 5, "findings": [], "error": "실패"},
    ]
    rows = batch_summary_rows(batch, 20)
    assert [r["name"] for r in rows] == ["A", "B", "C"]
    assert rows[0]["quality"] == 4.5 and rows[0]["proofread_count"] == 0 and rows[0]["risk_count"] == 1
    assert rows[1]["length"] == 25 and rows[1]["over_limit"] and rows[1]["proofread_count"] is None
    rows_b = batch_summary_rows(batch, 20, use_bytes=True)
    assert rows_b[1]["length"] == 75 and rows_b[1]["over_limit"] is True  # 75 > 60
    assert batch_summary_rows(batch, 0)[1]["over_limit"] is False
    assert BATCH_FILTER_MODES == ("전체", "문제만", "분량 초과")
    assert len(filter_batch_rows(rows, "전체")) == 3
    assert [r["name"] for r in filter_batch_rows(rows, "문제만")] == ["A", "B", "C"]
    assert [r["name"] for r in filter_batch_rows(rows, "분량 초과")] == ["B"]
    clean = batch_summary_rows([{"name": "D", "text": "짧음", "findings": []}], 20)
    assert filter_batch_rows(clean, "문제만") == []


# ── 7. NEIS 붙여넣기 ──
def test_neis_paste_report_and_batch():
    r = neis_paste_report("**굵게** “따옴표”" + chr(0x200B))
    assert r["clean"] and r["removed"] and r["chars_after"] <= r["chars_before"]
    out = neis_paste_report_batch([("A", "가 나"), {"name": "B", "text": "원문", "revised": "수정" + chr(0x200B)}])
    assert [o["name"] for o in out] == ["A", "B"]
    assert out[1]["clean"] == "수정" and out[1]["removed"]
    assert neis_paste_report_batch(None) == []
