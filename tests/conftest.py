# -*- coding: utf-8 -*-
"""프로젝트 루트를 sys.path에 추가하여 core 패키지를 임포트할 수 있게 한다."""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# 본교 지침(학교 내부 자료)은 테스트에서 절대 읽지 않는다: Secrets·환경변수·private/ 모두 끈다.
# 지침이 필요한 테스트는 합성 문자열을 core.schoolguide._raw_sources로 주입한다.
os.environ["LP_SCHOOL_GUIDE_DISABLE"] = "1"
os.environ["LP_SCHOOL_GUIDE_FILE"] = ""


def pytest_configure(config):
    # slow: AppTest로 app.py 전체를 도는 테스트 (pre-push 훅은 -m "not slow"로 건너뜀, CI는 전부 실행)
    config.addinivalue_line("markers", "slow: app.py AppTest 등 느린 테스트")


_APPTEST_HELPERS: dict[str, set[str]] = {}


def _apptest_helpers(module) -> set[str]:
    """모듈 안에서 (직·간접으로) AppTest.from_file을 부르는 함수 이름들."""
    import ast

    key = getattr(module, "__file__", "") or ""
    if key in _APPTEST_HELPERS:
        return _APPTEST_HELPERS[key]
    srcs: dict[str, str] = {}
    try:
        with open(key, encoding="utf-8") as f:
            text = f.read()
        for node in ast.parse(text).body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                srcs[node.name] = ast.get_source_segment(text, node) or ""
    except (OSError, SyntaxError):
        pass
    helpers = {n for n, s in srcs.items() if "AppTest.from_file" in s}
    changed = True
    while changed:
        changed = False
        for n, s in srcs.items():
            if n not in helpers and any(f"{h}(" in s for h in helpers):
                helpers.add(n)
                changed = True
    _APPTEST_HELPERS[key] = helpers
    return helpers


def pytest_collection_modifyitems(config, items):
    """app.py AppTest를 (직·간접으로) 도는 테스트를 slow로 표시한다(빠른 실행: -m "not slow")."""
    import pytest

    for item in items:
        fn = getattr(item, "function", None)
        mod = getattr(item, "module", None)
        if fn is None or mod is None:
            continue
        helpers = _apptest_helpers(mod)
        if fn.__name__ in helpers or any(n in helpers for n in getattr(item, "fixturenames", ())):
            item.add_marker(pytest.mark.slow)


import pytest as _pytest


@_pytest.fixture(autouse=True)
def _reset_server_call_limit():
    """서버 전체 AI 호출 카운터(core.serverlimit)를 테스트마다 비워 서로 섞이지 않게 한다."""
    from core import serverlimit

    serverlimit.reset_for_tests()
    yield
    serverlimit.reset_for_tests()


@_pytest.fixture(autouse=True)
def _no_live_length_adjust(request, monkeypatch):
    """AppTest(slow)에서 초안 생성 뒤 '분량 자동 보정'이 실제 API를 부르지 않게 막는다.

    기본 가짜 함수는 본문을 그대로 돌려준다(= 늘리지 못함 → 원문 유지, 기존 테스트 동작 불변).
    테스트가 직접 monkeypatch하면 그쪽이 나중에 적용되어 우선한다.
    """
    if request.node.get_closest_marker("slow") is not None:
        from core import gemini

        monkeypatch.setattr(
            gemini, "adjust_length_with_gemini", lambda text, *a, **k: text, raising=True
        )
    yield
