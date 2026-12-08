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
    "--lp-ctl-border", "--lp-btn-border", "--lp-seg-on", "--lp-seg-on-shadow",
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
    assert "--lp-seg-on: #383838" in theme._DARK_TOKENS
    for v in ("ban", "fix", "chk", "jdg", "adv", "ok"):
        assert f"--v-{v}-fill:" in theme._DARK_TOKENS


def test_dark_accent_hover_contrast_with_white():
    m = re.search(r"--lp-accent-hover:\s*(#[0-9A-Fa-f]{6})", theme._DARK_TOKENS)
    assert m and m.group(1).upper() == "#7262E0"  # 채움(#6152DB)보다 밝게
    assert _contrast("#FFFFFF", m.group(1)) >= 4.5


def test_ctl_border_non_text_contrast():
    light = re.search(r"--lp-ctl-border:\s*(#[0-9A-Fa-f]{6})", theme._CSS).group(1)
    dark = re.search(r"--lp-ctl-border:\s*(#[0-9A-Fa-f]{6})", theme._DARK_TOKENS).group(1)
    assert light.upper() == "#7D7973" and dark.upper() == "#85827C"
    assert _contrast(light, "#FFFFFF") >= 3.0
    assert _contrast(dark, "#191919") >= 3.0
    # 입력 바탕(--lp-surface: 어두움 #202020) 위에서도 3:1
    assert _contrast(dark, _tok(theme._DARK_TOKENS, "--lp-surface")) >= 3.0
    # 가라앉은 면(세그먼트 바탕) 위에서도 3:1
    assert _contrast(light, "#F6F5F4") >= 3.0
    assert _contrast(dark, "#252525") >= 3.0


def _tok(src: str, name: str) -> str:
    return re.search(rf"{name}:\s*(#[0-9A-Fa-f]{{6}})", src).group(1)


@pytest.mark.parametrize("src_name, bg", [("_CSS", "#FFFFFF"), ("_DARK_TOKENS", "#191919")])
def test_text_tokens_aa_contrast(src_name, bg):
    """본문·보조·흐린 글자, 포인트 글자는 배경 대비 AA(4.5:1) 이상, 주요 버튼 흰 글자도 4.5:1 이상."""
    src = getattr(theme, src_name)
    assert _tok(src, "--lp-bg").upper() == bg
    for name in ("--lp-text", "--lp-text-2", "--lp-muted", "--lp-accent-text"):
        assert _contrast(_tok(src, name), bg) >= 4.5, name
    assert _contrast(_tok(src, "--lp-muted"), _tok(src, "--lp-sunken")) >= 4.5
    for name in ("--lp-accent", "--lp-accent-hover"):
        assert _contrast("#FFFFFF", _tok(src, name)) >= 4.5, name
    # 조용한 안내(.lp-note)는 뉴트럴 옅은 면 위 보조 글자
    assert _contrast(_tok(src, "--lp-text-2"), _tok(src, "--lp-subtle")) >= 4.5
    assert "--lp-callout-bg" not in src


@pytest.mark.parametrize(
    "src_name, bg, expected",
    [("_CSS", "#FFFFFF", "#949089"), ("_DARK_TOKENS", "#191919", "#6B6964")],
)
def test_btn_border_non_text_contrast(src_name, bg, expected):
    """보조 버튼·업로드 영역 테두리는 배경 대비 3:1 이상."""
    val = _tok(getattr(theme, src_name), "--lp-btn-border")
    assert val.upper() == expected
    assert _contrast(val, bg) >= 3.0


@pytest.mark.parametrize(
    "src_name, bg, fg, vbg",
    [("_CSS", "#FFFFFF", "#5D5B54", "#F1F0EE"), ("_DARK_TOKENS", "#191919", "#CFCFCB", None)],
)
def test_advisory_verdict_warm_tokens(src_name, bg, fg, vbg):
    """'권고' 판정은 따뜻한 회색 — 글자 AA."""
    src = getattr(theme, src_name)
    assert _tok(src, "--v-adv").upper() == fg
    assert _contrast(fg, bg) >= 4.5
    if vbg:
        assert _tok(src, "--v-adv-bg").upper() == vbg
        assert _contrast(fg, vbg) >= 4.5
    assert "#475467" not in src and "#CBD2DC" not in src


def test_dark_seg_on_contrast():
    """어두운 세그먼트 선택 칸 위 포인트 글자 AA."""
    seg = _tok(theme._DARK_TOKENS, "--lp-seg-on")
    assert seg.upper() == "#383838"
    assert _contrast(_tok(theme._DARK_TOKENS, "--lp-accent-text"), seg) >= 4.5
    assert "inset 0 0 0 1px #4A4A4A" in theme._DARK_TOKENS


