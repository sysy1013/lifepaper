# -*- coding: utf-8 -*-
"""위험 신호 확인 이어받기(세션 원장) AppTest + 정적 불변식.

같은 학생·같은 위험 항목(지역명 등)은 한 번 확인하면 다른 버튼·재생성에서 다시 묻지 않는다.
불변식(깨지면 구현 불가):
 (1) 자동 마스킹 OFF면 이어받기 없이 매번 본문 서명으로 확인
 (2) 전화·이메일·주민번호·이름 의심·학번은 원장 면제 없이 확인
 (3) 게이트는 실제 전송본(마스킹 후) 스캔 결과로 판단
 (4) 초안→검토 넘기기(run_pending_draft_review)의 pending ack 재검 유지
 (5) 제외어 추가 → 재확인
 (6) 학생별 첫 확인 때 '별명·두 글자 이름' 안내 한 줄
 (7) 일괄 경로는 기존 동작(이어받기 없음)
원장은 세션 상태에만 두고 작업 파일·이력에 넣지 않는다(표현 원문도 담지 않음).
Gemini 호출은 모두 가짜 — 실제 API는 부르지 않는다.
"""
import ast
import os

import pytest

from core import gemini
from core.appkit import MODE_DRAFT

_APP_PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKE_KEY = "test-" + "not-a-real-key"
LEDGER = "_risk_ack_ledger"

RISKY = "수원시 장안구 하천의 수질을 조사하고 결과를 정리함."
# 같은 위험(지역명), 다른 본문 — 재생성 결과를 흉내 낸다.
RISKY_REGEN = "수원시 장안구 하천의 수질 변화를 측정해 그래프로 나타내고 원인을 탐구함."
# 새 위험 항목(다른 지역명)이 하나 더 생긴 본문.
RISKY_NEW = RISKY + " 청양군 청양읍 주민과 면담해 결과를 비교함."
PHONE = "010-2345-6789"
TIP = "별명·애칭·두 글자 이름"
POST_LABELS = ("피드백 반영하여 다시 쓰기", "품질 진단 실행", "오탈자 검사 실행", "목표 분량까지 늘리기")


def _in_root(fn):
    old = os.getcwd()
    os.chdir(ROOT)
    try:
        return fn()
    finally:
        os.chdir(old)


@pytest.fixture
def app():
    pytest.importorskip("streamlit.testing.v1")
    from streamlit.testing.v1 import AppTest

    def go():
        at = AppTest.from_file(_APP_PY, default_timeout=120)
        at.secrets["GEMINI_API_KEY"] = FAKE_KEY
        at.session_state["auth_ok"] = True
        at.run()
        return at

    old = os.getcwd()
    os.chdir(ROOT)
    try:
        yield go()
    finally:
        os.chdir(old)


def _btn(at, text):
    return next(b for b in at.button if text in str(b.label))


def _disabled(at) -> dict:
    return {lbl: _btn(at, lbl).disabled for lbl in POST_LABELS}


def _draft(at, text):
    mode = next(r for r in at.radio if MODE_DRAFT in r.options)
    if mode.value != MODE_DRAFT:
        mode.set_value(MODE_DRAFT).run()
    at.session_state["draft_text"] = text
    at.run()


def _captions(at) -> str:
    return " ".join(str(c.value) for c in at.caption)


def _warnings(at) -> str:
    return " ".join(str(w.value) for w in at.warning)


# ── 같은 위험 → 한 번만 확인, 재생성·다른 버튼은 무체크 ──
def test_same_risk_inherited_across_buttons_and_regen(app):
    _draft(app, RISKY)
    assert all(_disabled(app).values())
    assert TIP in _captions(app)  # (6) 학생별 첫 확인 때 안내 한 줄
    app.checkbox(key="risk_ack_refine").check().run()
    assert not any(_disabled(app).values())
    assert "이미 확인한 위험 신호" in _captions(app)
    # 재생성(본문 변경, 같은 위험) → 체크 없이 통과
    _draft(app, RISKY_REGEN)
    assert not any(_disabled(app).values())
    assert not any("이대로 AI에 보냅니다" in str(c.label) for c in app.checkbox)


# ── 새 위험만 다시 묻고, 표에도 새 항목만 ──
def test_only_new_risk_is_asked(app):
    _draft(app, RISKY)
    app.checkbox(key="risk_ack_refine").check().run()
    _draft(app, RISKY_NEW)
    assert all(_disabled(app).values())
    w = _warnings(app)
    assert "**1개**" in w and "**2개**" not in w
    labels = [str(e.label) for e in app.expander]
    assert any("위험 신호 1건 보기" in lb for lb in labels)
    assert not any("위험 신호 2건 보기" in lb for lb in labels)
    # 표에 새 항목(청양군 청양읍 계열)만 있고 이미 확인한 '수원시 장안구'는 없다.
    shown = " ".join(" ".join(map(str, df.value["표현"].tolist())) for df in app.dataframe
                     if "표현" in getattr(df.value, "columns", []))
    assert "청양" in shown and "수원시 장안구" not in shown
    assert TIP not in _captions(app)  # 첫 확인 뒤엔 안내 반복 없음
    app.checkbox(key="risk_ack_refine").check().run()
    assert not any(_disabled(app).values())


