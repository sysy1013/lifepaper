# -*- coding: utf-8 -*-
"""배포 동등성(deploy parity) 테스트 — Streamlit Cloud와 로컬/CI가 같은 조건에서 도는지.

- requirements.txt: 모든 줄이 '==' 고정이고, 각 패키지가 import 된다.
  CI(환경변수 CI 설정)에서는 설치 버전이 고정 버전과 정확히 같아야 한다.
- app.py·core/*.py가 오류 없이 import 된다(AppTest 1회 실행 포함).
- app.py·core/*.py가 쓰는 st.* API가 설치된 Streamlit에 모두 있다.
  로컬(1.59)·CI(requirements 고정 1.62)에서 각각 돌아 지원 범위 1.59–1.62 양 끝을 덮는다.
- 이미 제거된 구 API(experimental_*, st.cache 등)를 쓰지 않는다.
- .streamlit/config.toml 의 모든 옵션이 설치된 Streamlit에 존재한다. (secrets.toml은 열지 않는다)
"""
import ast
import glob
import importlib
import importlib.metadata as md
import os
_APP_PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")  # streamlit≥1.62: 상대경로는 호출 파일 기준
import re
import tomllib

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REQ = os.path.join(ROOT, "requirements.txt")

# 배포 패키지명 → import 모듈명
IMPORT_NAME = {
    "google-genai": "google.genai",
    "pillow": "PIL",
}
SUPPORTED_STREAMLIT = ((1, 59), (1, 62))
REMOVED_APIS = {
    "cache",  # st.cache (1.36 제거)
    "experimental_rerun",
    "experimental_get_query_params",
    "experimental_set_query_params",
    "experimental_memo",
    "experimental_singleton",
    "experimental_user",
    "experimental_data_editor",
    "experimental_connection",
    "experimental_dialog",
    "experimental_fragment",
    "beta_columns",
    "beta_expander",
    "beta_container",
}


def _pins() -> list[tuple[str, str]]:
    pins = []
    with open(REQ, encoding="utf-8") as f:
        for raw in f:
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            m = re.fullmatch(r"([A-Za-z0-9_.\-]+)==([0-9][0-9A-Za-z.\-+]*)", line)
            assert m, f"requirements.txt 줄이 '==' 고정이 아님: {line!r}"
            pins.append((m.group(1).lower(), m.group(2)))
    return pins


PINS = _pins()


def test_requirements_all_pinned_and_unique():
    names = [n for n, _ in PINS]
    assert names and len(names) == len(set(names))
    assert "streamlit" in names and "google-genai" in names


@pytest.mark.parametrize("name,version", PINS, ids=[n for n, _ in PINS])
def test_pinned_package_imports(name, version):
    importlib.import_module(IMPORT_NAME.get(name, name))


@pytest.mark.parametrize("name,version", PINS, ids=[n for n, _ in PINS])
def test_pinned_version_installed_in_ci(name, version):
    installed = md.version(name)
    if installed != version and not os.environ.get("CI"):
        pytest.skip(f"로컬 {name} {installed} ≠ 고정 {version} (CI에서만 강제)")
    assert installed == version


def test_pinned_streamlit_within_supported_range():
    v = dict(PINS)["streamlit"]
    major_minor = tuple(int(x) for x in v.split(".")[:2])
    lo, hi = SUPPORTED_STREAMLIT
    assert lo <= major_minor <= hi, f"streamlit=={v}가 지원 범위 {lo}–{hi} 밖"


def test_installed_streamlit_within_supported_range():
    import streamlit

    major_minor = tuple(int(x) for x in streamlit.__version__.split(".")[:2])
    lo, hi = SUPPORTED_STREAMLIT
    assert lo <= major_minor <= hi, f"설치된 streamlit {streamlit.__version__}가 지원 범위 밖"


def test_runtime_txt_is_valid():
    with open(os.path.join(ROOT, "runtime.txt"), encoding="utf-8") as f:
        rt = f.read().strip()
    assert re.fullmatch(r"python-3\.(1[0-9])(\.\d+)?", rt), rt


# ── import ──
CORE_MODULES = sorted(
    "core." + os.path.splitext(os.path.basename(p))[0]
    for p in glob.glob(os.path.join(ROOT, "core", "*.py"))
    if not p.endswith("__init__.py")
)


