# -*- coding: utf-8 -*-
"""AppTest: 일괄 결과 흐름 — 실패만 재시도 · 초안→검토 넘기기 · 요약/필터 · 초안 내보내기 ·
관찰 메모 열 · 자동 마스킹 제외 · 반영 안 된 메모.

Gemini 호출부는 모두 가짜 — 실제 API는 부르지 않는다.
"""
import io
import os
_APP_PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")  # streamlit≥1.62: 상대경로는 호출 파일 기준

import pandas as pd
import pytest

from core import gemini
from core.appkit import MODE_DRAFT, MODE_REVIEW, build_draft_neis_workbook

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKE_KEY = "test-" + "not-a-real-key"
FAIL = "실패표시"
TEXT_A = "실험 결과를 그래프로 정리하고 조원과 토의함."
TEXT_B = f"{FAIL} 설문 자료를 표로 정리해 발표함."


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
            at = AppTest.from_file(_APP_PY, default_timeout=180)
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


def _has_btn(at, text) -> bool:
    return any(text in str(b.label) for b in at.button)


def _ack_all(at):
    for cb in at.checkbox:
        if "이대로 AI에 보냅니다" in str(cb.label) and not cb.value:
            cb.check()
    at.run()


def _mode2(at):
    mode = next(r for r in at.radio if MODE_DRAFT in r.options)
    mode.set_value(MODE_DRAFT).run()


def _md(at) -> str:
    return " ".join(str(m.value) for m in at.markdown)


def _upload_eval(at, files):
    at.file_uploader(key="eval_files").set_value(files).run()


def _batch_drafts(at, files, perf="잔반 데이터를 분석함."):
    at.toggle(key="auto_polish").set_value(False).run()
    _mode2(at)
    at.text_area(key="performance_text").input(perf).run()
    _upload_eval(at, files)
    _ack_all(at)
    _btn(at, "초안 생성").click().run()


# ── 1. 일괄 검토: 실패한 학생만 다시 시도 ──
def test_review_retry_failed_only(make_app, monkeypatch):
    calls = []
    state = {"fail": True}

    def fake_analyze(text, *a, **k):
        calls.append(text)
        if state["fail"] and FAIL in text:
            raise ConnectionError("network down")
        return []

    monkeypatch.setattr(gemini, "analyze_with_gemini", fake_analyze)
    monkeypatch.setattr(gemini, "proofread_with_gemini", lambda *a, **k: [])
    at = make_app()

    def go(at):
        method = next(r for r in at.radio if any(str(o).startswith("파일 올리기") for o in r.options))
        method.set_value(next(o for o in method.options if str(o).startswith("파일 올리기"))).run()
        at.file_uploader(key="review_files").set_value(
            [("a.txt", TEXT_A.encode(), "text/plain"), ("b.txt", TEXT_B.encode(), "text/plain")]
        ).run()
        _ack_all(at)
        _btn(at, "금지 표현 찾기").click().run()

    _run(at, go)
    assert not at.exception
    batch = at.session_state["batch_review"]
    assert [b["ai_ok"] for b in batch] == [True, False]
    # 성공 학생의 후처리 결과를 만들어 둔다(재시도 후에도 남아야 함).
    _run(at, lambda a: _btn(a, "전체 오탈자 검사").click().run())
    assert at.session_state["batch_review"][0]["proofread"] == []
    assert _has_btn(at, "실패 1명만 다시 시도")

    state["fail"] = False
    calls.clear()
    _run(at, lambda a: _btn(a, "실패 1명만 다시 시도").click().run())
    assert not at.exception
    assert calls and all(FAIL in c for c in calls)  # 실패한 학생만 호출
    batch = at.session_state["batch_review"]
    assert [b["ai_ok"] for b in batch] == [True, True]
    assert batch[0]["proofread"] == []  # 성공 학생 후처리 유지
    assert "proofread" not in batch[1]
    assert not _has_btn(at, "실패 1명만 다시 시도")


# ── 2. 일괄 초안: 실패한 학생만 다시 시도 ──
def test_draft_retry_failed_only(make_app, monkeypatch):
    calls = []
    state = {"fail": True}

    def fake_gen(subject, major, perf, self_eval, *a, **k):
        calls.append(self_eval)
        if state["fail"] and FAIL in self_eval:
            raise ConnectionError("network down")
        return "자료를 정리하고 발표함. 조원과 결과를 토의함."

    monkeypatch.setattr(gemini, "generate_draft_with_gemini", fake_gen)
    at = make_app()
    _run(
        at,
        lambda a: _batch_drafts(
            a, [("a.txt", TEXT_A.encode(), "text/plain"), ("b.txt", TEXT_B.encode(), "text/plain")]
        ),
    )
    assert not at.exception
    batch = at.session_state["batch_drafts"]
    assert batch[0]["error"] == "" and batch[1]["error"]
    batch[0]["draft"] = "교사가 고친 초안. 실험을 설계함."
    state["fail"] = False
    calls.clear()
    _run(at, lambda a: _btn(a, "실패 1명만 다시 시도").click().run())
    assert not at.exception
    assert len(calls) == 1 and FAIL in calls[0]
    batch = at.session_state["batch_drafts"]
    assert [b["error"] for b in batch] == ["", ""]
    assert batch[0]["draft"] == "교사가 고친 초안. 실험을 설계함."


