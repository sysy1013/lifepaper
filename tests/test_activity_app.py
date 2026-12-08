# -*- coding: utf-8 -*-
"""AppTest: 모드 2 '작성 영역'(자율·자치/동아리/진로/행특) 초안 화면.

Gemini 호출부는 모두 가짜로 바꿔 실제 API는 부르지 않는다.
"""
import os
_APP_PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")  # streamlit≥1.62: 상대경로는 호출 파일 기준

import pytest

from core.appkit import MODE_DRAFT

from core import gemini
from core.activities import CLUB_TYPE_SELF, CLUB_TYPE_SPORTS, SECTIONS, get_section
from core.rules import NEIS_LIMITS, normalize_neis_item

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKE_KEY = "test-" + "not-a-real-key"
ACT = "학급 회의에서 청소 당번 규칙을 정리하고 시범 운영을 제안함."
GOOD = (
    "학급 회의에서 청소 당번 규칙 초안을 맡아 의견을 모아 세 가지 안으로 정리함. "
    "의견이 갈리자 요일별 시범 운영을 제안했고 2주 뒤 다시 논의하도록 일정을 챙김."
)
BAD = "토익 900점을 받은 뒤 학급 회의에서 규칙을 정리함."


def _in_root(fn):
    old = os.getcwd()
    os.chdir(ROOT)
    try:
        return fn()
    finally:
        os.chdir(old)


@pytest.fixture
def make_app():
    pytest.importorskip("streamlit.testing.v1")
    from streamlit.testing.v1 import AppTest

    def make(key=FAKE_KEY, state=None):
        def go():
            at = AppTest.from_file(_APP_PY, default_timeout=120)
            at.secrets["GEMINI_API_KEY"] = key
            at.session_state["auth_ok"] = True
            for k, v in (state or {}).items():
                at.session_state[k] = v
            at.run()
            return at

        return _in_root(go)

    return make


def _run(at, fn):
    return _in_root(lambda: fn(at))


def _mode2(at):
    mode = next(r for r in at.radio if MODE_DRAFT in r.options)
    mode.set_value(MODE_DRAFT).run()


def _mode1(at):
    mode = next(r for r in at.radio if MODE_DRAFT in r.options)
    mode.set_value("🔍 기재 금지 표현 검토").run()


def _section(at, name):
    at.radio(key="act_sec_choice").set_value(name).run()


def _btn(at, text):
    return next(b for b in at.button if text in str(b.label))


def _texts(at) -> str:
    parts = []
    for coll in (at.warning, at.error, at.info, at.success, at.caption, at.markdown):
        parts += [str(x.value) for x in coll]
    parts += [str(e.label) for e in at.expander]
    return " ".join(parts)


# ── 한도 (2026 기재요령) ──
def test_limits_2026():
    assert NEIS_LIMITS["진로활동 (500자)"] == 500
    assert NEIS_LIMITS["행동특성 및 종합의견 (300자)"] == 300
    assert "진로활동 (700자)" not in NEIS_LIMITS
    assert normalize_neis_item("진로활동 (700자)") == "진로활동 (500자)"
    assert normalize_neis_item("행동특성 및 종합의견 (500자)") == "행동특성 및 종합의견 (300자)"
    assert normalize_neis_item("없는 항목") is None
    matched = set()
    for label, limit in NEIS_LIMITS.items():
        try:
            sec = get_section(label)
        except KeyError:
            continue
        matched.add(sec.key)
        assert limit == sec.limit_chars, label
    assert matched == set(SECTIONS)


def test_old_label_in_session_is_migrated(make_app):
    at = make_app(state={"neis_item": "진로활동 (700자)"})
    assert not at.exception
    assert at.selectbox(key="neis_item").value == "진로활동 (500자)"


# ── 영역 선택 ↔ 사이드바 동기화 + 폼 ──
@pytest.mark.parametrize("key", list(SECTIONS))
def test_each_section_renders_form(make_app, key):
    sec = SECTIONS[key]
    at = make_app()

    def go(at):
        _mode2(at)
        _section(at, sec.name)

    _run(at, go)
    assert not at.exception
    assert normalize_neis_item(at.session_state["neis_item"])
    assert NEIS_LIMITS[at.session_state["neis_item"]] == sec.limit_chars
    keys = {t.key for t in at.text_area}
    for f in sec.inputs:
        if f.key == "club_type":
            assert at.selectbox(key="act_sec_club_type") is not None
        else:
            assert f"act_sec_in_{key}_{f.key}" in keys
    labels = " ".join(str(e.label) for e in at.expander)
    assert "이 영역에서 쓰면 안 되는 것" in labels
    assert any(f"{sec.name} 초안 생성" in str(b.label) for b in at.button)