@pytest.mark.parametrize("mod", CORE_MODULES)
def test_core_module_imports(mod):
    importlib.import_module(mod)


def test_app_parses():
    with open(os.path.join(ROOT, "app.py"), encoding="utf-8") as f:
        compile(f.read(), "app.py", "exec")


@pytest.mark.slow
def test_app_runs_clean_in_apptest():
    pytest.importorskip("streamlit.testing.v1")
    from streamlit.testing.v1 import AppTest

    old = os.getcwd()
    os.chdir(ROOT)
    try:
        at = AppTest.from_file(_APP_PY, default_timeout=180)
        at.secrets["GEMINI_API_KEY"] = "test-" + "not-a-real-key"
        at.session_state["auth_ok"] = True
        at.run()
    finally:
        os.chdir(old)
    assert not at.exception, [str(e.value) for e in at.exception]


# ── st.* API 사용 점검 ──
def _sources():
    files = [os.path.join(ROOT, "app.py")] + sorted(glob.glob(os.path.join(ROOT, "core", "*.py")))
    for p in files:
        with open(p, encoding="utf-8") as f:
            yield os.path.relpath(p, ROOT), ast.parse(f.read())


def _st_aliases(tree) -> set[str]:
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name == "streamlit":
                    names.add(a.asname or "streamlit")
    return names


def _attr_chain(node) -> list[str] | None:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return list(reversed(parts))
    return None


def _st_usages():
    """(파일, 줄, ['st', 'sidebar', 'button']) 목록. 가장 긴 체인만 모은다."""
    out = []
    for rel, tree in _sources():
        aliases = _st_aliases(tree)
        if not aliases:
            continue
        inner = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Attribute):
                inner.add(id(node.value))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and id(node) not in inner:
                chain = _attr_chain(node)
                if chain and chain[0] in aliases and len(chain) >= 2:
                    out.append((rel, node.lineno, chain))
    return out


ST_USAGES = _st_usages()
# 세션 상태·쿼리 파라미터 등 값 객체의 동적 키 접근은 API 존재 검사 대상이 아니다.
_DYNAMIC_ROOTS = {"session_state", "query_params", "secrets", "context"}


def test_st_usages_found():
    assert len(ST_USAGES) > 50


def test_no_removed_streamlit_apis():
    bad = [(f, ln, ".".join(c)) for f, ln, c in ST_USAGES if c[1] in REMOVED_APIS]
    assert not bad, f"제거된 Streamlit API 사용: {bad}"


def test_all_st_apis_exist_in_installed_streamlit():
    import types

    import streamlit as st
    from streamlit.delta_generator import DeltaGenerator

    missing = []
    for rel, ln, chain in ST_USAGES:
        obj = st
        for i, name in enumerate(chain[1:], start=1):
            # 모듈·DeltaGenerator(st.sidebar 등)·클래스만 정적으로 따라간다.
            # 세션 상태 같은 값 객체, 함수 반환값의 속성은 검사 대상이 아니다.
            if not isinstance(obj, (types.ModuleType, DeltaGenerator, type)):
                break
            if i >= 2 and chain[1] in _DYNAMIC_ROOTS:
                break
            if not hasattr(obj, name):
                missing.append(f"{rel}:{ln} {'.'.join(chain[: i + 1])}")
                break
            obj = getattr(obj, name)
    assert not missing, f"설치된 streamlit {st.__version__}에 없는 API: {missing}"


def test_streamlit_config_options_exist():
    from streamlit import config as st_config

    with open(os.path.join(ROOT, ".streamlit", "config.toml"), "rb") as f:
        conf = tomllib.load(f)

    def flat(d, prefix=""):
        for k, v in d.items():
            if isinstance(v, dict):
                yield from flat(v, f"{prefix}{k}.")
            else:
                yield f"{prefix}{k}"

    known = set(st_config._config_options_template)
    unknown = [k for k in flat(conf) if k not in known]
    assert not unknown, f"설치된 streamlit에 없는 config 옵션: {unknown}"


def test_no_secrets_committed():
    import subprocess

    try:
        tracked = subprocess.run(
            ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, timeout=30
        ).stdout.splitlines()
    except Exception:
        pytest.skip("git 없음")
    if not tracked:
        pytest.skip("git 저장소 아님")
    assert not [p for p in tracked if re.search(r"(^|/)secrets[^/]*\.toml$", p)]
