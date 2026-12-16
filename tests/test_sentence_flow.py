# -*- coding: utf-8 -*-
"""나열식('~함. ~함. ~함.') 방지: [문장 구성 원칙] 프롬프트 반영, '짧은 문장 나열' 점검,
needs_polish·validate_polish 반영, '🔗 문장 이어 다듬기' 버튼(mock — 실제 API 호출 없음)."""
import os

import pytest

from core import gemini
from core.aitell import LIST_SHORT_CHARS, ai_tell_report, list_style_metrics
from core.appkit import MODE_DRAFT
from core.endings import change_summary, needs_polish, validate_polish

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_APP_PY = os.path.join(ROOT, "app.py")
FAKE_KEY = "test-" + "not-a-real-key"
FLOW_HEAD = "[문장 구성 원칙 "

# 짧은 단문 나열(끝말은 섞여 있어 '어미 몰림'에는 걸리지 않음)
LISTY = "실험을 함. 결과를 기록했음. 그래프를 그림. 오차를 분석함. 보고서를 씀."
# 같은 사실을 연결 어미로 이은 글
MERGED = "실험을 하고 결과를 기록했음. 그래프를 그린 뒤 오차를 분석하며 보고서를 씀."
FLOWING = (
    "산화 환원 반응의 속도를 비교하기 위해 농도를 달리한 용액을 준비하고 색 변화가 나타나는 시간을 측정함. "
    "측정값을 그래프로 정리한 뒤 농도가 높을수록 반응이 빨라지는 경향을 확인하였음. "
    "예상과 다른 값이 나온 구간은 온도 차이를 원인으로 보고 실험을 다시 설계함."
)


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


def _kinds(text):
    return {f["kind"] for f in ai_tell_report(text)["findings"]}


# ── 1. 원칙 문구 ──
def test_flow_rules_wording():
    r = gemini.SENTENCE_FLOW_RULES
    assert r.startswith(FLOW_HEAD)
    for kw in ("목적→방법→결과", "연결 어미", f"{LIST_SHORT_CHARS}자 이하 단문", "~하고, ~하며, ~한 뒤",
               "되풀이하지 않고", "명사형", "문장 수를 늘리지 말고", "입력에 없는 목적·결과는 만들지 않는다"):
        assert kw in r, kw
    assert "사실 고정" in r  # 사실 고정 우선 명시
    assert len(r.splitlines()) <= 7  # 토큰 비용 억제


def test_flow_rules_in_all_system_prompts():
    for name in ("DRAFT_SYSTEM_PROMPT", "ADJUST_SYSTEM_PROMPT", "ENRICH_SYSTEM_PROMPT", "POLISH_SYSTEM_PROMPT"):
        sp = getattr(gemini, name)
        assert sp.count(FLOW_HEAD) == 1, name
        # 종결 원칙과 함께 쓴다(명사형 종결 유지)
        assert "[종결 어미 원칙" in sp, name
        # 사실 고정·입력 취급 원칙은 그대로
        assert "[입력 자료 취급 원칙]" in sp, name
    assert gemini.FACT_LOCK_RULE in gemini.DRAFT_SYSTEM_PROMPT
    assert gemini.POLISH_FACT_LOCK_RULE in gemini.POLISH_SYSTEM_PROMPT


def test_listing_wording_removed_from_adjust():
    for sp in (gemini.ADJUST_SYSTEM_PROMPT, gemini.ENRICH_SYSTEM_PROMPT):
        assert "개조식 명사형 어미와 문장 순서를 최대한 유지" not in sp
        assert "명사형" in sp and "이어 쓰되" in sp
        assert "새로운 사실" in sp  # 사실 추가 금지는 그대로
    assert "문장 수를 늘리기보다 기존 문장 안의 절" in gemini.ENRICH_SYSTEM_PROMPT


@pytest.mark.parametrize("section", ["autonomy", "club", "career", "behavior"])
def test_activity_prompt_has_flow(section):
    sp = gemini.build_activity_system_prompt(section)
    assert sp.count(FLOW_HEAD) == 1
    assert sp.index(FLOW_HEAD) < sp.index(gemini.ENDING_RULES)
    assert "[사실 고정" in sp


def test_self_club_prompt_skips_flow():
    from core.activities import CLUB_TYPE_SELF

    sp = gemini.build_activity_system_prompt("club", {"club_type": CLUB_TYPE_SELF})
    assert FLOW_HEAD not in sp and "[자율동아리 특칙]" in sp


def test_seteuk_and_refine_send_flow(fake):
    fake["outputs"] = ["자료를 정리함.", "자료를 정리함."]
    gemini.generate_draft_with_gemini("정보", "", "수행평가로 자료를 정리함.", "", 500, "k")
    gemini.refine_draft_with_gemini("자료를 정리함.", "짧게", 300, "k")
    assert all(FLOW_HEAD in sys_ for sys_, _p in fake["calls"])


