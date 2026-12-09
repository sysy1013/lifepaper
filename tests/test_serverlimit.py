# -*- coding: utf-8 -*-
"""서버 전체 AI 호출 상한(core.serverlimit) — 실제 API 호출 없음(SDK 클라이언트는 가짜)."""

import threading

import pytest

from core import appkit, gemini, serverlimit
from core.gemini import ServerCallLimitError, _make_model


class _Resp:
    def __init__(self, text):
        self.text = text
        self.usage_metadata = None


class _StubModels:
    def __init__(self, behaviors=None):
        self.behaviors = list(behaviors or [])
        self.calls = 0
        self._lock = threading.Lock()

    def generate_content(self, model=None, contents=None, config=None):
        with self._lock:
            i = self.calls
            self.calls += 1
        b = self.behaviors[i] if i < len(self.behaviors) else "ok"
        if isinstance(b, Exception):
            raise b
        return _Resp(b)


class _StubClient:
    def __init__(self, behaviors=None):
        self.models = _StubModels(behaviors)


def _model(behaviors=None):
    m = _make_model("fake-key", "sys", temperature=0.2, thinking=False)
    m._client = _StubClient(behaviors)
    return m


@pytest.fixture
def limits(monkeypatch):
    def set_(per_min=None, per_day=None):
        for key, v in ((serverlimit.PER_MINUTE_KEY, per_min), (serverlimit.PER_DAY_KEY, per_day)):
            if v is None:
                monkeypatch.delenv(key, raising=False)
            else:
                monkeypatch.setenv(key, str(v))

    set_()
    return set_


class _Clock:
    def __init__(self):
        self.t = 1000.0
        self.day = "2026-12-09"

    def now(self):
        return self.t

    def today(self):
        return self.day


# ── 설정 ──
def test_defaults_when_nothing_set(limits, monkeypatch):
    import streamlit as st

    monkeypatch.setattr(st, "secrets", {}, raising=False)
    assert serverlimit.limits() == (serverlimit.DEFAULT_PER_MINUTE, serverlimit.DEFAULT_PER_DAY)


def test_env_override(limits):
    limits(per_min=7, per_day=99)
    assert serverlimit.limits() == (7, 99)


def test_secrets_override_when_env_missing(limits, monkeypatch):
    import streamlit as st

    monkeypatch.setattr(
        st,
        "secrets",
        {serverlimit.PER_MINUTE_KEY: 11, serverlimit.PER_DAY_KEY: "222"},
        raising=False,
    )
    assert serverlimit.limits() == (11, 222)


@pytest.mark.parametrize("bad", ["abc", "0", "-5", "  "])
def test_invalid_or_nonpositive_falls_back_to_default(limits, bad):
    limits(per_min=bad, per_day=bad)
    assert serverlimit.limits() == (serverlimit.DEFAULT_PER_MINUTE, serverlimit.DEFAULT_PER_DAY)


def test_default_values_are_sane():
    # 정상 사용(일괄 4병렬 + 교사 몇 명)은 막지 않고, 세션 상한 500보다 넉넉한 일일 상한
    assert 60 <= serverlimit.DEFAULT_PER_MINUTE <= 300
    assert 1000 <= serverlimit.DEFAULT_PER_DAY <= 10000


# ── 카운터 ──
def test_minute_window_expires():
    c = _Clock()
    lim = serverlimit.ServerCallLimiter(clock=c.now, today=c.today)
    assert lim.acquire(2, 100) is None
    c.t += 30
    assert lim.acquire(2, 100) is None
    assert lim.acquire(2, 100) == serverlimit.MINUTE
    c.t += 30.0  # 첫 호출이 60초 윈도우를 벗어남
    assert lim.acquire(2, 100) is None
    assert lim.acquire(2, 100) == serverlimit.MINUTE
    c.t += 61
    assert lim.acquire(2, 100) is None


def test_rejected_attempt_is_not_counted():
    c = _Clock()
    lim = serverlimit.ServerCallLimiter(clock=c.now, today=c.today)
    assert lim.acquire(1, 100) is None
    for _ in range(5):
        assert lim.acquire(1, 100) == serverlimit.MINUTE
    c.t += 60
    assert lim.acquire(1, 100) is None


def test_daily_limit_and_next_day_reset():
    c = _Clock()
    lim = serverlimit.ServerCallLimiter(clock=c.now, today=c.today)
    for _ in range(3):
        assert lim.acquire(1000, 3) is None
        c.t += 120
    assert lim.acquire(1000, 3) == serverlimit.DAY
    c.t += 3600  # 분 윈도우가 비어도 일일 상한은 그대로
    assert lim.acquire(1000, 3) == serverlimit.DAY
    c.day = "2026-12-10"
    assert lim.acquire(1000, 3) is None