def test_review_item_change_switches_section_and_back(make_app):
    at = make_app()

    def go(at):
        _mode2(at)
        assert at.radio(key="act_sec_choice").value == "교과 세특"
        # 검토 화면에서 항목을 바꾸면 초안 화면 '작성 영역'이 따라온다(모드 전환에도 값 유지).
        _mode1(at)
        at.selectbox(key="neis_item").set_value("행동특성 및 종합의견 (300자)").run()
        _mode2(at)
        assert at.radio(key="act_sec_choice").value == "행동특성 및 종합의견"
        _section(at, "교과 세특")
        assert at.session_state["neis_item"].startswith("세특")
        _mode1(at)
        assert at.selectbox(key="neis_item").value.startswith("세특")
        _mode2(at)
        assert any("과목명" in str(t.label) for t in at.text_input)

    _run(at, go)
    assert not at.exception


def test_forbidden_panel_lists_page_refs(make_app):
    at = make_app()

    def go(at):
        _mode2(at)
        _section(at, "진로활동")

    _run(at, go)
    md = " ".join(str(m.value) for m in at.markdown)
    assert "p.18" in md and "p.80" in md and "부모" in md


# ── 검증 ──
def test_required_field_validation(make_app, monkeypatch):
    calls = []
    monkeypatch.setattr(
        gemini, "generate_activity_draft_masked", lambda *a, **k: calls.append(1)
    )
    at = make_app()

    def go(at):
        _mode2(at)
        _section(at, "자율·자치활동")
        _btn(at, "초안 생성").click().run()

    _run(at, go)
    assert not at.exception
    assert not calls
    assert "필수 입력 항목을 채워 주세요" in _texts(at)
    assert "활동 내용" in _texts(at)


def test_sports_club_not_allowed(make_app, monkeypatch):
    calls = []
    monkeypatch.setattr(
        gemini, "generate_activity_draft_masked", lambda *a, **k: calls.append(1)
    )
    at = make_app()

    def go(at):
        _mode2(at)
        _section(at, "동아리활동")
        at.selectbox(key="act_sec_club_type").set_value(CLUB_TYPE_SPORTS).run()

    _run(at, go)
    assert not at.exception
    errs = " ".join(str(e.value) for e in at.error)
    assert "학교스포츠클럽" in errs and "특기사항" in errs
    assert _btn(at, "동아리활동 초안 생성").disabled
    assert not calls


def test_self_club_30_chars_notice(make_app):
    at = make_app()

    def go(at):
        _mode2(at)
        _section(at, "동아리활동")
        at.selectbox(key="act_sec_club_type").set_value(CLUB_TYPE_SELF).run()

    _run(at, go)
    assert not at.exception
    assert "30자" in " ".join(str(i.value) for i in at.info)


def test_gate_blocks_when_risk(make_app, monkeypatch):
    calls = []
    monkeypatch.setattr(
        gemini, "generate_activity_draft_masked", lambda *a, **k: calls.append(1)
    )
    at = make_app()

    def go(at):
        _mode2(at)
        _section(at, "자율·자치활동")
        at.text_area(key="act_sec_in_autonomy_activities").set_value(
            "수원시 장안구 하천 정화 활동을 학급 회의에서 계획함."
        ).run()
        assert _btn(at, "초안 생성").disabled
        cb = next(c for c in at.checkbox if "이대로 AI에 보냅니다" in str(c.label))
        assert cb.key == "act_sec_risk_ack"
        cb.check().run()
        assert not _btn(at, "초안 생성").disabled

    _run(at, go)
    assert not at.exception


