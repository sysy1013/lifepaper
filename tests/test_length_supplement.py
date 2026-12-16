# -*- coding: utf-8 -*-
"""늘리기가 한 글자도 못 늘던 문제(화학I 두 문장 입력) 회귀 + 보충 질문 칸.

1) 가드: 현실적인 풀어쓰기('관찰하여', '되짚어')는 통과, 새 숫자·성과·변화 서사·근거 없는
   수식어는 탈락. 수식어만 섞인 결과는 그 낱말만 지워 살린다(repair).
2) 안내문: 변화 0/미미 → '더 늘릴 수 없었어요', 조금 → 'N자까지 늘렸어요', 충분 → 성공 줄.
3) 보충 질문 칸: 노출 조건, 채운 칸만 재생성에 전달, 게이트 우회 없음·마스킹 경유, 새 학생에서 삭제.
Gemini 호출은 모두 가짜 — 실제 API는 부르지 않는다.
"""
import os

import pytest

from core import gemini
from core.appkit import MODE_DRAFT
from core.endings import length_guard_reason
from core.length import (
    UNIT_BYTES,
    UNIT_CHARS,
    adjust_to_target,
    expand_gain_small,
    short_input_tip,
    strip_ungrounded_modifiers,
)

SRC = (
    "산과 염기의 중화 반응 실험에서 지시약 색 변화로 당량점을 찾고 오차 원인을 분석함. "
    "실험 결과를 친구들에게 설명하며 역할을 나눠 자료를 정리함."
)
DRAFT = (
    "산과 염기의 중화 반응 실험에서 지시약의 색 변화를 관찰하여 당량점을 찾고 실험 오차의 "
    "원인을 분석함. 실험 결과를 친구들에게 설명하며 역할을 나누어 자료를 정리함."
)
# 현실적인 풀어쓰기(입력 안의 사실만)
PLAIN = (
    "산과 염기의 중화 반응 실험에서 지시약을 넣은 용액의 색 변화를 관찰하여 당량점을 찾음. "
    "이어 실험 과정을 되짚어 오차가 생긴 원인을 분석함. 실험 결과를 친구들에게 설명하며 "
    "모둠 안에서 역할을 나누어 자료를 정리함."
)
# 풀어쓰기 + 근거 없는 수식어 두 개 (예전에는 결과 전체가 버려져 0자 증가)
WITH_MODS = (
    "산과 염기의 중화 반응 실험에서 지시약을 넣은 용액의 색 변화를 관찰하여 당량점을 정확히 찾음. "
    "이어 실험 과정을 되짚어 오차가 생긴 원인을 구체적으로 분석함. 실험 결과를 친구들에게 설명하며 "
    "모둠 안에서 역할을 나누어 자료를 정리함."
)


def _guard(after):
    return length_guard_reason(DRAFT, after, SRC)


def _repair(after):
    return strip_ungrounded_modifiers(after, DRAFT + "\n" + SRC)


# ── 1) 가드: 현실 후보 ──
def test_guard_passes_realistic_paraphrase():
    assert _guard(PLAIN) == ""
    assert _guard(DRAFT.replace("관찰하여", "살펴보며")) == ""


# 풍부한 풀어쓰기(목적·과정 단계·탐구와 이어지는 지점, 새 사실 없음) — 가드 통과해야 함
RICH_PARAPHRASE = (
    "산과 염기가 만나 중화되는 지점을 직접 확인하려는 목적으로 중화 반응 실험에 참여함. "
    "용액에 지시약을 넣고 색 변화를 관찰한 뒤 색이 바뀌는 순간을 기준으로 당량점을 찾음. "
    "실험을 마친 뒤 과정을 처음부터 되짚으며 측정과 조작 단계에서 오차가 생긴 원인을 분석함. "
    "실험 결과를 친구들에게 설명하며 모둠 안에서 역할을 나누어 자료를 정리하고, "
    "이 과정을 화학 반응을 탐구하는 활동과 이어 정리함."
)


