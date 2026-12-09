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
    [("_CSS", "#FFFFFF", "#949089"), ("_DARK_TOKENS", "#191919", "#73716B")],
)
def test_btn_border_non_text_contrast(src_name, bg, expected):
    """보조 버튼·업로드 영역 테두리는 배경·카드 면 대비 3:1 이상."""
    val = _tok(getattr(theme, src_name), "--lp-btn-border")
    assert val.upper() == expected
    assert _contrast(val, bg) >= 3.0
    assert _contrast(val, _tok(getattr(theme, src_name), "--lp-surface")) >= 3.0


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

def test_build_css_same_for_every_theme_type():
    """재실행 없이 기기 테마가 바뀌어도 따라가야 하므로 새 브라우저 경로는 서버 판정으로 바꾸지 않는다
    (구형 브라우저용 @supports not 블록만 서버 테마를 쓴다)."""
    auto = theme.build_css(None)
    for t in ("light", "dark"):
        fb = theme._old_browser_fallback(t)
        assert fb and fb.lstrip().startswith("/* 구형 브라우저")
        assert theme.build_css(t).replace(fb, "") == auto
    assert theme._DARK_PLACEHOLDER not in auto
    # 밝은 토큰은 :root 기본값
    assert "--lp-ctl-border: #7D7973" in auto
    # 대체 경로: OS 테마 미디어 쿼리 안의 어두운 토큰(:root에 무조건 넣지 않는다)
    media = auto[auto.index("@media (prefers-color-scheme: dark) {"):]
    media = media[:media.index("@supports")]
    assert ":root {" in media and "--lp-ctl-border: #85827C" in media
    assert ":root {" + theme._DARK_TOKENS not in auto.replace(media, "")
    # 앱 테마 경로: .stApp color-scheme을 따르는 light-dark()
    head = "@supports (color: light-dark(#000, #fff)) {"
    sup = auto[auto.index(head):]
    assert sup[len(head):].lstrip().startswith(".stApp {")
    assert "--lp-ctl-border: light-dark(#7D7973, #85827C);" in sup
    assert "--lp-draft-text: light-dark(#0F766E, #5FD4C4);" in sup


def test_streamlit_app_root_sets_color_scheme():
    """light-dark()가 기대는 전제: Streamlit이 .stApp에 앱 테마대로 color-scheme을 건다."""
    import glob

    import streamlit

    js_dir = os.path.join(os.path.dirname(streamlit.__file__), "static", "static", "js")
    found = False
    for path in glob.glob(os.path.join(js_dir, "index.*.js")):
        with open(path, encoding="utf-8", errors="ignore") as f:
            src = f.read()
        if re.search(r"position:`absolute`,background:e\.colors\.bgColor,[^}]*colorScheme:\w+\?`light`:`dark`", src):
            found = True
            break
    if not found:
        pytest.skip("Streamlit 프런트 번들 구조가 달라 확인 불가 — 미디어 쿼리 대체 경로는 그대로 동작")


def test_light_dark_block_covers_every_dark_token():
    light = theme._light_tokens()
    dark = theme._tokens(theme._DARK_TOKENS)
    block = theme._light_dark_tokens()
    got = theme._tokens(block)
    assert set(got) == set(dark)
    for name, value in got.items():
        if name in theme._PAIRED_LIGHT_DARK:
            continue
        assert value == f"light-dark({light[name]}, {dark[name]})", name


def _resolve(value: str, which: int) -> str:
    """light-dark(a, b)를 a(0) 또는 b(1)로 풀고, 투명 그림자 조각은 버린다."""
    out = re.sub(r"light-dark\(((?:[^(),]|\([^)]*\))+),\s*((?:[^(),]|\([^)]*\))+)\)",
                 lambda m: m.group(1 + which).strip(), value)
    parts = [p.strip() for p in re.split(r",(?![^(]*\))", out) if "transparent" not in p]
    return ", ".join(parts)


@pytest.mark.parametrize("name", sorted(theme._PAIRED_LIGHT_DARK))
def test_paired_light_dark_matches_sources(name):
    """그림자 토큰의 light-dark 짝은 밝음(:root)·어두움(_DARK_TOKENS) 원래 값과 같다."""
    val = theme._PAIRED_LIGHT_DARK[name]
    norm = lambda s: re.sub(r"\s+", " ", s.replace(", ", ","))  # noqa: E731
    assert norm(_resolve(val, 0)) == norm(theme._light_tokens()[name])
    assert norm(_resolve(val, 1)) == norm(theme._tokens(theme._DARK_TOKENS)[name])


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