# ── 생성 성공 ──
def test_generation_success_shows_draft_check_aitell_notice(make_app, monkeypatch):
    seen = {}

    def fake(section, inputs, major, style_examples, api_key, mask_map, target_len=None, custom_words=None, auto_diversify=None, **kw):
        seen.update(section=section, inputs=dict(inputs), style=list(style_examples), auto=auto_diversify)
        return {
            "text": GOOD,
            "repaired": False,
            "violations": [],
            "check": {},
            "ai_tell": {},
            "notice": gemini.ACTIVITY_AI_NOTICE,
        }

    monkeypatch.setattr(gemini, "generate_activity_draft_masked", fake)
    at = make_app()

    def go(at):
        _mode2(at)
        _section(at, "자율·자치활동")
        at.text_area(key="act_sec_in_autonomy_activities").set_value(ACT).run()
        _btn(at, "초안 생성").click().run()

    _run(at, go)
    assert not at.exception
    assert seen["section"] == "autonomy" and seen["inputs"]["activities"] == ACT
    assert seen["style"]  # 합성 문체 예시 전달
    assert at.session_state["act_sec_draft_text_autonomy"] == GOOD
    assert at.text_area(key="act_sec_edit_autonomy").value == GOOD
    t = _texts(at)
    assert "p.19" in t  # ACTIVITY_AI_NOTICE
    assert "AI 티 점검 (참고)" in t
    assert "개조식 종결 점검" in t
    assert "한도 이내" in t
    metrics = " ".join(str(m.value) for m in at.metric)
    assert "/ 500자" in metrics and "/ 1,500B" in metrics
    assert any("다시 쓰기" in str(b.label) for b in at.button)


def test_edit_is_kept_and_rechecked(make_app, monkeypatch):
    monkeypatch.setattr(
        gemini,
        "generate_activity_draft_masked",
        lambda *a, **k: {"text": GOOD, "repaired": False, "violations": [], "notice": "안내 p.19"},
    )
    at = make_app()

    def go(at):
        _mode2(at)
        _section(at, "자율·자치활동")
        at.text_area(key="act_sec_in_autonomy_activities").set_value(ACT).run()
        _btn(at, "초안 생성").click().run()
        at.text_area(key="act_sec_edit_autonomy").set_value(BAD).run()

    _run(at, go)
    assert not at.exception
    assert at.session_state["act_sec_draft_text_autonomy"] == BAD
    assert "기재 금지 의심" in _texts(at)


def test_violating_mock_triggers_repair_and_violations(make_app, monkeypatch):
    outputs = iter([BAD, BAD])
    prompts = []
    monkeypatch.setattr(gemini, "_make_model", lambda *a, **k: object())

    def fake_text(model, prompt):
        prompts.append(prompt)
        return next(outputs)

    monkeypatch.setattr(gemini, "_gemini_text", fake_text)
    at = make_app()

    def go(at):
        _mode2(at)
        _section(at, "진로활동")
        at.text_area(key="act_sec_in_career_activities").set_value(
            "학교 진로 탐색 주간에 관심 직업의 하루 일과를 조사함."
        ).run()
        _btn(at, "초안 생성").click().run()

    _run(at, go)
    assert not at.exception
    assert len(prompts) == 2 and "1차 초안의 문제" in prompts[1]
    t = _texts(at)
    assert "1회 자동 수정" in t
    assert "자동 수정 후에도 남은 문제" in t
    assert "토익" in t


def test_generation_error_is_safe(make_app, monkeypatch):
    def boom(*a, **k):
        raise ConnectionError("network down")

    monkeypatch.setattr(gemini, "generate_activity_draft_masked", boom)
    at = make_app()

    def go(at):
        _mode2(at)
        _section(at, "행동특성 및 종합의견")
        at.text_area(key="act_sec_in_behavior_traits").set_value(
            "맡은 일을 미루지 않고 마감 전에 확인을 요청함."
        ).run()
        _btn(at, "초안 생성").click().run()

    _run(at, go)
    assert not at.exception
    assert "초안을 만들지 못했습니다" in " ".join(str(e.value) for e in at.error)
    assert "act_sec_draft_text_behavior" not in at.session_state