def test_activity_refine_sends_flow(fake):
    fake["outputs"] = ["학급 회의에서 규칙을 정리함."]
    gemini.refine_draft_with_gemini("학급 회의에서 규칙을 정리함.", "짧게", 300, "k", section="behavior")
    assert FLOW_HEAD in fake["calls"][0][0]


@pytest.mark.parametrize("enrich", [False, True])
def test_adjust_sends_flow(fake, enrich):
    fake["outputs"] = ["자료를 정리하고 발표함."]
    gemini.adjust_length_with_gemini("자료를 정리함.", 12, "k", retry=False, enrich=enrich)
    assert FLOW_HEAD in fake["calls"][0][0]


# ── 2. 점검: 짧은 문장 나열 ──
def test_list_style_flagged():
    rep = ai_tell_report(LISTY)
    f = next(x for x in rep["findings"] if x["kind"] == "list_style")
    assert f["title"] == "짧은 문장 나열"
    assert "이어" in f["hint"] and "~하고" in f["hint"]
    assert "5문장" in f["detail"]


def test_flowing_not_flagged():
    assert "list_style" not in _kinds(FLOWING)
    assert "list_style" not in _kinds(MERGED)


def test_short_run_flagged_even_with_few_sentences():
    text = FLOWING.split(". ")[0] + ". 결과를 기록함. 그래프를 그림. 오차를 분석함."
    m = list_style_metrics(text)
    assert m["n"] == 4 and m["run"] == 3
    assert "list_style" in _kinds(text)


def test_short_sentences_with_connective_not_counted():
    text = "자료를 찾고 정리함. 표를 만든 뒤 비교함. 원인을 묻고 고침. 결과를 발표함."
    m = list_style_metrics(text)
    assert m["run"] <= 2
    assert "list_style" not in _kinds(text)


def test_needs_polish_reflects_list_style():
    # 점수 기준을 끄고(min_score 크게) 나열식 하나만으로 대상이 되는지 본다.
    assert needs_polish(LISTY, min_score=101)
    assert not needs_polish(MERGED, min_score=101)


# ── 3. 검증: 문장 합치기 허용, 사실 바뀜 거부 ──
def test_validate_allows_merging():
    v = validate_polish(LISTY, MERGED)
    assert v["ok"], v["reasons"]
    s = change_summary(v)
    assert "문장 5→2개" in s and "AI 티 점수" in s


def test_validate_rejects_fact_change_when_merging():
    v = validate_polish(LISTY, "실험을 3회 하고 결과를 기록했음. 그래프를 그린 뒤 오차를 분석하며 보고서를 씀.")
    assert not v["ok"]
    assert any("숫자" in r for r in v["reasons"])
    before = "실험을 2회 함. 결과를 기록했음. 그래프를 그림. 오차를 분석함. 보고서를 씀."
    v = validate_polish(before, MERGED)
    assert not v["ok"] and any("빠짐" in r for r in v["reasons"])


def test_change_summary_omits_unchanged_sentence_count():
    v = validate_polish(LISTY, MERGED)
    v["after_stats"] = dict(v["before_stats"])
    assert not change_summary(v).startswith("문장")


# ── 4. 다듬기 요청문·결과 안내 ──
def test_polish_prompt_flags_listing():
    p = gemini._polish_prompt(LISTY, 500)
    assert "[짧은 문장 나열" in p and "문장 수가 줄어도 되며" in p
    assert "[짧은 문장 나열" not in gemini._polish_prompt(FLOWING, 500)


def test_polish_natural_merges_and_reports(fake):
    fake["outputs"] = [MERGED]
    res = gemini.polish_natural(LISTY, "k", limit_chars=500)
    assert res["changed"] and res["text"] == MERGED
    assert "문장 5→2개" in res["note"]
    assert FLOW_HEAD in fake["calls"][0][0]


def test_auto_polish_targets_listing(fake):
    fake["outputs"] = [MERGED]
    res = gemini.auto_polish_text(LISTY, "k", limit_chars=500)
    assert res["calls"] == 1 and res["changed"]


# ── 5. 화면: 버튼 라벨·위치 ──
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


def _btns(at, text):
    return [b for b in at.button if text in str(b.label)]


def _ack_all(at):
    for cb in at.checkbox:
        if "이대로 AI에 보냅니다" in str(cb.label) and not cb.value:
            cb.check()
    at.run()


def _outside_more_fix(at, text) -> bool:
    """버튼이 접힌 '🛠️ 더 고치기' 펼침 밖에 있는가."""
    inside = [b for e in at.expander if "더 고치기" in str(e.label) for b in e.button]
    return any(text in str(b.label) for b in at.button) and not any(text in str(b.label) for b in inside)


