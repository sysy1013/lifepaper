# -*- coding: utf-8 -*-
"""AppTest: 문구·신뢰·정보 구조(IA) 개편 회귀 테스트.

- 첫 사용 빈 상태 카드의 '예시 문장으로 체험하기'가 붙여넣기 칸을 채우는지
- 찾은 항목이 없을 때 '보장 아님' 안내가 보이는지
- 근거·심사 기준·AI 판단 안내 문구가 있는지
- 이미지 동의 체크박스가 항상 보이고 실행을 막는지
- 모드 라디오 라벨을 숨겨도 key='mode'로 찾고 바꿀 수 있는지
실제 API는 부르지 않는다(core.gemini.analyze_with_gemini를 가짜로 바꿈).
"""
import os
_APP_PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")  # streamlit≥1.62: 상대경로는 호출 파일 기준

import pytest

from core import gemini
from core.appkit import MODE_GUIDE, MODE_KEY, MODE_OPTIONS

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 실제 키 형식이 아닌 테스트 전용 값
FAKE_KEY = "test-" + "not-a-real-key"
CLEAN = "실험 결과를 분석해 그래프로 정리함."
RISKY_RULE = "TOEIC 900점을 취득하고 실험 결과를 정리함."


def _in_root(fn):
    old = os.getcwd()
    os.chdir(ROOT)
    try:
        return fn()
    finally:
        os.chdir(old)


@pytest.fixture
def make_app(monkeypatch):
    pytest.importorskip("streamlit.testing.v1")
    from streamlit.testing.v1 import AppTest

    monkeypatch.setattr(gemini, "analyze_with_gemini", lambda *a, **k: [])

    def make(key=FAKE_KEY, paid=None):
        def go():
            at = AppTest.from_file(_APP_PY, default_timeout=120)
            at.secrets["GEMINI_API_KEY"] = key
            at.secrets["PAID_KEY"] = bool(paid)
            at.session_state["auth_ok"] = True
            at.run()
            return at

        return _in_root(go)

    return make


def _btn(at, text):
    return next(b for b in at.button if text in str(b.label))


def _texts(at, *colls) -> str:
    out = []
    for name in colls:
        out += [str(e.value) for e in getattr(at, name)]
    return "\n".join(out)


def _paste_and_run(at, text):
    def go():
        at.radio(key="review_input_method").set_value("붙여넣기").run()
        at.text_area(key="input_text").input(text).run()
        _btn(at, "금지 표현 찾기").click().run()

    _in_root(go)


# ── 1. 빈 상태 카드 · 예시 문장 ──
def test_empty_state_example_fills_textarea(make_app):
    at = make_app()
    assert any("① 붙여넣기/파일" in str(m.value) for m in at.markdown)
    _in_root(lambda: at.button(key="btn_try_example").click().run())
    assert not at.exception
    assert at.radio(key="review_input_method").value == "붙여넣기"
    val = at.text_area(key="input_text").value
    assert val and "TOEIC" in val
    # 입력이 생기면 빈 상태 카드는 사라진다
    assert not any(b.key == "btn_try_example" for b in at.button)


# ── 2. 찾은 항목 없음 안내 ──
def test_no_findings_message(make_app):
    at = make_app()
    _paste_and_run(at, CLEAN)
    assert not at.exception
    ok = _texts(at, "success")
    assert "규칙·AI 점검에서 찾은 항목이 없습니다" in ok
    assert "보장은 아니니" in ok and "교사가 확인" in ok
    # 결과 요약 줄(지표)이 맨 위에 있다
    labels = [str(m.label) for m in at.metric]
    assert "위반" in labels and "확인 필요" in labels and "오탈자" in labels


# ── 3. 근거·심사 기준·AI 판단 안내 ──
def test_source_and_criteria_copy_present(make_app):
    at = make_app()
    md = _texts(at, "markdown")
    assert "심사 기준 (" in md
    try:
        from core import rules  # noqa: F401

        has_core_criteria = any(
            hasattr(__import__(m, fromlist=["x"]), "REVIEW_CRITERIA")
            for m in ("core.rules", "core.rulebook", "core.report", "core.review")
        )
    except Exception:
        has_core_criteria = False
    if not has_core_criteria:
        assert "심사 기준 (9가지)" in md and "MOOC" in md and "p.118·149" in md
    assert any("⚙️ 고급 설정" in str(e.label) for e in at.expander)

    _paste_and_run(at, RISKY_RULE)
    assert not at.exception
    caps = _texts(at, "caption")
    assert "'AI 판단' 행은" in caps and "쪽수" in caps
    assert "기재요령" in caps  # RULES_BASIS_LABEL