def test_thread_concurrency_never_exceeds_limit():
    lim = serverlimit.ServerCallLimiter()
    results = []
    lock = threading.Lock()
    start = threading.Event()

    def worker():
        start.wait()
        for _ in range(50):
            r = lim.acquire(100, 10_000)
            with lock:
                results.append(r)

    threads = [threading.Thread(target=worker) for _ in range(16)]
    for t in threads:
        t.start()
    start.set()
    for t in threads:
        t.join()
    assert len(results) == 800
    assert results.count(None) == 100
    assert results.count(serverlimit.MINUTE) == 700


def test_reset_helper_clears_counter(limits):
    limits(per_min=1, per_day=1)
    assert serverlimit.acquire() is None
    assert serverlimit.acquire() == serverlimit.DAY
    serverlimit.reset_for_tests()
    assert serverlimit.acquire() is None


# ── 안내 문구 ──
def test_messages_plain_korean():
    m = ServerCallLimitError(serverlimit.MINUTE)
    d = ServerCallLimitError(serverlimit.DAY)
    assert "1분 뒤 다시 눌러 주세요" in str(m)
    assert "내일 다시 이용해 주세요" in str(d) and "관리자" in str(d)
    assert m.kind == serverlimit.MINUTE and d.kind == serverlimit.DAY
    # 숫자(한도·현재 수치)를 드러내지 않는다
    assert not any(ch.isdigit() for ch in str(d))
    assert str(m).count("1") == 1


# ── SDK 호출 경로 ──
def test_over_limit_sends_zero_sdk_calls(limits):
    limits(per_min=1)
    m = _model(["첫 응답"])
    assert m.generate_content("p").text == "첫 응답"
    assert m._client.models.calls == 1
    with pytest.raises(ServerCallLimitError) as ei:
        m.generate_content("p")
    assert ei.value.kind == serverlimit.MINUTE
    assert m._client.models.calls == 1  # 두 번째는 보내지 않음


def test_daily_limit_blocks_sdk(limits):
    limits(per_min=1000, per_day=2)
    m = _model()
    m.generate_content("p")
    m.generate_content("p")
    with pytest.raises(ServerCallLimitError) as ei:
        m.generate_content("p")
    assert ei.value.kind == serverlimit.DAY
    assert m._client.models.calls == 2


def test_thinking_retry_counts_separately(limits):
    limits(per_min=1)
    m = _model([ValueError("thinking_budget is not supported"), "ok"])
    with pytest.raises(ServerCallLimitError):
        m.generate_content("p")
    assert m._client.models.calls == 1  # 사고 설정 재시도는 상한에 막혀 보내지 않음


def test_retries_count_and_stop_immediately(limits, monkeypatch):
    limits(per_min=2)
    monkeypatch.setattr(gemini.time, "sleep", lambda s: None)
    m = _model([RuntimeError("503 unavailable"), RuntimeError("503 unavailable"), "ok"])
    with pytest.raises(ServerCallLimitError):
        gemini._gemini_text(m, "p")
    assert m._client.models.calls == 2  # 재시도 2회째까지만 보내고 3회째는 막힘


def test_fallback_not_attempted_over_limit(limits, monkeypatch):
    limits(per_min=1)
    monkeypatch.setattr(gemini.time, "sleep", lambda s: None)
    assert gemini.get_fallback_models(gemini._primary_model_of(_model()))  # 폴백 모델이 있어야 의미 있음
    m = _model([TimeoutError("request timed out")])
    with pytest.raises(ServerCallLimitError):
        gemini._gemini_text(m, "p")
    assert m._client.models.calls == 1  # 폴백 모델로 보내지 않음


def test_limit_error_not_retried_when_gate_hits_first(limits):
    limits(per_min=1)
    serverlimit.acquire()  # 다른 세션이 이미 다 씀
    m = _model()
    with pytest.raises(ServerCallLimitError):
        gemini._gemini_json(m, "p")
    assert m._client.models.calls == 0


# ── 앱 공통 오류 경로 ──
def test_batch_aborts_with_friendly_reason():
    ctl = appkit.BatchControl()
    e = ServerCallLimitError(serverlimit.MINUTE)
    assert appkit.classify_ai_error(e) == "server_limit"
    ctl.note_error(e)
    assert ctl.aborted
    assert "1분 뒤" in ctl.reason
    with pytest.raises(appkit.BatchAborted):
        ctl.check()


def test_review_failure_message_is_plain():
    from core.review import ai_failure_message

    msg = ai_failure_message(ServerCallLimitError(serverlimit.DAY))
    assert msg == serverlimit.DAY_MESSAGE
    assert "ServerCallLimitError" not in msg