# ── 다크 경로 분기 ──

def test_build_css_modes():
    dark = theme.build_css("dark")
    light = theme.build_css("light")
    auto = theme.build_css(None)
    for css in (dark, light, auto):
        assert theme._DARK_PLACEHOLDER not in css
    # dark: :root에 직접, 미디어 쿼리 없음
    assert "prefers-color-scheme" not in dark
    assert "--lp-ctl-border: #85827C" in dark
    # light: 어두운 토큰 없음
    assert "prefers-color-scheme" not in light
    assert "#85827C" not in light
    assert "--lp-seg-on: #383838" not in light
    # 모름: 미디어 쿼리 대체 경로
    assert "@media (prefers-color-scheme: dark)" in auto
    assert "--lp-ctl-border: #85827C" in auto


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
    assert ":root {" in css and "--lp-accent-text: #B4A9F7" in css


def test_apply_theme_light_has_no_dark_override():
    ctx = SimpleNamespace(theme=SimpleNamespace(type="light"))
    with mock.patch.object(theme.st, "context", ctx, create=True), \
            mock.patch.object(theme.st, "markdown") as md:
        theme.apply_theme()
    css = md.call_args.args[0]
    assert "#B4A9F7" not in css and "prefers-color-scheme" not in css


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


def test_input_focus_uses_accent_text_ring():
    """포커스 테두리·링은 --lp-accent-text(어두움에서 밝은 보라) — 어두운 채움색은 배경과 안 구별됨."""
    css = theme._CSS
    block = css[css.index('[data-testid="stTextInputRootElement"]:focus-within'):]
    block = block[:block.index("}")]
    assert "border-color: var(--lp-accent-text) !important" in block
    assert "box-shadow: 0 0 0 1px var(--lp-accent-text), var(--lp-ring)" in block


def test_extra_focus_visible_targets():
    css = theme._CSS
    for sel in (
        ".stApp a:focus-visible", ".stApp summary:focus-visible",
        '[role="checkbox"]:focus-visible', '[role="switch"]:focus-visible',
        '[data-testid="stFileUploader"] button:focus-visible',
        '[data-testid="stButtonGroup"] button:focus-visible',
    ):
        assert sel in css, sel


def test_touch_targets_44px():
    css = theme._CSS
    block = css[css.index("/* ── 손가락 탭 영역 최소 44px ── */"):]
    block = block[:block.index("min-height: 44px;")]
    for sel in (
        '[data-testid="stCheckbox"] label', '[data-testid="stToggle"] label',
        '[data-testid="stRadioOption"]', '[data-testid="stButtonGroup"] button',
        '[data-testid="stFileUploader"] button', '[data-testid="stFileUploaderDeleteBtn"] button',
        '[data-testid="stNumberInputStepUp"]', '[data-testid="stSidebarCollapseButton"] button',
        '[data-testid="stMainMenu"] button',
    ):
        assert sel in block, sel


def test_inputs_16px_surface_bg_and_placeholder():
    css = theme._CSS
    assert ".stTextArea textarea { font-size: 16px;" in css
    assert ".stTextInput input, .stNumberInput input" in css and "{ font-size: 16px; }" in css
    assert "background-color: var(--lp-surface) !important" in css
    assert re.search(r"::placeholder\s*\{\s*color:\s*var\(--lp-muted\);\s*opacity:\s*1;", css)


def test_font_floors():
    css = theme._CSS
    for rule in (
        r"\.lp-side-label \{[^}]*font-size: 13px",
        r"\.lp-note \{[^}]*font-size: 14px",
        r'stCaptionContainer"\] \{ font-size: 14px',
        r"\.lp-chip \{[^}]*font-size: 14px",
        r'st-key-lp_seg"\] \[data-testid="stWidgetLabel"\] p \{ font-size: 14px',
        r"\.lp-summary-head \{[^}]*font-size: 14px",
        r'stMetricLabel"\] p \{ font-size: 14px',
        r"\.lp-hero-sub \{ font-size: 14\.5px; \}",
    ):
        assert re.search(rule, css), rule
    assert "font-size: 11.5px" not in css and "font-size: 13.5px" not in css


def test_mobile_tables_scroll():
    css = theme._CSS
    assert re.search(
        r'@media \(max-width: 640px\) \{\s*\.stMain \[data-testid="stMarkdownContainer"\] table \{\s*'
        r"display: block; overflow-x: auto;",
        css,
    )