# ── 3. 일괄 초안 → 일괄 검토 넘기기 ──
def test_drafts_to_review_handoff(make_app, monkeypatch):
    monkeypatch.setattr(
        gemini, "generate_draft_with_gemini", lambda s, m, p, e, *a, **k: f"초안: {e[:10]} 정리함."
    )
    seen = []
    monkeypatch.setattr(gemini, "analyze_with_gemini", lambda text, *a, **k: seen.append(text) or [])
    at = make_app()
    _run(
        at,
        lambda a: _batch_drafts(
            a, [("a.txt", TEXT_A.encode(), "text/plain"), ("b.txt", "그래프 해석 발표".encode(), "text/plain")]
        ),
    )
    drafts = [b["draft"] for b in at.session_state["batch_drafts"]]
    _ack_all(at)
    _run(at, lambda a: _btn(a, "이 초안들 한 번에 검토하기").click().run())
    assert not at.exception
    assert at.session_state["mode"] == MODE_REVIEW
    br = at.session_state["batch_review"]
    assert [b["text"] for b in br] == drafts and all(b["ai_ok"] for b in br)
    assert len(seen) == 2
    assert any("검토 모드로 넘겨" in str(s.value) for s in at.success)
    assert at.session_state["batch_drafts"]  # 초안 결과 유지


# ── 4. 요약표 · 필터 · 학생 이동 + 초안 내보내기(나이스 엑셀) ──
def test_draft_summary_filter_and_neis_export(make_app, monkeypatch):
    openpyxl = pytest.importorskip("openpyxl")

    def fake_gen(subject, major, perf, self_eval, *a, **k):
        # 이름(마스킹 토큰)을 그대로 되돌려 주어 복원 여부를 본다.
        if "긴글" in self_eval:
            return "실험을 반복해 결과를 정리함. " * 40
        return f"{self_eval} 결과를 정리함."

    monkeypatch.setattr(gemini, "generate_draft_with_gemini", fake_gen)
    at = make_app()
    files = [
        ("10101 김하늘.txt", "김하늘 학생은 =SUM(A1) 설문을 분석함".encode(), "text/plain"),
        ("10102 박서준.txt", "긴글 보고서".encode(), "text/plain"),
        ("10103 이도윤.txt", "토론 정리".encode(), "text/plain"),
    ]
    _run(at, lambda a: _batch_drafts(a, files))
    assert not at.exception
    batch = at.session_state["batch_drafts"]
    assert all(not b["error"] for b in batch)
    # 마스킹 토큰은 복원되어 실제 이름으로 남는다(내보내기에 토큰 없음).
    assert "김하늘" in batch[0]["draft"] and "비공개" not in batch[0]["draft"]
    # 요약표 + 학생 이동
    assert any("이름" in df.value.columns for df in at.dataframe)
    nav = at.selectbox(key="bnav_drafts")
    assert len(nav.options) == 3
    assert len([e for e in at.expander if str(e.label).startswith("📄 101")]) == 3
    # 필터: 분량 초과만
    at.session_state["bfilter_drafts"] = "분량 초과"
    _run(at, lambda a: a.run())
    labels = [str(e.label) for e in at.expander if str(e.label).startswith("📄 101")]
    assert len(labels) == 1 and "박서준" in labels[0]
    # 다음 ▶ 이동 (필터 해제 후)
    at.session_state["bfilter_drafts"] = "전체"
    _run(at, lambda a: a.run())
    first = at.selectbox(key="bnav_drafts").value
    _run(at, lambda a: _btn(a, "다음 ▶").click().run())
    assert at.selectbox(key="bnav_drafts").value != first
    # 나이스 엑셀(초안): 수식 없음·토큰 없음
    labels = [str(b.proto.label) for b in at.get("download_button")]
    assert any("나이스 입력용 엑셀" in x for x in labels)
    assert any("학생별 묶음 ZIP" in x for x in labels)
    data = build_draft_neis_workbook(batch, 500, False)
    ws = openpyxl.load_workbook(io.BytesIO(data))["나이스 입력"]
    cells = [c for row in ws.iter_rows() for c in row]
    assert all(c.data_type != "f" for c in cells)
    vals = [str(c.value) for c in cells if c.value is not None]
    assert not any("비공개" in v or FAKE_KEY in v for v in vals)
    assert any("김하늘" in v for v in vals)


