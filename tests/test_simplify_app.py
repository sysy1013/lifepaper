# -*- coding: utf-8 -*-
"""AppTest: 고령 교사 클릭 줄이기 1단계.

- 🧑‍🎓 새 학생: 입력·결과·위험 확인 체크를 지우고 설정은 남긴다 + 이전 학생 이름은 계속 가린다.
- 희망 진로/학과: 사이드바 → 본문 입력란 근처(key=major), 모드를 바꿔도 값 유지.
- 초안 세부 설정 접기, 결과 화면: 생성 1회로 신호등 + 📋 NEIS용 복사/다운로드(정리본) 노출.

Gemini 호출부는 모두 가짜 — 실제 API는 부르지 않는다.
"""
import os

import pytest

from core import gemini
from core.appkit import MODE_DRAFT, MODE_REVIEW

_APP_PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKE_KEY = "test-" + "not-a-real-key"
CLEAN = "진자의 주기를 측정하는 실험을 설계하고 결과를 그래프로 정리함. 오차 원인을 분석해 발표함."
ACT = "학급 회의에서 청소 당번 규칙을 정리하고 시범 운영을 제안함."
GOOD_ACT = (
    "학급 회의에서 청소 당번 규칙 초안을 맡아 의견을 모아 세 가지 안으로 정리함. "
    "의견이 갈리자 요일별 시범 운영을 제안했고 2주 뒤 다시 논의하도록 일정을 챙김."
)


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


def _mode(at, name):
    mode = next(r for r in at.radio if MODE_DRAFT in r.options)
    mode.set_value(name).run()


def _btn(at, text):
    return next(b for b in at.button if text in str(b.label))


def _ack_all(at):
    for cb in at.checkbox:
        if "이대로 AI에 보냅니다" in str(cb.label) and not cb.value:
            cb.check()
    at.run()


def _texts(at) -> str:
    parts = []
    for coll in (at.warning, at.error, at.info, at.success, at.caption, at.markdown):
        parts += [str(x.value) for x in coll]
    parts += [str(e.label) for e in at.expander]
    return " ".join(parts)


def _dl_labels(at) -> list[str]:
    return [str(b.proto.label) for b in at.get("download_button")]


def _no_polish(at):
    at.toggle(key="auto_polish").set_value(False).run()


# ── 1. 새 학생 ──
def test_new_student_clears_inputs_keeps_settings_and_masks_previous_name(make_app, monkeypatch):
    seen = []

    def fake_gen(subject, major, perf, *a, **k):
        seen.append((major, perf))
        return CLEAN

    monkeypatch.setattr(gemini, "generate_draft_with_gemini", fake_gen)
    at = make_app()

    def go(at):
        _no_polish(at)
        at.text_area(key="custom_words_raw").input("한빛축제").run()
        at.text_area(key="mask_words_raw").input("홍길동").run()
        _mode(at, MODE_DRAFT)
        at.text_input(key="major").input("통계학과").run()
        at.text_area(key="performance_text").input("홍길동이 진자 실험을 함.").run()
        at.text_area(key="observations_text").input("발표를 잘함").run()
        _ack_all(at)
        _btn(at, "초안 생성").click().run()
        assert at.session_state["draft_text"] == CLEAN
        # 위험 확인 체크를 해 둔 상태를 만든다(새 학생 뒤엔 풀려야 함).
        at.session_state["risk_ack_draft"] = True
        at.run()
        _btn(at, "새 학생").click().run()

    _run(at, go)
    assert not at.exception
    ss = at.session_state
    # 지울 것: 입력·진로·결과·위험 확인 체크·가릴 단어(→ 명단 이름으로 이관)
    for k in ("draft_text", "risk_ack_draft", "draft_context"):
        assert k not in ss, k
    assert (at.text_area(key="performance_text").value or "") == ""
    assert (at.text_area(key="observations_text").value or "") == ""
    assert (at.text_input(key="major").value or "") == ""
    assert (at.text_area(key="mask_words_raw").value or "") == ""
    # 남길 것: 설정·금칙어·모드
    assert at.text_area(key="custom_words_raw").value == "한빛축제"
    assert at.toggle(key="auto_polish").value is False
    assert any(MODE_DRAFT == r.value for r in at.radio if MODE_DRAFT in r.options)
    # 불변식: 이전 학생 이름은 계속 가린다.
    assert "홍길동" in (ss["_roster_mask_names"] or [])
    assert "새 학생을 쓸 준비가 되었습니다" in _texts(at)

    # 새 학생 글에 이전 학생 이름이 섞여도 가려서 보낸다.
    def go2(at):
        at.text_area(key="performance_text").input("홍길동과 같은 모둠에서 실험함.").run()
        _ack_all(at)
        _btn(at, "초안 생성").click().run()

    _run(at, go2)
    assert not at.exception
    assert len(seen) == 2
    assert seen[0][0] == "통계학과" and seen[1][0] == ""
    assert "홍길동" not in seen[1][1] and "비공개" in seen[1][1]


