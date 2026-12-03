# -*- coding: utf-8 -*-
"""작업 파일(JSON) 저장·불러오기 + 학교 프리셋 (순수 로직, Streamlit 비의존).

- build_workfile(snapshot) → bytes: 허용 목록(whitelist)에 있는 값만 골라 JSON으로 만든다.
  API 키·접근 암호·로그인 상태·호출 계량 같은 값은 스냅샷에 있어도 절대 들어가지 않는다.
- parse_workfile(data) → dict: 크기 상한 → UTF-8 → JSON(NaN·깊은 중첩 거부) → 형식·버전 →
  키별 타입 검사 → 문자열 정리(보이지 않는 문자·제어 문자·외톨이 서로게이트 제거, 길이 상한).
  모르는 키는 버린다. 코드 실행 경로(pickle·eval 등)는 없다.
- normalize_preset: 학교 프리셋(학교 이름·별칭, 학교 금칙어, 분량 기본값) 정규화.

작업 파일에는 학생 자료(이름·자기평가·초안)가 평문으로 들어간다. 서버에는 저장하지 않고
교사 PC로 내려받기만 하며, 화면에서 '사용 후 삭제'를 안내한다.
"""

from __future__ import annotations

import json
import re
from datetime import datetime

from core.textclean import normalize_spaces, strip_invisible

WORKFILE_FORMAT = "lifepaper-workfile"
WORKFILE_VERSION = 1
WORKFILE_MAX_BYTES = 3_000_000  # 불러올 파일 크기 상한(3MB)
WORKFILE_MIME = "application/json"
WORKFILE_NAME = "생기부도우미_작업파일.json"

MAX_TEXT = 30_000  # 본문 1건 상한 (app.MAX_TEXT_CHARS와 같은 값)
MAX_SHORT = 500  # 진로·과목명 등 짧은 값
MAX_NAME = 80  # 학생 이름
MAX_WORD = 40  # 단어 1개
MAX_WORDS = 300  # 단어 목록 길이
MAX_BATCH = 60  # 일괄 초안 학생 수 (app.MAX_BATCH와 같은 값)
MAX_ACT_KEYS = 60
PRESET_MAX_SCHOOL_NAMES = 20
PRESET_TARGET_MIN = 200
PRESET_TARGET_MAX = 1500

# ── 허용 키 (이 밖의 키는 저장·복원하지 않는다) ──
SETTING_STR_KEYS = {
    "major": MAX_SHORT,
    "mask_words_raw": MAX_TEXT,
    "custom_words_raw": MAX_TEXT,
    "neis_item": 100,
    "len_unit": 60,
    "model_choice": 100,
}
SETTING_BOOL_KEYS = ("auto_mask", "auto_polish")
SETTING_LIST_KEYS = ("mask_exclude", "ignored_words")
INPUT_STR_KEYS = {
    "input_text": MAX_TEXT,
    "draft_subject": 200,
    "performance_text": MAX_TEXT,
    "observations_text": MAX_TEXT,
    "prev_year_text": MAX_TEXT,
    "draft_feedback": MAX_TEXT,
    "act_sec_club_type": 60,
}
RESULT_STR_KEYS = {"draft_text": MAX_TEXT}
# 창체·행특 입력·피드백·초안 (영역 키는 영문·숫자·밑줄만)
ACT_KEY_RE = re.compile(r"^act_sec_(?:in|feedback|draft_text)_[A-Za-z0-9_]{1,60}$")
BATCH_STR_FIELDS = {
    "name": MAX_NAME,
    "draft": MAX_TEXT,
    "major": MAX_SHORT,
    "row_major": MAX_SHORT,
    "notes": MAX_TEXT,
    "prev_year": MAX_TEXT,
    "error": 500,
    "polish_note": 500,
}

# 어떤 경우에도 내보내지 않는 키 (허용 목록 방식이라 원래 들어갈 수 없지만, 테스트·문서용 명시)
FORBIDDEN_KEYS = frozenset(
    {
        "auth_ok",
        "app_password_input",
        "_auth_limiter",
        "_ai_call_meter",
        "GEMINI_API_KEY",
        "APP_PASSWORD",
        "api_key",
        "model_name",
    }
)

_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")
_NAME_BAD_RE = re.compile(r"[\[\]()<>{}|\\`*_#~$!\r\n\t]")
_WORD_SPLIT_RE = re.compile(r"[,\n;]")


class WorkfileError(ValueError):
    """작업 파일을 읽을 수 없음(화면에 그대로 보여 줄 한국어 문구)."""


