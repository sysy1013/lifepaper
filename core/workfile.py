# -*- coding: utf-8 -*-
"""작업 파일(JSON) 저장·불러오기 + 학교 프리셋 (순수 로직, Streamlit 비의존).

- build_workfile(snapshot) → bytes: 허용 목록(whitelist)에 있는 값만 골라 JSON으로 만든다.
  API 키·접근 암호·로그인 상태·호출 계량 같은 값은 스냅샷에 있어도 절대 들어가지 않는다.
- parse_workfile(data) → dict: 크기 상한 → UTF-8 → JSON(NaN·깊은 중첩 거부) → 형식·버전 →
  키별 타입 검사 → 문자열 정리(보이지 않는 문자·제어 문자·외톨이 서로게이트 제거, 길이 상한).
  모르는 키는 버린다. 코드 실행 경로(pickle·eval 등)는 없다.
- normalize_preset: 학교 프리셋(학교 이름·별칭, 학교 금칙어, 분량 기본값) 정규화.
- v2(현재): 검토 결과(검출·과목 구간·AI 성공 여부)·수정본·품질 진단, 일괄 검토 결과, 일괄 초안
  생성 맥락까지 저장한다. 검출 항목은 키 이름(소문자 식별자)·값 타입(문자열·bool·유한 숫자·위치)·
  개수·길이를 모두 제한하고, 화면 문구로 쓰이는 값(오류·과목명)은 마크다운 링크·이미지 기호를 뺀다.
  v1 파일은 그대로 읽는다(새 구역은 빈 값).
- v2 확장(같은 버전 번호, 없는 키는 빈 값이라 이전 v2 파일도 그대로 읽힘): 단일 검토 오탈자 결과
  (review.proofread — 구간 번호·본문 서명·항목), 명렬표 원본 표 정보(batch_review_src·batch_drafts_src —
  파일 해시·열 이름만, 학생 자료 없음), 생성 맥락 저장 여부(context_saved — 교사가 끌 수 있음).

작업 파일에는 학생 자료(이름·자기평가·초안)가 평문으로 들어간다. 서버에는 저장하지 않고
교사 PC로 내려받기만 하며, 화면에서 '사용 후 삭제'를 안내한다.
"""

from __future__ import annotations

import json
import re
from datetime import datetime

from core.textclean import normalize_spaces, strip_invisible

WORKFILE_FORMAT = "lifepaper-workfile"
# v1: 설정·입력·초안·일괄 초안. v2: + 검토 결과(단일·일괄)·수정본·품질 진단·일괄 초안 생성 맥락.
# v1 파일도 그대로 불러온다(없는 구역은 빈 값).
WORKFILE_VERSION = 2
WORKFILE_MAX_BYTES = 8_000_000  # 불러올 파일 크기 상한(8MB — 일괄 검토 본문까지 담기 때문)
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
# 화면 문구(st.error·caption)에 그대로 쓰이는 짧은 값 — 마크다운 링크·이미지 기호를 뺀다.
BATCH_MSG_FIELDS = ("error", "polish_note")

# ── v2: 검토 결과 · 품질 진단 · 오탈자 · 일괄 초안 생성 맥락 ──
MAX_FINDINGS = 300  # 결과 1건의 검출 수
MAX_FINDING_KEYS = 24
MAX_FIELD = 2_000  # 검출 항목 문자열 1개
MAX_SPANS = 50
MAX_SEGMENTS = 40
MAX_QUALITY_SCORES = 10
MAX_QUALITY_ITEMS = 10
MAX_PROOF_ITEMS = 300
MAX_STYLE_EXAMPLES = 10
MAX_INT = 10_000_000
MAX_COL = 200  # 표 열 이름 1개
MAX_COLS = 50
_FKEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_HEX_SIG_RE = re.compile(r"^[0-9a-f]{16,128}$")
BATCH_REVIEW_STR_FIELDS = {
    "text": MAX_TEXT,
    "revised": MAX_TEXT,
    "major": MAX_SHORT,
    "row_major": MAX_SHORT,
}
BATCH_REVIEW_MSG_FIELDS = ("error", "ai_error", "revised_error", "quality_error", "proofread_error", "length_note")
# 저장 크기가 상한을 넘으면 이 순서로 무거운 구역을 뺀다(불러올 수 없는 파일을 만들지 않게).
OPTIONAL_HEAVY = ("batch_review", "batch_drafts_ctx")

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


