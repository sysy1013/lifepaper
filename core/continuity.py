# -*- coding: utf-8 -*-
"""학년 연속성: 작년 세특을 초안 프롬프트의 참고 자료로 쓰기 위한 순수 도우미.

- PREV_YEAR_MAX_CHARS: 프롬프트에 넣는 작년 세특 길이 상한(앞부분만 사용)
- guess_prev_year_column: 엑셀 자기평가서에서 '작년 세특' 열 추정
- prev_year_column_values: parse_eval_table_with_notes와 같은 행 규칙으로 학생별 작년 세특 목록
- repeated_from_previous: 올해 초안에서 작년 세특과 거의 같은 문장(API 호출 없음)
"""

from __future__ import annotations

from core.insights import find_near_duplicate_sentences

PREV_YEAR_MAX_CHARS = 3_000
PREV_LABEL = "작년 세특"
DRAFT_LABEL = "올해 초안"
_PREV_COLUMN_KEYWORDS = ("작년", "전년", "이전 학년", "이전학년", "지난 학년", "지난학년", "전학년")


def cap_prev_year(text) -> str:
    s = "" if text is None else str(text)
    return s.strip()[:PREV_YEAR_MAX_CHARS]


def guess_prev_year_column(df) -> str | None:
    """'작년 세특'처럼 이전 학년 기록이 들어간 열 이름을 찾는다. 없으면 None."""
    for col in getattr(df, "columns", []):
        label = str(col).strip()
        if any(k in label for k in _PREV_COLUMN_KEYWORDS):
            return col
    return None


def _cell(row, col) -> str:
    if not col or col not in row.index:
        return ""
    v = row[col]
    try:
        import pandas as pd

        if pd.isna(v):
            return ""
    except (TypeError, ValueError):
        pass
    return str(v).strip()


def prev_year_column_values(df, name_col, content_cols, notes_col=None, prev_col=None) -> list[str]:
    """core.parsing.parse_eval_table_with_notes와 같은 순서·같은 행 포함 규칙으로 작년 세특 목록.

    content_cols에서 notes_col·prev_col은 빠진다고 본다(앱이 빼고 넘긴다).
    prev_col이 없으면 행 수만큼 ""를 돌려준다.
    """
    from core.parsing import merge_eval_cells

    cols = [c for c in (content_cols or []) if c not in (notes_col, prev_col)]
    out: list[str] = []
    for _, row in df.iterrows():
        name = _cell(row, name_col)
        if not name:
            continue
        if not merge_eval_cells(row, cols) and not _cell(row, notes_col):
            continue
        out.append(cap_prev_year(_cell(row, prev_col)) if prev_col else "")
    return out


def repeated_from_previous(prev: str, draft: str, threshold: float = 0.55) -> list[dict]:
    """올해 초안 문장 중 작년 세특 문장과 거의 같은 것 [{previous, current, score}]."""
    if not (prev or "").strip() or not (draft or "").strip():
        return []
    pairs = find_near_duplicate_sentences(
        [(PREV_LABEL, prev), (DRAFT_LABEL, draft)], threshold=threshold, min_len=12
    )
    out = []
    for p in pairs:
        if p["a"] == PREV_LABEL:
            out.append({"previous": p["sentence_a"], "current": p["sentence_b"], "score": p["score"]})
        else:
            out.append({"previous": p["sentence_b"], "current": p["sentence_a"], "score": p["score"]})
    return out