@pytest.mark.parametrize("ttype", ["light", "dark", None])
def test_apply_theme_ships_both_themes_regardless_of_context(ttype):
    """세션 중 기기 테마가 light↔dark로 바뀌어도(재실행 없음) 토큰이 따라가도록 두 테마를 모두 보낸다.
    예전엔 'light'일 때 어두운 토큰을 빼서 OS가 어두워지면 흰 카드에 어두운 글자가 남았다."""
    ctx = SimpleNamespace(theme=SimpleNamespace(type=ttype))
    with mock.patch.object(theme.st, "context", ctx, create=True), \
            mock.patch.object(theme.st, "markdown") as md:
        theme.apply_theme()
    css = md.call_args.args[0]
    assert "@media (prefers-color-scheme: dark)" in css
    assert "--lp-accent-text: light-dark(#5645D4, #B4A9F7);" in css
    assert "--lp-accent-text: #5645D4" in css  # :root 밝은 기본값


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
    # 세특 초안 AI 안내(단일·일괄)도 창체·행특처럼 경고로
    assert src.count('st.warning(f"🧑‍🏫 {AI_DRAFT_NOTICE}")') == 2
    assert "st.caption(f\"🧑‍🏫 {AI_DRAFT_NOTICE}\")" not in src
    # 1단계 카드(검토·초안·창체/행특)의 외부 전송 안내도 경고로
    assert src.count("st.warning(send_trust_line(") >= 4
    assert "st.caption(SEND_TRUST_LINE)" not in src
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
    # 접힌 체크리스트 밖에서도 보이는 한 줄 경고(기재요령 p.19)
    assert "그대로" in consts["FINAL_CHECK_WARNING"] and "p.19" in consts["FINAL_CHECK_WARNING"]
    with open(os.path.join(ROOT, "app.py"), encoding="utf-8") as f:
        src = f.read()
    fn = src[src.index("def render_final_checklist("):]
    assert fn.index("st.warning(FINAL_CHECK_WARNING)") < fn.index("with st.expander(FINAL_CHECK_TITLE)")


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


# ── 구조 리뉴얼(docs/design-renewal.md): 카드 · 스테퍼 · 판정 배너 ──

def _blend(rgba: str, under: str) -> str:
    """rgba(r,g,b,a) 토큰을 아래 바탕 색과 합성한 불투명 색."""
    m = re.match(r"rgba\((\d+),\s*(\d+),\s*(\d+),\s*([\d.]+)\)", rgba)
    if not m:
        return rgba
    r, g, b, a = int(m[1]), int(m[2]), int(m[3]), float(m[4])
    u = under.lstrip("#")
    ur, ug, ub = (int(u[i:i + 2], 16) for i in (0, 2, 4))
    mix = [round(c * a + d * (1 - a)) for c, d in ((r, ur), (g, ug), (b, ub))]
    return "#" + "".join(f"{c:02X}" for c in mix)


def _tok_any(src: str, name: str) -> str:
    return re.search(rf"{name}:\s*(#[0-9A-Fa-f]{{6}}|rgba\([^)]*\))", src).group(1)


@pytest.mark.parametrize("mode", [None, "light", "dark"])
def test_css_has_no_gradient(mode):
    """절제된 톤: 그라데이션 연출 금지(마케팅 히어로 효과 배제)."""
    assert "gradient" not in theme.build_css(mode).lower()


