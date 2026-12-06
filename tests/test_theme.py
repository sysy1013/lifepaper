# -*- coding: utf-8 -*-
"""테마 CSS·config 정적 검사.

- 외부 폰트·CDN 요청 없음 (제3자 요청 차단)
- 디자인 토큰 존재 · 어두운 토큰은 한 곳(_DARK_TOKENS)에서만 정의
- st.context.theme.type에 따른 다크 경로 분기
- 키보드 포커스·입력 테두리·움직임 줄이기 규칙
- config.toml 값 (텔레메트리 끔 · 오류 상세 숨김 · 업로드 한도 · AA 글자색)
"""
import os
import re
import tomllib
from types import SimpleNamespace
from unittest import mock

import pytest

import core.theme as theme

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_URL_RE = re.compile(r"https?://", re.I)
_CONFIG_PATH = os.path.join(ROOT, ".streamlit", "config.toml")


def _config() -> dict:
    with open(_CONFIG_PATH, "rb") as f:
        return tomllib.load(f)


def _contrast(fg: str, bg: str) -> float:
    def lum(h: str) -> float:
        h = h.lstrip("#")
        c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        c = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]

    a, b = lum(fg), lum(bg)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


# ── 외부 요청 없음 ──

@pytest.mark.parametrize("mode", [None, "light", "dark"])
def test_theme_css_has_no_external_urls(mode):
    css = theme.build_css(mode)
    assert not _URL_RE.search(css)
    assert "@import" not in css


def test_app_and_theme_sources_have_no_font_or_cdn_urls():
    for rel in ("app.py", os.path.join("core", "theme.py")):
        with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
            src = f.read()
        assert not _URL_RE.search(src), rel


# ── 토큰 ──

_LIGHT_TOKENS = (
    "--lp-text", "--lp-muted", "--lp-accent", "--lp-accent-hover", "--lp-accent-text",
    "--lp-ctl-border", "--lp-seg-on", "--lp-seg-on-shadow",
    "--v-ban-fill", "--v-ok-fill",
)


def test_light_tokens_present():
    for tok in _LIGHT_TOKENS:
        assert f"{tok}:" in theme._CSS, tok


def test_dark_tokens_single_source():
    # 어두운 토큰은 _DARK_TOKENS 한 곳에만 — _CSS 본문에 다크 미디어 쿼리가 따로 없어야 한다
    assert "prefers-color-scheme" not in theme._CSS
    assert theme._DARK_PLACEHOLDER in theme._CSS
    for tok in _LIGHT_TOKENS:
        assert f"{tok}:" in theme._DARK_TOKENS, tok
    # 세그먼트 선택 칸·막대 채움색 포함
    assert "--lp-seg-on: #2A303A" in theme._DARK_TOKENS
    for v in ("ban", "fix", "chk", "jdg", "adv", "ok"):
        assert f"--v-{v}-fill:" in theme._DARK_TOKENS


def test_dark_accent_hover_contrast_with_white():
    m = re.search(r"--lp-accent-hover:\s*(#[0-9A-Fa-f]{6})", theme._DARK_TOKENS)
    assert m and m.group(1).upper() == "#3B5BDB"
    assert _contrast("#FFFFFF", m.group(1)) >= 4.5


def test_ctl_border_non_text_contrast():
    light = re.search(r"--lp-ctl-border:\s*(#[0-9A-Fa-f]{6})", theme._CSS).group(1)
    dark = re.search(r"--lp-ctl-border:\s*(#[0-9A-Fa-f]{6})", theme._DARK_TOKENS).group(1)
    assert light.upper() == "#8B95A1" and dark.upper() == "#6B7480"
    assert _contrast(light, "#FFFFFF") >= 3.0
    assert _contrast(dark, "#0F1115") >= 3.0


# ── 다크 경로 분기 ──

def test_build_css_modes():
    dark = theme.build_css("dark")
    light = theme.build_css("light")
    auto = theme.build_css(None)
    for css in (dark, light, auto):
        assert theme._DARK_PLACEHOLDER not in css
    # dark: :root에 직접, 미디어 쿼리 없음
    assert "prefers-color-scheme" not in dark
    assert "--lp-ctl-border: #6B7480" in dark
    # light: 어두운 토큰 없음
    assert "prefers-color-scheme" not in light
    assert "#6B7480" not in light
    assert "--lp-seg-on: #2A303A" not in light
    # 모름: 미디어 쿼리 대체 경로
    assert "@media (prefers-color-scheme: dark)" in auto
    assert "--lp-ctl-border: #6B7480" in auto


@pytest.mark.parametrize(
    "ctx, expected",
    [
        (SimpleNamespace(theme=SimpleNamespace(type="dark")), "dark"),
        (SimpleNamespace(theme=SimpleNamespace(type="light")), "light"),
        (SimpleNamespace(theme=SimpleNamespace(type=None)), None),
        (SimpleNamespace(theme=None), None),
        (SimpleNamespace(), None),
    ],
)
def test_current_theme_type_from_context(ctx, expected):
    with mock.patch.object(theme.st, "context", ctx, create=True):
        assert theme._current_theme_type() == expected


