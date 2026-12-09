# -*- coding: utf-8 -*-
"""환각 최소화 + AI 티 예방: 사실 고정 규칙·AI 티 피하기 블록이 생성(세특·창체·행특)·다듬기 프롬프트에
들어가는지, 초안 결과 화면에 사실 고정 안내·AI 티 줄이기 요약이 보이는지 (mock, 실제 API 호출 없음)."""
import os

import pytest

from core import gemini
from core.activities import get_section
from core.aitell import AI_TELL_AVOID_RULES, TRANSLATIONESE, ai_tell_report
from core.appkit import MODE_DRAFT

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_APP_PY = os.path.join(ROOT, "app.py")
FAKE_KEY = "test-" + "not-a-real-key"
FACT_PHRASE = "학생 입력에 없는 활동·수치·수상·도서·기관·날짜는 절대 만들지 않는다"
UI_PHRASE = "입력에 없는 내용은 지어내지 않도록 했어요"


class _Stub:
    def __init__(self, system_instruction):
        self.system_instruction = system_instruction


@pytest.fixture
def fake(monkeypatch):
    state = {"outputs": [], "calls": []}

    def make_model(api_key, system_instruction, *a, **k):
        return _Stub(system_instruction)

    def text(model, prompt, *a, **k):
        state["calls"].append((model.system_instruction, prompt))
        return state["outputs"].pop(0)

    monkeypatch.setattr(gemini, "_make_model", make_model)
    monkeypatch.setattr(gemini, "_gemini_text", text)
    return state


# ── 규칙 문구 ──
def test_fact_lock_rule_wording():
    r = gemini.FACT_LOCK_RULE
    assert FACT_PHRASE in r
    assert "근거 없는 내용은 쓰지 말고 있는 사실만 풀어 쓴다" in r
    assert "입력이 부족하면 짧게 쓴다" in r
    p = gemini.POLISH_FACT_LOCK_RULE
    assert "원문에 없는 활동·수치·수상·도서·기관·날짜는 절대 만들지 않는다" in p


def test_ai_tell_avoid_rules_match_checker():
    r = AI_TELL_AVOID_RULES
    # 번역투 허용 횟수는 점검 기준(TRANSLATIONESE)과 같은 값
    for _p, label, allowed, _h in TRANSLATIONESE:
        if label.startswith("~"):
            want = "쓰지 않음" if allowed == 0 else f"{allowed}회 이하"
            assert f"'{label}' {want}" in r, label
    for kw in ("~를 통해", "~함으로써", "~에 있어", "삼단 나열", "기계적 병렬", "또한", "문장 길이와 어미",
               "성장함", "역량을 기름", "과한 수식"):
        assert kw in r, kw
    assert "기재 금지 규칙이 언제나 우선" in r  # 기재요령·개조식과 충돌 시 우선순위
    assert len(r.splitlines()) <= 8  # 토큰 비용 억제


def test_hameurosseo_counted_by_checker():
    text = "자료를 조사함으로써 원인을 찾음. 표를 정리함으로써 차이를 비교함. 결과를 발표함."
    kinds = [f["title"] for f in ai_tell_report(text)["findings"]]
    assert any("~함으로써" in t for t in kinds)
    assert not any("~함으로써" in f["title"] for f in ai_tell_report("자료를 조사함으로써 원인을 찾음.")["findings"])


# ── 세특 ──
def test_seteuk_draft_prompt_has_rules(fake):
    fake["outputs"] = ["자료를 정리함."]
    gemini.generate_draft_with_gemini("정보", "", "수행평가로 자료를 정리함.", "", 500, "k")
    system = fake["calls"][0][0]
    assert FACT_PHRASE in system and AI_TELL_AVOID_RULES in system
    # 사실 고정이 작성 원칙보다 앞(가장 눈에 띄는 곳)
    assert system.index("[사실 고정") < system.index("[작성 원칙]")
    # 재생성(refine)도 같은 시스템 프롬프트
    fake["outputs"] = ["자료를 정리함."]
    gemini.refine_draft_with_gemini("자료를 정리함.", "짧게", 300, "k")
    assert FACT_PHRASE in fake["calls"][1][0] and AI_TELL_AVOID_RULES in fake["calls"][1][0]