# 보충 질문 답(교사가 확인한 사실)이 더해진 입력 — 늘리기 상한이 그만큼 커진다.
SUPP_FACT = "결과·만든 것: 모둠 실험 보고서와 색 변화 관찰 기록표, 당량점 그래프"


def test_guard_passes_rich_purpose_process_paraphrase():
    # 입력 두 문장(공백 빼고 61자)으로 165자는 입력 대비 과도한 확장 → 탈락(라이브 회귀: 3배 늘리기)
    from core.endings import OVER_EXPAND_REASON

    assert _guard(RICH_PARAPHRASE).startswith(OVER_EXPAND_REASON)
    # 보충 답으로 입력이 늘면 같은 풀어쓰기가 통과(내용 자체는 새 사실 없음)
    assert length_guard_reason(DRAFT, RICH_PARAPHRASE, SRC + "\n" + SUPP_FACT) == ""


@pytest.mark.parametrize(
    "extra,word",
    [
        (" 두 번째 단계로 적정을 다시 함.", "숫자"),
        (" 담당 교수의 조언을 받아 보고서를 보완함.", "사실"),
        (" 꼼꼼히 기록함.", "수식어"),
    ],
)
def test_guard_still_blocks_rich_paraphrase_with_fabrication(extra, word):
    assert word in _guard(RICH_PARAPHRASE + extra)


@pytest.mark.parametrize(
    "cand,word",
    [
        (DRAFT + " 적정을 3회 반복함.", "숫자"),
        (DRAFT + " 교내 대회에서 수상함.", "사실"),
        ("처음에는 색 변화를 놓쳤으나 점차 당량점을 찾고 오차 원인을 분석함.", "수식어"),
        (DRAFT.replace("당량점을 찾고", "당량점을 정확히 찾고"), "수식어"),
    ],
)
def test_guard_still_rejects_fabrication(cand, word):
    assert word in _guard(cand)


def test_repair_strips_only_ungrounded_modifiers():
    fixed = _repair(WITH_MODS)
    assert "정확히" not in fixed and "구체적으로" not in fixed
    assert fixed == PLAIN.replace("당량점을 찾음", "당량점을 찾음")  # 나머지는 그대로
    assert _guard(fixed) == ""


@pytest.mark.parametrize(
    "cand",
    [
        "처음에는 색 변화를 놓쳤으나 점차 당량점을 찾고 오차 원인을 분석함.",  # 변화 서사는 못 살림
        DRAFT + " 적정을 3회 반복함.",  # 수식어 없음 → 그대로
    ],
)
def test_repair_leaves_unfixable(cand):
    assert _repair(cand) == cand


def test_repair_keeps_grounded_modifier():
    src = SRC + " 당량점을 정확히 찾음."
    cand = DRAFT.replace("당량점을 찾고", "당량점을 정확히 찾고")
    assert strip_ungrounded_modifiers(cand, DRAFT + "\n" + src) == cand


def test_adjust_salvages_modifier_candidate():
    """재현: 모델이 수식어 하나만 섞어도 예전엔 0자 증가 → 이제 그 낱말만 빼고 늘린다."""
    old = adjust_to_target(DRAFT, 500, UNIT_CHARS, lambda t, n: WITH_MODS, reject_fn=_guard)
    assert old["text"] == DRAFT and old["short"]
    new = adjust_to_target(
        DRAFT, 500, UNIT_CHARS, lambda t, n: WITH_MODS, reject_fn=_guard, repair_fn=_repair
    )
    assert new["text"] == PLAIN and new["short"] and not new["rejected"]
    # 숫자 지어낸 결과는 repair가 있어도 탈락
    bad = adjust_to_target(
        DRAFT, 500, UNIT_CHARS, lambda t, n: DRAFT + " 적정을 3회 반복함.",
        reject_fn=_guard, repair_fn=_repair,
    )
    assert bad["text"] == DRAFT and bad["rejected"]


