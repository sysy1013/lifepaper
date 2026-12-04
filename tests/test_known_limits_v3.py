# -*- coding: utf-8 -*-
"""알려진 한계 해소 회귀 테스트 (3차).

1) 작업 파일: 단일 검토 오탈자 결과 + 명렬표 원본 표 정보(학생 자료 없음) 저장·복원, 이전 v2/v1 호환
2) 작업 파일 개인정보: '생성 맥락(자기평가서 원문 등)도 저장' 선택(기본 끔) — 끄면 원문이 파일에 없음,
   복원 후 '실패만 다시 시도' 대신 '전체 다시 만들기' 안내
3) 이름 탐지: 'OOO 학생' 문맥에서 닫힌 목록 밖 성씨 + 은·인·운 끝 이름(채하은·표지운·변서인) 탐지,
   관형형·집단 낱말·교과 용어 오탐 방지
4) 로그인 전체 지연 단계 설정(LP_GLOBAL_FAIL_STEP 등) — 환경변수·secrets, 기본값·범위 자르기

Gemini 호출부는 모두 가짜 — 실제 API는 부르지 않는다.
"""
import hashlib
import json
import os

import pytest

from core import appkit, gemini
from core.appkit import GlobalFailureCounter, login_tier_settings, text_sig
from core.masking import detect_pii
from core.workfile import (
    WORKFILE_FORMAT,
    build_workfile,
    normalize_review_proofread,
    normalize_roster_src,
    parse_workfile,
    snapshot_summary,
)

_APP_PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKE_KEY = "test-" + "not-a-real-key"
REVIEW_TEXT = "실험 결과를 그래프로 정리했다. 조원과 토의함."
SIG = text_sig(REVIEW_TEXT)
HEX = "ab" * 32
SELF_EVAL = "자기평가 원문: 화학 실험에서 촉매 농도를 바꿔 반응 속도를 비교함."


def _review_snap():
    return {
        "review": {
            "result": {"text": REVIEW_TEXT, "findings": [], "segments": [], "ai_ok": True},
            "proofread": [
                {
                    "part": -1,
                    "sig": SIG,
                    "items": [
                        {"wrong": "됬다", "correct": "됐다", "reason": "맞춤법", "context": "정리됬다"},
                        {"wrong": "", "correct": "x"},  # 빈 항목은 버림
                    ],
                },
                {"part": 3, "sig": HEX, "items": []},  # 검사했지만 오탈자 없음
                {"part": 3, "sig": HEX, "items": [{"wrong": "중복"}]},  # 같은 구간 두 번째 → 버림
                {"part": 99, "sig": HEX, "items": []},  # 범위 밖
                {"part": True, "sig": HEX, "items": []},  # bool 거부
                {"part": 1, "sig": "not-hex", "items": []},  # 서명 형식 거부
                {"part": 2, "sig": HEX, "items": "x"},  # 항목 형식 거부
                "junk",
            ],
        },
        "batch_review": [
            {"name": "김철수", "text": "실험을 정리함.", "findings": [], "error": "", "ai_ok": True},
        ],
        "batch_review_src": {"sig": HEX, "name_col": "이름", "text_col": "내용"},
        "batch_drafts": [
            {"name": "a", "draft": "초안 A.", "error": ""},
            {"name": "b", "draft": "", "error": "ConnectionError: network down"},
        ],
        "batch_drafts_ctx": {
            "inputs": [["a", SELF_EVAL, "", ""], ["b", "실패표시 자기평가", "", ""]],
            "notes": ["관찰 메모 비밀", ""],
            "prev_years": ["", ""],
            "performance": "수행평가",
            "subject": "화학",
            "major": "",
            "style_examples": [],
            "target_len": 500,
            "category": "세특",
            "limit": 0,
            "auto_polish": False,
            "eval_cols": {"sig": HEX, "name_col": "이름", "content_cols": ["활동"], "notes_col": None},
        },
    }


# ══════════════════════════════════════════════
# 1) 오탈자 · 명렬표 원본 표 정보
# ══════════════════════════════════════════════
def test_review_proofread_roundtrip_sanitized():
    out = parse_workfile(build_workfile(_review_snap()))
    proof = out["review"]["proofread"]
    assert [e["part"] for e in proof] == [-1, 3]
    assert proof[0]["sig"] == SIG
    assert proof[0]["items"] == [{"wrong": "됬다", "correct": "됐다", "reason": "맞춤법", "context": "정리됬다"}]
    assert proof[1]["items"] == []
    assert "오탈자 검사(1건)" in snapshot_summary(out)


