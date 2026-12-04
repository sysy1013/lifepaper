# -*- coding: utf-8 -*-
"""알려진 한계 해소 회귀 테스트.

1) 작업 파일 v2: 검토 결과·수정본·품질·일괄 검토 저장/복원(엄격 검증, v1 호환, 크기 상한)
2) 일괄 초안 복원 후 '실패만 다시 시도'(생성 맥락 저장) / 맥락 없으면 안내 + '전체 다시 만들기'
3) 실행 중간 멈춤(stop_run)에도 작업 파일 패널이 그려짐
4) 대안 비용: 호출 전 추정은 실제 usage 평균, 호출 후 실제 토큰·비용 표시
5) 이름 자동 탐지: 닫힌 성씨 목록 밖 이름(이름표·'학생' 문맥) + 교과 용어 오탐 방지
6) 로그인: 전체 실패 지속 시 지연 단계 상승(하드 잠금 없음) — sleeper 주입(time.sleep 전역 패치 금지)

Gemini 호출부는 모두 가짜 — 실제 API는 부르지 않는다.
"""
import json
import os
_APP_PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")  # streamlit≥1.62: 상대경로는 호출 파일 기준

import pytest

from core import appkit, gemini
from core.alternatives import actual_cost_usd, estimate_alt_cost_usd, observed_row
from core.appkit import (
    AUTH_TOTAL_DELAY_CAP,
    MODE_DRAFT,
    GlobalFailureCounter,
    LoginLimiter,
    attempt_login,
)
from core.masking import detect_pii
from core.workfile import (
    WORKFILE_FORMAT,
    WORKFILE_VERSION,
    build_workfile,
    parse_workfile,
    snapshot_summary,
)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKE_KEY = "test-" + "not-a-real-key"
FAIL = "실패표시"
TEXT_A = "실험 결과를 그래프로 정리하고 조원과 토의함."
TEXT_B = f"{FAIL} 설문 자료를 표로 정리해 발표함."


