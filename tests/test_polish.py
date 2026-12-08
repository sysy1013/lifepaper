# -*- coding: utf-8 -*-
"""core.gemini 'AI 티 줄이기'(polish_natural / diversify_endings) + 초안 자동 적용 + 프롬프트 주입.

Gemini는 전부 가짜(_make_model/_gemini_text 교체) — 네트워크 호출 없음.
"""
import pytest

from core import gemini
from core.aitell import HUMANIZE_RULES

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
FACT_BAD = GOOD.replace("2회", "세 번").replace("2주", "3주")
TOO_LONG = GOOD + " 회의록을 정리하며 반 친구들의 의견 차이를 꼼꼼하게 비교하고 다음 회의 안건을 미리 준비한 점이 눈에 띔."


class _Stub:
    def __init__(self, system_instruction):
        self.system_instruction = system_instruction


@pytest.fixture
def fake(monkeypatch):
    """outputs 목록을 차례로 돌려주는 가짜 Gemini. 호출된 (system, prompt)를 기록한다."""
    state = {"outputs": [], "calls": [], "systems": []}

    def make_model(api_key, system_instruction, *a, **k):
        state["systems"].append(system_instruction)
        return _Stub(system_instruction)

    def text(model, prompt, *a, **k):
        state["calls"].append((model.system_instruction, prompt))
        out = state["outputs"].pop(0)
        if isinstance(out, BaseException):
            raise out
        return out

    monkeypatch.setattr(gemini, "_make_model", make_model)
    monkeypatch.setattr(gemini, "_gemini_text", text)
    return state


# ── polish_natural ──
def test_improvement_accepted(fake):
    fake["outputs"] = [GOOD]
    res = gemini.polish_natural(REP, "k", limit_chars=500)
    assert res["changed"] and res["text"] == GOOD and res["calls"] == 1
    assert "어미 자동 다양화 적용됨" in res["note"] and "같은 어미 5→1회" in res["note"]
    assert res["before_stats"]["top_count"] == 5 and not res["after_stats"]["repeated"]
    system, prompt = fake["calls"][0]
    assert system == gemini.POLISH_SYSTEM_PROMPT and HUMANIZE_RULES in system
    assert REP in prompt and "「~함」 5/5문장" in prompt and "500자 이내" in prompt


def test_facts_altered_rejected_original_kept(fake):
    fake["outputs"] = [FACT_BAD, FACT_BAD]
    res = gemini.polish_natural(REP, "k", limit_chars=500)
    assert not res["changed"] and res["text"] == REP
    assert res["note"] == "어미 자동 다양화 생략(검증 실패)"
    assert res["calls"] == 2
    retry = fake["calls"][1][1]
    assert "검증에 실패한 이유" in retry and "「2」" in retry


def test_length_exceed_rejected_then_retry_accepted(fake):
    fake["outputs"] = [TOO_LONG, GOOD]
    res = gemini.polish_natural(REP, "k", limit_chars=500)
    assert res["changed"] and res["text"] == GOOD and res["calls"] == 2
    assert "+8%" in fake["calls"][1][1]


def test_section_limit_exceed_rejected(fake):
    fake["outputs"] = [GOOD, GOOD]
    res = gemini.polish_natural(REP, "k", limit_chars=len(REP))  # GOOD는 REP보다 길다
    assert not res["changed"] and res["text"] == REP
    assert any("한도 초과" in r for r in res["reasons"])


def test_violation_increase_rejected(fake):
    bad = GOOD.replace("반 전체 의견은", "한빛고 반 전체 의견은")
    fake["outputs"] = [bad, bad]
    res = gemini.polish_natural(REP, "k", limit_chars=500, custom_words=["한빛고"])
    assert not res["changed"] and res["text"] == REP
    # 재시도 사유에는 단어가 아니라 개수만 들어간다
    assert "한빛고" not in fake["calls"][1][1].split("[직전 결과")[1]


def test_retry_error_keeps_original(fake):
    fake["outputs"] = [FACT_BAD, ConnectionError("down")]
    res = gemini.polish_natural(REP, "k", limit_chars=500)
    assert not res["changed"] and res["text"] == REP and res["calls"] == 2


def test_first_call_error_raises_but_auto_is_safe(fake):
    fake["outputs"] = [ConnectionError("secret-ish detail")]
    with pytest.raises(ConnectionError):
        gemini.polish_natural(REP, "k")
    fake["outputs"] = [ConnectionError("secret-ish detail")]
    res = gemini.auto_polish_text(REP, "k", limit_chars=500)
    assert not res["changed"] and res["text"] == REP
    assert res["note"] == gemini.POLISH_ERROR_NOTE and "secret" not in res["note"]