def test_new_student_button_hidden_in_guide_mode(make_app):
    at = make_app()
    assert any("새 학생" in str(b.label) for b in at.button)
    from core.appkit import MODE_GUIDE

    _run(at, lambda a: _mode(a, MODE_GUIDE))
    assert not at.exception
    assert not any("새 학생" in str(b.label) for b in at.button)


# ── 2. 희망 진로/학과: 본문으로 이동 + 모드 전환 뒤 유지 ──
def test_major_moved_from_sidebar_and_persists_across_modes(make_app, monkeypatch):
    at = make_app()
    assert not any(t.key == "major" for t in at.sidebar.text_input)

    def go(at):
        _mode(at, MODE_DRAFT)
        at.text_input(key="major").input("간호학과").run()
        _mode(at, MODE_REVIEW)
        assert at.text_input(key="major").value == "간호학과"
        from core.appkit import MODE_GUIDE

        _mode(at, MODE_GUIDE)
        _mode(at, MODE_DRAFT)

    _run(at, go)
    assert not at.exception
    assert at.text_input(key="major").value == "간호학과"


def test_major_still_goes_through_gate_and_mask(make_app, monkeypatch):
    """진로 칸에 적은 이름도 다른 입력과 같이 가려서 보낸다(불변식: masked_ctx·게이트에 major 포함)."""
    seen = []
    monkeypatch.setattr(
        gemini, "generate_draft_with_gemini",
        lambda subject, major, perf, *a, **k: seen.append(major) or CLEAN,
    )
    at = make_app()

    def go(at):
        _no_polish(at)
        at.text_area(key="mask_words_raw").input("김철수").run()
        _mode(at, MODE_DRAFT)
        at.text_input(key="major").input("김철수 희망 의예과").run()
        at.text_area(key="performance_text").input("실험 결과를 정리함.").run()
        _ack_all(at)
        _btn(at, "초안 생성").click().run()

    _run(at, go)
    assert not at.exception
    assert seen and "김철수" not in seen[0] and "비공개" in seen[0]


# ── 3. 세부 설정 접기 ──
def test_draft_settings_folded_with_same_defaults(make_app):
    at = make_app()
    _run(at, lambda a: _mode(a, MODE_DRAFT))
    assert not at.exception
    labels = [str(e.label) for e in at.expander]
    assert any("세부 설정" in x for x in labels)
    # 접어도 위젯은 그려지고 기본값은 그대로다.
    assert at.toggle(key="dual_draft").value is False
    assert (at.text_area(key="prev_year_text").value or "") == ""
    sl = next(s for s in at.slider if "최대 분량" in str(s.label))
    assert sl.value == 500
    # 필수 입력은 접지 않는다.
    assert at.text_input(key="draft_subject") is not None
    assert at.text_area(key="performance_text") is not None