# ── 2) 안내문 분기 ──
def test_tip_zero_small_gain():
    assert expand_gain_small(92, 92, UNIT_CHARS)
    assert expand_gain_small(92, 95, UNIT_CHARS)
    assert not expand_gain_small(92, 121, UNIT_CHARS)
    assert expand_gain_small(300, 310, UNIT_BYTES)
    zero = short_input_tip(92, UNIT_CHARS, 92)
    assert "더 늘릴 수 없었어요" in zero and "92자" in zero and "까지 늘렸어요" not in zero
    some = short_input_tip(121, UNIT_CHARS, 92)
    assert "121자까지 늘렸어요" in some and "없었어요" not in some
    # before 없으면 예전 문구(호환)
    assert "까지 늘렸어요" in short_input_tip(121, UNIT_CHARS)
    ask = short_input_tip(92, UNIT_CHARS, 92, ask_below=True)
    assert "아래 질문" in ask
    for t in (zero, some, ask):
        for bad in ("Gemini", "토큰", "AI 모델", "프롬프트"):
            assert bad not in t


# ── 3) AppTest: 보충 질문 칸 ──
_APP_PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKE_KEY = "test-" + "not-a-real-key"
SUPP = ["supp_draft_0", "supp_draft_1", "supp_draft_2"]
SUPP_BTN = "이 내용을 넣어 다시 만들기"
EXPAND_BTN = "목표 분량까지 늘리기"
RICH = (
    "진자의 주기를 측정하는 실험을 모둠별로 설계함. 실험 결과를 그래프로 정리하고 오차 원인을 분석함. "
    "실의 길이를 바꾸어 다섯 번 반복 측정함. 모둠 발표에서 측정 방법의 한계를 설명함. "
    "추의 질량은 주기와 관계가 없음을 표로 비교해 보임. 초시계 대신 영상 프레임으로 시간을 재는 방법을 제안함. "
    "보고서에 측정 조건과 변인 통제 과정을 적음. 발표 뒤 받은 질문을 정리해 보고서 끝에 덧붙임. "
    "후속으로 공기 저항의 영향을 조사하겠다고 계획서를 제출함. 모둠원과 역할을 나누어 기록과 분석을 맡음. "
    "측정값이 튀는 회차를 따로 표시하고 원인을 실의 흔들림으로 추정함. 진폭을 작게 유지해야 하는 이유를 "
    "교과서 식과 연결해 설명함. 다른 모둠의 결과와 비교하여 차이가 나는 까닭을 토의함. "
    "실험 장치를 고정하는 받침대를 직접 만들어 흔들림을 줄임."
)
RICH_DRAFT = "실험 결과를 그래프로 정리하고 오차 원인을 분석함."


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

    def make():
        def go():
            at = AppTest.from_file(_APP_PY, default_timeout=120)
            at.secrets["GEMINI_API_KEY"] = FAKE_KEY
            at.session_state["auth_ok"] = True
            at.run()
            return at

        return _in_root(go)

    return make


def _run(at, fn):
    return _in_root(lambda: fn(at))


def _btn(at, text):
    return next(b for b in at.button if text in str(b.label))


def _has_btn(at, text):
    return any(text in str(b.label) for b in at.button)


def _keys(at):
    return {t.key for t in at.text_input}


def _infos(at):
    return " ".join(str(i.value) for i in at.info)


REVIEW_TIP = "풀어 쓴 문장이 실제 활동과 맞는지 확인해 주세요"
ENRICH_BTN = "풍부하게 늘리기"


def _captions(at):
    return " ".join(str(c.value) for c in at.caption)


def _ack_all(at):
    for cb in at.checkbox:
        if "이대로 AI에 보냅니다" in str(cb.label) and not cb.value:
            cb.check()
    at.run()