# ── 5. 엑셀 관찰 메모 열 → 학생별 observations (마스킹) + 명렬표 왕복 ──
def test_eval_notes_column_flows_masked(make_app, monkeypatch):
    seen = []

    def fake_gen(subject, major, perf, self_eval, *a, **k):
        seen.append(k.get("observations", ""))
        return "실험을 설계하고 결과를 정리함."

    monkeypatch.setattr(gemini, "generate_draft_with_gemini", fake_gen)
    df = pd.DataFrame(
        {
            "이름": ["박지훈", None, "최수아"],
            "활동 내용": ["화학 실험 보고서", "빈 행", "토론 준비"],
            "교사 관찰 메모": ["최수아와 함께 실험을 설계함", None, ""],
        }
    )
    buf = io.BytesIO()
    df.to_excel(buf, index=False)
    at = make_app()

    def go(at):
        at.toggle(key="auto_polish").set_value(False).run()
        _mode2(at)
        _upload_eval(at, [("평가.xlsx", buf.getvalue(), "application/octet-stream")])
        assert at.selectbox(key="eval_notes_col").value == "교사 관찰 메모"
        assert "교사 관찰 메모" not in at.multiselect(key="eval_content_cols").value
        _ack_all(at)
        _btn(at, "초안 생성").click().run()

    _run(at, go)
    assert not at.exception
    assert len(seen) == 2
    obs = seen[0]
    assert "실험을 설계함" in obs and "최수아" not in obs and "비공개" in obs
    assert seen[1] == ""
    assert at.session_state["batch_drafts"][0]["notes"] == "최수아와 함께 실험을 설계함"
    assert any("명렬표에 결과 붙여" in str(b.proto.label) for b in at.get("download_button"))


# ── 6. 자동 마스킹 제외 ──
def test_mask_exclude_respected(make_app, monkeypatch):
    seen = []

    def fake_gen(subject, major, perf, *a, **k):
        seen.append(perf)
        return "실험 결과를 정리함. 조원과 토의함."

    monkeypatch.setattr(gemini, "generate_draft_with_gemini", fake_gen)
    at = make_app()
    perf = "김민준 학생은 잔반 데이터를 분석함."

    def go(at):
        at.toggle(key="auto_polish").set_value(False).run()
        _mode2(at)
        at.text_input(key="major").input("통계학과").run()
        at.text_area(key="performance_text").input(perf).run()
        ms = at.multiselect(key="mask_exclude_pick")
        assert "김민준" in ms.options
        _ack_all(at)
        _btn(at, "초안 생성").click().run()
        ms = at.multiselect(key="mask_exclude_pick")
        ms.set_value(["김민준"]).run()
        _ack_all(at)
        _btn(at, "초안 생성").click().run()

    _run(at, go)
    assert not at.exception
    assert len(seen) == 2
    assert "김민준" not in seen[0] and "비공개" in seen[0]
    assert "김민준" in seen[1]
    assert at.session_state["mask_exclude"] == ["김민준"]


# ── 7. 단일 초안: 반영 안 된 관찰 메모 + 메모 넣어 다시 쓰기 + NEIS 정리본 ──
def test_uncovered_memo_and_refine(make_app, monkeypatch):
    monkeypatch.setattr(
        gemini,
        "generate_draft_with_gemini",
        lambda *a, **k: "몬티홀 문제를 스스로 코드로 검증함. 확률 개념을 정리함.",
    )
    fb = []

    def fake_refine(draft, feedback, *a, **k):
        fb.append(feedback)
        return draft + " 발표 자료에 출처를 빠짐없이 표기함."

    monkeypatch.setattr(gemini, "refine_draft_with_gemini", fake_refine)
    at = make_app()

    def go(at):
        at.toggle(key="auto_polish").set_value(False).run()
        _mode2(at)
        at.text_input(key="major").input("수학교육과").run()
        at.text_area(key="observations_text").input(
            "몬티홀 문제를 스스로 코드로 검증함\n발표 자료에 출처를 빠짐없이 표기함"
        ).run()
        _ack_all(at)
        _btn(at, "초안 생성").click().run()

    _run(at, go)
    assert not at.exception
    assert "반영되지 않은 관찰 메모 1개" in _md(at)
    # 의도 변경(클릭 줄이기 1단계): NEIS 정리본은 접힌 편집칸 대신 복사 아이콘이 있는 코드 칸 +
    # 주 버튼 '📥 NEIS용 파일 내려받기'(정리본 기준)로 바로 보인다.
    assert any("몬티홀" in str(c.value) for c in at.code)
    assert any("NEIS용 파일 내려받기" in str(b.proto.label) for b in at.get("download_button"))
    _run(at, lambda a: _btn(a, "이 메모를 넣어 다시 쓰기").click().run())
    assert not at.exception
    assert len(fb) == 1 and "출처" in fb[0]
    assert "출처" in at.session_state["draft_text"]
    assert "반영되지 않은 관찰 메모" not in _md(at)
