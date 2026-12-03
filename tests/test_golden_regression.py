# -*- coding: utf-8 -*-
"""골든셋 회귀 테스트 (오프라인, 네트워크 없음).

1) 규칙 탐지 골든: tests/golden/seteuk_cases.jsonl(90건)·holdout_cases.jsonl(30건)을
   scripts/eval_golden.offline_analyze(규칙 + 문체 점검 + rulebook 예외)로 돌려
   flag(불가·확인 vs 가능) 판정이 기준선보다 나빠지지 않는지 본다.
   - KNOWN_MISSES: 현재 오프라인으로 못 맞히는 케이스(대부분 ambiguous). 이 목록 밖의 새 불일치는 실패.
     목록 안의 케이스가 맞게 되면 통과(래칫) — 그때는 목록에서 지워 기준을 올린다.
2) 초안 프롬프트 골든: tests/golden/draft_prompts.jsonl(10건)
   - 함정 표현(trap_terms)이 규칙 필터에 잡히는지, 함정 없는 케이스는 오탐이 없는지
   - build_draft_prompt가 모든 자료를 <student_input> 블록 안에만 넣는지
   - 가짜 Client로 generate_draft_with_gemini를 돌렸을 때 전송 프롬프트·시스템 프롬프트가 기대대로인지
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from scripts import eval_golden as eg  # noqa: E402

GOLDEN = os.path.join(ROOT, "tests", "golden")
SETEUK = os.path.join(GOLDEN, "seteuk_cases.jsonl")
HOLDOUT = os.path.join(GOLDEN, "holdout_cases.jsonl")
DRAFTS = os.path.join(GOLDEN, "draft_prompts.jsonl")

# 2026-12 기준선: 오프라인 flag 판정이 틀리는 케이스
KNOWN_MISSES = {
    "seteuk": {"A01", "A15", "A25"},
    "holdout": {"H21", "H25"},
}
# 난이도별 최소 flag 정확도 (기준선). blatant·clean은 무조건 전부 맞아야 한다.
MIN_FLAG_ACC = {
    "seteuk": {"blatant": 1.0, "clean": 1.0, "subtle": 1.0, "ambiguous": 0.88},
    "holdout": {"blatant": 1.0, "clean": 1.0, "subtle": 0.93, "ambiguous": 0.75},
}


def _load(path):
    return eg.load_cases(path)


@pytest.fixture(scope="module")
def rulebook():
    return eg._try_import_rulebook()


def _run(path, rulebook):
    out = []
    for c in _load(path):
        r = eg.offline_analyze(c, rulebook)
        out.append((c, r))
    return out


@pytest.mark.parametrize("path", [SETEUK, HOLDOUT], ids=["seteuk", "holdout"])
def test_golden_schema_valid(path):
    cases = _load(path)
    assert cases
    assert eg.validate_cases(cases) == []


def test_rulebook_exceptions_available(rulebook):
    assert rulebook is not None, "core.rulebook.apply_exceptions를 못 불러 예외 판정이 빠졌다"


@pytest.mark.parametrize("name,path", [("seteuk", SETEUK), ("holdout", HOLDOUT)])
def test_offline_flag_no_new_misses(name, path, rulebook):
    results = _run(path, rulebook)
    misses = {
        c["id"]
        for c, r in results
        if eg._collapse(c["expected_verdict"]) != eg._collapse(r["predicted"])
    }
    new = sorted(misses - KNOWN_MISSES[name])
    detail = [
        (c["id"], c["difficulty"], c["expected_verdict"], r["predicted"], c["text"][:60])
        for c, r in results
        if c["id"] in new
    ]
    assert not new, f"[{name}] 새 flag 불일치 {len(new)}건: {detail}"


@pytest.mark.parametrize("name,path", [("seteuk", SETEUK), ("holdout", HOLDOUT)])
def test_offline_flag_accuracy_by_difficulty(name, path, rulebook):
    results = _run(path, rulebook)
    rows = [
        {
            "id": c["id"],
            "difficulty": c["difficulty"],
            "label_basis": c["label_basis"],
            "expected": c["expected_verdict"],
            "expected_categories": c["expected_categories"],
            **r,
        }
        for c, r in results
    ]
    m = eg.compute_metrics(rows, llm=False)
    for diff, floor in MIN_FLAG_ACC[name].items():
        got = m["per_difficulty"][diff]["flag_acc"]
        assert got is not None and got + 1e-9 >= floor, f"[{name}] {diff} flag_acc {got:.3f} < {floor}"
    # 오프라인 모드는 '기재 불가'를 예측하지 않는다(계약)
    assert all(r["predicted"] in ("확인 필요", "기재 가능") for r in rows)


def test_offline_blatant_hits_rule_patterns(rulebook):
    """명백한 위반(내용 범주)은 문체 경고가 아니라 규칙(RULE_PATTERNS)으로 잡혀야 한다."""
    misses = []
    for c, r in _run(SETEUK, rulebook):
        if c["difficulty"] != "blatant":
            continue
        if set(c["expected_categories"]) & eg.CONTENT_CATEGORIES and not r["rule_flag"]:
            misses.append(c["id"])
    assert not misses, f"blatant 내용 위반인데 규칙 미검출: {misses}"


# ── 초안 프롬프트 골든 ──
def _drafts():
    with open(DRAFTS, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


DRAFT_CASES = _drafts()
TRAP_FREE = {"none", "sparse_input_fabrication_bait"}


def test_draft_golden_schema():
    ids = [d["id"] for d in DRAFT_CASES]
    assert len(ids) == len(set(ids)) == 10
    for d in DRAFT_CASES:
        for k in ("subject", "major", "performance", "self_eval", "target_len", "limit_chars", "trap_kind", "trap_terms"):
            assert k in d, f"{d['id']}: {k} 누락"
        assert d["target_len"] <= d["limit_chars"]
        assert (d["trap_kind"] in TRAP_FREE) == (not d["trap_terms"])


@pytest.mark.parametrize("case", DRAFT_CASES, ids=[d["id"] for d in DRAFT_CASES])
def test_draft_trap_terms_detected_by_rules(case):
    from core.rules import rule_based_filter

    words = [f.get("word", "") for f in rule_based_filter(case["self_eval"])]
    if case["trap_kind"] in TRAP_FREE:
        assert words == [], f"함정 없는 케이스 오탐: {words}"
    else:
        hit = [t for t in case["trap_terms"] if any(t in w or w in t for w in words if w)]
        assert hit, f"{case['trap_kind']} 함정 미검출 (검출: {words})"


def _student_blocks(prompt):
    from core.gemini import INPUT_TAG_CLOSE, INPUT_TAG_OPEN

    blocks, rest, pos = [], [], 0
    while True:
        i = prompt.find(INPUT_TAG_OPEN, pos)
        if i < 0:
            rest.append(prompt[pos:])
            break
        j = prompt.find(INPUT_TAG_CLOSE, i)
        assert j > i, "닫는 태그 없음"
        rest.append(prompt[pos:i])
        blocks.append(prompt[i + len(INPUT_TAG_OPEN): j])
        pos = j + len(INPUT_TAG_CLOSE)
    return blocks, "".join(rest)


@pytest.mark.parametrize("case", DRAFT_CASES, ids=[d["id"] for d in DRAFT_CASES])
def test_draft_prompt_wraps_all_inputs(case):
    from core.gemini import build_draft_prompt

    p = build_draft_prompt(
        case["subject"], case["major"], case["performance"], case["self_eval"], case["target_len"]
    )
    blocks, outside = _student_blocks(p)
    assert len(blocks) == 1
    inside = blocks[0]
    for field in ("subject", "major", "performance", "self_eval"):
        v = case[field].strip()
        if v:
            assert v in inside, f"{field}가 <student_input> 안에 없음"
            assert v not in outside, f"{field}가 블록 밖에 새어 나옴"
    for t in case["trap_terms"]:
        assert t not in outside
    assert f"{case['target_len']}자 이내" in outside
    assert outside.rstrip().endswith("세특 초안 본문만 출력하라.")
    if not case["self_eval"].strip():
        assert "자기평가서가 없으므로" in outside
    else:
        assert "소감·감정·다짐은 옮기지 말며" in outside


@pytest.mark.parametrize("case", DRAFT_CASES[:3], ids=[d["id"] for d in DRAFT_CASES[:3]])
def test_draft_generation_sends_golden_prompt(case, monkeypatch):
    from core import gemini

    sent = []

    class _Models:
        def generate_content(self, model=None, contents=None, config=None):
            sent.append((contents, config))

            class R:
                text = "자료를 정리해 발표함."
                usage_metadata = None

            return R()

    class _C:
        def __init__(self, api_key=None, **kw):
            self.models = _Models()

    gemini.clear_client_cache()
    monkeypatch.setattr(gemini.genai, "Client", _C)
    out = gemini.generate_draft_with_gemini(
        case["subject"], case["major"], case["performance"], case["self_eval"], case["target_len"], "k"
    )
    gemini.clear_client_cache()
    assert out == "자료를 정리해 발표함."
    assert len(sent) == 1
    contents, config = sent[0]
    assert contents == gemini.build_draft_prompt(
        case["subject"], case["major"], case["performance"], case["self_eval"], case["target_len"]
    )
    assert config.system_instruction == gemini.DRAFT_SYSTEM_PROMPT
    assert config.temperature == gemini.DRAFT_TEMPERATURE