def test_masking_contract(fake):
    mm = [("홍길동", "《비공개1》")]
    src = REP.replace("반 전체 의견을", "홍길동이 반 전체 의견을")
    good_masked = GOOD.replace("반 전체 의견은", "《비공개1》이 반 전체 의견은")
    fake["outputs"] = [good_masked]
    res = gemini.polish_natural_masked(src, "k", mm, limit_chars=500)
    assert "홍길동" not in fake["calls"][0][1] and "《비공개1》" in fake["calls"][0][1]
    assert res["changed"] and "홍길동이" in res["text"] and "《비공개" not in res["text"]
    # 마스킹 토큰을 빠뜨리면(사실 토큰 누락) 거절
    fake["outputs"] = [GOOD, GOOD]
    res2 = gemini.polish_natural(src, "k", limit_chars=500, mask_map=mm)
    assert not res2["changed"] and res2["text"] == src
    assert all("홍길동" not in p for _s, p in fake["calls"])


def test_diversify_endings_alias(fake):
    fake["outputs"] = [GOOD]
    assert gemini.diversify_endings(REP, "k", limit_chars=500)["changed"]


def test_auto_polish_skips_when_not_needed_or_disabled(fake):
    res = gemini.auto_polish_text(GOOD, "k", limit_chars=500)
    assert res == {"text": GOOD, "changed": False, "note": "", "calls": 0}
    assert gemini.auto_polish_text(REP, "k", enabled=False)["calls"] == 0
    assert gemini.auto_polish_text(REP, "", enabled=True)["calls"] == 0
    assert fake["calls"] == []


# ── 창체·행특 초안 자동 적용 ──
CAREER_IN = {"activities": "학급 회의에서 청소 당번 규칙을 정리하고 시범 운영을 제안함."}


def test_activity_auto_path(fake):
    fake["outputs"] = [REP, GOOD]
    res = gemini.generate_activity_draft("autonomy", CAREER_IN, "", None, "k")
    assert len(fake["calls"]) == 2
    assert fake["calls"][1][0] == gemini.POLISH_SYSTEM_PROMPT
    assert res["text"] == GOOD and res["endings_diversified"]
    assert "적용됨" in res["endings_note"]
    assert not any(f["kind"] == "repeated_ending" for f in res["ai_tell"]["findings"])


def test_activity_auto_rejected_keeps_draft(fake):
    fake["outputs"] = [REP, FACT_BAD, FACT_BAD]
    res = gemini.generate_activity_draft("autonomy", CAREER_IN, "", None, "k")
    assert res["text"] == REP and not res["endings_diversified"]
    assert res["endings_note"] == "어미 자동 다양화 생략(검증 실패)"


def test_activity_flag_off(fake, monkeypatch):
    fake["outputs"] = [REP]
    res = gemini.generate_activity_draft("autonomy", CAREER_IN, "", None, "k", auto_diversify=False)
    assert len(fake["calls"]) == 1 and res["text"] == REP
    assert res["endings_diversified"] is False and res["endings_note"] == ""
    monkeypatch.setattr(gemini, "AUTO_DIVERSIFY", False)
    fake["outputs"] = [REP]
    gemini.generate_activity_draft("autonomy", CAREER_IN, "", None, "k")
    assert len(fake["calls"]) == 2  # 모듈 플래그로도 끔


def test_activity_masked_auto_path(fake):
    mm = [("홍길동", "《비공개1》")]
    inputs = {"activities": "홍길동이 학급 회의에서 청소 당번 규칙을 정리함."}
    draft_masked = REP.replace("반 전체 의견을", "《비공개1》이 반 전체 의견을")
    good_masked = GOOD.replace("반 전체 의견은", "《비공개1》이 반 전체 의견은")
    fake["outputs"] = [draft_masked, good_masked]
    res = gemini.generate_activity_draft_masked("autonomy", inputs, "", [], "k", mm)
    assert all("홍길동" not in p for _s, p in fake["calls"])
    assert res["endings_diversified"] and "홍길동이" in res["text"]
    fake["outputs"] = [draft_masked]
    res2 = gemini.generate_activity_draft_masked(
        "autonomy", inputs, "", [], "k", mm, auto_diversify=False
    )
    assert not res2["endings_diversified"] and len(fake["calls"]) == 3


# ── 모든 생성 프롬프트에 HUMANIZE_RULES 주입 ──
def test_humanize_rules_injected_everywhere(fake):
    for p in (gemini.DRAFT_SYSTEM_PROMPT, gemini.REWRITE_SYSTEM_PROMPT, gemini.ADJUST_SYSTEM_PROMPT,
              gemini.ENRICH_SYSTEM_PROMPT):
        assert HUMANIZE_RULES in p
    assert HUMANIZE_RULES in gemini.build_activity_system_prompt("career")
    fake["outputs"] = ["초안을 정리함.", "다시 정리함.", "줄여 정리함."]
    gemini.generate_draft_with_gemini("정보", "", "수행", "", 500, "k")
    gemini.refine_draft_with_gemini("초안을 정리함.", "짧게", 300, "k")
    gemini.adjust_length_with_gemini("초안을 정리함.", 7, "k")
    assert all(HUMANIZE_RULES in s for s in fake["systems"])
    # 우선순위 문구
    assert "언제나 뒤의 규칙을 따른다" in HUMANIZE_RULES
