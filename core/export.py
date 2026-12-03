# -*- coding: utf-8 -*-
"""내보내기 안전 유틸 (순수 로직, API 불필요).

- safe_zip_name / safe_zip_names: ZIP 안 파일명 정리(경로 탈출·예약어·제어문자 방지)
- build_student_bundle: (파일명, 내용) 목록 → ZIP bytes (이름은 자동 정리·중복 해소)
- neis_paste_clean / neis_paste_report: NEIS 붙여넣기용 본문 정리 + 제거 문자·바이트 보고

app.py 연결 안내(app wave 담당):
    from core.export import safe_zip_name, build_student_bundle
    zf.writestr(safe_zip_name(f"{b['name']}_수정본.txt"), b["revised"])
    # 또는 통째로: build_student_bundle([(f"{b['name']}_수정본.txt", b["revised"]), ...])
학생 이름·업로드 파일명은 사용자가 정한 값이라 '../', 'a/b', 'CON', 제어문자 등이
그대로 ZIP 엔트리명이 되면 압축 해제 시 경로 탈출·윈도우 오류가 날 수 있다.
"""

from __future__ import annotations

import io
import re
import unicodedata
import zipfile
from collections import Counter

from core.rules import neis_bytes
from core.textclean import clean_ai_text, strip_invisible

# 윈도우 금지 문자 + 경로 구분자 + C0 제어문자 + DEL
_BAD_CHARS_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f]')
_RESERVED = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)
MAX_ZIP_NAME_CHARS = 80
_DEFAULT_NAME = "파일"
_EXT_RE = re.compile(r"(\.[A-Za-z0-9]{1,10})$")


def safe_zip_name(name, max_len: int = MAX_ZIP_NAME_CHARS, default: str = _DEFAULT_NAME) -> str:
    """ZIP 엔트리(파일)명으로 안전한 이름을 만든다. 결과는 절대 빈 문자열이 아니다.

    NFC 정규화 → 보이지 않는 문자 제거 → \\ / : * ? " < > | 와 제어문자를 '_'로 →
    앞쪽 점·공백, 뒤쪽 점·공백 제거 → 윈도우 예약어(CON, NUL, COM1 …)는 앞에 '_' →
    확장자를 살려 max_len자로 자른다. 경로 구분자가 남지 않으므로 '../'도 불가능하다.
    """
    s = unicodedata.normalize("NFC", "" if name is None else str(name))
    s = s.replace("\t", " ").replace("\r", " ").replace("\n", " ")
    s = strip_invisible(_BAD_CHARS_RE.sub("_", s))
    s = s.lstrip(". ").rstrip(". ")
    if not s:
        s = default or "_"
    stem = s.split(".", 1)[0].strip().upper()
    if stem in _RESERVED:
        s = "_" + s
    max_len = max(1, int(max_len))
    if len(s) > max_len:
        m = _EXT_RE.search(s)
        ext = m.group(1) if m and len(m.group(1)) < max_len else ""
        s = s[: max_len - len(ext)].rstrip(". ") + ext
        if not s.strip(". "):
            s = (default or "_")[:max_len]
    return s


def safe_zip_names(names: list) -> list[str]:
    """여러 이름을 safe_zip_name으로 정리하고, 정리 후 겹치는 이름(대소문자 무시)에
    ' (2)' 식 순번을 확장자 앞에 붙여 모두 다르게 만든다."""
    out: list[str] = []
    used: set[str] = set()
    for raw in names:
        base = safe_zip_name(raw)
        cand = base
        k = 1
        while cand.lower() in used:
            k += 1
            m = _EXT_RE.search(base)
            stem, ext = (base[: m.start()], m.group(1)) if m else (base, "")
            suffix = f" ({k})"
            stem = stem[: max(1, MAX_ZIP_NAME_CHARS - len(ext) - len(suffix))]
            cand = f"{stem}{suffix}{ext}"
        used.add(cand.lower())
        out.append(cand)
    return out


def build_student_bundle(entries: list[tuple[str, str | bytes]]) -> bytes:
    """(파일명, 내용) 목록을 ZIP(DEFLATED) bytes로 묶는다.

    파일명은 safe_zip_names로 정리·중복 해소한다. str 내용은 UTF-8로 저장한다.
    """
    entries = list(entries or [])
    names = safe_zip_names([n for n, _ in entries])
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, (_, content) in zip(names, entries):
            data = content.encode("utf-8") if isinstance(content, str) else bytes(content or b"")
            zf.writestr(name, data)
    return buf.getvalue()


# ──────────────────────────────────────────────
# NEIS 붙여넣기용 정리
# ──────────────────────────────────────────────
def _char_label(ch: str) -> str:
    return f"U+{ord(ch):04X} {unicodedata.name(ch, 'CONTROL' if ord(ch) < 0x20 or 0x7F <= ord(ch) < 0xA0 else 'UNKNOWN')}"


def neis_paste_clean(text: str) -> tuple[str, dict[str, int]]:
    """NEIS에 붙여 넣기 좋게 본문을 정리한다 → (정리본, {제거·치환된 문자 라벨: 개수}).

    core.textclean.clean_ai_text를 그대로 쓴다: 보이지 않는 문자 제거, 전각·특수 공백 →
    보통 공백, NFC, 마크다운 흔적(제목·글머리표·굵게) 제거, 둥근 따옴표 → 곧은 따옴표,
    연속 공백 정리. removed는 원문보다 개수가 줄어든 문자(제거 또는 다른 글자로 치환)이며
    라벨은 'U+201C LEFT DOUBLE QUOTATION MARK' 형식이다.
    """
    original = text or ""
    clean = clean_ai_text(original)
    diff = Counter(original) - Counter(clean)
    removed = {_char_label(ch): n for ch, n in sorted(diff.items(), key=lambda kv: ord(kv[0]))}
    return clean, removed


def neis_paste_report(text: str) -> dict:
    """neis_paste_clean 결과 + 정리 전/후 NEIS 바이트·글자 수를 dict로 돌려준다.

    키: clean, removed, bytes_before, bytes_after, chars_before, chars_after
    """
    original = text or ""
    clean, removed = neis_paste_clean(original)
    return {
        "clean": clean,
        "removed": removed,
        "bytes_before": neis_bytes(original),
        "bytes_after": neis_bytes(clean),
        "chars_before": len(original),
        "chars_after": len(clean),
    }


def neis_paste_report_batch(items) -> list[dict]:
    """여러 본문의 neis_paste_report. items: [(이름, 본문)] 또는 [{'name', 'text'|'revised'|'draft'}].

    반환: [{'name', **neis_paste_report(본문)}] — 입력 순서. dict는 revised → draft → text 순으로 본문을 쓴다.
    """
    out: list[dict] = []
    for it in items or []:
        if isinstance(it, dict):
            name = str(it.get("name") or "")
            body = it.get("revised") or it.get("draft") or it.get("text") or ""
        elif isinstance(it, (list, tuple)) and len(it) >= 2:
            name, body = str(it[0] or ""), it[1] or ""
        else:
            name, body = "", str(it or "")
        out.append({"name": name, **neis_paste_report(str(body))})
    return out