def test_paid_key_notice_is_conditional(make_app):
    at = make_app(paid=False)
    md = _texts(at, "markdown")
    assert "관리자에게 키 유형 확인" in md and "결제 활성(유료) 키" not in md
    at2 = make_app(paid=True)
    assert "결제 활성(유료) 키" in _texts(at2, "markdown")


def test_no_key_message_has_no_secrets_path(make_app):
    at = make_app(key="")
    errs = _texts(at, "error")
    assert "AI 기능이 꺼져 있습니다. 관리자에게 문의해 주세요." in errs
    assert "secrets.toml" not in errs


# ── 4. 이미지 동의 체크박스 (항상 보이고 실행을 막음) ──
def test_image_consent_checkbox_present_and_gating(make_app):
    at = make_app()
    _in_root(lambda: at.radio(key="review_input_method").set_value("화면 캡처·사진으로 넣기").run())
    assert not at.exception
    cb = at.checkbox(key="image_consent")
    assert cb.value is False
    assert "가려지지 않아요" in _texts(at, "warning")
    assert any(str(e.label) == "자세히" for e in at.expander)
    assert at.button(key="btn_transcribe").disabled
    assert at.file_uploader(key="image_files").disabled
    assert "먼저 1단계에 체크해 주세요" in _texts(at, "info")

    _in_root(lambda: at.checkbox(key="image_consent").check().run())
    assert at.checkbox(key="image_consent").value is True
    assert "먼저 1단계에 체크해 주세요" not in _texts(at, "info")
    # 이미지가 없으면 동의해도 실행할 수 없다
    assert at.button(key="btn_transcribe").disabled


# ── 5. 모드 라디오: 라벨 숨김 + key로 접근 ──
def test_mode_radio_hidden_label_addressable_by_key(make_app):
    at = make_app()
    r = at.radio(key=MODE_KEY)
    assert list(r.options) == list(MODE_OPTIONS)
    vis = r.proto.label_visibility
    assert vis.DESCRIPTOR.fields_by_name["value"].enum_type.values_by_number[
        vis.value
    ].name == "COLLAPSED"
    _in_root(lambda: r.set_value(MODE_GUIDE).run())
    assert not at.exception
    md = _texts(at, "markdown")
    assert "스캔본은" in md and "철자가 같은 표현만" in md and "상한 이내가 될 때까지 재시도" in md


# ── 구조 리뉴얼: 첫 화면 작업 카드 ↔ 진행 중 세그먼트 바 · 스테퍼 ──
def _block_ids(node) -> list[str]:
    out = []
    proto = getattr(node, "proto", None)
    bid = getattr(proto, "id", "") if proto is not None else ""
    if bid:
        out.append(bid)
    for child in getattr(node, "children", {}).values():
        out += _block_ids(child)
    return out


def _has_block(at, key: str) -> bool:
    return any(i.endswith(key) for i in _block_ids(at.main))


