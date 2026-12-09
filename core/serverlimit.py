# -*- coding: utf-8 -*-
"""서버 전체 AI 호출 상한(비용 폭주·남용 방지).

세션별 상한(appkit.CallMeter)과 별개로, 이 프로세스에서 나가는 실제 API 요청을 모두 합쳐
- 분당: 최근 60초 슬라이딩 윈도우 안의 요청 수
- 일일: 한국 시간(KST) 날짜별 요청 수
를 센다. 상한에 닿으면 요청을 보내지 않는다(core.gemini._GeminiModel.generate_content가 SDK 호출
직전마다 acquire()를 부른다 — 재시도·폴백·사고 설정 재시도도 각각 1회).

- 프로세스 메모리 전역 + threading.Lock: 모든 세션·일괄 작업 스레드가 같은 카운터를 쓴다.
  프로세스가 다시 뜨면(재배포·재시작) 0부터 다시 센다.
- 숫자만 다룬다: 프롬프트·개인정보·키는 받지도 남기지도 않는다. 현재 수치는 화면에 보이지 않는다.
- 한도 값은 비밀이 아닌 설정: 환경변수 → st.secrets → 기본값 순으로 '값만' 읽는다(출력하지 않음).
"""

from __future__ import annotations

import collections
import datetime as _dt
import os
import threading
import time

PER_MINUTE_KEY = "LP_SERVER_CALLS_PER_MIN"
PER_DAY_KEY = "LP_SERVER_CALLS_PER_DAY"

# 분당 기본값 근거: 일괄 처리 1명(BATCH_WORKERS=4 병렬 × 빠른 호출 약 3초 ≈ 80회/분)에
# 다른 교사 몇 명의 단건 호출을 더한 정상 최대치보다 약간 위.
DEFAULT_PER_MINUTE = 120
# 일일 기본값 근거: 세션 상한(LP_SESSION_CALL_CAP 500) × 교사 6명분, 호출당 약 $0.01 추정 → 하루 약 $30 이하.
DEFAULT_PER_DAY = 3000

WINDOW_S = 60.0
_KST = _dt.timezone(_dt.timedelta(hours=9))

MINUTE = "minute"
DAY = "day"

MINUTE_MESSAGE = "지금 사용자가 많아 잠시 쉬고 있어요. 1분 뒤 다시 눌러 주세요."
DAY_MESSAGE = (
    "오늘 AI 사용 한도에 도달했어요. 내일 다시 이용해 주세요. "
    "(급한 일이면 관리자에게 문의해 주세요.)"
)


def _read_limit(key: str, default: int) -> int:
    """환경변수 → st.secrets → 기본값. 숫자가 아니거나 0 이하이면 기본값(한도를 끌 수 없음)."""
    raw = os.environ.get(key)
    if raw is None:
        try:
            import streamlit as st

            v = st.secrets.get(key, None)
            raw = None if v is None else str(v)
        except Exception:
            raw = None
    if raw is None or not str(raw).strip():
        return default
    try:
        n = int(float(str(raw).strip()))
    except (TypeError, ValueError):
        return default
    return n if n > 0 else default


def limits() -> tuple[int, int]:
    """(분당 상한, 일일 상한)."""
    return _read_limit(PER_MINUTE_KEY, DEFAULT_PER_MINUTE), _read_limit(PER_DAY_KEY, DEFAULT_PER_DAY)


def _today_kst() -> str:
    return _dt.datetime.now(_KST).date().isoformat()


class ServerCallLimiter:
    """분당(슬라이딩 윈도우)·일일 요청 수 카운터(스레드 안전)."""

    def __init__(self, clock=time.monotonic, today=_today_kst):
        self._clock = clock
        self._today = today
        self._lock = threading.Lock()
        self._recent: collections.deque[float] = collections.deque()
        self._day = ""
        self._day_n = 0

    def acquire(self, per_minute: int, per_day: int) -> str | None:
        """1회 사용을 확보하면 None, 상한이면 MINUTE/DAY(이때는 세지 않는다)."""
        with self._lock:
            now = self._clock()
            day = self._today()
            if day != self._day:
                self._day = day
                self._day_n = 0
            while self._recent and now - self._recent[0] >= WINDOW_S:
                self._recent.popleft()
            if self._day_n >= per_day:
                return DAY
            if len(self._recent) >= per_minute:
                return MINUTE
            self._recent.append(now)
            self._day_n += 1
            return None

    def reset(self) -> None:
        with self._lock:
            self._recent.clear()
            self._day = ""
            self._day_n = 0


_LIMITER = ServerCallLimiter()


def acquire() -> str | None:
    """서버 전역 카운터에서 1회 확보. 상한이면 MINUTE/DAY."""
    per_minute, per_day = limits()
    return _LIMITER.acquire(per_minute, per_day)


def message_for(kind: str) -> str:
    return DAY_MESSAGE if kind == DAY else MINUTE_MESSAGE


def reset_for_tests() -> None:
    """테스트 격리용: 전역 카운터를 비운다(운영 코드에서는 부르지 않는다)."""
    _LIMITER.reset()