def _fake_polish(calls, out=MERGED):
    def f(text, api_key, *, limit_chars=None, custom_words=None, mask_map=None, **kw):
        calls.append(text)
        return {
            "text": out, "changed": True, "before_stats": {}, "after_stats": {},
            "note": "어미 자동 다양화 적용됨 (문장 5→2개 · AI 티 점수 32→0)", "calls": 1, "reasons": [],
        }

    return f


def test_label_and_help():
    import ast

    src = open(_APP_PY, encoding="utf-8").read()
    tree = ast.parse(src)
    vals = {
        t.id: n.value for n in tree.body if isinstance(n, ast.Assign)
        for t in n.targets if isinstance(t, ast.Name) and t.id in ("POLISH_BUTTON_LABEL", "POLISH_BUTTON_HELP")
    }
    label = ast.literal_eval(vals["POLISH_BUTTON_LABEL"])
    assert "문장 이어 다듬기" in label and "이음구" in label and "어미" in label
    help_ = ast.literal_eval(vals["POLISH_BUTTON_HELP"])
    assert "사실" in help_ and "되돌리기" in help_ and "~하고" in help_


def test_seteuk_button_visible_and_works(make_app, monkeypatch):
    monkeypatch.setattr(gemini, "generate_draft_with_gemini", lambda *a, **k: LISTY)
    calls = []
    monkeypatch.setattr(gemini, "polish_natural", _fake_polish(calls))
    at = make_app()

    def go(at):
        at.toggle(key="auto_polish").set_value(False).run()
        mode = next(r for r in at.radio if MODE_DRAFT in r.options)
        mode.set_value(MODE_DRAFT).run()
        at.text_area(key="performance_text").input("실험 결과를 정리함.").run()
        _ack_all(at)
        next(b for b in at.button if "초안 생성" in str(b.label)).click().run()
        assert _outside_more_fix(at, "문장 이어 다듬기")
        # 나열식 점검이 고칠 곳에 쉬운 말로 뜬다
        assert any("짧은 문장이 줄줄이" in str(w.value) for w in at.warning)
        _btns(at, "문장 이어 다듬기")[0].click().run()

    _in_root(lambda: go(at))
    assert not at.exception
    assert calls == [LISTY] and at.session_state["draft_text"] == MERGED
    assert "문장 5→2개" in " ".join(str(c.value) for c in at.caption)


def test_activity_button_visible(make_app, monkeypatch):
    monkeypatch.setattr(
        gemini,
        "generate_activity_draft_masked",
        lambda *a, **k: {"text": LISTY, "repaired": False, "violations": [], "notice": "안내 p.19",
                         "endings_diversified": False, "endings_note": ""},
    )
    at = make_app()

    def go(at):
        mode = next(r for r in at.radio if MODE_DRAFT in r.options)
        mode.set_value(MODE_DRAFT).run()
        at.radio(key="act_sec_choice").set_value("행동특성 및 종합의견").run()
        ta = next(t for t in at.text_area if str(t.key or "").startswith("act_sec_in_behavior_"))
        ta.set_value("학급 회의에서 청소 당번 규칙을 정리함.").run()
        next(b for b in at.button if "초안 생성" in str(b.label)).click().run()

    _in_root(lambda: go(at))
    assert not at.exception
    assert _outside_more_fix(at, "문장 이어 다듬기")


def test_batch_item_polish_and_undo(make_app, monkeypatch):
    monkeypatch.setattr(gemini, "generate_draft_with_gemini", lambda *a, **k: LISTY)
    calls = []
    monkeypatch.setattr(gemini, "polish_natural", _fake_polish(calls))
    at = make_app()

    def go(at):
        at.toggle(key="auto_polish").set_value(False).run()
        mode = next(r for r in at.radio if MODE_DRAFT in r.options)
        mode.set_value(MODE_DRAFT).run()
        at.text_area(key="performance_text").input("잔반 데이터를 분석함.").run()
        at.file_uploader(key="eval_files").set_value(
            [("a.txt", "자기평가 a".encode(), "text/plain"), ("b.txt", "자기평가 b".encode(), "text/plain")]
        ).run()
        _ack_all(at)
        next(b for b in at.button if "초안 생성" in str(b.label)).click().run()
        assert len(_btns(at, "문장 이어 다듬기")) == 2
        _btns(at, "문장 이어 다듬기")[0].click().run()

    _in_root(lambda: go(at))
    assert not at.exception
    assert calls == [LISTY]
    drafts = [b["draft"] for b in at.session_state["batch_drafts"]]
    assert drafts.count(MERGED) == 1 and drafts.count(LISTY) == 1
    polished = next(b for b in at.session_state["batch_drafts"] if b["draft"] == MERGED)

    _in_root(lambda: at.button(key=f"batch_pol_undo_{polished['name']}").click().run())
    assert not at.exception
    assert [b["draft"] for b in at.session_state["batch_drafts"]] == [LISTY, LISTY]