def _setup(at, source=SRC, draft=DRAFT):
    mode = next(r for r in at.radio if MODE_DRAFT in r.options)
    mode.set_value(MODE_DRAFT).run()
    at.text_area(key="performance_text").input(source).run()
    at.session_state["draft_text"] = draft
    at.run()


def _fake_refine(seen):
    def fake(draft, feedback, target_len, api_key, context=None, **kw):
        seen.append({"draft": draft, "feedback": feedback, "kw": kw})
        return draft + " 페놀프탈레인 지시약으로 당량점을 찾은 과정을 실험 보고서로 정리함."

    return fake


def test_thin_input_shows_questions_and_one_primary(make_app):
    at = make_app()
    _run(at, _setup)
    assert not at.exception
    assert set(SUPP) <= _keys(at)
    assert _btn(at, SUPP_BTN).proto.type == "primary"
    assert _btn(at, EXPAND_BTN).proto.type != "primary"  # 주 버튼은 하나
    assert "아래 질문에 짧게 답해" in _infos(at)


def test_rich_input_no_questions_until_short(make_app, monkeypatch):
    calls = []
    small = RICH_DRAFT + " 실의 길이를 바꾸어 다섯 번 반복 측정함."
    monkeypatch.setattr(
        gemini, "adjust_length_with_gemini", lambda t, n, k, **kw: calls.append((n, kw)) or small
    )
    at = make_app()
    _run(at, lambda a: _setup(a, RICH, RICH_DRAFT))
    assert not set(SUPP) & _keys(at)
    assert _btn(at, EXPAND_BTN).proto.type == "primary"
    assert _btn(at, ENRICH_BTN).proto.type != "primary"  # 나란히, 주 버튼은 하나

    def go(at):
        _ack_all(at)
        _btn(at, EXPAND_BTN).click().run()

    _run(at, go)
    assert not at.exception
    assert at.session_state["draft_text"] == small
    infos = _infos(at)
    assert f"{len(small)}자까지 늘렸어요" in infos and "아래 질문" in infos  # 조금 늘어남
    assert set(SUPP) <= _keys(at)
    assert REVIEW_TIP not in _captions(at)  # 사실 그대로 늘리기엔 풍부 모드 안내 없음
    assert calls and not any(kw.get("enrich") for _n, kw in calls)  # 기본 버튼 = 엄격 모드


def test_zero_gain_says_could_not(make_app, monkeypatch):
    monkeypatch.setattr(
        gemini, "adjust_length_with_gemini", lambda t, n, k, **kw: DRAFT + " 적정을 3회 반복함."
    )
    at = make_app()

    def go(at):
        _setup(at)
        _ack_all(at)
        _btn(at, EXPAND_BTN).click().run()

    _run(at, go)
    assert not at.exception
    assert at.session_state["draft_text"] == DRAFT
    infos = _infos(at)
    assert "더 늘릴 수 없었어요" in infos and f"{len(DRAFT)}자" in infos
    assert "까지 늘렸어요" not in infos
    assert REVIEW_TIP not in _captions(at)  # 안 늘었으면 확인 안내 없음


def test_enrich_button_uses_enrich_mode_and_shows_tip(make_app, monkeypatch):
    seen = []
    rich = DRAFT + " 이 과정을 화학 반응을 탐구하는 활동과 이어 정리함."
    monkeypatch.setattr(
        gemini, "adjust_length_with_gemini",
        lambda t, n, k, **kw: seen.append((t, kw)) or rich,
    )
    at = make_app()

    def go(at):
        _setup(at)
        _ack_all(at)
        _btn(at, ENRICH_BTN).click().run()

    _run(at, go)
    assert not at.exception
    assert seen and all(kw.get("enrich") is True for _t, kw in seen)
    assert at.session_state["draft_text"] == rich
    assert REVIEW_TIP in _captions(at)


