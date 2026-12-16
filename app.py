# -*- coding: utf-8 -*-
"""
생기부(학교생활기록부) 기재 금지 표현 심사 + 세특 초안 작성 도우미

[검토 모드]
- 규칙 기반 고속 필터링 + Gemini 문맥 심사 (LLM-as-a-Judge)
- 단일/일괄 검토 (반 전체 요약표), 위반 표현 하이라이트, 대체 표현 추천
- NEIS 항목별 글자 수 제한 검사, 문체·상투 표현 점검, 학생 간 유사도 검사
- 검토 결과를 반영한 수정본 자동 생성, 수석교사 루브릭 품질 진단

[초안 작성 모드]
- 희망 진로 + 과목명 + 수행평가 진행 내용 입력
- 학생 자기평가서 파일(.hwp/.hwpx/.txt) 단일/일괄 업로드, 캡처·사진 이미지 전사 입력
- Gemini가 기재요령을 준수하는 세특 초안 생성 (일괄 생성 + ZIP/CSV 다운로드)
- 피드백 반영 재생성, 품질 진단, 초안 간 유사도 검사
- 작성 영역: 교과 세특 / 자율·자치활동 / 동아리활동 / 진로활동 / 행동특성 및 종합의견
  (창체·행특은 core.activities 입력 폼·기재 금지 목록·생성 후 규칙 검사·AI 티 점검)
"""

import hashlib
import io
import re
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

import os
import sys

import streamlit as st


def _running_on_cloud() -> bool:
    """Streamlit Community Cloud(/mount/src 경로)에서 실행 중인지."""
    here = os.path.dirname(os.path.abspath(__file__))
    return here.replace("\\", "/").startswith("/mount/src")


def _refresh_core_modules_on_cloud() -> None:
    """Streamlit Cloud 재배포 직후 옛 core.* 모듈이 메모리에 남아 ImportError가 나는 문제를 막는다.

    core 폴더의 최신 수정시각이 바뀌면(=새 배포) 로드된 core.* 모듈을 비워 새로 import하게 한다.
    클라우드 경로(/mount/src)에서만 동작하므로 로컬·테스트의 monkeypatch에는 영향이 없다.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    if not _running_on_cloud():
        return
    root = os.path.join(here, "core")
    try:
        sig = max(
            os.path.getmtime(os.path.join(root, f))
            for f in os.listdir(root)
            if f.endswith(".py")
        )
    except OSError:
        return
    if getattr(sys, "_lifepaper_core_sig", None) != sig:
        for name in [n for n in sys.modules if n == "core" or n.startswith("core.")]:
            del sys.modules[name]
        sys._lifepaper_core_sig = sig


_refresh_core_modules_on_cloud()

from core.formatting import (
    build_batch_workbook,
    build_neis_workbook,
    build_roster_roundtrip,
    build_student_report,
    findings_to_df,
    highlight_text,
    safe_csv_bytes,
    safe_xlsx_bytes,
)
from core import guideleak, schoolguide
from core.guideleak import USER_MESSAGE as GUIDE_LEAK_MESSAGE
from core.guideleak import GuideLeakError
from core.export import build_student_bundle as build_zip  # ZIP 엔트리명은 safe_zip_names로 정리
from core.export import neis_paste_report, safe_zip_name
from core.insights import (
    find_near_duplicate_sentences,
    repeated_endings_chart_data,
    uncovered_observations,
)
from core.appkit import (
    BATCH_DETAIL_PAGE,
    BATCH_FILTER_ALL,
    BATCH_FILTER_MODES,
    batch_summary_rows,
    build_draft_neis_workbook,
    build_eval_roundtrip,
    draft_retry_indices,
    drafts_to_review_inputs,
    failed_indices,
    filter_batch_rows,
    merge_mask_words,
    merge_retry_results,
    nav_step,
    review_retry_indices,
    visible_detail_names,
)
from core.appkit import (
    AUTH_SETUP_ERROR,
    DRAFT_EDIT_LABEL,
    EMPTY_FILE_ERROR,
    MODE_DRAFT,
    MODE_GUIDE,
    INPUT_METHOD_CAPTIONS,
    MODE_CARD_CAPTIONS,
    MODE_INTRO,
    MODE_KEY,
    MODE_OPTIONS,
    MODE_SLUG,
    MODE_REVIEW,
    REVISED_EDIT_LABEL,
    BatchControl,
    CallMeter,
    GlobalFailureCounter,
    LoginLimiter,
    apply_proofread_items,
    attempt_login,
    login_tier_settings,
    cap_text,
    clear_undo,
    defang_md,
    safe_md,
    text_sig,
    undo_context,
    undo_visible,
    has_result_state,
    is_fresh_state,
    wrap_ai,
)
from core.activities import (
    CLUB_TYPE_SELF,
    CLUB_TYPES,
    NEIS_ITEM_LIMITS,
    SECTIONS as ACTIVITY_SECTIONS,
    SELF_CLUB_LIMIT_CHARS,
    ActivityNotAllowed,
    adjust_input_bounds,
    check_draft as check_activity_draft,
    check_seteuk,
    default_style_examples,
    effective_limit_chars,
    forbidden_hints,
    get_section as get_activity_section,
    guide_lines as activity_guide_lines,
    violation_lines as activity_violation_lines,
)
from core.aitell import ai_tell_report, ungrounded_modifiers
from core.alternatives import (
    OBSERVED_KEEP as ALT_OBSERVED_KEEP,
    actual_cost_usd,
    compliant_alternatives,
    estimate_alt_cost_usd,
    flagged_sentences,
    observed_row,
)
from core.continuity import (
    cap_prev_year,
    guess_prev_year_column,
    prev_year_column_values,
    repeated_from_previous,
)
from core.workfile import (
    INPUT_STR_KEYS as WF_INPUT_KEYS,
    RESULT_STR_KEYS as WF_RESULT_KEYS,
    SETTING_STR_KEYS as WF_SETTING_STR_KEYS,
    WORKFILE_MAX_BYTES,
    WORKFILE_MIME,
    WORKFILE_NAME,
    WorkfileError,
    build_workfile,
    normalize_preset,
    parse_workfile,
    preset_banned_words,
    preset_mask_words,
    snapshot_summary,
)
from core.textclean import normalize_input
from core.gemini import (
    ACTIVITY_AI_NOTICE,
    AI_DRAFT_NOTICE,
    CONTINUE_MARK,
    MODEL_CHOICES,
    GeminiCreditError,
    ServerCallLimitError,
    generate_activity_draft_masked,
    adjust_length_with_gemini,
    assess_quality_with_gemini,
    auto_polish_text,
    capture_usage,
    estimate_cost,
    estimate_draft_cost_usd,
    merge_usage,
    price_for,
    review_guide_focus,
    promo_status,
    thinking_fallback_count,
    track_usage,
    category_for_neis_item,
    polish_natural,
    generate_draft_with_gemini,
    proofread_with_gemini,
    quality_avg,
    refine_draft_with_gemini,
    review_text_masked,
    review_text_masked_multi,
    rewrite_with_gemini,
    suggest_sentence_alternatives,
    summarize_activity_with_gemini,
    transcribe_images_with_gemini,
    verify_transcription_with_gemini,
)
from core.masking import (
    apply_mask,
    build_mask_map,
    extend_mask_map,
    find_context_names,
    mask_findings,
    merge_mask_maps,
    register_roster_names,
    remove_mask,
    remove_mask_deep,
    suggest_mask_candidates,
)
from core.parsing import (
    build_eval_template,
    file_stem,
    guess_major_column,
    guess_notes_column,
    guess_roster_columns,
    ocr_available,
    parse_eval_table,
    parse_eval_table_with_notes,
    parse_roster_table,
    read_uploaded_file,
    split_by_subject,
    subject_headers,
    unique_names,
)
from core.length import (
    ACTION_EXPAND,
    ACTION_OK,
    EXPAND_REVIEW_TIP,
    THIN_INPUT_NOTE,
    UNIT_BYTES,
    UNIT_CHARS,
    adjust_to_target,
    expand_cap,
    auto_expand,
    auto_expand_note,
    length_action,
    length_header,
    short_input_tip,
    source_rich_enough,
    strip_ungrounded_modifiers,
    summary_line,
    unit_label,
)
from core.endings import ending_variety_reason, length_guard_reason, repair_expansion
from core.ocr import (
    ALLOWED_EXTENSIONS,
    UNCERTAIN_MARK,
    count_uncertain,
    mime_for_name,
    prepare_image,
    repeated_sentences,
    transcript_char_cap,
    transcript_too_long,
    validate_uploads,
)
from core.privacy import (
    KIND_EMAIL,
    KIND_NAME,
    KIND_PHONE,
    KIND_RRN,
    KIND_SCHOOL,
    KIND_STUDENT_NO,
    scan_identifying_risks,
)
from core.security import register_secret
from core.security import safe_error as _safe_error
from core.project import replace_in_entries
from core.lazy import lazy_module
from core.review import (
    AI_FAIL_CAPTION,
    AI_FAIL_TITLE,
    ai_failure_message,
    build_rules_only_result,
    rules_only_review,
)
from core.report import (
    REPORT_COLUMNS,
    JUDGMENT_BADGE,
    build_issue_report,
    count_judgment_rows,
    report_table_rows,
    summarize_report,
)
from core.rules import (
    NEIS_LIMITS,
    NEIS_LIMITS_NOTE,
    RULES_BASIS_LABEL,
    normalize_neis_item,
    filter_ignored,
    fix_tilde_ranges,
    find_shared_sentences,
    find_similar_pairs,
    neis_bytes,
    parse_custom_words,
    rule_based_filter,
    style_check,
)
from core.theme import (
    apply_theme,
    render_brand_header,
    render_checklist,
    render_note,
    render_mode_intro,
    render_page_intro,
    render_side_label,
    render_step,
    render_stepper,
    render_sub,
    render_verdict_banner,
    render_verdict_chips,
    issue_card_html,
    verdict_cell_style_themed,
)

# 심사 기준 목록은 core가 제공하면 그것을 쓴다(아직 없으면 아래 기본 9가지).
REVIEW_CRITERIA = None
for _crit_mod in ("core.rules", "core.rulebook", "core.report", "core.review"):
    try:
        REVIEW_CRITERIA = getattr(__import__(_crit_mod, fromlist=["REVIEW_CRITERIA"]), "REVIEW_CRITERIA")
        break
    except Exception:
        continue
try:  # 원문↔수정본 비교(있으면 사용)
    from core.diffview import diff_html as _diff_html
except Exception:  # pragma: no cover
    _diff_html = None
from core.undo import UNDO_DEPTH  # noqa: F401  (되돌리기 스택 최대 깊이)
from core.undo import has_undo as _has_undo
from core.undo import pop_undo as _pop_undo
from core.undo import push_undo as _push_undo

# pandas는 표를 그릴 때 처음 불러온다(첫 화면 import 지연 방지).
pd = lazy_module("pandas")

# ──────────────────────────────────────────────
# 페이지 기본 설정
# ──────────────────────────────────────────────
st.set_page_config(
    page_title="생기부 도우미",
    page_icon="📋",
    layout="wide",
    # auto: 데스크톱은 펼침, 좁은 화면(모바일)은 접힌 채 시작 — 펼친 사이드바가 본문을 가리지 않게.
    # 모바일 첫 화면에도 개인정보 한 줄(🔒 보내기 전 이름·학번…)은 본문에 그대로 보이고,
    # 외부 전송 경고(st.warning)는 사이드바를 펼치면 맨 위에 있다.
    initial_sidebar_state="auto",
)

# 사이드바 접힘 여부는 브라우저 localStorage(stSidebarCollapsed-<origin>)에
# 영구 저장되어 initial_sidebar_state보다 우선 적용된다. 한 번이라도 접히면
# (Streamlit Cloud 공유 iframe에서는 다시 펼치는 툴바 버튼이 embed 모드 때문에
# display:none으로 숨겨져 있어 사용자가 되돌릴 방법이 없다) 서버를 아무리 재배포·
# 재부팅해도 그 브라우저에서는 영원히 접힌 채로 남는다. 매 로드마다 이 저장값을
# 지워 항상 펼쳐진 상태로 시작하도록 강제한다. 단, 좁은 화면(모바일, 768px 미만)에서는
# 사용자가 접은 상태를 존중한다(펼친 사이드바가 본문을 가리므로).
# (사이드바 펼침 버튼의 최소 크기 44px는 core.theme CSS가 맡는다.)
_SIDEBAR_RESET_JS = (
    "<script>"
    # 스크립트가 도는 창(앱 프레임)의 폭을 쓴다. 상위 창은 교차 출처일 수 있어 접근하지 않는다.
    "try { if (window.innerWidth >= 768) {"
    " localStorage.removeItem('stSidebarCollapsed-' + window.location.origin); } } "
    "catch (e) {}"
    "</script>"
)


def _run_sidebar_reset_script() -> None:
    """localStorage 정리 스크립트 실행을 한 곳에 모은다.

    st.html(unsafe_allow_javascript=True)이 있으면(1.59·1.62 확인) 그것을 쓰고, 없거나 실패하면
    (deprecated) components.html로 대체한다. 어느 쪽도 실패하면 조용히 건너뛴다(기능 보조용).
    """
    try:
        st.html(_SIDEBAR_RESET_JS, unsafe_allow_javascript=True)
        return
    except Exception:
        pass
    try:  # pragma: no cover — 구버전 Streamlit 대비
        import streamlit.components.v1 as components

        components.html(_SIDEBAR_RESET_JS, height=0)
    except Exception:
        pass


_run_sidebar_reset_script()

apply_theme()

# 일괄 처리 동시 호출 수 (무료 쿼터에서도 429는 재시도로 흡수)
BATCH_WORKERS = 4


# 이력 라벨은 최대 20건, 본문(TXT 다운로드용 사본)은 최근 HISTORY_CONTENT_KEEP건만 보관한다.
# 같은 본문이 결과·되돌리기 스택에도 있으므로 서버 메모리에 사본이 쌓이지 않게 줄인다.
HISTORY_LIMIT = 20
HISTORY_CONTENT_KEEP = 5


def record_history(label: str, content: str) -> None:
    """세션 이력에 결과를 기록한다 (최대 20건, 본문 사본은 최근 5건만)."""
    hist = st.session_state.setdefault("history", [])
    hist.append(
        {
            "time": datetime.now().strftime("%H:%M:%S"),
            "label": label,
            "content": content,
        }
    )
    del hist[:-HISTORY_LIMIT]
    for h in hist[:-HISTORY_CONTENT_KEEP]:
        h["content"] = ""


# ──────────────────────────────────────────────
# 되돌리기(undo) — 덮어쓰기 직전 값을 스택에 보관
# ──────────────────────────────────────────────
def push_undo(state_key: str, value) -> None:
    """state_key의 현재 값을 되돌리기 스택에 넣는다 (최대 UNDO_DEPTH개)."""
    _push_undo(st.session_state, state_key, value)


def pop_undo(state_key: str):
    """가장 최근 값을 꺼내 반환한다. 없으면 None."""
    return _pop_undo(st.session_state, state_key)


def has_undo(state_key: str) -> bool:
    """되돌릴 이전 값이 있으면 True."""
    return _has_undo(st.session_state, state_key)


def restore_undo(state_key: str, label: str) -> None:
    """되돌리기 버튼 on_click 콜백: 이전 값을 복원하고 이력에 남긴다."""
    prev = pop_undo(state_key)
    if prev is None:
        return
    st.session_state[state_key] = prev
    record_history(f"되돌리기: {label}", "")


def render_undo_button(
    state_key: str, label: str, widget_key: str, container=None, sig: str | None = None
) -> None:
    """되돌릴 값이 있을 때만 '↩️ 되돌리기' 버튼을 표시한다.

    sig(입력 서명)가 주어지면 스택을 쌓을 때의 입력과 같을 때만 보인다(다른 학생으로 새지 않게).
    on_click 콜백이 값을 복원하고 Streamlit이 자동으로 다시 그리므로 별도 rerun은 하지 않는다.
    """
    if not undo_visible(st.session_state, state_key, sig):
        return
    target = container if container is not None else st
    target.button(
        "↩️ 되돌리기",
        key=widget_key,
        help=f"직전 {label}(으)로 되돌립니다.",
        on_click=restore_undo,
        args=(state_key, label),
    )


# 세션 전체 삭제 시에도 남겨 둘 키 (로그인 상태·세션 AI 호출 계량은 유지한다)
AI_METER_KEY = "_ai_call_meter"
# 세션 누적 토큰 사용량(모델별, 비용 추정 표시용). 모두 지우기에도 남긴다(이미 쓴 비용이라).
AI_COST_LEDGER_KEY = "_ai_cost_ledger"
# 그림 글자 읽기 횟수(자동·전체)와 '이름이 보여 자동 읽기 멈춤' 표시. 모두 지우기로 상한·중단을
# 풀 수 없게 남긴다(새 학생에서는 중단 표시만 푼다 — new_student_session).
AUTO_TX_COUNT_KEY = "_auto_tx_count"
AUTO_TX_OFF_KEY = "_auto_tx_off"
TX_TOTAL_KEY = "_tx_total_count"
CLEAR_KEEP_KEYS = frozenset({
    "auth_ok", AI_METER_KEY, AI_COST_LEDGER_KEY, AUTO_TX_COUNT_KEY, AUTO_TX_OFF_KEY, TX_TOTAL_KEY,
})
# 업로드 파일 해석 결과 세션 캐시 키 (read_uploaded_cached)
UPLOAD_TEXT_CACHE_KEY = "_upload_text_cache"


# ──────────────────────────────────────────────
# 세션 메모(파생 결과 캐시) — rerun마다 같은 본문을 다시 계산하지 않게 한다.
# 서버 전역 캐시(st.cache_data)는 다른 사용자와 공유될 수 있어 쓰지 않으며 '모두 지우기'로 지워진다.
# ──────────────────────────────────────────────
MEMO_KEY = "_derived_memo"
MEMO_MAX = 600


def memo(kind: str, parts, fn):
    """(kind, parts) 서명으로 fn() 결과를 세션에 캐시한다. 결과는 읽기 전용으로 쓴다."""
    key = text_sig(kind, parts)
    cache = st.session_state.setdefault(MEMO_KEY, {})
    if key in cache:
        return cache[key]
    if len(cache) >= MEMO_MAX:
        cache.clear()
    value = fn()
    cache[key] = value
    return value


def style_check_cached(text: str) -> list[str]:
    return memo("style_check", text, lambda: style_check(text))


def rule_recheck_cached(text: str, words) -> list[dict]:
    """수정본·초안 재검사(include_hints=False) 결과 캐시."""
    return memo(
        "rule_recheck",
        (text, list(words or [])),
        lambda: rule_based_filter(text, words, include_hints=False),
    )


def clear_all_session() -> None:
    """입력·결과 등 앱 세션 상태를 모두 지운다 (로그인 상태만 유지).

    on_click 콜백에서 호출되므로(콜백은 위젯 생성 전에 실행된다) 위젯 key까지
    안전하게 삭제할 수 있어 입력란도 함께 초기화된다.
    그림 업로더 key 번호는 지우기 전 값 +1로 남겨, 브라우저에 남은 그림이 다시 전송되지 않게 한다.
    """
    ss = st.session_state
    nonce = int(ss.get(IMG_NONCE_KEY, 0) or 0) + 1
    for k in list(ss.keys()):
        if k not in CLEAR_KEEP_KEYS:
            del ss[k]
    ss[IMG_NONCE_KEY] = nonce


# 위험 신호 확인 이어받기 원장(render_risk_gate 참고). 세션 상태에만 둔다 — CLEAR_KEEP_KEYS·
# new_student_keep_keys에 넣지 않아 '모두 지우기'·'새 학생'에서 함께 지워진다.
RISK_ACK_LEDGER_KEY = "_risk_ack_ledger"


def reset_risk_ack_ledger() -> None:
    """원장을 비운다(콜백에서도 안전). 다음 게이트부터 모든 위험 신호를 다시 묻는다."""
    st.session_state.pop(RISK_ACK_LEDGER_KEY, None)


# ──────────────────────────────────────────────
# AI 키 상태 · 실행 버튼 옆 '왜 못 누르는지' 안내
# ──────────────────────────────────────────────
AI_KEY_ERROR_FLAG = "_ai_key_error"
NO_KEY_MESSAGE = "서버에 AI 사용 키가 설정되지 않았습니다. 관리자에게 문의해 주세요."
AI_OFF_MESSAGE = "AI 기능이 꺼져 있습니다. 관리자에게 문의해 주세요."

# 결과 중심 버튼 라벨 (테스트는 부분 문자열로 찾는다)
RUN_REVIEW_LABEL = "🔍 금지 표현 찾기"
REWRITE_LABEL = "✏️ 금지 표현 고친 수정본 만들기"
RECHECK_LABEL = "🔁 수정본도 한 번 더 검사"
SUMMARIZE_LABEL = "📝 활동 요약 만들기"
TRANSCRIBE_LABEL = "🔁 다시 읽기"
VERIFY_LABEL = "🧐 그림과 읽은 글 비교하기 (선택)"
LENGTH_FIT_LABEL = "📏 분량 맞추기(늘리기·줄이기)"
# 결과 화면 분량 버튼 — 현재 분량에 따라 하나만 보인다(core.length.length_action).
LENGTH_EXPAND_LABEL = "📏 목표 분량까지 늘리기"
# 늘리기 옆 두 번째 버튼: 원문 사실의 목적·과정·탐구 연결까지 풀어 쓴다(가드는 같음).
LENGTH_ENRICH_LABEL = "✨ 풍부하게 늘리기"
LENGTH_SHRINK_LABEL = "✂️ 목표 분량으로 줄이기"
AUTO_EXPAND_LABEL = "📏 분량 자동 보정 (짧으면 입력 내용 안에서 한 번 늘리기)"
AUTO_EXPAND_KEY = "auto_expand"
DRAFT_EXPAND_NOTE_KEY = "draft_expand_note"
BATCH_POST_TITLE = "반 전체 한 번에 다듬기"
# 초안 화면 단순화(고령 교사 클릭 줄이기): 자주 안 바꾸는 설정은 접고, 보조 AI 기능은 한 곳에 모은다.
DRAFT_SETTINGS_LABEL = "⚙️ 세부 설정 (보통은 그대로 두세요)"
MORE_FIX_LABEL = "🛠️ 더 고치기 (필요할 때만)"
# 수동 다듬기(polish_natural): '~함. ~함.' 나열을 이어지는 문장으로 + 이음구·끝말 다양화(사실 그대로).
POLISH_BUTTON_LABEL = "🔗 문장 이어 다듬기 (이음구·어미 다양하게)"
POLISH_BUTTON_HELP = (
    "'~함. ~함. ~함.'처럼 짧게 끊긴 문장을 '~하고', '~하며', '~한 뒤'로 이어 읽기 좋은 글로 만들고, "
    "이음말과 문장 끝말(~함·~음·~임·~됨)을 골고루 바꿉니다. 사실·숫자·분량은 그대로 둡니다"
    "(AI 호출 1회, 검증 실패 시 1회 더). 검증을 통과하지 못하면 본문을 바꾸지 않고, "
    "바뀐 뒤에도 ↩️ 되돌리기로 원래 글로 돌아갈 수 있습니다."
)
NEIS_EXPORT_TITLE = "📋 NEIS용 복사/다운로드"
NEIS_DOWNLOAD_LABEL = "📥 NEIS용 파일 내려받기"
SIGNAL_OK_TEXT = "✅ 자동 점검 통과 — 교사 확인 후 입력해 주세요"
FIX_LIST_TITLE = "고칠 곳"
POLISH_TOGGLE_LABEL = "✍️ 문장 다듬기 — 같은 어미·상투 표현 줄이기 (AI 호출 1회 추가)"
NO_FINDINGS_MESSAGE = (
    "✅ 규칙·AI 점검에서 찾은 항목이 없습니다. 위반이 없다는 보장은 아니니, "
    "대회·방과후·교외 활동 여부처럼 문장만으로 알 수 없는 사실은 교사가 확인해 주세요."
)
REPORT_TRUST_NOTE = (
    "ℹ️ 'AI 판단' 행은 AI가 문맥을 보고 추정한 결과입니다. 근거의 쪽수는 기재요령에서 해당 기준이 "
    "있는 곳을 알려 줄 뿐, AI가 원문과 대조했다는 뜻은 아닙니다."
)
POLISH_POLICY_NOTE = (
    "AI 판별기 통과용 기능이 아니며, AI 초안을 그대로 입력하는 것은 금지입니다(기재요령 p.19)."
)


def _note_guide_leak() -> None:
    """지침 유출 차단 횟수를 세션에 센다(일괄 작업 스레드에서는 세션 상태를 못 만지므로 건너뜀)."""
    try:
        if _in_script_thread():
            guideleak.record_guide_leak(st.session_state)
    except Exception:
        pass


def ai_fail_text(e: BaseException) -> str:
    """AI 호출 실패 안내(사유는 safe_error로 가린다). 지침 유출 차단은 전용 문구."""
    if isinstance(e, GuideLeakError):
        _note_guide_leak()
        return f"❌ {GUIDE_LEAK_MESSAGE}"
    if isinstance(e, ActivityNotAllowed):
        return f"🚫 {e}"
    if isinstance(e, ServerCallLimitError):
        # 서버 전체 호출 상한: 고정 안내만(요청은 보내지 않았고 입력은 그대로 있음)
        return f"⏳ {e}"
    return f"❌ AI 응답을 받지 못했어요. 잠시 후 다시 눌러 주세요. (사유: {safe_error(e)})"
_KEY_ERROR_RE = re.compile(
    r"\b40[13]\b|UNAUTHENTICATED|PERMISSION_DENIED|API[_ ]?KEY|INVALID_ARGUMENT.*key",
    re.IGNORECASE,
)


def _in_script_thread() -> bool:
    """세션 상태를 만질 수 있는 스크립트 스레드인지(일괄 처리 작업 스레드는 False)."""
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx

        return get_script_run_ctx(suppress_warning=True) is not None
    except Exception:
        return False


def note_ai_error(err) -> None:
    """예외(또는 가려진 오류 문구)가 키 인증 오류로 보이면 세션에 표시해 둔다."""
    if err is None or not _in_script_thread():
        return
    if _KEY_ERROR_RE.search(str(err)):
        st.session_state[AI_KEY_ERROR_FLAG] = True


def note_ai_ok() -> None:
    """AI 호출이 성공하면 키 오류 표시를 지운다."""
    if _in_script_thread():
        st.session_state.pop(AI_KEY_ERROR_FLAG, None)


def safe_error(e: BaseException, with_type: bool = True, extra=()) -> str:
    """core.security.safe_error + 키 인증 오류 감지(실행 버튼 옆 상태 안내용).

    본교 지침 유출 차단(GuideLeakError)은 고정 안내 문구만 돌려준다(일괄 처리는 그 학생만 실패)."""
    if isinstance(e, GuideLeakError):
        _note_guide_leak()
        return GUIDE_LEAK_MESSAGE
    if isinstance(e, ServerCallLimitError):
        return str(e)  # 고정 안내 문구(유형 이름 없이)
    msg = _safe_error(e, with_type=with_type, extra=extra)
    note_ai_error(msg)
    return msg


def ai_status_message(api_key: str) -> str:
    """AI 실행 전 보여 줄 한 줄 키 상태. 문제가 없으면 빈 문자열."""
    if not str(api_key or "").strip():
        return "⚠️ AI 키 없음 — 관리자 확인 (AI 기능은 실행되지 않습니다)"
    if st.session_state.get(AI_KEY_ERROR_FLAG):
        return "⚠️ AI 키 오류 — 관리자 확인 (최근 AI 호출이 인증 오류로 실패했습니다)"
    return ""


# 공통 전송 게이트(render_risk_gate) 확인 체크 라벨 — 쉬운 말, 단계 수는 그대로.
RISK_ACK_LABEL = "확인했습니다. 이대로 AI에 보냅니다"
GATE_BLOCK_REASON = f"🔒 위험 신호 확인 체크 필요 — 위 '{RISK_ACK_LABEL}'에 체크하세요"


def render_action_status(
    api_key: str, gate_ok: bool = True, container=None, need: str = ""
) -> None:
    """실행 버튼 바로 옆(아래)에 버튼이 막힌 이유·키 상태를 한 줄로 보여 준다."""
    msgs = []
    key_msg = ai_status_message(api_key)
    if key_msg:
        msgs.append(key_msg)
    if not gate_ok:
        msgs.append(GATE_BLOCK_REASON)
    if need:
        msgs.append(f"☝️ {need}")
    if msgs:
        (container if container is not None else st).caption(" · ".join(msgs))


def render_replace_control(state_key: str, field: str, widget_key: str) -> None:
    """일괄 텍스트 치환 UI. state_key의 항목 목록 중 field 문자열을 치환한다."""
    entries = st.session_state.get(state_key)
    if not entries:
        return
    with st.expander("🔁 텍스트 일괄 치환"):
        find = st.text_input("찾을 문구", key=f"find_{widget_key}")
        repl = st.text_input("바꿀 문구", key=f"repl_{widget_key}")
        if find:
            _, n_match = replace_in_entries(entries, field, find, repl)
            st.caption(f"총 매치 **{n_match}건** (치환 적용 시 교체됩니다)")
        if st.button("치환 적용", key=f"apply_{widget_key}", width="stretch"):
            if not find:
                st.warning("⚠️ 찾을 문구를 먼저 입력해 주세요.")
            else:
                new_entries, n = replace_in_entries(entries, field, find, repl)
                st.session_state[state_key] = new_entries
                record_history(f"일괄 치환: '{find}'→'{repl}' {n}건", "")
                st.rerun()


# 표(명렬표·엑셀 자기평가서)에서 학생별 희망 진로 열을 고르는 UI 문구
NO_MAJOR_COL = "(사용 안 함)"
NO_NOTES_COL = "(사용 안 함)"
NO_PREV_COL = "(사용 안 함)"
MAJOR_COL_HINT = (
    "학생마다 진로가 다르면 이 열을 지정하세요. "
    "비워 두면 위 '희망 진로/학과' 칸의 진로가 모든 학생에게 적용됩니다."
)


# 일괄 작업 공유 중단 신호(BatchControl). run_parallel 동안만 설정되며, AI 호출 래퍼(wrap_ai)가
# 매 호출 전에 확인한다 — 크레딧·인증 오류 한 번, 또는 429 연속이면 남은 학생은 호출하지 않는다.
_BATCH_STATE: dict = {"ctl": None}
BATCH_ABORT_NOTE_KEY = "_batch_abort_note"


def run_parallel(n: int, job, label: str) -> list:
    """job(idx)를 BATCH_WORKERS 동시 실행. 진행바 표시, 입력 순서대로 결과 반환.

    치명적 AI 오류(크레딧·인증·세션 호출 한도·429 연속)가 나면 공유 중단 신호를 켜서
    아직 시작하지 않은 작업은 API를 부르지 않고 바로 실패로 끝낸다.
    """
    results: list = [None] * n
    if n == 0:
        return results
    ctl = BatchControl()
    _BATCH_STATE["ctl"] = ctl
    progress = st.progress(0.0, text=label)
    try:
        with ThreadPoolExecutor(max_workers=BATCH_WORKERS) as pool:
            futures = {pool.submit(job, i): i for i in range(n)}
            done = 0
            for fut in as_completed(futures):
                results[futures[fut]] = fut.result()
                done += 1
                progress.progress(done / n, text=f"{label} ({done}/{n})")
    finally:
        _BATCH_STATE["ctl"] = None
        progress.empty()
    if ctl.aborted:
        note = (
            f"⚠️ {label.rstrip('…')} 조기 중단 — {ctl.reason}. "
            f"남은 {ctl.skipped}건은 API를 호출하지 않았습니다. 원인을 해결한 뒤 다시 실행하세요."
        )
        st.session_state[BATCH_ABORT_NOTE_KEY] = note
        st.warning(note)
    return results


def render_batch_abort_note() -> None:
    """직전 일괄 작업이 중단됐으면(재실행 후에도) 한 번 보여 준다."""
    note = st.session_state.pop(BATCH_ABORT_NOTE_KEY, None)
    if note:
        st.warning(note)


def reset_review_state() -> None:
    """새 검토 실행 전: 이전 결과·후처리·되돌리기 스택을 지운다(다른 학생 결과가 새지 않게)."""
    for k in (
        "review_result", "revised_text", "quality_review", "batch_review", "batch_review_src",
        "revised_polish_note",
    ):
        st.session_state.pop(k, None)
    for k in [k for k in st.session_state.keys() if isinstance(k, str)]:
        if k.startswith("proofread_review"):
            st.session_state.pop(k, None)
    for k in ("lenfit_prev_batch_review", "lenfit_res_batch_review"):
        st.session_state.pop(k, None)
    clear_undo(st.session_state, "review_result", "revised_text")


def review_with_fallback(
    text: str,
    segments: list,
    major_: str,
    api_key_: str,
    custom_words_: list,
    mmap: list,
    parallel: bool = False,
) -> dict:
    """검토 결과 dict(text·findings·segments·ai_ok·ai_error)를 만든다.

    과목이 여러 개면 과목(세그먼트)마다 따로 AI 검토하고, 실패한 과목만 규칙 기반 결과로
    대체한다(한 과목 실패로 나머지 과목의 AI 결과까지 버리지 않음). parallel이면 과목을 병렬로
    부르고(단일 검토), 아니면 순서대로 부른다(이미 학생 단위로 병렬인 일괄 검토).
    """
    segments = list(segments or [])
    try:
        if not str(api_key_ or "").strip():
            # 키가 없으면 외부 호출 없이 규칙 기반 결과만 만든다.
            raise RuntimeError(NO_KEY_MESSAGE)
    except Exception as e:
        return build_rules_only_result(text, segments, custom_words_, mmap, ai_failure_message(e))

    if len(segments) <= 1:
        try:
            findings = review_text_masked(text, major_, api_key_, custom_words_, mmap)
        except Exception as e:
            return build_rules_only_result(
                text, segments, custom_words_, mmap, ai_failure_message(e)
            )
        return {"text": text, "findings": findings, "segments": segments, "ai_ok": True}

    def _seg_job(i: int) -> tuple[list, bool, str]:
        subject, content = segments[i]
        try:
            # 본교 지침이 켜져 있으면 과목에 맞는 지침 섹션만 보낸다(토큰 절감, 과목 미상이면 전체).
            _focus = review_guide_focus(subject) if _guide_on_now() else None
            _fkw = {"guide_focus": _focus} if _focus else {}
            fs = review_text_masked(content, major_, api_key_, custom_words_, mmap, **_fkw)
            ok_, err = True, ""
        except Exception as e:
            fs = rules_only_review(content, custom_words_, mmap)
            ok_, err = False, ai_failure_message(e)
        for f in fs:
            f["subject"] = subject
        return fs, ok_, err

    if parallel:
        outs = run_parallel(len(segments), _seg_job, "과목별 검토 중…")
    else:
        outs = [_seg_job(i) for i in range(len(segments))]
    findings = [f for fs, _, _ in outs for f in fs]
    failed = [segments[i][0] or "과목 미상" for i, (_, ok_, _) in enumerate(outs) if not ok_]
    result = {"text": text, "findings": findings, "segments": segments, "ai_ok": not failed}
    if failed:
        errs = list(dict.fromkeys(err for _, ok_, err in outs if not ok_ and err))
        first = errs[0] if errs else ""
        if len(failed) == len(segments):
            result["ai_error"] = first
        else:
            result["ai_error"] = (
                f"일부 과목 AI 검토 실패({', '.join(failed)}) — 해당 과목은 AI 없이 기본 검사 결과만 "
                f"표시합니다. {first}"
            )
        result["ai_failed_subjects"] = failed
    return result


def run_batch_review_pipeline(
    inputs: list[tuple[str, str, str, str]], major, api_key, custom_words, mask_map
) -> list:
    """(stem, text, err, entry_major) 입력 목록으로 병렬 일괄 검토를 실행한다.

    여러 파일 업로드·명렬표 업로드가 동일한 파이프라인을 공유한다.
    entry_major(학생별 희망 진로)가 비어 있으면 사이드바 major를 대신 쓴다.
    확정된 진로는 결과 항목의 "major"에 남겨 일괄 후처리에서 재사용한다.
    빈 본문은 검토하지 않고 '빈 파일' 오류로 표시한다(깨끗한 결과로 오인 방지).
    """
    def _review_job(idx: int) -> dict:
        stem, text, err, entry_major = inputs[idx]
        row_major = (entry_major or "").strip()
        eff_major = row_major or major
        if not err and not (text or "").strip():
            err = EMPTY_FILE_ERROR
        if err:
            return {
                "name": stem,
                "text": "",
                "findings": [],
                "error": err,
                "major": eff_major,
                "row_major": row_major,
            }
        # '과목명: 내용'이 여러 개면 과목별로 나눠 검토하고 subject를 태깅한다.
        # review_text_masked가 내부에서 major까지 마스킹해 전송한다.
        try:
            segments = split_by_subject(text)
        except Exception:
            segments = []
        result = review_with_fallback(
            text, segments, eff_major, api_key, custom_words, mask_map, parallel=False
        )
        return {
            "name": stem,
            **result,
            "error": "",
            "major": eff_major,
            "row_major": row_major,
        }

    return run_parallel(len(inputs), _review_job, "일괄 검토 중…")


# ──────────────────────────────────────────────
# 문체·상투 표현 점검 결과 표시
# ──────────────────────────────────────────────
def render_ai_failure_notice(message: str, names: list[str] | None = None) -> None:
    """AI 검토 실패 안내 (규칙 기반 결과만 표시 중). message는 safe_error로 가린 문구."""
    note_ai_error(message)
    body = f"**⚠️ {AI_FAIL_TITLE}**"
    if names:
        body += "\n\n대상: " + ", ".join(names)
    if message:
        body += f"\n\n{message}"
    body += (
        "\n\n아래는 AI 없이 기본 검사 결과만 보여 줍니다(금지 패턴·교사 판단 힌트·문체 점검·"
        f"오류 리포트). 잠시 후 **{RUN_REVIEW_LABEL}**를 다시 누르면 AI 문맥 검사를 다시 시도합니다."
    )
    st.warning(body)
    st.caption(f"🤖 {AI_FAIL_CAPTION}")


def render_ending_chart(text: str) -> None:
    """종결 어미 분포 막대그래프 (API 호출 없음). 문장이 2개 미만이면 생략."""
    try:
        data = memo("endings_chart", text, lambda: repeated_endings_chart_data(text))
    except Exception:
        return
    rows = data.get("ending_rows") or []
    if len(data.get("lengths") or []) < 2 or not rows:
        return
    st.caption("📊 종결 어미 분포 — 한 어미가 몰리면 문장이 단조롭게 읽힙니다.")
    st.bar_chart(pd.DataFrame(rows).set_index("어미"), height=180)


def render_style_warnings(text: str, chart: bool = False) -> None:
    """문체 점검 결과를 표시한다. chart면 종결 어미 분포 그래프를 같은 펼침에 함께 보인다."""
    warnings = list(style_check_cached(text))
    _why = ending_variety_reason(text or "")
    if _why:
        warnings.append(f"문장 끝말이 단조로움 — {_why}")
    if warnings:
        # 한 묶음(펼침) + 글머리표. 3건 이상이면 접어 두어 위반 결과를 가리지 않는다.
        with st.expander(
            f"📝 문체·표현 점검 — 권장 사항 {len(warnings)}건", expanded=len(warnings) < 3
        ):
            st.markdown("\n".join(f"- {defang_md(w)}" for w in warnings))
            if chart:
                render_ending_chart(text)
    else:
        st.caption("📝 문체·표현 점검: 특이사항 없음 (개조식 어미·상투 표현 기준)")
        if chart:
            with st.expander("📊 종결 어미 분포", expanded=False):
                render_ending_chart(text)


# ──────────────────────────────────────────────
# 통합 오류 리포트(줄·문장별) / AI 윤문 최종 확인 체크리스트
# ──────────────────────────────────────────────
def effective_ignored(findings: list[dict], widget_key: str) -> set[str]:
    """오탐 무시 목록. 같은 실행에서 아직 반영되지 않은 무시 위젯 선택값까지 합친다."""
    ignored = set(st.session_state.get("ignored_words", []))
    if widget_key in st.session_state:
        options = {f.get("word", "") for f in findings if f.get("word")}
        ignored = (ignored - options) | set(st.session_state[widget_key])
    return ignored


def render_issue_report(
    text: str,
    findings: list[dict],
    proofread_items: list[dict],
    segments,
    ignored: set[str],
    key: str,
    rows: list[dict] | None = None,
    empty_note: str | None = None,
) -> list[dict]:
    """모든 점검 결과를 줄·문장 위치 기준 한 표로 보여 주고 CSV로 내려받게 한다.

    rows를 주면(위 결과 요약에서 이미 계산) 다시 만들지 않는다. empty_note를 주면 항목이 없을 때
    '찾은 항목 없음' 안내 대신 그 한 줄만 보인다(요약에서 이미 안내한 경우).
    """
    if rows is None:
        rows = build_issue_report(text, findings, proofread_items, segments, ignored)
    render_sub("오류 리포트 (줄·문장별)")
    st.caption(
        f"{RULES_BASIS_LABEL} · 줄 번호는 원문 전체 기준 · "
        "판정은 참고용이며 최종 판단은 교사가 합니다."
    )
    if not rows:
        if empty_note:
            st.caption(empty_note)
        else:
            st.success(NO_FINDINGS_MESSAGE)
        return rows
    st.caption(REPORT_TRUST_NOTE)
    n_judged = count_judgment_rows(rows)
    # 판정별 색 배지 (교사 판단 힌트 행은 별도 배지로 묶는다)
    by_verdict: dict[str, int] = {}
    for r in rows:
        v = JUDGMENT_BADGE if r.get("judgment") else r["verdict"]
        by_verdict[v] = by_verdict.get(v, 0) + 1
    render_verdict_chips(
        [
            (v, by_verdict.get(v, 0))
            for v in ("기재 불가", "수정 필요", "확인 필요", JUDGMENT_BADGE, "권고")
        ]
    )
    st.caption(summarize_report(rows))
    if n_judged:
        st.caption(
            f"🧑‍🏫 '{JUDGMENT_BADGE}' {n_judged}건: 규정이 판단을 학교·교사에게 맡기거나 문장만으로 "
            "위반 여부를 가릴 수 없는 항목입니다. 자동으로 기재 불가로 정하지 않았으니, "
            "'오류 내용'의 확인 사항을 보고 학교 기준으로 판단해 주세요."
        )
    table_rows = report_table_rows(rows)
    render_issue_cards(table_rows, key)
    df = pd.DataFrame(table_rows, columns=list(REPORT_COLUMNS))
    # 화면 표시만: 판정 칸 색 배지 + 판정을 앞쪽에 배치 (CSV 열 순서는 그대로)
    # core.report가 '검출'(규칙/AI 판단)·'판단 기준' 열을 주면 함께 보여 준다.
    order = ["판정", "줄", "문장", "과목", "구분"]
    order += [c for c in ("검출",) if c in df.columns]
    order += ["원문", "오류 내용", "수정 제안", "근거"]
    order += [c for c in ("판단 기준",) if c in df.columns]
    # 내려받기 평문 안내(st.warning)는 펼침 밖에 둔다 — 접어도 보이게.
    render_export_notice()
    with st.expander("📋 전체 표로 보기 · CSV 내려받기", expanded=False):
        st.dataframe(
            df.style.map(verdict_cell_style_themed, subset=["판정"]),
            width="stretch",
            hide_index=True,
            column_order=order,
            column_config={
                "판정": st.column_config.TextColumn("판정", width="medium"),
                "줄": st.column_config.TextColumn("줄", width="small"),
                "문장": st.column_config.TextColumn("문장", width="small"),
                "원문": st.column_config.TextColumn("원문", width="large"),
                "오류 내용": st.column_config.TextColumn("오류 내용", width="large"),
                "수정 제안": st.column_config.TextColumn("수정 제안", width="medium"),
            },
        )
        st.download_button(
            "📥 오류 리포트 CSV 다운로드",
            data=safe_csv_bytes(df),
            file_name="오류리포트_줄문장별.csv",
            mime="text/csv",
            key=f"dl_report_{key}",
        )
    return rows


ISSUE_CARD_PAGE = 10


def _more_issue_cards(state_key: str, shown: int) -> None:
    st.session_state[state_key] = shown + ISSUE_CARD_PAGE


def render_issue_cards(table_rows: list[dict], key: str, limit: int = ISSUE_CARD_PAGE) -> None:
    """이슈 카드 목록: 판정 칩 + 줄 / 원문 → 수정 제안 / 근거 한 줄 / 수정 제안 복사칸.

    처음 limit건만 그리고 '더 보기'로 늘린다(카드가 많으면 화면이 느려짐).
    """
    if not table_rows:
        return
    more_key = f"issue_more_{key}"
    shown = max(int(st.session_state.get(more_key) or limit), limit)
    for i, r in enumerate(table_rows[:shown]):
        with st.container(border=True, key=f"lp_issue_{key}_{i}"):
            st.markdown(
                issue_card_html(r.get("판정", ""), r.get("줄", "-"), r.get("원문", ""), r.get("수정 제안", "")),
                unsafe_allow_html=True,
            )
            why = " · ".join(
                str(x) for x in (r.get("오류 내용"), r.get("근거")) if str(x or "").strip()
            )
            if why:
                st.caption(safe_md(why))
            sug = str(r.get("수정 제안") or "").strip()
            if sug and sug != "-":
                st.caption("📋 복사용 — 오른쪽 위 버튼을 누르면 수정 제안이 복사돼요")
                st.code(sug, language=None, wrap_lines=True)
    if len(table_rows) > shown:
        st.button(
            f"더 보기 ({shown}/{len(table_rows)}건 표시 중)",
            key=f"issue_more_btn_{key}",
            on_click=_more_issue_cards,
            args=(more_key, shown),
        )


EXPORT_PRIVACY_NOTE = (
    "📁 내려받는 파일은 마스킹 없이 이름 등이 원래대로 복원된 일반 텍스트입니다. "
    "공용 PC라면 사용 후 파일을 지워 주세요."
)


# 이 실행(rerun)에서 이미 내보내기 안내를 보인 영역. 스크립트가 매 실행 처음부터 돌므로 매번 비워진다.
_EXPORT_NOTICE_SHOWN: set = set()


def render_export_notice(area: str = "main") -> None:
    """내보내기 개인정보 안내 (다운로드 파일은 평문·이름 복원 상태). 영역마다 한 번만 보인다."""
    if area in _EXPORT_NOTICE_SHOWN:
        return
    _EXPORT_NOTICE_SHOWN.add(area)
    st.warning(EXPORT_PRIVACY_NOTE)


FINAL_CHECK_TITLE = "⚠️ NEIS 입력 전 마지막 확인 (기재요령 p.19)"
# 접힌 체크리스트를 펼치지 않아도 보이는 한 줄 경고(기재요령 p.19: AI 결과 그대로 입력 금지)
FINAL_CHECK_WARNING = "⚠️ AI 결과를 그대로 NEIS에 넣으면 안 돼요 — 직접 확인하고 고쳐서 넣어 주세요 (기재요령 p.19)"


def render_final_checklist(key: str) -> None:
    """생성형 AI 결과물 최종 입력 전 확인 체크리스트 (안내용, 강제 아님). 다운로드 버튼 바로 위에 둔다."""
    st.warning(FINAL_CHECK_WARNING)
    with st.expander(FINAL_CHECK_TITLE):
        st.caption(
            "생성형 AI로 만든 결과를 그대로 입력하는 것은 금지되며, 윤문 등 보조로 활용했다면 "
            "최종 입력 전 아래 사항을 확인해야 합니다. (안내용 — 체크하지 않아도 사용할 수 있습니다)"
        )
        st.checkbox("학생의 실제 수행과 일치하며 허위·과장이 없음", key=f"final_chk1_{key}")
        st.checkbox("기재요령 유의사항(기재 불가 사항 등)을 준수함", key=f"final_chk2_{key}")
        st.checkbox("교사가 직접 관찰·평가한 내용임", key=f"final_chk3_{key}")


# ──────────────────────────────────────────────
# 화면 캡처·사진으로 넣기 (학생부 캡처·사진·스캔 PDF → AI 전사)
# ──────────────────────────────────────────────
# 입력 방식 라벨은 짧게, 받는 형식은 업로더 안내에 적는다.
FILE_INPUT_METHOD = "파일 올리기"
PASTE_INPUT_METHOD = "붙여넣기"
IMAGE_INPUT_METHOD = "화면 캡처·사진으로 넣기"
# 모드2 자기평가서·수행평가 자료 입력 방식 (모드1과 같은 라벨)
EVAL_FILE_METHOD = FILE_INPUT_METHOD
EVAL_IMAGE_METHOD = IMAGE_INPUT_METHOD

# 항상 보이는 2줄 요약(위험·동의 요건은 그대로) + '자세히' 펼침에 전체 안내.
IMAGE_CONSENT_SHORT = (
    "**그림은 올리자마자 AI(구글)로 보내집니다. 그림 속 글자는 가려지지 않아요.**\n\n"
    "올리기 전에 **이름·학번·학교·사진·서명을 검은 네모로 꽉 덮어** 주세요. "
    "(흐리게·모자이크는 읽힐 수 있어요)"
)
IMAGE_CONSENT_NOTICE = (
    "- 넣은 그림(또는 PDF)은 글자를 읽기 위해 **넣는 즉시 그대로 AI 서비스(구글)로 "
    "보내집니다**. **그림 속 글자는 가릴 수 없습니다** — 가릴 단어·자동 가리기는 그림 속 "
    "글자에 적용되지 않습니다.\n"
    "- 넣기 전에 **학생 이름·학번·학교명·사진·서명 등을 검게 칠해 가린 그림**만 "
    "넣어 주세요. 네모로 완전히 덮어야 합니다(흐리게·모자이크는 읽힐 수 있음).\n"
    "- **무료 이용 방식**이면 입력이 구글 서비스 개선에 쓰이고 사람이 볼 수도 있어요. "
    "**학생 자료는 유료 방식일 때만** 쓰세요(어느 쪽인지 관리자에게 물어보세요).\n"
    "- 읽은 글로 검토할 때는 이름 등을 가려서 보내지만, "
    "'그림과 읽은 글 비교하기'를 누르면 **그림이 한 번 더 보내집니다**."
)


IMAGE_PARTS_CACHE_KEY = "_image_parts_cache"
IMAGE_PARTS_CACHE_MAX = 20


def _image_parts(files) -> tuple[list[tuple[bytes, str]], list[tuple[str, bytes | None]]]:
    """업로드 파일을 검증·전처리해 (전송용 parts, 미리보기 목록)을 돌려준다."""
    validate_uploads([(f.name, f.size) for f in files])
    parts: list[tuple[bytes, str]] = []
    previews: list[tuple[str, bytes | None]] = []
    # 전처리(축소·재인코딩) 결과를 이 세션 안에서만 캐시한다(글자 읽기·대조 검증 클릭마다
    # 다시 계산하지 않도록). 서버 전역 캐시는 쓰지 않으며 '모두 지우기'로 함께 지워진다.
    cache = st.session_state.setdefault(IMAGE_PARTS_CACHE_KEY, {})
    for f in files:
        raw = f.getvalue()
        key = (f.name, f.size, hashlib.sha256(raw).hexdigest())
        if key not in cache:
            if len(cache) >= IMAGE_PARTS_CACHE_MAX:
                cache.clear()
            cache[key] = prepare_image(raw, mime_for_name(f.name))
        data, mime = cache[key]
        parts.append((data, mime))
        # 미리보기는 축소·재인코딩된 이미지만 보관한다(PDF는 파일명만).
        previews.append((f.name, data if mime.startswith("image/") else None))
    return parts, previews


# 화면 캡처 안내(큰 글씨, 한 곳에만). 업로더 상자가 Ctrl+V 이미지 붙여넣기를 직접 받는다.
CAPTURE_HINT = (
    "**화면 캡처: Win + Shift + S** (키보드 윈도우 키 + Shift + S)로 필요한 부분을 잡은 뒤, "
    "**아래 상자 안을 한 번 클릭하고 Ctrl + V** 를 누르세요.\n\n"
    "클릭했을 때 파일 고르는 창이 뜨면 **닫기(취소)** 를 누른 뒤 Ctrl + V 를 누르세요.\n\n"
    "캡처 파일이 이미 있으면 **아래 상자로 끌어다 놓아도** 됩니다."
)
IMAGE_UPLOADER_LABEL = "캡처·사진·스캔 PDF (10개까지)"
# 그림이 여러 장일 때: 쪽을 넘어간 과목은 앞 그림에 이어 붙이므로 순서가 중요하다.
# 같은 그림을 순서만 바꿔 다시 넣으면 새 그림이 아니라서 자동으로 다시 읽지 않는다.
PAGE_ORDER_HINT = (
    "📑 쪽 순서대로 넣어 주세요. 순서를 바꿔 다시 넣었다면 아래 '다시 읽기'를 눌러 주세요."
)
JOINED_NOTE = "🔗 쪽을 넘어간 과목 {n}곳을 앞 쪽에 이어 붙였어요. '읽은 글 보기·고치기'에서 이어진 곳을 확인해 주세요."
CONSENT_FIRST_INFO = "☝️ 먼저 1단계에 체크해 주세요"

# 동의는 세션에 한 번만 받는다(값만 공유, 체크박스 key는 화면마다 따로 둬 중복 위젯 오류를 피한다).
# '모두 지우기'·'새 학생'에서 함께 지워진다(CLEAR_KEEP_KEYS·new_student_keep_keys에 넣지 않음).
IMG_CONSENT_SESSION_KEY = "_img_consent_session"
IMAGE_CONSENT_LABEL = "학생 이름·학교를 검게 가린 그림입니다"
# 자동 글자 읽기 상한·전체 읽기 상한(수동 포함). 키(AUTO_TX_COUNT_KEY 등)는 CLEAR_KEEP_KEYS 위에 둔다.
AUTO_TX_LIMIT = 30
TX_TOTAL_LIMIT = 60
# 업로더·카메라 위젯 key 번호. '비우기'·'새 학생'·'모두 지우기' 때 이전 값 +1로 바꿔
# 브라우저에 남은 파일이 다시 전송되지 않게 한다.
IMG_NONCE_KEY = "_img_widget_nonce"
# 그림(파일 내용 sha256) → 읽은 글. 세션에만 두며 비우기·새 학생·모두 지우기에서 지워진다.
TX_CACHE_KEY = "_img_tx_cache"
TX_CACHE_MAX = 40
# 그림 입력을 쓰는 화면 접두사(모드1·자기평가서·수행평가 자료·창체 활동 기록).
IMAGE_PREFIXES = ("", "eval_", "act_", "act_sec_img_")
TRANSCRIBE_FIRST_LABEL = "🔎 글자 읽기"
TRANSCRIBE_NEW_LABEL = "🔁 새 그림으로 다시 읽기"
IMAGE_CLEAR_LABEL = "🗑️ 그림·읽은 글 비우기"
PII_SEEN_MESSAGE = (
    "🚨 그림에 이름이 보였어요. 이미 전송됐어요. 다음부터는 가려서 올려 주세요. "
    "이번에는 자동으로 읽지 않으니, 가린 그림을 올린 뒤 「글자 읽기」를 눌러 주세요."
)
PII_RECHECK_LABEL = "이전 그림에 이름이 보였습니다. 가린 그림인지 확인했습니다"
AUTO_TX_FAIL_MESSAGE = "❌ 읽지 못했어요. 「글자 읽기」 버튼을 다시 눌러 보세요."
TX_TOTAL_MESSAGE = (
    f"이번 접속에서 그림 읽기({TX_TOTAL_LIMIT}번)를 다 썼어요. 앱을 새로 연 뒤 다시 해 주세요."
)
FORCE_COOLDOWN_MESSAGE = "이 그림은 방금 다시 읽었어요. 아래 읽은 글을 그림과 비교해 고쳐 주세요."
# 전사 직후 자동 읽기를 멈출지 판단하는 신호. 이름은 문맥 근거가 있는 것(find_context_names)만 본다
# ('성씨+글자 2회 반복' 같은 약한 신호는 오탐으로 자동 읽기를 멈출 수 있어 뺀다).
_PII_SEEN_KINDS = frozenset({KIND_STUDENT_NO, KIND_RRN, KIND_PHONE, KIND_EMAIL, KIND_SCHOOL})
# 그림 관련 세션 값(접두사 뒤 이름). '비우기' 버튼·새 학생에서 지운다.
_IMAGE_STATE_NAMES = (
    "pasted_imgs", "image_files", "image_transcript", "image_previews", "image_verify",
    "auto_tx_sig", "auto_tx_last", "pii_seen", "image_camera", "image_camera_on", "paste_input",
    "force_sig", "pii_recheck", "pii_recheck_sig", "tx_joined", "tx_char_cap", "tx_added",
)

# 글 복사가 되면 그게 제일 정확하다(그림 읽기는 틀리거나 없는 글이 섞일 수 있음). 입력 영역 맨 위.
COPY_FIRST_HINT = (
    "✍️ 글을 복사할 수 있다면 그게 제일 정확해요 — NEIS에서 글 드래그 → Ctrl+C → "
    "아래 입력칸에 Ctrl+V. 복사가 안 될 때만 캡처를 쓰세요."
)
# 그림 읽기 → 확인 → 검토 입력칸에 쌓기(여러 장을 한 장씩 읽어 붙일 때).
ADD_TO_INPUT_LABEL = "✅ 확인했어요, 입력칸에 추가"
NEXT_PAGE_LABEL = "🧹 비우고 다음 장"
ADDED_NOTE = "📥 그림 {n}장 추가됨 · 이어진 곳이 맞는지 눈으로 확인하세요"
ADDED_ALREADY_NOTE = "이 글은 이미 입력칸에 넣었어요. 다음 장은 '비우고 다음 장'을 누르세요."
ADD_TRUNCATED_NOTE = "⚠️ 입력칸이 가득 차서({max:,}자) 뒷부분은 넣지 못했어요."
INPUT_BOX_LABEL = "생기부 내용을 붙여넣으세요."
INPUT_BOX_PLACEHOLDER = "예) 의사인 아버지의 영향을 받아 TOEIC 900점을 취득하였으며 …"
IMAGE_INPUT_BOX_NOTE = (
    "🔎 검토는 아래 입력칸의 글로 합니다. 새로 읽은 글은 "
    f"「{ADD_TO_INPUT_LABEL}」을 눌러야 입력칸에 들어가요."
)
# 환각(그림에 없는 글) 의심 경고 — 막지 않고 알리기만 한다.
TX_TOO_LONG_WARNING = "⚠️ 읽은 글이 그림보다 훨씬 길어요. 그림에 없는 내용이 섞였는지 확인하세요."
TX_REPEAT_WARNING = (
    "⚠️ 같은 문장이 되풀이돼요({n}곳). 그림에 없는 내용이 섞였는지 그림과 비교해 확인하세요."
)


class _PastedFile:
    """chat_input으로 붙여넣은 이미지를 UploadedFile처럼 다루기 위한 얇은 래퍼."""

    def __init__(self, name: str, data: bytes):
        self.name = name
        self.size = len(data)
        self._data = data

    def getvalue(self) -> bytes:
        return self._data


def _img_widget_key(prefix: str, name: str) -> str:
    """업로더·카메라 위젯 key. '비우기'·새 학생·모두 지우기 때 번호를 바꿔 브라우저에 남은 파일까지 비운다."""
    g = int(st.session_state.get(IMG_NONCE_KEY, 0) or 0)
    base = f"{prefix}{name}"
    return base if g == 0 else f"{base}_{g}"


def _pasted_sources(prefix: str, consent: bool) -> list:
    """대체 붙여넣기(채팅 입력창 방식, Ctrl+V → Enter) 이미지 목록. 세션에만 보관한다.

    st.chat_input(accept_file)도 붙여넣기를 스스로 지원한다. 업로더 상자 붙여넣기가 안 되는
    브라우저를 위한 대체 수단이라 접힌 '붙여넣기가 안 될 때' 안에 둔다.
    """
    key = f"{prefix}pasted_imgs"
    store: list = st.session_state.setdefault(key, [])
    with st.expander("붙여넣기가 안 될 때", expanded=False):
        st.caption("아래 칸을 클릭하고 **Ctrl+V** 를 누른 다음 **Enter** 를 누르세요.")
        value = st.chat_input(
            "여기 클릭 → Ctrl+V → Enter",
            accept_file="multiple",
            file_type=list(ALLOWED_EXTENSIONS),
            key=f"{prefix}paste_input",
            disabled=not consent,
        )
    if value is not None and consent:
        for f in getattr(value, "files", None) or []:
            if len(store) >= 10:
                break
            store.append(_PastedFile(f"붙여넣기_{len(store) + 1}_{f.name}", f.getvalue()))
    return list(store) if consent else []


def _image_sources(prefix: str, consent: bool, img_files) -> list:
    """업로드 파일 + 대체 붙여넣기 + (켜져 있으면) 카메라 사진 1장."""
    files = list(img_files or [])
    files.extend(_pasted_sources(prefix, consent))
    if st.toggle(
        "📷 휴대폰·웹캠으로 바로 찍기",
        key=f"{prefix}image_camera_on",
        disabled=not consent,
        help="카메라 사진도 그대로 전송되므로 이름 등을 가린 상태로 찍어 주세요.",
    ):
        shot = st.camera_input(
            "문서를 화면에 가득 차게 찍어 주세요",
            key=_img_widget_key(prefix, "image_camera"),
            disabled=not consent,
        )
        if shot is not None:
            files.append(shot)
    return files


def sources_sig(sources) -> str:
    """넣은 그림 묶음의 서명: 정렬된 (이름, 크기, 내용 해시)의 SHA-256. 없으면 ''."""
    items = sorted(
        (
            str(getattr(f, "name", "")),
            int(getattr(f, "size", 0) or 0),
            hashlib.sha256(f.getvalue()).hexdigest(),
        )
        for f in (sources or [])
    )
    if not items:
        return ""
    return hashlib.sha256(repr(items).encode("utf-8")).hexdigest()


def _on_img_consent(widget_key: str) -> None:
    """동의 체크 값을 세션 전체(모든 그림 입력 화면)에 공유한다."""
    st.session_state[IMG_CONSENT_SESSION_KEY] = bool(st.session_state.get(widget_key))


def _clear_image_state(prefix: str = "") -> None:
    """on_click: 모든 화면(접두사)의 그림·붙여넣기·카메라·읽은 글·미리보기·서명·캐시를 지운다.

    업로더 key 번호를 바꿔 브라우저에 남아 있는 파일 목록까지 비운다. 동의·자동 중단 표시·
    읽기 횟수는 그대로 둔다(prefix 인자는 호출 호환용).
    """
    ss = st.session_state
    for p in IMAGE_PREFIXES:
        for name in _IMAGE_STATE_NAMES:
            ss.pop(f"{p}{name}", None)
    widget_heads = tuple(
        f"{p}{name}_" for p in IMAGE_PREFIXES for name in ("image_files", "image_camera")
    )
    for key in list(ss.keys()):
        if isinstance(key, str) and key.startswith(widget_heads):
            ss.pop(key, None)
    ss.pop(IMAGE_PARTS_CACHE_KEY, None)
    ss.pop(TX_CACHE_KEY, None)
    ss[IMG_NONCE_KEY] = int(ss.get(IMG_NONCE_KEY, 0) or 0) + 1


def transcript_shows_pii(text: str) -> bool:
    """읽은 글에 이름·학번·학교명 등이 보이면 True(그림이 가려지지 않았다는 신호).

    자동 읽기를 멈추는 데 쓰므로 근거가 분명한 것만 본다: 주민번호·학번·전화·이메일·학교명,
    문맥 근거가 있는 이름(이름표·'OOO 학생'·'학생 OOO은'), 사이드바에 등록한 가릴 단어.
    """
    text = text or ""
    if not text.strip():
        return False
    if any(r["kind"] in _PII_SEEN_KINDS for r in scan_identifying_risks(text)):
        return True
    if find_context_names([text]):
        return True
    words = [w for w, _ in (globals().get("mask_map") or []) if isinstance(w, str)]
    return any(len(w) >= 2 and w in text for w in words)


def _tx_budget_block(auto: bool) -> str:
    """읽기 상한에 걸렸으면 'total'(수동 포함 전체)·'limit'(자동), 아니면 ''."""
    ss = st.session_state
    if int(ss.get(TX_TOTAL_KEY, 0) or 0) >= TX_TOTAL_LIMIT:
        return "total"
    if auto and int(ss.get(AUTO_TX_COUNT_KEY, 0) or 0) >= AUTO_TX_LIMIT:
        return "limit"
    return ""


def _call_transcribe(parts, api_key: str, *, auto: bool, context_tail: str = "") -> str:
    """실제 API 호출 1회. 횟수는 호출 직전에만 센다(그림 검증 실패 등 호출 전 실패는 세지 않음).

    context_tail: 앞 장 끝부분(이미 마스킹한 글). 있을 때만 넘긴다.
    """
    ss = st.session_state
    ss[TX_TOTAL_KEY] = int(ss.get(TX_TOTAL_KEY, 0) or 0) + 1
    if auto:
        ss[AUTO_TX_COUNT_KEY] = int(ss.get(AUTO_TX_COUNT_KEY, 0) or 0) + 1
    with st.spinner("그림에서 글자를 읽는 중…"):
        if context_tail:
            return transcribe_images_with_gemini(parts, api_key, context_tail=context_tail)
        return transcribe_images_with_gemini(parts, api_key)


# 앞 장 문맥으로 보내는 꼬리 길이(글자). 마지막 과목명은 따로 붙인다.
TX_CONTEXT_TAIL_CHARS = 200


def _context_tail(prev: str, mmap: list[tuple[str, str]]) -> str:
    """앞 장까지 읽은 글의 끝부분(마지막 과목명 + 마지막 약 200자)을 가려서 돌려준다.

    전체를 먼저 가린 뒤 자르므로, 이름이 잘린 자리에 걸려 반쪽만 남는 일이 없다.
    자른 첫머리가 가림 표시·낱말 중간이면 다음 띄어쓰기부터 쓴다.
    """
    prev = (prev or "").strip()
    if not prev:
        return ""
    # 학교명도 자동 가림 맵에는 없으니 꼬리에서는 따로 가린다(되돌릴 필요 없음).
    from core.masking import mask_school_names

    masked = mask_school_names(apply_mask(prev, mmap))
    tail = masked[-TX_CONTEXT_TAIL_CHARS:]
    if len(masked) > TX_CONTEXT_TAIL_CHARS:
        close, open_ = tail.find("》"), tail.find("《")
        if close != -1 and (open_ == -1 or close < open_):
            tail = tail[close + 1:]
        m = re.search(r"\s", tail)
        if m and m.start() < len(tail) - 1:
            tail = tail[m.start():]
    tail = tail.strip()
    heads = subject_headers(masked)
    if heads:
        return f"(마지막 과목: {heads[-1]})\n…{tail}"
    return f"…{tail}"


def _split_mark(chunk: str) -> tuple[bool, str]:
    """(이어짐 표시가 첫머리에 있었는지, 표시를 모두 뗀 글).

    모델이 표시를 글 중간에 넣기도 하므로 중간 표시도 지운다(앞뒤 공백은 한 칸으로).
    """
    c = (chunk or "").strip()
    lead = c.startswith(CONTINUE_MARK)
    if lead:
        c = c[len(CONTINUE_MARK):].strip()
    if CONTINUE_MARK in c:

        def _drop(m):
            s, e = m.start(), m.end()
            edge = s == 0 or e == len(c) or c[s - 1] == "\n" or c[e] == "\n"
            return "" if edge else " "

        c = re.sub(rf"(?:[ \t]*{re.escape(CONTINUE_MARK)})+[ \t]*", _drop, c).strip()
    return lead, c


def _cache_put(cache: dict, digest: str, text: str) -> None:
    if digest not in cache and len(cache) >= TX_CACHE_MAX:
        cache.pop(next(iter(cache)))
    cache[digest] = text


def _join_transcripts(chunks, stats: dict | None = None) -> str:
    """그림별 읽은 글을 넣은 순서대로 잇는다.

    - 먼저 앞 글 마지막 줄과 같은 첫 줄(겹쳐 찍힌 줄)을 뺀다(머리글 줄이어도 한 번만 남김).
    - 남은 첫 줄이 과목 머리글('과목명: …')이면 새 과목 블록: 빈 줄 하나 뒤에 붙인다.
    - 아니면(이어짐 표시가 있든 없든) 쪽을 넘어간 앞 과목의 이어지는 글: 표시를 떼고
      앞 글 끝에 공백 한 칸으로 붙인다.
    stats가 주어지면 stats["joined"]에 이어 붙인 곳 수를 넣는다.
    """
    out = ""
    joined = 0
    for raw in chunks:
        _, c = _split_mark(raw)
        if not c:
            continue
        if not out:
            out = c
            continue
        lines = c.splitlines()
        # 겹쳐 찍힌 줄(앞 글 마지막 줄과 같은 첫 줄)을 머리글 판단보다 먼저 뺀다.
        # 같은 과목 머리글 줄이 겹쳐 찍혀도 과목 블록이 두 번 생기지 않게.
        last = out.rstrip().splitlines()[-1].strip()
        if lines[0].strip() == last:
            lines = lines[1:]
        rest = "\n".join(lines).strip()
        if not rest:
            continue
        if subject_headers(rest.splitlines()[0]):  # 새 과목 머리글로 시작
            out += "\n\n" + rest
            continue
        out = out.rstrip() + " " + rest
        joined += 1
    if stats is not None:
        stats["joined"] = joined
    return out


def _run_transcribe(prefix: str, api_key: str, sources, what: str, *, force: bool) -> str:
    """그림 글자 읽기. 결과: 'ok' · 'fail' · 'limit'(자동 상한) · 'total'(전체 상한).

    force=False(자동): 그림별 캐시(TX_CACHE_KEY)에 없는 새 그림만 한 장씩 읽어 넣은 순서대로 잇는다
    (이미 보낸 그림은 다시 보내지 않는다. 다른 화면에서 넣은 같은 그림도 캐시를 쓴다).
    force=True(교사가 누른 버튼): 캐시를 무시하고 넣은 그림 전체를 한 번에 읽는다.
    서명(auto_tx_sig)은 호출하는 쪽이 호출 '전에' 저장한다(실패해도 같은 그림으로 다시 부르지 않음).
    """
    ss = st.session_state
    k = lambda name: f"{prefix}{name}"  # noqa: E731
    try:
        # 검증·전처리 먼저(여기서 실패하면 호출도, 횟수 증가도 없다).
        parts, previews = _image_parts(sources)
        cache = ss.setdefault(TX_CACHE_KEY, {})
        digests = [hashlib.sha256(f.getvalue()).hexdigest() for f in sources]
        if force:
            block = _tx_budget_block(auto=False)
            if block:
                return block
            transcript = _call_transcribe(parts, api_key, auto=False)
            if len(set(digests)) == 1:
                _cache_put(cache, digests[0], transcript)
            ss.pop(k("tx_joined"), None)
        else:
            chunks: list[str] = []
            seen: set[str] = set()
            for part, digest in zip(parts, digests):
                if digest in seen:
                    continue
                seen.add(digest)
                if digest not in cache:
                    block = _tx_budget_block(auto=True)
                    if block:
                        return block
                    # 앞 장 끝부분을 문맥으로 함께 보낸다(쪽을 넘어간 과목을 잇게). 이름 등은 가려서.
                    prev = _join_transcripts(chunks)
                    tail = ""
                    if prev:
                        tmap, _ = masked_ctx([prev])
                        tail = _context_tail(prev, tmap)
                    out = _call_transcribe([part], api_key, auto=True, context_tail=tail)
                    if tail:
                        out = remove_mask(out, tmap)
                    _cache_put(cache, digest, out)
                chunks.append(cache[digest])
            stats: dict = {}
            transcript = _join_transcripts(chunks, stats)
            ss[k("tx_joined")] = int(stats.get("joined", 0))
        note_ai_ok()
        # 읽은 글 text_area(key=...image_transcript)보다 먼저 실행되므로 값 지정이 허용된다.
        ss[k("image_transcript")] = transcript
        ss[k("auto_tx_last")] = transcript
        ss[k("image_previews")] = previews
        ss.pop(k("image_verify"), None)
        ss.pop(k("tx_added"), None)
        try:
            ss[k("tx_char_cap")] = transcript_char_cap(parts)
        except Exception:
            ss.pop(k("tx_char_cap"), None)
        # 이력에는 본문 없이 요약 라벨만 남긴다(이름 등이 이력에 남지 않게).
        n_subj, n_chars, _ = transcript_summary(transcript)
        record_history(f"그림에서 읽음({what})", f"그림에서 읽음 · 과목 {n_subj} · {n_chars}자")
        if transcript_shows_pii(transcript):
            ss[k("pii_seen")] = True
            ss[AUTO_TX_OFF_KEY] = True
        else:
            ss.pop(k("pii_seen"), None)
        return "ok"
    except GeminiCreditError as e:
        st.error(f"❌ {safe_error(e, with_type=False)}")
    except ValueError as e:
        st.error(f"❌ {safe_error(e, with_type=False)}")
    except Exception as e:
        if force or isinstance(e, GuideLeakError):
            st.error(ai_fail_text(e))
        else:
            st.error(f"{AUTO_TX_FAIL_MESSAGE} (사유: {safe_error(e)})")
    return "fail"


def transcript_summary(text: str) -> tuple[int, int, int]:
    """(과목 수, 글자 수, ⟦?⟧ 개수). 과목 수는 split_by_subject와 같은 헤더 규칙(subject_headers)."""
    text = text or ""
    return len(subject_headers(text)), len(text.strip()), count_uncertain(text)


TX_ADDED_NOTE_KEY = "_tx_added_note"


def _append_transcript(cur: str, tx: str, stats: dict | None = None) -> str:
    """입력칸 글(cur) 뒤에 읽은 글(tx)을 붙인다.

    - 입력칸이 비었으면 tx 그대로.
    - 입력칸에 과목 머리글('과목명: …')이 있으면 그림 여러 장 잇기와 같은 규칙(_join_transcripts):
      tx가 과목명으로 시작하면 빈 줄 뒤 새 블록, 아니면 쪽을 넘어간 앞 과목에 이어 붙인다
      (겹쳐 찍힌 줄은 한 번만).
    - 과목 머리글이 없는 글이면 빈 줄 하나 뒤에 붙인다.
    """
    cur = (cur or "").rstrip()
    _, tx = _split_mark(tx)
    if stats is not None:
        stats["joined"] = 0
    if not tx:
        return cur
    if not cur.strip():
        return tx
    if subject_headers(cur):
        return _join_transcripts([cur, tx], stats)
    return f"{cur}\n\n{tx}"


def _add_transcript_to_input(prefix: str, target: str) -> None:
    """on_click: 읽은 글을 검토 입력칸(target)에 이어 붙인다. 같은 글은 한 번만 넣는다."""
    ss = st.session_state
    k = lambda name: f"{prefix}{name}"  # noqa: E731
    tx = normalize_input(str(ss.get(k("image_transcript")) or "")).strip()
    if not tx:
        return
    digest = hashlib.sha256(tx.encode("utf-8")).hexdigest()
    if ss.get(k("tx_added")) == digest:
        return
    stats: dict = {}
    joined = _append_transcript(str(ss.get(target) or ""), tx, stats)
    truncated = len(joined) > MAX_TEXT_CHARS
    ss[target] = joined[:MAX_TEXT_CHARS]
    ss[k("tx_added")] = digest
    n_img = len(ss.get(k("image_previews")) or []) or 1
    ss[TX_ADDED_NOTE_KEY] = {
        "n": n_img, "joined": int(stats.get("joined", 0)), "truncated": truncated,
    }


def render_tx_warnings(text: str, cap) -> None:
    """읽은 글 이상 신호(그림보다 너무 김·같은 문장 되풀이)를 경고로만 보여 준다(막지 않음)."""
    if transcript_too_long(text, cap):
        st.warning(TX_TOO_LONG_WARNING)
    n_rep = repeated_sentences(text)
    if n_rep:
        st.warning(TX_REPEAT_WARNING.format(n=n_rep))


def _render_thumbnails(sources) -> None:
    """넣은 그림 작은 미리보기 + 장수 안내."""
    st.success(f"✅ 그림 {len(sources)}장 들어갔습니다")
    if len(sources) > 1:
        st.caption(PAGE_ORDER_HINT)
    cols = st.columns(min(len(sources), 5))
    for i, f in enumerate(sources[:10]):
        with cols[i % len(cols)]:
            name = str(getattr(f, "name", ""))
            if mime_for_name(name).startswith("image/"):
                try:
                    st.image(f.getvalue(), caption=name, width=120)
                    continue
                except Exception:
                    pass
            st.caption(f"📄 {name}")


def render_image_input(
    api_key: str,
    prefix: str = "",
    what: str = "학생부",
    run_label: str = RUN_REVIEW_LABEL,
    add_target: str = "",
) -> str:
    """1단계 먼저 확인(동의) → 2단계 그림 넣기(Ctrl+V·끌어다 놓기·카메라) → 자동 글자 읽기 → 읽은 글 편집.

    add_target: 검토 입력칸 세션 key. 주면 '확인했어요, 입력칸에 추가'·'비우고 다음 장' 버튼을
    보여 준다(읽은 글을 입력칸에 쌓고, 그림·읽은 글만 비운 뒤 다음 장을 읽는 흐름).

    읽은 글(교사가 고친 텍스트)을 돌려준다. prefix로 위젯·결과 세션 키를 구분해
    모드1(학생부, prefix "")과 모드2(자기평가서 "eval_", 수행평가 자료 "act_")가 같은
    파이프라인을 공유한다. 전처리·읽은 글 캐시와 결과는 세션에만 두며 '모두 지우기'로 지워진다.
    동의는 학생마다 한 번 받고(IMG_CONSENT_SESSION_KEY), 동의 전에는 모든 입력이 잠긴다.
    """
    ss = st.session_state
    k = lambda name: f"{prefix}{name}"  # noqa: E731

    st.markdown("##### 1단계: 먼저 확인")
    st.warning(IMAGE_CONSENT_SHORT)
    with st.expander("자세히", expanded=False):
        st.markdown(IMAGE_CONSENT_NOTICE)
    # 값만 세션 전체에서 공유한다(위젯 생성 전이라 값 지정이 허용된다).
    ss[k("image_consent")] = bool(ss.get(IMG_CONSENT_SESSION_KEY, False))
    consent = st.checkbox(
        IMAGE_CONSENT_LABEL,
        key=k("image_consent"),
        on_change=_on_img_consent,
        args=(k("image_consent"),),
    )

    st.markdown("##### 2단계: 그림 넣기")
    if not consent:
        st.info(CONSENT_FIRST_INFO)
    st.markdown(CAPTURE_HINT)
    # 업로더 상자는 Ctrl+V 이미지 붙여넣기를 스스로 받는다(별도 스크립트 없음).
    with st.container(border=True):
        img_files = st.file_uploader(
            IMAGE_UPLOADER_LABEL,
            type=list(ALLOWED_EXTENSIONS),
            accept_multiple_files=True,
            key=_img_widget_key(prefix, "image_files"),
            disabled=not consent,
            help="png·jpg·webp 그림 또는 스캔 PDF. 파일당 15MB, 합계 18MB까지.",
        )
    sources = _image_sources(prefix, consent, img_files)
    if consent and sources:
        _render_thumbnails(sources)

    # ── 자동 글자 읽기: 새 그림 묶음마다 1번(호출 전에 서명 저장 → 실패해도 반복 호출 없음) ──
    sig = sources_sig(sources) if (consent and sources) else ""
    has_tx = k("image_transcript") in ss
    cur_tx = str(ss.get(k("image_transcript")) or "")
    # 교사가 읽은 글을 모두 지워 빈칸이면 '고친 글'로 보지 않는다(새 그림 자동 읽기를 막지 않음).
    edited = has_tx and bool(cur_tx.strip()) and cur_tx != ss.get(k("auto_tx_last"))
    pending = bool(sig) and sig != ss.get(k("auto_tx_sig"))
    block = ""
    if pending:
        if not api_key.strip():
            block = "nokey"
        elif ss.get(AUTO_TX_OFF_KEY):
            block = "pii"
        elif _tx_budget_block(auto=True):
            block = _tx_budget_block(auto=True)
        elif edited:
            block = "edited"
        else:
            ss[k("auto_tx_sig")] = sig
            status = _run_transcribe(prefix, api_key, sources, what, force=False)
            if status in ("limit", "total"):
                block = status
            pending = False
    if block == "nokey":
        st.warning(f"⚠️ 그림을 자동으로 읽지 못했어요. {AI_OFF_MESSAGE}")
    elif block == "pii":
        st.info("이 접속에서는 자동 읽기를 멈췄어요. 이름을 가렸는지 확인한 뒤 아래 버튼을 눌러 주세요.")
    elif block == "limit":
        st.info(f"자동 읽기({AUTO_TX_LIMIT}번)를 다 썼어요. 이제는 아래 버튼을 눌러 읽어 주세요.")
    elif block == "total":
        st.info(TX_TOTAL_MESSAGE)
    elif block == "edited":
        st.info(
            "새 그림이 들어왔지만, 직접 고친 글을 지키려고 자동으로 읽지 않았어요. "
            f"새 그림을 읽으려면 '{TRANSCRIBE_NEW_LABEL}'을 누르세요."
        )

    # 이름이 보였던 뒤(이 화면 또는 이 접속의 자동 중단)에는 그림을 다시 보내기 전에 한 번 더 확인한다.
    recheck_ok = True
    if ss.get(AUTO_TX_OFF_KEY) or ss.get(k("pii_seen")):
        rkey = k("pii_recheck")
        if ss.get(k("pii_recheck_sig")) != sig:  # 그림이 바뀌면 다시 확인
            ss.pop(rkey, None)
            ss[k("pii_recheck_sig")] = sig
        recheck_ok = st.checkbox(PII_RECHECK_LABEL, key=rkey, disabled=not (consent and sources))

    has_tx = k("image_transcript") in ss
    if pending and has_tx:
        label = TRANSCRIBE_NEW_LABEL
    elif has_tx:
        label = TRANSCRIBE_LABEL
    else:
        label = TRANSCRIBE_FIRST_LABEL
    c_run, c_clear = st.columns([3, 2])
    with c_run:
        clicked = st.button(
            label,
            key=f"btn_{prefix}transcribe" if prefix else "btn_transcribe",
            width="stretch",
            disabled=not (consent and sources and recheck_ok),
        )
    with c_clear:
        st.button(
            IMAGE_CLEAR_LABEL,
            key=f"btn_{prefix}image_clear",
            width="stretch",
            on_click=_clear_image_state,
            args=(prefix,),
            disabled=not (sources or has_tx or ss.get(k("pasted_imgs")) or ss.get(TX_CACHE_KEY)),
        )
    if clicked:
        if not api_key.strip():
            st.warning(f"⚠️ {AI_OFF_MESSAGE}")
        elif sig and ss.get(k("force_sig")) == sig:
            # 연타 방지: 같은 그림은 버튼으로 한 번만 다시 읽는다.
            st.info(FORCE_COOLDOWN_MESSAGE)
        else:
            ss[k("auto_tx_sig")] = sig
            status = _run_transcribe(prefix, api_key, sources, what, force=True)
            if status == "ok":
                ss[k("force_sig")] = sig
            elif status == "total":
                st.info(TX_TOTAL_MESSAGE)
    if not consent:
        need = ""  # 위 '먼저 1단계에 체크' 안내와 겹치지 않게
    elif not sources:
        need = "그림을 넣으면 읽을 수 있습니다"
    elif not recheck_ok:
        need = "위 확인 칸에 체크하면 읽을 수 있습니다"
    else:
        need = ""
    render_action_status(api_key, need=need)
    if ss.get(k("pii_seen")):
        st.error(PII_SEEN_MESSAGE)

    st.caption("⬇️ 읽은 글이 아래에 나옵니다. 틀린 글자는 직접 고치세요.")
    if k("image_transcript") not in ss:
        return ""

    n_subj, n_chars, n_unsure = transcript_summary(str(ss.get(k("image_transcript")) or ""))
    if n_unsure:
        st.warning(
            f"⚠️ 그림에서 글 읽기 끝. 글자가 흐려 확실하지 않은 곳: **{n_unsure}곳**\n\n"
            f"{UNCERTAIN_MARK} 표시(확실하지 않은 글자)를 그림과 비교해 고친 뒤 "
            f"「{run_label}」을(를) 누르세요."
        )
    else:
        st.caption("✅ 그림에서 글 읽기 끝. 확실하지 않은 곳 없음. 그래도 그림과 한 번 비교해 주세요.")
    n_joined = int(ss.get(k("tx_joined"), 0) or 0)
    if n_joined:
        st.caption(JOINED_NOTE.format(n=n_joined))
    render_tx_warnings(str(ss.get(k("image_transcript")) or ""), ss.get(k("tx_char_cap")))

    with st.expander("📝 읽은 글 보기·고치기", expanded=bool(n_unsure)):
        summary = f"과목 {n_subj}개 · {n_chars:,}자" if n_subj else f"{n_chars:,}자"
        if n_joined:
            summary += f" · 쪽을 넘어간 과목 {n_joined}곳 이어 붙임"
        st.caption(summary)
        col_img, col_txt = st.columns(2)
        with col_img:
            st.markdown("**그림**")
            for name, data in ss.get(k("image_previews"), []):
                if data:
                    st.image(data, caption=name, width="stretch")
                else:
                    st.caption(f"📄 {name} (PDF — 미리보기 없음)")
        with col_txt:
            st.markdown("**읽은 글 (그림과 비교해 직접 고칠 수 있습니다)**")
            transcript = normalize_input(st.text_area(
                "읽은 글",
                key=k("image_transcript"),
                height=420,
                label_visibility="collapsed",
            ))
    st.caption(
        "ℹ️ 읽은 글은 원문의 오탈자·띄어쓰기를 고치지 않고 그대로 옮기도록 요청합니다. "
        f"아래 {run_label}은(는) 이 글을 그대로 씁니다(이름 등은 자동으로 가려서 보냄)."
    )
    if add_target:
        added = ss.get(k("tx_added")) == hashlib.sha256(
            normalize_input(str(ss.get(k("image_transcript")) or "")).strip().encode("utf-8")
        ).hexdigest()
        c_add, c_next = st.columns([3, 2])
        with c_add:
            st.button(
                ADD_TO_INPUT_LABEL,
                key=f"btn_{prefix}tx_add",
                type="primary",
                width="stretch",
                on_click=_add_transcript_to_input,
                args=(prefix, add_target),
                disabled=added or not transcript.strip(),
            )
        with c_next:
            st.button(
                NEXT_PAGE_LABEL,
                key=f"btn_{prefix}tx_next",
                width="stretch",
                on_click=_clear_image_state,
                args=(prefix,),
                help="그림과 읽은 글만 비웁니다. 입력칸에 넣은 글은 그대로 남아요.",
            )
        if added:
            st.caption(ADDED_ALREADY_NOTE)

    # 비교하기: 그림은 가릴 수 없어 그대로 가지만, 읽은 글은 가려서 보낸다.
    verify_map, _ = masked_ctx([transcript, major])
    verify_ok = (
        render_risk_gate([transcript], f"risk_ack_{prefix}verify", verify_map, inherit=True)
        if transcript.strip()
        else True
    )
    if st.button(
        VERIFY_LABEL,
        key=f"btn_{prefix}verify_transcript" if prefix else "btn_verify_transcript",
        disabled=not (consent and sources and transcript.strip() and verify_ok and recheck_ok),
    ):
        try:
            parts, _ = _image_parts(sources)
            with st.spinner("그림과 읽은 글을 비교하는 중…"):
                st.session_state[k("image_verify")] = verify_transcription_with_gemini(
                    parts, transcript, api_key, verify_map
                )
        except GeminiCreditError as e:
            st.error(f"❌ {safe_error(e, with_type=False)}")
        except ValueError as e:
            st.error(f"❌ {safe_error(e, with_type=False)}")
        except Exception as e:
            st.error(ai_fail_text(e))
    if not (consent and sources):
        v_need = "그림과 비교하려면 그림이 올라가 있어야 합니다"
    elif not recheck_ok:
        v_need = "위 확인 칸에 체크하면 비교할 수 있습니다"
    else:
        v_need = ""
    render_action_status(api_key, gate_ok=verify_ok, need=v_need)

    diffs = st.session_state.get(k("image_verify"))
    if diffs is not None:
        if diffs:
            st.warning(f"그림과 다른 곳 **{len(diffs)}건** — 읽은 글을 직접 고쳐 주세요.")
            st.dataframe(
                pd.DataFrame(diffs).rename(
                    columns={"transcript": "읽은 글", "image": "그림", "note": "설명"}
                ),
                width="stretch",
                hide_index=True,
            )
        else:
            st.success("✅ 그림과 비교한 결과 다른 곳을 찾지 못했습니다.")
    return transcript


# ──────────────────────────────────────────────
# 학생 간 유사도 검사 결과 표시
# ──────────────────────────────────────────────
SIMILARITY_CACHE_KEY = "_similarity_cache"
SIMILARITY_CACHE_MAX = 8


def similar_pairs_cached(items: list[tuple[str, str]]) -> list[tuple[str, str, float]]:
    """find_similar_pairs 결과를 이 세션 안에서만 캐시한다 (rerun마다 O(N²) 재계산 방지).

    키는 (이름, 본문) 목록의 SHA-256 해시. 서버 전역 캐시(st.cache_*)는 다른 사용자와
    공유될 수 있어 쓰지 않으며, '모두 지우기'(clear_all_session)로 함께 지워진다.
    """
    h = hashlib.sha256()
    for name, text in items:
        for part in (name, text):
            b = (part or "").encode("utf-8")
            h.update(len(b).to_bytes(8, "big"))
            h.update(b)
    key = h.hexdigest()
    cache = st.session_state.setdefault(SIMILARITY_CACHE_KEY, {})
    if key not in cache:
        if len(cache) >= SIMILARITY_CACHE_MAX:
            cache.clear()
        cache[key] = find_similar_pairs(items)
    return list(cache[key])


def render_similarity_check(items: list[tuple[str, str]]) -> None:
    """학생 간 유사도 검사 결과를 표시한다."""
    if len(items) < 2:
        return
    pairs = similar_pairs_cached(items)
    if pairs:
        st.error(
            f"🚨 **학생 간 유사도 경고 {len(pairs)}쌍** — 생기부에 동일·유사 문장이 "
            "여러 학생에게 반복 기재되면 감사 지적 대상입니다. 개별화가 필요합니다."
        )
        sim_df = pd.DataFrame(
            [{"학생 A": a, "학생 B": b, "유사도": f"{r * 100:.0f}%"} for a, b, r in pairs]
        )
        st.dataframe(sim_df, width="stretch", hide_index=True)
    else:
        st.success("✅ 학생 간 유사도 검사: 유사한 쌍이 발견되지 않았습니다.")


def render_shared_sentence_check(items: list[tuple[str, str]]) -> None:
    """여러 학생에게 반복된 문장(문장 단위 중복)을 표시한다. API 호출 없음."""
    if len(items) < 2:
        return
    st.markdown("**🔁 여러 학생에게 반복된 문장**")
    shared = memo("shared_sentences", [list(x) for x in items], lambda: find_shared_sentences(items))
    if not shared:
        st.success("✅ 여러 학생에게 반복된 문장이 없습니다.")
        return
    st.warning(f"⚠️ **반복된 문장 {len(shared)}건**이 발견되었습니다.")
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "반복 문장": sentence,
                    "학생 수": len(names),
                    "학생": ", ".join(names),
                }
                for sentence, names in shared
            ]
        ),
        width="stretch",
        hide_index=True,
    )
    st.caption(
        "같은 문장이 여러 학생에게 들어가면 감사 지적 대상이 될 수 있습니다. "
        "학생별 활동 내용으로 개별화해 주세요."
    )


# 학생 수가 이보다 많으면 유사도(O(N²))·반복 문장 검사를 버튼을 눌렀을 때만 계산한다.
SIMILARITY_AUTO_MAX = 20


def render_similarity_section(items: list[tuple[str, str]], key: str) -> None:
    """학생 간 유사도 + 반복 문장 검사. N>SIMILARITY_AUTO_MAX면 버튼으로 실행(결과는 세션 캐시)."""
    if len(items) < 2:
        return
    if len(items) > SIMILARITY_AUTO_MAX:
        flag = f"_sim_run_{key}"
        sig = text_sig([list(x) for x in items])
        if st.session_state.get(flag) != sig:
            if st.button(
                f"👥 유사도·반복 문장 검사 실행 ({len(items)}명)",
                key=f"sim_btn_{key}",
                width="stretch",
            ):
                st.session_state[flag] = sig
            else:
                st.caption("학생 수가 많아 버튼을 누를 때만 계산합니다(API 호출 없음).")
                return
    render_similarity_check(items)
    render_shared_sentence_check(items)
    render_near_duplicate_sentences(items)


NEAR_DUP_SHOW_MAX = 50


def render_near_duplicate_sentences(items: list[tuple[str, str]]) -> None:
    """학생 사이의 '거의 같은' 문장(글자 3-gram 유사도) 표. API 호출 없음."""
    if len(items) < 2:
        return
    pairs = memo(
        "near_dup_sentences",
        [list(x) for x in items],
        lambda: find_near_duplicate_sentences(items),
    )
    st.markdown("**🧩 학생 간 거의 같은 문장 (문장 단위)**")
    if not pairs:
        st.success("✅ 학생 사이에 거의 같은 문장이 없습니다.")
        return
    st.warning(f"⚠️ 거의 같은 문장 **{len(pairs)}쌍** — 표현을 학생별로 바꿔 주세요.")
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "학생 A": p["a"],
                    "문장 A": p["sentence_a"],
                    "학생 B": p["b"],
                    "문장 B": p["sentence_b"],
                    "유사도": f"{p['score'] * 100:.0f}%",
                }
                for p in pairs[:NEAR_DUP_SHOW_MAX]
            ]
        ),
        width="stretch",
        hide_index=True,
    )
    if len(pairs) > NEAR_DUP_SHOW_MAX:
        st.caption(f"유사도가 높은 {NEAR_DUP_SHOW_MAX}쌍만 표시합니다.")


# ──────────────────────────────────────────────
# Gemini 세특 품질 진단 결과 표시 (수석교사 루브릭)
# ──────────────────────────────────────────────
def render_quality_result(q: dict) -> None:
    """품질 진단 결과(루브릭 점수 + 총평 + 개선 제안)를 렌더링한다."""
    # 모델 출력(마스킹 복원 후)은 모두 safe_md로 이미지·링크·URL·HTML을 무력화해 보인다
    # (프롬프트 주입으로 외부 주소를 가리키는 이미지 마크다운가 들어와도 외부 요청이 나가지 않게).
    scores = q.get("scores", [])
    if scores:
        cols = st.columns(len(scores))
        for col, s in zip(cols, scores):
            col.metric(safe_md(s.get("criterion", "")), f"{safe_md(s.get('score', '-'))}/5")
        avg = sum(float(s.get("score", 0) or 0) for s in scores) / len(scores)
        st.progress(min(avg / 5, 1.0), text=f"종합 {avg:.1f} / 5.0")
        with st.expander("기준별 세부 코멘트"):
            for s in scores:
                st.markdown(
                    f"- **{safe_md(s.get('criterion', ''))} ({safe_md(s.get('score', '-'))}/5)**: "
                    f"{safe_md(s.get('comment', ''))}"
                )
    if q.get("overall"):
        st.markdown(f"**🧑‍🏫 총평**: {safe_md(q['overall'])}")
    improvements = q.get("improvements", [])
    if improvements:
        st.markdown("**✅ 개선 제안**")
        for i, imp in enumerate(improvements, 1):
            st.markdown(f"{i}. {safe_md(imp)}")


def render_quality_compact(q: dict) -> None:
    """expander 내부용 품질 진단 결과 (중첩 expander 없이 한 덩어리로)."""
    scores = q.get("scores", [])
    if scores:
        avg = sum(float(s.get("score", 0) or 0) for s in scores) / len(scores)
        st.markdown(f"**🏅 품질 진단 — 종합 {avg:.1f} / 5.0**")
        st.markdown(
            " · ".join(
                f"{safe_md(s.get('criterion', ''))} **{safe_md(s.get('score', '-'))}/5**"
                for s in scores
            )
        )
    if q.get("overall"):
        st.markdown(f"🧑‍🏫 {safe_md(q['overall'])}")
    improvements = q.get("improvements", [])
    if improvements:
        st.markdown("개선 제안: " + " / ".join(safe_md(i) for i in improvements))


def render_quality_block(
    text: str,
    major: str,
    api_key: str,
    state_key: str,
    mask_map: list[tuple[str, str]] | None = None,
) -> None:
    """품질 진단 실행 버튼 + 결과 표시 블록.

    text는 이미 마스킹된 상태로 받는다. major(희망 진로/학과)는 교사 자유 입력이라
    이름이 섞일 수 있으므로 이 함수 안에서 마스킹해 전송한다. 루브릭 코멘트가
    마스킹 토큰을 인용할 수 있으므로 mask_map이 주어지면 결과 전체를 원래
    표현으로 복원해 보여준다.
    """
    render_sub("세특 품질 진단 (수석교사 루브릭)")
    st.caption("구체성 · 개별성 · 탐구 과정 · 성장·변화 · 진로 연계 5개 기준으로 평가합니다.")
    gate_ok = render_risk_gate(
        [text, major], f"risk_ack_{state_key}", mask_map or [], inherit=True
    )
    if st.button(
        "품질 진단 실행",
        key=f"btn_{state_key}",
        width="stretch",
        disabled=not gate_ok,
    ):
        if not api_key.strip():
            st.warning(f"⚠️ {AI_OFF_MESSAGE}")
        else:
            with st.spinner(f"수석교사 루브릭 평가 중… ({AI_MODEL})"):
                try:
                    result = assess_quality_with_gemini(
                        text, apply_mask(major, mask_map or []), api_key
                    )
                    st.session_state[state_key] = remove_mask_deep(
                        result, mask_map or []
                    )
                except Exception as e:
                    st.error(f"❌ 품질 진단 실패: {safe_error(e)}")
    render_action_status(api_key, gate_ok=gate_ok)
    q = st.session_state.get(state_key)
    if q:
        render_quality_result(q)


# ──────────────────────────────────────────────
# Gemini 오탈자·맞춤법 검사 결과 표시
# ──────────────────────────────────────────────
def _proofread_sig_key(state_key: str) -> str:
    return f"{state_key}__sig"


def set_proofread(state_key: str, text: str, items: list[dict]) -> None:
    """오탈자 결과를 검사한 본문 서명과 함께 저장한다."""
    st.session_state[state_key] = items
    st.session_state[_proofread_sig_key(state_key)] = text_sig(text)


def get_proofread(state_key: str, text: str):
    """저장된 오탈자 결과. 검사한 본문과 지금 본문이 다르면 None(숨김)."""
    items = st.session_state.get(state_key)
    if items is None:
        return None
    sig = st.session_state.get(_proofread_sig_key(state_key))
    if sig is not None and sig != text_sig(text):
        return None
    return items


def render_proofread_block(
    text: str,
    api_key: str,
    mask_map: list[tuple[str, str]],
    state_key: str,
    apply_to_key: str | None = None,
    clear_keys: tuple[str, ...] = (),
    send_ok: bool | None = None,
) -> None:
    """오탈자 검사 실행 버튼 + 결과(표·하이라이트·교정 반영본) 표시 블록.

    apply_to_key가 주어지면 교정 반영본을 해당 세션 키(예: draft_text)에
    원클릭으로 덮어쓰는 버튼을 함께 표시한다. send_ok가 주어지면(같은 본문의 게이트를
    이미 거친 경우) 그 값을 쓰고, 없으면 공통 개인정보 게이트를 직접 띄운다.
    """
    render_sub("오탈자·맞춤법 검사")
    st.caption("오탈자·맞춤법·띄어쓰기·조사 오용을 검사합니다. 개조식 어미는 오류로 보지 않습니다.")
    if send_ok is None:
        send_ok = render_risk_gate([text], f"risk_ack_{state_key}", mask_map, inherit=True)
    if st.button(
        "오탈자 검사 실행",
        key=f"btn_{state_key}",
        width="stretch",
        disabled=not send_ok,
    ):
        if not api_key.strip():
            st.warning(f"⚠️ {AI_OFF_MESSAGE}")
        else:
            with st.spinner(f"오탈자 검사 중… ({AI_MODEL})"):
                try:
                    items = proofread_with_gemini(apply_mask(text, mask_map), api_key)
                    for it in items:
                        it["wrong"] = remove_mask(it["wrong"], mask_map)
                        it["correct"] = remove_mask(it["correct"], mask_map)
                    set_proofread(state_key, text, items)
                    # 위쪽 오류 리포트(줄·문장별)가 새 결과를 반영하도록 다시 그린다.
                    st.rerun()
                except Exception as e:
                    st.error(f"❌ 오탈자 검사 실패: {safe_error(e)}")
    render_action_status(api_key, gate_ok=send_ok)

    # 검사한 본문과 지금 본문이 다르면(교사가 고쳤거나 새 초안) 옛 결과는 숨긴다.
    items = get_proofread(state_key, text)
    if items is None:
        if st.session_state.get(state_key) is not None:
            st.caption("ℹ️ 본문이 바뀌어 이전 오탈자 검사 결과를 숨겼습니다. 다시 검사해 주세요.")
        return
    if not items:
        st.success("✅ 발견된 오탈자가 없습니다.")
        return

    st.warning(f"오탈자·표기 오류 **{len(items)}건** 발견")
    df = pd.DataFrame(items).rename(
        columns={"wrong": "잘못된 표기", "correct": "교정안", "reason": "사유"}
    )
    st.dataframe(
        df[["잘못된 표기", "교정안", "사유"]], width="stretch", hide_index=True
    )

    # 원문에서 실제로 위치를 찾은 항목만 하이라이트·자동 교정에 사용
    found = [it for it in items if it["wrong"] and it["wrong"] in text]
    if found:
        render_highlight_box(text, [it["wrong"] for it in found])
        # 같은 표기가 여러 곳에 있으면 어느 곳인지 모호하므로 자동 반영하지 않는다
        # (예전에는 모든 곳을 바꿔 멀쩡한 곳까지 고쳐졌다).
        res = apply_proofread_items(text, found)
        corrected = res["text"]
        if res["ambiguous"]:
            st.caption(
                "⚠️ 같은 표기가 여러 곳에 있어 자동 반영하지 않은 항목: "
                + ", ".join(f"「{safe_md(it['wrong'])}」" for it in res["ambiguous"])
                + " — 아래 교정 반영본에서 해당 위치를 직접 고쳐 주세요."
            )
        # 다시 검사하면 새 교정본이 보이도록 동기화(고친 내용은 그대로 적용된다).
        corrected = synced_text_area(
            st, "교정 반영본 (복사해서 사용하세요)", f"ta_{state_key}", corrected, height=200
        )
        if apply_to_key:
            if st.button(
                "✅ 교정 반영본을 본문에 적용",
                key=f"apply_{state_key}",
                width="stretch",
            ):
                push_undo(apply_to_key, st.session_state.get(apply_to_key, text))
                st.session_state[apply_to_key] = corrected
                record_history("오탈자 교정 반영", corrected)
                st.session_state.pop(state_key, None)
                for k in clear_keys:
                    st.session_state.pop(k, None)
                st.rerun()
    missing = len(items) - len(found)
    if missing:
        st.caption(f"ℹ️ {missing}건은 원문에서 정확한 위치를 찾지 못해 표로만 표시했습니다.")


# ──────────────────────────────────────────────
# Gemini 분량 조절 실행 UI (줄이기/늘리기)
# ──────────────────────────────────────────────
def sidebar_uses_bytes() -> bool:
    """화면 맨 위 '분량 기준'(len_unit)이 NEIS 바이트인지 (모든 분량 판정·조절이 이 값을 따른다)."""
    return str(st.session_state.get("len_unit", "")).startswith("NEIS 바이트")


def _length_adjust_fn(
    api_key: str,
    mask_map: list[tuple[str, str]],
    guide_mode: str | None = None,
    enrich: bool = False,
):
    """adjust_to_target용: 실제 본문을 받아 마스킹 → Gemini 조절 → 복원한 본문을 돌려준다.

    guide_mode: 본교 지침 발췌 모드(행특 등) — 있을 때만 넘긴다(가짜 함수 호환).
    enrich: '✨ 풍부하게 늘리기' — 있을 때만 넘긴다(기본 늘리기·자동 보정은 엄격 모드)."""
    extra = {"guide_mode": guide_mode} if guide_mode else {}
    if enrich:
        extra["enrich"] = True

    def fn(text: str, char_target: int, avoid: str | None = None) -> str:
        kw = dict(extra)
        if avoid:
            # 직전 결과가 가드에 걸린 사유(로컬 판정 문구) — 전송 전 같은 맵으로 가린다.
            kw["avoid"] = apply_mask(avoid, mask_map)
        adjusted = adjust_length_with_gemini(
            apply_mask(text, mask_map), char_target, api_key, retry=False, **kw
        )
        return remove_mask(adjusted, mask_map)

    fn.accepts_avoid = True  # core.length.adjust_to_target가 탈락 사유를 다음 요청에 싣는다
    return fn


def _synced_number_input(container, label: str, key: str, default: int, **kw) -> int:
    """기본값(사이드바 기준)이 바뀌면 입력값도 새 기본값으로 맞추고, 아니면 교사가 고친 값을 유지한다."""
    base_key = f"{key}__base"
    if key not in st.session_state or st.session_state.get(base_key) != default:
        st.session_state[key] = default
        st.session_state[base_key] = default
    return int(container.number_input(label, key=key, **kw))


def synced_text_area(container, label: str, key: str, source: str, **kw) -> str:
    """원본(source)이 바뀌면 위젯 값을 새 원본으로 맞추고, 교사가 고친 값은 유지한다.

    key가 있는 text_area는 value 인자가 바뀌어도 처음 값을 계속 보여 주기 때문에 쓴다.
    """
    src_key = f"{key}__src"
    if key not in st.session_state or st.session_state.get(src_key) != source:
        st.session_state[key] = source
        st.session_state[src_key] = source
    return container.text_area(label, key=key, **kw)


def editable_text(state_key: str, edit_key: str, label: str, height: int = 250) -> str:
    """세션 본문(state_key)을 편집칸(edit_key)과 동기화한다. 고친 내용을 state_key에 저장.

    되돌리기·분량 조절·교정 반영처럼 본문이 바뀌면 편집칸도 새 본문을 보여 준다.
    빈 편집은 저장하지 않는다(이전 내용 유지).
    """
    current = st.session_state.get(state_key, "") or ""
    edited = synced_text_area(st, label, edit_key, current, height=height)
    if edited != current:
        if edited.strip():
            st.session_state[state_key] = edited
            st.session_state[f"{edit_key}__src"] = edited
            return edited
        st.caption("빈 내용은 저장하지 않습니다(이전 내용 유지).")
    return current


def length_guard(original: str, source: str | None, words=None):
    """adjust_to_target reject_fn: 원문·입력 자료 밖 수식어·숫자·성과·금지 표현이 생긴 결과를 뺀다.

    source(입력 원문)는 이 컴퓨터에서 비교에만 쓴다(전송·프롬프트 변경 없음).
    """
    words = list(words if words is not None else (globals().get("custom_words") or []))

    def reject(after: str) -> str:
        return length_guard_reason(original, after, source, words)

    return reject


def length_repair(original: str, source: str | None):
    """adjust_to_target repair_fn: 가드에 걸린 결과에서 근거 없는 평가 부사·수식어 낱말만 지운다.

    지운 결과도 가드(length_guard)를 다시 통과해야 쓰인다 — 숫자·성과·금지 표현 탈락은 그대로.
    """
    ref = (original or "") + "\n" + (source or "")

    def repair(after: str) -> str:
        # 문단 합치기·앞 내용 재서술 문장 빼기(사실 손실 없음) 뒤 근거 없는 수식어 낱말 지우기.
        return strip_ungrounded_modifiers(repair_expansion(original, after, source), ref)

    return repair


# ── 늘리기가 모자랄 때: 쉬운 질문 3개로 사실을 보충받아 피드백 재생성 경로로 다시 만든다 ──
# 값은 세션에만 둔다(작업 파일 허용 목록·이력에 넣지 않음). 키는 'supp_' 접두어라 새 학생·모두 지우기에서 지워진다.
SUPPLEMENT_QUESTIONS: tuple[tuple[str, str, str], ...] = (
    ("자료·주제", "어떤 자료·주제로 했나요?", "예) 페놀프탈레인 지시약, 탄산수소나트륨"),
    ("결과·만든 것", "결과나 만든 것은 무엇인가요?", "예) 실험 보고서, 그래프"),
    ("교사가 본 학생 모습", "선생님이 본 학생의 모습 (한두 마디)", "예) 친구 질문에 차근차근 답함"),
)
SUPPLEMENT_MAX_CHARS = 100
SUPPLEMENT_BUTTON_LABEL = "✍️ 이 내용을 넣어 다시 만들기"
SUPPLEMENT_PREAMBLE = (
    "아래는 교사가 확인한 사실이다. 이 사실을 반영해 내용을 풍부하게 다시 쓰되, "
    "적힌 사실 밖은 지어내지 않는다."
)


def supplement_keys(widget_key: str) -> list[str]:
    return [f"supp_{widget_key}_{i}" for i in range(len(SUPPLEMENT_QUESTIONS))]


# 보충 답은 반영 뒤 칸에서는 지우지만, 결과 점검('입력에 없는 수식어' 등)과 분량 늘리기 가드가
# 그 답을 근거 자료로 보도록 이 컴퓨터 세션에만 따로 쌓아 둔다(로컬 판정 전용 — 전송·작업 파일·이력 없음).
# 키가 '_supp_ground_'로 시작해 작업 파일 허용 목록·new_student_keep_keys에 없다 → 새 학생·모두 지우기에서 지워진다.
SUPP_GROUND_PREFIX = "_supp_ground_"


def supp_grounds(widget_key: str) -> str:
    """이 결과(widget_key)에 반영한 보충 답을 줄바꿈으로 이은 글. 없으면 ""."""
    vals = st.session_state.get(f"{SUPP_GROUND_PREFIX}{widget_key}") or []
    return "\n".join(v for v in vals if isinstance(v, str) and v.strip())


def add_supp_grounds(widget_key: str, answers: list[str]) -> None:
    k = f"{SUPP_GROUND_PREFIX}{widget_key}"
    cur = [v for v in (st.session_state.get(k) or []) if isinstance(v, str)]
    for a in answers:
        a = (a or "").strip()
        if a and a not in cur:
            cur.append(a)
    if cur:
        st.session_state[k] = cur


def supplement_feedback(answers: list[str]) -> str:
    """채운 칸만 모아 피드백 문장을 만든다. 모두 비었으면 ""."""
    lines = [
        f"- {tag}: {a.strip()}"
        for (tag, _q, _p), a in zip(SUPPLEMENT_QUESTIONS, answers)
        if (a or "").strip()
    ]
    return (SUPPLEMENT_PREAMBLE + "\n" + "\n".join(lines)) if lines else ""


def render_fact_supplement(
    state_key: str,
    text: str,
    api_key: str,
    widget_key: str,
    spec: dict,
    clear_keys: tuple[str, ...] = (),
) -> None:
    """분량 영역 안의 보충 질문 칸 3개 + 큰 버튼 하나.

    spec: {"refine": fn(본문, 피드백, 마스킹 맵) -> 복원된 새 본문 (기존 피드백 재생성 경로),
           "gate_texts": 함께 보내는 원자료 등(게이트 점검용), "base": 기준 마스킹 맵(없으면 None),
           "history": 이력 이름, "clear": 성공 뒤 지울 세션 키}
    전송 전 공통 게이트(render_risk_gate, 이어받기 포함)를 그대로 거치고, 본문·답은 같은 맵으로 마스킹한다.
    """
    keys = supplement_keys(widget_key)
    answers = []
    for k, (_tag, q, ph) in zip(keys, SUPPLEMENT_QUESTIONS):
        answers.append(normalize_input(st.text_input(
            q, key=k, max_chars=SUPPLEMENT_MAX_CHARS, placeholder=ph
        )))
    fb = supplement_feedback(answers)
    gate_texts = [text, fb] + [t for t in (spec.get("gate_texts") or []) if isinstance(t, str)]
    smap, _ = masked_ctx([text, fb] + list(spec.get("mask_texts") or []), base=spec.get("base"))
    ok = render_risk_gate(gate_texts, f"risk_ack_supp_{widget_key}", smap, inherit=True)
    clicked = st.button(
        SUPPLEMENT_BUTTON_LABEL,
        key=f"supp_btn_{widget_key}",
        type="primary",
        width="stretch",
        disabled=not ok,
    )
    if clicked:
        if not api_key.strip():
            st.warning(f"⚠️ {AI_OFF_MESSAGE}")
        elif not fb:
            st.warning("⚠️ 질문 칸에 한 칸 이상 짧게 적어 주세요.")
        else:
            try:
                with st.spinner(f"보충한 내용을 넣어 다시 만드는 중… ({AI_MODEL})"):
                    new_text = spec["refine"](text, fb, smap)
                note_ai_ok()
                if (new_text or "").strip():
                    push_undo(state_key, text)
                    st.session_state[state_key] = new_text
                    for k in tuple(clear_keys) + tuple(spec.get("clear") or ()):
                        st.session_state.pop(k, None)
                    record_history(spec.get("history") or "초안(보충 입력 반영)", new_text)
                    add_supp_grounds(widget_key, answers)
                    for k in keys:  # 답은 반영 뒤 지운다(세션에 오래 남기지 않음)
                        st.session_state.pop(k, None)
                    st.rerun()
                else:
                    st.warning("⚠️ 결과가 비어 있어 원래 글을 그대로 두었습니다.")
            except Exception as e:
                st.error(ai_fail_text(e))
    render_action_status(api_key, gate_ok=ok)


def _seteuk_supplement_spec(api_key: str, target_len: int, subject: str, major: str) -> dict:
    """세특 보충 질문 → 기존 '피드백 반영 다시 쓰기'와 같은 재생성 경로·맵·게이트 대상."""
    ctx = st.session_state.get("draft_context") or {}

    def refine(draft: str, fb: str, smap) -> str:
        refined = refine_draft_with_gemini(
            apply_mask(draft, smap),
            apply_mask(fb, smap),
            target_len,
            api_key,
            context=st.session_state.get("draft_context"),
        )
        return remove_mask(refined, smap)

    return {
        "refine": refine,
        "mask_texts": [subject, major],
        "gate_texts": [subject, major]
        + [v for v in ctx.values() if isinstance(v, str)]
        + [x for x in (ctx.get("style_examples") or []) if isinstance(x, str)],
        "base": draft_base_map(),
        "history": "초안(보충 입력 반영)",
        "clear": (
            "draft_polish_note", "draft_manual_polish_note", "quality_draft", "proofread_draft",
        ),
    }


def _activity_refine(sec, draft: str, feedback: str, rmap, lim: int, api_key: str, ctx_raw: dict) -> str:
    """창체·행특 피드백 재생성(마스킹 → 재작성 → 복원). '피드백 반영'과 보충 질문이 같이 쓴다."""
    labels = {f.key: f.label for f in sec.inputs}
    joined = "\n".join(
        f"[{labels.get(k, k)}] {v}"
        for k, v in ctx_raw.items()
        if k != "club_type" and str(v or "").strip()
    )
    rules = "; ".join(forbidden_hints(sec.key))
    fb = (
        f"{feedback.strip()}\n\n(반드시 지킬 것: 명사형 종결(~함·~임), "
        f"{lim}자 이내, 다음 기재 금지 사항은 쓰지 않음 — {rules})"
    )
    refined = refine_draft_with_gemini(
        apply_mask(draft, rmap),
        apply_mask(fb, rmap),
        int(lim * 0.9),
        api_key,
        context={
            "category": sec.category,
            "observations": apply_mask(joined, rmap),
            "inputs": {"club_type": ctx_raw.get("club_type") or ""},
        },
        section=sec.key,
    )
    return remove_mask(refined, rmap)


def _activity_supplement_spec(sec, api_key: str, lim: int, ctx_raw: dict, major: str, ctx_vals) -> dict:
    """창체·행특 보충 질문 → 기존 '피드백 반영하여 다시 쓰기'와 같은 경로·맵·게이트 대상."""
    return {
        "refine": lambda draft, fb, smap: _activity_refine(
            sec, draft, fb, smap, lim, api_key, ctx_raw
        ),
        "mask_texts": [major] + list(ctx_vals),
        "gate_texts": [major] + list(ctx_vals),
        "base": None,
        "history": f"{sec.name} 초안(보충 입력 반영)",
        "clear": (f"act_sec_{sec.key}_polish_note",),
    }


def auto_expand_draft(
    text: str,
    *,
    key: str,
    bmap: list[tuple[str, str]],
    source: str | None,
    target_chars: int,
    by_bytes: bool,
    enabled: bool,
    words=None,
    guide_mode: str | None = None,
) -> dict:
    """생성 직후 자동 분량 보정(초안 생성 한 번 누름에 포함). 작업 스레드에서도 부를 수 있다.

    목표(글자 수, 바이트 기준이면 ×3)의 92% 미만이고 입력 자료가 넉넉할 때만 늘리고,
    가드(length_guard)를 통과한 결과만 쓴다. 실패하면 원문 그대로. 반환: auto_expand 결과 + note.
    """
    unit = UNIT_BYTES if by_bytes else UNIT_CHARS
    target = int(target_chars or 0) * (3 if by_bytes else 1)
    res = auto_expand(
        text,
        target,
        unit,
        _length_adjust_fn(key, bmap, guide_mode),
        source=source,
        reject_fn=length_guard(text, source, words),
        enabled=bool(enabled) and bool((key or "").strip()),
        repair_fn=length_repair(text, source),
    )
    res["note"] = auto_expand_note(res["final"], unit) if res["applied"] else ""
    return res


def render_length_adjuster(
    state_key: str,
    api_key: str,
    mask_map: list[tuple[str, str]],
    default_len: int,
    widget_key: str,
    clear_keys: tuple[str, ...] = (),
    guide_mode: str | None = None,
    source: str | None = None,
    supplement: dict | None = None,
) -> None:
    """세션 상태 state_key 본문의 분량을 화면 맨 위 '분량 기준'(글자/NEIS 바이트)에 맞춰 조절한다.

    목표 기본값 = default_len(항목 제한 글자 수, 바이트 기준이면 ×3). 결과는 실제 글자 수·바이트를
    재어 확인하고(core.length.adjust_to_target), 넘치면 재시도 후 문장 경계에서 다듬는다.
    현재 분량에 따라 버튼은 하나만 보인다: 목표의 92% 미만=늘리기(강조), 목표 초과=줄이기.
    source: 입력 원문(수행평가·메모·자기평가서 등) — 결과가 입력 밖 표현을 지어냈는지 로컬 판정용.
    supplement: 늘리기가 모자랄 때(늘리기 결과가 목표에 못 미침, 또는 입력이 얇아 늘릴 거리가 없음)
    같은 자리에 보이는 보충 질문 칸 3개의 재생성 설정(render_fact_supplement 참고). 이때 그 큰 버튼이
    이 영역의 주 버튼이 되고 늘리기 버튼은 보조 버튼이 된다.
    """
    text = st.session_state.get(state_key, "")
    if not text:
        return
    cur_chars = len(text)
    cur_bytes = neis_bytes(text)
    by_bytes = sidebar_uses_bytes()
    unit = UNIT_BYTES if by_bytes else UNIT_CHARS

    head = st.container()  # 제목(현재/목표 %)은 목표 입력값을 읽은 뒤 채운다
    c1, c2 = st.columns([2, 1], vertical_alignment="bottom")
    base = int(default_len or 0)
    # 항목 한도가 UI 기본 하한보다 작으면(자율동아리 30자 = 90B) 하한을 한도로 낮춘다
    # (예전에는 100자/300B로 강제되어 한도를 넘는 목표가 기본값이 됐다).
    bounds = adjust_input_bounds(base, cur_bytes if by_bytes else cur_chars, by_bytes)
    if by_bytes:
        target = _synced_number_input(
            c1, "최대 분량(상한) — 바이트", f"len_b_{widget_key}", bounds["default"],
            min_value=bounds["min_value"], max_value=bounds["max_value"],
            step=3 if bounds["min_value"] < 300 else 30,
        )
    else:
        target = _synced_number_input(
            c1, "최대 분량(상한) — 글자 수(공백 포함)", f"len_{widget_key}", bounds["default"],
            min_value=bounds["min_value"], max_value=bounds["max_value"],
            step=1 if bounds["min_value"] < 100 else 10,
        )
    cur = cur_bytes if by_bytes else cur_chars
    action = length_action(cur, int(target))
    render_sub(length_header(cur, int(target), unit), container=head)
    basis = "NEIS 바이트(한글 3B)" if by_bytes else "글자 수(공백 포함)"
    base_txt = (
        f"항목 제한 {base:,}자" + (f" = {base * 3:,}B" if by_bytes else "")
        if base
        else "현재 분량"
    )
    st.caption(
        f"기준: **분량 기준 = {basis}** · 기본 목표 = {base_txt}. "
        "기준을 바꾸려면 화면 맨 위 '분량 기준'에서 고르세요."
    )

    gate_ok = render_risk_gate([text], f"risk_ack_len_{widget_key}", mask_map, inherit=True)
    result_key = f"lenadj_res_{widget_key}"
    last = st.session_state.get(result_key)
    last = last if last and last.get("text") == text else None
    # 가드·복구는 보충 답도 근거로 본다(로컬 판정 — 전송 없음).
    guard_src = source if source is None else (source + "\n" + supp_grounds(widget_key)).strip()
    last_short = bool(last and last.get("short"))
    thin = bool(source is not None) and not source_rich_enough(text, source, int(target), unit)
    # 보충 질문: 늘리기가 모자라게 끝났거나, 입력이 얇아 늘릴 거리가 없을 때만(늘리기 버튼이 보일 때).
    show_supp = bool(supplement) and action == ACTION_EXPAND and (last_short or thin)
    clicked = False
    enrich_clicked = False
    if action == ACTION_OK:
        c2.caption("✅ 목표 분량에 맞아요")
    else:
        expand = action == ACTION_EXPAND
        # 늘리기면 '사실 그대로'(기본) 옆에 '✨ 풍부하게' 버튼을 나란히 둔다.
        b_main, b_rich = c2.columns(2) if expand else (c2, None)
        clicked = b_main.button(
            LENGTH_EXPAND_LABEL if expand else LENGTH_SHRINK_LABEL,
            key=f"adj_{widget_key}",
            # 보충 질문이 보이면 그 버튼이 주 버튼(한 화면에 눈에 띄는 버튼은 하나).
            type="primary" if expand and not show_supp else "secondary",
            width="stretch",
            disabled=not gate_ok,
        )
        if b_rich is not None:
            enrich_clicked = b_rich.button(
                LENGTH_ENRICH_LABEL,
                key=f"adj_rich_{widget_key}",
                help="입력한 활동의 목적·과정·탐구와 이어지는 점을 조금 더 풀어 써요. "
                "없던 사실·숫자는 넣지 않아요.",
                type="secondary",
                width="stretch",
                disabled=not gate_ok,
            )
    if enrich_clicked:
        clicked = True
    # 늘리기 상한: 입력 자료 분량 대비 배율(가드의 과도한 확장 검사와 같은 기준). 입력이 없으면 없음.
    cap = expand_cap(text, guard_src, unit) if action == ACTION_EXPAND and guard_src else None
    if clicked and api_key.strip() and cap is not None and cap <= cur:
        # 이미 입력이 뒷받침하는 만큼 썼다 — AI를 부르지 않고(호출 절약) 보충 질문으로 이끈다.
        st.session_state[result_key] = {
            "line": summary_line(
                int(target), {"unit": unit, "ok": False, "final": cur, "note": THIN_INPUT_NOTE}
            ),
            "ok": False,
            "text": text,
            "short": True,
            "final": cur,
            "before": cur,
            "unit": unit,
            "enrich": bool(enrich_clicked),
        }
        st.rerun()
    if clicked:
        if not api_key.strip():
            st.warning(f"⚠️ {AI_OFF_MESSAGE}")
        else:
            eff_target = min(int(target), cap) if cap is not None else int(target)
            with st.spinner("분량 맞추는 중…"):
                try:
                    res = adjust_to_target(
                        text,
                        eff_target,
                        unit,
                        _length_adjust_fn(api_key, mask_map, guide_mode, enrich=enrich_clicked),
                        # 가드·복구는 두 모드 모두 같다(약화 없음).
                        reject_fn=length_guard(text, guard_src),
                        repair_fn=length_repair(text, guard_src),
                    )
                    if eff_target < int(target) and length_action(res["final"], int(target)) == ACTION_EXPAND:
                        # 입력 분량 상한까지만 늘렸다 — 더 늘리려면 보충 질문에 답하도록 안내.
                        res = {
                            **res,
                            "ok": False,
                            "short": True,
                            "note": " / ".join(n for n in (res.get("note"), THIN_INPUT_NOTE) if n),
                        }
                    note_ai_ok()
                    if res["text"] != text:
                        push_undo(state_key, text)
                        st.session_state[state_key] = res["text"]
                        for k in clear_keys:
                            st.session_state.pop(k, None)
                    st.session_state[result_key] = {
                        "line": summary_line(int(target), res),
                        "ok": res["ok"],
                        "text": res["text"],
                        "short": bool(res.get("short")),
                        "final": res["final"],
                        "before": cur,
                        "unit": unit,
                        "enrich": bool(enrich_clicked),
                    }
                    record_history(f"분량 맞추기: {summary_line(int(target), res)}", "")
                    # 다시 그리면 아래 AI 티 점검·금지 표현 검사도 새 본문으로 다시 계산된다.
                    st.rerun()
                except Exception as e:
                    st.error(f"❌ 분량 조절 실패: {safe_error(e)}")
    render_action_status(api_key, gate_ok=gate_ok)

    if last:
        (st.success if last["ok"] else st.warning)(f"📏 {last['line']}")
        if last.get("enrich") and int(last.get("final") or 0) > int(last.get("before") or 0):
            st.caption(f"🔎 {EXPAND_REVIEW_TIP}.")
    if show_supp:
        # 늘리기 결과 안내 + 질문 칸 + 큰 버튼을 한 덩어리로.
        with st.container(border=True):
            if last_short:
                st.info("💡 " + short_input_tip(
                    int(last.get("final") or 0), last.get("unit") or unit,
                    last.get("before"), ask_below=True,
                ))
            else:
                st.info(
                    "💡 입력 자료가 적어 늘릴 내용이 많지 않아요. 아래 질문에 짧게 답해 주시면 "
                    "그 내용을 넣어 다시 만들어요(빈칸은 비워 두셔도 돼요)."
                )
            render_fact_supplement(
                state_key, text, api_key, widget_key, supplement, clear_keys=clear_keys
            )
    elif last_short:
        st.info("💡 " + short_input_tip(
            int(last.get("final") or 0), last.get("unit") or unit, last.get("before")
        ))

    st.caption(
        "결과 분량을 실제로 재어 최대 분량을 넘지 않게 맞춥니다. "
        "입력에 없던 내용이 섞인 결과는 쓰지 않습니다(↩️ 되돌리기 가능)."
    )


# ──────────────────────────────────────────────
# 분량 초과 학생 일괄 맞추기 (일괄 후처리)
# ──────────────────────────────────────────────
def over_limit_entries(
    entries: list[dict], source, limit: int, use_bytes: bool
) -> list[dict]:
    """현재 분량 기준(글자/바이트)으로 제한을 넘는 항목만 고른다. 제한 없음이면 빈 목록."""
    if not limit:
        return []
    eff_limit = limit * 3 if use_bytes else limit
    over = []
    for b in entries:
        text = source(b)
        if not text:
            continue
        count = neis_bytes(text) if use_bytes else len(text)
        if count > eff_limit:
            over.append(b)
    return over


def bulk_fit_target(limit: int, use_bytes: bool, char_target: int | None = None) -> int:
    """일괄 맞추기 목표(상한). 글자 목표가 제한보다 크면 제한을 넘지 않게 제한을 쓴다."""
    chars = int(char_target) if char_target else int(limit)
    if limit:
        chars = min(chars, int(limit))
    return chars * 3 if use_bytes else chars


def restore_bulk_fit(state_key: str, field: str, prev_key: str) -> None:
    """일괄 맞추기 되돌리기 on_click: 맞추기 직전 본문으로 되돌린다."""
    prev = st.session_state.pop(prev_key, None) or {}
    for b in st.session_state.get(state_key) or []:
        if b.get("name") in prev:
            old = prev[b["name"]]
            if old is None:
                b.pop(field, None)
            else:
                b[field] = old
            b.pop("length_note", None)
    record_history("되돌리기: 분량 일괄 맞추기", "")


def render_bulk_length_fit(
    entries: list[dict],
    source,
    field: str,
    api_key: str,
    limit: int,
    use_bytes: bool,
    widget_key: str,
    char_target: int | None = None,
    container=None,
    send_ok: bool = True,
    send_map: list[tuple[str, str]] | None = None,
) -> None:
    """분량 초과 학생의 본문을 병렬로 목표 분량(상한)에 맞춘다 (결과는 field 키에 저장).

    목표 = bulk_fit_target(항목 제한, 분량 기준, 글자 목표). 단일 분량 조절과 같은
    core.length.adjust_to_target으로 결과를 실제로 재어 확인·재시도·로컬 다듬기를 한다.
    send_ok는 호출 측 공통 개인정보 게이트 결과, send_map은 그 게이트가 점검한 마스킹 맵
    (주어지면 그대로 써서 점검한 텍스트와 실제 전송 텍스트를 일치시킨다).
    entries는 st.session_state[widget_key]에 저장된 목록이어야 되돌리기가 동작한다.
    """
    box = container if container is not None else st
    over = over_limit_entries(entries, source, limit, use_bytes)
    unit = UNIT_BYTES if use_bytes else UNIT_CHARS
    target = bulk_fit_target(limit, use_bytes, char_target) if limit else 0
    res_key = f"lenfit_res_{widget_key}"
    prev_key = f"lenfit_prev_{widget_key}"
    clicked = box.button(
        f"📏 분량 초과 학생 일괄 맞추기 ({len(over)}명)",
        key=f"lenfit_{widget_key}",
        width="stretch",
        disabled=not (over and send_ok),
    )
    if not limit:
        box.caption("생기부 항목이 '제한 없음'이라 맞출 기준이 없습니다.")
    elif not over:
        box.caption(f"✅ 목표 {target:,}{unit_label(unit)} 초과 학생 없음")
    else:
        render_action_status(api_key, gate_ok=send_ok, container=box)
    last = st.session_state.get(res_key)
    if last:
        msg = f"📏 목표 {last['target']:,}{unit_label(last['unit'])}: {last['done']}/{last['total']}명 맞춤"
        if last["not_ok"]:
            box.warning(msg + " · ⚠️ 목표 미달/확인 필요: " + ", ".join(last["not_ok"]))
        else:
            box.success(msg + " ✓")
    if st.session_state.get(prev_key):
        box.button(
            "↩️ 일괄 맞추기 되돌리기",
            key=f"lenfit_undo_{widget_key}",
            on_click=restore_bulk_fit,
            args=(widget_key, field, prev_key),
            width="stretch",
        )
    if not clicked:
        return
    if not api_key.strip():
        st.warning(f"⚠️ {AI_OFF_MESSAGE}")
        return

    if send_map is not None:
        fit_map = send_map
    else:
        fit_map, fit_auto = masked_ctx([source(b) for b in over])
        render_auto_mask_note(fit_auto)
    fit_fn = _length_adjust_fn(api_key, fit_map)

    def _fit_job(idx: int) -> tuple[dict | None, str]:
        try:
            return adjust_to_target(source(over[idx]), target, unit, fit_fn), ""
        except Exception as e:
            return None, safe_error(e)

    outs = run_parallel(len(over), _fit_job, "분량 맞추는 중…")
    prev: dict = {}
    done = 0
    not_ok: list[str] = []
    for b, (res, err) in zip(over, outs):
        b["length_error"] = err
        if err:
            note_ai_error(err)
        if res is None:
            not_ok.append(b.get("name", "?"))
            continue
        prev[b.get("name")] = b.get(field)
        b[field] = res["text"]
        b["length_note"] = summary_line(target, res)
        done += 1
        if not res["ok"]:
            not_ok.append(b.get("name", "?"))
    if prev:
        st.session_state[prev_key] = prev
    st.session_state[res_key] = {
        "target": target,
        "unit": unit,
        "done": done,
        "total": len(over),
        "not_ok": not_ok,
    }
    record_history(f"분량 초과 일괄 맞추기 {done}/{len(over)}명 (목표 {target:,}{unit_label(unit)})", "")
    st.rerun()


# ──────────────────────────────────────────────
# 하이라이트 렌더링 / 분량 표시
# ──────────────────────────────────────────────
def render_highlight_box(
    text: str, words: list[str], severities: dict[str, str] | None = None
) -> None:
    html_doc = memo(
        "highlight",
        (text, list(words), dict(severities or {})),
        lambda: highlight_text(text, words, severities),
    )
    st.markdown(f'<div class="lp-doc">{html_doc}</div>', unsafe_allow_html=True)


def render_length_metrics(text: str, limit: int) -> None:
    """글자 수·NEIS 바이트 지표와 제한 초과 여부를 표시한다.

    초과 판정은 화면 맨 위에서 선택한 분량 기준(len_unit)을 따른다.
    바이트 기준일 때 유효 제한은 글자 수 제한 × 3이다.
    """
    char_with_space = len(text)
    char_no_space = len(re.sub(r"\s", "", text))
    nbytes = neis_bytes(text)
    by_bytes = sidebar_uses_bytes()
    if by_bytes:
        label, value, eff_limit, unit = "NEIS 바이트 (한글 3B)", nbytes, limit * 3, "byte"
        others = f"글자 수 {char_with_space:,}자(공백 포함) · {char_no_space:,}자(공백 제외)"
    else:
        label, value, eff_limit, unit = "글자 수 (공백 포함)", char_with_space, limit, "자"
        others = f"공백 제외 {char_no_space:,}자 · NEIS {nbytes:,} byte"

    # 고른 분량 기준만 지표+진행 막대로, 나머지는 한 줄 캡션으로.
    shown = f"{value:,}{unit}" + (f" / {eff_limit:,}{unit}" if limit > 0 else "")
    st.metric(label, shown)
    if limit > 0 and eff_limit:
        st.progress(min(value / eff_limit, 1.0))
    st.caption(others)

    if limit > 0:
        if value > eff_limit:
            st.error(
                f"🚨 NEIS 제한 초과: {value:,}{unit} / {eff_limit:,}{unit} "
                f"(**{value - eff_limit:,}{unit} 초과**)"
            )
        else:
            st.success(f"✅ NEIS 제한 이내: {value:,}{unit} / {eff_limit:,}{unit}")


def show_review_output(text: str, findings: list[dict], csv_name: str = "생기부_심사결과.csv") -> None:
    """하이라이트 + 위반 사유·대체 표현 표 + CSV 다운로드 (건수 요약은 위 결과 요약 줄에 있다)."""
    if not findings:
        st.caption("표시할 기재 금지 표현이 없습니다.")
        return

    render_highlight_box(
        text,
        [f["word"] for f in findings],
        {f["word"]: f.get("severity", "위반") for f in findings},
    )

    render_sub("위반 사유 및 대체 표현 추천")
    df = findings_to_df(findings)
    st.dataframe(df, width="stretch", hide_index=True)

    render_export_notice()
    st.download_button(
        "📥 심사 결과 CSV 다운로드",
        data=safe_csv_bytes(df),
        file_name=csv_name,
        mime="text/csv",
    )


def render_review_summary(
    text: str, findings: list[dict], proof_states: list, limit: int
) -> None:
    """단일 검토 결과 맨 위 요약 줄: 위반 · 확인 필요 · 분량 · 오탈자 상태 (상세는 아래)."""
    n_violation = sum(1 for f in findings if f.get("severity", "위반") == "위반")
    n_check = len(findings) - n_violation
    by_bytes = sidebar_uses_bytes()
    value = neis_bytes(text) if by_bytes else len(text)
    unit = "B" if by_bytes else "자"
    eff_limit = (limit * 3 if by_bytes else limit) if limit else 0
    length_txt = f"{value:,}/{eff_limit:,}{unit}" if eff_limit else f"{value:,}{unit}"
    if all(p is None for p in proof_states):
        proof_txt = "검사 전"
    else:
        n_typo = sum(len(p or []) for p in proof_states)
        proof_txt = f"{n_typo}건" if n_typo else "없음"

    # 배너 말은 아래 지표 이름(위반 · 확인 필요)과 같게
    if n_violation:
        render_verdict_banner(
            "ban",
            f"🔴 위반 {n_violation}건 — 꼭 고쳐야 해요",
            f"확인 필요 {n_check}건도 함께 봐 주세요" if n_check else "",
        )
    elif n_check:
        render_verdict_banner("chk", f"🟡 확인 필요 {n_check}건 — 직접 확인해 주세요")
    else:
        # '보장 아님' 안내는 바로 아래 st.success(NO_FINDINGS_MESSAGE)가 한다 — 배너에선 반복하지 않는다
        render_verdict_banner("ok", "🟢 찾은 항목 없음")
    with st.container(key="lp_review_summary"):
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("위반", f"{n_violation}건")
        c2.metric("확인 필요", f"{n_check}건")
        c3.metric("분량 (" + ("NEIS 바이트" if by_bytes else "글자 수") + ")", length_txt)
        c4.metric("오탈자", proof_txt)
    if eff_limit and value > eff_limit:
        st.error(f"🚨 NEIS 제한 초과: **{value - eff_limit:,}{unit} 초과** — 분량을 줄여 주세요.")
    if not findings:
        st.success(NO_FINDINGS_MESSAGE)


def group_findings_by_subject(findings: list[dict]) -> dict[str, list[dict]]:
    """findings를 subject(과목명) 기준으로 묶는다. subject가 없으면 ""로 묶인다."""
    grouped: dict[str, list[dict]] = {}
    for f in findings:
        grouped.setdefault(f.get("subject", ""), []).append(f)
    return grouped


def render_subject_sections(
    segments: list[tuple[str, str]],
    findings: list[dict],
    api_key: str,
    mask_map: list[tuple[str, str]],
    neis_limit: int,
    key_prefix: str,
    csv_name: str = "생기부_심사결과.csv",
    report_rows: list[dict] | None = None,
) -> None:
    """과목별 세그먼트마다 검출 결과·문체 점검·오탈자 검사를 expander로 묶어 표시한다.

    report_rows(통합 오류 리포트)가 주어지면 과목마다 해당 과목 행만 같은 형식으로 보여 준다.
    줄 번호는 과목 본문이 아니라 원문 전체 기준이다.
    """
    grouped = group_findings_by_subject(findings)
    n_violation = sum(1 for f in findings if f.get("severity", "위반") == "위반")
    st.caption(
        f"과목 {len(segments)}개 — 검출 {len(findings)}건(위반 {n_violation} · 주의 "
        f"{len(findings) - n_violation}). 과목마다 표시된 곳·분량·오탈자를 따로 봅니다."
    )

    for idx, (subject, content) in enumerate(segments):
        group = grouped.get(subject, [])
        with st.expander(f"📘 {subject or '과목 미상'} — {len(group)}건", expanded=True):
            render_length_metrics(content, neis_limit)
            if group:
                render_highlight_box(
                    content,
                    [f["word"] for f in group],
                    {f["word"]: f.get("severity", "위반") for f in group},
                )
                st.dataframe(
                    findings_to_df(group), width="stretch", hide_index=True
                )
            else:
                st.caption("이 과목에서 찾은 기재 금지 표현이 없습니다.")

            # 펼침 안에서는 펼침을 겹칠 수 없어 글머리표 한 묶음으로 보인다.
            sub_warn = style_check_cached(content)
            if sub_warn:
                st.markdown(
                    f"**📝 문체·표현 권장 사항 {len(sub_warn)}건**"
                    + "".join(f"\n- {defang_md(w)}" for w in sub_warn)
                )

            if report_rows is not None:
                sub_rows = [r for r in report_rows if r["subject"] == subject]
                if sub_rows:
                    st.caption(
                        f"📋 이 과목 오류 리포트 {len(sub_rows)}건 (줄 번호는 원문 전체 기준)"
                    )
                    st.dataframe(
                        pd.DataFrame(
                            report_table_rows(sub_rows), columns=list(REPORT_COLUMNS)
                        ),
                        width="stretch",
                        hide_index=True,
                    )

            # 세션 키를 과목별로 분리해 과목마다 독립적으로 오탈자 검사를 돌린다.
            render_proofread_block(content, api_key, mask_map, f"{key_prefix}__{idx}")

    if findings:
        render_export_notice()
        st.download_button(
            "📥 심사 결과 CSV 다운로드 (전체 과목)",
            data=safe_csv_bytes(findings_to_df(findings)),
            file_name=csv_name,
            mime="text/csv",
        )


# ──────────────────────────────────────────────
# 마스킹 자동 제안 (개인정보로 보이는 표현 탐지)
# ──────────────────────────────────────────────
def _apply_mask_suggestions(suggestions: list[str]) -> None:
    # on_click 콜백은 위젯 생성 전에 실행되므로 위젯 key 수정이 허용된다.
    cur = st.session_state.get("mask_words_raw", "")
    new = ", ".join(suggestions)
    st.session_state["mask_words_raw"] = f"{cur}, {new}" if cur.strip() else new


def render_mask_suggestions(texts: list[str], mask_words_raw: str, key: str) -> None:
    """텍스트에서 개인정보로 보이는 표현을 탐지해 마스킹 목록 추가를 제안한다."""
    suggestions = memo(
        "mask_suggest",
        (list(texts), mask_words_raw or ""),
        lambda: suggest_mask_candidates(texts, parse_custom_words(mask_words_raw)),
    )
    if not suggestions:
        return
    st.info("🕵️ 개인정보로 보이는 표현 발견: " + ", ".join(suggestions))
    st.button(
        "🔒 마스킹 목록에 추가",
        help="사이드바 '개인정보 마스킹 단어' 목록에 더합니다(마스킹은 사이드바 한 곳에서 관리).",
        key=f"masksug_{key}",
        on_click=_apply_mask_suggestions,
        args=(suggestions,),
    )


# ──────────────────────────────────────────────
# 오탈(오탐) 무시 목록 — 선택한 검출어를 이후 결과에서 제외
# ──────────────────────────────────────────────
def render_ignore_control(findings: list[dict], key: str) -> list[dict]:
    """검출어 중 오탐으로 표시할 항목을 고르는 UI. 필터링된 findings를 반환한다."""
    options = sorted({f.get("word", "") for f in findings if f.get("word")})
    ignored = st.session_state["ignored_words"]
    default = [w for w in options if w in ignored]
    selected = st.multiselect(
        "🚫 잘못 잡힌 표현 고르기 (고른 표현은 이후 결과에서 제외됨)",
        options=options,
        default=default,
        key=key,
    )
    if set(selected) != set(default):
        # 이 검출어들에 한해 선택 목록으로 교체 (다른 무시어는 유지)
        st.session_state["ignored_words"] = list(
            (set(ignored) - set(options)) | set(selected)
        )
    return filter_ignored(findings, st.session_state["ignored_words"])


# ──────────────────────────────────────────────
# 사용 안내 (인앱 사용 설명서)
# ──────────────────────────────────────────────
# 사용 안내 맨 위 3분 체크리스트 (제목, 줄들)
GUIDE_CHECKLISTS = (
    ("🔍 검토", ("📋 글 넣기", "🔍 금지 표현 찾기 누르기", "✏️ 표시된 곳 고치기", "📥 내려받기")),
    ("✍️ 초안", ("🗂️ 작성 영역 고르기", "📝 내용 넣기", "✍️ 초안 만들기", "✅ 점검·내보내기")),
    ("🔒 꼭 지킬 것", ("🔒 이름은 자동으로 가려요 (그림 속 글자는 안 가려져요)", "⚠️ AI 결과는 꼭 직접 확인", "📘 기재요령 기준이에요")),
)


def guide_checklists() -> tuple:
    """GUIDE_CHECKLISTS — 자동 가리기가 꺼져 있으면 '가려요' 줄을 꺼짐 경고로 바꾼다(사실대로)."""
    if st.session_state.get("auto_mask", True):
        return GUIDE_CHECKLISTS
    out = []
    for title, items in GUIDE_CHECKLISTS:
        out.append((title, tuple(
            AUTO_MASK_OFF_TRUST if t.startswith("🔒 이름은 자동으로 가려요") else t for t in items
        )))
    return tuple(out)


def render_guide() -> None:
    """앱 전체 사용법을 단계별로 안내하는 도움말 화면."""
    st.subheader("📖 사용 안내")
    st.caption(
        "이 도구는 ① 생기부 **기재 금지 표현 검토**와 ② 세특·창체·행특 **초안 쓰기**, "
        "두 가지 작업을 도와줍니다. 위쪽 모드 선택에서 원하는 작업을 고른 뒤 아래 흐름을 따라가세요."
    )

    # ── 3분 체크리스트: 검토 · 초안 · 꼭 지킬 것 ──
    for _col, (_title, _items) in zip(st.columns(3), guide_checklists()):
        with _col:
            with st.container(border=True):
                render_checklist(_title, list(_items))
    with st.expander("🔒 개인정보는 이렇게 다뤄요", expanded=True):
        if not st.session_state.get("auto_mask", True):
            st.warning(AUTO_MASK_OFF_TRUST)
        st.markdown(
            "- 보내기 전에 **이름·학번·전화번호 등을 자동으로 가리고**(《비공개n》), 결과에서 되돌립니다"
            "(사이드바 '자동 마스킹'이 켜져 있을 때).\n"
            "- **그림(캡처·사진) 속 글자는 가려지지 않아요.** 올리기 전에 이름·학교를 검게 가려 주세요.\n"
            "- 그래도 글은 **Google Gemini(외부 서버)로 전송**됩니다. 사이드바 경고를 꼭 읽어 주세요.\n"
            "- 결과는 이 창에만 잠시 보관됩니다. 공용 PC라면 사이드바 **🗑️ 작업 내용 모두 지우기**를 눌러 주세요."
        )
    with st.expander("자세한 사용법", expanded=False):
        # ── (a) 전체 워크플로 ──
        render_sub("① 전체 흐름")
        col_r, col_w = st.columns(2)
        with col_r:
            with st.container(border=True):
                st.markdown("### 🔍 검토 흐름")
                st.markdown(
                    "1️⃣ 설정 — 사이드바: 가릴 단어 / 화면 맨 위: 생기부 항목 · 분량 기준 · 희망 진로\n\n"
                    f"2️⃣ 입력 — **{FILE_INPUT_METHOD}**(txt · hwp · hwpx · docx · pdf 여러 개, "
                    f"또는 반 전체 명렬표 xlsx · csv 1개) · **{PASTE_INPUT_METHOD}** · **{IMAGE_INPUT_METHOD}**\n\n"
                    f"3️⃣ **{RUN_REVIEW_LABEL}**\n\n"
                    "4️⃣ 결과 확인 — 맨 위 요약(위반·확인 필요·분량·오탈자) → 오류 리포트 → 표시된 곳 → "
                    f"**{REWRITE_LABEL}** → 추가 점검(문체·품질·오탈자)\n\n"
                    "5️⃣ 다운로드 — 심사결과 CSV · 종합 엑셀 · 나이스 입력용 엑셀 · 개인별 리포트 ZIP"
                )
        with col_w:
            with st.container(border=True):
                st.markdown("### ✍️ 초안 흐름")
                st.markdown(
                    "1️⃣ 작성 영역 · 분량 기준 선택 → 과목명 · 희망 진로 · 수행평가 활동 내용 입력\n\n"
                    "2️⃣ 자기평가서 — 파일 여러 개, 엑셀 양식 1개, 또는 **캡처·사진 이미지**(1명분) (없어도 진행 가능)\n\n"
                    f"3️⃣ (선택) **{DRAFT_SETTINGS_LABEL}** — 목표 분량 · 2버전 비교 · 예시 세특 · 작년 세특\n\n"
                    "4️⃣ **✍️ 초안 생성** → 맨 위 점검 결과 한 줄 확인 → **📋 NEIS용 복사/다운로드**\n\n"
                    f"5️⃣ 필요할 때만 **{MORE_FIX_LABEL}** — 피드백 반영 재생성 · 품질 진단 · 오탈자 검사 · "
                    "검출 문장 **💡 대안 받기**\n\n"
                    f"다음 학생은 화면 위 **{NEW_STUDENT_LABEL}**"
                )

        # ── (b) 파일 형식 안내 ──
        render_sub("② 파일 형식")
        st.markdown(
            "| 형식 | 어디에 쓰나요 | 비고 |\n"
            "| --- | --- | --- |\n"
            "| **txt** | 생기부·자기평가서·예시 세특 | 순수 텍스트 |\n"
            "| **hwp / hwpx** | 생기부·자기평가서·예시 세특 | 한글 문서 |\n"
            "| **docx** | 생기부·자기평가서·예시 세특 | Word 문서 |\n"
            f"| **pdf** | 생기부·자기평가서 | 텍스트형은 바로 읽음 · 스캔본은 **'{IMAGE_INPUT_METHOD}'** |\n"
            "| **png / jpg / webp** | 생기부·자기평가서·수행평가 자료 | "
            f"**'{IMAGE_INPUT_METHOD}'**로 올림 · 캡처는 그림 넣는 상자에 **Ctrl+V** · 이름 등은 미리 검게 가림 |\n"
            "| **json** | 작업 파일 | 이 앱에서 내려받은 파일만 불러오기 가능 |\n"
            "| **xlsx / csv** | 반 전체 명렬표 · 엑셀 자기평가서 | **단독으로 1개만** 업로드 · 1열은 이름, 나머지 열은 내용 |"
        )
        st.caption(
            "여러 파일을 올리면 반 전체 일괄 처리가 됩니다. "
            "명렬표·엑셀 자기평가서는 다른 파일과 섞지 말고 한 개만 단독으로 올려주세요."
        )

        # ── (c) 사이드바 기능 표 ──
        render_sub("③ 사이드바 기능")
        st.markdown(
            "| 기능 | 설명 | 언제 쓰나요 |\n"
            "| --- | --- | --- |\n"
            "| **가릴 단어 · 자동 마스킹** | 자동 탐지한 이름·학번 등과 등록 단어를 전송 직전 《비공개n》으로 바꾸고 결과에서 되돌림 | 학생 개인정보 보호 |\n"
            "| **마스킹 자동 제안** | 개인정보로 보이는 표현을 찾아 목록 추가 제안 | 등록 누락 방지 |\n"
            "| **희망 진로/학과** | 대체 표현 추천·진로 연계 서술에 활용 | 검토·초안 모두 |\n"
            "| **🏫 학교 프리셋** | 학교 이름·별칭(항상 가림·학교명 검출) · 학교 금칙어 · 기본 항목·분량 | 매번 같은 설정 반복 입력 대신 |\n"
            "| **💾 작업 파일 저장·불러오기** | 입력·초안·관찰 메모·설정·프리셋을 JSON 1개로 내려받고 다시 올려 이어 쓰기 | 다음 날 이어서 작업 |\n"
            "| **⚙️ 고급 설정** | AI 모델 · 문장 다듬기 · 사용자 정의 금칙어 · 심사 기준 | 필요할 때만 |\n"
            "| **작업 이력** | 이번 세션 결과를 시각과 함께 기록 · TXT 다운로드 | 이전 결과 되찾기 |\n"
            "| **잘못 잡힌 표현(제외됨)** | 잘못 잡혔다고 고른 표현을 이후 결과에서 제외 | 반복되는 오탐 정리 |\n"
            "| **🗑️ 작업 내용 모두 지우기** | 이 브라우저 세션에 남은 입력·결과를 한 번에 삭제 | 공용 PC 사용 후 |"
        )
        st.caption(
            "📏 **생기부 항목 · 분량 기준**은 모드별 설정이라 사이드바가 아니라 각 화면 맨 위에 있습니다 "
            "(검토: 생기부 항목 + 분량 기준 / 초안: 작성 영역 + 분량 기준)."
        )

    # ── (d) 자주 묻는 질문 ──
    render_sub("④ 자주 묻는 질문")
    with st.expander("결과가 사라졌어요"):
        st.markdown(
            "결과는 **지금 사용 중인 브라우저 세션에만** 남고 서버에는 저장되지 않습니다. "
            "새로고침·재실행 시 화면 결과는 초기화될 수 있으니, 필요한 결과는 그때그때 "
            "TXT·CSV·엑셀로 내려받아 두세요(**🕘 작업 이력**에서도 이전 결과 TXT를 다시 받을 수 있습니다). "
            "다른 사람에게 컴퓨터를 넘길 때는 사이드바 **🗑️ 작업 내용 모두 지우기**를 눌러 주세요."
        )
    with st.expander("학생 이름이 외부로 전송되나요? (마스킹)"):
        st.markdown(
            "입력 텍스트는 Google Gemini API(외부 서버)로 전송됩니다. 다만 전송 직전에 "
            "**자동 탐지한 이름·학번·전화번호 등**과 사이드바 **가릴 단어**에 등록한 단어가 "
            "《비공개n》 토큰으로 바뀌고, 돌아온 결과에서 원래 단어로 되돌아옵니다.\n\n"
            "- **철자가 같은 표현만** 가려집니다. 애칭·별칭(예: '길동이')은 따로 등록해 주세요.\n"
            "- 실행 전 **📤 실제로 전송되는 텍스트** 미리보기에서 무엇이 나가는지 확인할 수 있습니다."
        )
    with st.expander(f"'{IMAGE_INPUT_METHOD}'는 안전한가요?"):
        st.markdown(
            "- 화면 캡처(**Win+Shift+S**, 키보드 윈도우 키 + Shift + S)는 저장하지 않고 "
            "**그림 넣는 상자 안을 클릭 → Ctrl+V**로 바로 넣을 수 있습니다. 넣으면 글자를 자동으로 읽습니다.\n"
            "- 그림은 **넣는 즉시 가려지지 않은 그대로** 전송됩니다.\n"
            "- 올리기 전에 이름·학번·학교명·사진·서명을 **검은 사각형으로 완전히 가려** 주세요"
            "(흐림·모자이크는 읽힐 수 있음).\n"
            "- 읽은 글로 검토할 때는 이름 등을 가려서 보내지만, "
            "'그림과 읽은 글 비교하기'를 누르면 그림이 한 번 더 전송됩니다."
        )
    with st.expander("작업 파일은 어떻게 쓰고, 안전한가요?"):
        st.markdown(
            "사이드바 **💾 작업 파일 저장·불러오기**에서 지금 작업을 .json 파일로 내려받고, "
            "나중에 그 파일을 올린 뒤 **📂 이 파일로 복원**을 누르면 이어서 작업할 수 있습니다.\n\n"
            "- 파일에는 학생 이름·자기평가·관찰 메모·초안이 **가리지 않은 채** 들어갑니다 "
            "(API 키·접근 암호는 없음). 서버에는 저장되지 않고 이 PC로만 내려받습니다.\n"
            "- 다른 사람과 공유하지 말고, **작업이 끝나면 학생 자료 파일(작업 파일·내려받은 결과)을 "
            "꼭 삭제**해 주세요."
        )
    with st.expander("작년 세특과 문장 대안은 무엇인가요?"):
        st.markdown(
            "- **📚 작년 세특(학년 연속성)**: 초안 화면에서 작년 세특을 붙여 넣으면(일괄은 '작년 세특 열') "
            "같은 표현 반복을 피하고 올해 자료에 근거한 성장만 드러나게 씁니다. 작년 내용을 올해 사실로 "
            "옮기지 않으며, 생성 뒤 작년과 거의 같은 문장을 따로 알려 줍니다.\n"
            "- **💡 문장 대안 제안**: 금지 표현이 검출된 문장마다 **대안 받기**를 누르면 AI가 대안 1~2개를 "
            "제안합니다(누를 때마다 호출 1회, 전송 전 마스킹). 기본 검사를 통과한 대안만 보여 주며, "
            "사실 여부는 교사가 확인합니다."
        )
    with st.expander("분량 맞추기는 어떻게 동작하나요?"):
        st.markdown(
            f"**{LENGTH_FIT_LABEL}**는 고른 분량 기준(글자 수 또는 NEIS 바이트)으로 결과를 실제로 재어, "
            "**상한 이내가 될 때까지 재시도**합니다. 그래도 못 맞추면 **'확인 필요'로 알려** 드리니 "
            "직접 줄여 주세요. 사실을 새로 덧붙이지 않으며, ↩️ 되돌리기로 이전 본문을 되찾을 수 있습니다."
        )
    with st.expander("일괄 검토에서 실패한 학생이 있어요"):
        st.markdown(
            "일시적 오류(예: 호출 한도)는 자동으로 재시도됩니다. "
            "한 학생이 최종 실패해도 나머지 학생 처리는 그대로 진행되며(개별 실패 격리), "
            "실패한 학생 이름은 결과 상단에 따로 표시됩니다. 해당 학생만 다시 실행하면 됩니다."
        )
    with st.expander("명렬표/자기평가서 엑셀은 어떤 모양이어야 하나요?"):
        st.markdown(
            "**1열은 이름**, 나머지 열은 내용(생기부 문장 또는 자기평가 문항)입니다. 열 이름은 자유입니다. "
            "이 파일 **1개만** 단독으로 올리면 표 안 학생 전체가 일괄 처리됩니다. "
            "초안 모드의 **📄 자기평가서 엑셀 양식 다운로드** 버튼에서 표준 양식을 받을 수 있습니다."
        )
    with st.expander("분량 기준의 '글자 수'와 '바이트'는 뭐가 다른가요?"):
        st.markdown(
            "**글자 수(공백 포함)** 는 문자 개수 기준이고, "
            "**NEIS 바이트** 는 나이스 저장 기준으로 한글 1자를 3바이트로 계산합니다. "
            "바이트 기준을 고르면 항목별 글자 수 제한을 ×3으로 환산해 초과 여부를 판정합니다."
        )
    with st.expander("2버전 비교는 비용이 더 드나요?"):
        st.markdown(
            "**⚖️ 2버전 생성 후 비교**를 켜면 초안을 두 번 생성하므로 API 호출이 **2배**가 됩니다. "
            "서로 다른 두 버전을 나란히 보고 마음에 드는 쪽을 고르고 싶을 때 사용하세요."
        )
    with st.expander("'찾은 항목 없음'이면 안심해도 되나요?"):
        st.markdown(
            "아니요. 규칙·AI 점검에서 찾지 못했다는 뜻일 뿐 위반이 없다는 보장은 아닙니다. "
            "대회·방과후·교외 활동 여부처럼 문장만으로 알 수 없는 사실은 교사가 확인해 주세요. "
            "오류 리포트의 'AI 판단' 행은 AI가 문맥으로 추정한 결과이고, 근거 쪽수는 기재요령에서 "
            "해당 기준이 있는 곳을 알려 줄 뿐입니다."
        )

    # ── (e) 안전 고지 ──
    st.warning(
        "⚠️ 본 도구의 결과는 **참고용 초안/심사**입니다. 최종 기재 내용은 반드시 "
        "당해 연도 교육부 「학교생활기록부 기재요령」 원문을 확인한 뒤 **교사가 직접 작성·확정**하시기 바랍니다."
    )


# ──────────────────────────────────────────────
# 접근 암호 게이트 (배포용)
# ──────────────────────────────────────────────
_BRAND_STATE = {"done": False}


def render_brand_header_once(subtitle: str = "") -> None:
    """상단 헤더(h1)를 한 실행에 한 번만 그린다(게이트·본문 중복 방지)."""
    if _BRAND_STATE["done"]:
        return
    _BRAND_STATE["done"] = True
    render_brand_header(subtitle)


PASSWORD_INPUT_KEY = "app_password_input"
AUTH_STATE_KEY = "_auth_limiter"
AUTH_MSG_KEY = "_auth_msg"
AUTH_LIMITER = LoginLimiter(max_fails=8, lockout_s=300.0, base_delay=0.5, max_delay=10.0)


def _login_tiers() -> dict[str, float]:
    """로그인 지연 단계 설정(LP_GLOBAL_FAIL_STEP·LP_GLOBAL_SUSTAIN_WINDOW·LP_GLOBAL_DELAY_MAX·
    LP_AUTH_DELAY_CAP). 환경변수 > secrets > 기본값(60회·900초·20초·30초), 범위로 자른다
    (core.appkit.LOGIN_TIER_SPECS). secrets를 읽지 못해도 기본값으로 동작한다."""
    try:
        secrets = st.secrets
    except Exception:
        secrets = None
    return login_tier_settings(secrets=secrets)


@st.cache_resource(show_spinner=False)
def _global_auth_failures() -> GlobalFailureCounter:
    """프로세스 전체 암호 실패 시각 카운터(개인정보 없음). 급증하면 모든 시도를 늦춘다.

    지속 단계 기준·창·상한은 _login_tiers() 설정을 따른다(프로세스당 1번 읽음).
    """
    from core.appkit import login_flood_settings

    tiers = _login_tiers()
    try:
        _sec = st.secrets
    except Exception:
        _sec = None
    flood = login_flood_settings(secrets=_sec)
    return GlobalFailureCounter(
        window_s=60.0,
        threshold=20,
        step=0.5,
        max_penalty=5.0,
        sustain_window_s=tiers["LP_GLOBAL_SUSTAIN_WINDOW"],
        sustain_threshold=int(tiers["LP_GLOBAL_FAIL_STEP"]),
        max_total_penalty=tiers["LP_GLOBAL_DELAY_MAX"],
        hourly_cap=int(flood["LP_GLOBAL_HOURLY_CAP"]),
        flood_delay=flood["LP_GLOBAL_FLOOD_DELAY"],
    )


def auth_required() -> bool:
    """배포(클라우드) 또는 LP_REQUIRE_AUTH=1이면 암호 미설정 시 차단(fail-closed)."""
    return _running_on_cloud() or os.environ.get("LP_REQUIRE_AUTH", "").strip() == "1"


def _read_app_password() -> tuple[str, bool]:
    """(암호, 읽기 오류 여부). secrets 접근이 실패해도 예외를 올리지 않는다."""
    try:
        return str(st.secrets.get("APP_PASSWORD", "") or ""), False
    except Exception:
        return "", True


def _on_password_submit() -> None:
    """암호 입력 on_change 콜백: 지연·잠금 확인 → 상수 시간 비교 → 입력값 즉시 비움.

    콜백에서 처리하므로 같은 값으로 rerun돼도 실패가 반복 집계되지 않고, 입력란의 암호는
    세션 상태에 남지 않는다.
    """
    pw = str(st.session_state.get(PASSWORD_INPUT_KEY) or "")
    st.session_state[PASSWORD_INPUT_KEY] = ""
    if not pw:
        return
    correct, _ = _read_app_password()
    state = st.session_state.setdefault(AUTH_STATE_KEY, {})
    glob = _global_auth_failures()
    # 상수 시간 비교(bytes — 한글 암호도 안전) → 실패일 때만 세션 지연(지수) + 전체 지연(급증·지속 단계,
    # 시간당 상한 초과 시 균일 최대 지연). 맞는 암호는 지연 없이 통과(전체 실패가 교사를 막지 않게).
    # 전체 카운터는 늦추기만 하고 잠그지 않는다(세션 잠금은 그 세션에만).
    outcome, _delay = attempt_login(
        pw, correct, state, AUTH_LIMITER, glob, cap=_login_tiers()["LP_AUTH_DELAY_CAP"]
    )
    if outcome == "ok":
        st.session_state["auth_ok"] = True
        st.session_state.pop(AUTH_MSG_KEY, None)
    elif outcome == "fail":
        msg = "❌ 암호가 올바르지 않습니다."
        if glob.level() > 0 or glob.flooded():
            msg += " (전체 실패가 많아 확인이 평소보다 느립니다.)"
        st.session_state[AUTH_MSG_KEY] = msg


def check_password() -> bool:
    """secrets.toml의 APP_PASSWORD를 아는 사용자만 통과시킨다.

    - 로컬 개발(클라우드 아님, LP_REQUIRE_AUTH≠1)에서 암호가 없으면 게이트 없이 통과한다.
    - 클라우드 또는 LP_REQUIRE_AUTH=1에서 암호가 비었거나 secrets를 읽지 못하면 차단한다.
    - 실패가 쌓이면 지수 지연(최대 10초) 후 8회째에 5분 잠금, 전체 실패 급증 시 모두 지연.
    """
    correct, _err = _read_app_password()
    register_secret(correct)
    if not correct:
        if auth_required():
            render_brand_header_once()
            st.error(
                f"🔒 {AUTH_SETUP_ERROR} — 접근 암호(APP_PASSWORD)가 설정되지 않아 이용할 수 없습니다."
            )
            st.stop()
        return True
    if st.session_state.get("auth_ok"):
        # 통과 후에는 입력값을 세션에 남기지 않는다.
        st.session_state.pop(PASSWORD_INPUT_KEY, None)
        # 짧은 암호 경고 — 로그인 전 화면에는 띄우지 않는다(공격자에게 약점 노출 방지). 값은 출력하지 않음.
        from core.appkit import weak_password_notice

        _weak = weak_password_notice(correct)
        if _weak:
            st.sidebar.warning(f"⚠️ {_weak}")
        return True

    render_brand_header_once()
    st.caption("본 도구는 승인된 사용자 전용입니다. 접근 암호를 입력해 주세요.")
    state = st.session_state.setdefault(AUTH_STATE_KEY, {})
    locked = AUTH_LIMITER.locked_for(state)
    st.text_input(
        "접근 암호",
        type="password",
        key=PASSWORD_INPUT_KEY,
        on_change=_on_password_submit,
        disabled=locked > 0,
    )
    if locked > 0:
        st.error(f"⛔ 암호 입력 실패가 많아 잠시 잠겼습니다. 약 {int(locked) + 1}초 후 다시 시도하세요.")
    elif st.session_state.get(AUTH_MSG_KEY):
        st.error(st.session_state[AUTH_MSG_KEY])
    return False


if not check_password():
    st.stop()

# 오탐(false-positive)으로 표시된 검출어 목록 — 이후 결과에서 제외한다.
st.session_state.setdefault("ignored_words", [])


# ── 모드 전환 시 입력 보존 ──
# 모드·입력 방식·작성 영역을 바꾸면 그 실행에서 그려지지 않은 위젯의 값은 Streamlit이 지운다.
# 위젯이 생기기 전에 세션 값을 자기 자신에 다시 써 두면(len_unit과 같은 방식) 다음에 다시
# 그려질 때 값이 그대로 남는다. 파일 업로더·버튼·카메라·붙여넣기 입력은 값을 쓸 수 없으므로
# 제외하고, 업로더는 최근 파일명만 기억해 안내한다(remember_uploads).
PERSIST_KEYS = (
    "input_text",
    "review_input_method",
    "draft_subject",
    "performance_text",
    "observations_text",
    "prev_year_text",
    "draft_feedback",
    "dual_draft",
    "eval_input_method",
    "activity_input_method",
    "act_sec_import_method",
    "act_sec_club_type",
    "batch_send_preview",
    # 희망 진로/학과: 입력칸이 모드별 본문에 있어 모드를 바꿔도 값이 남아야 한다.
    "major",
)
PERSIST_PREFIXES = ("act_sec_in_", "act_sec_feedback_")
_IMAGE_PREFIXES = ("", "eval_", "act_", "act_sec_img_")
PERSIST_KEYS = PERSIST_KEYS + tuple(
    f"{p}{name}"
    for p in _IMAGE_PREFIXES
    for name in ("image_consent", "image_camera_on", "image_transcript")
)


def persist_widget_state() -> None:
    """지정한 위젯 키의 세션 값을 유지한다(위젯 생성 전 1회 호출)."""
    for k in list(st.session_state.keys()):
        if not isinstance(k, str):
            continue
        if k in PERSIST_KEYS or k.startswith(PERSIST_PREFIXES):
            try:
                st.session_state[k] = st.session_state[k]
            except Exception:
                pass


persist_widget_state()

UPLOAD_MEMORY_KEY = "_upload_names"


def remember_uploads(key: str, files) -> None:
    """업로더 파일명을 기억해 두고, 화면 전환으로 업로드가 풀렸으면 한 번 안내한다."""
    mem = st.session_state.setdefault(UPLOAD_MEMORY_KEY, {})
    if isinstance(files, list):
        names = [f.name for f in files]
    else:
        names = [files.name] if files is not None else []
    if names:
        mem[key] = names
        return
    prev = mem.pop(key, None)
    if prev:
        shown = ", ".join(prev[:5]) + (f" 외 {len(prev) - 5}개" if len(prev) > 5 else "")
        st.caption(
            f"ℹ️ 앞서 올린 파일({shown})은 화면을 옮기면서 업로드가 해제되었습니다. "
            "필요하면 다시 올려 주세요."
        )


# ──────────────────────────────────────────────
# UI 구성
# ──────────────────────────────────────────────
render_brand_header_once(
    "「학교생활기록부 기재요령」 기준으로 기재 금지 표현을 찾아 고치고, "
    "수행평가·자기평가서로 세특 초안을 씁니다."
)

# secrets.toml(.gitignore 처리됨)에 저장된 키가 있으면 자동 사용
try:
    DEFAULT_API_KEY = st.secrets.get("GEMINI_API_KEY", "")
except Exception:
    DEFAULT_API_KEY = ""
# 화면에 나가는 오류 문구에서 키 값을 가리기 위해 등록한다
register_secret(DEFAULT_API_KEY)


# ── 세션 AI 호출 상한 · 세션 모델 주입 · 일괄 조기 중단 ──
DEFAULT_SESSION_CALL_CAP = 500


def _session_call_cap() -> int:
    """secrets LP_SESSION_CALL_CAP(기본 500). 값은 화면에 보이지 않는다."""
    try:
        raw = st.secrets.get("LP_SESSION_CALL_CAP", DEFAULT_SESSION_CALL_CAP)
        cap = int(raw)
        return cap if cap > 0 else DEFAULT_SESSION_CALL_CAP
    except Exception:
        return DEFAULT_SESSION_CALL_CAP


AI_METER: CallMeter = st.session_state.get(AI_METER_KEY)
if not isinstance(AI_METER, CallMeter):
    AI_METER = CallMeter(_session_call_cap())
    st.session_state[AI_METER_KEY] = AI_METER
else:
    AI_METER.cap = _session_call_cap()

AI_MODEL = ""  # 사이드바 모델 선택에서 정해진다(세션별).


def _current_model() -> str:
    return AI_MODEL


def _current_batch():
    return _BATCH_STATE["ctl"]


# 본교 지침(선택): 지침이 있고 사이드바 '본교 지침 반영'이 켜져 있으면 사이드바에서 정해진다(세션별).
# 지침 본문은 세션 상태·작업 파일·내보내기·이력·오류 문구에 넣지 않는다(core.schoolguide).
GUIDE_CTX = None
SCHOOL_GUIDE_TOGGLE_KEY = "school_guide_on"
SCHOOL_GUIDE_TOGGLE_LABEL = "🏫 본교 지침 반영"
SCHOOL_GUIDE_CAPTION = "지침 요약이 Gemini(외부 서버)로 전송됩니다. 학교명은 제외됩니다."
SCHOOL_GUIDE_APPLIED = "🏫 본교 지침 반영됨"


def _current_guide():
    return GUIDE_CTX


def render_guide_applied() -> None:
    """본교 지침을 반영하는 중이면 결과 화면에 한 줄 안내."""
    if GUIDE_CTX is not None and GUIDE_CTX.enabled:
        st.caption(SCHOOL_GUIDE_APPLIED)


AI_COST_LEDGER: dict = st.session_state.get(AI_COST_LEDGER_KEY)
if not isinstance(AI_COST_LEDGER, dict):
    AI_COST_LEDGER = {}
    st.session_state[AI_COST_LEDGER_KEY] = AI_COST_LEDGER

# ── 비용 안내(모두 추정치) ── 가격·날짜는 core.gemini 가격표(MODEL_PRICES·PRICE_PROMO_END)를 따른다.
_COST_BASE_MODEL = "gemini-3.6-flash"
_COST_LITE_MODEL = "gemini-3.1-flash-lite"
PRICE_NOTICE_BEFORE_DAYS = 60  # 할인 종료 며칠 전부터 안내할지
PRICE_NOTICE_AFTER_DAYS = 31  # 종료 뒤 며칠 동안 '정상 가격으로 바뀜'을 안내할지
COST_ESTIMATE_NOTE = "추정치이며 실제 청구액과 다를 수 있습니다."
THINKING_FALLBACK_NOTE = "ℹ️ 일부 호출이 설정 없이 다시 시도됨(비용 추정에 반영)."


def model_cost_help(on: str | None = None) -> str:
    """모델 도움말의 저가 모델 비용 문구 — 가격표에서 비율을 계산한다(기준일 on, 없으면 오늘)."""
    lite = price_for(_COST_LITE_MODEL, on=on)
    base = price_for(_COST_BASE_MODEL, on=on)
    tail = "다만 분량 조절 품질이 낮습니다."
    if not (lite and base and lite[0] and lite[1]):
        return "속도·저가 우선(3.1 Flash-Lite)은 가장 빠르고 비용이 낮습니다. " + tail
    d_lite = estimate_draft_cost_usd(_COST_LITE_MODEL, 1000, 500, on=on)
    d_base = estimate_draft_cost_usd(_COST_BASE_MODEL, 1000, 500, on=on)
    ratio = f", 초안 1건 기준 약 1/{d_base / d_lite:.1f}" if d_lite > 0 and d_base > 0 else ""
    return (
        "속도·저가 우선(3.1 Flash-Lite)은 가장 빠르고, 비용은 균형 모델 대비 "
        f"입력 약 1/{base[0] / lite[0]:.0f}·출력 약 {lite[1] / base[1]:.1f}배{ratio}입니다(추정). "
        + tail
    )


def price_notice_text(on: str | None = None) -> str:
    """요금 할인 종료 안내 문구(없으면 ""). 종료 전에는 '오를 예정', 종료 뒤 잠시 '정상 가격 적용'."""
    ps = promo_status(on=on)
    left = ps["days_left"]
    try:
        y, m, d = (int(x) for x in ps["end"].split("-"))
        end_txt = f"{y}년 {m}월 {d}일"
    except ValueError:
        end_txt = ps["end"]
    if ps["phase"] == "promo":
        if left > PRICE_NOTICE_BEFORE_DAYS:
            return ""
        return (
            f"📢 AI 요금 할인 기간이 {end_txt}에 끝날 예정입니다. 그 뒤로는 기본·품질 모델 요금이 "
            "약 2배가 됩니다(저가 모델은 그대로). 비용 추정도 날짜에 맞춰 자동으로 바뀝니다."
        )
    if -left > PRICE_NOTICE_AFTER_DAYS:
        return ""
    return (
        f"ℹ️ AI 요금 할인 기간이 {end_txt}에 끝나 기본·품질 모델 비용을 정상 가격(할인 때의 약 2배)으로 "
        "추정합니다."
    )


def session_cost_usd() -> float:
    """이번 세션 누적 AI 비용 추정(USD). 일괄 작업 스레드가 장부를 고치는 중일 수 있어 사본으로 계산."""
    snap = merge_usage({}, AI_COST_LEDGER)
    return float(estimate_cost(snap)["total_usd"]) if snap else 0.0


def render_cost_sidebar() -> None:
    """사이드바: 세션 누적 비용(추정)·요금 변경 안내·다른 모델 대체 처리 안내."""
    notice = price_notice_text()
    if notice:
        st.caption(notice)
    snap = merge_usage({}, AI_COST_LEDGER)
    if not snap:
        return
    usd = float(estimate_cost(snap)["total_usd"])
    st.caption(f"💰 이번 세션 AI 사용 비용 약 ${usd:,.3f} — {COST_ESTIMATE_NOTE}")
    mine = price_for(AI_MODEL) if AI_MODEL else None
    pricier = [
        m for m in snap
        if m != AI_MODEL and mine and (price_for(m) or (0.0, 0.0))[1] > mine[1]
    ]
    if pricier:
        st.caption(
            "ℹ️ 일부 요청은 일시 오류로 단가가 더 높은 다른 모델이 대신 처리했습니다(비용 추정에 반영)."
        )
    if thinking_fallback_count(snap) > 0:
        st.caption(THINKING_FALLBACK_NOTE)


def render_draft_cost_estimate(
    n: int, input_chars: int, target_len: int, polish: bool, unit: str = "명"
) -> None:
    """초안 생성 버튼 근처: 'N명 × 약 $x' 사전 추정 caption (호출 전 안내)."""
    if n <= 0 or not AI_MODEL:
        return
    try:
        per = estimate_draft_cost_usd(AI_MODEL, input_chars, target_len, polish=polish)
    except Exception:
        return
    if per <= 0:
        return
    head = f"{n}{unit} × 약 ${per:,.4f} ≈ ${n * per:,.3f}" if n > 1 else f"1건 약 ${per:,.4f}"
    st.caption(
        f"💰 예상 비용 {head} — 다시 시도·분량 맞추기는 빠진 {COST_ESTIMATE_NOTE}"
    )


def _wrap(fn, metered: bool = True):
    # track_usage: 실행 스레드(일괄 작업 스레드 포함)에서 쓴 토큰을 세션 장부에 더한다(비용 추정 표시용).
    return wrap_ai(
        track_usage(fn, AI_COST_LEDGER),
        meter=AI_METER if metered else None,
        model_getter=_current_model,
        batch_getter=_current_batch,
        guide_getter=_current_guide,
    )


# 이 실행에서 쓰는 core.gemini 공개 함수를 감싼다(테스트의 가짜 함수도 같은 경로로 감싸진다).
generate_activity_draft_masked = _wrap(generate_activity_draft_masked)
adjust_length_with_gemini = _wrap(adjust_length_with_gemini)
assess_quality_with_gemini = _wrap(assess_quality_with_gemini)
# 자동 다듬기는 생성 호출과 짝이라 별도로 세지 않는다(꺼져 있으면 호출 자체가 없음).
auto_polish_text = _wrap(auto_polish_text, metered=False)
polish_natural = _wrap(polish_natural)
generate_draft_with_gemini = _wrap(generate_draft_with_gemini)
proofread_with_gemini = _wrap(proofread_with_gemini)
refine_draft_with_gemini = _wrap(refine_draft_with_gemini)
review_text_masked = _wrap(review_text_masked)
review_text_masked_multi = _wrap(review_text_masked_multi)
rewrite_with_gemini = _wrap(rewrite_with_gemini)
suggest_sentence_alternatives = _wrap(suggest_sentence_alternatives)
summarize_activity_with_gemini = _wrap(summarize_activity_with_gemini)
transcribe_images_with_gemini = _wrap(transcribe_images_with_gemini)
verify_transcription_with_gemini = _wrap(verify_transcription_with_gemini)

# ── 사이드바 안내 문구 ──
PRIVACY_LINE = "🔒 외부 서버(Google Gemini)로 보내기 전 이름·학번 등을 자동으로 가립니다 · 자세히"
# 펼치지 않아도 항상 보이는 외부 전송 경고(사이드바 개인정보 보호 그룹 맨 위)
REVIEW_STEPS = ["글 넣기", "찾은 곳 보기", "고치기", "내려받기"]
DRAFT_STEPS = ["정보 넣기", "초안 만들기", "점검·내보내기"]
SEND_TRUST_LINE = "⚠️ 글은 외부 서버(Google Gemini)로 보내져요 · 보내기 전 이름·학번은 자동으로 가려요"
# 자동 가리기(사이드바 토글)가 꺼졌을 때 — '가려요'라고 말하지 않는다
SEND_TRUST_LINE_MASK_OFF = "⚠️ 글은 외부 서버(Google Gemini)로 보내져요"
AUTO_MASK_OFF_TRUST = "⚠️ 자동 가리기가 꺼져 있어요 — 이름이 그대로 보내질 수 있어요"
IMAGE_NO_MASK_TRUST = "⚠️ 그림 속 글자는 가려지지 않아요"
DRAFT_IMAGE_METHOD_KEYS = ("eval_input_method", "activity_input_method", "act_sec_import_method")


def send_trust_line(image: bool = False) -> str:
    """외부 전송 안내 한 줄(st.warning용). 자동 가리기 상태·그림 입력에 따라 사실대로 말한다."""
    if st.session_state.get("auto_mask", True):
        lines = [SEND_TRUST_LINE]
    else:
        lines = [SEND_TRUST_LINE_MASK_OFF, AUTO_MASK_OFF_TRUST]
    if image:
        lines.append(IMAGE_NO_MASK_TRUST)
    return "  \n".join(lines)


def review_image_selected() -> bool:
    return st.session_state.get("review_input_method") == IMAGE_INPUT_METHOD


def draft_image_selected() -> bool:
    return any(st.session_state.get(k) == EVAL_IMAGE_METHOD for k in DRAFT_IMAGE_METHOD_KEYS)


PRIVACY_SEND_WARNING = "⚠️ 입력한 생기부·자기평가서 텍스트는 Google Gemini API(외부 서버)로 전송됩니다."


def _paid_key_flag() -> bool:
    """secrets PAID_KEY가 참이면 True. 값은 화면에 내보내지 않는다(읽기 실패 시 False)."""
    try:
        raw = st.secrets.get("PAID_KEY", False)
    except Exception:
        return False
    if isinstance(raw, str):
        return raw.strip().lower() in ("1", "true", "yes", "on")
    return bool(raw)


def _guide_send_allowed() -> bool:
    """본교 지침 전송 허용: PAID_KEY가 없으면(설정 안 함) 유료로 보고 허용, 있으면 그 값(참)일 때만."""
    try:
        if "PAID_KEY" not in st.secrets:
            return True
    except Exception:
        return True
    return _paid_key_flag()


SCHOOL_GUIDE_FREE_KEY_CAPTION = (
    "무료 키 설정(PAID_KEY=false)이라 본교 지침은 Gemini로 보내지 않습니다(입력이 제품 개선에 쓰일 수 있음)."
)


if _paid_key_flag():
    PAID_KEY_NOTE = (
        "🔑 이 서비스는 ",
        "결제 활성(유료) 키",
        "로 운영됩니다 — 입력이 Google 제품 개선에 쓰이지 않는 조건입니다.",
    )
else:
    PAID_KEY_NOTE = (
        "🔑 무료 키는 약관상 입력이 제품 개선에 쓰이고 사람이 검토할 수 있습니다. ",
        "관리자에게 키 유형 확인",
        " 후 학생 자료를 다뤄 주세요.",
    )

DEFAULT_REVIEW_CRITERIA = (
    "상업적 명칭/브랜드",
    "교외상/대회",
    "특정 대학/기관/강사명",
    "부모 직업/지위 암시",
    "해외 활동",
    "논문/출판/특허",
    "장학생 관련 내용",
    "재학 중인 학교 명칭",
    "MOOC·방과후학교·소논문 실적 (p.118·149)",
)


def _criteria_items() -> list[str]:
    """core.REVIEW_CRITERIA(있으면)를 문자열 목록으로. 형식이 낯설면 기본 9가지."""
    items: list[str] = []
    try:
        for c in REVIEW_CRITERIA or ():
            if isinstance(c, str):
                items.append(c)
            elif isinstance(c, dict):
                name = c.get("name") or c.get("title") or c.get("label") or ""
                page = c.get("page") or c.get("pages") or ""
                if name:
                    items.append(f"{name} ({page})" if page else str(name))
            elif isinstance(c, (list, tuple)) and c:
                items.append(" ".join(str(x) for x in c if x))
    except Exception:
        items = []
    return items or list(DEFAULT_REVIEW_CRITERIA)


def criteria_markdown() -> str:
    items = _criteria_items()
    lines = [f"**심사 기준 ({len(items)}가지)**"]
    lines += [f"{i}. {defang_md(t)}" for i, t in enumerate(items, 1)]
    lines.append("")
    lines.append(
        "➕ 기본 검사(AI 없이): 성적·어학시험, 모의고사, 학교명, 주요 대학명, 브랜드명, 사용자 정의 금칙어"
    )
    lines.append("")
    lines.append("➕ 문체 점검: 개조식 어미, 어미 반복, 상투적 표현")
    lines.append("")
    lines.append("➕ 유사도 검사: 학생 간 동일·유사 문장")
    return "\n".join(lines)


NEIS_ITEM_KEY = "neis_item"
LEN_UNIT_KEY = "len_unit"
LEN_UNIT_OPTIONS = ("글자 수 (공백 포함)", "NEIS 바이트 (한글 3B)")

# ── 학교 프리셋 (사이드바, 선택) ──
# 학교 이름·별칭은 마스킹 목록과 금칙어 검사에, 학교 금칙어는 금칙어 검사에 더해진다.
# 분량 기본값(항목·분량 기준·목표 분량)은 버튼·작업 파일 불러오기로 적용한다.
PRESET_SCHOOL_KEY = "preset_school_names"
PRESET_BANNED_KEY = "preset_banned_words"
PRESET_ITEM_KEY = "preset_neis_item"
PRESET_UNIT_KEY = "preset_len_unit"
PRESET_TARGET_KEY = "preset_target_len"
PRESET_NONE = "(지정 안 함)"


def current_preset() -> dict:
    """사이드바 프리셋 위젯 값 → 정규화된 프리셋 dict (이번 실행 기준)."""
    ss = st.session_state
    item = ss.get(PRESET_ITEM_KEY)
    unit = ss.get(PRESET_UNIT_KEY)
    try:
        target = int(ss.get(PRESET_TARGET_KEY) or 0)
    except (TypeError, ValueError):
        target = 0
    return normalize_preset(
        {
            "school_names": ss.get(PRESET_SCHOOL_KEY) or "",
            "banned_words": ss.get(PRESET_BANNED_KEY) or "",
            "neis_item": item if item in NEIS_LIMITS else "",
            "len_unit": unit if unit in LEN_UNIT_OPTIONS else "",
            "target_len": target or None,
        }
    )


def _apply_preset_lengths(preset: dict | None = None) -> None:
    """프리셋의 생기부 항목·분량 기준을 현재 설정에 적용한다(on_click·불러오기 콜백 — 위젯 생성 전)."""
    p = preset if preset is not None else current_preset()
    item = normalize_neis_item(p.get("neis_item")) if p.get("neis_item") else None
    if item:
        st.session_state[NEIS_ITEM_KEY] = item
    if p.get("len_unit") in LEN_UNIT_OPTIONS:
        st.session_state[LEN_UNIT_KEY] = p["len_unit"]
    st.session_state["_preset_msg"] = "📏 프리셋 분량 기본값을 적용했습니다."


def _set_preset_widgets(p: dict) -> None:
    """정규화된 프리셋을 사이드바 프리셋 위젯 값으로 넣는다(콜백 전용)."""
    st.session_state[PRESET_SCHOOL_KEY] = ", ".join(p.get("school_names") or [])
    st.session_state[PRESET_BANNED_KEY] = "\n".join(p.get("banned_words") or [])
    item = normalize_neis_item(p.get("neis_item")) if p.get("neis_item") else None
    st.session_state[PRESET_ITEM_KEY] = item if item in NEIS_LIMITS else PRESET_NONE
    st.session_state[PRESET_UNIT_KEY] = (
        p["len_unit"] if p.get("len_unit") in LEN_UNIT_OPTIONS else PRESET_NONE
    )
    st.session_state[PRESET_TARGET_KEY] = int(p.get("target_len") or 0)


# ── 작업 파일 저장·불러오기 ──
WORKFILE_UPLOAD_KEY = "workfile_upload"
WORKFILE_MSG_KEY = "_workfile_msg"
WORKFILE_NOTICE = (
    "⚠️ 작업 파일에는 학생 이름·자기평가·관찰 메모·초안 등 **개인정보가 가리지 않은 채** 들어갑니다. "
    "서버에는 저장되지 않고 이 PC로만 내려받습니다. 다른 사람과 공유하지 말고, "
    "작업이 끝나면 파일을 지워 주세요. API 키·접근 암호는 들어가지 않습니다."
)
_ACT_TEXT_PREFIX = "act_sec_draft_text_"
_PROOF_KEY_RE = re.compile(r"^proofread_review(?:__(\d{1,2}))?$")
WORKFILE_CTX_KEY = "workfile_save_context"
WORKFILE_CTX_LABEL = "생성 맥락(자기평가서 원문 등)도 파일에 저장"
WORKFILE_CTX_HELP = (
    "켜면 일괄 초안을 만들 때 쓴 자기평가서 원문·관찰 메모·작년 기록도 파일에 들어가, "
    "불러온 뒤 '실패만 다시 시도'로 실패한 학생만 다시 만들 수 있습니다. "
    "끄면(기본) 원문은 저장되지 않아 파일에 남는 학생 정보가 줄어드는 대신, 불러온 뒤에는 "
    "자기평가서를 다시 올려 '전체 다시 만들기'로 만들어야 합니다."
)


def _allowed_activity_keys() -> set[str]:
    """복원을 허용하는 창체·행특 키(알려진 영역·입력 항목만)."""
    keys: set[str] = set()
    for sk, sec in ACTIVITY_SECTIONS.items():
        keys.add(f"act_sec_feedback_{sk}")
        keys.add(f"{_ACT_TEXT_PREFIX}{sk}")
        for f in sec.inputs:
            if f.key != "club_type":
                keys.add(f"act_sec_in_{sk}_{f.key}")
    return keys


def collect_workfile_snapshot() -> dict:
    """세션에서 허용 목록의 값만 모은 스냅샷(비밀값·로그인·계량 상태는 넣지 않는다)."""
    ss = st.session_state
    allowed_act = _allowed_activity_keys()
    batch = []
    for b in ss.get("batch_drafts") or []:
        if isinstance(b, dict):
            batch.append(
                {
                    k: b.get(k)
                    for k in (
                        "name", "draft", "major", "row_major", "notes", "prev_year", "error",
                        "polish_note", "quality", "proofread",
                    )
                }
            )
    # 생성 맥락(실패만 다시 시도용) — 일괄 초안과 학생 수가 같을 때만 저장한다.
    ctx = ss.get("batch_drafts_ctx")
    if isinstance(ctx, dict):
        ctx = {
            **ctx,
            "inputs": [list(x) for x in ctx.get("inputs") or []],
        }
    else:
        ctx = None
    revised = ss.get("revised_text")
    # 단일 검토 오탈자: 'proofread_review'(본문 전체) · 'proofread_review__{n}'(과목 구간) + 본문 서명.
    proof: list[dict] = []
    for k in list(ss.keys()):
        m = _PROOF_KEY_RE.match(k) if isinstance(k, str) else None
        if not m or not isinstance(ss.get(k), list):
            continue
        proof.append(
            {
                "part": int(m.group(1)) if m.group(1) is not None else -1,
                "sig": ss.get(_proofread_sig_key(k)),
                "items": ss.get(k),
            }
        )
    proof.sort(key=lambda e: e["part"])
    drafts_src = None
    if isinstance(ss.get("batch_drafts_ctx"), dict):
        drafts_src = ss["batch_drafts_ctx"].get("eval_cols")
    return {
        "settings": {
            **{k: ss.get(k) for k in WF_SETTING_STR_KEYS},
            "auto_mask": ss.get("auto_mask"),
            "auto_polish": ss.get("auto_polish"),
            "mask_exclude": list(ss.get(MASK_EXCLUDE_KEY) or []),
            "ignored_words": list(ss.get("ignored_words") or []),
        },
        "preset": current_preset(),
        "inputs": {k: ss.get(k) for k in WF_INPUT_KEYS},
        "results": {k: ss.get(k) for k in WF_RESULT_KEYS},
        "activity": {k: ss.get(k) for k in allowed_act if isinstance(ss.get(k), str)},
        "batch_drafts": batch,
        "batch_drafts_ctx": ctx,
        "batch_drafts_src": drafts_src,
        "review": {
            "result": ss.get("review_result"),
            "revised_text": revised if isinstance(revised, str) else "",
            "quality": ss.get("quality_review"),
            "proofread": proof,
        },
        "batch_review": [dict(b) for b in ss.get("batch_review") or [] if isinstance(b, dict)],
        "batch_review_src": ss.get("batch_review_src"),
    }


def _apply_workfile(snap: dict) -> None:
    """검증된 스냅샷을 세션에 넣는다(콜백 전용 — 위젯 생성 전이라 위젯 키에도 쓸 수 있다)."""
    ss = st.session_state
    # 이전 학생 결과·되돌리기가 새지 않게 먼저 비운다.
    reset_review_state()
    # 불러온 작업 파일 = 학생 전환 — 위험 신호 확인 이어받기 원장도 비운다.
    reset_risk_ack_ledger()
    for k in (
        "draft_context", "draft_context_map", "draft_variants", "draft_variant_notes",
        "quality_draft", "proofread_draft",
        "draft_polish_note", "draft_manual_polish_note", "batch_drafts", "batch_drafts_ctx",
        "lenfit_prev_batch_drafts", "lenfit_res_batch_drafts", ALT_STORE_KEY,
        DRAFT_EXPAND_NOTE_KEY,
    ):
        ss.pop(k, None)
    clear_undo(ss, "draft_text")

    preset = snap.get("preset") or {}
    _set_preset_widgets(preset)
    _apply_preset_lengths(preset)
    ss.pop("_preset_msg", None)

    settings = snap.get("settings") or {}
    for k in ("major", "mask_words_raw", "custom_words_raw"):
        if k in settings:
            ss[k] = settings[k]
    if settings.get("neis_item"):
        item = normalize_neis_item(settings["neis_item"])
        if item:
            ss[NEIS_ITEM_KEY] = item
    if settings.get("len_unit") in LEN_UNIT_OPTIONS:
        ss[LEN_UNIT_KEY] = settings["len_unit"]
    if settings.get("model_choice") in MODEL_CHOICES:
        ss["model_choice"] = settings["model_choice"]
    for k in ("auto_mask", "auto_polish"):
        if isinstance(settings.get(k), bool):
            ss[k] = settings[k]
    if "mask_exclude" in settings:
        ss[MASK_EXCLUDE_KEY] = list(settings["mask_exclude"])
    if "ignored_words" in settings:
        ss["ignored_words"] = list(settings["ignored_words"])

    for k, v in (snap.get("inputs") or {}).items():
        if k == "act_sec_club_type" and v not in CLUB_TYPES:
            continue
        ss[k] = v
    for k, v in (snap.get("results") or {}).items():
        if v.strip():
            ss[k] = v
    allowed_act = _allowed_activity_keys()
    for k, v in (snap.get("activity") or {}).items():
        if k not in allowed_act:
            continue
        if k.startswith(_ACT_TEXT_PREFIX):
            clear_undo(ss, k)
            ss.pop("act_sec_meta_" + k[len(_ACT_TEXT_PREFIX):], None)
            if not v.strip():
                continue
        ss[k] = v
    batch = snap.get("batch_drafts") or []
    if batch:
        ss["batch_drafts"] = [dict(b) for b in batch]
        ctx = snap.get("batch_drafts_ctx")
        src = snap.get("batch_drafts_src")
        if isinstance(ctx, dict) and len(ctx.get("inputs") or []) == len(batch):
            ss["batch_drafts_ctx"] = {**ctx, "inputs": [tuple(x) for x in ctx["inputs"]]}
            if not ctx.get("eval_cols") and isinstance(src, dict):
                ss["batch_drafts_ctx"]["eval_cols"] = dict(src)
        elif isinstance(src, dict):
            # 생성 맥락 없이 저장한 파일: 원본 표 정보만 둔다(inputs가 비어 '실패만 다시 시도'는
            # 숨고 '전체 다시 만들기' 안내가 나온다 — 명렬표 붙여 내려받기는 같은 표를 올리면 다시 보임).
            ss["batch_drafts_ctx"] = {"inputs": [], "eval_cols": dict(src)}

    # v2: 검토 결과·수정본·품질 진단·일괄 검토 — AI를 다시 부르지 않고 그대로 보여 준다.
    review = snap.get("review") or {}
    result = review.get("result")
    if isinstance(result, dict) and str(result.get("text") or "").strip():
        ss["review_result"] = {
            **result,
            "segments": [tuple(s) for s in result.get("segments") or []],
            "findings": [dict(f) for f in result.get("findings") or []],
        }
        if str(review.get("revised_text") or "").strip():
            ss["revised_text"] = review["revised_text"]
        if isinstance(review.get("quality"), dict):
            ss["quality_review"] = review["quality"]
        # 오탈자: 저장된 본문 서명을 그대로 둔다(본문이 달라지면 get_proofread가 숨김).
        for e in review.get("proofread") or []:
            part = e.get("part")
            if not isinstance(part, int) or isinstance(part, bool):
                continue
            key = "proofread_review" if part < 0 else f"proofread_review__{part}"
            ss[key] = [dict(it) for it in e.get("items") or []]
            ss[_proofread_sig_key(key)] = e.get("sig")
    for k in ("revised_edit", "revised_edit__src"):
        ss.pop(k, None)
    br = snap.get("batch_review") or []
    if br:
        ss["batch_review"] = [
            {
                **b,
                "findings": [dict(f) for f in b.get("findings") or []],
                **({"segments": [tuple(s) for s in b["segments"]]} if b.get("segments") else {}),
            }
            for b in br
        ]
        for k in [k for k in ss.keys() if isinstance(k, str) and k.startswith("batch_revised_")]:
            ss.pop(k, None)
        src = snap.get("batch_review_src")
        if isinstance(src, dict):
            ss["batch_review_src"] = dict(src)


def _import_workfile() -> None:
    """on_click: 올린 작업 파일을 검증해 복원한다. 결과 안내는 WORKFILE_MSG_KEY에 남긴다."""
    f = st.session_state.get(WORKFILE_UPLOAD_KEY)
    if f is None:
        st.session_state[WORKFILE_MSG_KEY] = ("error", "불러올 작업 파일을 먼저 올려 주세요.")
        return
    try:
        if int(getattr(f, "size", 0) or 0) > WORKFILE_MAX_BYTES:
            raise WorkfileError(f"작업 파일이 너무 큽니다(최대 {WORKFILE_MAX_BYTES // 1_000_000}MB).")
        snap = parse_workfile(f.getvalue())
    except WorkfileError as e:
        st.session_state[WORKFILE_MSG_KEY] = ("error", f"❌ 불러오지 못했습니다: {e}")
        return
    except Exception:
        st.session_state[WORKFILE_MSG_KEY] = ("error", "❌ 불러오지 못했습니다: 파일을 읽을 수 없습니다.")
        return
    _apply_workfile(snap)
    when = f" (저장 {snap['saved_at']})" if snap.get("saved_at") else ""
    extra = ""
    omitted = snap.get("omitted") or []
    if omitted:
        names = {"batch_review": "일괄 검토 결과", "batch_drafts_ctx": "일괄 초안 생성 맥락"}
        extra = " 파일 크기 제한으로 저장 때 빠진 항목: " + ", ".join(names.get(k, k) for k in omitted) + "."
    if snap.get("batch_drafts") and snap.get("context_saved") is False:
        extra += (
            " 이 파일은 생성 맥락(자기평가서 원문) 없이 저장되어, 실패한 초안은 자기평가서를 다시 올려 "
            "'전체 다시 만들기'로 만들어야 합니다."
        )
    st.session_state[WORKFILE_MSG_KEY] = (
        "ok",
        f"✅ 작업 파일을 복원했습니다{when}: {snapshot_summary(snap)}.{extra} "
        "⚠️ 이 파일에는 학생 개인정보가 가리지 않은 채 들어 있습니다 — "
        "확인이 끝나면 내려받은 파일은 지워 주세요.",
    )


def render_workfile_panel() -> None:
    """사이드바 '작업 파일 저장·불러오기' (스크립트 끝에서 그려 이번 실행 결과까지 담는다)."""
    with st.expander("💾 작업 파일 저장·불러오기", expanded=False):
        st.caption(WORKFILE_NOTICE)
        snap = collect_workfile_snapshot()
        # 기본은 끔: 자기평가서 원문 같은 생성 입력은 꼭 필요할 때만 파일에 남긴다.
        save_ctx = st.checkbox(
            WORKFILE_CTX_LABEL, value=False, key=WORKFILE_CTX_KEY, help=WORKFILE_CTX_HELP
        )
        has_ctx = bool(((snap.get("batch_drafts_ctx") or {}).get("inputs")))
        if has_ctx:
            st.caption(
                "🔒 켜면 자기평가서 원문까지 저장되어 불러온 뒤 '실패만 다시 시도'가 됩니다."
                if not save_ctx
                else "⚠️ 자기평가서 원문·관찰 메모가 파일에 함께 저장됩니다. 파일 관리에 더 주의해 주세요."
            )
        st.download_button(
            "💾 지금 작업 내려받기 (.json)",
            data=lambda: build_workfile(snap, include_context=save_ctx),
            file_name=WORKFILE_NAME,
            mime=WORKFILE_MIME,
            key="workfile_download",
            width="stretch",
            help="입력·초안·관찰 메모·검토 결과·수정본·품질 진단·설정·학교 프리셋을 JSON 파일 하나로 "
            "저장합니다(불러오면 AI를 다시 부르지 않고 그대로 보입니다). "
            "다음에 이 파일을 올리면 이어서 작업할 수 있습니다.",
        )
        st.file_uploader(
            "작업 파일 불러오기 (.json)",
            type=["json"],
            key=WORKFILE_UPLOAD_KEY,
            help=f"이 앱에서 내려받은 작업 파일만 받습니다(최대 {WORKFILE_MAX_BYTES // 1_000_000}MB). "
            "지금 화면의 입력·결과는 파일 내용으로 바뀝니다.",
        )
        st.button(
            "📂 이 파일로 복원",
            key="workfile_restore",
            on_click=_import_workfile,
            width="stretch",
            disabled=st.session_state.get(WORKFILE_UPLOAD_KEY) is None,
        )
        msg = st.session_state.pop(WORKFILE_MSG_KEY, None)
        if msg:
            kind, text = msg
            (st.success if kind == "ok" else st.error)(text)


# ── Sidebar ──
with st.sidebar:
    # API 키는 서버 secrets에서만 읽는다. 화면에 입력란·키 관련 표시를 하지 않는다.
    api_key = DEFAULT_API_KEY

    render_side_label("🔒 개인정보")
    if not api_key:
        st.error(f"⚠️ {AI_OFF_MESSAGE}")
    # 외부 전송 경고는 항상 보이게 + 펼치면 자세한 안내(외부 전송·키 유형·공용 PC).
    st.warning(PRIVACY_SEND_WARNING)
    with st.expander(PRIVACY_LINE, expanded=False):
        render_note(
            [
                (
                    "🔒 입력한 생기부·자기평가서 텍스트는 ",
                    "Google Gemini API(외부 서버)로 전송",
                    "됩니다. 전송 직전 자동 탐지한 이름·학번·전화번호 등과 아래 등록 단어를 "
                    "《비공개n》으로 바꾸고, 결과에서 원래대로 되돌립니다.",
                ),
                PAID_KEY_NOTE,
                (
                    "🔒 입력한 내용과 결과는 ",
                    "이 브라우저 세션에만",
                    " 잠시 보관되며 파일·DB로 저장되지 않습니다.",
                ),
                (
                    "",
                    "탭을 닫아도 서버 메모리에 일정 시간 남을 수 있으니 공용 PC에서는 '모두 지우기' 사용",
                    " — 사이드바 맨 아래 버튼은 입력·결과·이력·되돌리기·이미지 미리보기를 모두 지웁니다.",
                ),
            ]
        )
    mask_words_raw = normalize_input(st.text_area(
        "가릴 단어 (이름·학번·별칭 등, 선택)",
        height=68,
        placeholder="쉼표 또는 줄바꿈으로 구분\n예) 홍길동, 20301, 길동이",
        help="등록한 단어는 AI로 보내기 전 《비공개n》으로 바뀌고, 결과에서 원래 단어로 되돌아옵니다. "
        "철자가 같은 표현만 가려지므로 애칭·별칭은 따로 등록하세요.",
        key="mask_words_raw",
    ))
    auto_mask = st.toggle(
        "🛡️ 자동 마스킹 (권장)",
        value=True,
        key="auto_mask",
        # 설정이 바뀌면 이 학생에서 이어받던 위험 신호 확인을 모두 무효로 한다.
        on_change=reset_risk_ack_ledger,
        help="목록에 없어도 보낼 글에서 찾은 이름·학번·전화번호·주민등록번호·이메일 패턴을 "
        "전송 직전 《비공개n》으로 바꾸고, 결과에서 원래 표현으로 되돌립니다.",
    )
    if not auto_mask:
        st.warning("⚠️ 자동 마스킹 꺼짐 — AI로 보낼 때마다 확인 체크를 받습니다.")
    # 올린 명렬표·파일명에서 뽑은 학생 이름은 자동 탐지 여부와 상관없이 항상 가린다.
    _roster_names = [
        w for w in (st.session_state.get("_roster_mask_names") or []) if isinstance(w, str)
    ]
    # 학교 프리셋의 학교 이름·별칭도 항상 가린다(위젯은 아래 '학교 프리셋'에서 그린다).
    _preset_school = preset_mask_words(current_preset())
    mask_map = build_mask_map(
        merge_mask_words(
            merge_mask_words(parse_custom_words(mask_words_raw), _roster_names), _preset_school
        )
    )
    if _roster_names:
        st.caption(f"🛡️ 올린 명단·파일명의 학생 이름 {len(_roster_names)}개는 항상 가립니다.")
    if _preset_school:
        st.caption(f"🏫 학교 프리셋의 학교 이름 {len(_preset_school)}개도 항상 가립니다.")

    # 희망 진로/학과 입력칸은 본문(입력란 근처)으로 옮겼다(render_major_input). 위젯보다 먼저 읽는
    # 곳(게이트·전송 맵)은 세션 값을 쓰고, 입력칸이 그려지면 그 실행의 값으로 다시 맞춘다.
    major = str(st.session_state.get("major") or "")

    # 학교 프리셋: 학교 이름(마스킹·금칙어) · 학교 금칙어 · 분량 기본값. 작업 파일에 함께 저장된다.
    _preset_items = [PRESET_NONE] + list(NEIS_LIMITS.keys())
    _preset_units = [PRESET_NONE] + list(LEN_UNIT_OPTIONS)
    if st.session_state.get(PRESET_ITEM_KEY) not in (None, *_preset_items):
        st.session_state.pop(PRESET_ITEM_KEY, None)
    if st.session_state.get(PRESET_UNIT_KEY) not in (None, *_preset_units):
        st.session_state.pop(PRESET_UNIT_KEY, None)

    render_side_label("⚙️ 설정")
    # 자주 바꾸지 않는 설정은 한 펼침에 모은다(펼침 안 위젯도 매 실행 그려지므로 값이 유지된다).
    # Streamlit은 펼침을 겹칠 수 없어 학교 프리셋은 소제목으로 넣었다.
    with st.expander("⚙️ 고급 설정", expanded=False):
        render_sub("학교 프리셋")
        st.caption(
            "우리 학교 이름·별칭과 학교에서 쓰지 않기로 한 표현, 자주 쓰는 분량 기준을 한 번 적어 두면 "
            "매번 다시 입력하지 않아도 됩니다. 작업 파일에 함께 저장됩니다."
        )
        st.text_input(
            "학교 이름·별칭",
            key=PRESET_SCHOOL_KEY,
            placeholder="예) 한빛고, 한빛고등학교",
            help="쉼표로 구분합니다. AI로 보내기 전 《비공개n》으로 가리고, 결과·초안에 나오면 "
            "기재 금지(재학 학교명)로 검출합니다.",
        )
        st.text_area(
            "학교 금칙어",
            key=PRESET_BANNED_KEY,
            height=68,
            placeholder="쉼표 또는 줄바꿈으로 구분\n예) 한빛축제, ○○캠프",
            help="고급 설정의 '사용자 정의 금칙어'와 함께 기본 검사에 더해집니다.",
        )
        st.selectbox("기본 생기부 항목", _preset_items, key=PRESET_ITEM_KEY)
        st.radio("기본 분량 기준", _preset_units, key=PRESET_UNIT_KEY)
        st.number_input(
            "기본 목표 분량 (글자, 0 = 지정 안 함)",
            min_value=0,
            max_value=1500,
            step=50,
            key=PRESET_TARGET_KEY,
            help="초안 쓰기의 '목표 분량' 기본값으로 쓰입니다(200~1500자).",
        )
        st.button(
            "📏 프리셋 분량 기본값 지금 적용",
            key="preset_apply",
            on_click=_apply_preset_lengths,
            width="stretch",
            help="기본 생기부 항목·분량 기준을 지금 화면 설정에 넣습니다.",
        )
        _pmsg = st.session_state.pop("_preset_msg", None)
        if _pmsg:
            st.caption(_pmsg)

        # 본교 지침(선택): 지침이 설정된 경우에만 토글이 보인다. 지침 본문은 화면 어디에도 그리지 않는다.
        # 학교 이름(프리셋·가릴 단어·SCHOOL_GUIDE_BANNED)이 든 줄은 빼고 보낸다.
        # 키 유형(PAID_KEY)을 명시적으로 '무료'로 둔 경우엔 지침을 보내지 않는다(값이 없으면 유료로 봄).
        if schoolguide.is_available():
            render_sub("본교 지침")
            _guide_names = tuple(merge_mask_words(parse_custom_words(mask_words_raw), _preset_school))
            _guide_paid = _guide_send_allowed()
            _guide_on = st.toggle(
                SCHOOL_GUIDE_TOGGLE_LABEL,
                value=True,
                key=SCHOOL_GUIDE_TOGGLE_KEY,
                disabled=not _guide_paid,
                help="학교에서 정한 생기부 기재 지침을 초안·검토·다듬기 프롬프트에 기준으로 넣습니다. "
                "지침에 없는 사실을 만들지는 않습니다.",
            )
            if _guide_paid:
                st.caption(SCHOOL_GUIDE_CAPTION)
            else:
                st.caption(SCHOOL_GUIDE_FREE_KEY_CAPTION)
            # 지침 추출 시도로 보이는 유출 차단이 세션에서 누적되면 이 세션은 지침 전송을 끈다.
            _guide_leak_off = guideleak.guide_off_by_leaks(st.session_state)
            if _guide_leak_off:
                st.caption("지침 유출 차단이 반복되어 이 세션에서는 본교 지침 반영을 껐습니다.")
            GUIDE_CTX = schoolguide.GuideContext(
                enabled=bool(_guide_on) and _guide_paid and not _guide_leak_off,
                banned_names=_guide_names,
            )

        render_sub("AI")
        # 모델 라인업이 바뀌면 세션에 남은 옛 라벨이 selectbox 옵션과 어긋나 오류가 난다.
        if st.session_state.get("model_choice") not in MODEL_CHOICES:
            st.session_state.pop("model_choice", None)
        model_choice = st.selectbox(
            "AI 모델",
            list(MODEL_CHOICES.keys()),
            key="model_choice",
            help="균형(3.6 Flash)이 자체 평가에서 품질·속도 모두 무난하여 기본값입니다. 품질 우선(3.8 Flash)은 가장 정밀하지만 3배 가량 느립니다. "
            + model_cost_help(),
        )
        # 세션별 모델: 프로세스 전역 set_active_model은 여러 사용자가 공유하므로 쓰지 않고,
        # 세션 상태에 두어 모든 core.gemini 호출에 model=로 넘긴다(아래 wrap_ai).
        st.session_state["model_name"] = MODEL_CHOICES[model_choice]
        AI_MODEL = st.session_state["model_name"]

        auto_polish = st.toggle(
            POLISH_TOGGLE_LABEL,
            value=True,
            key="auto_polish",
            help="초안을 만든 뒤 같은 어미 반복·상투 표현이 많으면 AI가 사실은 그대로 두고 문장만 한 번 더 "
            "다듬습니다. 숫자·고유 표현·분량·한도·개조식 종결·기재 금지 검사를 통과할 때만 바꾸고, "
            "통과하지 못하면 원래 초안을 그대로 둡니다. " + POLISH_POLICY_NOTE,
        )
        auto_expand_on = st.checkbox(
            AUTO_EXPAND_LABEL,
            value=True,
            key=AUTO_EXPAND_KEY,
            help="만든 초안이 목표 분량보다 많이 짧고 입력 자료가 넉넉하면, 입력 내용 안에서만 한 번 "
            "늘립니다. 입력에 없던 표현이 섞이면 원래 초안을 그대로 둡니다. 초안마다 AI 호출이 "
            "1~3회 늘 수 있습니다.",
        )

        render_sub("금칙어 · 심사 기준")
        custom_words_raw = normalize_input(st.text_area(
            "사용자 정의 금칙어 (선택)",
            height=90,
            placeholder="쉼표 또는 줄바꿈으로 구분\n예) 한빛고, ○○학원, △△대학교",
            help="학교명 등 반드시 걸러야 할 단어를 등록하면 기본 검사에 추가됩니다. "
            "우리 학교 이름·별칭·축제명을 등록하세요(기재요령 p.18-19 블라인드).",
            key="custom_words_raw",
        ))
        # 학교 프리셋(학교 이름·학교 금칙어)도 기본 검사 금칙어에 더한다.
        custom_words = merge_mask_words(
            parse_custom_words(custom_words_raw), preset_banned_words(current_preset())
        )

        st.caption(f"📘 {RULES_BASIS_LABEL}")
        st.markdown(criteria_markdown())

    # 본교 지침은 펼침 안으로 옮겼으므로 켜져 있는지 밖에서도 한 줄로 보인다.
    if GUIDE_CTX is not None and getattr(GUIDE_CTX, "enabled", False):
        st.caption("📘 본교 지침 반영 중")

    render_side_label("📁 작업 파일·기록")
    # 작업 파일 저장·불러오기 — 이번 실행 결과까지 담도록 스크립트 맨 끝에서 채운다.
    _WORKFILE_BOX = st.container()

    # 세션 작업 이력
    # 참고: 사이드바는 모드 본문보다 먼저 렌더링되므로, 이번 실행에서 기록된
    # 이력은 다음 rerun 때 이 목록에 나타난다 (의도된 동작).
    with st.expander("🕘 이번 세션 작업 이력", expanded=False):
        history = st.session_state.get("history", [])
        if not history:
            st.caption("아직 기록이 없습니다.")
        else:
            for i, h in enumerate(reversed(history)):
                st.caption(f"{h['time']} — {h['label']}")
                if h["content"]:
                    st.download_button(
                        "TXT",
                        data=h["content"].encode("utf-8"),
                        file_name=safe_zip_name(f"{h['label']}.txt"),
                        mime="text/plain",
                        key=f"hist_{i}",
                    )

    # 비용 안내(추정): 자리만 잡아 두고 스크립트 끝(render_workfile_once)에서 채운다 — 사이드바가
    # 본문보다 먼저 그려져도 이번 실행에서 생성한 초안의 비용까지 같은 실행에 보인다.
    _COST_BOX = st.container()

    # 잘못 잡힌 표현(오탐) — 이후 결과에서 제외
    ignored_words = st.session_state.get("ignored_words", [])
    if ignored_words:
        st.caption("🚫 잘못 잡힌 표현(제외됨): " + ", ".join(ignored_words))
        if st.button("제외 목록 비우기", key="clear_ignored"):
            st.session_state["ignored_words"] = []
            st.rerun()

    # 개인정보 흔적 남기지 않기 — 세션 상태 전체 삭제
    st.divider()
    st.button(
        "🗑️ 작업 내용 모두 지우기",
        key="clear_all",
        width="stretch",
        on_click=clear_all_session,
        help="공용 PC라면 사용 후 눌러 주세요. 입력·결과·이력·되돌리기·이미지 미리보기를 모두 지웁니다.",
    )

    # 세션 AI 호출 상한 안내 (값 자체는 secrets LP_SESSION_CALL_CAP, 화면에는 횟수만)
    if AI_METER.near_limit():
        st.warning(
            f"⚠️ 이번 세션 AI 호출 {AI_METER.n}/{AI_METER.cap}회 — 한도에 가까워지고 있습니다. "
            "한도에 닿으면 AI 기능이 멈춥니다."
        )


# 작업 파일 패널은 한 실행에 한 번만 그린다: 보통은 스크립트 맨 끝(이번 실행 결과까지 담기 위해),
# 중간에 실행을 멈추는 경우(stop_run)에는 멈추기 직전에 그린다 — st.stop() 뒤에는 그릴 수 없다.
_WORKFILE_STATE = {"done": False}


def render_workfile_once() -> None:
    if _WORKFILE_STATE["done"]:
        return
    _WORKFILE_STATE["done"] = True
    # 화면 위치는 자리(container) 순서를 따른다 — 비용 줄은 가벼워 먼저 채운다.
    with _COST_BOX:
        render_cost_sidebar()
    with _WORKFILE_BOX:
        render_workfile_panel()


def stop_run() -> None:
    """st.stop() 대신 쓴다(사이드바 이후): 작업 파일 패널을 먼저 그리고 실행을 멈춘다."""
    render_workfile_once()
    st.stop()


# ── 생기부 항목 · 분량 기준 (모드 화면에서 그린다) ──
# 두 값은 모드별 설정이라 사이드바가 아니라 검토(모드 1) 화면 맨 위, 초안(모드 2) '작성 영역' 옆에
# 둔다. 위젯이 그려지지 않는 실행(사용 안내 등)에서도 값이 사라지지 않도록 매 실행 세션 값을
# 자기 자신에 다시 써 두고(위젯 생성 전이라 안전), 위젯보다 먼저 읽는 곳은 아래 전역 기본값을 쓴다.
# (NEIS_ITEM_KEY · LEN_UNIT_KEY · LEN_UNIT_OPTIONS는 사이드바 학교 프리셋이 먼저 쓰므로 위에서 정의한다.)

# 항목 라벨이 바뀌면 세션에 남은 옛 라벨이 selectbox 옵션과 어긋나 오류가 난다.
# 옛 라벨('진로활동 (700자)' 등)은 새 라벨로 옮기고, 알 수 없는 값만 지운다.
if NEIS_ITEM_KEY in st.session_state:
    _norm_item = normalize_neis_item(st.session_state.get(NEIS_ITEM_KEY))
    if _norm_item is None:
        st.session_state.pop(NEIS_ITEM_KEY, None)
    else:
        st.session_state[NEIS_ITEM_KEY] = _norm_item
if st.session_state.get(LEN_UNIT_KEY) not in (None, *LEN_UNIT_OPTIONS):
    st.session_state.pop(LEN_UNIT_KEY, None)
elif LEN_UNIT_KEY in st.session_state:
    st.session_state[LEN_UNIT_KEY] = st.session_state[LEN_UNIT_KEY]

neis_item = st.session_state.get(NEIS_ITEM_KEY) or next(iter(NEIS_LIMITS))
neis_limit = NEIS_LIMITS[neis_item]
use_bytes = str(st.session_state.get(LEN_UNIT_KEY, "")).startswith("NEIS 바이트")


def _render_len_unit_radio() -> None:
    """'분량 기준'(글자 수/NEIS 바이트) 라디오. 전역 use_bytes를 갱신한다."""
    global use_bytes
    use_bytes = st.radio(
        "분량 기준",
        list(LEN_UNIT_OPTIONS),
        horizontal=True,
        key=LEN_UNIT_KEY,
        help="NEIS 바이트 기준은 글자 수 제한을 자→바이트(×3)로 환산해 초과 여부를 판정합니다. "
        "화면의 분량 표시·✂️ 분량 맞추기·📏 일괄 맞추기가 모두 이 기준과 항목 제한을 따릅니다.",
    ).startswith("NEIS 바이트")


def limit_caption() -> str:
    """현재 항목 제한을 분량 기준 단위로 보여 주는 한 줄."""
    if not neis_limit:
        return "📏 항목 제한 없음 — 분량 초과를 검사하지 않습니다."
    if use_bytes:
        return f"📏 항목 제한 {neis_limit:,}자 = {neis_limit * 3:,}B ({NEIS_LIMITS_NOTE})"
    return f"📏 항목 제한 {neis_limit:,}자 ({NEIS_LIMITS_NOTE})"


def render_review_length_settings() -> None:
    """모드 1 맨 위: 생기부 항목(NEIS 글자 수 제한) + 분량 기준. 전역 값을 갱신한다."""
    global neis_item, neis_limit
    c_item, c_unit = st.columns([3, 2])
    with c_item:
        neis_item = st.selectbox(
            "생기부 항목 (NEIS 글자 수 제한)",
            list(NEIS_LIMITS.keys()),
            key=NEIS_ITEM_KEY,
            help="선택한 항목의 글자 수 제한을 기준으로 분량 초과 여부를 검사합니다. "
            f"{NEIS_LIMITS_NOTE}. 초안 작성 화면의 '작성 영역' 선택과 연동됩니다.",
        )
        neis_limit = NEIS_LIMITS[neis_item]
    with c_unit:
        _render_len_unit_radio()
    st.caption(limit_caption())


# ── 자동 마스킹 안전망 ──
def masked_ctx(
    texts: list[str], base: list[tuple[str, str]] | None = None
) -> tuple[list[tuple[str, str]], list[str]]:
    """전송할 실제 텍스트에서 개인정보를 추가 탐지한 확장 마스킹 맵을 만든다.

    base: 기준 맵(생략 시 사이드바 등록 단어 맵). 반환된 맵은 해당 작업의 마스킹·복원
    양쪽에 모두 사용해야 복원이 정확하다.
    """
    auto = st.session_state.get("auto_mask", True)
    texts = [t or "" for t in texts]
    exclude = mask_exclude_words()
    base_map = list(mask_map) if base is None else list(base)
    # 같은 본문·마스킹 목록이면 rerun마다 다시 탐지하지 않는다(세션 메모).
    out = memo(
        "masked_ctx",
        (texts, [list(p) for p in base_map], bool(auto), sorted(exclude)),
        lambda: extend_mask_map(texts, base_map, auto, exclude=exclude or None),
    )
    return list(out[0]), list(out[1])


# 단일 초안 생성 때 쓴 확장 마스킹 맵. draft_context(마스킹된 원자료)의 토큰 번호가 이 맵 기준이고,
# 생성 때 자동 탐지된 이름(이름표 1회 등)은 복원된 초안에 1번만 남아 다시 탐지되지 않을 수 있어
# 재생성·품질·오탈자·분량 조절 전송의 기준 맵으로 이어 쓴다.
DRAFT_CTX_MAP_KEY = "draft_context_map"


def draft_base_map() -> list[tuple[str, str]]:
    """단일 초안 후속 작업의 기준 맵: 생성 맵(토큰 번호 유지) + 그 뒤 등록된 단어."""
    saved = st.session_state.get(DRAFT_CTX_MAP_KEY) or []
    saved = [
        (w, t) for w, t in (tuple(p) for p in saved if isinstance(p, (list, tuple)) and len(p) == 2)
        if isinstance(w, str) and isinstance(t, str)
    ]
    if not saved:
        return list(mask_map)
    return merge_mask_maps(saved, mask_map)


# 자동 마스킹에서 교사가 뺀 표현(오탐). 등록 단어·명단 이름에는 적용되지 않는다.
MASK_EXCLUDE_KEY = "mask_exclude"
MASK_EXCLUDE_PICK_KEY = "mask_exclude_pick"
ROSTER_NAMES_KEY = "_roster_mask_names"
ROSTER_NAMES_MAX = 500
# 한 실행에서 제외 선택 위젯은 한 번만 그린다(같은 key 중복 방지). 스크립트가 매 실행 새로 돈다.
_MASK_UI = {"shown": False}


def mask_exclude_words() -> list[str]:
    return [w for w in (st.session_state.get(MASK_EXCLUDE_KEY) or []) if isinstance(w, str)]


def _on_mask_exclude() -> None:
    prev = set(mask_exclude_words())
    new = list(st.session_state.get(MASK_EXCLUDE_PICK_KEY) or [])
    st.session_state[MASK_EXCLUDE_KEY] = new
    # 제외어가 늘면(가리지 않고 보낼 표현이 생기면) 이어받던 위험 신호 확인을 모두 무효로 한다.
    if set(new) - prev:
        reset_risk_ack_ledger()


def render_auto_mask_note(auto_words: list[str]) -> None:
    """이번 작업에서 자동 마스킹된 표현을 교사가 확인하고, 오탐은 제외할 수 있게 한다."""
    if auto_words:
        st.caption("🛡️ 자동 마스킹 적용: " + ", ".join(auto_words))
    exclude = mask_exclude_words()
    if (auto_words or exclude) and not _MASK_UI["shown"]:
        _MASK_UI["shown"] = True
        options = list(dict.fromkeys(list(auto_words or []) + exclude))
        # 위젯 생성 전에 저장된 제외 목록을 값으로 맞춘다(옵션이 바뀌어도 선택 유지).
        st.session_state[MASK_EXCLUDE_PICK_KEY] = [w for w in exclude if w in options]
        st.multiselect(
            "마스킹에서 제외할 단어",
            options,
            key=MASK_EXCLUDE_PICK_KEY,
            on_change=_on_mask_exclude,
            help="자동 탐지가 이름이 아닌 낱말을 잘못 가렸을 때만 고르세요. 고른 표현은 가리지 않고 "
            "그대로 전송되며, 위험 신호가 있으면 전송 전 확인을 받습니다. 사이드바 등록 단어·"
            "올린 명단의 학생 이름은 제외되지 않습니다.",
        )


def register_known_names(names) -> None:
    """명렬표 이름·업로드 파일명에서 학생 이름을 뽑아 이 세션의 마스킹 목록에 항상 넣는다.

    중복 없이 합치고, 이번 실행의 마스킹 맵(mask_map)도 바로 갱신해 같은 실행의 게이트·전송에 적용한다.
    """
    global mask_map
    try:
        found = register_roster_names(list(names or []))
    except Exception:
        return
    if not found:
        return
    cur = [w for w in (st.session_state.get(ROSTER_NAMES_KEY) or []) if isinstance(w, str)]
    new = [w for w in found if w not in cur]
    if new:
        cur = (cur + new)[-ROSTER_NAMES_MAX:]
        st.session_state[ROSTER_NAMES_KEY] = cur
    words = [w for w, _ in mask_map]
    if all(w in words for w in cur):
        return
    mask_map = build_mask_map(merge_mask_words(parse_custom_words(mask_words_raw), cur))


MAJOR_INPUT_LABEL = "학생의 희망 진로/학과 (선택)"


def render_major_input() -> str:
    """희망 진로/학과 입력칸(본문 입력란 근처). key=major — 모드마다 한 곳에서만 그린다.

    전역 major를 이 실행의 값으로 맞춘다(이후 게이트·마스킹 맵·전송이 같은 값을 쓴다).
    """
    global major
    major = st.text_input(
        MAJOR_INPUT_LABEL,
        placeholder="예: 의예과, 컴퓨터공학과, 교육학과 …",
        help="검토 때는 대체 표현 추천에, 초안 쓰기 때는 진로와 이어지는 서술에 씁니다. "
        "보내기 전 이름 등은 다른 입력과 똑같이 가립니다.",
        key="major",
    )
    return major


# ── 🧑‍🎓 새 학생: 다음 학생으로 넘어갈 때 이전 학생 입력·결과만 지운다 ──
NEW_STUDENT_LABEL = "🧑‍🎓 새 학생"
NEW_STUDENT_DONE_KEY = "_new_student_msg"
# 남길 것: 로그인·호출 계량·비용, 보안 누적값(지침 유출 차단·로그인 제한), 명단 이름(항상 가림),
# 학교 프리셋·사용자 금칙어·설정·모델·모드·입력 방식. 나머지(입력·결과·확인 체크·되돌리기 등)는 지운다.
def new_student_keep_keys() -> frozenset:
    # 함수로 둔다: 일부 키 상수(ACT_SEC_CHOICE_KEY·ALT_USAGE_KEY 등)는 아래에서 정의된다.
    return frozenset(set(CLEAR_KEEP_KEYS) | {
        AUTH_STATE_KEY, AUTH_MSG_KEY, AI_KEY_ERROR_FLAG, ALT_USAGE_KEY,
        guideleak.LEAK_COUNT_KEY, ROSTER_NAMES_KEY,
        MODE_KEY, ACT_SEC_CHOICE_KEY, NEIS_ITEM_KEY, LEN_UNIT_KEY,
        PRESET_SCHOOL_KEY, PRESET_BANNED_KEY, PRESET_ITEM_KEY, PRESET_UNIT_KEY, PRESET_TARGET_KEY,
        "custom_words_raw", "auto_mask", "auto_polish", AUTO_EXPAND_KEY,
        "model_choice", "model_name", SCHOOL_GUIDE_TOGGLE_KEY, WORKFILE_CTX_KEY,
        "ignored_words", "seen_guide_hint", "history",
        "review_input_method", "eval_input_method", "activity_input_method",
        "act_sec_import_method", "act_sec_club_type", "dual_draft", "draft_subject",
        "batch_send_preview",
        # 그림 넣기: 업로더 번호(아래에서 +1). 읽기 횟수·중단 표시는 CLEAR_KEEP_KEYS로 남는다.
        # 그림 동의는 남기지 않는다 — 학생마다 한 번 다시 체크.
        IMG_NONCE_KEY,
    })


def new_student_session() -> None:
    """on_click(위젯 생성 전): 이전 학생 입력·결과·위험 확인 체크를 지우고 설정은 남긴다.

    지우기 전에 '가릴 단어'에 적어 둔 이름을 명단 이름(항상 가림)으로 옮겨, 이전 학생 이름이
    새 학생 글에 섞여도 계속 가려지게 한다(마스킹 약화 방지).
    """
    ss = st.session_state
    carried = parse_custom_words(str(ss.get("mask_words_raw") or ""))
    if carried:
        cur = [w for w in (ss.get(ROSTER_NAMES_KEY) or []) if isinstance(w, str)]
        cur = cur + [w for w in carried if w not in cur]
        ss[ROSTER_NAMES_KEY] = cur[-ROSTER_NAMES_MAX:]
    keep = new_student_keep_keys()
    for k in list(ss.keys()):
        if k not in keep:
            del ss[k]
    # 그림·읽은 글·서명·붙여넣기 목록·읽은 글 캐시·동의는 위에서 지워진다. 업로더 key 번호를 바꿔
    # 브라우저에 남은 이전 학생 그림 파일까지 비운다.
    ss[IMG_NONCE_KEY] = int(ss.get(IMG_NONCE_KEY, 0) or 0) + 1
    # 자동 읽기 중단 표시는 오탐일 수 있어 새 학생에서 푼다(읽기 횟수 상한은 그대로 유지).
    ss.pop(AUTO_TX_OFF_KEY, None)
    ss[NEW_STUDENT_DONE_KEY] = True


def render_new_student_button() -> None:
    """모드 선택 바로 아래: 다음 학생으로 넘어가기 버튼 + 지운 뒤 한 줄 안내."""
    st.button(
        NEW_STUDENT_LABEL,
        key="btn_new_student",
        on_click=new_student_session,
        help="이전 학생의 입력·결과·확인 체크를 지우고 다음 학생을 씁니다. 학교 설정·금칙어·모델은 "
        "그대로 둡니다. 적어 둔 '가릴 단어'는 계속 가립니다.",
    )
    if st.session_state.pop(NEW_STUDENT_DONE_KEY, False):
        st.success("🧑‍🎓 새 학생을 쓸 준비가 되었습니다. 이전 학생 이름은 계속 가립니다.")


AUTO_MASK_OFF_WARNING = (
    "⚠️ 자동 마스킹이 꺼져 있습니다. 마스킹 목록에 등록하지 않은 이름·학번·전화번호 등이 "
    "그대로 Gemini API(외부 서버)로 전송될 수 있어, 전송할 때마다 확인을 받습니다."
)


def _render_risk_table(risks: list[dict]) -> None:
    st.dataframe(
        pd.DataFrame(
            [{"구분": r["kind"], "표현": r["text"], "조언": r["advice"]} for r in risks]
        ),
        width="stretch",
        hide_index=True,
    )


# ── 위험 신호 확인 이어받기(단일 학생 흐름 전용) ──
# 같은 학생에서 한 번 확인한 위험 항목(지역명·고유 제목·학교명 의심)은 버튼마다 다시 묻지 않는다.
# 원장은 세션 상태에만 있고(작업 파일·내보내기·이력에 넣지 않음) 표현 원문 대신 세션 비밀값으로
# 키를 건 해시만 담는다. 학생 전환(새 학생·작업 파일 불러오기)·모두 지우기는 세션 키 삭제로 비워지고,
# 자동 마스킹 설정 변경·제외어 추가·가릴 단어(맵) 축소는 아래 지문 검사·콜백이 비운다.
# RISK_ACK_LEDGER_KEY·reset_risk_ack_ledger는 사이드바 위젯 콜백에서 쓰여 위쪽(clear_all_session 옆)에 둔다.
# 이어받기 금지 — 사람·연락처를 직접 가리키는 신호는 본문이 바뀔 때마다 다시 확인한다.
RISK_ACK_NO_INHERIT_KINDS = frozenset({KIND_PHONE, KIND_EMAIL, KIND_RRN, KIND_NAME, KIND_STUDENT_NO})
RISK_ACK_NAME_TIP = (
    "💡 별명·애칭·두 글자 이름·드문 성씨는 자동 탐지가 놓칠 수 있습니다. "
    "사이드바 '가릴 단어'에 등록했는지 한 번 확인해 주세요."
)


def _ledger_hash(salt: bytes, text: str) -> str:
    return hashlib.blake2b(text.encode("utf-8"), key=salt, digest_size=16).hexdigest()


def _risk_ack_ledger(auto_on: bool) -> dict:
    """현재 설정 지문과 맞는 원장을 돌려준다. 맵 축소·제외어 추가·자동 마스킹 변경이면 새로 만든다."""
    ss = st.session_state
    led = ss.get(RISK_ACK_LEDGER_KEY)
    if not isinstance(led, dict) or not isinstance(led.get("salt"), bytes):
        led = None

    def _fp(salt_: bytes) -> tuple[frozenset, frozenset]:
        w_ = frozenset(
            _ledger_hash(salt_, unicodedata.normalize("NFC", w)) for w, _ in (mask_map or [])
        )
        e_ = frozenset(
            _ledger_hash(salt_, unicodedata.normalize("NFC", w)) for w in mask_exclude_words()
        )
        return w_, e_

    if led is not None:
        words, excl = _fp(led["salt"])
        if (
            led.get("auto") != auto_on
            or not led.get("words", frozenset()) <= words  # 맵 축소(확장은 유지)
            or not excl <= led.get("excl", frozenset())  # 제외어 추가(줄이면 더 가리는 쪽이라 유지)
        ):
            led = None
    if led is None:
        # 무효화 때는 비밀값도 새로 뽑는다(이전 해시·서명이 우연히 이어지지 않게).
        led = {"salt": os.urandom(16), "items": set(), "shown_tip": False}
        words, excl = _fp(led["salt"])
    led["auto"], led["words"], led["excl"] = auto_on, words, excl
    ss[RISK_ACK_LEDGER_KEY] = led
    return led


def _risk_item_key(salt: bytes, r: dict) -> str:
    expr = " ".join(unicodedata.normalize("NFC", str(r.get("text") or "")).split())
    return _ledger_hash(salt, f"{r.get('kind')}\x00{expr}")


def _record_risk_ack(ack_key: str, keys: tuple) -> None:
    """확인 체크 on_change: 체크되면 이번 항목을 원장에 넣는다(같은 실행의 다른 게이트도 바로 반영)."""
    led = st.session_state.get(RISK_ACK_LEDGER_KEY)
    if st.session_state.get(ack_key) and isinstance(led, dict):
        led.setdefault("items", set()).update(keys)
        led["shown_tip"] = True  # 이 학생 첫 확인 완료 — 탐지 한계 안내는 더 반복하지 않는다


def render_risk_gate(
    texts: list[str],
    ack_key: str,
    send_map: list[tuple[str, str]] | None = None,
    preview: bool = False,
    inherit: bool = False,
) -> bool:
    """모든 Gemini 전송 경로의 공통 개인정보 게이트. True면 전송(버튼 활성)을 허용한다.

    texts: 이번 버튼이 실제로 보낼 본문들(마스킹 전이어도, 후여도 된다).
    send_map: 그 전송에 쓰일 마스킹 맵. 없으면 texts+사이드바 진로로 새로 만든다.
    마스킹을 적용한 '실제 전송 텍스트'에서 scan_identifying_risks로 식별 위험 신호를 찾고,
    위험 신호가 있거나 자동 마스킹이 꺼져 있으면 ack_key 체크박스를 체크해야 True.
    본문(마스킹 후)이 바뀌면 이전 확인은 무효가 된다. preview=True면 전송 텍스트 미리보기를 함께 보인다.
    inherit=True(단일 학생 흐름만): 자동 마스킹이 켜져 있으면 이 학생에서 이미 확인한 위험 항목
    (이어받기 허용 kind)은 다시 묻지 않고 새 항목만 묻는다. 일괄 경로는 False(기존 동작).
    """
    texts = [t for t in texts if t and t.strip()]
    if not texts:
        return True
    if send_map is None:
        send_map, send_auto = masked_ctx(texts + [major])
    else:
        send_auto = []
    words = [w for w, _ in send_map]

    def _scan():
        masked_ = [apply_mask(t, send_map) for t in texts]
        risks_ = [r for m in masked_ for r in scan_identifying_risks(m, words)]
        return masked_, risks_

    # (본문, 마스킹 맵) 서명으로 메모 — 반 전체 본문을 rerun마다 다시 훑지 않는다.
    masked, risks = memo("risk_scan", (texts, [list(p) for p in send_map]), _scan)
    auto_off = not st.session_state.get("auto_mask", True)

    # 이어받기: 자동 마스킹 켜짐 + 단일 학생 흐름일 때만. 판단은 항상 위 실제 전송본 스캔 결과로 한다.
    inherit_on = bool(inherit) and not auto_off
    all_risks = risks
    inherited = 0
    led = None
    ack_items: tuple = ()
    if inherit_on:
        led = _risk_ack_ledger(True)
        salt, known = led["salt"], led["items"]
        keyed = [(r, _risk_item_key(salt, r)) for r in risks]
        risks = [r for r, k in keyed if r["kind"] in RISK_ACK_NO_INHERIT_KINDS or k not in known]
        inherited = len(all_risks) - len(risks)
        ack_items = tuple(
            sorted({k for r, k in keyed if r["kind"] not in RISK_ACK_NO_INHERIT_KINDS})
        )
    elif inherit and auto_off:
        # 자동 마스킹 꺼짐: 이어받기 없이 매번 본문 서명으로 확인(원장도 무효화).
        reset_risk_ack_ledger()
    inherit_note = (
        f"✅ 이 학생에서 이미 확인한 위험 신호 {inherited}건은 다시 묻지 않습니다."
        if inherited
        else ""
    )

    if preview:
        label = "📤 실제로 전송되는 텍스트(마스킹 적용 후)"
        if risks:
            label += f" — ⚠️ 위험 신호 {len(risks)}건"
        joined = "\n\n".join(masked)
        with st.expander(label, expanded=False):
            render_auto_mask_note(send_auto)
            st.text(joined[:3000] + ("…" if len(joined) > 3000 else ""))
            if risks:
                _render_risk_table(risks)
            elif not inherited:
                st.caption("✅ 학생·학교를 특정할 만한 위험 신호를 찾지 못했습니다.")
            if inherit_note:
                st.caption(inherit_note)

    if not risks and not auto_off:
        if inherit_note and not preview:
            st.caption(inherit_note)
        return True

    # 본문이 바뀌면 이전 확인은 무효 — 위젯 생성 전에 체크 값을 지운다.
    # 이어받기 경로는 원장 세대(비밀값)도 서명에 넣는다 — 원장이 무효화되면 같은 본문이어도 다시 확인.
    # (물을 항목 목록 자체는 넣지 않는다: 체크하는 순간 항목이 원장으로 옮겨 가 서명이 바뀌면
    #  방금 한 체크가 풀린다. 새 항목은 본문 변경(=서명 변경)으로만 생긴다.)
    if inherit_on:
        sig = hash((tuple(masked), auto_off, led["salt"]))
    else:
        sig = hash((tuple(masked), auto_off))
    sig_key = f"{ack_key}_sig"
    if st.session_state.get(sig_key) != sig:
        st.session_state.pop(ack_key, None)
        st.session_state[sig_key] = sig
    if auto_off:
        st.warning(AUTO_MASK_OFF_WARNING)
    if risks:
        kinds = ", ".join(dict.fromkeys(r["kind"] for r in risks))
        where = "위 미리보기에서" if preview else "아래에서"
        st.warning(
            f"⚠️ 학생을 알아볼 수 있는 단어가 **{len(risks)}개** 있어요(이름·학교 등 — {kinds}). "
            f"{where} 확인하세요. 필요하면 가릴 단어에 넣으세요."
        )
        if not preview:
            with st.expander(f"⚠️ 위험 신호 {len(risks)}건 보기", expanded=False):
                _render_risk_table(risks)
    if inherit_note:
        st.caption(inherit_note)
    if not inherit_on:
        return st.checkbox(RISK_ACK_LABEL, key=ack_key)
    # 탐지 한계(별명·두 글자 이름 등)는 체크로 못 막는다 — 학생별 첫 확인 때 한 줄 안내.
    if not led.get("shown_tip"):
        st.caption(RISK_ACK_NAME_TIP)
    ok = st.checkbox(
        RISK_ACK_LABEL,
        key=ack_key,
        on_change=_record_risk_ack,
        args=(ack_key, ack_items),
    )
    if ok:
        led["items"].update(ack_items)
        led["shown_tip"] = True
    return ok


def render_send_preview(text: str) -> bool:
    """단일 검토 실행 전 '실제 전송 텍스트(마스킹 후)'와 식별 위험 신호를 보여 준다.

    공통 게이트(render_risk_gate)의 미리보기 모드. 확인 체크박스 key는 'risk_ack'.
    """
    return render_risk_gate([text], "risk_ack", preview=True, inherit=True)


def summarize_batch_send(items: list[tuple[str, str]]) -> tuple[list[dict], list[tuple[str, str]]]:
    """일괄 전송 대상 (이름, 본문) 목록의 마스킹 후 본문과 학생별 위험 신호 건수를 만든다."""
    send_map, _ = masked_ctx([t for _, t in items] + [major])
    words = [w for w, _ in send_map]

    def _build():
        rows_, masked_items_ = [], []
        for name, text in items:
            masked = apply_mask(text or "", send_map)
            risks = scan_identifying_risks(masked, words) if masked.strip() else []
            rows_.append(
                {
                    "학생": name,
                    "위험 신호": len(risks),
                    "구분": ", ".join(dict.fromkeys(r["kind"] for r in risks)),
                }
            )
            masked_items_.append((name, masked))
        return rows_, masked_items_

    return memo(
        "batch_send", ([list(x) for x in items], [list(p) for p in send_map]), _build
    )


def render_batch_send_preview(loader, ack_key: str) -> bool:
    """일괄 모드(명렬표·여러 파일) 전송 전 게이트: 위험 신호 확인 + (선택) 학생별 미리보기.

    loader()는 [(이름, 본문)]을 돌려준다(파일 해석은 세션 캐시로 한 번만). 위험 신호가 있거나
    자동 마스킹이 꺼져 있으면 공통 게이트(render_risk_gate)의 확인 체크가 있어야 True.
    """
    st.caption(
        "🛡️ 일괄 모드도 전송 직전 마스킹(등록 단어·자동 탐지)이 적용됩니다. "
        "학생별 전송 텍스트와 위험 신호를 보려면 아래를 켜세요."
    )
    try:
        items = loader()
    except Exception as e:
        st.warning(f"⚠️ 전송 전 점검을 만들지 못했습니다: {safe_error(e)}")
        items = []
    rows, masked_items = summarize_batch_send(items)
    if st.toggle("📤 일괄 전송 텍스트·위험 신호 미리보기", key="batch_send_preview"):
        total = sum(r["위험 신호"] for r in rows)
        flagged = sum(1 for r in rows if r["위험 신호"])
        if total:
            st.caption(f"⚠️ 위험 신호 총 **{total}건**(학생 {flagged}명).")
        else:
            st.caption("✅ 학생·학교를 특정할 만한 위험 신호를 찾지 못했습니다.")
        st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
        with st.expander("마스킹 적용 후 전송 텍스트 (학생별 앞부분)"):
            for name, masked in masked_items[:30]:
                st.text(f"[{name}] " + masked[:300] + ("…" if len(masked) > 300 else ""))
    return render_risk_gate([t for _, t in items], ack_key)


def read_uploaded_cached(f) -> str:
    """업로드 파일 텍스트를 이 세션 안에서만 캐시해 rerun마다 다시 해석하지 않는다.

    서버 전역 캐시(st.cache_data)는 다른 사용자와 공유될 수 있어 쓰지 않는다.
    '모두 지우기'(clear_all_session)로 함께 지워진다. 해석 실패는 캐시하지 않는다.
    """
    cache = st.session_state.setdefault(UPLOAD_TEXT_CACHE_KEY, {})
    key = (getattr(f, "file_id", None) or f.name, f.size)
    if key not in cache:
        if len(cache) >= 60:
            cache.clear()
        cache[key] = read_uploaded_file(f)
    return cache[key]


def load_files_safely(files) -> list[tuple[str, str]]:
    """게이트용: (이름, 본문) 목록. 읽지 못한 파일은 건너뛴다(실행 시 오류로 따로 표시됨)."""
    out = []
    for f, stem in zip(files, unique_names([file_stem(x.name) for x in files])):
        try:
            out.append((stem, cap_text(read_uploaded_cached(f), MAX_TEXT_CHARS)[0]))
        except Exception:
            continue
    return out


# ──────────────────────────────────────────────
# 입력·비용 상한 (과도한 입력으로 인한 비용·지연 방지)
# ──────────────────────────────────────────────
MAX_TEXT_CHARS = 30_000  # 본문 1건 최대 글자 수(넘으면 경고 후 앞부분만 사용)
MAX_UPLOAD_FILES = 40  # 업로더 한 번에 처리할 최대 파일 수
MAX_BATCH = 60  # 일괄 처리 최대 학생 수(명렬표·엑셀 포함)
MAX_TABLE_ROWS = 1_000  # 명렬표·엑셀 자기평가서에서 읽을 최대 행 수
TABLE_CACHE_KEY = "_table_cache"


def limit_files(files, what: str) -> list:
    """업로드 파일 수 상한. 넘으면 경고하고 앞쪽 MAX_UPLOAD_FILES개만 쓴다."""
    files = list(files or [])
    if len(files) > MAX_UPLOAD_FILES:
        st.warning(
            f"⚠️ {what} 파일이 {len(files)}개입니다. 한 번에 최대 {MAX_UPLOAD_FILES}개까지만 "
            f"처리하므로 앞쪽 {MAX_UPLOAD_FILES}개만 사용합니다. 나머지는 나눠서 올려 주세요."
        )
        return files[:MAX_UPLOAD_FILES]
    return files


def limit_entries(entries: list, what: str) -> list:
    """일괄 처리 학생 수 상한. 넘으면 경고하고 앞쪽 MAX_BATCH명만 처리한다."""
    entries = list(entries or [])
    if len(entries) > MAX_BATCH:
        st.warning(
            f"⚠️ {what} {len(entries)}명 중 앞쪽 {MAX_BATCH}명만 처리합니다"
            f"(한 번에 최대 {MAX_BATCH}명). 나머지는 나눠서 실행해 주세요."
        )
        return entries[:MAX_BATCH]
    return entries


def take_text(text, what: str) -> str:
    """파일에서 읽은 본문 1건: 인코딩 대체(lossy) 경고 + 글자 수 상한 경고·자르기."""
    if getattr(text, "lossy", False):
        st.warning(
            f"⚠️ {what}의 일부 글자를 읽지 못해 '�'로 바꿨습니다(인코딩 문제). "
            "원본을 UTF-8로 저장해 다시 올리거나 결과를 꼭 확인해 주세요."
        )
    capped, cut = cap_text(text, MAX_TEXT_CHARS)
    if cut:
        st.warning(
            f"⚠️ {what}이(가) {len(text):,}자로 너무 깁니다. 앞쪽 {MAX_TEXT_CHARS:,}자만 사용합니다."
        )
    return capped


def prepare_batch_inputs(inputs: list[tuple[str, str, str, str]], what: str) -> list:
    """일괄 입력 (이름, 본문, 오류, 진로): 인원 상한·글자 수 상한·인코딩 경고를 한 번에 적용."""
    inputs = limit_entries(inputs, what)
    out, lossy, cut = [], [], []
    for name, text, err, m in inputs:
        if getattr(text, "lossy", False):
            lossy.append(name)
        capped, was_cut = cap_text(text, MAX_TEXT_CHARS)
        if was_cut:
            cut.append(name)
        out.append((name, capped, err, m))
    if lossy:
        st.warning(
            "⚠️ 일부 글자를 읽지 못해 '�'로 바꾼 파일(인코딩 문제): " + ", ".join(lossy[:10])
            + (" 외" if len(lossy) > 10 else "")
        )
    if cut:
        st.warning(
            f"⚠️ {MAX_TEXT_CHARS:,}자를 넘어 앞부분만 사용한 학생: " + ", ".join(cut[:10])
            + (" 외" if len(cut) > 10 else "")
        )
    return out


def read_table_cached(f):
    """명렬표·엑셀 자기평가서를 DataFrame으로 읽어 세션에 캐시한다(파일명·크기·SHA-256 기준).

    rerun마다 엑셀을 다시 해석하지 않는다. 최대 MAX_TABLE_ROWS행만 읽고, 넘으면 (df, True).
    """
    raw = f.getvalue()
    key = (f.name, f.size, hashlib.sha256(raw).hexdigest())
    cache = st.session_state.setdefault(TABLE_CACHE_KEY, {})
    if key not in cache:
        if len(cache) >= 4:
            cache.clear()
        nrows = MAX_TABLE_ROWS + 1
        if f.name.lower().endswith(".csv"):
            try:
                df = pd.read_csv(io.BytesIO(raw), encoding="utf-8", nrows=nrows)
            except UnicodeDecodeError:
                df = pd.read_csv(io.BytesIO(raw), encoding="cp949", nrows=nrows)
        else:
            from core.parsing import check_xlsx_bytes

            check_xlsx_bytes(raw)  # 압축 폭탄(ZIP 엔트리 수·해제 합계·압축률) 사전 차단
            df = pd.read_excel(io.BytesIO(raw), nrows=nrows)
        from core.parsing import check_table_columns

        check_table_columns(df)  # 열 수 상한(MAX_TABLE_COLS)
        truncated = len(df) > MAX_TABLE_ROWS
        if truncated:
            df = df.head(MAX_TABLE_ROWS)
        df.attrs["lp_sig"] = key[2]  # parse 결과 메모용 서명
        cache[key] = (df, truncated)
    df, truncated = cache[key]
    if truncated:
        st.warning(f"⚠️ 표가 {MAX_TABLE_ROWS:,}행을 넘어 앞쪽 {MAX_TABLE_ROWS:,}행만 읽었습니다.")
    return df


def _df_sig(df) -> str:
    sig = getattr(df, "attrs", {}).get("lp_sig")
    return sig or text_sig(df.to_csv(index=False))


def roster_entries_cached(df, name_col, text_col, major_col) -> list:
    """parse_roster_table 결과 세션 메모(rerun마다 표 전체를 다시 훑지 않음)."""
    return memo(
        "roster_entries",
        (_df_sig(df), str(name_col), str(text_col), str(major_col)),
        lambda: parse_roster_table(df, name_col, text_col, major_col),
    )


def eval_entries_cached(df, name_col, content_cols, major_col) -> list:
    """parse_eval_table 결과 세션 메모."""
    return memo(
        "eval_entries",
        (_df_sig(df), str(name_col), [str(c) for c in content_cols or []], str(major_col)),
        lambda: parse_eval_table(df, name_col, content_cols, major_col),
    )


def eval_entries_notes_cached(df, name_col, content_cols, major_col, notes_col) -> list:
    """parse_eval_table_with_notes 결과 세션 메모 — (이름, 자기평가, 진로, 관찰 메모)."""
    return memo(
        "eval_entries_notes",
        (
            _df_sig(df),
            str(name_col),
            [str(c) for c in content_cols or []],
            str(major_col),
            str(notes_col),
        ),
        lambda: parse_eval_table_with_notes(df, name_col, content_cols, major_col, notes_col),
    )


def eval_prev_years_cached(df, name_col, content_cols, notes_col, prev_col) -> list[str]:
    """학생별 작년 세특(eval_entries_notes_cached와 같은 순서). prev_col이 없으면 빈 문자열 목록."""
    return memo(
        "eval_prev_years",
        (_df_sig(df), str(name_col), [str(c) for c in content_cols or []], str(notes_col), str(prev_col)),
        lambda: prev_year_column_values(df, name_col, content_cols, notes_col, prev_col),
    )


# ──────────────────────────────────────────────
# 창의적 체험활동(자율·자치/동아리/진로)·행동특성 초안 (모드 2 '작성 영역')
# 'NEIS 항목'(neis_item, 세션 상태)이 단일 기준이다. 본문 '작성 영역' 선택은 그 값을 바꾸고,
# 매 실행 neis_item에서 다시 계산되므로 두 선택이 어긋나지 않는다.
# ──────────────────────────────────────────────
SETEUK_CHOICE = "교과 세특"
ACT_SEC_CHOICES = (SETEUK_CHOICE,) + tuple(s.name for s in ACTIVITY_SECTIONS.values())
ACT_SEC_CHOICE_KEY = "act_sec_choice"
# 작성 영역 카드 설명(이모지는 captions에만 — 옵션 문자열은 그대로)
_ACT_SEC_ICONS = {"autonomy": "🏫", "club": "🎨", "career": "🧭", "behavior": "🧑"}
ACT_SEC_CAPTIONS = (f"📘 NEIS {NEIS_ITEM_LIMITS['subject'][0]:,}자",) + tuple(
    f"{_ACT_SEC_ICONS.get(k, '📝')} NEIS {s.limit_chars:,}자" for k, s in ACTIVITY_SECTIONS.items()
)
ACT_SEC_IMPORT_KEY = "act_sec_import_text"
_MD_SPECIAL_RE = re.compile(r"([\\`*_\[\]#<>|~])")


def _md_escape(s: str) -> str:
    """st.markdown에 넣을 동적 문구의 마크다운 기호를 이스케이프한다."""
    return _MD_SPECIAL_RE.sub(r"\\\1", str(s or ""))


def activity_section_key(item: str | None) -> str | None:
    """NEIS 항목 라벨 → core.activities 섹션 key. 세특·제한 없음은 None."""
    try:
        return get_activity_section(item or "").key
    except KeyError:
        return None


def neis_item_for_section(sec_key: str | None, current: str | None) -> str:
    """작성 영역 → NEIS 항목 라벨. 세특을 고르면 '제한 없음'은 그대로 둔다."""
    if sec_key is None:
        if current in NEIS_LIMITS and activity_section_key(current) is None:
            return current
        return next(k for k in NEIS_LIMITS if k.startswith("세특"))
    return next(k for k in NEIS_LIMITS if activity_section_key(k) == sec_key)


def _on_act_sec_choice() -> None:
    """본문 '작성 영역' 선택 → NEIS 항목(neis_item) 동기화 (위젯 생성 전 콜백)."""
    choice = st.session_state.get(ACT_SEC_CHOICE_KEY)
    sec_key = None if choice == SETEUK_CHOICE else get_activity_section(choice).key
    st.session_state["neis_item"] = neis_item_for_section(
        sec_key, st.session_state.get("neis_item")
    )


def render_draft_section_chooser() -> str | None:
    """모드 2 맨 위 '작성 영역' 선택 + 분량 기준. 반환: 창체·행특 섹션 key, 교과 세특이면 None.

    작성 영역이 곧 생기부 항목(NEIS 글자 수 제한)이므로 모드 2에는 별도 항목 선택을 두지 않는다.
    """
    sec_key = activity_section_key(neis_item)
    st.session_state[ACT_SEC_CHOICE_KEY] = (
        SETEUK_CHOICE if sec_key is None else ACTIVITY_SECTIONS[sec_key].name
    )
    with st.container(key="lp_cards_act_sec"):
        st.radio(
            "작성 영역",
            ACT_SEC_CHOICES,
            captions=list(ACT_SEC_CAPTIONS),
            horizontal=True,
            key=ACT_SEC_CHOICE_KEY,
            on_change=_on_act_sec_choice,
            help="고른 영역의 NEIS 글자 수 제한으로 분량을 판정합니다(검토 화면의 '생기부 항목'과 연동). "
            f"{NEIS_LIMITS_NOTE}.",
        )
    c_unit, _c_gap = st.columns([2, 3])
    with c_unit:
        with st.container(key="lp_seg_len_unit"):
            _render_len_unit_radio()
    st.caption(limit_caption())
    return sec_key


def render_forbidden_panel(sec_key: str, expanded: bool = False) -> None:
    """'이 영역에서 쓰면 안 되는 것' 접힌 패널 (근거 쪽수 포함)."""
    hints = forbidden_hints(sec_key)
    with st.expander(f"🚫 이 영역에서 쓰면 안 되는 것 ({len(hints)}가지)", expanded=expanded):
        st.caption(
            "2026 기재요령 근거 쪽수를 함께 적었습니다. '추론'은 원문 직접 규정이 아니라 취지에서 "
            "판단한 항목입니다. AI 생성 때 이 목록을 그대로 지시하고, 생성 후 규칙 검사로 한 번 더 거릅니다."
        )
        st.markdown("\n".join(f"- {_md_escape(h)}" for h in hints))


def _act_insert_memo(target_key: str) -> None:
    """가져온 활동 메모를 대상 입력란 아래에 덧붙인다 (on_click — 위젯 생성 전 실행)."""
    memo = (st.session_state.get(ACT_SEC_IMPORT_KEY) or "").strip()
    if not memo:
        return
    cur = (st.session_state.get(target_key) or "").strip()
    st.session_state[target_key] = f"{cur}\n\n{memo}" if cur else memo


def render_activity_import(target_key: str, target_label: str) -> None:
    """파일·이미지에서 활동 메모를 읽어 '{target_label}' 칸에 넣는다 (AI 요약 없음)."""
    with st.expander("📄 파일·이미지에서 활동 메모 가져오기 (선택)", expanded=False):
        method = st.radio(
            "자료 형식",
            [EVAL_FILE_METHOD, EVAL_IMAGE_METHOD],
            horizontal=True,
            key="act_sec_import_method",
            help="파일: PDF·한글·워드·텍스트 / 화면 캡처·사진: 캡처·사진·스캔본",
        )
        text = ""
        if method == EVAL_IMAGE_METHOD:
            text = render_image_input(
                api_key, prefix="act_sec_img_", what="활동 기록", run_label="칸에 넣기"
            )
        else:
            f = st.file_uploader(
                "활동 기록 파일 (PDF·한글·워드·텍스트)",
            type=["pdf", "hwp", "hwpx", "docx", "txt"],
            key="act_sec_import_file",
            )
            if f is not None:
                try:
                    with st.spinner("파일에서 글자를 읽는 중…"):
                        text = read_uploaded_cached(f)
                except Exception as e:
                    st.warning(f"⚠️ 파일에서 텍스트를 읽지 못했습니다: {safe_error(e)}")
                if text.strip():
                    st.text(text[:1500] + ("…" if len(text) > 1500 else ""))
        st.session_state[ACT_SEC_IMPORT_KEY] = (text or "").strip()[:4000]
        st.button(
            f"⬇️ 읽은 내용을 '{target_label}' 칸에 넣기",
            key="act_sec_import_insert",
            disabled=not st.session_state[ACT_SEC_IMPORT_KEY],
            width="stretch",
            on_click=_act_insert_memo,
            args=(target_key,),
        )


def _act_limit(sec, club_type: str) -> tuple[int, str]:
    """(실제 글자 한도, 입력 불가 사유). 정규 외 학교스포츠클럽이면 (0, 사유)."""
    try:
        return effective_limit_chars(sec, {"club_type": club_type}), ""
    except ActivityNotAllowed as e:
        return 0, str(e)


FACT_LOCK_UI_NOTE = "🔒 입력에 없는 내용은 지어내지 않도록 했어요 — 그래도 꼭 사실과 맞는지 확인하세요."


def render_fact_lock_note() -> None:
    """초안 결과 근처 '사실 고정' 안내 한 줄(교사 확인 안내는 약화하지 않고 덧붙임)."""
    st.caption(FACT_LOCK_UI_NOTE)


def render_polish_note(note: str) -> None:
    """자동·수동 'AI 티 줄이기' 결과 한 줄 안내."""
    if note:
        icon = "✍️" if "적용됨" in note else "ℹ️"
        st.caption(
            f"{icon} {defang_md(note)} — 사실·숫자·분량·종결 검증을 통과한 경우에만 바꿉니다"
            f"(최종 확인은 교사). {POLISH_POLICY_NOTE}"
        )


def render_ungrounded_modifiers(draft: str, source_values) -> int:
    """교사 확인 항목: 초안에 있으나 입력 자료에는 없는 평가 부사·수식어(고정 어휘). 찾은 수를 돌려준다."""
    src = "\n".join(v for v in (source_values or []) if isinstance(v, str))
    mods = ungrounded_modifiers(draft or "", src)
    if mods:
        st.warning(
            "🔎 입력에 없는 수식어: " + ", ".join(f"「{safe_md(w)}」" for w in mods[:8])
            + " — 입력 자료에 근거가 없으면 지우세요(교사 확인)."
        )
    return len(mods)


def render_ending_variety(draft: str) -> int:
    """고칠 곳: 같은 끝말이 연달아 나오거나 한 끝말에 몰림(로컬 검사). 찾으면 1을 돌려준다."""
    why = ending_variety_reason(draft or "")
    if why:
        st.warning(
            f"✍️ 문장 끝말이 단조로워요: {safe_md(why)} — 일부 문장은 다른 끝말로 맺거나 "
            f"두 문장을 '~하고', '~하며'로 이어 주세요('{POLISH_BUTTON_LABEL}' 버튼으로도 고칠 수 있어요)."
        )
    return int(bool(why)) + render_list_style(draft)


def render_list_style(draft: str) -> int:
    """고칠 곳: '~함. ~함. ~함.'처럼 짧은 문장만 늘어놓은 글(로컬 검사). 찾으면 1을 돌려준다."""
    f = next(
        (x for x in ai_tell_report(draft or "")["findings"] if x["kind"] == "list_style"), None
    )
    if f:
        st.warning(
            f"🔗 짧은 문장이 줄줄이 나열돼 있어요({safe_md(f['detail'])}) — {f['hint']}. "
            f"'{POLISH_BUTTON_LABEL}' 버튼을 누르면 사실은 그대로 두고 이어 줍니다."
        )
    return int(bool(f))


def render_polish_button(
    state_key: str,
    limit_chars: int | None,
    widget_key: str,
    clear_keys: tuple[str, ...] = (),
    base: list[tuple[str, str]] | None = None,
    extra_texts: list[str] | None = None,
    guide_mode: str | None = None,
    text: str | None = None,
    on_apply=None,
) -> None:
    """현재 본문(state_key)에 '🔗 문장 이어 다듬기'(polish_natural)를 수동 실행한다.

    공통 게이트(render_risk_gate)·마스킹 전송·되돌리기(push_undo)·실행 상태 안내를 다른 전송 경로와 같게 쓴다.
    base·extra_texts: 생성 때 맵·원자료(탐지 전용) — 생성 때 잡힌 이름이 본문에 1번만 남아도 가린다.
    text·on_apply: 본문이 세션 키가 아닌 곳(일괄 초안 항목)에 있을 때 — 본문을 직접 받고, 바뀌면
    on_apply(이전 본문, 새 본문)를 부른다(되돌리기 보관도 호출부 몫).
    """
    current = (st.session_state.get(state_key, "") if text is None else text) or ""
    if not current.strip():
        return
    note_key = f"{widget_key}_polish_note"
    pmap, _pauto = masked_ctx([current, major] + list(extra_texts or []), base=base)
    pok = render_risk_gate([current], f"{widget_key}_polish_risk_ack", pmap, inherit=True)
    if st.button(
        POLISH_BUTTON_LABEL,
        key=f"{widget_key}_polish",
        width="stretch",
        disabled=not pok,
        help=POLISH_BUTTON_HELP,
    ):
        if not api_key.strip():
            st.warning(f"⚠️ {AI_OFF_MESSAGE}")
        else:
            try:
                with st.spinner(f"문장 다듬는 중… ({AI_MODEL})"):
                    res = polish_natural(
                        current,
                        api_key,
                        limit_chars=limit_chars or None,
                        custom_words=custom_words,
                        mask_map=pmap,
                        **({"guide_mode": guide_mode} if guide_mode else {}),
                    )
                note_ai_ok()
            except Exception as e:
                st.error(ai_fail_text(e))
            else:
                st.session_state[note_key] = res["note"]
                if res["changed"]:
                    if on_apply is not None:
                        on_apply(current, res["text"])
                    else:
                        push_undo(state_key, current)
                        st.session_state[state_key] = res["text"]
                    for k in clear_keys:
                        st.session_state.pop(k, None)
                    record_history("문장 이어 다듬기", res["text"])
                    st.rerun()
    render_action_status(api_key, gate_ok=pok)
    render_polish_note(st.session_state.get(note_key, ""))


BATCH_POLISH_PREV = "manual_polish_prev"  # 일괄 초안 항목: 수동 다듬기 직전 본문(되돌리기용, 저장 안 함)


def _undo_batch_polish(name: str) -> None:
    """일괄 초안 항목 되돌리기 on_click: 수동 다듬기 직전 본문으로 돌린다."""
    for x in st.session_state.get("batch_drafts") or []:
        if isinstance(x, dict) and x.get("name") == name and x.get(BATCH_POLISH_PREV):
            x["draft"] = x.pop(BATCH_POLISH_PREV)
            record_history(f"되돌리기: {name} 초안", "")


def render_batch_polish(
    b: dict, limit_chars: int | None, base: list[tuple[str, str]] | None, extra_texts: list[str]
) -> None:
    """일괄 초안 한 학생 항목에 '🔗 문장 이어 다듬기' 버튼(+되돌리기)을 붙인다."""

    def _apply(old: str, new: str) -> None:
        b[BATCH_POLISH_PREV] = old
        b["draft"] = new

    render_polish_button(
        f"batch_{b['name']}",
        limit_chars or None,
        f"batch_pol_{b['name']}",
        base=base,
        extra_texts=[t for t in extra_texts if t],
        guide_mode=schoolguide.mode_for_category(str(st.session_state.get(NEIS_ITEM_KEY) or "")),
        text=b.get("draft") or "",
        on_apply=_apply,
    )
    if b.get(BATCH_POLISH_PREV):
        st.button(
            "↩️ 되돌리기",
            key=f"batch_pol_undo_{b['name']}",
            help="문장 이어 다듬기 전 초안으로 되돌립니다.",
            on_click=_undo_batch_polish,
            args=(b["name"],),
        )


def _review_guide_kw() -> dict:
    """검토 모드 수정본·대안: 생기부 항목(행특·창체 등)에 맞는 본교 지침 모드. 항목이 없으면 {}."""
    item = str(st.session_state.get(NEIS_ITEM_KEY) or "")
    if not item or "제한 없음" in item:
        return {}
    return {"guide_mode": schoolguide.mode_for_category(item)}


def _guide_on_now() -> bool:
    """이 세션에서 본교 지침 반영이 켜져 있는지(화면 점검용 — AI 호출 문맥 밖)."""
    return bool(GUIDE_CTX is not None and GUIDE_CTX.enabled and schoolguide.is_available())


def render_school_checks(chk: dict) -> None:
    """본교 결정 위반·표기 문제·임원 표기 경고(check_draft·check_seteuk 결과)."""
    school = chk.get("school") or []
    if school:
        st.warning(
            "🏫 본교 지침 점검: "
            + ", ".join(f"「{safe_md(f['word'])}」 {safe_md(f['reason'])}" for f in school[:6])
        )
    fmt = chk.get("format") or []
    if fmt:
        st.warning(
            f"✍️ 표기 점검: 특수문자·물결표·영문 {len(fmt)}곳 — "
            + ", ".join(dict.fromkeys(f"「{safe_md(f['word'])}」" for f in fmt[:8]))
        )
    for w in chk.get("warnings") or []:
        st.caption(f"🧑‍🏫 {safe_md(w)}")


def render_activity_check(
    sec, draft: str, club_type: str, inputs: dict | None = None, *, ai_tell: bool = True
) -> int:
    """생성·편집된 초안 점검: 분량(글자·NEIS 바이트), 기재 금지(오류 리포트), 개조식 종결, AI 티.

    돌려주는 값 = 고칠 곳 수(금지 표현·본교 위반·표기·종결·한도 초과·근거 없는 수식어 — 신호등용).
    ai_tell=False면 AI 티 점검 펼침은 그리지 않는다(호출한 곳이 '더 고치기'에 따로 둔다).
    """
    words = list(custom_words) + [w for w, _ in mask_map]
    chk_inputs = {**(inputs or {}), "club_type": club_type}
    try:
        chk = check_activity_draft(sec.key, draft, chk_inputs, words, guide_active=_guide_on_now())
    except ActivityNotAllowed as e:
        st.error(f"🚫 {e}")
        return 1
    render_school_checks(chk)
    by_bytes = sidebar_uses_bytes()
    c1, c2, c3 = st.columns(3)
    c1.metric("글자 수 (공백 포함)", f"{chk['chars']:,} / {chk['limit_chars']:,}자")
    c2.metric("NEIS 바이트", f"{chk['bytes']:,} / {chk['limit_bytes']:,}B")
    c3.metric("개조식 아닌 종결", f"{len(chk['style_endings'])}곳")
    over = chk["over_limit"] if by_bytes else chk["chars"] > chk["limit_chars"]
    unit = "NEIS 바이트" if by_bytes else "글자 수"
    if over:
        st.error(f"🚨 {sec.name} 한도 초과({unit} 기준) — 아래 📏 분량 조절로 줄이세요.")
    else:
        st.success(f"✅ {sec.name} 한도 이내({unit} 기준)")
    if chk["style_endings"]:
        ex = ", ".join(f"「{safe_md(i['word'])}」" for i in chk["style_endings"][:5])
        st.warning(
            f"✍️ 개조식 종결 점검: 명사형(~함·~임)이 아닌 종결 {len(chk['style_endings'])}곳 — {ex}"
        )
    else:
        st.caption("✅ 개조식 종결 점검: 모든 문장이 명사형으로 끝납니다.")
    if chk["findings"]:
        st.warning(
            f"⚠️ 기재 금지 의심 표현 {len(chk['findings'])}건: "
            + ", ".join(f"「{safe_md(f['word'])}」" for f in chk["findings"][:8])
            + " — 아래 오류 리포트의 판정·근거를 보고 고쳐 주세요."
        )
    render_issue_report(draft, chk["findings"], [], None, set(), f"act_sec_{sec.key}")
    pfx_in = f"act_sec_in_{sec.key}_"
    n_mods = render_ungrounded_modifiers(
        draft,
        [v for k, v in st.session_state.items() if str(k).startswith(pfx_in)]
        + [supp_grounds(f"act_sec_{sec.key}")],
    )
    n_fix = (
        len(chk["findings"])
        + len(chk.get("school") or [])
        + len(chk.get("format") or [])
        + len(chk["style_endings"])
        + int(bool(over))
        + n_mods
        + render_ending_variety(draft)
    )
    if ai_tell:
        render_activity_ai_tell(sec, draft, inputs)
    return n_fix


def render_activity_ai_tell(sec, draft: str, inputs: dict | None = None, summary=None) -> None:
    """창체·행특 초안의 AI 티 점검(참고) 펼침 — 이 컴퓨터에서 계산만 한다."""
    # 입력 칸 라벨별 원문(입력 복붙 점검)과 합친 원문(진로 맺음·근거 없는 수식어 판단).
    fields = getattr(sec, "inputs", ()) or ()
    act_sources = {
        f.label: str((inputs or {}).get(f.key) or "")
        for f in fields
        if str((inputs or {}).get(f.key) or "").strip()
    }
    render_ai_tell_panel(
        draft,
        getattr(sec, "category", None),
        source="\n".join(
            [v for v in (inputs or {}).values() if isinstance(v, str) and v.strip()]
            + [t for t in (supp_grounds(f"act_sec_{sec.key}"),) if t]
        ),
        sources=act_sources,
        major=major,
        summary=summary,
    )


def render_ai_tell_panel(
    draft: str,
    category: str | None = None,
    *,
    source: str | None = None,
    sources: dict[str, str] | None = None,
    major: str | None = None,
    summary=None,
) -> None:
    """AI 티 점검(참고) 펼침. 입력 원문·진로를 주면 입력 복붙·진로 맺음·근거 없는 수식어까지 본다.

    모두 이 컴퓨터에서 계산만 한다(전송·저장 없음) — 마스킹과 무관하게 원문을 써도 밖으로 나가지 않는다.
    summary(컨테이너)를 주면 등급·점수 한 줄을 거기에도 쓴다('더 고치기'를 펼치지 않아도 보이게).
    """
    rep = ai_tell_report(
        draft,
        category or None,
        source=source or None,
        sources={k: v for k, v in (sources or {}).items() if isinstance(v, str) and v.strip()}
        or None,
        major=(major or "").strip() or None,
    )
    if summary is not None:
        summary.caption(
            f"🤖 AI 티 점검(참고): {rep['level']} · {rep['score']}점 — "
            f"자세한 내용은 아래 '{MORE_FIX_LABEL}'에서 볼 수 있어요"
        )
    with st.expander(
        f"🤖 AI 티 점검 (참고) — {rep['level']} · {rep['score']}점", expanded=False
    ):
        st.caption(
            "점수가 높을수록 사람이 고쳐 쓰면 좋은 지점이 많다는 뜻입니다(0-100, AI 판별 결과 아님)."
        )
        if rep["findings"]:
            for f in rep["findings"]:
                st.markdown(
                    f"- **{safe_md(f['title'])}** ({f['count']}회): {safe_md(f['detail'])}"
                    f" → {safe_md(f['hint'])}"
                )
        else:
            st.caption("✅ 뚜렷한 상투 표현·어미 반복·길이 균일 같은 흔적을 찾지 못했습니다.")
        st.caption(rep["notice"])


def render_activity_draft(sec_key: str) -> None:
    """창체·행특 작성 영역: 입력 폼 → 개인정보 게이트 → 생성 → 편집·점검·분량·재생성·다운로드."""
    sec = ACTIVITY_SECTIONS[sec_key]
    pfx = f"act_sec_in_{sec.key}_"
    text_key = f"act_sec_draft_text_{sec.key}"
    meta_key = f"act_sec_meta_{sec.key}"

    _act_stepper = st.empty()
    render_stepper(DRAFT_STEPS, 3 if st.session_state.get(text_key) else 1, container=_act_stepper)
    with st.container(border=True, key="lp_card_draft_1"):
        render_step(1, f"{sec.name} 작성 정보 입력", status="완료" if st.session_state.get(text_key) else "지금 할 일")
        # 외부 전송 안내(사이드바가 접힌 모바일에서도 보이게). 첫 화면에선 소개 아래 같은 경고가 있다.
        if not _fresh:
            st.warning(send_trust_line(image=draft_image_selected()))
        st.caption(
            f"✏️ 작성 영역: **{sec.name}** · 입력 주체: {sec.writer} · NEIS 한도 "
            f"{sec.limit_chars}자({sec.limit_bytes:,}B, {sec.limit_source})."
        )
        render_forbidden_panel(sec.key)
        with st.expander("📘 이 영역의 작성 원칙", expanded=False):
            st.markdown("\n".join(f"- {_md_escape(g)}" for g in activity_guide_lines(sec.key)))

        club_type = ""
        if sec.key == "club":
            club_type = st.selectbox(
                "동아리 유형",
                CLUB_TYPES,
                key="act_sec_club_type",
                help="자율동아리는 30자 소개만, 정규 외 학교스포츠클럽은 특기사항 입력 불가(p.78·84-85).",
            )
        limit, not_allowed = _act_limit(sec, club_type)
        if not_allowed:
            st.error(f"🚫 {not_allowed} 클럽명은 NEIS에 직접 입력하세요.")
        elif club_type == CLUB_TYPE_SELF and _guide_on_now():
            st.warning(f"🏫 {schoolguide.SELF_CLUB_BLOCKED_MESSAGE}")
        elif club_type == CLUB_TYPE_SELF:
            st.info(
                f"ℹ️ 자율동아리는 동아리명 포함 {SELF_CLUB_LIMIT_CHARS}자 이내의 간단한 소개만 입력합니다"
                "(기재요령 p.84). 초안도 이 분량으로 만듭니다."
            )

        fields = [f for f in sec.inputs if f.key != "club_type"]
        main = next((f for f in fields if f.required), fields[0])
        if not not_allowed:
            render_activity_import(pfx + main.key, main.label)

        inputs: dict[str, str] = {"club_type": club_type} if sec.key == "club" else {}
        for f in fields:
            inputs[f.key] = normalize_input(st.text_area(
                f"{f.label}{' (필수)' if f.required else ' (선택)'}",
                key=pfx + f.key,
                help=f.help or None,
                placeholder=f.help,
                height=130 if f.required else 80,
                disabled=bool(not_allowed),
                max_chars=MAX_TEXT_CHARS,
            ))
        missing = [f.label for f in fields if f.required and not (inputs.get(f.key) or "").strip()]
        # 희망 진로/학과(선택, 참고용) — 입력란 바로 아래. 전역 major를 이 실행 값으로 맞춘다.
        render_major_input()

        style_examples = default_style_examples(sec.key)
        if style_examples:
            st.caption(
                f"🖋️ 합성 문체 예시 {len(style_examples)}개로 문장 리듬만 참고합니다(실제 학생 자료 아님, 내용 차용 없음)."
            )

        gate_texts = [v for k, v in inputs.items() if k != "club_type"] + [major] + style_examples
        send_map, send_auto = masked_ctx(gate_texts)
        ok = render_risk_gate(gate_texts, "act_sec_risk_ack", send_map, inherit=True)
    with st.container(key="lp_action_draft_act"):
        # 화면당 주요 버튼은 하나 — 초안이 생긴 뒤엔 생성 버튼을 보조 '다시 만들기'로
        _has_act_draft = bool(st.session_state.get(text_key))
        gen = st.button(
            f"🔁 다시 만들기 · {sec.name} 초안 생성" if _has_act_draft else f"✍️ {sec.name} 초안 생성",
            key="act_sec_generate",
            type="secondary" if _has_act_draft else "primary",
            width="stretch",
            disabled=not ok or bool(not_allowed),
        )
        render_action_status(
            api_key,
            gate_ok=ok,
            need=f"필수 입력: {', '.join(missing)}" if missing and not not_allowed else "",
        )

    if gen:
        if not api_key.strip():
            st.warning(f"⚠️ {AI_OFF_MESSAGE}")
        elif missing:
            st.warning(f"⚠️ 필수 입력 항목을 채워 주세요: {', '.join(missing)}")
        else:
            try:
                with st.spinner(f"{sec.name} 초안 생성 중… ({AI_MODEL})"):
                    res = generate_activity_draft_masked(
                        sec.key,
                        inputs,
                        major,
                        style_examples,
                        api_key,
                        send_map,
                        custom_words=custom_words,
                        auto_diversify=auto_polish,
                    )
                note_ai_ok()
            except ActivityNotAllowed as e:
                st.error(f"🚫 {e}")
            except Exception as e:
                st.error(f"❌ 초안을 만들지 못했습니다: {safe_error(e)}")
            else:
                prev = st.session_state.get(text_key)
                # 같은 입력으로 다시 만든 경우에만 이전 초안을 되돌리기에 넣는다
                # (다른 학생 입력이면 스택을 비워 이전 학생 초안이 새지 않게 함).
                if undo_context(st.session_state, text_key, text_sig(sec.key, inputs, major)) and prev:
                    push_undo(text_key, prev)
                st.session_state[text_key] = res["text"]
                st.session_state[meta_key] = {
                    "repaired": bool(res.get("repaired")),
                    "gen_violations": list(res.get("violations") or []),
                    "notice": res.get("notice") or ACTIVITY_AI_NOTICE,
                    "auto": send_auto,
                    "club_type": club_type,
                    "inputs": dict(inputs),
                    "endings_note": res.get("endings_note") or "",
                }
                st.session_state.pop(f"act_sec_{sec.key}_polish_note", None)
                st.session_state.pop(f"lenadj_res_act_sec_{sec.key}", None)
                record_history(f"{sec.name} 초안", res["text"])

    draft = st.session_state.get(text_key, "")
    # 같은 실행에서 초안이 막 생겼을 수 있어 진행 표시를 다시 그린다.
    render_stepper(DRAFT_STEPS, 3 if draft else 1, container=_act_stepper)
    if not draft:
        return
    meta = st.session_state.get(meta_key) or {}
    # 순서(클릭 줄이기): 신호등 한 줄 → 초안 본문 → 고칠 곳 목록 → 확인 체크 → 📋 NEIS용 복사/다운로드
    # → 🛠️ 더 고치기(피드백 재작성·어미 다듬기·AI 티 점검, 접힘). 신호등 수치는 기존 점검 결과의 합.
    with st.container(border=True, key="lp_card_draft_2"):
        render_step(2, f"생성된 {sec.name} 초안", status="완료")
        _signal_box = st.container()  # 점검을 계산한 뒤 결과 맨 위에 채운다
        render_guide_applied()
        st.warning("🧑‍🏫 " + (meta.get("notice") or ACTIVITY_AI_NOTICE))
        render_fact_lock_note()
        if meta.get("repaired"):
            st.caption(
                "🔧 1차 초안에서 기재 금지·분량·종결어미 문제가 발견되어 AI가 1회 자동 수정했습니다."
            )
        if meta.get("gen_violations"):
            st.warning(
                "⚠️ 자동 수정 후에도 남은 문제:\n"
                + "\n".join(f"- {safe_md(v)}" for v in meta["gen_violations"])
            )
        render_auto_mask_note(meta.get("auto") or [])
        render_polish_note(meta.get("endings_note") or "")

        edit_key = f"act_sec_edit_{sec.key}"
        edited = synced_text_area(
            st, "초안 (직접 고쳐 쓸 수 있습니다 — 고친 내용으로 점검·다운로드)", edit_key, draft, height=240
        )
        if edited != draft:
            if edited.strip():
                st.session_state[text_key] = edited
                st.session_state[f"{edit_key}__src"] = edited
                draft = edited
            else:
                st.caption("빈 초안은 저장하지 않습니다(이전 내용 유지).")
        render_undo_button(text_key, f"{sec.name} 초안", f"act_sec_undo_{sec.key}")

    with st.container(border=True, key="lp_card_draft_3"):
        render_step(3, "점검·내보내기", status="지금 할 일")
        ctx_raw = meta.get("inputs") or {}
        lim = _act_limit(sec, meta.get("club_type", club_type))[0] or sec.limit_chars
        ctx_vals = [str(v) for k, v in ctx_raw.items() if k != "club_type" and str(v or "").strip()]
        # 다듬기·분량 조절·피드백 재생성도 항목 모드(행특 등)의 본교 지침을 그대로 쓴다.
        sec_mode = schoolguide.mode_for_section(sec.key)

        # ── 고칠 곳 목록 (분량·본교 지침·표기·종결·기재 금지·근거 없는 수식어 — API 호출 없음) ──
        render_sub(FIX_LIST_TITLE)
        n_fix = render_activity_check(
            sec, draft, meta.get("club_type", club_type), ctx_raw, ai_tell=False
        )
        if not n_fix:
            st.caption("자동 점검에서 고칠 곳을 찾지 못했습니다. 사실 여부·표현은 교사가 확인해 주세요.")
        with _signal_box:
            render_result_signal(n_fix)

        # 생성 입력도 탐지에 넣는다: 입력의 이름표('이름: OOO')로 잡힌 이름이 초안에 1번만 남아도 가린다.
        adj_map, adj_auto = masked_ctx([draft, major] + ctx_vals)
        # 한도가 작은 항목(자율동아리 30자)도 조절 입력 하한을 한도로 낮춰 쓸 수 있다(adjust_input_bounds).
        render_length_adjuster(
            text_key, api_key, adj_map, lim, f"act_sec_{sec.key}", guide_mode=sec_mode,
            source="\n".join(ctx_vals),
            supplement=_activity_supplement_spec(sec, api_key, lim, ctx_raw, major, ctx_vals),
        )
        # 수동 '문장 이어 다듬기': 나열식 글을 이어진 글로(자동 다듬기는 생성 직후 1회만 돌아
        # 교사 수정·재작성 뒤엔 돌지 않는다). 찾기 쉽게 분량 조절 바로 아래에 둔다.
        render_polish_button(
            text_key, lim, f"act_sec_{sec.key}", extra_texts=ctx_vals, guide_mode=sec_mode
        )

        # NEIS 입력 전 마지막 확인은 주 버튼 바로 위에 둔다.
        render_final_checklist(f"act_sec_{sec.key}")
        # 주 버튼: 다운로드도 NEIS 정리본 기준(세특과 같은 neis_paste_report).
        render_neis_export(draft, f"act_sec_{sec.key}", f"{sec.name}_초안_NEIS.txt")

        # ── 🛠️ 더 고치기: 보조 AI 기능을 한곳에(기능·전송 게이트는 그대로) ──
        _tell_box = st.container()  # AI 티 등급·점수 한 줄(펼침 밖)
        with st.expander(MORE_FIX_LABEL, expanded=False):
            st.caption(
                "보통은 열지 않아도 됩니다. 아래 버튼은 누를 때마다 AI를 한 번 부릅니다"
                "(AI 티 점검은 이 컴퓨터에서 계산만 합니다)."
            )
            render_sub("피드백 반영 다시 쓰기")
            feedback = normalize_input(st.text_area(
                "초안에서 고치고 싶은 점을 적어주세요.",
                height=90,
                placeholder=(
                    "예) 역할 변화가 드러나게 / 행사명 나열을 줄이고 관찰 장면 중심으로\n"
                    "※ 분량은 위 📏 분량에서 조절하세요"
                ),
                key=f"act_sec_feedback_{sec.key}",
                max_chars=MAX_TEXT_CHARS,
            ))
            refine_texts = [draft, feedback, major] + ctx_vals
            rmap, _ = masked_ctx(refine_texts)
            rok = render_risk_gate(
                refine_texts, f"act_sec_risk_ack_refine_{sec.key}", rmap, inherit=True
            )
            if st.button(
                "🔁 피드백 반영하여 다시 쓰기",
                key=f"act_sec_refine_{sec.key}",
                width="stretch",
                disabled=not rok,
            ):
                if not api_key.strip():
                    st.warning(f"⚠️ {AI_OFF_MESSAGE}")
                elif not feedback.strip():
                    st.warning("⚠️ 반영할 피드백을 먼저 입력해 주세요.")
                else:
                    try:
                        with st.spinner(f"피드백 반영 재생성 중… ({AI_MODEL})"):
                            refined = _activity_refine(
                                sec, draft, feedback, rmap, lim, api_key, ctx_raw
                            )
                        note_ai_ok()
                        push_undo(text_key, draft)
                        st.session_state[text_key] = refined
                        record_history(f"{sec.name} 초안(피드백 반영)", st.session_state[text_key])
                        st.rerun()
                    except Exception as e:
                        st.error(ai_fail_text(e))
            render_action_status(api_key, gate_ok=rok)

            render_activity_ai_tell(sec, draft, ctx_raw, summary=_tell_box)
            st.info(
                "💡 완성된 초안은 **🔍 기재 금지 표현 검토** 모드(생기부 항목 연동)에 붙여넣으면 "
                "AI 문맥 검사까지 한 번 더 확인할 수 있습니다."
            )


# ── 첫 사용 빈 상태 안내 · 예시 문장 ──
EMPTY_STATE_STEPS = (
    "**처음이라면 이렇게 해 보세요**\n\n"
    "① 붙여넣기/파일 → ② 금지 표현 찾기 → ③ 표시된 곳 고치기"
)
EXAMPLE_BUTTON_LABEL = "예시 문장으로 체험하기"
# 합성 예시(실제 학생 자료 아님) — 기재 금지 표현이 몇 개 섞여 있다.
REVIEW_EXAMPLE_TEXT = (
    "하천 수질 변화를 주제로 탐구 계획을 세우고 측정 자료를 그래프로 정리함. "
    "의사인 아버지의 영향을 받아 생명과학에 관심을 가졌으며, TOEIC 900점의 영어 실력으로 "
    "해외 논문을 요약해 발표함. 한국대학교 교수의 특강을 듣고 탐구 보고서를 보완함."
)


def render_review_input_box() -> str:
    """모드1 검토 입력칸(붙여넣기·그림에서 읽은 글을 쌓는 곳). 두 입력 방식이 같은 칸을 쓴다."""
    return normalize_input(st.text_area(
        INPUT_BOX_LABEL,
        height=250,
        placeholder=INPUT_BOX_PLACEHOLDER,
        key="input_text",
        max_chars=MAX_TEXT_CHARS,
    ))


def render_added_note() -> None:
    """'입력칸에 추가' 직후 안내: 몇 장 넣었는지 + 이어진 곳 눈으로 확인."""
    note = st.session_state.get(TX_ADDED_NOTE_KEY)
    if not isinstance(note, dict):
        return
    if not (st.session_state.get("input_text") or "").strip():
        st.session_state.pop(TX_ADDED_NOTE_KEY, None)
        return
    st.success(ADDED_NOTE.format(n=int(note.get("n", 1) or 1)))
    if note.get("truncated"):
        st.warning(ADD_TRUNCATED_NOTE.format(max=MAX_TEXT_CHARS))


def _fill_review_example() -> None:
    """on_click(위젯 생성 전 실행): 입력 방식을 붙여넣기로 바꾸고 예시 문장을 넣는다."""
    st.session_state["review_input_method"] = PASTE_INPUT_METHOD
    st.session_state["input_text"] = REVIEW_EXAMPLE_TEXT


# ──────────────────────────────────────────────
# 일괄 결과 공용: 요약표·필터·학생 이동 / 실패만 재시도 / 초안 → 검토 넘기기
# ──────────────────────────────────────────────
RETRY_FAILED_LABEL = "🔁 실패 {n}명만 다시 시도"
DRAFT_TO_REVIEW_LABEL = "🔍 이 초안들 한 번에 검토하기"
PENDING_DRAFT_REVIEW_KEY = "_pending_draft_review"
DRAFT_REVIEW_NOTICE_KEY = "_draft_review_notice"


def _nav_move(nav_key: str, names: list[str], delta: int) -> None:
    """이전/다음 on_click: 선택 학생을 옮기고 그 학생 상세를 펼친다."""
    st.session_state[nav_key] = nav_step(names, st.session_state.get(nav_key), delta)
    st.session_state[f"{nav_key}__open"] = True


def _nav_touch(nav_key: str) -> None:
    st.session_state[f"{nav_key}__open"] = True


def _more_details(limit_key: str, limit: int) -> None:
    st.session_state[limit_key] = int(limit) + BATCH_DETAIL_PAGE


def render_batch_navigator(rows_src: list[dict], kind: str) -> tuple[list[str], str | None]:
    """일괄 결과 요약표(이름/분량/초과/위험/품질/오탈자) + 보기 필터 + 학생 이동.

    반환: (상세를 그릴 학생 이름 목록, 펼칠 학생 이름 또는 None). 상세는 필터에 맞는 학생만,
    한 번에 BATCH_DETAIL_PAGE명까지 그린다(render_more_details로 더 보기).
    """
    rows = batch_summary_rows(rows_src, neis_limit, use_bytes)
    if not rows:
        return [], None
    fkey = f"bfilter_{kind}"
    if st.session_state.get(fkey) not in BATCH_FILTER_MODES:
        st.session_state[fkey] = BATCH_FILTER_ALL
    view = st.segmented_control("결과 보기", list(BATCH_FILTER_MODES), key=fkey) or BATCH_FILTER_ALL
    shown = filter_batch_rows(rows, view)
    unit = "B" if use_bytes else "자"
    if shown:
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "이름": r["name"],
                        f"분량({unit})": r["length"],
                        "초과": "🚨 초과" if r["over_limit"] else "",
                        "위험": r["risk_count"],
                        "품질": r["quality"],
                        "오탈자": r["proofread_count"],
                        "상태": f"실패: {r['error']}" if r["error"] else "완료",
                    }
                    for r in shown
                ]
            ),
            width="stretch",
            hide_index=True,
        )
    st.caption(
        f"{len(shown)}/{len(rows)}명 표시 · 위험 = 기재 금지 검출 수 · 품질·오탈자는 일괄 진단을 실행하면 채워집니다."
    )
    names = [r["name"] for r in shown if not r["error"]]
    if not names:
        st.caption("조건에 맞는 학생이 없습니다.")
        return [], None
    nkey = f"bnav_{kind}"
    if st.session_state.get(nkey) not in names:
        st.session_state[nkey] = names[0]
    c_sel, c_prev, c_next = st.columns([4, 1, 1], vertical_alignment="bottom")
    selected = c_sel.selectbox(
        "학생으로 이동", names, key=nkey, on_change=_nav_touch, args=(nkey,)
    )
    pos = names.index(selected) if selected in names else 0
    c_prev.button(
        "◀ 이전", key=f"bprev_{kind}", width="stretch", disabled=pos <= 0,
        on_click=_nav_move, args=(nkey, names, -1),
    )
    c_next.button(
        "다음 ▶", key=f"bnext_{kind}", width="stretch", disabled=pos >= len(names) - 1,
        on_click=_nav_move, args=(nkey, names, 1),
    )
    limit = int(st.session_state.get(f"bmore_{kind}") or BATCH_DETAIL_PAGE)
    visible = visible_detail_names(names, selected, limit)
    st.session_state[f"_bnames_{kind}"] = names
    opened = selected if st.session_state.get(f"{nkey}__open") else None
    return visible, opened


def render_more_details(kind: str) -> None:
    """상세 펼침 '더 보기' 버튼(필터에 맞는 학생이 한 번에 그린 수보다 많을 때)."""
    names = st.session_state.get(f"_bnames_{kind}") or []
    limit_key = f"bmore_{kind}"
    limit = int(st.session_state.get(limit_key) or BATCH_DETAIL_PAGE)
    if len(names) > limit:
        st.button(
            f"더 보기 ({limit}/{len(names)}명 표시 중)",
            key=f"bmore_btn_{kind}",
            on_click=_more_details,
            args=(limit_key, limit),
        )


def render_review_retry(batch: list[dict]) -> None:
    """일괄 검토: AI 검사가 실패한 학생만 다시 검토한다(성공 결과·후처리는 그대로)."""
    idxs = review_retry_indices(batch)
    if not idxs:
        return
    items = [batch[i] for i in idxs]
    texts = (
        [b["text"] for b in items]
        + [b.get("row_major") or "" for b in items if b.get("row_major")]
        + [major]
    )
    retry_map, _ = masked_ctx(texts)
    retry_ok = render_risk_gate(texts, "risk_ack_retry_review", retry_map)
    if st.button(
        RETRY_FAILED_LABEL.format(n=len(idxs)),
        key="retry_failed_review",
        width="stretch",
        disabled=not retry_ok,
    ):
        if not api_key.strip():
            st.warning(f"⚠️ {AI_OFF_MESSAGE}")
            return
        inputs = [(b["name"], b["text"], "", b.get("row_major") or "") for b in items]
        outs = run_batch_review_pipeline(inputs, major, api_key, custom_words, retry_map)
        st.session_state["batch_review"] = merge_retry_results(
            st.session_state.get("batch_review") or batch, dict(zip(idxs, outs))
        )
        fixed = sum(1 for o in outs if isinstance(o, dict) and o.get("ai_ok", True))
        record_history(f"일괄 검토 실패 재시도 {fixed}/{len(idxs)}명", "")
        st.rerun()


def run_pending_draft_review() -> None:
    """'이 초안들 한 번에 검토하기'(on_click으로 모드 전환)가 남긴 요청을 검토 모드에서 실행한다.

    일괄 검토와 같은 경로: 확장 마스킹 맵 → (초안 화면에서 통과한) 전송 게이트 재확인 → 병렬 검토.
    """
    pending = st.session_state.pop(PENDING_DRAFT_REVIEW_KEY, None)
    if not pending:
        return
    inputs = [tuple(x) for x in pending.get("inputs") or []]
    if not inputs:
        return
    texts = [t for _, t, _, _ in inputs] + [m for _, _, _, m in inputs if m] + [major]
    batch_map, _ = masked_ctx(texts)
    # 초안 화면의 게이트가 막혔다면(위험 신호 미확인·자동 마스킹 꺼짐) 실행하지 않는다.
    words = [w for w, _ in batch_map]
    risky = any(
        scan_identifying_risks(apply_mask(t, batch_map), words) for t in texts if t and t.strip()
    )
    auto_off = not st.session_state.get("auto_mask", True)
    if (risky or auto_off) and not pending.get("ack"):
        st.warning("⚠️ 전송 전 위험 신호 확인이 필요합니다. 초안 화면에서 확인 후 다시 눌러 주세요.")
        return
    reset_review_state()
    st.session_state["batch_review"] = run_batch_review_pipeline(
        inputs, major, api_key, custom_words, batch_map
    )
    st.session_state[DRAFT_REVIEW_NOTICE_KEY] = (
        f"✍️ 일괄 초안 {len(inputs)}건을 검토 모드로 넘겨 금지 표현을 검사했습니다. "
        "초안 화면의 결과는 그대로 남아 있습니다."
    )
    record_history(f"일괄 초안 → 일괄 검토 {len(inputs)}건", "")


def batch_draft_texts(ctx: dict, idxs: list[int] | None = None) -> list[str]:
    """일괄 초안 전송 텍스트(마스킹 맵·게이트용): 공통 입력 + (idxs 학생의) 자기평가·진로·관찰 메모."""
    inputs = list(ctx.get("inputs") or [])
    notes = list(ctx.get("notes") or [])
    prevs = list(ctx.get("prev_years") or [])
    picks = range(len(inputs)) if idxs is None else [i for i in idxs if i < len(inputs)]
    texts = [ctx.get("performance") or "", ctx.get("subject") or "", ctx.get("major") or ""]
    for i in picks:
        _n, t, _e, m = inputs[i]
        texts.append(t or "")
        if m:
            texts.append(m)
        if i < len(notes) and notes[i]:
            texts.append(notes[i])
        if i < len(prevs) and prevs[i]:
            texts.append(prevs[i])
    return texts + list(ctx.get("style_examples") or [])


def seteuk_hard_problems(chk: dict) -> list[str]:
    """세특 자동 수정 대상: 기재 금지(소논문 포함)·본교 결정만.

    분량·종결은 기존 분량 조절·점검 화면이, 표기(특수문자·영문)는 결과 화면 경고가 맡는다
    (자료에서 온 영문 과목 용어 등으로 AI 호출을 늘리지 않음; 물결표 범위는 결정적으로 고침)."""
    return activity_violation_lines(
        {
            "findings": chk.get("findings") or [],
            "school": chk.get("school") or [],
            "format": [],
            "style_endings": [],
            "over_limit": False,
        }
    )


def fix_seteuk_draft(
    text: str,
    *,
    key: str,
    bmap: list[tuple[str, str]],
    context: dict,
    target_len: int,
    subject: str = "",
    limit: int = 0,
    words=None,
    guide_on: bool = False,
) -> str:
    """세특 초안(복원본) 결정적 점검 → 위반이 있으면 피드백 재생성 1회(마스킹 전송). 실패하면 원문 유지.

    창체·행특 생성의 check/fix 루프와 같은 검사(기재 금지·소논문 실적·특수문자·영문·본교 결정)를 쓴다.
    """
    text = fix_tilde_ranges(text or "")
    chk = check_seteuk(
        text, subject=subject, limit_chars=limit or 500, custom_words=words, guide_active=guide_on
    )
    problems = seteuk_hard_problems(chk)
    if not problems or not str(key or "").strip():
        return text
    fb = (
        "아래 문제를 모두 고친다(그 밖의 문장은 그대로 둔다):\n"
        + "\n".join(f"- {p}" for p in problems)
    )
    try:
        fixed = refine_draft_with_gemini(
            apply_mask(text, bmap), apply_mask(fb, bmap), int(target_len or 500), key, context=context
        )
    except GuideLeakError:
        raise
    except Exception:
        return text
    fixed = fix_tilde_ranges(remove_mask(fixed, bmap))
    return fixed if fixed.strip() else text


def make_batch_draft_job(ctx: dict, bmap: list[tuple[str, str]]):
    """일괄 초안 작업 job(idx) — 최초 생성과 '실패만 다시 시도'가 같은 경로(마스킹·복원)를 쓴다.

    idx는 ctx['inputs'] 번호. 학생별 관찰 메모는 마스킹해 observations로 넘긴다.
    """
    inputs = list(ctx.get("inputs") or [])
    notes = list(ctx.get("notes") or [])
    prevs = list(ctx.get("prev_years") or [])
    base_major = ctx.get("major") or ""
    masked_performance = apply_mask(ctx.get("performance") or "", bmap)
    masked_style_examples = [apply_mask(x, bmap) for x in ctx.get("style_examples") or []]
    masked_subject = apply_mask(ctx.get("subject") or "", bmap)
    masked_major = apply_mask(base_major, bmap)
    limit = ctx.get("limit") or 0
    key_ = api_key
    words_ = custom_words
    guide_on_ = _guide_on_now()
    # 자동 분량 보정: 단일 생성과 같은 규칙(메인 스레드에서 설정을 읽어 둔다).
    expand_on_ = bool(ctx.get("auto_expand", st.session_state.get(AUTO_EXPAND_KEY, True)))
    by_bytes_ = sidebar_uses_bytes()
    tl_ = int(ctx.get("target_len") or 500)
    expand_target_ = min(tl_, limit) if limit else tl_

    def job(idx: int) -> dict:
        stem, eval_text, err, row_major = inputs[idx]
        note = notes[idx] if idx < len(notes) else ""
        prev = prevs[idx] if idx < len(prevs) else ""
        row_major = (row_major or "").strip()
        # 학생별 진로가 있으면 그것을, 없으면 사이드바 진로를 쓴다.
        eff_major = row_major or base_major
        base = {"name": stem, "major": eff_major, "row_major": row_major, "notes": note}
        if prev:
            base["prev_year"] = prev
        if err:
            return {**base, "draft": "", "error": err}
        # 작년 세특(학년 연속성)이 있을 때만 넘긴다(참고 전용, 마스킹).
        extra = {"previous_year": apply_mask(prev, bmap)} if prev else {}
        try:
            draft = generate_draft_with_gemini(
                masked_subject,
                apply_mask(eff_major, bmap) if row_major else masked_major,
                masked_performance,
                apply_mask(eval_text, bmap),
                ctx.get("target_len") or 500,
                key_,
                style_examples=masked_style_examples,
                category=ctx.get("category") or "세특",
                observations=apply_mask(note, bmap),
                **extra,
            )
            # 결정적 점검(기재 금지·소논문·특수문자·영문·본교 결정) → 위반이 있으면 1회 수정
            category = ctx.get("category") or "세특"
            draft_real = fix_seteuk_draft(
                remove_mask(draft, bmap),
                key=key_,
                bmap=bmap,
                context={
                    "category": category,
                    "subject": masked_subject,
                    "performance": masked_performance,
                    "self_eval": apply_mask(eval_text, bmap),
                    "observations": apply_mask(note, bmap),
                },
                target_len=ctx.get("target_len") or 500,
                subject=ctx.get("subject") or "",
                limit=limit,
                words=words_,
                guide_on=guide_on_,
            )
            # 같은 작업 스레드에서 자동 'AI 티 줄이기'(대상일 때만 1회, 검증 실패 시 원문 유지)
            pol = auto_polish_text(
                draft_real,
                key_,
                limit_chars=limit or None,
                custom_words=words_,
                mask_map=bmap,
                enabled=bool(ctx.get("auto_polish", True)),
                guide_mode=schoolguide.mode_for_category(category),
            )
            # 짧으면 입력 내용 안에서 한 번 늘리기(가드 통과분만, 실패하면 그대로)
            exp = auto_expand_draft(
                pol["text"],
                key=key_,
                bmap=bmap,
                source="\n".join(
                    t for t in (ctx.get("performance") or "", eval_text, note) if t
                ),
                target_chars=expand_target_,
                by_bytes=by_bytes_,
                enabled=expand_on_,
                words=words_,
                guide_mode=schoolguide.mode_for_category(category),
            )
            out = {**base, "draft": exp["text"], "polish_note": pol["note"], "error": ""}
            if exp["applied"]:
                out["expand_note"] = exp["note"]
            return out
        except Exception as e:
            return {**base, "draft": "", "error": safe_error(e)}

    return job


RERUN_ALL_DRAFTS_LABEL = "🔄 전체 다시 만들기"
RERUN_ALL_DRAFTS_KEY = "_rerun_all_drafts"


def _queue_rerun_all_drafts() -> None:
    """on_click: 다음 실행에서 '초안 생성'을 누른 것처럼 처리한다(전송 게이트는 그대로 확인)."""
    st.session_state[RERUN_ALL_DRAFTS_KEY] = True


def render_draft_retry(batch: list[dict]) -> None:
    """일괄 초안: 실패한 학생만 다시 생성한다(성공 초안·품질·오탈자 결과는 그대로)."""
    ctx = st.session_state.get("batch_drafts_ctx") or {}
    inputs = list(ctx.get("inputs") or [])
    if len(inputs) != len(batch):
        # 생성 맥락(자기평가 원문 등)이 없으면(예: v1 작업 파일 복원) 실패한 학생만 다시 만들 수 없다.
        # 조용히 숨기지 않고 이유와 '전체 다시 만들기'를 보여 준다.
        n_failed = len(failed_indices(batch))
        if n_failed:
            st.info(
                f"ℹ️ 실패한 {n_failed}명만 다시 만들 수 없습니다 — 이 결과에는 원래 생성 입력"
                "(자기평가서 원문 등)이 함께 저장되어 있지 않습니다(생성 맥락 없이 저장한 작업 파일·"
                "이전 형식 작업 파일 등). "
                "자기평가서 파일이나 엑셀을 위에 다시 올린 뒤 아래 버튼으로 전체를 다시 만드세요. "
                "성공한 초안도 새로 만들어집니다."
            )
            st.button(
                RERUN_ALL_DRAFTS_LABEL,
                key="rerun_all_drafts",
                width="stretch",
                on_click=_queue_rerun_all_drafts,
                help="지금 화면의 입력(수행평가·자기평가서)으로 '초안 생성'을 다시 누른 것과 같습니다.",
            )
        return
    idxs = draft_retry_indices(batch, inputs)
    if not idxs:
        return
    texts = batch_draft_texts(ctx, idxs)
    # 맵은 최초 생성과 같은 전체 입력으로 탐지한다(학생 간 반복으로 잡힌 이름을 재시도에서도 가림).
    retry_map, _ = masked_ctx(batch_draft_texts(ctx))
    retry_ok = render_risk_gate(texts, "risk_ack_retry_draft", retry_map)
    if st.button(
        RETRY_FAILED_LABEL.format(n=len(idxs)),
        key="retry_failed_drafts",
        width="stretch",
        disabled=not retry_ok,
    ):
        if not api_key.strip():
            st.warning(f"⚠️ {AI_OFF_MESSAGE}")
            return
        job = make_batch_draft_job(ctx, retry_map)
        outs = run_parallel(len(idxs), lambda k: job(idxs[k]), "실패한 초안 다시 만드는 중…")
        st.session_state["batch_drafts"] = merge_retry_results(
            st.session_state.get("batch_drafts") or batch, dict(zip(idxs, outs))
        )
        fixed = sum(1 for o in outs if isinstance(o, dict) and not o.get("error"))
        record_history(f"일괄 초안 실패 재시도 {fixed}/{len(idxs)}명", "")
        st.rerun()


XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MEMO_REFINE_LABEL = "이 메모를 넣어 다시 쓰기"
MEMO_REFINE_PENDING_KEY = "_memo_refine_pending"


def _queue_memo_refine(lines: list[str]) -> None:
    """on_click(위젯 생성 전): 빠진 관찰 메모를 피드백 칸에 넣고 재생성을 예약한다."""
    body = "\n".join(f"- {ln}" for ln in lines if str(ln).strip())
    st.session_state["draft_feedback"] = (
        "아래 교사 관찰 메모의 사실을 빠짐없이 반영하되, 메모에 없는 사실은 더하지 말 것:\n" + body
    )
    st.session_state[MEMO_REFINE_PENDING_KEY] = True


def render_result_signal(n_fix: int) -> None:
    """초안 결과 맨 위 신호등 한 줄. n_fix = 기존 자동 점검에서 나온 고칠 곳 수의 합.

    통과여도 '안전'하다고 단정하지 않는다(교사 확인 안내 — FAQ 규칙).
    """
    if n_fix > 0:
        st.warning(f"⚠️ {FIX_LIST_TITLE} {n_fix}곳 (아래 표시)")
    else:
        st.success(SIGNAL_OK_TEXT)


def over_neis_limit(text: str, limit: int) -> bool:
    """분량 초과 여부(render_length_metrics와 같은 기준: 화면의 분량 기준·항목 제한)."""
    if not limit or limit <= 0:
        return False
    if sidebar_uses_bytes():
        return neis_bytes(text) > limit * 3
    return len(text) > limit


def render_neis_export(text: str, key: str, file_name: str) -> None:
    """주 버튼: NEIS 붙여넣기용 정리본(보이지 않는 문자·특수 공백·마크다운 흔적 제거)을 복사·내려받기.

    다운로드도 원문이 아니라 같은 정리본을 쓴다(neis_paste_report). 이 뒤에는 '더 고치기'만 온다.
    """
    rep = memo("neis_paste", text, lambda: neis_paste_report(text))
    render_sub(NEIS_EXPORT_TITLE)
    render_export_notice()
    st.caption("아래 칸 오른쪽 위 복사 아이콘을 누르면 정리된 글이 복사됩니다. 그대로 NEIS에 붙여 넣으세요.")
    st.code(rep["clean"], language=None, wrap_lines=True)
    st.download_button(
        NEIS_DOWNLOAD_LABEL,
        data=rep["clean"].encode("utf-8"),
        file_name=file_name,
        mime="text/plain",
        key=f"dl_neis_{key}",
        type="primary",
        width="stretch",
    )
    removed = rep.get("removed") or {}
    note = (
        f"NEIS 바이트 {rep['bytes_before']:,}B → {rep['bytes_after']:,}B · "
        f"글자 수 {rep['chars_before']:,}자 → {rep['chars_after']:,}자"
    )
    if removed:
        note += " · 정리한 문자: " + ", ".join(
            f"{safe_md(label)} ×{n}" for label, n in removed.items()
        )
    st.caption(note)


def _draft_bundle_entries(ok_items: list[dict], custom_words_: list) -> list[tuple[str, str]]:
    """학생별 묶음: 초안 / NEIS 붙여넣기용 정리본 / (있으면) 점검 리포트. 이름은 build_zip이 정리."""
    entries: list[tuple[str, str]] = []
    for b in ok_items:
        draft = b.get("draft") or ""
        entries.append((f"{b['name']}_세특초안.txt", draft))
        entries.append((f"{b['name']}_NEIS붙여넣기.txt", neis_paste_report(draft)["clean"]))
        report = {
            "name": b["name"],
            "text": draft,
            "findings": rule_based_filter(draft, custom_words_, include_hints=False),
            "quality": b.get("quality"),
            "proofread": b.get("proofread"),
        }
        entries.append((f"{b['name']}_점검.txt", build_student_report(report, neis_limit)))
    return entries


def render_draft_exports(batch: list[dict], ok_items: list[dict], eval_df_=None) -> None:
    """일괄 초안 내보내기: 나이스 입력용 엑셀 · 학생별 묶음 ZIP · 명렬표(엑셀 자기평가서)에 결과 붙이기.

    모두 누를 때 만든다(data=callable). 엑셀은 수식 무력화(safe_xlsx_bytes 계열), ZIP 이름은 safe_zip_names.
    """
    _rows, _lim, _bytes = [dict(b) for b in batch], neis_limit, use_bytes
    c1, c2, c3 = st.columns(3)
    c1.download_button(
        "🗂️ 나이스 입력용 엑셀",
        data=lambda: build_draft_neis_workbook(_rows, _lim, _bytes),
        file_name="세특_초안_나이스입력.xlsx",
        mime=XLSX_MIME,
        key="dl_draft_neis",
        width="stretch",
        help="이름·내용·글자 수·NEIS 바이트·제한 초과(위 '분량 기준')만 담은 시트입니다. 실패한 학생은 빠집니다.",
    )
    _ok, _words = [dict(b) for b in ok_items], list(custom_words)
    c2.download_button(
        "📦 학생별 묶음 ZIP",
        data=lambda: build_zip(_draft_bundle_entries(_ok, _words)),
        file_name="세특_초안_학생별.zip",
        mime="application/zip",
        key="dl_draft_bundle",
        width="stretch",
        help="학생마다 초안 · NEIS 붙여넣기용 정리본 · 점검 리포트(기본 검사·품질·오탈자) 파일을 담습니다.",
    )
    ctx = st.session_state.get("batch_drafts_ctx") or {}
    cols = ctx.get("eval_cols") or {}
    if (
        eval_df_ is not None
        and not eval_df_.empty
        and cols
        and cols.get("sig") == _df_sig(eval_df_)
        and cols.get("name_col") in eval_df_.columns
    ):
        _df = eval_df_
        c3.download_button(
            "📋 명렬표에 결과 붙여 내려받기",
            data=lambda: safe_xlsx_bytes(
                build_eval_roundtrip(
                    _df, _rows, cols["name_col"], cols.get("content_cols") or [], cols.get("notes_col")
                ),
                "명렬표",
            ),
            file_name="자기평가서_초안결과.xlsx",
            mime=XLSX_MIME,
            key="dl_draft_roundtrip",
            width="stretch",
            help="올린 엑셀의 행 순서·빈 행을 그대로 두고 오른쪽에 초안·NEIS 바이트·상태 열을 붙입니다.",
        )


def _queue_draft_review(ack: bool) -> None:
    """on_click: 검토 요청을 남기고 검토 모드로 바꾼다(라디오 위젯 생성 전이라 안전).

    입력은 누른 시점의 세션 초안(교사가 상세에서 고친 내용 포함)에서 만든다.
    """
    inputs = drafts_to_review_inputs(st.session_state.get("batch_drafts") or [])
    st.session_state[PENDING_DRAFT_REVIEW_KEY] = {"inputs": [list(x) for x in inputs], "ack": ack}
    st.session_state[MODE_KEY] = MODE_REVIEW


# ── 문장 대안 제안 (검출 문장마다 요청할 때만 AI 1회) ──
ALT_STORE_KEY = "_sentence_alts"
ALT_STORE_MAX = 60
ALT_BUTTON_LABEL = "💡 대안 받기"
ALT_USAGE_KEY = "_alt_usage"  # 이번 세션 대안 호출의 실제 토큰 사용량(최근 ALT_OBSERVED_KEEP회)


def render_sentence_alternatives(
    text: str, findings: list[dict], key: str, base: list[tuple[str, str]] | None = None
) -> None:
    """검출된 문장마다 '대안 받기' 버튼. 문장·진로는 전송 직전 마스킹, 결과는 복원 후 규칙 재검사·safe_md.

    호출은 _wrap(세션 호출 상한 CallMeter·일괄 중단 BatchControl)을 거친다.
    """
    items = flagged_sentences(text, findings)
    if not items:
        return
    with st.expander(
        f"💡 문장 대안 제안 — 검출 문장 {len(items)}개 (선택 · 누를 때마다 AI 호출 1회)",
        expanded=False,
    ):
        st.caption(
            "검출된 문장마다 기재요령을 지킨 대안 문장 1~2개를 AI에게 받아 봅니다. 문장과 진로는 "
            "전송 직전 《비공개n》으로 가리고, 받은 대안 중 기본 검사(금칙어 포함)를 통과한 것만 보여 줍니다. "
            "대안은 참고용이며 사실 여부는 교사가 확인합니다."
        )
        texts = [it["sentence"] for it in items] + [major]
        # 문장 하나만 보내면 이름이 1번뿐이라 자동 탐지가 못 잡을 수 있어 전체 글도 탐지에 넣는다.
        alt_map, _ = masked_ctx(texts + [text], base=base)
        ok = render_risk_gate(texts, f"risk_ack_alt_{key}", alt_map, inherit=True)
        longest = max(len(it["sentence"]) for it in items)
        observed = [r for r in st.session_state.get(ALT_USAGE_KEY) or [] if isinstance(r, dict)]
        cost = estimate_alt_cost_usd(AI_MODEL, longest, observed=observed)
        if not cost:
            cost_txt = "가격 정보 없음"
        elif observed:
            cost_txt = f"약 ${cost:.4f} (이번 세션 실제 사용량 {len(observed)}회 평균 기준)"
        else:
            cost_txt = f"약 ${cost:.4f} 이하(글자 수 기준 상한 추정)"
        st.caption(
            f"💰 1회 예상 비용(호출 전) {cost_txt} · 이번 세션 AI 호출 {AI_METER.n}/{AI_METER.cap}회"
        )
        store = st.session_state.setdefault(ALT_STORE_KEY, {})
        for i, it in enumerate(items):
            sig = text_sig("alt", it["sentence"], it["words"])
            st.markdown(f"**{i + 1}.** {safe_md(it['sentence'])}")
            st.caption("검출: " + ", ".join(f"「{safe_md(w)}」" for w in it["words"]))
            res = store.get(sig)
            if st.button(
                ALT_BUTTON_LABEL if res is None else "🔁 대안 다시 받기",
                key=f"alt_{key}_{sig[:16]}",
                disabled=not ok,
                help=f"{i + 1}번 문장의 대안을 AI에게 요청합니다(호출 1회).",
            ):
                if not api_key.strip():
                    st.warning(f"⚠️ {AI_OFF_MESSAGE}")
                else:
                    problems = [
                        {"word": w, "reason": r}
                        for w, r in zip(it["words"], it["reasons"] + [""] * len(it["words"]))
                    ]
                    usage: dict = {}
                    try:
                        with st.spinner(f"대안 문장 만드는 중… ({AI_MODEL})"):
                            # 이 호출의 실제 토큰 사용량(usage_metadata)만 따로 모은다.
                            with capture_usage() as usage:
                                alts = suggest_sentence_alternatives(
                                    apply_mask(it["sentence"], alt_map),
                                    mask_findings(problems, alt_map),
                                    apply_mask(major, alt_map),
                                    api_key,
                                    **_review_guide_kw(),
                                )
                        alts = [remove_mask(a, alt_map) for a in alts or []]
                        good = compliant_alternatives(alts, it["words"], custom_words)
                        res = {"alts": good, "dropped": len(alts) - len(good), "error": ""}
                        note_ai_ok()
                    except Exception as e:
                        res = {"alts": [], "dropped": 0, "error": safe_error(e)}
                    actual = actual_cost_usd(usage)
                    if actual is not None:
                        usd, tot = actual
                        res["actual"] = {
                            "usd": usd,
                            "input_tokens": tot["input_tokens"],
                            "output_tokens": tot["output_tokens"] + tot["thoughts_tokens"],
                        }
                        row = observed_row(usage, len(it["sentence"]))
                        if row:
                            hist = st.session_state.setdefault(ALT_USAGE_KEY, [])
                            hist.append(row)
                            del hist[:-ALT_OBSERVED_KEEP]
                    if len(store) >= ALT_STORE_MAX:
                        store.clear()
                    store[sig] = res
            if res:
                if res.get("error"):
                    st.error(f"❌ 대안을 받지 못했습니다: {safe_md(res['error'])}")
                elif res.get("alts"):
                    st.markdown("\n".join(f"- {safe_md(a)}" for a in res["alts"]))
                else:
                    st.caption("기본 검사를 통과한 대안이 없습니다 — 문장을 직접 고쳐 주세요.")
                if res.get("dropped"):
                    st.caption(f"ℹ️ 금지 표현이 남은 대안 {res['dropped']}개는 뺐습니다.")
                act = res.get("actual")
                if isinstance(act, dict):
                    st.caption(
                        f"🧾 실제 사용량(호출 후): 입력 {int(act['input_tokens']):,} · 출력 "
                        f"{int(act['output_tokens']):,} 토큰 · 약 ${float(act['usd']):.4f}"
                    )


HOME_KEPT_KEY = "_lp_home_kept"
# 결과를 만드는 주 실행 버튼 — 이 버튼을 누른 실행에서 첫 화면을 접는다(결과와 같은 실행에서 바뀌게)
RUN_BUTTON_KEYS = ("btn_run_review", "btn_generate_draft", "act_sec_generate")


def _is_fresh_session() -> bool:
    """첫 화면(작업 카드 3장 + 소개)을 보여 줄지.

    입력·결과가 아무것도 없으면 첫 화면. 첫 화면에서 글을 넣기 시작해도 실행 버튼을 누르기
    전(결과가 없는 동안)에는 그대로 둔다 — 입력 도중 위쪽 카드가 사라져 화면이 위로 튀지 않게.
    """
    ss = st.session_state
    pressed = False
    for k in RUN_BUTTON_KEYS:
        try:
            pressed = pressed or bool(ss.get(k))
        except Exception:
            pass
    home = is_fresh_state(ss) or (
        bool(ss.get(HOME_KEPT_KEY)) and not has_result_state(ss) and not pressed
    )
    ss[HOME_KEPT_KEY] = home
    return home


# ── 모드 선택 ──
# 처음 화면: 소개 + 작업 카드 3장(lp_cards_mode) / 진행 중: 얇은 세그먼트 바(lp_seg_mode).
# 안쪽 라디오(key·옵션·captions)는 같아서 바깥 컨테이너가 바뀌어도 선택 값이 유지된다.
_fresh = _is_fresh_session()
if _fresh:
    render_page_intro(
        "무엇을 할까요?",
        "작업을 고르면 단계별로 안내해요.",
        "🗂️ 결과는 이 창에만 잠시 보관해요",
    )
    # 외부 전송 안내 — 모바일은 사이드바가 접혀 있어 첫 화면에서 이 줄이 유일한 안내다.
    # (첫 화면에선 아래 1단계 카드의 같은 경고를 생략해 한 번만 보인다)
    st.warning(send_trust_line(
        image=st.session_state.get(MODE_KEY, MODE_REVIEW) == MODE_REVIEW and review_image_selected()
    ))
with st.container(key="lp_cards_mode" if _fresh else "lp_seg_mode"):
    mode = st.radio(
        "모드를 선택하세요.",
        list(MODE_OPTIONS),
        captions=list(MODE_CARD_CAPTIONS) if _fresh else None,
        horizontal=True,
        key=MODE_KEY,
        label_visibility="collapsed",
    )
# 모드 표식 + 한 줄 소개: 본문 포인트 색(검토 보라 · 초안 청록 · 안내 회색)을 이 표식이 고른다.
# 첫 화면에선 카드 설명이 대신하므로 문장 없이 표식만.
render_mode_intro(MODE_SLUG.get(mode, "review"), "" if _fresh else MODE_INTRO.get(mode, ""))

render_batch_abort_note()
if mode != MODE_GUIDE:
    render_new_student_button()

# 첫 방문 안내 배너 (세션당 1회, 안내 모드에서는 표시하지 않음).
# 첫 화면에선 '사용 안내' 카드 설명이 대신한다.
if not _fresh and not st.session_state.get("seen_guide_hint") and mode != MODE_GUIDE:
    st.info(
        "💡 처음이신가요? 위에서 **📖 사용 안내**를 선택하면 전체 사용법을 단계별로 볼 수 있습니다."
    )
    st.session_state["seen_guide_hint"] = True

# ══════════════════════════════════════════════
# 모드 1: 기재 금지 표현 검토
# ══════════════════════════════════════════════
if mode == MODE_REVIEW:
    # 진행 표시: 결과 없음 → 1 글 넣기 / 결과 있음 → 3 고치기 / 수정본 있음 → 4 내려받기.
    # 같은 실행에서 결과가 생길 수 있어 자리만 잡아 두고 이 모드 끝에서 다시 그린다.
    _rv_stepper = st.empty()

    def _render_review_stepper() -> bool:
        has = bool(st.session_state.get("review_result") or st.session_state.get("batch_review"))
        render_stepper(
            REVIEW_STEPS,
            4 if (has and st.session_state.get("revised_text")) else (3 if has else 1),
            container=_rv_stepper,
        )
        return has

    _rv_has = _render_review_stepper()
    render_review_length_settings()
    run_pending_draft_review()
    _dr_notice = st.session_state.pop(DRAFT_REVIEW_NOTICE_KEY, None)
    if _dr_notice:
        st.success(_dr_notice)
    with st.container(border=True, key="lp_card_review_1"):
        render_step(1, "글 넣기", status="" if _rv_has else "지금 할 일")
        # 모바일에서 사이드바를 열지 않는 경우에도 보이게 — 사이드바 경고(st.warning)는 그대로 둔다.
        # 첫 화면에선 소개 바로 아래 같은 경고가 이미 있어 생략(한 번만).
        if not _fresh:
            st.warning(send_trust_line(image=review_image_selected()))
        # 선택한 항목이 창체·행특이면 그 영역의 기재 금지 목록을 참고로 보여 준다(분량 검사는 항목 제한).
        _m1_sec = activity_section_key(neis_item)
        if _m1_sec is not None:
            render_forbidden_panel(_m1_sec)

        # 처음 쓰는 사람을 위한 빈 상태 안내 (입력·결과가 아무것도 없을 때만)
        if not (
            (st.session_state.get("input_text") or "").strip()
            or st.session_state.get("review_files")
            or st.session_state.get("image_transcript")
            or st.session_state.get("review_result")
            or st.session_state.get("batch_review")
        ):
            with st.container(border=True, key="lp_empty_state"):
                st.markdown(EMPTY_STATE_STEPS)
                st.button(
                    EXAMPLE_BUTTON_LABEL,
                    key="btn_try_example",
                    on_click=_fill_review_example,
                    help="실제 학생 자료가 아닌 합성 예시 문장을 붙여넣기 칸에 넣습니다.",
                )

        # 희망 진로/학과(선택): 대체 표현 추천에 쓴다. 사이드바에서 본문 입력란 근처로 옮겼다.
        render_major_input()

        with st.container(key="lp_cards_input"):
            st.info(COPY_FIRST_HINT)
            input_method = st.radio(
                "입력 방식",
                [FILE_INPUT_METHOD, PASTE_INPUT_METHOD, IMAGE_INPUT_METHOD],
                captions=list(INPUT_METHOD_CAPTIONS),
                horizontal=True,
                key="review_input_method",
                help="파일: 한글·워드·PDF·텍스트(여러 개 가능) 또는 반 전체 명렬표 엑셀·CSV 1개 / "
                "붙여넣기: 글을 직접 붙여넣기 / 화면 캡처·사진: 캡처·사진·스캔본",
            )

        input_text = ""
        review_files = []
        # 명렬표(반 전체) 모드 상태
        is_roster = False
        roster_mixed = False
        roster_df = None
        roster_name_col = None
        roster_text_col = None
        roster_major_col = None

        if input_method == FILE_INPUT_METHOD:
            with st.container(key="lp_drop"):
                review_files = st.file_uploader(
                    "파일 선택",
                    type=["txt", "hwp", "hwpx", "docx", "pdf", "csv", "xlsx"],
                    accept_multiple_files=True,
                    key="review_files",
                    label_visibility="collapsed",
                )
            st.caption(
                "학생 1명이면 파일 1개, 반 전체면 여러 개를 한 번에 고르세요. "
                "받는 형식: .txt · .hwp · .hwpx · .docx · .pdf(텍스트형은 바로 읽음 · 스캔본은 "
                f"'{IMAGE_INPUT_METHOD}') · 명렬표 .csv · .xlsx"
            )
            with st.expander("반 전체를 한 번에 올리려면"):
                st.markdown(
                    "**검토할 생기부를 올려주세요. 두 가지 방법 중 하나를 쓰면 됩니다.**\n\n"
                    "- **방법 1 — 학생마다 파일 하나** (한글·워드·PDF·텍스트): "
                    "학생 1명이면 1개, 반 전체면 여러 개를 한 번에 선택하세요. "
                    "파일명에 이름이나 번호를 넣어두면 결과를 구분하기 쉽습니다.\n"
                    "- **방법 2 — 반 전체가 한 표에 든 엑셀/CSV 1개**: "
                    "한 줄에 학생 한 명씩, 이름 칸과 생기부 내용 칸이 있는 표를 올리세요. "
                    "이 방법은 표 파일 **1개만** 올려야 하며 다른 파일과 섞을 수 없습니다."
                )
            remember_uploads("review_files", review_files)
            review_files = limit_files(review_files, "검토할")
            spreadsheet_files = [
                f for f in review_files if f.name.lower().endswith((".csv", ".xlsx"))
            ]
            # 파일명(예: '3반_김철수_세특.hwp')의 학생 이름은 항상 가린다.
            register_known_names(
                [
                    file_stem(f.name)
                    for f in review_files
                    if not f.name.lower().endswith((".csv", ".xlsx"))
                ]
            )
            if spreadsheet_files and len(review_files) > 1:
                # 명렬표와 다른 파일이 섞여 있으면 실행하지 않는다.
                roster_mixed = True
                st.error("❌ 명렬표는 단독으로 업로드해 주세요.")
            elif len(spreadsheet_files) == 1:
                # ── 명렬표(반 전체) 모드 ──
                is_roster = True
                f = spreadsheet_files[0]
                try:
                    roster_df = read_table_cached(f)
                except Exception as e:
                    st.error(f"❌ 명렬표를 읽지 못했습니다: {safe_error(e)}")
                    roster_df = None
                if roster_df is not None and not roster_df.empty:
                    st.success(f"✅ 명렬표 로드 완료 ({len(roster_df):,}행)")
                    st.dataframe(roster_df.head(5), width="stretch")
                    guess_name, guess_text = guess_roster_columns(roster_df)
                    cols = list(roster_df.columns)
                    c1, c2 = st.columns(2)
                    roster_name_col = c1.selectbox(
                        "이름 열", cols, index=cols.index(guess_name), key="roster_name_col"
                    )
                    roster_text_col = c2.selectbox(
                        "내용 열", cols, index=cols.index(guess_text), key="roster_text_col"
                    )
                    guess_major = guess_major_column(roster_df)
                    major_options = [NO_MAJOR_COL] + cols
                    roster_major_col = st.selectbox(
                        "희망 진로 열 (선택)",
                        major_options,
                        index=(
                            major_options.index(guess_major)
                            if guess_major in major_options
                            else 0
                        ),
                        key="roster_major_col",
                    )
                    st.caption(MAJOR_COL_HINT)
                    roster_major_col = (
                        None if roster_major_col == NO_MAJOR_COL else roster_major_col
                    )
                    try:
                        register_known_names(
                            [
                                n
                                for n, _, _ in roster_entries_cached(
                                    roster_df, roster_name_col, roster_text_col, roster_major_col
                                )
                            ]
                        )
                    except Exception:
                        pass
            elif len(review_files) == 1:
                try:
                    input_text = take_text(read_uploaded_cached(review_files[0]), "업로드한 파일")
                    if not input_text.strip():
                        # 빈 파일을 '문제 없음'으로 검토하지 않도록 막는다.
                        st.error(f"❌ {EMPTY_FILE_ERROR} — 파일에서 읽을 수 있는 글자가 없습니다.")
                        input_text = ""
                    else:
                        st.success(f"✅ 파일 로드 완료 ({len(input_text):,}자)")
                        with st.expander("업로드된 원문 미리보기"):
                            st.text(input_text[:2000] + ("…" if len(input_text) > 2000 else ""))
                except Exception as e:
                    scan_hint = (
                        f" 💡 스캔한 PDF라면 입력 방식에서 **{IMAGE_INPUT_METHOD}**를 골라 "
                        "PDF를 올려 보세요."
                        if "스캔" in str(e)
                        else ""
                    )
                    st.error(f"❌ 파일에서 텍스트를 추출하지 못했습니다: {safe_error(e)}{scan_hint}")
            elif len(review_files) > 1:
                st.info(f"📚 파일 **{len(review_files)}개** 업로드됨 — 반 전체 일괄 검토 모드")
        elif input_method == IMAGE_INPUT_METHOD:
            tx_text = render_image_input(api_key, add_target="input_text")
            st.markdown("##### 3단계: 검토할 글 (입력칸)")
            if (st.session_state.get("input_text") or "").strip():
                st.caption(IMAGE_INPUT_BOX_NOTE)
            render_added_note()
            box_text = render_review_input_box()
            # 입력칸에 넣은 글이 있으면 그것으로 검토한다. 비어 있으면 예전처럼 읽은 글로 검토.
            input_text = box_text if box_text.strip() else tx_text
        else:
            render_added_note()
            input_text = render_review_input_box()

        # 개인정보 마스킹 자동 제안 (단일 파일 미리보기 / 직접 붙여넣기)
        if input_text.strip():
            render_mask_suggestions([input_text], mask_words_raw, "mode1_input")

        # 전송 전 개인정보 가드 — 단일 검토(붙여넣기·단일 파일·이미지 전사본)는 미리보기 + 게이트.
        send_ok = render_send_preview(input_text) if input_text.strip() else True
        # 일괄 모드(명렬표·여러 파일)도 같은 공통 게이트를 거친다(학생별 미리보기는 선택).
        if is_roster and not roster_mixed and roster_df is not None and not roster_df.empty:
            send_ok = render_batch_send_preview(
                lambda: [
                    (n, cap_text(t, MAX_TEXT_CHARS)[0])
                    for n, t, _ in roster_entries_cached(
                        roster_df, roster_name_col, roster_text_col, roster_major_col
                    )[:MAX_BATCH]
                ],
                "risk_ack_batch_review",
            ) and send_ok
        elif len(review_files) > 1:
            send_ok = render_batch_send_preview(
                lambda: load_files_safely(review_files), "risk_ack_batch_review"
            ) and send_ok

    with st.container(key="lp_action_review"):
        run = st.button(
            RUN_REVIEW_LABEL,
            key="btn_run_review",
            type="primary",
            width="stretch",
            disabled=not send_ok,
        )
        render_action_status(
            api_key,
            gate_ok=send_ok,
            need="" if (input_text.strip() or review_files) else "검토할 텍스트를 입력하거나 파일을 올리세요",
        )
    # AI 꺼짐 안내는 붙는 실행 영역 밖에 — 아래 붙는 바가 두꺼워져 결과를 가리지 않게
    if not api_key.strip():
        st.caption(f"ℹ️ AI 기능이 꺼져 있어도 {RUN_REVIEW_LABEL}로 AI 없이 기본 검사(금지 패턴·문체·오류 리포트)는 할 수 있어요.")

    if run:
        # 키가 없으면 외부 호출 없이 규칙 기반 결과만 만든다(이전에는 아무 결과 없이 멈췄다).

        if roster_mixed:
            st.error("❌ 명렬표는 단독으로 업로드해 주세요. 명렬표만 남기고 다시 실행해 주세요.")
            stop_run()

        if is_roster:
            # ── 명렬표(반 전체) 일괄 검토 ──
            if roster_df is None or roster_df.empty:
                st.warning("⚠️ 명렬표에서 읽을 데이터가 없습니다.")
                stop_run()
            entries = roster_entries_cached(
                roster_df, roster_name_col, roster_text_col, roster_major_col
            )
            if not entries:
                st.warning("⚠️ 이름·내용이 모두 채워진 행이 없습니다. 열 선택을 확인해 주세요.")
                stop_run()

            reset_review_state()

            inputs = prepare_batch_inputs(
                [(name, text, "", entry_major) for name, text, entry_major in entries],
                "명렬표 학생",
            )
            # 전송 직전, 실제 본문·학생별 진로에서 개인정보를 추가 탐지해
            # 확장 맵으로 일괄 전송한다.
            batch_map, _ = masked_ctx(
                [t for _, t, _, _ in inputs]
                + [m for _, _, _, m in inputs if m]
                + [major]
            )
            st.session_state["batch_review"] = run_batch_review_pipeline(
                inputs, major, api_key, custom_words, batch_map
            )
            # '명렬표에 결과 붙여 내려받기'용: 같은 표·열일 때만 원본에 결과를 붙인다.
            st.session_state["batch_review_src"] = {
                "sig": _df_sig(roster_df),
                "name_col": roster_name_col,
                "text_col": roster_text_col,
            }
            record_history(f"명렬표 일괄 검토 {len(inputs)}건", "")
        elif len(review_files) > 1:
            # ── 일괄 검토 (여러 파일) ──
            reset_review_state()

            stems = unique_names([file_stem(f.name) for f in review_files])

            # 파일 읽기는 메인 스레드에서 (UploadedFile은 스레드 안전하지 않음)
            # 파일 업로드에는 학생별 진로 정보가 없으므로 ""(사이드바 값 사용)
            inputs = []
            for f, stem in zip(review_files, stems):
                try:
                    inputs.append((stem, read_uploaded_cached(f), "", ""))
                except Exception as e:
                    inputs.append((stem, "", safe_error(e), ""))
            inputs = prepare_batch_inputs(inputs, "업로드한 파일")

            batch_map, _ = masked_ctx([t for _, t, _, _ in inputs] + [major])
            st.session_state["batch_review"] = run_batch_review_pipeline(
                inputs, major, api_key, custom_words, batch_map
            )
            record_history(f"일괄 검토 {len(inputs)}건", "")
        else:
            # ── 단일 검토 ──
            if not input_text.strip():
                st.warning("⚠️ 심사할 텍스트를 먼저 입력해 주세요.")
                stop_run()

            reset_review_state()

            single_map, _ = masked_ctx([input_text, major])
            segments = split_by_subject(input_text)
            if len(segments) > 1:
                st.info(
                    f"📚 {len(segments)}개 과목 감지됨 — 과목별로 결과를 분류해 보여드립니다."
                )
            with st.spinner(f"기본 검사 + AI 문맥 검사 중… ({AI_MODEL})"):
                # 과목이 여러 개면 과목별로 병렬 검토하고, 실패한 과목만 규칙 기반으로 대체한다.
                # AI 실패(키·크레딧·할당량·네트워크·JSON)는 ai_ok=False로 저장해 구분하고,
                # 검토 실행 버튼으로 바로 재시도할 수 있다.
                result = review_with_fallback(
                    input_text, segments, major, api_key, custom_words, single_map, parallel=True
                )
                st.session_state["review_result"] = result
                if result.get("ai_ok"):
                    note_ai_ok()
                    record_history(f"검토: {len(result['findings'])}건 검출", input_text)
                else:
                    note_ai_error(result.get("ai_error", ""))
                    partial = 0 < len(result.get("ai_failed_subjects") or []) < len(segments)
                    tag = "일부 과목 AI 없이 기본 검사" if partial else "AI 없이 기본 검사 결과만"
                    record_history(
                        f"검토({tag}): {len(result['findings'])}건 검출", input_text
                    )

    # ── 검토 실행 전에도 입력 텍스트만으로 오탈자 검사 가능 ──
    if input_text.strip() and not st.session_state.get("review_result"):
        with st.container(border=True, key="lp_card_review_proof"):
            render_step("+", "먼저 오탈자만 검사하기 (선택)")
            pre_map, pre_auto = masked_ctx([input_text, major])
            render_auto_mask_note(pre_auto)
            # 같은 본문의 검토 게이트(risk_ack) 확인 결과를 그대로 쓴다(체크박스 중복 방지).
            render_proofread_block(
                input_text, api_key, pre_map, "proofread_review", send_ok=send_ok
            )

    # ── 단일 검토 결과 렌더링 ──
    # 순서: 결과 요약(지표) → 오류 리포트 → 표시된 곳(하이라이트·대체 표현) → 수정본 → 추가 점검.
    # 탭은 경고를 가릴 수 있어 쓰지 않고, 위에서 아래로 읽히는 구역으로 나눈다.
    review = st.session_state.get("review_result")
    if review:
        with st.container(border=True, key="lp_card_review_2"):
            head_l, head_r = st.columns([4, 1], vertical_alignment="bottom")
            render_step(2, "찾은 곳 보기", container=head_l, status="완료")
            render_guide_applied()
            # 입력 서명: 지금 입력란 본문(파일·붙여넣기·읽어 낸 글). 다른 학생 본문으로 바뀌면 숨긴다.
            review_input_sig = text_sig(input_text)
            render_undo_button(
                "review_result", "재검토 이전 결과", "undo_review", container=head_r,
                sig=review_input_sig,
            )
            if not review.get("ai_ok", True):
                render_ai_failure_notice(review.get("ai_error", ""))

            # 이 검토 본문에 대한 확장 마스킹 맵 (수정본·품질·오탈자 모두 이 맵을 공유)
            rev_map, rev_auto = masked_ctx([review["text"], major])
            render_auto_mask_note(rev_auto)

            review_segments = review.get("segments") or []
            multi_subject = len(review_segments) > 1
            # 통합 오류 리포트(줄·문장별) — 모든 점검 결과를 원문 전체 기준 위치로 한 표에 모은다.
            if multi_subject:
                proof_states = [
                    get_proofread(f"proofread_review__{idx}", seg_text)
                    for idx, (_s, seg_text) in enumerate(review_segments)
                ]
            else:
                proof_states = [get_proofread("proofread_review", review["text"])]
            report_proof = [it for items in proof_states for it in (items or [])]
            ignored_single = effective_ignored(review["findings"], "ign_single")
            report_rows = build_issue_report(
                review["text"], review["findings"], report_proof, review_segments, ignored_single
            )
            render_review_summary(
                review["text"],
                filter_ignored(review["findings"], ignored_single),
                proof_states,
                neis_limit,
            )

            report_rows = render_issue_report(
                review["text"],
                review["findings"],
                report_proof,
                review_segments,
                ignored_single,
                "single",
                rows=report_rows,
                empty_note="오류 리포트: 표시할 항목이 없습니다.",
            )

        with st.container(border=True, key="lp_card_review_3"):
            render_step(
                3, "고치기 — 표시된 곳·대체 표현",
                status="완료" if st.session_state.get("revised_text") else "지금 할 일",
            )
            findings = render_ignore_control(review["findings"], "ign_single")
            if multi_subject:
                # 과목별 분류 모드 — 과목마다 검출·문체·오탈자를 따로 보여 준다.
                render_subject_sections(
                    review_segments,
                    findings,
                    api_key,
                    rev_map,
                    neis_limit,
                    "proofread_review",
                    report_rows=report_rows,
                )
            else:
                show_review_output(review["text"], findings)
            render_sentence_alternatives(review["text"], findings, "review")

        next_step = 4
        if findings:
            with st.container(border=True, key="lp_card_review_4"):
                render_step(
                    next_step, "내려받기 — 수정본 만들기",
                    status="완료" if st.session_state.get("revised_text") else "",
                )
                next_step += 1
                rewrite_ok = render_risk_gate(
                    [review["text"], major], "risk_ack_rewrite", rev_map, inherit=True
                )
                if st.button(
                    REWRITE_LABEL,
                    width="stretch",
                    disabled=not rewrite_ok,
                ):
                    if not api_key.strip():
                        st.warning(f"⚠️ {AI_OFF_MESSAGE}")
                    else:
                        with st.spinner(f"수정본 만드는 중… ({AI_MODEL})"):
                            try:
                                revised = rewrite_with_gemini(
                                    apply_mask(review["text"], rev_map),
                                    mask_findings(findings, rev_map),
                                    apply_mask(major, rev_map),
                                    api_key,
                                    **_review_guide_kw(),
                                )
                                prev_revised = st.session_state.get("revised_text")
                                if (
                                    undo_context(st.session_state, "revised_text", review_input_sig)
                                    and prev_revised
                                ):
                                    push_undo("revised_text", prev_revised)
                                st.session_state["revised_text"] = remove_mask(
                                    revised, rev_map
                                )
                                record_history("수정본", st.session_state["revised_text"])
                            except Exception as e:
                                st.error(ai_fail_text(e))
                render_action_status(api_key, gate_ok=rewrite_ok)

                revised = st.session_state.get("revised_text", "")
                if revised:
                    # key 있는 편집칸: 교사가 고친 내용이 분량·재검사·다운로드·재검토에 반영된다.
                    revised = editable_text("revised_text", "revised_edit", REVISED_EDIT_LABEL, 250)
                    if _diff_html is not None and revised != review["text"]:
                        with st.expander("🔀 원문과 바뀐 곳 보기", expanded=False):
                            try:
                                st.markdown(
                                    _diff_html(review["text"], revised), unsafe_allow_html=True
                                )
                            except Exception:
                                st.caption("바뀐 곳을 표시하지 못했습니다.")
                    render_undo_button(
                        "revised_text", "수정본", "undo_revised", sig=review_input_sig
                    )
                    render_length_metrics(revised, neis_limit)
                    # 수정본에도 개인정보가 남아 있을 수 있으므로 원문+수정본으로 다시 확장
                    rev2_map, rev2_auto = masked_ctx([review["text"], revised, major])
                    render_auto_mask_note(rev2_auto)
                    render_length_adjuster(
                        "revised_text", api_key, rev2_map, neis_limit, "revised"
                    )
                    def _apply_revised_polish(old: str, new: str) -> None:
                        undo_context(st.session_state, "revised_text", review_input_sig)
                        push_undo("revised_text", old)
                        st.session_state["revised_text"] = new

                    render_polish_button(
                        "revised_text",
                        neis_limit or None,
                        "revised",
                        extra_texts=[review["text"]],
                        on_apply=_apply_revised_polish,
                        **_review_guide_kw(),
                    )

                    recheck = rule_recheck_cached(revised, custom_words)
                    if recheck:
                        st.warning(
                            "⚠️ 수정본에서 기본 검사 금지 패턴이 여전히 검출됩니다: "
                            + ", ".join(f"「{safe_md(f['word'])}」" for f in recheck)
                        )
                    else:
                        st.success("✅ 수정본에서 기본 검사 금지 패턴이 검출되지 않았습니다.")

                    recheck_ok = render_risk_gate(
                        [revised, major], "risk_ack_recheck", rev2_map, inherit=True
                    )
                    # NEIS 입력 전 마지막 확인(경고 한 줄 + 체크리스트)은 내보내기 안내·다운로드 버튼 위에 둔다.
                    render_final_checklist("revised")
                    render_export_notice()
                    col_dl, col_re = st.columns(2)
                    col_dl.download_button(
                        "📥 수정본 TXT 다운로드",
                        data=revised.encode("utf-8"),
                        file_name="생기부_수정본.txt",
                        mime="text/plain",
                        width="stretch",
                    )
                    # 수정본을 새 원문으로 삼아 검토 루프를 다시 돈다
                    if col_re.button(
                        RECHECK_LABEL,
                        width="stretch",
                        disabled=not recheck_ok,
                    ):
                        with st.spinner(f"수정본 다시 검사 중… ({AI_MODEL})"):
                            new_segments = split_by_subject(revised)
                            new_review = review_with_fallback(
                                revised, new_segments, major, api_key, custom_words, rev2_map,
                                parallel=True,
                            )
                            if not new_review.get("ai_ok") and not new_review.get("ai_failed_subjects"):
                                # 본문 전체가 AI 검사에 실패하면(과목 일부 실패가 아님) 이전 결과를 덮지 않고 오류만 보여 준다.
                                st.error(f"❌ 다시 검사 실패: {new_review.get('ai_error', '')}")
                            else:
                                # 입력 맥락이 바뀌었으면 옛 스택을 비운 뒤 지금 결과만 넣는다.
                                undo_context(st.session_state, "review_result", review_input_sig)
                                push_undo("review_result", dict(review))
                                st.session_state["review_result"] = new_review
                                for k in ("revised_text", "quality_review", "proofread_review"):
                                    st.session_state.pop(k, None)
                                record_history(
                                    f"수정본 재검토: {len(new_review['findings'])}건 검출", revised
                                )
                                st.rerun()
                    render_action_status(api_key, gate_ok=recheck_ok)

        with st.container(border=True, key="lp_card_review_5"):
            render_step("+", "추가 점검 — 문체·품질·오탈자")
            if not multi_subject:
                render_style_warnings(review["text"], chart=True)
            render_quality_block(
                apply_mask(review["text"], rev_map),
                major,
                api_key,
                "quality_review",
                mask_map=rev_map,
            )

            st.divider()
            render_proofread_block(review["text"], api_key, rev_map, "proofread_review")

    # ── 일괄 검토 결과 렌더링 ──
    batch_review = st.session_state.get("batch_review")
    if batch_review:
        st.divider()
        render_step(2, f"일괄 검토 결과 ({len(batch_review)}건)")
        render_guide_applied()

        failed = [b for b in batch_review if b["error"]]
        ok = [b for b in batch_review if not b["error"]]
        if failed:
            reasons = list(dict.fromkeys(b["error"] for b in failed if b.get("error")))
            st.error(
                "❌ 검토 실패: "
                + ", ".join(b["name"] for b in failed)
                + (" — " + " / ".join(reasons[:3]) if reasons else "")
            )
        ai_failed = [b for b in ok if not b.get("ai_ok", True)]
        if ai_failed:
            # 같은 원인(키·크레딧)이면 메시지가 같으므로 중복을 줄여 보여 준다.
            msgs = list(dict.fromkeys(b.get("ai_error", "") for b in ai_failed if b.get("ai_error")))
            render_ai_failure_notice(" / ".join(msgs), [b["name"] for b in ai_failed])
        # AI 검사가 실패한 학생만 다시 검토(성공한 학생 결과·후처리는 그대로 둔다).
        render_review_retry(batch_review)

        # 개인정보 마스킹 자동 제안 (반 전체 텍스트 기반)
        render_mask_suggestions(
            [b["text"] for b in ok], mask_words_raw, "mode1_batch"
        )

        # 일괄 후처리(수정본·품질·오탈자)에서 공유할 확장 마스킹 맵
        def entry_major(b: dict) -> str:
            """학생별 진로가 있으면 그것을, 없으면 사이드바 진로를 쓴다."""
            return (b.get("major") or "").strip() or major

        # 학생별 진로가 하나라도 있으면 표·상세에 진로를 함께 보여 준다.
        has_own_major = any((b.get("row_major") or "").strip() for b in ok)

        # 분량 맞추기는 수정본도 보내므로 수정본까지 넣어 맵을 만든다(게이트와 전송 맵 일치).
        bpost_texts = (
            [b["text"] for b in ok]
            + [b["revised"] for b in ok if b.get("revised")]
            + [b["major"] for b in ok if b.get("major")]
            + [major]
        )
        bpost_map, bpost_auto = masked_ctx(bpost_texts)
        render_auto_mask_note(bpost_auto)

        # 반 전체 오탐(false-positive) 무시 컨트롤 (모든 검출어 대상)
        all_findings = [f for b in ok for f in b["findings"]]
        render_ignore_control(all_findings, "ign_batch")
        ignored_now = set(st.session_state["ignored_words"])

        # 반 전체 요약표 (화면 맨 위 분량 기준으로 계산)
        count_label = "NEIS 바이트" if use_bytes else "글자 수"
        eff_limit = neis_limit * 3 if use_bytes else neis_limit
        unit = "byte" if use_bytes else "자"
        summary_rows = []
        any_revised = any(b.get("revised") for b in ok)
        for b in ok:
            b_findings = filter_ignored(b["findings"], ignored_now)
            n_violation = sum(
                1 for f in b_findings if f.get("severity", "위반") == "위반"
            )
            n_caution = len(b_findings) - n_violation
            top_words = ", ".join(f["word"] for f in b_findings[:3])
            # 분량은 내보내기·일괄 맞추기와 같은 본문(수정본 우선)으로 잰다.
            measured = b.get("revised") or b["text"]
            count = neis_bytes(measured) if use_bytes else len(measured)
            row = {
                "학생(파일명)": b["name"],
                count_label: count,
                "분량": (
                    f"{count - eff_limit}{unit} 초과"
                    if eff_limit and count > eff_limit
                    else "이내"
                )
                if eff_limit
                else "-",
                "위반": n_violation,
                "주의": n_caution,
                "주요 검출 표현": top_words,
            }
            if any_revised:
                row["분량 본문"] = "수정본" if b.get("revised") else "원문"
            if has_own_major:
                row["진로"] = entry_major(b)
            if ai_failed:
                row["AI 검토"] = "완료" if b.get("ai_ok", True) else "실패(AI 없이 기본 검사만)"
            if b.get("quality"):
                avg = quality_avg(b["quality"])
                row["품질(5점)"] = f"{avg:.1f}" if avg is not None else "-"
            if b.get("proofread") is not None:
                row["오탈자"] = len(b["proofread"])
            summary_rows.append(row)
        if summary_rows:
            # 판정 배너: 학생 수 기준 한 줄 (아래 표·학생별 상세는 그대로)
            _n_ban = sum(1 for r in summary_rows if r["위반"])
            _n_chk = sum(1 for r in summary_rows if not r["위반"] and r["주의"])
            _n_all = len(summary_rows)
            if _n_ban:
                render_verdict_banner(
                    "ban",
                    f"🔴 위반 있는 학생 {_n_ban}명 / {_n_all}명 — 꼭 고쳐야 해요",
                    f"확인 필요만 있는 학생 {_n_chk}명도 함께 봐 주세요" if _n_chk else "",
                )
            elif _n_chk:
                render_verdict_banner(
                    "chk", f"🟡 확인 필요 학생 {_n_chk}명 / {_n_all}명 — 직접 확인해 주세요"
                )
            else:
                render_verdict_banner(
                    "ok", f"🟢 찾은 항목 없음 ({_n_all}명)", "문제가 없다는 보장은 아닙니다 — 교사가 확인해 주세요."
                )
            summary_df = pd.DataFrame(summary_rows)

            def _highlight_over(col: pd.Series) -> list[str]:
                return [
                    "background-color: #FEE4E2; color: #912018; font-weight: 700;"
                    if isinstance(v, str) and "초과" in v
                    else ""
                    for v in col
                ]

            st.dataframe(
                summary_df.style.apply(_highlight_over, subset=["분량"]),
                width="stretch",
                hide_index=True,
            )
            # 오탐 무시 목록을 반영한 사본으로 엑셀 생성 (요약표와 일관성 유지)
            ok_filtered = [
                {**b, "findings": filter_ignored(b["findings"], ignored_now)}
                for b in ok
            ]
            render_export_notice("batch")
            dl_csv, dl_xlsx, dl_neis = st.columns(3)
            dl_csv.download_button(
                "📥 반 전체 검토 요약 CSV 다운로드",
                data=safe_csv_bytes(summary_df),
                file_name="생기부_일괄검토_요약.csv",
                mime="text/csv",
                width="stretch",
            )
            # 엑셀은 무거우므로(50명 ≈ 수 초) 누를 때만 만든다(data=callable, 1.59+).
            _wb_rows, _wb_limit = ok_filtered, neis_limit
            dl_xlsx.download_button(
                "📊 종합 결과 엑셀 다운로드",
                data=lambda: build_batch_workbook(_wb_rows, _wb_limit),
                file_name="생기부_일괄검토_종합.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                width="stretch",
            )
            dl_neis.download_button(
                "🗂️ 나이스 입력용 엑셀",
                data=lambda: build_neis_workbook(_wb_rows, _wb_limit),
                file_name="생기부_나이스입력.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                width="stretch",
            )
            # 명렬표로 검토했고 같은 표가 아직 올라와 있으면 원본 표에 결과 열을 붙여 준다.
            _src = st.session_state.get("batch_review_src") or {}
            if (
                _src
                and is_roster
                and roster_df is not None
                and not roster_df.empty
                and _src.get("sig") == _df_sig(roster_df)
                and _src.get("name_col") in roster_df.columns
                and _src.get("text_col") in roster_df.columns
            ):
                _rt_df, _rt_batch, _rt_src = roster_df, list(batch_review), dict(_src)
                st.download_button(
                    "📋 명렬표에 결과 붙여 내려받기",
                    data=lambda: safe_xlsx_bytes(
                        build_roster_roundtrip(
                            _rt_df, _rt_batch, _rt_src["text_col"], _rt_src["name_col"]
                        ),
                        "명렬표",
                    ),
                    file_name="명렬표_검토결과.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    key="dl_roster_roundtrip_review",
                    help="올린 명렬표의 행 순서·빈 행을 그대로 두고 오른쪽에 수정본·NEIS 바이트·상태 열을 붙입니다.",
                )

        # ── 일괄 후처리: 수정본 / 품질 진단 / 오탈자 ──
        render_step(3, BATCH_POST_TITLE)
        st.caption(
            "반 전체에 대해 수정본 생성·품질 진단·오탈자 검사를 병렬로 실행합니다. "
            "결과는 요약표와 학생별 상세에 반영됩니다."
        )
        targets = [b for b in ok if filter_ignored(b["findings"], ignored_now)]
        bpost_ok = render_risk_gate(bpost_texts, "risk_ack_bpost", bpost_map)
        render_action_status(api_key, gate_ok=bpost_ok)
        col_rev, col_q, col_p, col_len = st.columns(4)

        # 내보내기와 동일한 기준(수정본 우선, 없으면 원문)으로 분량 초과를 판정한다.
        def export_text(b: dict) -> str:
            return b.get("revised") or b.get("text", "")

        render_bulk_length_fit(
            ok,
            export_text,
            "revised",
            api_key,
            neis_limit,
            use_bytes,
            "batch_review",
            container=col_len,
            send_ok=bpost_ok,
            send_map=bpost_map,
        )

        if col_rev.button(
            f"✏️ 전체 수정본 생성 ({len(targets)}명)",
            width="stretch",
            disabled=not (targets and bpost_ok),
        ):
            def _revise_job(idx: int) -> tuple[str, str]:
                b = targets[idx]
                try:
                    masked_findings = mask_findings(
                        filter_ignored(b["findings"], ignored_now), bpost_map
                    )
                    revised = rewrite_with_gemini(
                        apply_mask(b["text"], bpost_map),
                        masked_findings,
                        apply_mask(entry_major(b), bpost_map),
                        api_key,
                        **_review_guide_kw(),
                    )
                    return remove_mask(revised, bpost_map), ""
                except Exception as e:
                    return "", safe_error(e)

            outs = run_parallel(len(targets), _revise_job, "수정본 생성 중…")
            for b, (revised, err) in zip(targets, outs):
                b["revised"], b["revised_error"] = revised, err
            st.rerun()

        if col_q.button(
            f"🏅 전체 품질 진단 ({len(ok)}명)",
            width="stretch",
            disabled=not (ok and bpost_ok),
        ):
            def _quality_job(idx: int) -> tuple[dict | None, str]:
                b = ok[idx]
                try:
                    return (
                        remove_mask_deep(
                            assess_quality_with_gemini(
                                apply_mask(b["text"], bpost_map),
                                apply_mask(entry_major(b), bpost_map),
                                api_key,
                            ),
                            bpost_map,
                        ),
                        "",
                    )
                except Exception as e:
                    return None, safe_error(e)

            outs = run_parallel(len(ok), _quality_job, "품질 진단 중…")
            for b, (q, err) in zip(ok, outs):
                b["quality"], b["quality_error"] = q, err
            st.rerun()

        if col_p.button(
            f"🔤 전체 오탈자 검사 ({len(ok)}명)",
            width="stretch",
            disabled=not (ok and bpost_ok),
        ):
            def _proofread_job(idx: int) -> tuple[list | None, str]:
                b = ok[idx]
                try:
                    items = proofread_with_gemini(
                        apply_mask(b["text"], bpost_map), api_key
                    )
                    for it in items:
                        it["wrong"] = remove_mask(it["wrong"], bpost_map)
                        it["correct"] = remove_mask(it["correct"], bpost_map)
                    return items, ""
                except Exception as e:
                    return None, safe_error(e)

            outs = run_parallel(len(ok), _proofread_job, "오탈자 검사 중…")
            for b, (items, err) in zip(ok, outs):
                b["proofread"], b["proofread_error"] = items, err
            st.rerun()

        post_errors = [
            f"{b['name']}({kind}): {b.get(key)}"
            for b in ok
            for kind, key in (
                ("수정본", "revised_error"),
                ("품질", "quality_error"),
                ("오탈자", "proofread_error"),
                ("분량", "length_error"),
            )
            if b.get(key)
        ]
        if post_errors:
            st.error("❌ 일부 후처리 실패 — " + " / ".join(post_errors))

        revised_ok = [b for b in ok if b.get("revised")]
        if revised_ok:
            _rev_entries = [(f"{b['name']}_수정본.txt", b["revised"]) for b in revised_ok]
            st.download_button(
                "📥 전체 수정본 ZIP 다운로드",
                data=lambda: build_zip(_rev_entries),
                file_name="생기부_수정본_일괄.zip",
                mime="application/zip",
            )

        # 수정본 일괄 치환 (수정본이 있는 학생에게만 적용됩니다)
        st.caption("아래 치환은 **수정본이 있는 학생에게만** 적용됩니다.")
        render_replace_control("batch_review", "revised", "batch_review_replace")

        # 개인별 종합 리포트 ZIP (검출/수정본/품질/오탈자 등 실행된 결과 모두 포함)
        if ok:
            _rep_students, _rep_limit = [dict(b) for b in ok], neis_limit
            st.download_button(
                "📥 개인별 종합 리포트 ZIP 다운로드",
                data=lambda: build_zip(
                    [
                        (f"{b['name']}_리포트.txt", build_student_report(b, _rep_limit))
                        for b in _rep_students
                    ]
                ),
                file_name="생기부_개인별_리포트.zip",
                mime="application/zip",
            )

        # 학생 간 유사도 검사
        render_sub("학생 간 유사도 검사")
        render_similarity_section([(b["name"], b["text"]) for b in ok], "batch_review")

        # 학생별 상세 — 요약표·필터·학생 이동으로 보고 싶은 학생만 펼친다(한 번에 최대 20명).
        render_sub("학생별 상세 결과")
        _rv_visible, _rv_open = render_batch_navigator(
            [{**b, "findings": filter_ignored(b.get("findings") or [], ignored_now)} for b in batch_review],
            "review",
        )
        _rv_set = set(_rv_visible)
        for b in ok:
            if b["name"] not in _rv_set:
                continue
            b_findings = filter_ignored(b["findings"], ignored_now)
            n_found = len(b_findings)
            label = f"📄 {b['name']} — {len(b['text']):,}자, 검출 {n_found}건"
            if not b.get("ai_ok", True):
                label += " (AI 없이 기본 검사만)"
            with st.expander(label, expanded=b["name"] == _rv_open):
                if not b.get("ai_ok", True):
                    st.caption(f"🤖 AI 검토 실패 — AI 없이 기본 검사 결과만 표시. {AI_FAIL_CAPTION}")
                if has_own_major:
                    st.caption(f"🎯 희망 진로: {safe_md(entry_major(b))}")
                if b_findings:
                    render_highlight_box(
                        b["text"],
                        [f["word"] for f in b_findings],
                        {f["word"]: f.get("severity", "위반") for f in b_findings},
                    )
                    st.dataframe(
                        findings_to_df(b_findings),
                        width="stretch",
                        hide_index=True,
                    )
                else:
                    st.success("검출된 기재 금지 표현이 없습니다.")
                # 과목별로 분리 검토된 학생은 과목별 소계를 함께 보여 준다.
                if len(b.get("segments", [])) > 1:
                    counts = Counter(f.get("subject", "") for f in b_findings)
                    subtotal = ", ".join(
                        f"{s} {n}건" for s, n in counts.items() if s
                    )
                    if subtotal:
                        st.caption("과목별: " + subtotal)
                for w in style_check_cached(b["text"]):
                    st.warning(defang_md(w))

                if b.get("revised"):
                    # key가 있는 text_area는 value가 바뀌어도 옛 값을 보여 주므로(일괄 맞추기·치환
                    # 결과가 안 보이던 문제) 원본이 바뀌면 위젯 값을 맞추고, 교사가 고친 값은 저장한다.
                    b["revised"] = synced_text_area(
                        st,
                        "✏️ 수정본",
                        f"batch_revised_{b['name']}",
                        b["revised"],
                        height=180,
                    )
                    if b.get("length_note"):
                        st.caption(f"📏 분량 맞추기: {b['length_note']}")
                    recheck = rule_recheck_cached(b["revised"], custom_words)
                    if recheck:
                        st.warning(
                            "⚠️ 수정본에서 규칙 기반 금지 패턴이 여전히 검출됩니다: "
                            + ", ".join(f"「{safe_md(f['word'])}」" for f in recheck)
                        )

                if b.get("quality"):
                    st.divider()
                    render_quality_compact(b["quality"])

                if b.get("proofread") is not None:
                    st.divider()
                    if not b["proofread"]:
                        st.success("🔤 발견된 오탈자가 없습니다.")
                    else:
                        st.markdown(f"**🔤 오탈자 {len(b['proofread'])}건**")
                        st.dataframe(
                            pd.DataFrame(b["proofread"]).rename(
                                columns={
                                    "wrong": "잘못된 표기",
                                    "correct": "교정안",
                                    "reason": "사유",
                                }
                            ),
                            width="stretch",
                            hide_index=True,
                        )
        render_more_details("review")
    _render_review_stepper()

# ══════════════════════════════════════════════
# 사용 안내
# ══════════════════════════════════════════════
# 모드 2의 '작성 영역' 선택은 여기서 한 번만 그려진다. 창체·행특이면 전용 화면을,
# 교과 세특이면(None) 아래 else의 기존 세특 흐름을 그대로 탄다.
elif mode == MODE_DRAFT and (_act_sec := render_draft_section_chooser()) is not None:
    render_activity_draft(_act_sec)

elif mode == MODE_GUIDE:
    render_guide()

# ══════════════════════════════════════════════
# ══════════════════════════════════════════════
# 모드 2: 세특 초안 작성
# ══════════════════════════════════════════════
else:
    # 진행 표시: 초안 없음 → 1 정보 넣기 / 초안 있음 → 3 점검·내보내기
    _draft_stepper = st.empty()

    def _render_draft_stepper() -> None:
        has = bool(
            st.session_state.get("draft_text")
            or st.session_state.get("batch_drafts")
            or st.session_state.get("draft_variants")
        )
        render_stepper(DRAFT_STEPS, 3 if has else 1, container=_draft_stepper)

    _render_draft_stepper()
    with st.container(border=True, key="lp_card_draft_1"):
        render_step(
            1, "초안 작성 정보 입력",
            status="완료" if (
                st.session_state.get("draft_text")
                or st.session_state.get("batch_drafts")
                or st.session_state.get("draft_variants")
            ) else "지금 할 일",
        )
        # 외부 전송 안내(사이드바가 접힌 모바일에서도 보이게). 첫 화면에선 소개 아래 같은 경고가 있다.
        if not _fresh:
            st.warning(send_trust_line(image=draft_image_selected()))
        st.caption(
            "자기평가서 파일을 **여러 개 올리면 학생별로 일괄 생성**되고, "
            "없으면 수행평가 내용을 기반으로 1건을 작성합니다."
        )

        draft_category = category_for_neis_item(neis_item)
        st.caption(
            f"✏️ 작성 항목: **{draft_category}** — 위 '작성 영역' 선택을 따릅니다."
        )

        if draft_category == "세특":
            subject = st.text_input(
                "과목명", placeholder="예: 정보, 수학Ⅰ, 여행지리 …", key="draft_subject", max_chars=200
            )
        else:
            subject = st.text_input(
                "활동명 (선택)",
                placeholder="예) 학급 자치회, 진로 박람회 …",
                key="draft_subject",
                max_chars=200,
            )
        # 희망 진로/학과(선택) — 과목명 바로 아래(사이드바에서 옮김). 전역 major를 이 실행 값으로 맞춘다.
        render_major_input()

        def insert_activity_summary() -> None:
            """요약을 '수행평가 활동 내용' 입력란에 넣는다 (기존 내용이 있으면 아래에 덧붙임).

            on_click 콜백은 위젯 생성 전에 실행되므로 위젯 key에 직접 대입할 수 있다.
            """
            summary = (st.session_state.get("activity_summary") or "").strip()
            if not summary:
                return
            current = (st.session_state.get("performance_text") or "").strip()
            st.session_state["performance_text"] = (
                f"{current}\n\n{summary}" if current else summary
            )

        with st.expander("📄 수행평가 자료에서 요약 가져오기 (선택)", expanded=False):
            st.caption(
                "학생이 낸 수행평가 결과물(PDF·한글·워드 등)을 올리면, 학생이 무엇을 했는지 "
                "요약해 드립니다. 요약을 아래 '수행평가 활동 내용' 칸에 바로 넣을 수 있습니다."
            )
            with st.container(key="lp_cards_input_act"):
                act_method = st.radio(
                    "자료 형식",
                    [EVAL_FILE_METHOD, EVAL_IMAGE_METHOD],
                    captions=["PDF·한글·워드·텍스트", "캡처·사진·스캔본"],
                    horizontal=True,
                    key="activity_input_method",
                    help="파일: PDF·한글·워드·텍스트 / 화면 캡처·사진: 캡처·사진·스캔본",
                )
            activity_file = None
            activity_raw, activity_err = "", ""
            if act_method == EVAL_IMAGE_METHOD:
                # 결과물 캡처·사진도 같은 이미지 파이프라인(동의·전사본 편집·대조 검증)으로 읽는다.
                activity_raw = render_image_input(
                    api_key, prefix="act_", what="수행평가 자료", run_label=SUMMARIZE_LABEL
                )
            else:
                activity_file = st.file_uploader(
                    "수행평가 자료 파일 (PDF·한글·워드·텍스트)",
                    type=["pdf", "hwp", "hwpx", "docx", "txt"],
                    key="activity_file",
                )
                remember_uploads("activity_file", activity_file)
            # 전송 전 점검을 위해 파일을 먼저 읽는다(세션 캐시 — rerun마다 다시 해석하지 않음).
            if activity_file is not None:
                try:
                    # 스캔 PDF는 서버 안에서 글자 인식(OCR)을 하므로 시간이 걸린다.
                    with st.spinner(
                        "파일에서 글자를 읽는 중… (스캔 문서는 시간이 더 걸립니다)"
                    ):
                        activity_raw = take_text(
                            read_uploaded_cached(activity_file), "수행평가 자료 파일"
                        )
                except Exception as e:
                    activity_err = safe_error(e)
            act_map, act_auto = masked_ctx([activity_raw, subject])
            act_ok = render_risk_gate(
                [activity_raw, subject], "risk_ack_activity", act_map, inherit=True
            )
            if st.button(
                SUMMARIZE_LABEL,
                key="activity_summarize",
                disabled=(activity_file is None and not activity_raw.strip()) or not act_ok,
                width="stretch",
            ):
                if not api_key.strip():
                    st.warning(f"⚠️ {AI_OFF_MESSAGE}")
                else:
                    if activity_err:
                        st.warning(
                            f"⚠️ 파일에서 읽을 수 있는 텍스트를 찾지 못했습니다: {activity_err} "
                            "(스캔한 이미지 PDF라면 위 '자료 형식'에서 "
                            f"**{EVAL_IMAGE_METHOD}**를 고르거나, 내용을 아래 칸에 직접 붙여넣어 주세요.)"
                        )
                    elif not activity_raw.strip():
                        # 예전에는 읽은 글자가 없으면 아무 안내 없이 끝났다(버튼이 '안 되는' 것처럼 보임).
                        st.warning(
                            "⚠️ 요약할 텍스트가 없습니다. 파일 내용이 비어 있거나 글자를 읽지 못했습니다 — "
                            f"이미지라면 **{EVAL_IMAGE_METHOD}**를 고르세요."
                        )
                    if activity_raw and len(activity_raw.strip()) < 30:
                        ocr_note = (
                            ""
                            if ocr_available()
                            else "이 서버에서는 스캔 문서 글자 인식을 사용할 수 없습니다. "
                        )
                        st.warning(
                            "⚠️ 파일에서 읽을 수 있는 텍스트가 거의 없습니다. "
                            "스캔한 이미지 PDF로 보입니다. "
                            f"{ocr_note}"
                            "내용을 아래 칸에 직접 붙여넣어 주세요."
                        )
                    elif activity_raw:
                        try:
                            with st.spinner("수행평가 자료를 요약하는 중입니다…"):
                                summary = summarize_activity_with_gemini(
                                    apply_mask(activity_raw, act_map),
                                    api_key,
                                    apply_mask(subject, act_map),
                                )
                            st.session_state["activity_summary"] = remove_mask(
                                summary, act_map
                            )
                            st.session_state["activity_summary_auto"] = act_auto
                            note_ai_ok()
                        except Exception as e:
                            st.error(f"❌ 요약을 만들지 못했습니다: {safe_error(e)}")
            render_action_status(
                api_key,
                gate_ok=act_ok,
                need=""
                if (activity_file is not None or activity_raw.strip())
                else "자료 파일을 올리거나 그림의 글자를 먼저 읽어 주세요",
            )

            if st.session_state.get("activity_summary"):
                render_auto_mask_note(st.session_state.get("activity_summary_auto") or [])
                st.code(st.session_state["activity_summary"], language=None)
                st.button(
                    "⬇️ 이 요약을 아래 활동 내용 칸에 넣기",
                    key="activity_summary_insert",
                    type="primary",
                    width="stretch",
                    on_click=insert_activity_summary,
                )

        performance_text = normalize_input(st.text_area(
            "수행평가 활동 내용 — 무엇을, 어떻게 진행했는지 적어주세요. (일괄 생성 시 모든 학생에게 공통 적용)",
            height=180,
            placeholder=(
                "예) 파이썬으로 학교 급식 잔반량 데이터를 분석하는 수행평가를 진행함.\n"
                "- 설문으로 데이터를 수집하고 표로 정리함\n"
                "- 분석 결과를 바탕으로 잔반 줄이기 캠페인 아이디어를 발표함"
            ),
            key="performance_text",
            max_chars=MAX_TEXT_CHARS,
        ))

        observations_text = normalize_input(st.text_area(
            "교사 관찰 메모 (선택) — 학기 중 기록한 짧은 메모를 한 줄에 하나씩",
            height=120,
            placeholder=(
                "예)\n"
                "5월 수행평가에서 조원 갈등을 중재하고 역할을 재분배함\n"
                "몬티홀 문제를 스스로 코드로 검증해 와서 질문함\n"
                "발표 자료에 출처를 빠짐없이 표기함"
            ),
            help="자기평가서가 없어도 관찰 메모만으로 초안을 만들 수 있습니다. "
            "메모의 사실들이 하나의 서사로 통합됩니다. 이 칸은 단일 초안에 적용되며, "
            "여러 학생을 한 번에 만들 때는 엑셀 자기평가서에 '교사 관찰 메모' 열을 두고 "
            "'관찰 메모 열 (선택)'에서 고르면 학생별 메모가 반영됩니다.",
            key="observations_text",
            max_chars=MAX_TEXT_CHARS,
        ))

        with st.container(key="lp_cards_input_eval"):
            eval_method = st.radio(
                "자기평가서 입력 방식",
                [EVAL_FILE_METHOD, EVAL_IMAGE_METHOD],
                captions=["한글·워드·PDF·엑셀 (여러 명 가능)", "캡처·사진·스캔본 (1명분)"],
                horizontal=True,
                key="eval_input_method",
                help="파일: 한글·워드·PDF·텍스트(여러 개 가능) 또는 엑셀·CSV 1개 / 화면 캡처·사진: 캡처·사진·스캔본(1명분)",
            )
        eval_image_text = ""
        if eval_method == EVAL_IMAGE_METHOD:
            # 모드1 이미지 파이프라인 재사용(동의·가림 안내·전사본 편집·대조 검증). 단일 초안용.
            st.caption(
                "🖼️ 자기평가서 1명분을 캡처·사진·스캔으로 올리면 글자를 읽어 편집 가능한 텍스트로 "
                "바꾼 뒤, 그 글로 초안을 씁니다(여러 학생 일괄은 파일 올리기를 쓰세요)."
            )
            eval_image_text = render_image_input(
                api_key, prefix="eval_", what="자기평가서", run_label="✍️ 초안 생성"
            )
            eval_files = []
        else:
            eval_files = st.file_uploader(
                "학생 자기평가서 업로드 (선택, .hwp / .hwpx / .txt / .docx / .pdf / 엑셀 일괄 .xlsx·.csv — 여러 개 선택 가능)",
                type=["hwp", "hwpx", "txt", "docx", "pdf", "xlsx", "csv"],
                key="eval_files",
                accept_multiple_files=True,
                help="1개 업로드 시 단일 초안, 2개 이상 업로드 시 학생별 일괄 생성됩니다. "
                "엑셀·CSV 자기평가서를 1개 올리면 표의 학생 전체가 일괄 생성됩니다. "
                "파일명에 학번·이름을 넣어두면 결과 구분이 쉽습니다. "
                f"캡처 이미지라면 위에서 '{EVAL_IMAGE_METHOD}'를 고르세요.",
            )
            remember_uploads("eval_files", eval_files)
            eval_files = limit_files(eval_files, "자기평가서")
            # 파일명의 학생 이름은 항상 가린다.
            register_known_names(
                [
                    file_stem(f.name)
                    for f in eval_files
                    if not f.name.lower().endswith((".csv", ".xlsx"))
                ]
            )
            st.download_button(
                "📄 자기평가서 엑셀 양식 다운로드",
                data=build_eval_template(),
                file_name="자기평가서_양식.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                key="eval_template_dl",
            )
            st.caption(
                "엑셀 양식 구조: **1열은 이름**, 나머지 열은 자기평가 문항입니다 "
                "(열 이름은 자유롭게 정할 수 있습니다). 이 파일 1개만 올리면 표 안의 "
                "학생 전체 초안이 한 번에 생성됩니다. '교사 관찰 메모' 열(선택)에 적은 "
                "학생별 메모도 초안에 반영됩니다."
            )

        # 엑셀 자기평가서(일괄) 모드 상태
        is_eval_table = False
        eval_mixed = False
        eval_df = None
        eval_name_col = None
        eval_content_cols = None
        eval_major_col = None
        eval_notes_col = None
        eval_prev_col = None
        eval_spreadsheets = [
            f for f in eval_files if f.name.lower().endswith((".csv", ".xlsx"))
        ]

        # 단일 파일 미리보기
        single_eval_text = ""
        if eval_spreadsheets and len(eval_files) > 1:
            # 엑셀 자기평가서와 다른 파일이 섞여 있으면 실행하지 않는다.
            eval_mixed = True
            st.error("❌ 엑셀 자기평가서는 단독으로 업로드해 주세요.")
        elif len(eval_spreadsheets) == 1:
            # ── 엑셀 자기평가서(일괄) 모드 ──
            is_eval_table = True
            f = eval_spreadsheets[0]
            try:
                eval_df = read_table_cached(f)
            except Exception as e:
                st.error(f"❌ 엑셀 자기평가서를 읽지 못했습니다: {safe_error(e)}")
                eval_df = None
            if eval_df is not None and not eval_df.empty:
                st.success(f"✅ 엑셀 자기평가서 로드 완료 ({len(eval_df):,}행)")
                st.dataframe(eval_df.head(5), width="stretch")
                guess_name, _ = guess_roster_columns(eval_df)
                cols = list(eval_df.columns)
                eval_name_col = st.selectbox(
                    "이름 열", cols, index=cols.index(guess_name), key="eval_name_col"
                )
                # 학생별 교사 관찰 메모 열(선택) — 문항 병합에서는 빠지고 초안의 관찰 메모로 들어간다.
                guess_notes = guess_notes_column(eval_df)
                notes_options = [NO_NOTES_COL] + [c for c in cols if c != eval_name_col]
                eval_notes_col = st.selectbox(
                    "관찰 메모 열 (선택)",
                    notes_options,
                    index=(
                        notes_options.index(guess_notes) if guess_notes in notes_options else 0
                    ),
                    key="eval_notes_col",
                    help="학기 중 적은 학생별 관찰 메모 열을 고르면 그 학생 초안에만 반영됩니다"
                    "(전송 전 마스킹 적용).",
                )
                eval_notes_col = None if eval_notes_col == NO_NOTES_COL else eval_notes_col
                # 학년 연속성: 학생별 작년 세특 열(선택) — 문항 병합에서 빠지고 참고 자료로만 들어간다.
                guess_prev = guess_prev_year_column(eval_df)
                prev_options = [NO_PREV_COL] + [
                    c for c in cols if c not in (eval_name_col, eval_notes_col)
                ]
                eval_prev_col = st.selectbox(
                    "작년 세특 열 (선택)",
                    prev_options,
                    index=prev_options.index(guess_prev) if guess_prev in prev_options else 0,
                    key="eval_prev_col",
                    help="학생별 작년(이전 학년) 세특 열을 고르면 표현 반복을 피하고 성장이 보이도록 "
                    "참고합니다. 작년 내용은 올해 사실로 옮기지 않습니다(전송 전 마스킹 적용).",
                )
                eval_prev_col = None if eval_prev_col == NO_PREV_COL else eval_prev_col
                eval_content_cols = st.multiselect(
                    "자기평가 문항 열 (여러 개 선택 가능)",
                    [c for c in cols if c != eval_name_col],
                    default=[c for c in cols if c not in (eval_name_col, guess_notes, guess_prev)],
                    key="eval_content_cols",
                )
                eval_content_cols = [c for c in eval_content_cols if c != eval_prev_col]
                guess_major = guess_major_column(eval_df)
                eval_major_options = [NO_MAJOR_COL] + cols
                eval_major_col = st.selectbox(
                    "희망 진로 열 (선택)",
                    eval_major_options,
                    index=(
                        eval_major_options.index(guess_major)
                        if guess_major in eval_major_options
                        else 0
                    ),
                    key="eval_major_col",
                )
                st.caption(MAJOR_COL_HINT)
                eval_major_col = (
                    None if eval_major_col == NO_MAJOR_COL else eval_major_col
                )
                try:
                    register_known_names(
                        [
                            e[0]
                            for e in eval_entries_notes_cached(
                                eval_df, eval_name_col, eval_content_cols, eval_major_col, eval_notes_col
                            )
                        ]
                    )
                except Exception:
                    pass
        elif len(eval_files) == 1:
            try:
                single_eval_text = take_text(read_uploaded_cached(eval_files[0]), "자기평가서 파일")
                if single_eval_text.strip():
                    st.success(f"✅ 자기평가서 로드 완료 ({len(single_eval_text):,}자)")
                    with st.expander("자기평가서 내용 미리보기"):
                        st.text(
                            single_eval_text[:2000]
                            + ("…" if len(single_eval_text) > 2000 else "")
                        )
                else:
                    st.warning("⚠️ 파일에서 텍스트를 추출하지 못했습니다. 내용을 수행평가 입력란에 직접 붙여넣어 주세요.")
            except Exception as e:
                st.error(f"❌ 파일에서 텍스트를 추출하지 못했습니다: {safe_error(e)}")
        elif len(eval_files) > 1:
            st.info(f"📚 자기평가서 **{len(eval_files)}개** 업로드됨 — 학생별 일괄 생성 모드")
        elif eval_image_text.strip():
            # 이미지 전사본(교사가 고친 텍스트)을 단일 자기평가서 텍스트 경로로 넘긴다.
            single_eval_text = eval_image_text
            st.success(f"✅ 그림에서 읽은 글을 자기평가서로 사용합니다 ({len(single_eval_text):,}자)")

        # 개인정보 마스킹 자동 제안 (단일 자기평가서 기반)
        if single_eval_text.strip():
            render_mask_suggestions([single_eval_text], mask_words_raw, "mode2_eval")

        # ── 세부 설정(접힘): 목표 분량 · 2버전 비교 · 예시 세특 · 작년 세특 ──
        # 고령 교사 화면 단순화: 보통은 바꾸지 않는 설정만 접는다. 펼치지 않아도 위젯은 매 실행 그려져
        # 기본값·동작이 전과 같다. 작년 세특이 들어 있으면(불러오기 등) 펼쳐 보인다.
        with st.expander(
            DRAFT_SETTINGS_LABEL,
            expanded=bool((st.session_state.get("prev_year_text") or "").strip()),
        ):
            # 학교 프리셋에 목표 분량이 있으면 그것을, 없으면 항목 제한을 기본값으로 쓴다.
            default_len = current_preset().get("target_len") or (neis_limit if neis_limit else 500)
            target_len = st.slider(
                "최대 분량(상한, 공백 포함 글자 수) — 입력이 적으면 이보다 짧게 나옵니다",
                min_value=200,
                max_value=1500,
                value=min(max(default_len, 200), 1500),
                step=50,
                help="위 '작성 영역'의 NEIS 글자 수 제한이 기본값으로 반영됩니다. "
                "이 값은 '생성할 때' 목표(글자 수)이며, 분량 초과 판정·분량 맞추기 상한은 항목 제한·위 '분량 기준'을 따릅니다.",
            )
            if neis_limit and target_len > neis_limit:
                st.caption(
                    f"⚠️ 목표 {target_len:,}자가 항목 제한 {neis_limit:,}자보다 큽니다 — 생성 후 분량 초과로 표시될 수 있습니다."
                )

            dual_draft = st.toggle(
                "⚖️ 2버전 생성 후 비교 선택 (API 호출 2배)",
                key="dual_draft",
            )

            style_files = st.file_uploader(
                "예시 세특 업로드 (선택, 문체 참고용 — 잘 쓴 세특 1~2개)",
                type=["txt", "docx", "hwp", "hwpx"],
                accept_multiple_files=True,
                key="style_files",
                help="업로드한 예시는 문체·어미·구성 방식만 참고하며 내용·사실·활동은 사용되지 않습니다. "
                "개인정보가 없는 자료를 쓰거나 이름·학교 등을 마스킹하는 것을 권장합니다.",
            )
            remember_uploads("style_files", style_files)

            # 문체 참고 예시 읽기 (앞 2개, 각 1500자 이내 — 세션 캐시로 rerun마다 다시 해석하지 않음)
            style_examples: list[str] = []
            for f in (style_files or [])[:2]:
                try:
                    txt = read_uploaded_cached(f)
                except Exception as e:
                    st.warning(f"⚠️ 예시 세특 '{f.name}'에서 텍스트를 추출하지 못해 건너뜁니다: {safe_error(e)}")
                    continue
                if txt.strip():
                    style_examples.append(txt.strip()[:1500])

            render_sub("📚 학년 연속성 — 작년 세특 참고 (선택)")
            st.caption(
                "작년(이전 학년) 세특을 붙여 넣으면 같은 표현을 되풀이하지 않고, 올해 자료에 근거가 있을 때만 "
                "심화·확장된 점이 드러나게 씁니다. 작년 내용은 올해 사실로 옮기지 않으며(참고 전용), 전송 전 "
                "다른 입력과 똑같이 마스킹됩니다. 단일 초안에 적용되고, 엑셀 일괄 생성은 '작년 세특 열'을 고르세요."
            )
            prev_year_text = normalize_input(st.text_area(
                "작년 세특 (선택)",
                height=110,
                key="prev_year_text",
                max_chars=MAX_TEXT_CHARS,
                placeholder="작년 같은 과목(또는 같은 영역) 세특을 붙여 넣으세요. 앞 3,000자까지 참고합니다.",
            ))
        # 접힌 설정이 기본값과 다르면 펼치지 않아도 보이게 한 줄로 알린다.
        _set_notes = []
        if dual_draft:
            _set_notes.append("2버전 비교 켜짐")
        if style_examples:
            _set_notes.append(f"문체 참고 예시 {len(style_examples)}개 적용(내용은 쓰지 않음)")
        if prev_year_text.strip():
            _set_notes.append("작년 세특 참고")
        if _set_notes:
            st.caption("🖋️ 세부 설정: " + " · ".join(_set_notes))

        # 전송 전 공통 개인정보 게이트 — 실제 전송과 같은 텍스트·맵으로 점검한다.
        if len(eval_files) > 1 or is_eval_table:
            gate_evals: list[str] = []
            if is_eval_table:
                if eval_df is not None and not eval_df.empty and eval_content_cols:
                    try:
                        rows_ = eval_entries_notes_cached(
                            eval_df, eval_name_col, eval_content_cols, eval_major_col, eval_notes_col
                        )[:MAX_BATCH]
                        gate_evals = (
                            [cap_text(t, MAX_TEXT_CHARS)[0] for _, t, _, _ in rows_]
                            + [m for _, _, m, _ in rows_ if m]
                            + [cap_text(n, MAX_TEXT_CHARS)[0] for _, _, _, n in rows_ if n]
                        )
                        if eval_prev_col:
                            gate_evals += [
                                p
                                for p in eval_prev_years_cached(
                                    eval_df, eval_name_col, eval_content_cols, eval_notes_col, eval_prev_col
                                )[: len(rows_)]
                                if p
                            ]
                    except Exception:
                        gate_evals = []
            elif not eval_mixed:
                gate_evals = [t for _, t in load_files_safely(eval_files)[:MAX_BATCH]]
            draft_gate_texts = (
                [performance_text, subject, major] + gate_evals + list(style_examples)
            )
        else:
            draft_gate_texts = [
                performance_text,
                single_eval_text,
                observations_text,
                cap_prev_year(prev_year_text),
                subject,
                major,
            ] + list(style_examples)
        draft_gate_map, draft_gate_auto = masked_ctx(draft_gate_texts)
        # 보내기 전에 자동으로 가릴 표현을 보여 주고, 오탐은 제외할 수 있게 한다.
        render_auto_mask_note(draft_gate_auto)
        # 일괄 초안(여러 파일·표)은 기존 동작(이어받기 없음), 단일 초안만 이어받는다.
        draft_ok = render_risk_gate(
            draft_gate_texts, "risk_ack_draft", draft_gate_map,
            inherit=not (len(eval_files) > 1 or is_eval_table),
        )

    with st.container(key="lp_action_draft"):
        # 비용 사전 안내(추정): 일괄이면 학생 수 × 1명당, 단일이면 1건(2버전이면 ×2).
        try:
            if len(eval_files) > 1 or is_eval_table:
                try:
                    _cost_n = len(rows_) if is_eval_table else min(len(eval_files), MAX_BATCH)
                except NameError:  # 엑셀 행을 아직 읽지 못함
                    _cost_n = 0
                _common = sum(len(t or "") for t in [performance_text, subject, major, *style_examples])
                _per = sum(len(t or "") for t in gate_evals) // max(_cost_n, 1)
                render_draft_cost_estimate(_cost_n, _common + _per, target_len, bool(auto_polish))
            else:
                render_draft_cost_estimate(
                    2 if dual_draft else 1,
                    sum(len(t or "") for t in draft_gate_texts),
                    target_len,
                    bool(auto_polish),
                    unit="버전",
                )
        except Exception:
            pass  # 안내 문구 실패가 생성 흐름을 막지 않게

        # 화면당 주요 버튼은 하나 — 초안이 생긴 뒤엔 결과 쪽 버튼이 주요, 생성은 보조 '다시 만들기'
        _has_draft = bool(
            st.session_state.get("draft_text")
            or st.session_state.get("batch_drafts")
            or st.session_state.get("draft_variants")
        )
        gen = st.button(
            "🔁 다시 만들기 · 초안 생성" if _has_draft else "✍️ 초안 생성",
            key="btn_generate_draft",
            type="secondary" if _has_draft else "primary",
            width="stretch",
            disabled=not draft_ok,
        )
        # '전체 다시 만들기'(생성 맥락 없는 일괄 결과)는 같은 전송 게이트를 통과할 때만 생성으로 이어진다.
        _rerun_all = bool(st.session_state.pop(RERUN_ALL_DRAFTS_KEY, False))
        if _rerun_all and not gen:
            if not (len(eval_files) > 1 or is_eval_table):
                st.warning(
                    "⚠️ 전체를 다시 만들려면 자기평가서 파일(2개 이상)이나 엑셀 자기평가서를 먼저 다시 올려 주세요."
                )
            elif draft_ok:
                gen = True
            else:
                st.warning("⚠️ 전송 전 위험 신호 확인이 필요합니다. 확인 후 다시 눌러 주세요.")
        render_action_status(api_key, gate_ok=draft_ok)

    if gen:
        if not api_key.strip():
            st.warning(f"⚠️ {AI_OFF_MESSAGE}")
            stop_run()
        if eval_mixed:
            st.error("❌ 엑셀 자기평가서는 단독으로 업로드해 주세요. 엑셀만 남기고 다시 실행해 주세요.")
            stop_run()
        if not major.strip() and len(eval_files) <= 1 and not is_eval_table:
            st.warning("⚠️ 위 '희망 진로/학과' 칸이 비어 있습니다. (자기평가서에 장래희망이 있다면 그대로 진행됩니다)")
        if (
            not performance_text.strip()
            and not eval_files
            and not single_eval_text.strip()
            and not observations_text.strip()
        ):
            st.warning(
                "⚠️ 수행평가 활동 내용·교사 관찰 메모를 입력하거나 자기평가서 파일을 업로드해 주세요."
            )
            stop_run()

        # 같은 입력으로 다시 만들면 이전 초안을 되돌리기에 넣고, 입력이 바뀌었으면(다른 학생)
        # 되돌리기 스택을 비운다 — 아래 생성 성공 시 처리.
        prev_draft = st.session_state.get("draft_text")
        draft_gen_sig = text_sig(
            performance_text, single_eval_text, observations_text, subject, major, draft_category,
            prev_year_text,
        )
        st.session_state.pop("draft_text", None)
        st.session_state.pop("batch_drafts", None)
        for k in ("lenfit_prev_batch_drafts", "lenfit_res_batch_drafts"):
            st.session_state.pop(k, None)
        st.session_state.pop("draft_variants", None)
        st.session_state.pop("draft_variant_notes", None)
        st.session_state.pop("quality_draft", None)
        st.session_state.pop("proofread_draft", None)

        st.session_state.pop("batch_drafts_ctx", None)
        if len(eval_files) > 1 or is_eval_table:
            # ── 일괄 생성 ──
            input_notes: list[str] = []
            input_prevs: list[str] = []
            if is_eval_table:
                # 엑셀 자기평가서: 표에서 (이름, 자기평가 텍스트, 진로, 관찰 메모) 목록을 만든다.
                if eval_df is None or eval_df.empty:
                    st.warning("⚠️ 엑셀 자기평가서에서 읽을 데이터가 없습니다.")
                    stop_run()
                if not eval_content_cols and not eval_notes_col:
                    st.warning("⚠️ 자기평가 문항 열을 하나 이상 선택해 주세요.")
                    stop_run()
                entries = eval_entries_notes_cached(
                    eval_df, eval_name_col, eval_content_cols, eval_major_col, eval_notes_col
                )
                if not entries:
                    st.warning("⚠️ 이름·자기평가 내용이 채워진 행이 없습니다. 열 선택을 확인해 주세요.")
                    stop_run()
                inputs: list[tuple[str, str, str, str]] = [
                    (name, text, "", entry_row_major)
                    for name, text, entry_row_major, _note in entries
                ]
                inputs = prepare_batch_inputs(inputs, "엑셀 자기평가서 학생")
                # prepare_batch_inputs는 앞에서부터 자르므로 순서대로 맞춘다.
                input_notes = [
                    cap_text(e[3], MAX_TEXT_CHARS)[0] for e in entries[: len(inputs)]
                ]
                input_prevs = (
                    eval_prev_years_cached(
                        eval_df, eval_name_col, eval_content_cols, eval_notes_col, eval_prev_col
                    )[: len(inputs)]
                    if eval_prev_col
                    else []
                )
            else:
                stems = unique_names([file_stem(f.name) for f in eval_files])

                # 파일 읽기는 메인 스레드에서 (UploadedFile은 스레드 안전하지 않음)
                # 파일 업로드에는 학생별 진로가 없으므로 ""(사이드바 값 사용)
                inputs = []
                for f, stem in zip(eval_files, stems):
                    try:
                        txt = read_uploaded_cached(f)
                        # 빈 파일은 '내용 없는 학생'으로 초안을 만들지 않고 오류로 표시한다.
                        if not txt.strip():
                            inputs.append((stem, "", EMPTY_FILE_ERROR, ""))
                        else:
                            inputs.append((stem, txt, "", ""))
                    except Exception as e:
                        inputs.append((stem, "", safe_error(e), ""))
                inputs = prepare_batch_inputs(inputs, "자기평가서 파일")

            # 재시도·명렬표 왕복에 쓰도록 생성 맥락(원문)을 세션에 남긴다(모두 지우기로 삭제).
            bctx = {
                "inputs": [tuple(x) for x in inputs],
                "notes": list(input_notes) + [""] * (len(inputs) - len(input_notes)),
                "prev_years": list(input_prevs) + [""] * (len(inputs) - len(input_prevs)),
                "performance": performance_text,
                "subject": subject,
                "major": major,
                "style_examples": list(style_examples),
                "target_len": target_len,
                "category": draft_category,
                "limit": neis_limit,
                "auto_polish": bool(auto_polish),
                "auto_expand": bool(st.session_state.get(AUTO_EXPAND_KEY, True)),
                "eval_cols": (
                    {
                        "sig": _df_sig(eval_df),
                        "name_col": eval_name_col,
                        "content_cols": list(eval_content_cols or []),
                        "notes_col": eval_notes_col,
                    }
                    if is_eval_table and eval_df is not None
                    else None
                ),
            }
            # 전송할 실제 텍스트(수행평가 + 전체 자기평가서 + 학생별 진로·관찰 메모)에서
            # 개인정보 추가 탐지
            bdraft_map, bdraft_auto = masked_ctx(batch_draft_texts(bctx))
            render_auto_mask_note(bdraft_auto)
            _bjob = make_batch_draft_job(bctx, bdraft_map)
            st.session_state["batch_drafts"] = run_parallel(
                len(inputs), _bjob, "일괄 초안 생성 중…"
            )
            st.session_state["batch_drafts_ctx"] = bctx
            record_history(f"일괄 초안 {len(inputs)}건", "")
        else:
            # ── 단일 생성 ──
            prev_capped = cap_prev_year(prev_year_text)
            sdraft_map, sdraft_auto = masked_ctx(
                [performance_text, single_eval_text, observations_text, prev_capped, subject, major]
                + list(style_examples)
            )
            masked_prev = apply_mask(prev_capped, sdraft_map)
            # 작년 세특(학년 연속성)이 있을 때만 넘긴다(참고 전용).
            prev_kw = {"previous_year": masked_prev} if masked_prev.strip() else {}
            render_auto_mask_note(sdraft_auto)
            masked_performance = apply_mask(performance_text, sdraft_map)
            masked_self_eval = apply_mask(single_eval_text, sdraft_map)
            masked_style_examples = [apply_mask(x, sdraft_map) for x in style_examples]
            masked_observations = apply_mask(observations_text, sdraft_map)
            masked_subject = apply_mask(subject.strip(), sdraft_map)
            masked_major = apply_mask(major, sdraft_map)
            # 재생성 시 원자료 맥락 전달용 (마스킹된 상태로 보관)
            draft_context = {
                "subject": masked_subject,
                "performance": masked_performance,
                "self_eval": masked_self_eval,
                "style_examples": masked_style_examples,
                "category": draft_category,
                "observations": masked_observations,
                "previous_year": masked_prev,
            }
            _s_guide_on = _guide_on_now()
            # 자동 분량 보정 설정은 메인 스레드에서 읽어 둔다(작업 스레드는 세션 상태를 읽지 않음).
            _s_expand_on = bool(st.session_state.get(AUTO_EXPAND_KEY, True))
            _s_by_bytes = sidebar_uses_bytes()
            _s_expand_target = min(target_len, neis_limit) if neis_limit else target_len
            _s_source = "\n".join(
                t for t in (performance_text, single_eval_text, observations_text) if t
            )

            def _single_draft_job(_idx: int = 0) -> tuple[str, str, str, dict]:
                """(복원된 초안, 오류, 자동 다듬기 안내, 자동 분량 보정 결과).

                생성 → 자동 다듬기 → (짧으면) 자동 늘리기를 같은 스레드에서 이어서 한다."""
                try:
                    gen_text = generate_draft_with_gemini(
                        masked_subject,
                        masked_major,
                        masked_performance,
                        masked_self_eval,
                        target_len,
                        api_key,
                        style_examples=masked_style_examples,
                        category=draft_category,
                        observations=masked_observations,
                        **prev_kw,
                    )
                    # 결정적 점검 → 위반이 있으면 1회 수정(창체·행특 생성과 같은 검사)
                    gen_real = fix_seteuk_draft(
                        remove_mask(gen_text, sdraft_map),
                        key=api_key,
                        bmap=sdraft_map,
                        context=draft_context,
                        target_len=target_len,
                        subject=subject,
                        limit=neis_limit,
                        words=custom_words,
                        guide_on=_s_guide_on,
                    )
                except Exception as e:
                    return ("", safe_error(e), "", {})
                pol = auto_polish_text(
                    gen_real,
                    api_key,
                    limit_chars=neis_limit or None,
                    custom_words=custom_words,
                    mask_map=sdraft_map,
                    enabled=auto_polish,
                    guide_mode=schoolguide.mode_for_category(draft_category),
                )
                exp = auto_expand_draft(
                    pol["text"],
                    key=api_key,
                    bmap=sdraft_map,
                    source=_s_source,
                    target_chars=_s_expand_target,
                    by_bytes=_s_by_bytes,
                    enabled=_s_expand_on,
                    words=custom_words,
                    guide_mode=schoolguide.mode_for_category(draft_category),
                )
                info = {"before": pol["text"], "note": exp["note"]} if exp["applied"] else {}
                return (exp["text"], "", pol["note"], info)

            st.session_state.pop("draft_polish_note", None)
            st.session_state.pop("draft_manual_polish_note", None)
            st.session_state.pop(DRAFT_EXPAND_NOTE_KEY, None)
            if dual_draft:
                # ── 2버전 동시 생성 ──
                outs = run_parallel(2, _single_draft_job, "2버전 생성 중…")
                variants = [d for d, _, _, _ in outs]
                errors = [err for _, err, _, _ in outs if err]
                st.session_state["draft_variant_notes"] = [
                    " · ".join(x for x in (n, (info or {}).get("note", "")) if x)
                    for _, _, n, info in outs
                ]
                if any(not v.strip() for v in variants):
                    st.error(
                        "❌ 2버전 생성 실패: " + "; ".join(errors)
                        if errors
                        else "❌ 2버전 생성에 실패했습니다."
                    )
                else:
                    st.session_state["draft_variants"] = variants
                    st.session_state["draft_variants_sig"] = draft_gen_sig
                    st.session_state["draft_context"] = draft_context
                    st.session_state[DRAFT_CTX_MAP_KEY] = [list(p) for p in sdraft_map]
                    if undo_context(
                        st.session_state, "draft_text", draft_gen_sig
                    ) and prev_draft:
                        # 버전 선택 전까지 이전 초안을 화면에 유지하지 않고 되돌리기로만 둔다.
                        push_undo("draft_text", prev_draft)
            else:
                with st.spinner(f"세특 초안 생성 중… ({AI_MODEL})"):
                    draft, err, pnote, exp_info = _single_draft_job()
                    if err:
                        st.error(f"❌ AI 응답을 받지 못했어요. 잠시 후 다시 눌러 주세요. (사유: {err})")
                        if prev_draft:  # 실패하면 이전 초안을 지우지 않는다
                            st.session_state["draft_text"] = prev_draft
                    else:
                        if (
                            undo_context(st.session_state, "draft_text", draft_gen_sig)
                            and prev_draft
                        ):
                            push_undo("draft_text", prev_draft)
                        if exp_info:
                            # 자동 분량 보정 전 초안을 되돌리기에 넣어 한 번에 되돌릴 수 있게 한다.
                            push_undo("draft_text", exp_info["before"])
                            st.session_state[DRAFT_EXPAND_NOTE_KEY] = {
                                "text": draft,
                                "note": exp_info["note"],
                            }
                        st.session_state["draft_text"] = draft
                        st.session_state["draft_polish_note"] = pnote
                        record_history(
                            f"초안: {subject or '무제'}", st.session_state["draft_text"]
                        )
                        st.session_state["draft_context"] = draft_context
                        st.session_state[DRAFT_CTX_MAP_KEY] = [list(p) for p in sdraft_map]

    # 같은 실행에서 초안이 막 생겼을 수 있어 진행 표시를 다시 그린다.
    _render_draft_stepper()

    # ── 2버전 비교 선택 ──
    variants = st.session_state.get("draft_variants")
    if variants:
        with st.container(border=True, key="lp_card_draft_2v"):
            render_step(2, "버전 비교")
            col_a, col_b = st.columns(2)
            vnotes = list(st.session_state.get("draft_variant_notes") or []) + ["", ""]
            for col, label, v, sel_key, vnote in (
                (col_a, "버전 A", variants[0], "select_a", vnotes[0]),
                (col_b, "버전 B", variants[1], "select_b", vnotes[1]),
            ):
                # 다시 생성하면 새 버전이 보이도록 동기화하고, 고친 내용을 그대로 선택한다.
                v = synced_text_area(col, label, f"variant_{sel_key}", v, height=280)
                col.caption(f"{len(v):,}자 · {neis_bytes(v):,}B")
                if vnote:
                    col.caption(("✍️ " if "적용됨" in vnote else "ℹ️ ") + vnote)
                if col.button("✅ 이 버전 선택", key=sel_key, width="stretch"):
                    cur = st.session_state.get("draft_text")
                    vsig = st.session_state.get("draft_variants_sig")
                    if cur and (vsig is None or undo_context(st.session_state, "draft_text", vsig)):
                        push_undo("draft_text", cur)
                    st.session_state["draft_text"] = v
                    st.session_state["draft_polish_note"] = vnote
                    record_history("초안(버전 선택)", v)
                    st.session_state.pop("draft_variants", None)
                    st.rerun()

    # ── 단일 초안 결과 ──
    # 순서(클릭 줄이기): 신호등 한 줄 → 초안 본문 → 고칠 곳 목록 → 확인 체크 → 📋 NEIS용 복사/다운로드
    # → 🛠️ 더 고치기(보조 AI 기능 모음, 접힘). 신호등 수치는 아래 기존 점검 결과를 그대로 더한다.
    draft = st.session_state.get("draft_text", "")
    if draft:
        with st.container(border=True, key="lp_card_draft_2"):
            draft_step = 3 if variants else 2  # 버전 비교가 위에 있으면 번호를 이어 간다
            render_step(draft_step, "생성된 세특 초안", status="완료")
            # 신호등은 점검을 모두 계산한 뒤 이 자리(결과 맨 위)에 채운다.
            _signal_box = st.container()
            render_guide_applied()
            st.warning(f"🧑‍🏫 {AI_DRAFT_NOTICE}")
            render_fact_lock_note()
            _exp = st.session_state.get(DRAFT_EXPAND_NOTE_KEY) or {}
            if _exp.get("note") and _exp.get("text") == draft:
                st.info(f"📏 {_exp['note']} · 원래대로 하려면 아래 ↩️ 되돌리기")

            # key 있는 편집칸: 교사가 고친 내용이 분량·점검·다운로드·재생성에 반영된다.
            draft = editable_text("draft_text", "draft_edit", DRAFT_EDIT_LABEL, 280)
            render_polish_note(st.session_state.get("draft_polish_note", ""))
            render_undo_button("draft_text", "초안", "undo_draft")
            render_length_metrics(draft, neis_limit)
            # 이 초안에 대한 확장 마스킹 맵 (분량 조절·품질·오탈자가 공유)
            # 생성 맵을 기준으로 삼아, 생성 때 탐지된 이름이 초안에 1번만 남아도 계속 가린다.
            draft_map, draft_auto = masked_ctx([draft, subject, major], base=draft_base_map())
            render_auto_mask_note(draft_auto)
            render_length_adjuster(
                "draft_text",
                api_key,
                draft_map,
                # 목표 분량이 항목 제한보다 크면 NEIS 상한을 넘지 않게 제한을 기본값으로 쓴다.
                min(target_len, neis_limit) if neis_limit else target_len,
                "draft",
                clear_keys=("quality_draft", "proofread_draft"),
                source="\n".join(
                    t for t in (performance_text, single_eval_text, observations_text) if t
                ),
                supplement=_seteuk_supplement_spec(api_key, target_len, subject, major),
            )
            # 수동 '문장 이어 다듬기': 자동 다듬기는 토글이 꺼져 있거나 교사가 고친 뒤·피드백 재생성
            # 뒤에는 돌지 않으므로(생성 직후 1회만) 중복이 아니다. 찾기 쉽게 분량 조절 바로 아래에 둔다.
            render_polish_button(
                "draft_text",
                neis_limit or None,
                "draft_manual",
                clear_keys=("quality_draft", "proofread_draft"),
                base=draft_base_map(),
            )

        with st.container(border=True, key="lp_card_draft_3"):
            render_step(draft_step + 1, "점검·내보내기", status="지금 할 일")
            # ── 고칠 곳 목록 (API 호출 없음 — 기존 점검 결과를 한곳에) ──
            render_sub(FIX_LIST_TITLE)
            _n_mods = render_ungrounded_modifiers(
                draft,
                list((st.session_state.get("draft_context") or {}).values()) + [supp_grounds("draft")],
            )
            _chk = check_seteuk(
                draft,
                subject=subject,
                limit_chars=neis_limit or 500,
                source="\n".join([performance_text or "", observations_text or ""]),
                custom_words=custom_words,
                guide_active=_guide_on_now(),
            )
            render_school_checks(_chk)
            if _chk["style_endings"]:
                _ex = ", ".join(f"「{safe_md(i['word'])}」" for i in _chk["style_endings"][:5])
                st.warning(
                    f"✍️ 개조식 종결 점검: 명사형(~함·~임)이 아닌 종결 {len(_chk['style_endings'])}곳 — {_ex}"
                )
            _n_variety = render_ending_variety(draft)

            draft_findings = rule_recheck_cached(draft, custom_words)
            if draft_findings:
                st.warning(
                    "⚠️ 초안에서 규칙 기반 금지 패턴이 검출되었습니다: "
                    + ", ".join(f"「{safe_md(f['word'])}」" for f in draft_findings)
                    + f" — 문장 대안은 아래 '{MORE_FIX_LABEL}'에서 받을 수 있습니다."
                )

            # ── 학년 연속성: 작년 세특과 거의 같은 문장 (API 호출 없음) ──
            _rep: list = []
            if prev_year_text.strip():
                _rep = memo(
                    "prev_repeat", (prev_year_text, draft),
                    lambda: repeated_from_previous(prev_year_text, draft),
                )
                if _rep:
                    with st.expander(f"🔁 작년 세특과 거의 같은 문장 {len(_rep)}개", expanded=True):
                        st.caption("같은 표현이 해마다 반복되지 않도록 올해 자료에 맞게 고쳐 쓰는 것을 권장합니다.")
                        st.markdown(
                            "\n".join(
                                f"- 올해: {safe_md(r['current'])}\n  - 작년: {safe_md(r['previous'])}"
                                for r in _rep[:10]
                            )
                        )
                else:
                    st.caption("📚 작년 세특과 거의 같은 문장은 없습니다.")

            # ── 관찰 메모 반영 확인 (API 호출 없음) ──
            memo_missing = uncovered_observations(observations_text, draft) if observations_text.strip() else []
            if memo_missing:
                st.markdown(f"**📝 반영되지 않은 관찰 메모 {len(memo_missing)}개**")
                st.markdown("\n".join(f"- {safe_md(m)}" for m in memo_missing))
                st.button(
                    MEMO_REFINE_LABEL,
                    key="btn_memo_refine",
                    on_click=_queue_memo_refine,
                    args=(list(memo_missing),),
                    help="빠진 메모를 아래 피드백 칸에 넣고 '피드백 반영하여 다시 쓰기'를 실행합니다"
                    "(전송 전 마스킹·위험 신호 확인 동일).",
                )
            render_style_warnings(draft, chart=True)

            # 신호등 n = 금지 표현 + 본교 위반 + 표기 + 종결 + 한도 초과 + 근거 없는 수식어 + 메모 누락 + 작년 반복
            _n_fix = (
                len(draft_findings)
                + len(_chk.get("school") or [])
                + len(_chk.get("format") or [])
                + len(_chk["style_endings"])
                + int(over_neis_limit(draft, neis_limit))
                + _n_mods
                + _n_variety
                + len(memo_missing)
                + len(_rep)
            )
            if not _n_fix:
                st.caption("자동 점검에서 고칠 곳을 찾지 못했습니다. 사실 여부·표현은 교사가 확인해 주세요.")
            with _signal_box:
                render_result_signal(_n_fix)

            # NEIS 입력 전 마지막 확인은 주 버튼 바로 위에 둔다.
            render_final_checklist("draft")
            # 주 버튼: 다운로드도 NEIS 정리본 기준(원문 아님).
            render_neis_export(draft, "draft", "세특_초안_NEIS.txt")

            # ── 🛠️ 더 고치기: 흩어져 있던 보조 AI 기능을 한곳에(기능·전송 게이트는 그대로) ──
            # '이 메모를 넣어 다시 쓰기'를 눌렀으면 결과·안내가 보이도록 펼쳐 둔다.
            _memo_pending = bool(st.session_state.get(MEMO_REFINE_PENDING_KEY))
            _tell_box = st.container()  # AI 티 등급·점수 한 줄(펼침 밖)
            with st.expander(MORE_FIX_LABEL, expanded=_memo_pending):
                st.caption(
                    "보통은 열지 않아도 됩니다. 아래 버튼은 누를 때마다 AI를 한 번 부릅니다"
                    "(AI 티 점검은 이 컴퓨터에서 계산만 합니다)."
                )
                if draft_findings:
                    render_sentence_alternatives(draft, draft_findings, "draft", base=draft_base_map())

                # ── 피드백 반영 재생성 ──
                render_sub("피드백 반영 다시 쓰기")
                feedback = normalize_input(st.text_area(
                    "초안에서 고치고 싶은 점을 적어주세요.",
                    height=100,
                    placeholder=(
                        "예) 탐구 과정을 더 구체적으로 써줘 / 진로 연계를 줄이고 과목 역량 중심으로 / "
                        "마지막 문장을 후속 탐구 계획으로 마무리해줘\n"
                        "※ 분량은 위 📏 분량에서 조절하세요"
                    ),
                    key="draft_feedback",
                    max_chars=MAX_TEXT_CHARS,
                ))
                # 피드백 문장에도 학생 이름이 섞일 수 있어 함께 탐지한다.
                # 재생성 맥락(draft_context)은 생성 당시 맵으로 이미 마스킹된 값이다 → 같은 맵을 기준으로
                # 확장해야 (1) 생성 때 자동 탐지된 이름이 초안에 1번만 남아도 가려지고 (2) 맥락의 토큰이
                # 응답에 인용돼도 같은 단어로 복원된다.
                refine_map, _ = masked_ctx(
                    [draft, feedback, subject, major], base=draft_base_map()
                )
                refine_ctx = st.session_state.get("draft_context") or {}
                refine_ok = render_risk_gate(
                    [draft, feedback, subject, major]
                    + [v for v in refine_ctx.values() if isinstance(v, str)]
                    + [x for x in (refine_ctx.get("style_examples") or []) if isinstance(x, str)],
                    "risk_ack_refine",
                    refine_map,
                    inherit=True,
                )
                # '이 메모를 넣어 다시 쓰기'는 피드백 칸을 채운 뒤 같은 재생성 경로(게이트 통과 시)를 탄다.
                memo_go = bool(st.session_state.pop(MEMO_REFINE_PENDING_KEY, False))
                if memo_go and not refine_ok:
                    st.warning("⚠️ 위 위험 신호를 확인한 뒤 '🔁 피드백 반영하여 다시 쓰기'를 눌러 주세요.")
                if st.button(
                    "🔁 피드백 반영하여 다시 쓰기",
                    width="stretch",
                    disabled=not refine_ok,
                ) or (memo_go and refine_ok):
                    if not feedback.strip():
                        st.warning("⚠️ 반영할 피드백을 먼저 입력해 주세요.")
                    else:
                        with st.spinner(f"피드백 반영 재생성 중… ({AI_MODEL})"):
                            try:
                                refined = refine_draft_with_gemini(
                                    apply_mask(draft, refine_map),
                                    apply_mask(feedback, refine_map),
                                    target_len,
                                    api_key,
                                    context=st.session_state.get("draft_context"),
                                )
                                push_undo("draft_text", draft)
                                st.session_state["draft_text"] = remove_mask(
                                    refined, refine_map
                                )
                                record_history(
                                    "초안(피드백 반영)", st.session_state["draft_text"]
                                )
                                st.session_state.pop("draft_polish_note", None)
                                st.session_state.pop("draft_manual_polish_note", None)
                                st.session_state.pop("quality_draft", None)
                                st.session_state.pop("proofread_draft", None)
                                st.rerun()
                            except Exception as e:
                                st.error(ai_fail_text(e))
                render_action_status(api_key, gate_ok=refine_ok)

                # AI 티 점검: 지금 입력칸의 원문(수행평가·자기평가서·관찰 메모)과 진로로 입력 복붙·진로 맺음·
                # 근거 없는 수식어까지 본다. 로컬 계산만(전송 없음)이라 마스킹 전 원문을 써도 된다.
                render_ai_tell_panel(
                    draft,
                    draft_category,
                    source="\n".join(
                        t
                        for t in (
                            performance_text, single_eval_text, observations_text, supp_grounds("draft")
                        )
                        if t
                    ),
                    sources={
                        "수행평가 활동 내용": performance_text or "",
                        "학생 자기평가서": single_eval_text or "",
                        "교사 관찰 메모": observations_text or "",
                    },
                    major=major,
                    summary=_tell_box,
                )

                st.divider()
                render_quality_block(
                    apply_mask(draft, draft_map),
                    major,
                    api_key,
                    "quality_draft",
                    mask_map=draft_map,
                )

                st.divider()
                render_proofread_block(
                    draft,
                    api_key,
                    draft_map,
                    "proofread_draft",
                    apply_to_key="draft_text",
                    clear_keys=("quality_draft",),
                )

                st.info(
                    "💡 완성된 초안은 **🔍 기재 금지 표현 검토** 모드에 붙여넣으면 "
                    "AI 문맥 검사까지 한 번 더 확인할 수 있습니다."
                )

    # ── 일괄 초안 결과 ──
    batch = st.session_state.get("batch_drafts")
    if batch:
        st.divider()
        render_step(2, f"일괄 생성 결과 ({len(batch)}건)")
        render_guide_applied()
        st.warning(f"🧑‍🏫 {AI_DRAFT_NOTICE}")
        render_fact_lock_note()

        ok = [b for b in batch if not b["error"]]
        failed = [b for b in batch if b["error"]]
        if failed:
            # 실패 이유(키·크레딧·네트워크 등)를 함께 보여 준다(예전엔 이름만 떠서 원인을 알 수 없었다).
            reasons = list(dict.fromkeys(b["error"] for b in failed if b.get("error")))
            for r in reasons:
                note_ai_error(r)
            st.error(
                f"❌ {len(failed)}건 생성 실패: "
                + ", ".join(b["name"] for b in failed)
                + (" — " + " / ".join(reasons[:3]) if reasons else "")
            )
        # 실패한 학생만 다시 생성(성공한 초안·후처리 결과는 그대로 둔다).
        render_draft_retry(batch)

        def entry_major(b: dict) -> str:
            """학생별 진로가 있으면 그것을, 없으면 사이드바 진로를 쓴다."""
            return (b.get("major") or "").strip() or major

        # 학생별 진로가 하나라도 있으면 학생별 초안에 진로를 함께 보여 준다.
        has_own_major = any((b.get("row_major") or "").strip() for b in ok)

        # ── 일괄 후처리: 품질 진단 / 오탈자 ──
        dpost_texts = (
            [b["draft"] for b in ok]
            + [b["major"] for b in ok if b.get("major")]
            + [subject, major]
        )
        # 생성 입력(자기평가서·메모 등)도 탐지에 넣어, 생성 때 잡힌 이름이 초안에 1번만 남아도 가린다.
        dpost_map, dpost_auto = masked_ctx(
            dpost_texts + batch_draft_texts(st.session_state.get("batch_drafts_ctx") or {})
        )
        render_auto_mask_note(dpost_auto)
        dpost_ok = render_risk_gate(dpost_texts, "risk_ack_dpost", dpost_map)
        render_action_status(api_key, gate_ok=dpost_ok)
        col_q, col_p, col_len = st.columns(3)

        render_bulk_length_fit(
            ok,
            lambda b: b.get("draft", ""),
            "draft",
            api_key,
            neis_limit,
            use_bytes,
            "batch_drafts",
            char_target=target_len,
            container=col_len,
            send_ok=dpost_ok,
            send_map=dpost_map,
        )

        if col_q.button(
            f"🏅 전체 품질 진단 ({len(ok)}명)",
            width="stretch",
            disabled=not (ok and dpost_ok),
        ):
            def _dq_job(idx: int) -> tuple[dict | None, str]:
                b = ok[idx]
                try:
                    return (
                        remove_mask_deep(
                            assess_quality_with_gemini(
                                apply_mask(b["draft"], dpost_map),
                                apply_mask(entry_major(b), dpost_map),
                                api_key,
                            ),
                            dpost_map,
                        ),
                        "",
                    )
                except Exception as e:
                    return None, safe_error(e)

            outs = run_parallel(len(ok), _dq_job, "품질 진단 중…")
            for b, (q, err) in zip(ok, outs):
                b["quality"], b["quality_error"] = q, err
            st.rerun()

        if col_p.button(
            f"🔤 전체 오탈자 검사 ({len(ok)}명)",
            width="stretch",
            disabled=not (ok and dpost_ok),
        ):
            def _dp_job(idx: int) -> tuple[list | None, str]:
                b = ok[idx]
                try:
                    items = proofread_with_gemini(
                        apply_mask(b["draft"], dpost_map), api_key
                    )
                    for it in items:
                        it["wrong"] = remove_mask(it["wrong"], dpost_map)
                        it["correct"] = remove_mask(it["correct"], dpost_map)
                    return items, ""
                except Exception as e:
                    return None, safe_error(e)

            outs = run_parallel(len(ok), _dp_job, "오탈자 검사 중…")
            for b, (items, err) in zip(ok, outs):
                b["proofread"], b["proofread_error"] = items, err
            st.rerun()

        draft_post_errors = [
            f"{b['name']}({kind}): {b.get(key)}"
            for b in ok
            for kind, key in (
                ("품질", "quality_error"),
                ("오탈자", "proofread_error"),
                ("분량", "length_error"),
            )
            if b.get(key)
        ]
        if draft_post_errors:
            st.error("❌ 일부 후처리 실패 — " + " / ".join(draft_post_errors))

        # 초안 일괄 치환
        render_replace_control("batch_drafts", "draft", "batch_drafts_replace")

        # 초안 간 유사도 검사 (같은 수행평가 기반이라 문장이 겹치기 쉬움)
        render_sub("초안 간 유사도 검사")
        render_similarity_section([(b["name"], b["draft"]) for b in ok], "batch_drafts")

        render_sub("학생별 초안")
        _dr_visible, _dr_open = render_batch_navigator(
            [
                {
                    **b,
                    "findings": rule_recheck_cached(b.get("draft") or "", custom_words)
                    if not b.get("error")
                    else [],
                }
                for b in batch
            ],
            "drafts",
        )
        _dr_set = set(_dr_visible)
        for b in ok:
            if b["name"] not in _dr_set:
                continue
            # 분량 초과는 화면 맨 위 분량 기준(글자/NEIS 바이트)을 따른다.
            over = bool(over_limit_entries([b], lambda x: x["draft"], neis_limit, use_bytes))
            size_txt = (
                f"{neis_bytes(b['draft']):,}B" if use_bytes else f"{len(b['draft']):,}자"
            )
            label = f"📄 {b['name']} — {size_txt}" + (" 🚨 분량 초과" if over else "")
            with st.expander(label, expanded=b["name"] == _dr_open):
                if has_own_major:
                    st.caption(f"🎯 희망 진로: {safe_md(entry_major(b))}")
                if b.get("notes"):
                    _miss = uncovered_observations(b["notes"], b["draft"])
                    if _miss:
                        st.caption(
                            f"📝 반영되지 않은 관찰 메모 {len(_miss)}개: "
                            + " / ".join(safe_md(m) for m in _miss[:5])
                        )
                if b.get("prev_year"):
                    _rep = repeated_from_previous(b["prev_year"], b["draft"])
                    st.caption(
                        f"🔁 작년 세특과 거의 같은 문장 {len(_rep)}개: "
                        + " / ".join(safe_md(r["current"]) for r in _rep[:3])
                        if _rep
                        else "📚 작년 세특과 거의 같은 문장 없음"
                    )
                # 일괄 맞추기·치환 결과가 바로 보이고, 고친 내용은 내보내기에 반영된다.
                b["draft"] = synced_text_area(
                    st, "초안", f"batch_{b['name']}", b["draft"], height=200
                )
                if b.get("length_note"):
                    st.caption(f"📏 분량 맞추기: {b['length_note']}")
                elif b.get("expand_note"):
                    st.caption(f"📏 {b['expand_note']}")
                render_polish_note(b.get("polish_note") or "")
                render_batch_polish(b, neis_limit, dpost_map, [entry_major(b), subject])
                findings = rule_recheck_cached(b["draft"], custom_words)
                if findings:
                    st.warning(
                        "⚠️ 규칙 기반 금지 패턴 검출: "
                        + ", ".join(f"「{safe_md(f['word'])}」" for f in findings)
                    )
                for w in style_check_cached(b["draft"]):
                    st.warning(defang_md(w))

                if b.get("quality"):
                    st.divider()
                    render_quality_compact(b["quality"])

                if b.get("proofread") is not None:
                    st.divider()
                    if not b["proofread"]:
                        st.success("🔤 발견된 오탈자가 없습니다.")
                    else:
                        st.markdown(f"**🔤 오탈자 {len(b['proofread'])}건**")
                        st.dataframe(
                            pd.DataFrame(b["proofread"]).rename(
                                columns={
                                    "wrong": "잘못된 표기",
                                    "correct": "교정안",
                                    "reason": "사유",
                                }
                            ),
                            width="stretch",
                            hide_index=True,
                        )
        render_more_details("drafts")

        # ── 일괄 초안 → 일괄 검토 (같은 마스킹·전송 게이트, 검토 모드로 이동) ──
        # 상세에서 고친 초안이 반영된 뒤(같은 실행) 게이트를 그린다.
        render_sub("초안을 기재 금지 표현 검토로 넘기기")
        d2r_inputs = drafts_to_review_inputs(ok)
        if d2r_inputs:
            st.caption(
                "성공한 초안을 검토 모드의 일괄 검토(규칙 + AI 문맥 검사)로 한 번에 넘깁니다. "
                "초안 화면의 결과는 그대로 남습니다."
            )
            d2r_ok = render_batch_send_preview(
                lambda: [(n, t) for n, t, _, _ in d2r_inputs], "risk_ack_draft2review"
            )
            st.button(
                f"{DRAFT_TO_REVIEW_LABEL} ({len(d2r_inputs)}명)",
                key="btn_draft_to_review",
                width="stretch",
                disabled=not d2r_ok,
                on_click=_queue_draft_review,
                args=(bool(d2r_ok),),
            )
            render_action_status(api_key, gate_ok=d2r_ok)


        if ok:
            # ZIP 다운로드
            render_export_notice("batch")
            _draft_entries = [(f"{b['name']}_세특초안.txt", b["draft"]) for b in ok]
            st.download_button(
                "📥 전체 초안 ZIP 다운로드",
                data=lambda: build_zip(_draft_entries),
                file_name="세특_초안_일괄.zip",
                mime="application/zip",
            )
            render_draft_exports(batch, ok, eval_df if is_eval_table else None)

            # CSV(엑셀용) 다운로드
            batch_df = pd.DataFrame(
                [
                    {
                        "학생(파일명)": b["name"],
                        "세특 초안": b["draft"],
                        "글자 수": len(b["draft"]),
                        "NEIS 바이트": neis_bytes(b["draft"]),
                    }
                    for b in ok
                ]
            )
            st.download_button(
                "📥 전체 초안 CSV 다운로드 (엑셀용)",
                data=safe_csv_bytes(batch_df),
                file_name="세특_초안_일괄.csv",
                mime="text/csv",
            )

st.divider()
st.caption(
    "⚠️ 본 도구의 결과는 참고용 초안/심사입니다. 최종 기재 내용은 반드시 "
    "당해 연도 교육부 「학교생활기록부 기재요령」 원문을 확인 후 교사가 직접 작성·확정하시기 바랍니다."
)

# 사이드바 '작업 파일 저장·불러오기'는 이번 실행에서 만든 결과까지 담도록 마지막에 그린다.
render_workfile_once()