def test_refine_uses_feedback_and_undo(make_app, monkeypatch):
    monkeypatch.setattr(
        gemini,
        "generate_activity_draft_masked",
        lambda *a, **k: {"text": GOOD, "repaired": False, "violations": [], "notice": "p.19"},
    )
    got = {}

    def fake_refine(draft, feedback, target_len, api_key, context=None, **kw):
        got.update(feedback=feedback, target=target_len, ctx=context)
        return "고친 초안을 정리함."

    monkeypatch.setattr(gemini, "refine_draft_with_gemini", fake_refine)
    at = make_app()

    def go(at):
        _mode2(at)
        _section(at, "자율·자치활동")
        at.text_area(key="act_sec_in_autonomy_activities").set_value(ACT).run()
        _btn(at, "초안 생성").click().run()
        at.text_area(key="act_sec_feedback_autonomy").set_value("역할 변화가 드러나게").run()
        _btn(at, "다시 쓰기").click().run()

    _run(at, go)
    assert not at.exception
    assert at.session_state["act_sec_draft_text_autonomy"] == "고친 초안을 정리함."
    assert "역할 변화가 드러나게" in got["feedback"] and "p.18" in got["feedback"]
    assert got["ctx"]["category"] == "자율·자치활동" and ACT in got["ctx"]["observations"]
    assert got["target"] == 450

    def undo(at):
        _btn(at, "되돌리기").click().run()

    _run(at, undo)
    assert at.session_state["act_sec_draft_text_autonomy"] == GOOD


def test_mode1_shows_forbidden_panel_for_activity_item(make_app):
    at = make_app()

    def go(at):
        at.selectbox(key="neis_item").set_value("동아리활동 (500자)").run()

    _run(at, go)
    assert not at.exception
    assert "이 영역에서 쓰면 안 되는 것" in " ".join(str(e.label) for e in at.expander)


def test_item_and_unit_not_in_sidebar(make_app):
    """생기부 항목·분량 기준은 사이드바가 아니라 모드 화면(본문)에 있다."""
    at = make_app()
    side_keys = {w.key for w in list(at.sidebar.selectbox) + list(at.sidebar.radio)}
    assert "neis_item" not in side_keys and "len_unit" not in side_keys
    # 모드 1(기본): 본문에 항목 selectbox + 분량 기준 radio
    main_keys = {w.key for w in list(at.main.selectbox) + list(at.main.radio)}
    assert {"neis_item", "len_unit"} <= main_keys

    def go(at):
        at.radio(key="len_unit").set_value("NEIS 바이트 (한글 3B)").run()
        at.selectbox(key="neis_item").set_value("진로활동 (500자)").run()
        _mode2(at)

    _run(at, go)
    assert not at.exception
    side_keys = {w.key for w in list(at.sidebar.selectbox) + list(at.sidebar.radio)}
    assert "neis_item" not in side_keys and "len_unit" not in side_keys
    # 모드 2: '작성 영역' 옆 분량 기준(값 유지). 항목 selectbox는 작성 영역과 중복이라 없음.
    assert at.radio(key="len_unit").value.startswith("NEIS 바이트")
    assert any(r.key == "len_unit" for r in at.main.radio)
    assert at.radio(key="act_sec_choice").value == "진로활동"
    assert not any(s.key == "neis_item" for s in at.selectbox)
    assert "1,500B" in " ".join(str(c.value) for c in at.caption)
    # 사이드바 전역 설정은 그대로
    assert any(s.key == "model_choice" for s in at.sidebar.selectbox)
    assert any(t.key == "auto_polish" for t in at.sidebar.toggle)


def test_clear_all_session_clears_act_keys(make_app, monkeypatch):
    monkeypatch.setattr(
        gemini,
        "generate_activity_draft_masked",
        lambda *a, **k: {"text": GOOD, "repaired": False, "violations": [], "notice": "p.19"},
    )
    at = make_app()

    def go(at):
        _mode2(at)
        _section(at, "자율·자치활동")
        at.text_area(key="act_sec_in_autonomy_activities").set_value(ACT).run()
        _btn(at, "초안 생성").click().run()
        assert "act_sec_draft_text_autonomy" in at.session_state
        at.button(key="clear_all").click().run()

    _run(at, go)
    assert not at.exception
    for k in ("act_sec_draft_text_autonomy", "act_sec_meta_autonomy", "act_sec_edit_autonomy"):
        assert k not in at.session_state
    # 지운 뒤 기본 화면(검토 모드)으로 돌아가고, 다시 들어가도 입력란이 비어 있다.
    _run(at, _mode2)
    _run(at, lambda a: _section(a, "자율·자치활동"))
    assert at.text_area(key="act_sec_in_autonomy_activities").value == ""