def test_fresh_shows_mode_cards_then_segment_and_keeps_value(make_app):
    from core.appkit import MODE_CAPTIONS, MODE_CARD_CAPTIONS, MODE_EXAMPLES

    at = make_app()
    assert _has_block(at, "lp_cards_mode") and not _has_block(at, "lp_seg_mode")
    caps = list(at.radio(key=MODE_KEY).proto.captions)
    assert caps == list(MODE_CARD_CAPTIONS)
    # 원래 한 줄 설명은 그대로 두고 둘째 줄에 쓰임 예시만 붙인다
    for cap, desc, ex in zip(caps, MODE_CAPTIONS, MODE_EXAMPLES):
        assert cap.startswith(desc) and cap.endswith(ex) and ex.startswith("예: ")
    assert MODE_EXAMPLES[:2] == ("예: 이미 쓴 세특 점검", "예: 자기평가서로 새로 쓰기")
    assert any('class="lp-intro-t"' in str(m.value) and "무엇을 할까요?" in str(m.value)
               for m in at.markdown)
    # 첫 화면에선 '처음이신가요?' 배너 대신 카드 설명
    assert not any("처음이신가요?" in str(i.value) for i in at.info)
    # 첫 화면의 외부 전송 안내는 경고(사이드바가 접힌 모바일에서도 보이게)
    assert any("외부 서버(Google Gemini)로 보내져요" in str(w.value) for w in at.main.warning)
    # 카드에서 '사용 안내'를 고른 뒤 입력이 생겨도 첫 실행 결과 전까지는 카드 유지(입력 중 화면 튐 방지)
    _in_root(lambda: at.radio(key=MODE_KEY).set_value(MODE_GUIDE).run())
    assert at.radio(key=MODE_KEY).value == MODE_GUIDE
    at.session_state["input_text"] = CLEAN
    _in_root(lambda: at.run())
    assert _has_block(at, "lp_cards_mode") and not _has_block(at, "lp_seg_mode")
    assert at.radio(key=MODE_KEY).value == MODE_GUIDE
    # 실제 실행 결과가 생기면 세그먼트 바로 바뀌고 선택 값은 유지
    from core.appkit import MODE_REVIEW
    _in_root(lambda: at.radio(key=MODE_KEY).set_value(MODE_REVIEW).run())
    _paste_and_run(at, CLEAN)
    assert _has_block(at, "lp_seg_mode") and not _has_block(at, "lp_cards_mode")
    assert at.radio(key=MODE_KEY).value == MODE_REVIEW
    assert list(at.radio(key=MODE_KEY).proto.captions) == []
    assert not any('class="lp-intro-t"' in str(m.value) for m in at.markdown)
    # 진행 중엔 1단계 카드가 같은 전송 경고를 보여 준다
    assert any("외부 서버(Google Gemini)로 보내져요" in str(w.value) for w in at.main.warning)


def test_trust_lines_follow_auto_mask_and_image(make_app):
    """자동 가리기가 꺼지면 '가려요'라고 말하지 않고, 그림 입력이면 '그림 속 글자는 안 가려짐'을 붙인다."""
    at = make_app()
    at.session_state["auto_mask"] = False
    _in_root(lambda: at.run())
    warns = " ".join(str(w.value) for w in at.main.warning)
    assert "자동 가리기가 꺼져 있어요" in warns
    assert "보내기 전 이름·학번은 자동으로 가려요" not in warns
    at2 = make_app()
    _in_root(lambda: at2.radio(key="review_input_method").set_value("화면 캡처·사진으로 넣기").run())
    warns2 = " ".join(str(w.value) for w in at2.main.warning)
    assert "그림 속 글자는 가려지지 않아요" in warns2
    # 사용 안내 체크리스트도 꺼짐 상태를 그대로 말한다
    _in_root(lambda: at.radio(key=MODE_KEY).set_value(MODE_GUIDE).run())
    md = " ".join(str(m.value) for m in at.markdown)
    assert "자동 가리기가 꺼져 있어요" in md and "이름은 자동으로 가려요" not in md


@pytest.mark.parametrize(
    "state, fresh",
    [
        ({}, True),
        ({"input_text": "   "}, True),
        ({"draft_subject": "정보"}, False),
        ({"observations_text": "관찰"}, False),
        ({"eval_files": [object()]}, False),
        ({"draft_variants": [{"text": "a"}]}, False),
        ({"act_sec_draft_text_club": "초안"}, False),
        ({"act_sec_draft_text_club": " "}, True),
        ({"act_sec_other": "x"}, True),
    ],
)
def test_is_fresh_state_covers_draft_inputs(state, fresh):
    from core.appkit import has_result_state, is_fresh_state

    assert is_fresh_state(state) is fresh
    assert has_result_state({"draft_variants": [1]}) and not has_result_state({"input_text": "x"})


def _mode_marks(at) -> list[str]:
    return [str(m.value) for m in at.markdown
            if 'class="lp-mode-intro' in str(m.value) and "<style>" not in str(m.value)]