def test_card_rules_present_and_no_button_radius():
    css = theme._CSS
    for sel in (
        '[class*="st-key-lp_cards"] [role="radiogroup"]',
        '[class*="st-key-lp_cards"] [data-testid="stRadioOption"]:has(input:checked)',
        '[class*="st-key-lp_cards"] [data-testid="stRadioOption"]:has(input:focus-visible)',
        '[class*="st-key-lp_card_"]',
        '[class*="st-key-lp_action"]',
        ".st-key-lp_drop",
        ".lp-intro-t",
        ".lp-stepper",
        ".lp-verdict-banner.is-ban",
    ):
        assert sel in css, sel
    # 카드 12px · 그림자 기본 없음
    card = css[css.index('[class*="st-key-lp_card_"] {'):]
    card = card[:card.index("}")]
    assert "border-radius: 12px" in card and "box-shadow: none" in card
    # 새 규칙 어디서도 버튼에 모서리를 주지 않는다
    for m in re.finditer(r"([^{}]*)\{([^}]*)\}", css):
        if "button" in m.group(1).lower() or "stBaseButton" in m.group(1):
            assert "border-radius" not in m.group(2), m.group(1)
    # 선택 카드: 보라 글자색 테두리 + 옅은 보라 바탕(채움 버튼처럼 보이지 않게)
    sel = css[css.index('[class*="st-key-lp_cards"] [data-testid="stRadioOption"]:has(input:checked) {'):]
    sel = sel[:sel.index("}")]
    assert "var(--lp-accent-text)" in sel and "var(--lp-accent-soft)" in sel
    assert "var(--lp-accent)" not in sel.replace("var(--lp-accent-text)", "").replace("var(--lp-accent-soft)", "")
    # 카드 hover 토큰은 라이트·다크 모두
    assert "--lp-card-hover:" in theme._CSS and "--lp-card-hover:" in theme._DARK_TOKENS
    assert _contrast(_tok(theme._CSS, "--lp-card-hover"), "#FFFFFF") >= 3.0
    assert _contrast(_tok(theme._DARK_TOKENS, "--lp-card-hover"), "#202020") >= 3.0


@pytest.mark.parametrize("src_name, bg", [("_CSS", "#FFFFFF"), ("_DARK_TOKENS", "#191919")])
def test_stepper_contrast(src_name, bg):
    """현재 번호 흰 글자 on 보라 ≥4.5, 남은 번호(흐린 글자 on 가라앉은 면)·완료 체크 ≥4.5."""
    src = getattr(theme, src_name)
    assert _contrast("#FFFFFF", _tok(src, "--lp-accent")) >= 4.5
    assert _contrast(_tok(src, "--lp-muted"), _tok(src, "--lp-sunken")) >= 4.5
    ok_bg = _blend(_tok_any(src, "--v-ok-bg"), bg)
    assert _contrast(_tok(src, "--v-ok"), ok_bg) >= 4.5
    css = theme._CSS
    now = css[css.index(".lp-stepper li.is-now .n {"):]
    now = now[:now.index("}")]
    assert "background: var(--lp-accent)" in now and "color: var(--lp-on-accent)" in now


@pytest.mark.parametrize("src_name, bg", [("_CSS", "#FFFFFF"), ("_DARK_TOKENS", "#202020")])
@pytest.mark.parametrize("v", ["ban", "fix", "chk", "ok"])
def test_verdict_banner_contrast(src_name, bg, v):
    src = getattr(theme, src_name)
    fg = _tok(src, f"--v-{v}")
    vbg = _blend(_tok_any(src, f"--v-{v}-bg"), bg)
    assert _contrast(fg, vbg) >= 4.5, (v, fg, vbg)


def test_stepper_html_states_and_aria():
    out = theme.stepper_html(["글 넣기", "표현 찾기", "고치기", "<내려받기>"], 3)
    assert out.count('aria-current="step"') == 1
    assert out.count('class="is-done"') == 2 and out.count('class="is-todo"') == 1
    assert '<li class="is-now" aria-current="step"><span class="n">3</span>' in out
    assert "&lt;내려받기&gt;" in out and "<svg" in out
    assert "3/4 · 고치기" in out and "width:75%" in out
    # 범위 밖 current는 잘라 낸다
    assert 'aria-current="step"><span class="n">1<' in theme.stepper_html(["a", "b"], 0)


def test_chk_banner_uses_amber_like_issue_chip():
    css = theme._CSS
    blk = css[css.index(".lp-verdict-banner.is-chk {"):]
    blk = blk[:blk.index("}")]
    assert "--v-chk-bg" in blk and "--v-chk-fill" in blk and "var(--v-chk)" in blk
    assert "--v-fix" not in blk