def test_note_is_neutral_and_purple_reserved():
    """안내(.lp-note)는 뉴트럴 — 보라는 주요 버튼·로고·현재 단계에만."""
    css = theme._CSS
    note = css[css.index(".lp-note {"):]
    note = note[:note.index("}")]
    assert "background: var(--lp-subtle)" in note
    assert "border: 1px solid var(--lp-line)" in note
    assert "inset 3px 0 0 var(--lp-line-strong)" in note
    assert "accent" not in note
    step = css[css.index(".lp-step-n {"):]
    step = step[:step.index("}")]
    assert "background: var(--lp-accent-soft)" in step and "color: var(--lp-accent-text)" in step
    assert "inset 0 0 0 1px var(--lp-accent-line)" in step
    tag = css[css.index(".lp-hero-tag {"):]
    tag = tag[:tag.index("}")]
    assert "background: var(--lp-accent-soft)" in tag and "border-radius: 6px" in tag


def test_selected_segment_ring_and_btn_border():
    css = theme._CSS
    assert "box-shadow: inset 0 0 0 1.5px var(--lp-accent-text), var(--lp-seg-on-shadow)" in css
    assert "border: 1px solid var(--lp-btn-border)" in css
    assert "1.5px dashed var(--lp-btn-border)" in css


def test_button_radius_single_source():
    """버튼 모서리는 config.toml buttonRadius 한 곳 — CSS 버튼 규칙엔 border-radius 없음."""
    css = theme._CSS
    rule = css[css.index(".stButton > button, .stDownloadButton > button, .stFormSubmitButton > button {"):]
    rule = rule[:rule.index("}")]
    assert "border-radius" not in rule
    assert _config()["theme"]["buttonRadius"] == "8px"


def test_highlight_chk_dashed_differs_from_ban():
    css = theme._CSS
    chk = css[css.index(".lp-hl-chk, "):]
    chk = chk[:chk.index("}")]
    assert "dashed" in chk
    ban = css[css.index(".lp-hl-ban, "):]
    ban = ban[:ban.index("}")]
    assert "dashed" not in ban


def test_diff_insert_has_underline():
    from core import diffview

    assert "text-decoration:underline" in diffview.INS_STYLE
    assert "text-decoration-thickness:2px" in diffview.INS_STYLE
    assert "text-underline-offset:3px" in diffview.INS_STYLE


def test_app_warnings_not_weakened():
    """외부 전송·내보내기·마스킹 꺼짐·AI 결과 안내는 경고(st.warning)로, 캡션/정보로 약화 금지."""
    with open(os.path.join(ROOT, "app.py"), encoding="utf-8") as f:
        src = f.read()
    assert "st.warning(EXPORT_PRIVACY_NOTE)" in src
    assert "st.caption(EXPORT_PRIVACY_NOTE)" not in src
    assert 'st.warning("⚠️ 자동 마스킹 꺼짐' in src
    assert 'st.warning("🧑‍🏫 " + (meta.get("notice") or ACTIVITY_AI_NOTICE))' in src
    assert "st.warning(PRIVACY_SEND_WARNING)" in src
    assert "background-color: #ffcccc" not in src
    assert '"background-color: #FEE4E2; color: #912018; font-weight: 700;"' in src
    assert _contrast("#912018", "#FEE4E2") >= 4.5


def test_privacy_and_final_check_copy():
    import ast

    with open(os.path.join(ROOT, "app.py"), encoding="utf-8") as f:
        tree = ast.parse(f.read())
    consts = {
        t.id: n.value.value
        for n in tree.body if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant)
        for t in n.targets if isinstance(t, ast.Name)
    }
    assert "외부 서버" in consts["PRIVACY_LINE"] and "Gemini" in consts["PRIVACY_LINE"]
    assert "외부 서버" in consts["PRIVACY_SEND_WARNING"]
    assert consts["FINAL_CHECK_TITLE"].startswith("⚠️ ")
    assert "NEIS 입력 전 마지막 확인" in consts["FINAL_CHECK_TITLE"]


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
    assert "#5D5B54" in theme.verdict_cell_style("권고")
    assert "#CFCFCB" in theme.verdict_cell_style("권고", theme.VERDICT_CELL_STYLE_DARK)
    assert theme.verdict_cell_style("통과") == "" or "통과" in theme.VERDICT_CLASS
    assert theme.verdict_cell_style("확인 필요 · 교사 판단 필요") == theme.VERDICT_CELL_STYLE["교사 판단 필요"]