def test_per_mode_class_and_intro_line(make_app):
    """모드마다 표식 클래스(.lp-mode-*)가 하나씩 있고, 진행 중엔 모드별 한 줄 소개가 보인다."""
    from core.appkit import MODE_DRAFT, MODE_INTRO, MODE_REVIEW

    at = make_app()
    # 첫 화면: 문장 없는 표식만(검토 기본)
    marks = _mode_marks(at)
    assert len(marks) == 1 and "lp-mode-review" in marks[0] and "is-marker" in marks[0]
    _in_root(lambda: at.radio(key=MODE_KEY).set_value(MODE_DRAFT).run())
    marks = _mode_marks(at)
    assert len(marks) == 1 and "lp-mode-draft" in marks[0]
    # 진행 중(입력 있음): 세그먼트 바 아래 모드별 소개 문장
    expect = {MODE_REVIEW: ("lp-mode-review", "AI가 금지 표현을 찾아 고칠 곳을 알려줘요"),
              MODE_DRAFT: ("lp-mode-draft", "자기평가서·메모로 초안을 써 드려요"),
              MODE_GUIDE: ("lp-mode-guide", MODE_INTRO[MODE_GUIDE])}
    at.session_state["input_text"] = CLEAN
    at.session_state["_lp_home_kept"] = False  # 첫 화면을 지난 뒤(입력 있음) 상태
    for m, (cls, line) in expect.items():
        _in_root(lambda: at.radio(key=MODE_KEY).set_value(m).run())
        assert not at.exception
        marks = _mode_marks(at)
        assert len(marks) == 1, (m, marks)
        assert cls in marks[0] and line in marks[0] and "is-marker" not in marks[0], m
        others = {c for c, _ in expect.values()} - {cls}
        assert not any(o in marks[0] for o in others)


def test_review_stepper_cards_and_input_method_cards(make_app):
    from core.appkit import INPUT_METHOD_CAPTIONS

    at = make_app()
    step = [str(m.value) for m in at.markdown if 'class="lp-stepper"' in str(m.value)]
    assert len(step) == 1 and '<li class="is-now" aria-current="step"><span class="n">1<' in step[0]
    assert _has_block(at, "lp_card_review_1") and _has_block(at, "lp_cards_input")
    assert _has_block(at, "lp_action_review")
    assert list(at.radio(key="review_input_method").proto.captions) == list(INPUT_METHOD_CAPTIONS)
    _paste_and_run(at, RISKY_RULE)
    step = [str(m.value) for m in at.markdown if 'class="lp-stepper"' in str(m.value)]
    assert '<li class="is-now" aria-current="step"><span class="n">3<' in step[0]
    for k in ("lp_card_review_2", "lp_card_review_3", "lp_card_review_5"):
        assert _has_block(at, k), k
    # 개인정보 외부 전송 경고는 사이드바 st.warning 그대로
    assert any("외부 서버" in str(w.value) for w in at.sidebar.warning)


def test_review_verdict_banner_issue_cards_and_table_in_expander(make_app):
    at = make_app()
    _paste_and_run(at, RISKY_RULE)
    banners = [str(m.value) for m in at.markdown if 'class="lp-verdict-banner' in str(m.value)]
    assert banners and "is-ban" in banners[0] and "위반" in banners[0] and "꼭 고쳐야 해요" in banners[0]
    assert _has_block(at, "lp_issue_single_0")
    assert len(at.code) >= 1 and any(str(c.value).strip() for c in at.code)
    assert any("전체 표로 보기" in str(e.label) for e in at.expander)
    assert len(at.dataframe) >= 1  # 표는 펼침 안에 그대로
    # 기재요령 근거·교사 판단 캡션은 펼침 밖에 유지
    caps = " ".join(str(c.value) for c in at.caption)
    assert "최종 판단은 교사가 합니다" in caps
    # 내려받기 평문 안내는 st.warning 그대로
    assert any("마스킹 없이" in str(w.value) for w in at.warning)


def test_no_findings_banner_keeps_success_message(make_app):
    at = make_app()
    _paste_and_run(at, CLEAN)
    banners = [str(m.value) for m in at.markdown if 'class="lp-verdict-banner' in str(m.value)]
    assert banners and "is-ok" in banners[0]
    assert any("보장" in str(s.value) for s in at.success)


def test_guide_checklists_and_privacy_open(make_app):
    at = make_app()
    _in_root(lambda: at.radio(key=MODE_KEY).set_value(MODE_GUIDE).run())
    md = " ".join(str(m.value) for m in at.markdown)
    assert md.count('class="lp-check-t"') == 3 and "이름은 자동으로 가려요" in md
    priv = [e for e in at.expander if "개인정보는 이렇게" in str(e.label)]
    assert priv and priv[0].proto.expanded is True
    assert any("자세한 사용법" in str(e.label) for e in at.expander)