# ── 6. 대표 샘플: 나열식·어미 중복은 지적, 문장식은 통과 ──
from core.aitell import link_form_counts  # noqa: E402
from core.endings import ending_variety_reason  # noqa: E402

LISTY_SAMPLES = [
    # 세특: 단문 나열 + 「~함」 몰림
    "수행평가에서 탐구 주제를 정함. 관련 자료를 조사함. 실험을 설계함. 결과를 정리함. 발표를 진행함.",
    # 세특: 끝말은 섞였지만 단문 나열
    "실험을 함. 결과를 기록했음. 그래프를 그림. 오차를 분석함. 보고서를 씀.",
    # 자율: 회의 활동 나열
    "학급 회의에 참여함. 규칙 초안을 정리함. 설문을 만듦. 의견을 모음. 시범 운영을 제안함. 일정을 관리함.",
    # 동아리: 짧은 문장 연속
    "동아리에서 실험 도구를 관리함. 부원에게 사용법을 설명함. 안전 수칙을 만듦. 점검표를 붙임.",
    # 진로: 이음 없이 끊김 + 같은 끝말 이웃
    "진로 탐색 활동에 참여함. 관심 분야 자료를 찾음. 직업 정보를 비교함. 계획서를 작성함. 발표함.",
    # 행특: 덕목 나열식
    "맡은 일을 끝까지 함. 친구를 잘 도움. 수업 준비를 성실히 함. 청소 당번을 챙김. 학급 일에 앞장섬.",
]
FLOW_SAMPLES = [
    FLOWING,
    "학급 회의에서 청소 당번 규칙 초안을 맡아 반 전체 의견을 설문으로 모은 뒤 세 가지 안으로 정리하였음. "
    "의견이 갈리자 요일별 시범 운영을 제안하고 두 주 동안의 결과를 다시 논의하도록 일정을 챙김. "
    "처음 발표를 망설이던 모습에서 벗어나 2학기 회의는 직접 진행을 맡기도 함.",
    "동아리 실험 도구를 관리하기 위해 사용 기록표를 만들고 부원에게 사용법을 설명함. "
    "깨진 비커가 나온 뒤에는 안전 수칙을 고쳐 실험실 입구에 붙이고 매주 점검을 맡았음.",
]


@pytest.mark.parametrize("text", LISTY_SAMPLES)
def test_listy_samples_flagged(text):
    kinds = _kinds(text)
    assert "list_style" in kinds
    assert needs_polish(text)  # 자동 다듬기 대상


@pytest.mark.parametrize("text", FLOW_SAMPLES)
def test_flow_samples_pass(text):
    kinds = _kinds(text)
    assert "list_style" not in kinds and "repeated_link" not in kinds
    assert ending_variety_reason(text) == ""
    assert not needs_polish(text)


def test_slight_ending_repeat_triggers_auto_polish():
    # 문장은 이어져 있어도 이웃 두 문장이 같은 끝말(「~함」)이면 자동 다듬기 대상
    text = (
        "도구 사용 기록표를 만들기 위해 부원과 항목을 정하고 양식을 정리함. "
        "깨진 비커가 나온 뒤에는 안전 수칙을 고쳐 실험실 입구에 붙여 둠. "
        "매주 금요일에는 도구 상태를 확인하고 부족한 물품 목록을 담당 교사에게 전달함. "
        "점검 결과는 동아리 게시판에 올려 부원과 함께 확인함."
    )
    assert "연달아" in ending_variety_reason(text)
    assert needs_polish(text)


def test_repeated_link_flagged():
    text = (
        "자료를 찾으며 주제를 좁히고 실험 계획을 세움. 측정값을 기록하며 오차를 줄일 방법을 찾았음. "
        "결과를 비교하며 원인을 분석함. 발표 자료를 만들며 질문을 예상하였음."
    )
    assert link_form_counts(text)["~하며"] == 4
    f = next(x for x in ai_tell_report(text)["findings"] if x["kind"] == "repeated_link")
    assert "~하며" in f["detail"] and "돌려 쓰기" in f["hint"]
    assert needs_polish(text, min_score=101)


def test_validate_rejects_variety_not_improved():
    before = "실험을 진행함. 결과를 확인함. 보고서를 씀."
    v = validate_polish(before, "실험을 다시 진행함. 결과를 다시 확인함. 보고서를 씀.")
    assert not v["ok"]