class _Clock:
    def __init__(self, t: float = 1000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t


# ══════════════════════════════════════════════
# 1) 작업 파일 v2 — 순수 로직
# ══════════════════════════════════════════════
REVIEW_TEXT = "홍길동이 TOEIC 900점을 취득함. 실험을 정리함."


def _v2_snap():
    return {
        "inputs": {"input_text": REVIEW_TEXT},
        "review": {
            "result": {
                "text": REVIEW_TEXT,
                "findings": [
                    {
                        "word": "TOEIC 900점",
                        "reason": "공인어학시험 성적",
                        "severity": "위반",
                        "source": "rule",
                        "start": 5,
                        "end": 14,
                        "spans": [[5, 14], [0, 9999], "bad"],
                        "subject": "[클릭](https://evil.example/x)",
                        "Evil-Key": "x",
                        "__class__": "x",
                        "nested": {"a": 1},
                        "level": 2,
                    },
                    {"reason": "단어 없음"},
                ],
                "segments": [["![img](https://evil/x.png)", REVIEW_TEXT], ["bad"]],
                "ai_ok": "yes",
                "ai_error": "[링크](https://evil.example) 오류",
            },
            "revised_text": "영어 지문을 꾸준히 요약함. 실험을 정리함.",
            "quality": {
                "scores": [
                    {"criterion": "구체성", "score": 4, "comment": "좋음"},
                    {"criterion": "개별성", "score": float("nan"), "comment": "x"},
                    {"criterion": "탐구", "score": 9, "comment": "범위 밖"},
                ],
                "overall": "전반적으로 구체적임.",
                "improvements": ["진로 연계 보강", 5],
            },
        },
        "batch_review": [
            {
                "name": "김철수",
                "text": TEXT_A,
                "findings": [{"word": "그래프", "reason": "테스트", "severity": "주의"}],
                "error": "",
                "ai_ok": True,
                "revised": "수정본 A. 실험을 설계함.",
                "quality": {"scores": [{"criterion": "구체성", "score": 3, "comment": ""}]},
                "proofread": [{"wrong": "됬다", "correct": "됐다", "reason": "맞춤법"}],
            },
            {"name": "", "text": "이름 없음"},
        ],
        "batch_drafts": [
            {"name": "a", "draft": "초안 A.", "error": ""},
            {"name": "b", "draft": "", "error": "ConnectionError: network down"},
        ],
        "batch_drafts_ctx": {
            "inputs": [["a", TEXT_A, "", ""], ["b", TEXT_B, "", ""]],
            "notes": ["", ""],
            "prev_years": ["", ""],
            "performance": "잔반 데이터를 분석함.",
            "subject": "정보",
            "major": "",
            "style_examples": [],
            "target_len": 500,
            "category": "세특",
            "limit": 500,
            "auto_polish": False,
            "eval_cols": None,
        },
    }


def _parse_v2_doc(data: bytes) -> dict:
    """작업 파일 JSON을 직접 고쳐 넣기 위한 도우미(NaN은 JSON에 못 들어가므로 build가 걸러 냄)."""
    return json.loads(data.decode("utf-8"))


def test_workfile_v2_roundtrip_and_strict_sanitize():
    snap = _v2_snap()
    # NaN은 JSON 상수 거부 대상이라 build 전에 빼 둔다(정규화 단계에서 걸러지는지 별도 확인).
    snap["review"]["result"]["findings"][0]["ratio"] = 0.5
    data = build_workfile(snap)
    doc = _parse_v2_doc(data)
    assert doc["version"] == WORKFILE_VERSION == 2
    out = parse_workfile(data)

    res = out["review"]["result"]
    assert res["text"] == REVIEW_TEXT
    assert res["ai_ok"] is True  # bool 아닌 값 → 기본값
    assert len(res["findings"]) == 1  # word 없는 항목은 버림
    f = res["findings"][0]
    assert f["word"] == "TOEIC 900점" and f["start"] == 5 and f["end"] == 14
    assert f["spans"] == [[5, 14]]  # 범위 밖·형식 오류 위치는 버림
    assert "Evil-Key" not in f and "__class__" not in f and "nested" not in f
    assert f["level"] == 2 and f["ratio"] == 0.5
    # 화면 라벨로 쓰이는 과목명·오류 문구는 마크다운 링크·이미지·URL 무력화
    assert "](" not in f["subject"] and "://" not in f["subject"]
    assert len(res["segments"]) == 1 and res["segments"][0][1] == REVIEW_TEXT
    assert "://" not in res["segments"][0][0] and "!" not in res["segments"][0][0]
    assert "[" not in res["segments"][0][0]
    assert "[" not in res["ai_error"] and "://" not in res["ai_error"]

    assert out["review"]["revised_text"].startswith("영어 지문을")
    q = out["review"]["quality"]
    assert [s["criterion"] for s in q["scores"]] == ["구체성"]  # 범위 밖 점수 버림
    assert q["improvements"] == ["진로 연계 보강"]

    br = out["batch_review"]
    assert [b["name"] for b in br] == ["김철수"]
    assert br[0]["revised"].startswith("수정본 A") and br[0]["error"] == ""
    assert br[0]["proofread"][0]["wrong"] == "됬다"
    assert br[0]["quality"]["scores"][0]["score"] == 3

    ctx = out["batch_drafts_ctx"]
    assert ctx["inputs"][1] == ("b", TEXT_B, "", "")
    assert ctx["auto_polish"] is False and ctx["target_len"] == 500
    summary = snapshot_summary(out)
    assert "검토 결과" in summary and "수정본" in summary and "일괄 검토 1명" in summary


def test_workfile_v2_rejects_bad_types_and_nan_in_quality():
    doc = {
        "format": WORKFILE_FORMAT,
        "version": 2,
        "review": {
            "result": {"text": "본문", "findings": "notalist", "segments": {"x": 1}},
            "revised_text": 123,
            "quality": {"scores": [{"criterion": "x", "score": True}]},
        },
        "batch_review": "notalist",
        "batch_drafts": [{"name": "a", "draft": "x"}],
        "batch_drafts_ctx": {"inputs": [["a", "t", "", ""], ["b", "t", "", ""]]},  # 학생 수 불일치
    }
    out = parse_workfile(json.dumps(doc).encode())
    assert out["review"]["result"]["findings"] == []
    assert out["review"]["result"]["segments"] == []
    assert out["review"]["revised_text"] == ""
    assert out["review"]["quality"] is None  # bool 점수는 숫자로 보지 않음
    assert out["batch_review"] == []
    assert out["batch_drafts_ctx"] is None
    # 생성 맥락 항목에 문자열 아닌 값이 섞이면 통째로 버린다
    doc["batch_drafts"] = [{"name": "a"}]
    doc["batch_drafts_ctx"] = {"inputs": [["a", {"x": 1}, "", ""]]}
    assert parse_workfile(json.dumps(doc).encode())["batch_drafts_ctx"] is None


def test_workfile_v1_backward_compat_ignores_v2_sections():
    doc = {
        "format": WORKFILE_FORMAT,
        "version": 1,
        "inputs": {"performance_text": "ok"},
        "batch_drafts": [{"name": "a", "draft": "x", "error": ""}],
        # v1 파일에 v2 구역 이름이 섞여 있어도 쓰지 않는다
        "review": {"result": {"text": "주입", "findings": []}},
        "batch_review": [{"name": "x", "text": "주입"}],
        "batch_drafts_ctx": {"inputs": [["a", "t", "", ""]]},
    }
    out = parse_workfile(json.dumps(doc).encode())
    assert out["version"] == 1
    assert out["inputs"] == {"performance_text": "ok"}
    assert out["review"]["result"] is None
    assert out["batch_review"] == [] and out["batch_drafts_ctx"] is None
    assert out["batch_drafts"][0]["name"] == "a"


def test_workfile_findings_count_capped():
    from core.workfile import MAX_FINDINGS

    snap = {
        "review": {
            "result": {
                "text": "가" * 100,
                "findings": [{"word": f"w{i}", "reason": "r"} for i in range(MAX_FINDINGS + 50)],
            }
        }
    }
    out = parse_workfile(build_workfile(snap))
    assert len(out["review"]["result"]["findings"]) == MAX_FINDINGS


def test_workfile_size_cap_omits_heavy_sections():
    snap = _v2_snap()
    snap["batch_review"] = [{"name": f"학생{i}", "text": "가" * 20_000, "findings": [], "error": ""} for i in range(10)]
    data = build_workfile(snap, max_bytes=300_000)
    assert len(data) <= 300_000
    doc = _parse_v2_doc(data)
    assert doc["omitted"][0] == "batch_review" and doc["batch_review"] == []
    out = parse_workfile(data)
    assert out["omitted"] and out["omitted"][0] == "batch_review"
    assert out["review"]["result"] is not None  # 가벼운 구역은 남는다


def test_workfile_v2_no_secrets():
    snap = _v2_snap()
    # 검출 항목 키 형식에 맞아도 비밀값 키 이름은 받지 않는다.
    snap["review"]["result"]["findings"][0]["api_key"] = "AIza-secret-value"
    snap["batch_review"][0]["model_name"] = "x"
    snap["auth_ok"] = True
    text = build_workfile(snap).decode("utf-8")
    assert "AIza-secret-value" not in text
    for k in ("auth_ok", "app_password_input", "_auth_limiter", "_ai_call_meter", "GEMINI_API_KEY", "api_key", "model_name"):
        assert f'"{k}"' not in text


# ══════════════════════════════════════════════
# 4) 비용: 실제 usage 기반 추정 · 호출 후 실제 비용
# ══════════════════════════════════════════════
class _Meta:
    def __init__(self, p, o, t=0):
        self.prompt_token_count = p
        self.candidates_token_count = o
        self.thoughts_token_count = t
        self.total_token_count = p + o + t


class _Resp:
    def __init__(self, p, o, t=0):
        self.usage_metadata = _Meta(p, o, t)


def test_capture_usage_is_per_call_and_nests():
    with gemini.capture_usage() as outer:
        gemini._record_usage("gemini-3.6-flash", _Resp(100, 50))
        with gemini.capture_usage() as inner:
            gemini._record_usage("gemini-3.1-flash-lite", _Resp(10, 5, 5))
        assert gemini.usage_totals(inner)["input_tokens"] == 10
    tot = gemini.usage_totals(outer)
    assert tot["calls"] == 2 and tot["input_tokens"] == 110 and tot["thoughts_tokens"] == 5
    # 캡처 밖 호출은 잡히지 않는다
    gemini._record_usage("gemini-3.6-flash", _Resp(999, 999))
    assert gemini.usage_totals(outer)["input_tokens"] == 110


def test_alt_cost_estimate_uses_observed_tokens():
    upper = estimate_alt_cost_usd("gemini-3.6-flash", 100, on="2026-06-01")
    with gemini.capture_usage() as acc:
        gemini._record_usage("gemini-3.6-flash", _Resp(400, 60, 40))
    row = observed_row(acc, 100)
    assert row == {"input_tokens": 400, "output_tokens": 100, "chars": 100}
    est = estimate_alt_cost_usd("gemini-3.6-flash", 100, on="2026-06-01", observed=[row])
    assert est == pytest.approx((400 * 0.75 + 100 * 3.75) / 1_000_000)
    assert est < upper  # 글자 수 상한보다 실제 기반이 작다(이 예시)
    usd, tot = actual_cost_usd(acc, on="2026-06-01")
    assert usd == pytest.approx(est) and tot["input_tokens"] == 400
    assert actual_cost_usd({}) is None and observed_row({}, 10) is None
    # 기록이 이상하면(토큰 0) 상한 추정으로 돌아간다
    assert estimate_alt_cost_usd("gemini-3.6-flash", 100, on="2026-06-01", observed=[{"x": 1}]) == upper


# ══════════════════════════════════════════════
# 5) 이름 자동 탐지 — 닫힌 성씨 목록 밖
# ══════════════════════════════════════════════
@pytest.mark.parametrize(
    "text,name",
    [
        ("이름: 탁서진\n실험을 정리함.", "탁서진"),
        ("성명 채수아 — 토론 준비 과정을 기록함.", "채수아"),
        ("표지민 학생은 실험을 설계함.", "표지민"),
        ("제출자: 표지민", "표지민"),
        ("학생 이름: 채수아", "채수아"),
        ("이름: 남궁민수", "남궁민수"),
        ("남궁민수 학생은 발표함.", "남궁민수"),
    ],
)
def test_open_surname_names_caught(text, name):
    assert name in detect_pii([text])


@pytest.mark.parametrize(
    "text",
    [
        "표현형이 다른 개체의 표현형을 비교하고 염색체 수와 염색체 구조, 변화량과 변화량의 비율을 계산함.",
        "표현형 학생 실험, 염색체 학생 발표, 변화량 학생 정리",
        "성명 발표문을 읽음. 성명서를 작성함. 이름 짓기를 함. 이름 붙이기 활동.",
        "성실한 학생, 어려운 학생, 이끄는 학생, 해당 학생, 모든 학생, 참여 학생",
        "작성자 본인의 생각을 정리함.",
    ],
)
def test_open_surname_false_positive_guards(text):
    found = detect_pii([text])
    for w in ("표현형", "염색체", "변화량", "발표문", "어려운", "이끄는", "본인의"):
        assert w not in found
    assert found == []


# ══════════════════════════════════════════════
# 6) 로그인 — 전체 실패 지속 시 지연 상승(잠금 없음), sleeper 주입
# ══════════════════════════════════════════════
def test_global_counter_sustained_escalation_and_decay():
    clock = _Clock()
    g = GlobalFailureCounter(
        window_s=60, threshold=20, step=0.5, max_penalty=5, clock=clock,
        sustain_window_s=900, sustain_threshold=60, max_total_penalty=20,
    )
    # 15분 동안 10초마다 1번(분당 6회 — 급증 기준 20회 미만)
    for _ in range(60):
        g.record()
        clock.t += 10
    assert g.recent() < 20
    assert g.level() == 1 and g.penalty() == pytest.approx(1.0)  # step × 2^1
    for _ in range(30):
        g.record()
        clock.t += 5
    # 짧은 창은 아직 기준 미만, 긴 창 단계 상승(지연 2배씩) — 상한 20초
    lv = g.level()
    assert lv >= 1 and g.penalty() >= 1.0
    for _ in range(400):
        g.record()
    assert g.penalty() == pytest.approx(20.0)  # 상한(잠금 아님)
    clock.t += 1000  # 지속 창이 지나면 원래대로
    assert g.level() == 0 and g.penalty() == 0


def test_attempt_login_never_hard_locks_legit_user_under_global_attack():
    clock = _Clock()
    lim = LoginLimiter(max_fails=8, lockout_s=300, base_delay=0.5, max_delay=10, clock=clock)
    g = GlobalFailureCounter(
        window_s=60, threshold=20, step=0.5, max_penalty=5, clock=clock,
        sustain_window_s=900, sustain_threshold=60, max_total_penalty=20,
    )
    slept: list[float] = []
    # 공격자: 여러 세션(세션마다 새 상태)에서 계속 실패
    for i in range(200):
        attacker = {}
        out, _ = attempt_login("wrong", "right", attacker, lim, g, sleeper=slept.append)
        assert out == "fail"
        clock.t += 2
    assert g.level() >= 1
    assert slept and max(slept) <= AUTH_TOTAL_DELAY_CAP
    # 정상 사용자(새 세션): 지연은 있지만 통과한다
    slept.clear()
    user = {}
    out, delay = attempt_login("right", "right", user, lim, g, sleeper=slept.append)
    assert out == "ok" and delay > 0 and slept == [delay]
    assert delay <= AUTH_TOTAL_DELAY_CAP
    # 세션 잠금은 그 세션에만(8회) — 다른 세션은 계속 시도 가능
    s = {}
    for _ in range(8):
        attempt_login("wrong", "right", s, lim, g, sleeper=lambda d: None)
    assert attempt_login("right", "right", s, lim, g, sleeper=lambda d: None)[0] == "locked"
    assert attempt_login("right", "right", {}, lim, g, sleeper=lambda d: None)[0] == "ok"
    assert attempt_login("", "right", {}, lim, g)[0] == "empty"


def test_attempt_login_uses_module_sleeper(monkeypatch):
    seen = []
    monkeypatch.setattr(appkit, "auth_sleep", seen.append)
    lim = LoginLimiter(max_fails=8, base_delay=0.5)
    st = {"fails": 2}
    out, delay = attempt_login("x", "y", st, lim, None)
    assert out == "fail" and seen == [delay] and delay == pytest.approx(1.0)


# ══════════════════════════════════════════════
# AppTest
# ══════════════════════════════════════════════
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

    def make(auth=True, password=None):
        def go():
            at = AppTest.from_file(_APP_PY, default_timeout=180)
            at.secrets["GEMINI_API_KEY"] = FAKE_KEY
            if password is not None:
                at.secrets["APP_PASSWORD"] = password
            if auth:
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
        if "위험 신호를 확인했고" in str(cb.label) and not cb.value:
            cb.check()
    at.run()


def _mode2(at):
    mode = next(r for r in at.radio if MODE_DRAFT in r.options)
    mode.set_value(MODE_DRAFT).run()


def _texts(at) -> str:
    parts = [str(m.value) for m in at.markdown] + [str(c.value) for c in at.caption]
    parts += [str(e.value) for e in at.error] + [str(s.value) for s in at.success]
    parts += [str(w.value) for w in at.warning] + [str(i.value) for i in at.info]
    return " ".join(parts)


def _restore(at, data: bytes):
    at.file_uploader(key="workfile_upload").set_value([("work.json", data, "application/json")]).run()
    _btn(at, "이 파일로 복원").click().run()


def _no_ai(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("복원 화면에서 AI를 부르면 안 됨")

    for name in (
        "analyze_with_gemini", "rewrite_with_gemini", "assess_quality_with_gemini",
        "proofread_with_gemini", "generate_draft_with_gemini",
    ):
        monkeypatch.setattr(gemini, name, boom)


def _dl_labels(at) -> list[str]:
    return [str(b.proto.label) for b in at.get("download_button")]


# ── 1) 검토 결과 복원: AI 재호출 없이 결과·수정본·품질·일괄 검토가 보인다 ──
def test_app_restores_review_results_without_ai(make_app, monkeypatch):
    _no_ai(monkeypatch)
    snap = _v2_snap()
    snap.pop("batch_drafts")
    snap.pop("batch_drafts_ctx")
    data = build_workfile(snap)
    at = make_app()
    _run(at, lambda a: _restore(a, data))
    assert not at.exception
    ss = at.session_state
    assert ss["review_result"]["findings"][0]["word"] == "TOEIC 900점"
    assert ss["revised_text"].startswith("영어 지문을")
    assert at.text_area(key="revised_edit").value.startswith("영어 지문을")
    txt = _texts(at)
    assert "복원했습니다" in txt and "검토 결과" in txt
    assert "전반적으로 구체적임" in txt  # 품질 총평
    assert "https://evil" not in txt and "](https" not in txt
    assert any(str(e.label).startswith("📄 김철수") for e in at.expander)
    assert ss["batch_review"][0]["revised"].startswith("수정본 A")


# ── 2) 일괄 초안 복원 후 실패만 다시 시도 ──
def test_app_batch_draft_retry_after_restore(make_app, monkeypatch):
    calls = []

    def fake_gen(subject, major, perf, self_eval, *a, **k):
        calls.append(self_eval)
        return "자료를 정리하고 발표함. 조원과 결과를 토의함."

    monkeypatch.setattr(gemini, "generate_draft_with_gemini", fake_gen)
    data = build_workfile(_v2_snap())
    at = make_app()

    def go(at):
        at.toggle(key="auto_polish").set_value(False).run()
        _restore(at, data)
        _mode2(at)
        _ack_all(at)
        _btn(at, "실패 1명만 다시 시도").click().run()

    _run(at, go)
    assert not at.exception
    assert len(calls) == 1 and FAIL in calls[0]  # 실패한 학생만, 저장된 원문으로
    batch = at.session_state["batch_drafts"]
    assert [b["error"] for b in batch] == ["", ""]
    assert batch[0]["draft"] == "초안 A."  # 성공 초안 유지


def test_app_v1_batch_restore_explains_and_offers_rerun_all(make_app, monkeypatch):
    _no_ai(monkeypatch)
    doc = {
        "format": WORKFILE_FORMAT,
        "version": 1,
        "batch_drafts": [
            {"name": "a", "draft": "초안 A.", "error": ""},
            {"name": "b", "draft": "", "error": "ConnectionError: network down"},
        ],
    }
    at = make_app()

    def go(at):
        _restore(at, json.dumps(doc, ensure_ascii=False).encode("utf-8"))
        _mode2(at)

    _run(at, go)
    assert not at.exception
    assert "실패한 1명만 다시 만들 수 없습니다" in _texts(at)
    assert _has_btn(at, "전체 다시 만들기")
    assert not _has_btn(at, "실패 1명만 다시 시도")
    # 자기평가서를 다시 올리지 않았으면 생성으로 넘어가지 않고 안내만 한다(결과 유지).
    _run(at, lambda a: _btn(a, "전체 다시 만들기").click().run())
    assert not at.exception
    assert "자기평가서 파일(2개 이상)" in _texts(at)
    assert len(at.session_state["batch_drafts"]) == 2


# ── 3) st.stop()이 일어나도 작업 파일 패널이 그려진다 ──
def test_workfile_panel_renders_when_run_stops_early(make_app):
    at = make_app()

    def go(at):
        _mode2(at)
        _btn(at, "초안 생성").click().run()

    _run(at, go)
    assert not at.exception
    assert "수행평가 활동 내용·교사 관찰 메모를 입력" in _texts(at)  # 중간 멈춤 경로
    assert any("지금 작업 내려받기" in x for x in _dl_labels(at))
    assert any(str(e.label).startswith("💾 작업 파일") for e in at.expander)


# ── 4) 대안: 호출 후 실제 사용량, 다음 추정은 실제 평균 기준 ──
def test_app_alt_cost_shows_actual_usage(make_app, monkeypatch):
    monkeypatch.setattr(gemini, "analyze_with_gemini", lambda *a, **k: [])

    def fake_alts(sentence, problems, major, api_key, *a, **k):
        gemini._record_usage("gemini-3.6-flash", _Resp(321, 45, 30))
        return ["영어 지문을 꾸준히 요약함."]

    monkeypatch.setattr(gemini, "suggest_sentence_alternatives", fake_alts)
    at = make_app()

    def go(at):
        method = next(r for r in at.radio if "붙여넣기" in r.options)
        method.set_value("붙여넣기").run()
        at.text_area(key="input_text").input("TOEIC 900점을 취득함. 실험을 정리함.").run()
        _ack_all(at)
        _btn(at, "금지 표현 찾기").click().run()
        _ack_all(at)
        assert "글자 수 기준 상한 추정" in _texts(at)
        _btn(at, "대안 받기").click().run()

    _run(at, go)
    assert not at.exception
    txt = _texts(at)
    assert "실제 사용량(호출 후): 입력 321 · 출력 75 토큰" in txt
    assert at.session_state["_alt_usage"][-1]["input_tokens"] == 321
    _run(at, lambda a: a.run())
    assert "실제 사용량 1회 평균 기준" in _texts(at)


# ── 6) 로그인: 전체 지연 단계가 앱 경로로 이어지되 정상 사용자는 통과 ──
def test_app_login_global_escalation_with_injected_sleeper(make_app, monkeypatch):
    monkeypatch.delenv("LP_REQUIRE_AUTH", raising=False)
    slept: list[float] = []
    monkeypatch.setattr(appkit, "auth_sleep", slept.append)
    # 지속 공격 상황을 흉내: 전체 카운터가 12초 지연·단계 1을 알린다(실제 대기는 sleeper가 받음).
    monkeypatch.setattr(appkit.GlobalFailureCounter, "penalty", lambda self: 12.0)
    monkeypatch.setattr(appkit.GlobalFailureCounter, "level", lambda self: 1)
    pw = "pw-" + "correct"
    at = make_app(auth=False, password=pw)
    _run(at, lambda a: a.text_input(key="app_password_input").input("wrong").run())
    assert not at.exception
    assert slept == [12.0]
    assert any("평소보다 느립니다" in str(e.value) for e in at.error)
    _run(at, lambda a: a.text_input(key="app_password_input").input(pw).run())
    assert not at.exception
    assert slept[-1] == pytest.approx(12.5)  # 세션 지연 0.5 + 전체 12
    assert at.session_state["auth_ok"] is True