def test_enrich_button_same_guard(make_app, monkeypatch):
    """풍부 모드도 같은 가드: 새 숫자·성과를 지어낸 결과는 쓰지 않는다."""
    monkeypatch.setattr(
        gemini, "adjust_length_with_gemini",
        lambda t, n, k, **kw: DRAFT + " 교내 대회에서 적정을 3회 반복해 수상함.",
    )
    at = make_app()

    def go(at):
        _setup(at)
        _ack_all(at)
        _btn(at, ENRICH_BTN).click().run()

    _run(at, go)
    assert not at.exception
    assert at.session_state["draft_text"] == DRAFT
    assert REVIEW_TIP not in _captions(at)


def test_enrich_over_input_cap_skips_call_and_asks_questions(make_app, monkeypatch):
    """초안이 이미 입력 분량 상한(입력×2, 공백 제외)을 넘으면 AI를 부르지 않고 보충 질문으로 이끈다."""
    from core.length import THIN_INPUT_NOTE

    calls = []
    monkeypatch.setattr(
        gemini, "adjust_length_with_gemini", lambda t, n, k, **kw: calls.append(n) or t
    )
    thin_src = "중화 반응 실험에서 당량점을 찾음."
    at = make_app()

    def go(at):
        _setup(at, thin_src, DRAFT)
        _ack_all(at)
        _btn(at, ENRICH_BTN).click().run()

    _run(at, go)
    assert not at.exception
    assert calls == []  # 호출 없음
    assert at.session_state["draft_text"] == DRAFT
    assert THIN_INPUT_NOTE in " ".join(str(w.value) for w in at.warning)
    assert set(SUPP) <= _keys(at)


def test_enrich_button_respects_risk_gate(make_app):
    at = make_app()
    _run(at, _setup)
    assert _btn(at, ENRICH_BTN).disabled == _btn(at, EXPAND_BTN).disabled


def test_enough_gain_success_no_questions(make_app, monkeypatch):
    long_ok = ""
    for s in RICH.split(". "):  # 입력 안 문장만 이어 붙여 목표(500자) 범위에 맞춘다
        nxt = (long_ok + " " + s.rstrip(".") + ".").strip()
        if len(nxt) > 500:
            break
        long_ok = nxt
    assert len(long_ok) > 300
    monkeypatch.setattr(gemini, "adjust_length_with_gemini", lambda t, n, k, **kw: long_ok)
    at = make_app()

    def go(at):
        _setup(at, RICH, RICH_DRAFT)
        at.number_input(key="len_draft").set_value(len(long_ok) + 5).run()  # 결과가 목표 범위 안
        _ack_all(at)
        _btn(at, EXPAND_BTN).click().run()

    _run(at, go)
    assert not at.exception
    assert at.session_state["draft_text"] == long_ok
    assert any("✓" in str(s.value) for s in at.success)
    assert "늘릴 수 없었어요" not in _infos(at)
    assert not set(SUPP) & _keys(at)


def test_only_filled_answers_sent_masked_and_undo(make_app, monkeypatch):
    seen = []
    monkeypatch.setattr(gemini, "refine_draft_with_gemini", _fake_refine(seen))
    at = make_app()

    def go(at):
        at.text_area(key="mask_words_raw").input("봉다솜").run()
        _setup(at)
        at.text_input(key=SUPP[0]).input("페놀프탈레인 지시약").run()
        at.text_input(key=SUPP[2]).input("봉다솜이 친구 질문에 차근차근 답함").run()
        _ack_all(at)
        _btn(at, SUPP_BTN).click().run()

    _run(at, go)
    assert not at.exception
    assert len(seen) == 1
    fb = seen[0]["feedback"]
    assert "교사가 확인한 사실" in fb and "적힌 사실 밖은 지어내지 않는다" in fb
    assert "자료·주제: 페놀프탈레인 지시약" in fb
    assert "교사가 본 학생 모습" in fb
    assert "결과·만든 것" not in fb  # 빈 칸은 제외
    assert "봉다솜" not in fb and "봉다솜" not in seen[0]["draft"]  # 마스킹 경유
    assert "《비공개" in fb
    assert at.session_state["draft_text"].startswith(DRAFT)
    for k in SUPP:  # 반영 뒤 답은 지운다
        assert not at.session_state[k] if k in at.session_state else True
    _run(at, lambda a: a.button(key="undo_draft").click().run())
    assert at.session_state["draft_text"] == DRAFT