def test_verdict_banner_and_intro_escape():
    assert 'class="lp-verdict-banner is-ban"' in theme.verdict_banner_html("ban", "<고칠 곳>")
    assert "&lt;고칠 곳&gt;" in theme.verdict_banner_html("ban", "<고칠 곳>")
    assert "is-ok" in theme.verdict_banner_html("ok", "x")
    with mock.patch.object(theme.st, "markdown") as md:
        theme.render_page_intro("무엇을 할까요?", "설명", "🔒 <b>")
    out = md.call_args.args[0]
    assert 'class="lp-intro-t"' in out and "&lt;b&gt;" in out and 'class="lp-trust"' in out
    with mock.patch.object(theme.st, "markdown") as md:
        theme.render_step(3, "고치기", status="지금 할 일")
    out = md.call_args.args[0]
    assert 'class="lp-step-status is-now"' in out
    with mock.patch.object(theme.st, "markdown") as md:
        theme.render_step(1, "x")
    assert "lp-step-status" not in md.call_args.args[0]


# ── 모드별 포인트(검토 보라 · 초안 청록 · 안내 회색) ──

_MODE_TOKENS = tuple(
    f"--lp-{m}{s}:" for m in ("draft", "neutral") for s in ("", "-hover", "-text", "-soft", "-line")
)


def test_mode_accent_tokens_both_themes():
    for tok in _MODE_TOKENS:
        assert tok in theme._CSS, tok
        assert tok in theme._DARK_TOKENS, tok


@pytest.mark.parametrize(
    "src_name, bg, surface",
    [("_CSS", "#FFFFFF", "#FFFFFF"), ("_DARK_TOKENS", "#191919", "#202020")],
)
@pytest.mark.parametrize("m", ["draft", "neutral"])
def test_mode_accent_contrast_aa(src_name, bg, surface, m):
    """새 포인트: 흰 글자 on 채움/hover ≥4.5, 포인트 글자 on 배경·면·옅은 바탕 ≥4.5,
    채움 on 배경(비텍스트) ≥3 — 밝음·어두움 모두."""
    src = getattr(theme, src_name)
    for name in (f"--lp-{m}", f"--lp-{m}-hover"):
        assert _contrast("#FFFFFF", _tok(src, name)) >= 4.5, name
    text = _tok(src, f"--lp-{m}-text")
    for under in (bg, surface):
        assert _contrast(text, under) >= 4.5, (m, under)
        soft = _blend(_tok_any(src, f"--lp-{m}-soft"), under)
        assert _contrast(text, soft) >= 4.5, (m, soft)
    assert _contrast(_tok(src, f"--lp-{m}"), bg) >= 3.0


def test_draft_accent_differs_from_review_purple():
    for src in (theme._CSS, theme._DARK_TOKENS):
        assert _tok(src, "--lp-draft").upper() != _tok(src, "--lp-accent").upper()
        assert _tok(src, "--lp-draft-text").upper() != _tok(src, "--lp-accent-text").upper()


def test_mode_accent_scoped_to_four_targets():
    """모드 색은 .stMain이 .lp-mode-* 표식을 품을 때만 — 현재 단계 칩·스테퍼 원·선택 카드·주요 버튼."""
    css = theme._CSS
    assert ".stMain:has(.lp-mode-draft) {" in css and ".stMain:has(.lp-mode-guide) {" in css
    scoped = ".stMain:has(:is(.lp-mode-draft, .lp-mode-guide))"
    for target in (
        ".lp-step-status.is-now",
        ".lp-stepper li.is-now .n",
        '[class*="st-key-lp_cards"] [data-testid="stRadioOption"]:has(input:checked)',
        '[data-testid="stBaseButton-primary"]',
    ):
        assert f"{scoped} {target}" in css, target
    # 모드 색 변수는 위 범위 규칙 밖에서 쓰지 않는다(로고·포커스·모드 바는 보라 유지)
    for mm in re.finditer(r"([^{}]*)\{([^}]*)\}", css):
        if "var(--lp-mode" in mm.group(2):
            assert ".stMain:has(" in mm.group(1), mm.group(1)
    # 기본(검토) 규칙은 그대로 보라
    focus = css[css.index(".stButton > button:focus-visible"):]
    focus = focus[:focus.index("}")]
    assert "var(--lp-accent-text)" in focus
    # 그라데이션·외부 요청 없음은 기존 테스트가 build_css 전체로 확인