def test_current_theme_type_swallows_errors():
    class Boom:
        @property
        def theme(self):
            raise RuntimeError("no context")

    with mock.patch.object(theme.st, "context", Boom(), create=True):
        assert theme._current_theme_type() is None


def test_apply_theme_injects_dark_tokens_under_root():
    ctx = SimpleNamespace(theme=SimpleNamespace(type="dark"))
    with mock.patch.object(theme.st, "context", ctx, create=True), \
            mock.patch.object(theme.st, "markdown") as md:
        theme.apply_theme()
    css = md.call_args.args[0]
    assert "prefers-color-scheme" not in css
    assert ":root {" in css and "--lp-accent-text: #91A7FF" in css


def test_apply_theme_light_has_no_dark_override():
    ctx = SimpleNamespace(theme=SimpleNamespace(type="light"))
    with mock.patch.object(theme.st, "context", ctx, create=True), \
            mock.patch.object(theme.st, "markdown") as md:
        theme.apply_theme()
    css = md.call_args.args[0]
    assert "#91A7FF" not in css and "prefers-color-scheme" not in css


# ── 포커스 · 입력 테두리 · 하이라이트 · 움직임 ──

def test_button_focus_visible_outline():
    css = theme._CSS
    for cls in (".stButton", ".stDownloadButton", ".stFormSubmitButton"):
        assert f"{cls} > button:focus-visible" in css, cls
    assert re.search(r"outline:\s*2px solid var\(--lp-accent-text\)\s*!important;\s*outline-offset:\s*2px", css)


def test_segmented_radio_focus_uses_has_focus_visible():
    css = theme._CSS
    assert '[class*="st-key-lp_seg"] [data-testid="stRadioOption"]:has(input:focus-visible)' in css
    assert "data-focus-visible" not in css


def test_radio_css_has_no_fixed_depth_paths():
    """Streamlit 1.68에서 옵션 래퍼 div 추가·동그라미 깊이 변경 → 고정 경로 셀렉터 금지.

    1.62까지: radiogroup > label > div > div > 원 / 1.68: radiogroup > div > label > div > 원.
    """
    css = theme._CSS
    assert '[role="radiogroup"] > label' not in css
    assert '[data-testid="stRadioOption"] > div > div > div' not in css
    assert 'div:has(> [data-testid="stMarkdownContainer"]) > div:not([data-testid])' in css


def test_input_border_before_focus_rule():
    css = theme._CSS
    base = css.index("box-shadow: inset 0 0 0 1px var(--lp-ctl-border)")
    focus = css.index('[data-testid="stTextInputRootElement"]:focus-within')
    assert base < focus


def test_highlight_classes_and_fallbacks():
    css = theme._CSS
    assert ".lp-hl-ban" in css and ".lp-hl-chk" in css
    assert 'span[style*="yellow"]' in css and 'span[style*="fff3cd"]' in css


def test_sub_heading_and_brand_h1():
    css = theme._CSS
    assert ".lp-sub {" in css
    assert '[data-testid="stHeaderActionElements"]' in css
    with mock.patch.object(theme.st, "markdown") as md:
        theme.render_brand_header("부제")
    out = md.call_args.args[0]
    assert '<h1 class="lp-hero-title">' in out
    with mock.patch.object(theme.st, "markdown") as md:
        theme.render_sub("<b>소제목</b>")
    out = md.call_args.args[0]
    assert 'class="lp-sub"' in out and "&lt;b&gt;" in out


def test_sidebar_expand_tap_target():
    css = theme._CSS
    assert '[data-testid="stExpandSidebarButton"]' in css
    assert "min-height: 44px !important" in css


def test_reduced_motion_keeps_spinner():
    css = theme._CSS
    block = css[css.index("@media (prefers-reduced-motion: reduce)"):]
    assert "transition: none !important" in block
    assert "animation: none !important" in block
    assert 'stSpinner' in block


# ── config.toml ──

def test_config_disables_usage_stats():
    assert _config()["browser"]["gatherUsageStats"] is False


def test_config_values():
    cfg = _config()
    assert cfg["client"]["showErrorDetails"] == "none"
    assert cfg["server"]["maxUploadSize"] == 20
    light = cfg["theme"]["light"]
    assert light["yellowTextColor"] == "#B54708"
    assert light["greenTextColor"] == "#067647"
    assert _contrast(light["yellowTextColor"], "#FFFFFF") >= 4.5
    assert _contrast(light["greenTextColor"], "#FFFFFF") >= 4.5


def test_config_keys_known_to_streamlit():
    from streamlit import config as st_config

    known = set(st_config._config_options_template)

    def walk(d, prefix=""):
        for k, v in d.items():
            key = f"{prefix}{k}"
            if isinstance(v, dict):
                yield from walk(v, key + ".")
            else:
                yield key

    unknown = [k for k in walk(_config()) if k not in known]
    assert not unknown, unknown


# ── 판정 칸 색 ──

def test_verdict_cell_style_maps_known_verdicts():
    assert "#B42318" in theme.verdict_cell_style("기재 불가")
    assert theme.verdict_cell_style("통과") == "" or "통과" in theme.VERDICT_CLASS
    assert theme.verdict_cell_style("확인 필요 · 교사 판단 필요") == theme.VERDICT_CELL_STYLE["교사 판단 필요"]
