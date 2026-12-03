# -*- coding: utf-8 -*-
"""프로젝트 루트를 sys.path에 추가하여 core 패키지를 임포트할 수 있게 한다."""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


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