def test_review_proofread_needs_result_and_is_capped():
    from core.workfile import MAX_PROOF_ITEMS, MAX_SEGMENTS

    snap = _review_snap()
    snap["review"]["result"] = None
    assert parse_workfile(build_workfile(snap))["review"]["proofread"] == []
    many = [{"part": i - 1, "sig": HEX, "items": []} for i in range(MAX_SEGMENTS + 30)]
    assert len(normalize_review_proofread(many)) == MAX_SEGMENTS + 1
    big = [{"part": -1, "sig": HEX, "items": [{"wrong": f"w{i}"} for i in range(MAX_PROOF_ITEMS + 40)]}]
    assert len(normalize_review_proofread(big)[0]["items"]) == MAX_PROOF_ITEMS
    # 문자열 정리: 보이지 않는 문자·길이 상한
    zw = chr(0x200B)  # 보이지 않는 문자(소스에 직접 쓰지 않음)
    odd = [{"part": -1, "sig": HEX, "items": [{"wrong": "됬" + zw + "다" + "가" * 5000}]}]
    w = normalize_review_proofread(odd)[0]["items"][0]["wrong"]
    assert zw not in w and w.startswith("됬다") and len(w) <= 2000


def test_roster_src_roundtrip_and_validation():
    out = parse_workfile(build_workfile(_review_snap()))
    assert out["batch_review_src"] == {"sig": HEX, "name_col": "이름", "text_col": "내용"}
    assert out["batch_drafts_src"]["name_col"] == "이름"
    assert normalize_roster_src({"sig": "zz", "name_col": "a", "text_col": "b"}) is None
    assert normalize_roster_src({"sig": HEX, "name_col": 1, "text_col": "b"}) is None
    assert normalize_roster_src({"sig": HEX, "name_col": " ", "text_col": "b"}) is None
    assert normalize_roster_src({"sig": HEX, "name_col": "a" * 999, "text_col": "b"})["name_col"] == "a" * 200
    # 일괄 검토 결과가 없으면 원본 표 정보도 버린다
    snap = _review_snap()
    snap["batch_review"] = []
    assert parse_workfile(build_workfile(snap))["batch_review_src"] is None


def test_old_v2_and_v1_files_still_load():
    old_v2 = {"format": WORKFILE_FORMAT, "version": 2, "review": {"result": {"text": "본문", "findings": []}}}
    out = parse_workfile(json.dumps(old_v2).encode())
    assert out["review"]["proofread"] == [] and out["batch_review_src"] is None
    assert out["context_saved"] is None
    v1 = {
        "format": WORKFILE_FORMAT,
        "version": 1,
        "batch_drafts": [{"name": "a", "draft": "x", "error": ""}],
        "batch_review_src": {"sig": HEX, "name_col": "a", "text_col": "b"},
        "batch_drafts_src": {"sig": HEX, "name_col": "a", "content_cols": []},
    }
    out = parse_workfile(json.dumps(v1).encode())
    assert out["batch_review_src"] is None and out["batch_drafts_src"] is None


# ══════════════════════════════════════════════
# 2) 생성 맥락 저장 선택
# ══════════════════════════════════════════════
def test_context_opt_out_removes_self_eval_text():
    data = build_workfile(_review_snap(), include_context=False)
    text = data.decode("utf-8")
    assert SELF_EVAL not in text and "관찰 메모 비밀" not in text and "실패표시 자기평가" not in text
    out = parse_workfile(data)
    assert out["batch_drafts_ctx"] is None and out["context_saved"] is False
    # 원본 표 정보(열 이름·해시)는 남는다 — 학생 자료 아님
    assert out["batch_drafts_src"] == {"sig": HEX, "name_col": "이름", "content_cols": ["활동"], "notes_col": None}
    full = parse_workfile(build_workfile(_review_snap(), include_context=True))
    assert full["context_saved"] is True and full["batch_drafts_ctx"]["inputs"][0][1] == SELF_EVAL


# ══════════════════════════════════════════════
# 3) 이름 탐지: 'OOO 학생'
# ══════════════════════════════════════════════
@pytest.mark.parametrize(
    "name",
    [
        "채하은", "표지운", "변서인", "염다인", "육하은", "탁지운", "봉서은", "곡하은", "뇌하은",
        "경지인", "편하은", "채도운", "빙서준", "추하린", "방서원", "김하은", "이서인", "박지운",
    ],
)
def test_title_context_catches_open_surname_names(name):
    assert name in detect_pii([f"{name} 학생은 실험 결과를 정리함."])
    assert name in detect_pii([f"이번 활동에서 {name}학생이 발표함."])