def test_empty_answers_no_call(make_app, monkeypatch):
    seen = []
    monkeypatch.setattr(gemini, "refine_draft_with_gemini", _fake_refine(seen))
    at = make_app()

    def go(at):
        _setup(at)
        _ack_all(at)
        _btn(at, SUPP_BTN).click().run()

    _run(at, go)
    assert not seen
    assert "한 칸 이상" in " ".join(str(w.value) for w in at.warning)


def test_gate_not_bypassed(make_app, monkeypatch):
    seen = []
    monkeypatch.setattr(gemini, "refine_draft_with_gemini", _fake_refine(seen))
    at = make_app()

    def go(at):
        _setup(at)
        _ack_all(at)
        assert not _btn(at, SUPP_BTN).disabled
        # 답에 새 위험 신호(지역명)가 생기면 다시 확인해야 누를 수 있다.
        at.text_input(key=SUPP[0]).input("수원시 장안구 하천 물").run()
        assert _btn(at, SUPP_BTN).disabled
        assert at.checkbox(key="risk_ack_supp_draft") is not None
        at.checkbox(key="risk_ack_supp_draft").check().run()
        assert not _btn(at, SUPP_BTN).disabled

    _run(at, go)
    assert not at.exception
    assert not seen


def test_new_student_clears_answers(make_app):
    at = make_app()

    def go(at):
        _setup(at)
        at.text_input(key=SUPP[1]).input("실험 보고서").run()
        assert at.session_state[SUPP[1]] == "실험 보고서"
        at.button(key="btn_new_student").click().run()

    _run(at, go)
    assert not at.exception
    assert SUPP[1] not in at.session_state or not at.session_state[SUPP[1]]


def test_answers_not_in_workfile_or_keep_keys():
    import ast

    src = open(_APP_PY, encoding="utf-8").read()
    tree = ast.parse(src)
    fn = next(
        n for n in ast.walk(tree)
        if isinstance(n, ast.FunctionDef) and n.name in ("new_student_keep_keys",)
    )
    assert "supp_" not in ast.get_source_segment(src, fn)
    snap = next(
        n for n in ast.walk(tree)
        if isinstance(n, ast.FunctionDef) and n.name == "collect_workfile_snapshot"
    )
    assert "supp_" not in ast.get_source_segment(src, snap)
    assert '"supp_' not in src.split("CLEAR_KEEP_KEYS = frozenset(")[1].split(")")[0]


# ── 창체·행특에도 같은 보충 칸(같은 재생성 경로: section 인자) ──
def test_activity_supplement(make_app, monkeypatch):
    seen = []
    monkeypatch.setattr(gemini, "refine_draft_with_gemini", _fake_refine(seen))
    at = make_app()
    short = "학급 회의에서 청소 당번 규칙을 정리함."

    def go(at):
        mode = next(r for r in at.radio if MODE_DRAFT in r.options)
        mode.set_value(MODE_DRAFT).run()
        at.radio(key="act_sec_choice").set_value("자율·자치활동").run()
        at.session_state["act_sec_draft_text_autonomy"] = short
        at.session_state["act_sec_meta_autonomy"] = {"inputs": {"activities": short}}
        at.run()
        keys = [f"supp_act_sec_autonomy_{i}" for i in range(3)]
        assert set(keys) <= _keys(at)
        at.text_input(key=keys[1]).input("규칙표").run()
        _ack_all(at)
        _btn(at, SUPP_BTN).click().run()

    _run(at, go)
    assert not at.exception
    assert len(seen) == 1 and seen[0]["kw"].get("section") == "autonomy"
    assert "결과·만든 것: 규칙표" in seen[0]["feedback"]
    assert "자료·주제" not in seen[0]["feedback"]