def test_body_segment_selected_uses_mode_accent():
    """초안/안내 모드에서 본문 세그먼트(분량 기준 등) 선택 칸은 모드 색, 모드 바·포커스는 보라."""
    css = theme._CSS
    scoped = (
        '.stMain:has(:is(.lp-mode-draft, .lp-mode-guide)) [class*="st-key-lp_seg"]'
        ':not(.st-key-lp_seg_mode) [data-testid="stRadioOption"]:has(input:checked)'
    )
    blk = css[css.index(scoped + " {"):]
    blk = blk[:blk.index("}")]
    assert "inset 0 0 0 1.5px var(--lp-mode-text), var(--lp-seg-on-shadow)" in blk
    assert f"{scoped} p {{ color: var(--lp-mode-text) !important; }}" in css
    # 모드 색 규칙이 기본(보라) 규칙 뒤에 와서 덮어쓴다
    assert css.index(scoped) > css.index('[class*="st-key-lp_seg"] [data-testid="stRadioOption"]:has(input:checked) {')
    # 포커스 외곽선은 보라 그대로
    focus = css[css.index('[class*="st-key-lp_seg"] [data-testid="stRadioOption"]:has(input:focus-visible) {'):]
    assert "var(--lp-accent-text)" in focus[:focus.index("}")]
    # 분량 기준 세그먼트는 lp_seg 컨테이너 안에 있다(초안 화면)
    with open(os.path.join(ROOT, "app.py"), encoding="utf-8") as f:
        assert 'st.container(key="lp_seg_len_unit")' in f.read()


@pytest.mark.parametrize("src_name", ["_CSS", "_DARK_TOKENS"])
@pytest.mark.parametrize("m", ["draft", "neutral"])
def test_mode_text_on_selected_segment_contrast(src_name, m):
    src = getattr(theme, src_name)
    assert _contrast(_tok(src, f"--lp-{m}-text"), _tok(src, "--lp-seg-on")) >= 4.5


def test_sidebar_auto_collapses_on_mobile_and_privacy_stays_reachable():
    """좁은 화면은 사이드바 접힘(auto), 데스크톱은 펼침 — 홈의 개인정보 한 줄은 본문에, 외부 전송 경고는 사이드바에."""
    import ast

    with open(os.path.join(ROOT, "app.py"), encoding="utf-8") as f:
        src = f.read()
    tree = ast.parse(src)
    calls = [
        n for n in ast.walk(tree)
        if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "set_page_config"
    ]
    assert len(calls) == 1
    kw = {k.arg: k.value.value for k in calls[0].keywords if isinstance(k.value, ast.Constant)}
    assert kw["initial_sidebar_state"] == "auto"
    # 데스크톱(768px 이상)은 저장된 접힘 상태를 지워 펼친 채 시작
    assert "window.innerWidth >= 768" in src and "localStorage.removeItem('stSidebarCollapsed-'" in src
    # 홈(첫 화면) 본문의 개인정보 한 줄 — 사이드바가 접혀도 보인다
    home = src[src.index("if _fresh:\n    render_page_intro("):]
    assert "st.warning(send_trust_line(" in home[:700]
    assert "외부 서버(Google Gemini)로 보내져요" in src and "자동 가리기가 꺼져 있어요" in src
    # 외부 전송 경고는 사이드바 안
    side = src[src.index("with st.sidebar:"):]
    assert "st.warning(PRIVACY_SEND_WARNING)" in side[:1200]


def test_mode_intro_html_classes_and_escape():
    out = theme.mode_intro_html("draft", "<초안>")
    assert 'class="lp-mode-intro lp-mode-draft"' in out and "&lt;초안&gt;" in out
    assert "is-marker" not in out
    mark = theme.mode_intro_html("guide")
    assert "lp-mode-guide is-marker" in mark and 'aria-hidden="true"' in mark
    # 모르는 값은 검토(기본 보라)
    assert "lp-mode-review" in theme.mode_intro_html("<x>", "a")
    for slug in theme.MODE_ACCENT_SLUGS:
        assert f".lp-mode-{slug}" in theme._CSS or slug == "review"


def test_home_cards_have_distinct_tints():
    css = theme._CSS
    for i, tint in ((1, "--lp-accent"), (2, "--lp-draft"), (3, "--lp-neutral")):
        blk = css[css.index(f'.st-key-lp_cards_mode [role="radiogroup"] > [data-testid="stRadioOption"]:nth-child({i}),'):]
        blk = blk[:blk.index("}")]
        assert f":nth-child({i}) > [data-testid=\"stRadioOption\"]" in blk  # 1.68 래퍼 경로
        assert f"--lp-card-tint: var({tint})" in blk