@pytest.mark.parametrize(
    "word",
    [
        "표현형", "염색체", "변화량", "성실한", "우수한", "어려운", "가벼운", "고마운", "새로운", "무서운",
        "귀여운", "반가운", "즐거운", "가까운", "놀라운", "외로운", "해로운", "차가운", "외국인", "한국인",
        "미국인", "장애인", "공적인", "후배인", "수줍은", "상받은", "도와준", "알려준", "동아리", "기숙사",
        "방과후", "우리반", "방송부", "응원단", "고학년", "졸업생", "남다른", "상당수", "대다수", "나머지",
        "부반장", "이끄는", "부족한", "소심한", "배운", "고운", "이런", "신입", "전학", "모든", "해당",
    ],
)
def test_title_context_false_positive_guards(word):
    assert detect_pii([f"{word} 학생이 실험 결과를 정리함."]) == []


def test_title_context_mixed_text():
    text = "채하은 학생은 표현형 학생 실험을 이끌었고, 어려운 학생을 도와준 학생으로 변서인 학생과 협력함."
    found = detect_pii([text])
    assert set(found) == {"채하은", "변서인"}


# ══════════════════════════════════════════════
# 4) 로그인 지연 단계 설정
# ══════════════════════════════════════════════
def test_login_tier_defaults():
    s = login_tier_settings(env={}, secrets=None)
    assert s == {
        "LP_GLOBAL_FAIL_STEP": 60.0,
        "LP_GLOBAL_SUSTAIN_WINDOW": 900.0,
        "LP_GLOBAL_DELAY_MAX": 20.0,
        "LP_AUTH_DELAY_CAP": 30.0,
    }


def test_login_tier_env_secrets_priority_and_clamp():
    env = {"LP_GLOBAL_FAIL_STEP": "25", "LP_AUTH_DELAY_CAP": " 12.5 ", "LP_GLOBAL_DELAY_MAX": ""}
    secrets = {"LP_GLOBAL_FAIL_STEP": 999, "LP_GLOBAL_DELAY_MAX": 40, "LP_GLOBAL_SUSTAIN_WINDOW": "1e9"}
    s = login_tier_settings(env=env, secrets=secrets)
    assert s["LP_GLOBAL_FAIL_STEP"] == 25.0  # 환경변수 우선
    assert s["LP_AUTH_DELAY_CAP"] == 12.5
    assert s["LP_GLOBAL_DELAY_MAX"] == 40.0  # 빈 환경변수 → secrets
    assert s["LP_GLOBAL_SUSTAIN_WINDOW"] == 86_400.0  # 상한으로 자름
    low = login_tier_settings(env={"LP_GLOBAL_FAIL_STEP": "0", "LP_AUTH_DELAY_CAP": "-5"})
    assert low["LP_GLOBAL_FAIL_STEP"] == 10.0 and low["LP_AUTH_DELAY_CAP"] == 1.0
    for bad in ("abc", "nan", "inf", "-inf"):
        assert login_tier_settings(env={"LP_GLOBAL_DELAY_MAX": bad})["LP_GLOBAL_DELAY_MAX"] == 20.0
    assert login_tier_settings(env={"LP_GLOBAL_FAIL_STEP": "33.9"})["LP_GLOBAL_FAIL_STEP"] == 33.0

    class _Boom:
        def get(self, k):
            raise RuntimeError("secrets 읽기 실패")

    assert login_tier_settings(env={}, secrets=_Boom())["LP_AUTH_DELAY_CAP"] == 30.0


def test_login_tier_settings_drive_counter():
    s = login_tier_settings(env={"LP_GLOBAL_FAIL_STEP": "10", "LP_GLOBAL_DELAY_MAX": "8"})
    t = [1000.0]
    g = GlobalFailureCounter(
        clock=lambda: t[0],
        sustain_window_s=s["LP_GLOBAL_SUSTAIN_WINDOW"],
        sustain_threshold=int(s["LP_GLOBAL_FAIL_STEP"]),
        max_total_penalty=s["LP_GLOBAL_DELAY_MAX"],
    )
    for _ in range(10):
        g.record()
        t[0] += 30
    assert g.level() == 1
    for _ in range(200):
        g.record()
    assert g.penalty() == pytest.approx(8.0)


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


def _mode2(at):
    from core.appkit import MODE_DRAFT

    mode = next(r for r in at.radio if MODE_DRAFT in r.options)
    mode.set_value(MODE_DRAFT).run()