# ── 창체·행특 ──
@pytest.mark.parametrize("section", ["autonomy", "club", "career", "behavior"])
def test_activity_system_prompt_has_rules(section):
    sp = gemini.build_activity_system_prompt(section)
    assert FACT_PHRASE in sp and AI_TELL_AVOID_RULES in sp
    assert sp.index("[사실 고정") < sp.index("[공통 작성 원칙]")
    assert sp.count("[사실 고정") == 1 and sp.count("[AI 티 피하기") == 1


@pytest.mark.parametrize("section", ["career", "behavior"])
def test_activity_generation_sends_rules(fake, section):
    sec = get_section(section)
    inputs = {sec.inputs[0].key: "학급 회의에서 청소 당번 규칙을 정리함."}
    fake["outputs"] = ["학급 회의에서 청소 당번 규칙을 정리함."]
    gemini.generate_activity_draft(section, inputs, "", None, "k", auto_diversify=False)
    system = fake["calls"][0][0]
    assert FACT_PHRASE in system and AI_TELL_AVOID_RULES in system


# ── 다듬기(polish) ──
def test_polish_prompt_has_fact_lock(fake):
    rep = "회의에서 규칙을 정리함. 의견을 수집함. 시범 운영을 제안함. 일정을 관리함. 회의를 진행함."
    fake["outputs"] = [rep]
    gemini.polish_natural(rep, "k", limit_chars=500)
    system = fake["calls"][0][0]
    assert system == gemini.POLISH_SYSTEM_PROMPT
    assert gemini.POLISH_FACT_LOCK_RULE in system
    assert system.index("[사실 고정") < system.index("[반드시 지킬 것")


# ── 화면 ──
def _in_root(fn):
    old = os.getcwd()
    os.chdir(ROOT)
    try:
        return fn()
    finally:
        os.chdir(old)


def _texts(at) -> str:
    parts = []
    for coll in (at.warning, at.error, at.info, at.success, at.caption, at.markdown):
        parts += [str(x.value) for x in coll]
    return " ".join(parts)


def _app(state=None):
    pytest.importorskip("streamlit.testing.v1")
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(_APP_PY, default_timeout=120)
    at.secrets["GEMINI_API_KEY"] = FAKE_KEY
    at.session_state["auth_ok"] = True
    for k, v in (state or {}).items():
        at.session_state[k] = v
    return at


def test_seteuk_result_shows_fact_lock_and_polish_summary():
    note = "어미 자동 다양화 적용됨 (같은 어미 5→2회 · AI 티 점수 46→22)"
    at = _app({"draft_text": "학급 회의에서 규칙을 정리함.", "draft_polish_note": note})

    def go():
        at.run()
        next(r for r in at.radio if MODE_DRAFT in r.options).set_value(MODE_DRAFT).run()

    _in_root(go)
    assert not at.exception
    t = _texts(at)
    assert UI_PHRASE in t and "사실과 맞는지 확인하세요" in t
    assert "같은 어미 5→2회" in t and "46→22" in t
    assert gemini.AI_DRAFT_NOTICE in t  # 기존 경고 유지


def test_activity_result_shows_fact_lock(monkeypatch):
    good = "학급 회의에서 청소 당번 규칙 초안을 맡아 의견을 모음. 요일별 시범 운영을 제안했고 2주 뒤 다시 논의함."

    def fake_gen(section, inputs, major, style_examples, api_key, mask_map, *a, **k):
        return {
            "text": good,
            "repaired": False,
            "violations": [],
            "check": {},
            "ai_tell": {},
            "notice": gemini.ACTIVITY_AI_NOTICE,
            "endings_note": "어미 자동 다양화 적용됨 (같은 어미 4→1회 · AI 티 점수 40→18)",
        }

    monkeypatch.setattr(gemini, "generate_activity_draft_masked", fake_gen)
    at = _app()

    def go():
        at.run()
        next(r for r in at.radio if MODE_DRAFT in r.options).set_value(MODE_DRAFT).run()
        at.radio(key="act_sec_choice").set_value("자율·자치활동").run()
        at.text_area(key="act_sec_in_autonomy_activities").set_value("학급 회의에서 청소 당번 규칙을 정리함.").run()
        next(b for b in at.button if "초안 생성" in str(b.label)).click().run()

    _in_root(go)
    assert not at.exception
    t = _texts(at)
    assert UI_PHRASE in t
    assert "40→18" in t
    assert "p.19" in t  # ACTIVITY_AI_NOTICE 유지