def test_issue_card_html_escapes_and_classes():
    out = theme.issue_card_html("확인 필요 · 교사 판단 필요", 2, "<script>x</script>\n둘째 줄", "고친 **문장**")
    assert "&lt;script&gt;" in out and "<script>" not in out
    assert "\n" not in out  # 한 줄 HTML 블록(마크다운 해석 방지)
    assert "lp-chip lp-v-jdg" in out and "줄 2" in out and "<b>고친 **문장**</b>" in out
    assert 'class="lp-hl-chk"' in out and "lp-hl-ban" not in out
    no_sug = theme.issue_card_html("기재 불가", "-", "원문", "-")
    assert "→" not in no_sug and "줄 " not in no_sug and "lp-v-ban" in no_sug
    assert 'class="lp-hl-ban"' in no_sug


@pytest.mark.parametrize(
    "verdict, cls",
    [
        ("기재 불가", "lp-hl-ban"), ("수정 필요", "lp-hl-ban"),
        ("확인 필요", "lp-hl-chk"), ("교사 판단 필요", "lp-hl-chk"),
        ("확인 필요 · 교사 판단 필요", "lp-hl-chk"), ("권고", ""), ("오탈자", ""),
    ],
)
def test_issue_highlight_class_by_verdict(verdict, cls):
    assert theme.issue_highlight_class(verdict) == cls
    out = theme.issue_card_html(verdict, 1, "원문", "-")
    if cls:
        assert f'class="{cls}">원문</span>' in out
    else:
        assert "lp-hl-" not in out and "<b>원문</b>" in out


def test_highlight_chk_dash_contrast():
    """확인 필요 점선 밑줄: 옅은 바탕 위 비텍스트 3:1 이상(밝음)."""
    light = _tok(theme._CSS, "--v-chk-dash")
    assert light.upper() == "#DC6803"
    assert _contrast(light, _tok(theme._CSS, "--v-chk-bg")) >= 3.0
    assert "--v-chk-dash:" in theme._DARK_TOKENS
    assert "dashed var(--v-chk-dash" in theme._CSS


def test_has_selectors_isolated_from_plain_rules():
    """:has()를 모르는 구형 브라우저가 같은 목록의 다른 선택자까지 버리지 않게 — :has() 선택자는
    :has() 없는 선택자와 한 규칙 목록에 섞지 않는다."""
    css = re.sub(r"/\*.*?\*/", "", theme._CSS, flags=re.S)
    for m in re.finditer(r"([^{}]*)\{([^}]*)\}", css):
        sels = [s.strip() for s in m.group(1).split(",") if s.strip()]
        # 함수 인자 안의 쉼표(:is(a, b))로 갈라진 조각은 무시 — 최상위 선택자만 대략 판정
        if any(":has(" in s for s in sels):
            tops = re.split(r",(?![^(]*\))", m.group(1))
            assert all(":has(" in t for t in tops if t.strip()), m.group(1)


def test_sticky_action_applies_to_layout_wrapper():
    """1.5x+는 키 컨테이너를 같은 높이 stLayoutWrapper가 감싸 sticky가 안 먹는다 — 래퍼에도 건다."""
    css = theme._CSS
    rule = '[data-testid="stLayoutWrapper"]:has(> [class*="st-key-lp_action"]) {'
    blk = css[css.index(rule):]
    blk = blk[:blk.index("}")]
    assert "position: sticky" in blk and "bottom: 0" in blk


def test_mobile_stepper_visually_hidden_not_display_none():
    css = theme._CSS
    mob = css[css.index("@media (max-width: 640px) {\n  /* 좁은 화면: 단계 목록"):]
    mob = mob[:mob.index(".lp-stepper-m {")]
    assert "display: none" not in mob and "clip: rect(0 0 0 0)" in mob


@pytest.mark.parametrize("ttype, needle", [("dark", "--lp-ctl-border: #85827C"), ("light", "--lp-ctl-border: #7D7973")])
def test_old_browser_fallback_by_server_theme(ttype, needle):
    css = theme.build_css(ttype)
    head = "@supports not (color: light-dark(#000, #fff)) {"
    assert head in css
    blk = css[css.index(head):]
    blk = blk[:blk.index("}\n}") + 3]
    assert ".stApp {" in blk and needle in blk
    assert "@supports not" not in theme.build_css(None)