_MSG_BAD_RE = re.compile(r"[\[\]<>!`|*_#~$\\]")


def clean_msg(value, limit: int = 500) -> str:
    """화면 문구(오류·안내)로 쓰이는 값: 한 줄, 마크다운 링크·이미지·HTML 기호 제거, URL 무력화."""
    s = clean_str(value, limit * 2).replace("\n", " ")
    s = _MSG_BAD_RE.sub("", s).replace("://", ": //")
    s = re.sub(r"(?i)\bwww\.", "www ", s)
    return s.strip()[:limit]


def _clean_num(value, lo: float = 0.0, hi: float = 100.0):
    """유한한 숫자(int/float)만 범위 안에서. bool·NaN·문자열은 None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    v = float(value)
    if v != v or v in (float("inf"), float("-inf")):
        return None
    return value if lo <= v <= hi else None


# ──────────────────────────────────────────────
# v2: 검토 결과 · 품질 · 오탈자 · 일괄 초안 맥락 정규화
# ──────────────────────────────────────────────
def _norm_spans(raw, text_len: int) -> list[list[int]]:
    out: list[list[int]] = []
    if not isinstance(raw, list):
        return out
    for sp in raw[: MAX_SPANS * 4]:
        if not isinstance(sp, (list, tuple)) or len(sp) != 2:
            continue
        s = _clean_int(sp[0], 0, text_len)
        e = _clean_int(sp[1], 0, text_len)
        if s is None or e is None or e < s:
            continue
        out.append([s, e])
        if len(out) >= MAX_SPANS:
            break
    return out


def _norm_finding(raw, text_len: int) -> dict | None:
    """검출 항목 1개: 키는 소문자 식별자만, 값은 문자열·bool·유한 숫자·위치 목록만(길이 상한)."""
    if not isinstance(raw, dict):
        return None
    word = clean_str(raw.get("word"), MAX_FIELD).strip()
    if not word:
        return None
    out: dict = {"word": word}
    for k, v in raw.items():
        if len(out) >= MAX_FINDING_KEYS:
            break
        if k == "word" or not isinstance(k, str) or not _FKEY_RE.match(k) or k in FORBIDDEN_KEYS:
            continue
        if k == "spans":
            spans = _norm_spans(v, text_len)
            if spans:
                out[k] = spans
        elif k in ("start", "end"):
            n = _clean_int(v, 0, text_len)
            if n is not None:
                out[k] = n
        elif k == "subject":
            out[k] = clean_msg(v, MAX_SHORT)
        elif isinstance(v, bool):
            out[k] = v
        elif isinstance(v, str):
            out[k] = clean_str(v, MAX_FIELD)
        elif isinstance(v, (int, float)):
            n = _clean_num(v, -MAX_INT, MAX_INT)
            if n is not None:
                out[k] = n
    # 화면·표가 기대하는 기본 열(없으면 빈 값) — 형식이 다르면 기본값으로 바꾼다.
    for k in ("reason", "basis", "suggestion_1", "suggestion_2"):
        if not isinstance(out.get(k), str):
            out[k] = ""
    if not isinstance(out.get("severity"), str) or not out["severity"].strip():
        out["severity"] = "위반"
    return out


def _norm_findings(raw, text: str) -> list[dict]:
    if not isinstance(raw, list):
        return []
    n = len(text or "")
    out = []
    for f in raw[: MAX_FINDINGS * 2]:
        g = _norm_finding(f, n)
        if g is not None:
            out.append(g)
        if len(out) >= MAX_FINDINGS:
            break
    return out


def _norm_segments(raw) -> list[list[str]]:
    """과목 구간 [[과목명, 본문], ...] (과목명은 화면 라벨에 쓰이므로 기호 제거)."""
    if not isinstance(raw, list):
        return []
    out: list[list[str]] = []
    for seg in raw[:MAX_SEGMENTS]:
        if isinstance(seg, (list, tuple)) and len(seg) == 2 and isinstance(seg[1], str):
            out.append([clean_msg(seg[0], MAX_SHORT), clean_str(seg[1])])
    return out


def normalize_quality(raw) -> dict | None:
    """품질 진단 {scores:[{criterion, score(1~5), comment}], overall, improvements:[...]} 또는 None."""
    if not isinstance(raw, dict):
        return None
    scores = []
    for s in (raw.get("scores") if isinstance(raw.get("scores"), list) else [])[: MAX_QUALITY_SCORES * 2]:
        if not isinstance(s, dict):
            continue
        sc = _clean_num(s.get("score"), 0, 5)
        if sc is None:
            continue
        scores.append(
            {
                "criterion": clean_str(s.get("criterion"), 100).strip(),
                "score": sc,
                "comment": clean_str(s.get("comment"), MAX_FIELD),
            }
        )
        if len(scores) >= MAX_QUALITY_SCORES:
            break
    imps = raw.get("improvements") if isinstance(raw.get("improvements"), list) else []
    improvements = [clean_str(x, MAX_FIELD) for x in imps[:MAX_QUALITY_ITEMS] if isinstance(x, str)]
    out = {
        "scores": scores,
        "overall": clean_str(raw.get("overall"), MAX_FIELD),
        "improvements": [x for x in improvements if x.strip()],
    }
    if not (out["scores"] or out["overall"].strip() or out["improvements"]):
        return None
    return out


def normalize_proofread(raw) -> list[dict] | None:
    """오탈자 목록 [{wrong, correct, reason, context}] 또는 None(검사 안 함)."""
    if not isinstance(raw, list):
        return None
    out = []
    for it in raw[: MAX_PROOF_ITEMS * 2]:
        if not isinstance(it, dict):
            continue
        row = {k: clean_str(it.get(k), MAX_FIELD) for k in ("wrong", "correct", "reason", "context")}
        if row["wrong"].strip():
            out.append(row)
        if len(out) >= MAX_PROOF_ITEMS:
            break
    return out


def normalize_review_result(raw) -> dict | None:
    """단일 검토 결과 {text, findings, segments, ai_ok, [ai_error], [ai_failed_subjects]} 또는 None."""
    if not isinstance(raw, dict):
        return None
    text = clean_str(raw.get("text"))
    if not text.strip():
        return None
    out: dict = {
        "text": text,
        "findings": _norm_findings(raw.get("findings"), text),
        "segments": _norm_segments(raw.get("segments")),
        "ai_ok": raw.get("ai_ok") if isinstance(raw.get("ai_ok"), bool) else True,
    }
    if isinstance(raw.get("ai_error"), str) and raw["ai_error"].strip():
        out["ai_error"] = clean_msg(raw["ai_error"])
    subs = raw.get("ai_failed_subjects")
    if isinstance(subs, list):
        subs = [clean_msg(s, MAX_SHORT) for s in subs[:MAX_SEGMENTS] if isinstance(s, str)]
        if subs:
            out["ai_failed_subjects"] = subs
    return out


def _norm_batch_review(raw) -> list[dict]:
    """일괄 검토 결과 목록(학생별 본문·검출·수정본·품질·오탈자·오류)."""
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    for item in raw[:MAX_BATCH]:
        if not isinstance(item, dict):
            continue
        name = clean_name(item.get("name"))
        if not name:
            continue
        row: dict = {"name": name}
        for k, lim in BATCH_REVIEW_STR_FIELDS.items():
            row[k] = clean_str(item.get(k), lim)
        for k in BATCH_REVIEW_MSG_FIELDS:
            v = clean_msg(item.get(k))
            if v or k == "error":
                row[k] = v
        row["findings"] = _norm_findings(item.get("findings"), row["text"])
        segs = _norm_segments(item.get("segments"))
        if segs:
            row["segments"] = segs
        row["ai_ok"] = item.get("ai_ok") if isinstance(item.get("ai_ok"), bool) else True
        q = normalize_quality(item.get("quality"))
        if q is not None:
            row["quality"] = q
        pr = normalize_proofread(item.get("proofread"))
        if pr is not None:
            row["proofread"] = pr
        if not row["revised"]:
            row.pop("revised")
        out.append(row)
    return out


def normalize_draft_ctx(raw, n_batch: int | None = None) -> dict | None:
    """일괄 초안 생성 맥락('실패만 다시 시도'용) 또는 None.

    inputs는 [이름, 자기평가 원문, 읽기 오류, 학생별 진로] 4칸 목록. 학생 자료는 교사 PC의 작업 파일에만
    평문으로 남고, 다시 보낼 때는 지금 세션의 마스킹 맵으로 다시 가린다(외부 전송은 항상 마스킹).
    n_batch가 주어지면 학생 수가 같을 때만 받는다(어긋나면 재시도 대상이 틀어진다).
    """
    if not isinstance(raw, dict):
        return None
    inputs_raw = raw.get("inputs")
    if not isinstance(inputs_raw, list) or not inputs_raw or len(inputs_raw) > MAX_BATCH:
        return None
    inputs: list[tuple[str, str, str, str]] = []
    for e in inputs_raw:
        if not isinstance(e, (list, tuple)) or len(e) != 4:
            return None
        if not all(isinstance(x, str) for x in e):
            return None
        name = clean_name(e[0])
        if not name:
            return None
        inputs.append((name, clean_str(e[1]), clean_msg(e[2]), clean_str(e[3], MAX_SHORT)))
    n = len(inputs)
    if n_batch is not None and n != n_batch:
        return None

    def _str_list(key: str, limit: int) -> list[str]:
        vals = raw.get(key) if isinstance(raw.get(key), list) else []
        vals = [clean_str(v, limit) if isinstance(v, str) else "" for v in vals[:n]]
        return vals + [""] * (n - len(vals))

    styles = raw.get("style_examples") if isinstance(raw.get("style_examples"), list) else []
    target = _clean_int(raw.get("target_len"), 50, 5000)
    limit = _clean_int(raw.get("limit"), 0, 10_000)
    ctx: dict = {
        "inputs": inputs,
        "notes": _str_list("notes", MAX_TEXT),
        "prev_years": _str_list("prev_years", MAX_TEXT),
        "performance": clean_str(raw.get("performance")),
        "subject": clean_str(raw.get("subject"), 200),
        "major": clean_str(raw.get("major"), MAX_SHORT),
        "style_examples": [clean_str(s) for s in styles[:MAX_STYLE_EXAMPLES] if isinstance(s, str)],
        "target_len": target if target is not None else 500,
        "category": clean_str(raw.get("category"), 40).strip() or "세특",
        "limit": limit if limit is not None else 0,
        "auto_polish": raw.get("auto_polish") if isinstance(raw.get("auto_polish"), bool) else True,
        "eval_cols": None,
    }
    ctx["eval_cols"] = normalize_eval_cols(raw.get("eval_cols"))
    return ctx


def normalize_eval_cols(cols) -> dict | None:
    """자기평가서 엑셀 원본 표 정보(명렬표에 초안 붙이기용): {sig(hex), name_col, content_cols, notes_col}.

    학생 자료는 없다(파일 내용 해시·열 이름만). 형식이 어긋나면 None.
    """
    if not (isinstance(cols, dict) and isinstance(cols.get("sig"), str) and _HEX_SIG_RE.match(cols["sig"])):
        return None
    name_col = cols.get("name_col")
    content = cols.get("content_cols") if isinstance(cols.get("content_cols"), list) else []
    notes_col = cols.get("notes_col")
    if not isinstance(name_col, str) or not all(isinstance(c, str) for c in content):
        return None
    return {
        "sig": cols["sig"],
        "name_col": clean_str(name_col, MAX_COL),
        "content_cols": [clean_str(c, MAX_COL) for c in content[:MAX_COLS]],
        "notes_col": clean_str(notes_col, MAX_COL) if isinstance(notes_col, str) else None,
    }


def normalize_roster_src(raw) -> dict | None:
    """명렬표 일괄 검토 원본 표 정보(결과를 원본 표에 붙이기용): {sig(hex), name_col, text_col}.

    학생 자료는 없다(파일 내용 해시·열 이름만). 같은 표를 다시 올렸을 때만 버튼이 다시 보인다.
    """
    if not isinstance(raw, dict):
        return None
    sig, name_col, text_col = raw.get("sig"), raw.get("name_col"), raw.get("text_col")
    if not (isinstance(sig, str) and _HEX_SIG_RE.match(sig)):
        return None
    if not (isinstance(name_col, str) and isinstance(text_col, str)):
        return None
    name_col, text_col = clean_str(name_col, MAX_COL), clean_str(text_col, MAX_COL)
    if not name_col.strip() or not text_col.strip():
        return None
    return {"sig": sig, "name_col": name_col, "text_col": text_col}


def normalize_review_proofread(raw) -> list[dict]:
    """단일 검토 오탈자 결과 [{part, sig, items}].

    part = -1(본문 전체) 또는 과목 구간 번호(0~MAX_SEGMENTS-1), sig = 검사한 본문 서명(hex — 본문이
    바뀌면 화면에서 숨기는 기준), items = normalize_proofread 결과. 같은 part는 처음 것만.
    """
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    seen: set[int] = set()
    for e in raw[: (MAX_SEGMENTS + 1) * 2]:
        if not isinstance(e, dict):
            continue
        part = _clean_int(e.get("part"), -1, MAX_SEGMENTS - 1)
        sig = e.get("sig")
        items = normalize_proofread(e.get("items"))
        if part is None or part in seen or items is None:
            continue
        if not (isinstance(sig, str) and _HEX_SIG_RE.match(sig)):
            continue
        seen.add(part)
        out.append({"part": part, "sig": sig, "items": items})
        if len(out) > MAX_SEGMENTS:
            break
    return out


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
        for k in BATCH_MSG_FIELDS:
            row[k] = clean_msg(item.get(k), BATCH_STR_FIELDS[k])
        row["name"] = clean_name(item.get("name"))
        if not row["name"]:
            continue
        q = normalize_quality(item.get("quality"))
        if q is not None:
            row["quality"] = q
        pr = normalize_proofread(item.get("proofread"))
        if pr is not None:
            row["proofread"] = pr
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

    batch_drafts = _norm_batch(raw.get("batch_drafts"))
    review_raw = raw.get("review") if isinstance(raw.get("review"), dict) else {}
    result = normalize_review_result(review_raw.get("result"))
    review = {
        "result": result,
        "revised_text": clean_str(review_raw.get("revised_text")),
        "quality": normalize_quality(review_raw.get("quality")),
        # 오탈자 결과는 검토 결과가 있을 때만(본문 서명으로 화면 표시 여부를 다시 판정한다).
        "proofread": normalize_review_proofread(review_raw.get("proofread")) if result else [],
    }
    batch_review = _norm_batch_review(raw.get("batch_review"))
    ctx_cols = None
    raw_ctx = raw.get("batch_drafts_ctx")
    if isinstance(raw_ctx, dict):
        ctx_cols = normalize_eval_cols(raw_ctx.get("eval_cols"))
    return {
        "settings": settings,
        "preset": normalize_preset(raw.get("preset")),
        "inputs": inputs,
        "results": results,
        "activity": _norm_act(raw.get("activity")),
        "batch_drafts": batch_drafts,
        # 생성 맥락은 일괄 초안과 학생 수가 같을 때만 쓴다(어긋나면 '실패만 다시 시도' 대상이 틀어짐).
        "batch_drafts_ctx": (
            normalize_draft_ctx(raw.get("batch_drafts_ctx"), len(batch_drafts)) if batch_drafts else None
        ),
        # 자기평가서 엑셀 원본 표 정보(학생 자료 없음) — 생성 맥락을 저장하지 않아도 남겨
        # '명렬표에 결과 붙여 내려받기'를 되살린다. 생성 맥락 안의 값이 있으면 그것을 쓴다.
        "batch_drafts_src": (
            (normalize_eval_cols(raw.get("batch_drafts_src")) or ctx_cols) if batch_drafts else None
        ),
        "review": review,
        "batch_review": batch_review,
        # 명렬표 일괄 검토 원본 표 정보(학생 자료 없음) — 일괄 검토 결과가 있을 때만.
        "batch_review_src": normalize_roster_src(raw.get("batch_review_src")) if batch_review else None,
    }


def _dump(doc: dict) -> bytes:
    return json.dumps(doc, ensure_ascii=False, indent=1).encode("utf-8")


def build_workfile(
    snapshot,
    *,
    now: datetime | None = None,
    max_bytes: int = WORKFILE_MAX_BYTES,
    include_context: bool = True,
) -> bytes:
    """스냅샷(허용 키만 사용) → 작업 파일 JSON bytes(UTF-8).

    include_context=False면 일괄 초안 생성 맥락(자기평가서 원문·관찰 메모·작년 기록 등)을 빼고
    'context_saved': false를 적는다(복원 후 '실패만 다시 시도' 대신 '전체 다시 만들기' 안내).
    결과가 max_bytes를 넘으면(다시 불러올 수 없는 파일이 되므로) 일괄 검토 결과 → 일괄 초안 생성
    맥락 순으로 빼고, 뺀 구역 이름을 'omitted'에 적는다.
    """
    body = normalize_snapshot(snapshot)
    if not include_context:
        body["batch_drafts_ctx"] = None
    doc = {
        "format": WORKFILE_FORMAT,
        "version": WORKFILE_VERSION,
        "saved_at": (now or datetime.now()).strftime("%Y-%m-%d %H:%M"),
        "notice": "학생 개인정보가 들어 있는 파일입니다. 사용 후 삭제하세요.",
        "context_saved": bool(include_context),
        **body,
    }
    data = _dump(doc)
    omitted: list[str] = []
    for key in OPTIONAL_HEAVY:
        if len(data) <= max_bytes:
            break
        if doc.get(key) in (None, []):
            continue
        doc[key] = [] if key == "batch_review" else None
        if key == "batch_review":
            doc["batch_review_src"] = None
        omitted.append(key)
        doc["omitted"] = omitted
        data = _dump(doc)
    return data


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
    if ver < 2:
        # v1에는 검토 결과·생성 맥락이 없다. 같은 이름의 키가 섞여 있어도 쓰지 않는다.
        doc = {
            k: v
            for k, v in doc.items()
            if k not in ("review", "batch_review", "batch_drafts_ctx", "batch_review_src", "batch_drafts_src")
        }
    out = normalize_snapshot(doc)
    out["saved_at"] = clean_str(doc.get("saved_at"), 40)
    out["version"] = ver
    # 저장 때 생성 맥락을 일부러 뺐는지(이전 v2 파일은 키가 없음 → None = 알 수 없음).
    cs = doc.get("context_saved")
    out["context_saved"] = cs if isinstance(cs, bool) else None
    omitted = doc.get("omitted") if isinstance(doc.get("omitted"), list) else []
    out["omitted"] = [k for k in OPTIONAL_HEAVY if k in omitted]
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
    review = snap.get("review") or {}
    if review.get("result"):
        parts.append(f"검토 결과(검출 {len(review['result'].get('findings') or [])}건)")
    if str(review.get("revised_text") or "").strip():
        parts.append("수정본")
    if review.get("result") and review.get("proofread"):
        n_proof = sum(len(e.get("items") or []) for e in review["proofread"] if isinstance(e, dict))
        parts.append(f"오탈자 검사({n_proof}건)")
    n_br = len(snap.get("batch_review") or [])
    if n_br:
        parts.append(f"일괄 검토 {n_br}명")
    p = snap.get("preset") or {}
    if p.get("school_names") or p.get("banned_words") or p.get("target_len"):
        parts.append("학교 프리셋")
    if snap.get("settings"):
        parts.append("설정")
    return ", ".join(parts) or "복원할 내용 없음"
