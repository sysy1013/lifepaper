# -*- coding: utf-8 -*-
"""원문 ↔ 수정본 비교 HTML (순수 로직·결정적, API 불필요).

문장 단위로 먼저 맞춘 뒤, 바뀐 문장 묶음만 낱말(공백 포함 토큰) 단위로 다시 비교해
<del class="lp-diff-del">·<ins class="lp-diff-ins">로 표시한다.
두 본문은 모두 html.escape(quote=True)로 이스케이프하므로 입력의 HTML·스크립트는 글자로만 보인다.
테마 CSS가 없을 때를 대비해 인라인 스타일(옅은 바탕·취소선)도 함께 붙인다.

app.py 연결 예:
    from core.diffview import diff_html, diff_stats
    st.markdown(diff_html(original, revised), unsafe_allow_html=True)
"""

from __future__ import annotations

import difflib
import html
import re

DEL_CLASS = "lp-diff-del"
INS_CLASS = "lp-diff-ins"
WRAP_CLASS = "lp-diff"
DEL_STYLE = "background:#FEE4E2;color:#912018;text-decoration:line-through;"
# 추가는 색만이 아니라 밑줄로도 구별(색각 이상·흑백 인쇄 대비) — 삭제는 취소선
INS_STYLE = (
    "background:#DCFAE6;color:#085D3A;text-decoration:underline;"
    "text-decoration-thickness:2px;text-underline-offset:3px;"
)
WRAP_STYLE = "white-space:pre-wrap;word-break:break-word;line-height:1.7;"

# 문장 조각: 끝 부호(.!?…)와 뒤 공백까지 한 조각으로 — 이어 붙이면 원문 그대로
_SENT_RE = re.compile(r"[^.!?…\n]*(?:[.!?…]+|\n|$)\s*")
_TOKEN_RE = re.compile(r"\s+|[^\s]+")


def _sentences(text: str) -> list[str]:
    return [s for s in _SENT_RE.findall(text or "") if s]


def _tokens(text: str) -> list[str]:
    return _TOKEN_RE.findall(text or "")


def _esc(s: str) -> str:
    return html.escape(s, quote=True)


def _del(s: str, inline: bool) -> str:
    if not s:
        return ""
    style = f' style="{DEL_STYLE}"' if inline else ""
    return f'<del class="{DEL_CLASS}"{style}>{_esc(s)}</del>'


def _ins(s: str, inline: bool) -> str:
    if not s:
        return ""
    style = f' style="{INS_STYLE}"' if inline else ""
    return f'<ins class="{INS_CLASS}"{style}>{_esc(s)}</ins>'


def _word_ops(a: str, b: str):
    """(태그, a조각, b조각) 낱말 단위 비교 결과."""
    ta, tb = _tokens(a), _tokens(b)
    sm = difflib.SequenceMatcher(None, ta, tb, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        a, b = "".join(ta[i1:i2]), "".join(tb[j1:j2])
        if tag == "replace" and i2 - i1 == 1 and j2 - j1 == 1:
            # 낱말 하나끼리 바뀐 경우('잘함'→'잘하였음') 비슷하면 글자 단위로 좁힌다
            cm = difflib.SequenceMatcher(None, a, b, autojunk=False)
            if cm.ratio() >= 0.5:
                for t2, x1, x2, y1, y2 in cm.get_opcodes():
                    yield t2, a[x1:x2], b[y1:y2]
                continue
        yield tag, a, b


def diff_ops(original: str, revised: str) -> list[tuple[str, str, str]]:
    """문장→낱말 2단계 비교 결과 [(tag, 원문 조각, 수정본 조각)] — tag: equal|delete|insert|replace."""
    sa, sb = _sentences(original), _sentences(revised)
    out: list[tuple[str, str, str]] = []
    sm = difflib.SequenceMatcher(None, sa, sb, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        a, b = "".join(sa[i1:i2]), "".join(sb[j1:j2])
        if tag == "equal":
            out.append(("equal", a, b))
        elif tag == "delete":
            out.append(("delete", a, ""))
        elif tag == "insert":
            out.append(("insert", "", b))
        else:
            out.extend(_word_ops(a, b))
    # 이웃한 같은 태그를 합친다
    merged: list[tuple[str, str, str]] = []
    for op in out:
        if merged and merged[-1][0] == op[0]:
            t, x, y = merged[-1]
            merged[-1] = (t, x + op[1], y + op[2])
        else:
            merged.append(op)
    return merged


def diff_html(original: str, revised: str, *, inline_style: bool = True) -> str:
    """원문→수정본 변경을 <del>/<ins>로 표시한 HTML 조각(<div class="lp-diff">).

    모든 본문 글자는 html.escape로 이스케이프된다(입력의 태그·속성은 실행되지 않음).
    inline_style=False면 클래스만 붙인다(테마 CSS가 꾸밀 때).
    """
    parts: list[str] = []
    for tag, a, b in diff_ops(original or "", revised or ""):
        if tag == "equal":
            parts.append(_esc(b))
        elif tag == "delete":
            parts.append(_del(a, inline_style))
        elif tag == "insert":
            parts.append(_ins(b, inline_style))
        else:
            parts.append(_del(a, inline_style) + _ins(b, inline_style))
    style = f' style="{WRAP_STYLE}"' if inline_style else ""
    return f'<div class="{WRAP_CLASS}"{style}>' + "".join(parts) + "</div>"


def diff_stats(original: str, revised: str) -> dict:
    """변경 통계: {chars_before, chars_after, deleted, inserted, unchanged, ratio, changed}.

    deleted/inserted/unchanged는 글자 수, ratio는 유사도(0~1, 소수 셋째 자리), changed는 바뀐 곳 수.
    """
    original, revised = original or "", revised or ""
    deleted = inserted = unchanged = changed = 0
    for tag, a, b in diff_ops(original, revised):
        if tag == "equal":
            unchanged += len(a)
            continue
        changed += 1
        deleted += len(a)
        inserted += len(b)
    total = len(original) + len(revised)
    ratio = round(2 * unchanged / total, 3) if total else 1.0
    return {
        "chars_before": len(original),
        "chars_after": len(revised),
        "deleted": deleted,
        "inserted": inserted,
        "unchanged": unchanged,
        "ratio": ratio,
        "changed": changed,
    }