# ──────────────────────────────────────────────
# 값 정리
# ──────────────────────────────────────────────
def clean_str(value, limit: int = MAX_TEXT) -> str:
    """문자열만 받아 정리한다: CRLF·특수 공백 정리, 보이지 않는·제어 문자, 외톨이 서로게이트 제거, 길이 상한."""
    if not isinstance(value, str):
        return ""
    s = _SURROGATE_RE.sub("", value)
    s = strip_invisible(normalize_spaces(s))
    return s[: max(0, int(limit))]


def clean_name(value) -> str:
    """학생 이름: 마크다운·HTML·경로 기호를 빼고 한 줄로(화면 라벨에 그대로 쓰여도 안전)."""
    s = clean_str(value, MAX_NAME * 2)
    s = _NAME_BAD_RE.sub("", s).strip()
    return s[:MAX_NAME]


def clean_word_list(value, max_items: int = MAX_WORDS, max_len: int = MAX_WORD) -> list[str]:
    """문자열 목록(또는 쉼표·줄바꿈 구분 문자열) → 정리된 단어 목록(중복·빈 값 제외, 순서 유지)."""
    if isinstance(value, str):
        items = _WORD_SPLIT_RE.split(value)
    elif isinstance(value, (list, tuple)):
        items = list(value)
    else:
        return []
    out: list[str] = []
    for it in items[: max_items * 4]:
        w = clean_str(it, max_len * 4).replace("\n", " ").strip()[:max_len]
        if w and w not in out:
            out.append(w)
        if len(out) >= max_items:
            break
    return out


def _clean_int(value, lo: int, hi: int):
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if lo <= value <= hi else None


# ──────────────────────────────────────────────
# 학교 프리셋
# ──────────────────────────────────────────────
def normalize_preset(raw) -> dict:
    """학교 프리셋 정규화: {school_names, banned_words, neis_item, len_unit, target_len}.

    target_len은 200~1500 정수 또는 None. 문자열 목록은 쉼표·줄바꿈 구분 문자열도 받는다.
    """
    raw = raw if isinstance(raw, dict) else {}
    return {
        "school_names": clean_word_list(raw.get("school_names"), PRESET_MAX_SCHOOL_NAMES),
        "banned_words": clean_word_list(raw.get("banned_words")),
        "neis_item": clean_str(raw.get("neis_item"), 100).strip(),
        "len_unit": clean_str(raw.get("len_unit"), 60).strip(),
        "target_len": _clean_int(raw.get("target_len"), PRESET_TARGET_MIN, PRESET_TARGET_MAX),
    }


def preset_mask_words(preset) -> list[str]:
    """프리셋에서 마스킹 목록에 넣을 단어(학교 이름·별칭)."""
    return list(normalize_preset(preset)["school_names"])


def preset_banned_words(preset) -> list[str]:
    """프리셋에서 금칙어 검사에 넣을 단어(학교 이름·별칭 + 학교 금칙어, 중복 없이)."""
    p = normalize_preset(preset)
    out: list[str] = []
    for w in p["school_names"] + p["banned_words"]:
        if w not in out:
            out.append(w)
    return out


# ──────────────────────────────────────────────
# 스냅샷 정규화 (내보내기·불러오기 공용)
# ──────────────────────────────────────────────
def _norm_batch(raw) -> list[dict]:
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    for item in raw[:MAX_BATCH]:
        if not isinstance(item, dict):
            continue
        row = {k: clean_str(item.get(k), lim) for k, lim in BATCH_STR_FIELDS.items()}
        row["name"] = clean_name(item.get("name"))
        if not row["name"]:
            continue
        out.append(row)
    return out


def _norm_act(raw) -> dict:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for k, v in raw.items():
        if len(out) >= MAX_ACT_KEYS:
            break
        if isinstance(k, str) and ACT_KEY_RE.match(k) and isinstance(v, str):
            out[k] = clean_str(v)
    return out