# ── 보충 답을 근거 자료로: '입력에 없는 수식어' 오경고 방지 (로컬 판정 전용) ──
GROUND = "supp_ground_ans"
ANS = "측정값 차이를 스스로 다시 확인함"


def _fake_refine_selfdirected(seen):
    def fake(draft, feedback, target_len, api_key, context=None, **kw):
        seen.append(feedback)
        return draft + " 측정값 차이를 스스로 다시 확인함."

    return fake


def _warn_text(at):
    return " ".join(str(w.value) for w in at.warning)


def _supp_run(at):
    at.text_input(key=SUPP[2]).input(ANS).run()
    _ack_all(at)
    _btn(at, SUPP_BTN).click().run()


def test_supplement_answer_grounds_modifier_warning(make_app, monkeypatch):
    seen = []
    monkeypatch.setattr(gemini, "refine_draft_with_gemini", _fake_refine_selfdirected(seen))
    at = make_app()

    def go(at):
        _setup(at)
        at.session_state["draft_context"] = {"performance": SRC}
        at.run()
        _supp_run(at)

    _run(at, go)
    assert not at.exception and seen
    assert "스스로" in at.session_state["draft_text"]
    assert "입력에 없는 수식어" not in _warn_text(at)
    key = "_supp_ground_draft"
    assert any(ANS in v for v in at.session_state[key])
    # 새 학생 → 누적 삭제
    _run(at, lambda a: a.button(key="btn_new_student").click().run())
    assert "_supp_ground_draft" not in at.session_state


def test_no_answer_keeps_modifier_warning(make_app):
    at = make_app()
    def go(a):
        _setup(a, SRC, DRAFT + " 측정값 차이를 스스로 다시 확인함.")
        a.session_state["draft_context"] = {"performance": SRC}
        a.run()

    _run(at, go)
    assert not at.exception
    assert "입력에 없는 수식어" in _warn_text(at) and "스스로" in _warn_text(at)


def test_activity_supplement_grounds_modifier(make_app, monkeypatch):
    seen = []
    monkeypatch.setattr(gemini, "refine_draft_with_gemini", _fake_refine_selfdirected(seen))
    at = make_app()
    short = "학급 회의에서 청소 당번 규칙을 정리함."

    def go(at):
        mode = next(r for r in at.radio if MODE_DRAFT in r.options)
        mode.set_value(MODE_DRAFT).run()
        at.radio(key="act_sec_choice").set_value("자율·자치활동").run()
        at.session_state["act_sec_draft_text_autonomy"] = short
        at.session_state["act_sec_meta_autonomy"] = {"inputs": {"activities": short}}
        at.run()
        at.text_input(key="supp_act_sec_autonomy_2").input(ANS).run()
        _ack_all(at)
        _btn(at, SUPP_BTN).click().run()

    _run(at, go)
    assert not at.exception and seen
    assert "스스로" in at.session_state["act_sec_draft_text_autonomy"]
    assert "입력에 없는 수식어" not in _warn_text(at)
    assert "_supp_ground_act_sec_autonomy" in at.session_state


def test_supp_ground_not_in_workfile_or_keep_keys():
    import ast

    src = open(_APP_PY, encoding="utf-8").read()
    tree = ast.parse(src)
    for name in ("new_student_keep_keys", "collect_workfile_snapshot"):
        fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)
        assert "_supp_ground" not in ast.get_source_segment(src, fn)
        assert "SUPP_GROUND" not in ast.get_source_segment(src, fn)
    assert "_supp_ground" not in src.split("CLEAR_KEEP_KEYS = frozenset(")[1].split(")")[0]
    assert "_supp_ground" not in src.split("PERSIST_PREFIXES =")[1].split("\n")[0]