def test_app_restores_single_review_proofread(make_app, monkeypatch):
    _no_ai(monkeypatch)
    snap = _review_snap()
    snap.pop("batch_drafts")
    snap.pop("batch_drafts_ctx")
    at = make_app()
    _run(at, lambda a: _restore(a, build_workfile(snap)))
    assert not at.exception
    ss = at.session_state
    assert ss["proofread_review"][0]["wrong"] == "됬다"
    assert ss["proofread_review__sig"] == SIG
    assert ss["proofread_review__3"] == [] and ss["proofread_review__3__sig"] == HEX
    txt = _texts(at)
    assert "오탈자 검사(1건)" in txt
    assert "학생 개인정보가 가리지 않은 채" in txt  # 복원 안내에 개인정보 경고
    assert ss["batch_review_src"] == {"sig": HEX, "name_col": "이름", "text_col": "내용"}


def test_app_workfile_context_checkbox_default_off(make_app):
    at = make_app()
    cb = at.checkbox(key="workfile_save_context")
    assert cb.value is False
    assert "자기평가서 원문" in str(cb.label)
    assert "전체 다시 만들기" in str(cb.proto.help)


def test_app_restore_without_context_offers_rerun_all(make_app, monkeypatch):
    _no_ai(monkeypatch)
    data = build_workfile(_review_snap(), include_context=False)
    at = make_app()

    def go(at):
        _restore(at, data)
        assert "생성 맥락(자기평가서 원문) 없이 저장" in _texts(at)
        _mode2(at)

    _run(at, go)
    assert not at.exception
    txt = _texts(at)
    assert "실패한 1명만 다시 만들 수 없습니다" in txt
    assert _has_btn(at, "전체 다시 만들기") and not _has_btn(at, "실패 1명만 다시 시도")
    ctx = at.session_state["batch_drafts_ctx"]
    assert ctx["inputs"] == [] and ctx["eval_cols"]["sig"] == HEX


def test_app_roster_roundtrip_button_returns_after_restore(make_app, monkeypatch):
    """명렬표 원본 표 정보가 복원되면, 같은 표를 다시 올렸을 때 '명렬표에 결과 붙여 내려받기'가 다시 보인다."""
    _no_ai(monkeypatch)
    csv = "이름,내용\n김철수,실험을 정리함.\n이영희,설문을 분석함.\n".encode("utf-8")
    sig = hashlib.sha256(csv).hexdigest()
    snap = {
        "batch_review": [
            {"name": "김철수", "text": "실험을 정리함.", "findings": [], "error": "", "ai_ok": True},
            {"name": "이영희", "text": "설문을 분석함.", "findings": [], "error": "", "ai_ok": True},
        ],
        "batch_review_src": {"sig": sig, "name_col": "이름", "text_col": "내용"},
    }

    def labels(at):
        return [str(b.proto.label) for b in at.get("download_button")]

    def go(at):
        _restore(at, build_workfile(snap))
        method = next(r for r in at.radio if any(str(o).startswith("파일 올리기") for o in r.options))
        method.set_value(next(o for o in method.options if str(o).startswith("파일 올리기"))).run()
        at.file_uploader(key="review_files").set_value([("명렬표.csv", csv, "text/csv")]).run()
        at.selectbox(key="roster_name_col").set_value("이름").run()
        at.selectbox(key="roster_text_col").set_value("내용").run()

    at = make_app()
    _run(at, go)
    assert not at.exception
    assert any("명렬표에 결과 붙여" in x for x in labels(at))

    # 원본 표 정보가 없는 이전 파일이면 버튼이 없다(다른 표에 잘못 붙이지 않음).
    snap.pop("batch_review_src")
    at2 = make_app()
    _run(at2, go)
    assert not at2.exception
    assert not any("명렬표에 결과 붙여" in x for x in labels(at2))


def test_app_login_delay_cap_from_env(make_app, monkeypatch):
    monkeypatch.delenv("LP_REQUIRE_AUTH", raising=False)
    monkeypatch.setenv("LP_AUTH_DELAY_CAP", "3")
    slept: list[float] = []
    monkeypatch.setattr(appkit, "auth_sleep", slept.append)
    monkeypatch.setattr(appkit.GlobalFailureCounter, "penalty", lambda self: 12.0)
    pw = "pw-" + "correct"
    at = make_app(auth=False, password=pw)
    _run(at, lambda a: a.text_input(key="app_password_input").input("wrong").run())
    assert not at.exception
    assert slept == [3.0]  # 전체 지연 12초 → 설정 상한 3초로 자름
    _run(at, lambda a: a.text_input(key="app_password_input").input(pw).run())
    assert at.session_state["auth_ok"] is True