def normalize_snapshot(raw) -> dict:
    """허용 목록에 따라 스냅샷을 정리한다(모르는 키·잘못된 타입은 버림)."""
    raw = raw if isinstance(raw, dict) else {}
    settings_raw = raw.get("settings") if isinstance(raw.get("settings"), dict) else {}
    inputs_raw = raw.get("inputs") if isinstance(raw.get("inputs"), dict) else {}
    results_raw = raw.get("results") if isinstance(raw.get("results"), dict) else {}

    settings: dict = {}
    for k, lim in SETTING_STR_KEYS.items():
        if isinstance(settings_raw.get(k), str):
            settings[k] = clean_str(settings_raw[k], lim)
    for k in SETTING_BOOL_KEYS:
        if isinstance(settings_raw.get(k), bool):
            settings[k] = settings_raw[k]
    for k in SETTING_LIST_KEYS:
        if isinstance(settings_raw.get(k), list):
            settings[k] = clean_word_list(settings_raw[k], max_len=MAX_SHORT)

    inputs = {k: clean_str(inputs_raw[k], lim) for k, lim in INPUT_STR_KEYS.items() if isinstance(inputs_raw.get(k), str)}
    results = {k: clean_str(results_raw[k], lim) for k, lim in RESULT_STR_KEYS.items() if isinstance(results_raw.get(k), str)}

    return {
        "settings": settings,
        "preset": normalize_preset(raw.get("preset")),
        "inputs": inputs,
        "results": results,
        "activity": _norm_act(raw.get("activity")),
        "batch_drafts": _norm_batch(raw.get("batch_drafts")),
    }


def build_workfile(snapshot, *, now: datetime | None = None) -> bytes:
    """스냅샷(허용 키만 사용) → 작업 파일 JSON bytes(UTF-8)."""
    body = normalize_snapshot(snapshot)
    doc = {
        "format": WORKFILE_FORMAT,
        "version": WORKFILE_VERSION,
        "saved_at": (now or datetime.now()).strftime("%Y-%m-%d %H:%M"),
        "notice": "학생 개인정보가 들어 있는 파일입니다. 사용 후 삭제하세요.",
        **body,
    }
    return json.dumps(doc, ensure_ascii=False, indent=1).encode("utf-8")


def _reject_constant(name):
    raise WorkfileError("작업 파일에 허용되지 않는 숫자 값(NaN·Infinity)이 있습니다.")


def parse_workfile(data, max_bytes: int = WORKFILE_MAX_BYTES) -> dict:
    """작업 파일 bytes → 정규화된 스냅샷 dict. 문제가 있으면 WorkfileError."""
    if isinstance(data, str):
        data = data.encode("utf-8", "surrogatepass")
    if not isinstance(data, (bytes, bytearray)):
        raise WorkfileError("작업 파일을 읽을 수 없습니다.")
    if not data:
        raise WorkfileError("빈 파일입니다.")
    if len(data) > max_bytes:
        raise WorkfileError(f"작업 파일이 너무 큽니다(최대 {max_bytes // 1_000_000}MB).")
    try:
        text = bytes(data).decode("utf-8-sig")
    except UnicodeDecodeError:
        raise WorkfileError("UTF-8 JSON 파일이 아닙니다.") from None
    try:
        doc = json.loads(text, parse_constant=_reject_constant)
    except WorkfileError:
        raise
    except RecursionError:
        raise WorkfileError("작업 파일 구조가 너무 깊습니다.") from None
    except (ValueError, TypeError):
        raise WorkfileError("JSON 형식이 올바르지 않습니다.") from None
    if not isinstance(doc, dict):
        raise WorkfileError("작업 파일 형식이 아닙니다.")
    if doc.get("format") != WORKFILE_FORMAT:
        raise WorkfileError("생기부 도우미 작업 파일이 아닙니다.")
    ver = doc.get("version")
    if isinstance(ver, bool) or not isinstance(ver, int):
        raise WorkfileError("작업 파일 버전 정보가 없습니다.")
    if ver > WORKFILE_VERSION or ver < 1:
        raise WorkfileError(f"지원하지 않는 작업 파일 버전입니다({ver}).")
    out = normalize_snapshot(doc)
    out["saved_at"] = clean_str(doc.get("saved_at"), 40)
    return out


def snapshot_summary(snap) -> str:
    """불러온 내용 한 줄 요약(화면 안내용)."""
    snap = snap if isinstance(snap, dict) else {}
    parts = []
    n_in = sum(1 for v in (snap.get("inputs") or {}).values() if str(v).strip())
    if n_in:
        parts.append(f"입력 {n_in}칸")
    if (snap.get("results") or {}).get("draft_text"):
        parts.append("초안 1건")
    n_act = sum(1 for k in (snap.get("activity") or {}) if k.startswith("act_sec_draft_text_"))
    if n_act:
        parts.append(f"창체·행특 초안 {n_act}건")
    n_batch = len(snap.get("batch_drafts") or [])
    if n_batch:
        parts.append(f"일괄 초안 {n_batch}명")
    p = snap.get("preset") or {}
    if p.get("school_names") or p.get("banned_words") or p.get("target_len"):
        parts.append("학교 프리셋")
    if snap.get("settings"):
        parts.append("설정")
    return ", ".join(parts) or "복원할 내용 없음"