# ── 학생 전환(새 학생) → 원장 비움, 다시 질문 ──
def test_new_student_resets(app):
    _draft(app, RISKY)
    app.checkbox(key="risk_ack_refine").check().run()
    assert app.session_state[LEDGER]["items"]
    app.button(key="btn_new_student").click().run()
    assert LEDGER not in app.session_state
    _draft(app, RISKY_REGEN)
    assert all(_disabled(app).values())
    assert TIP in _captions(app)


def test_clear_all_resets(app):
    _draft(app, RISKY)
    app.checkbox(key="risk_ack_refine").check().run()
    app.button(key="clear_all").click().run()
    assert LEDGER not in app.session_state
    _draft(app, RISKY_REGEN)
    assert all(_disabled(app).values())


# ── (5) 제외어 추가 → 재확인 (본문·위험이 같아도) ──
def test_mask_exclude_added_resets(app):
    _draft(app, RISKY)
    app.checkbox(key="risk_ack_refine").check().run()
    assert not any(_disabled(app).values())
    app.session_state["mask_exclude"] = ["하천조사단"]  # 본문에 없는 표현 — 원장 무효화만 확인
    app.run()
    assert all(_disabled(app).values())


# ── 맵 축소 → 재확인 / 맵 확장 → 유지 ──
def test_mask_map_shrink_resets_but_growth_keeps(app):
    app.text_area(key="mask_words_raw").input("홍길동, 이몽룡").run()
    _draft(app, RISKY)
    app.checkbox(key="risk_ack_refine").check().run()
    assert not any(_disabled(app).values())
    app.text_area(key="mask_words_raw").input("홍길동, 이몽룡, 성춘향").run()
    assert not any(_disabled(app).values())  # 확장: 유지
    app.text_area(key="mask_words_raw").input("홍길동").run()
    assert all(_disabled(app).values())  # 축소: 재확인


# ── (1) 자동 마스킹 OFF: 이어받기 금지, 본문 바뀌면 매번 / 다시 켜도 재확인 ──
def test_auto_mask_off_no_inherit(app):
    _draft(app, RISKY)
    app.checkbox(key="risk_ack_refine").check().run()
    assert not any(_disabled(app).values())
    app.toggle(key="auto_mask").set_value(False).run()
    assert LEDGER not in app.session_state
    assert all(_disabled(app).values())
    app.checkbox(key="risk_ack_refine").check().run()
    assert not _btn(app, "피드백 반영하여 다시 쓰기").disabled
    assert _btn(app, "품질 진단 실행").disabled  # 꺼짐: 표면마다 따로(이어받기 없음)
    _draft(app, RISKY_REGEN)
    assert _btn(app, "피드백 반영하여 다시 쓰기").disabled  # 본문 변경 → 다시 확인
    app.toggle(key="auto_mask").set_value(True).run()
    assert all(_disabled(app).values())  # 설정 변경 → 원장 무효 → 다시 확인


def test_auto_mask_off_even_without_risk_every_body(app):
    app.toggle(key="auto_mask").set_value(False).run()
    _draft(app, "실험 결과를 분석해 그래프로 정리함.")
    assert all(_disabled(app).values())
    app.checkbox(key="risk_ack_refine").check().run()
    _draft(app, "실험 결과를 다시 분석해 표로 정리함.")
    assert all(_disabled(app).values())


# ── (2) 전화번호 kind는 이어받지 않는다(제외어로 자동 마스킹에서 빠진 경우) ──
def test_phone_kind_always_asked(app):
    app.session_state["mask_exclude"] = [PHONE]
    _draft(app, f"{RISKY} 연락처 {PHONE}로 결과를 공유함.")
    assert "전화번호" in _warnings(app)
    app.checkbox(key="risk_ack_refine").check().run()
    assert not _btn(app, "피드백 반영하여 다시 쓰기").disabled
    # 지역명은 이어받았지만 전화번호가 남아 다른 버튼은 여전히 확인 필요
    assert _btn(app, "품질 진단 실행").disabled
    w = _warnings(app)
    assert "전화번호" in w and "지역명" not in w
    # 재생성(같은 번호) → 여전히 확인
    _draft(app, f"{RISKY_REGEN} 연락처 {PHONE}로 공유함.")
    assert _btn(app, "피드백 반영하여 다시 쓰기").disabled


# ── (3) 판단은 실제 전송본 기준: 가릴 단어로 등록한 지역은 위험이 아니다 ──
def test_gate_scans_masked_send_text(app):
    app.text_area(key="mask_words_raw").input("수원시 장안구").run()
    _draft(app, RISKY)
    assert not any(_disabled(app).values())