# ── 4. 결과 화면: 생성 1회로 신호등 + 주 버튼 ──
def test_seteuk_one_click_shows_signal_and_neis_button(make_app, monkeypatch):
    monkeypatch.setattr(
        gemini, "generate_draft_with_gemini", lambda *a, **k: CLEAN + ""
    )
    at = make_app()

    def go(at):
        _no_polish(at)
        _mode(at, MODE_DRAFT)
        at.text_area(key="performance_text").input(CLEAN).run()
        _ack_all(at)
        _btn(at, "초안 생성").click().run()

    _run(at, go)
    assert not at.exception
    sig = [str(x.value) for x in at.success] + [str(x.value) for x in at.warning]
    assert any("자동 점검 통과" in s or "고칠 곳" in s for s in sig)
    assert not any("안전합니다" in s for s in sig)
    assert any("NEIS용 파일 내려받기" in x for x in _dl_labels(at))
    assert not any("초안 TXT 다운로드" in x for x in _dl_labels(at))  # 원문 다운로드는 없앰
    # 복사·다운로드는 NEIS 정리본(보이지 않는 문자 제거) 기준
    codes = [str(c.value) for c in at.code]
    assert any(c.strip() == CLEAN for c in codes)
    labels = [str(e.label) for e in at.expander]
    assert any("더 고치기" in x for x in labels)
    # 보조 AI 기능은 '더 고치기' 안에 그대로 있다(기능 유지). 문장 이어 다듬기는 분량 조절 아래로 나옴.
    for text in ("피드백 반영하여 다시 쓰기", "품질 진단 실행", "오탈자 검사 실행", "문장 이어 다듬기"):
        assert any(text in str(b.label) for b in at.button), text


def test_seteuk_signal_counts_fix_items(make_app, monkeypatch):
    bad = "토익 900점을 받은 뒤 실험 결과를 정리함."
    monkeypatch.setattr(gemini, "generate_draft_with_gemini", lambda *a, **k: bad)
    monkeypatch.setattr(gemini, "refine_draft_with_gemini", lambda d, *a, **k: d)
    at = make_app()

    def go(at):
        _no_polish(at)
        _mode(at, MODE_DRAFT)
        at.text_area(key="performance_text").input("실험 결과를 정리함.").run()
        _ack_all(at)
        _btn(at, "초안 생성").click().run()

    _run(at, go)
    assert not at.exception
    warns = [str(x.value) for x in at.warning]
    # st.warning은 맨 앞 이모지를 아이콘으로 떼어 낸다 → 본문만 비교.
    assert any(w.lstrip("⚠️ ").startswith("고칠 곳") and "곳 (아래 표시)" in w for w in warns)
    assert not any("자동 점검 통과" in str(x.value) for x in at.success)


def test_activity_one_click_shows_signal_and_neis_button(make_app, monkeypatch):
    def fake(section, inputs, major, style_examples, api_key, mask_map, **kw):
        return {
            "text": GOOD_ACT,
            "repaired": False,
            "violations": [],
            "check": {},
            "ai_tell": {},
            "notice": gemini.ACTIVITY_AI_NOTICE,
        }

    monkeypatch.setattr(gemini, "generate_activity_draft_masked", fake)
    at = make_app()

    def go(at):
        _mode(at, MODE_DRAFT)
        at.radio(key="act_sec_choice").set_value("자율·자치활동").run()
        at.text_area(key="act_sec_in_autonomy_activities").set_value(ACT).run()
        _btn(at, "초안 생성").click().run()

    _run(at, go)
    assert not at.exception
    sig = [str(x.value) for x in at.success] + [str(x.value) for x in at.warning]
    assert any("자동 점검 통과" in s or "곳 (아래 표시)" in s for s in sig)
    assert any("NEIS용 파일 내려받기" in x for x in _dl_labels(at))
    assert any("더 고치기" in str(e.label) for e in at.expander)
    assert any("다시 쓰기" in str(b.label) for b in at.button)