# ── (7) 일괄 경로: 원장이 있어도 이어받지 않는다 ──
def test_batch_review_gate_does_not_inherit(app):
    method = next(r for r in app.radio if "붙여넣기" in r.options)
    method.set_value("붙여넣기").run()
    app.text_area(key="input_text").input(RISKY).run()
    app.checkbox(key="risk_ack").check().run()
    assert app.session_state[LEDGER]["items"]
    file_opt = next(o for o in method.options if str(o).startswith("파일 올리기"))
    method = next(r for r in app.radio if "붙여넣기" in r.options)
    method.set_value(file_opt).run()
    app.file_uploader(key="review_files").set_value(
        # 지역명은 한 번만(여러 파일에 반복되면 자동 마스킹이 반복어로 가려 위험 신호가 사라진다).
        [("a.txt", RISKY.encode(), "text/plain"),
         ("b.txt", "실험 결과를 그래프로 정리하고 조원과 토의함.".encode(), "text/plain")]
    ).run()
    assert any(c.key == "risk_ack_batch_review" for c in app.checkbox)
    assert _btn(app, "금지 표현 찾기").disabled


# ── (4) 초안→검토 pending ack 재검 유지(원장과 무관) ──
def test_pending_draft_review_still_requires_ack(app, monkeypatch):
    calls = []
    monkeypatch.setattr(gemini, "analyze_with_gemini", lambda *a, **k: calls.append(a) or [])
    method = next(r for r in app.radio if "붙여넣기" in r.options)
    method.set_value("붙여넣기").run()
    app.text_area(key="input_text").input(RISKY).run()
    app.checkbox(key="risk_ack").check().run()
    assert app.session_state[LEDGER]["items"]
    app.session_state["_pending_draft_review"] = {"inputs": [["a", RISKY, "", ""]], "ack": False}
    app.run()
    assert "전송 전 위험 신호 확인이 필요합니다" in _warnings(app)
    assert not calls
    assert "batch_review" not in app.session_state or not app.session_state["batch_review"]


# ── 원장은 원문을 담지 않고, 이력에도 남지 않는다 ──
def test_ledger_holds_no_plaintext_and_not_in_history(app):
    _draft(app, RISKY)
    app.checkbox(key="risk_ack_refine").check().run()
    led = app.session_state[LEDGER]
    blob = repr(led)
    for expr in ("수원시", "장안구", "지역명"):
        assert expr not in blob
    hist = app.session_state["history"] if "history" in app.session_state else []
    hist_blob = repr(hist)
    assert not any(h in hist_blob for h in led["items"])


def test_ledger_not_in_workfile_snapshot_static():
    """작업 파일 스냅샷은 명시 키만 담는다 — 원장 키가 그 목록·함수에 없어야 한다."""
    from core import workfile

    keys = set()
    for name in ("INPUT_STR_KEYS", "RESULT_STR_KEYS", "SETTING_STR_KEYS"):
        keys |= set(getattr(workfile, name))
    assert LEDGER not in keys
    with open(_APP_PY, encoding="utf-8") as f:
        src = f.read()
    tree = ast.parse(src)
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "collect_workfile_snapshot")
    seg = ast.get_source_segment(src, fn) or ""
    assert "RISK_ACK" not in seg and LEDGER not in seg
    # 키 전체를 훑는 곳은 오탈자 결과 정규식뿐 — 원장 키와 맞지 않는다.
    import re

    m = re.search(r'_PROOF_KEY_RE = re\.compile\((r"[^"]+")\)', src)
    assert m and not re.match(ast.literal_eval(m.group(1)), LEDGER)
    # 새 학생·모두 지우기에서 남기는 키에도 없다(→ 학생 전환 때 지워진다).
    assert "RISK_ACK_LEDGER_KEY" not in (
        ast.get_source_segment(
            src, next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "new_student_keep_keys")
        ) or ""
    )


def test_batch_callers_do_not_opt_in_static():
    """일괄 게이트 호출은 inherit=True를 넘기지 않는다(기존 동작 유지)."""
    with open(_APP_PY, encoding="utf-8") as f:
        src = f.read()
    tree = ast.parse(src)
    batch_keys = {
        "risk_ack_retry_review", "risk_ack_retry_draft", "risk_ack_bpost", "risk_ack_dpost",
    }
    seen = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "render_risk_gate"):
            continue
        key = node.args[1] if len(node.args) > 1 else None
        if isinstance(key, ast.Constant) and key.value in batch_keys:
            seen.add(key.value)
            assert not any(kw.arg == "inherit" for kw in node.keywords), key.value
    assert seen == batch_keys
    # render_batch_send_preview(일괄 검토·초안→검토)도 이어받지 않는다.
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "render_batch_send_preview")
    assert "inherit" not in (ast.get_source_segment(src, fn) or "")
