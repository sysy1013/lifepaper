# -*- coding: utf-8 -*-
"""문장 대안 제안용 순수 도우미 (API 불필요).

- flagged_sentences: 검출 결과(findings)가 들어 있는 원문 문장 목록(문장마다 검출어·사유 묶음)
- normalize_alternatives: 모델 JSON 응답 → 대안 문자열 목록(최대 2개, 길이 상한)
- compliant_alternatives: 규칙 검사(금칙어 포함)를 통과하고 검출어가 남지 않은 대안만
- estimate_alt_cost_usd: 대안 1회 호출의 대략적 비용 상한(USD) — 화면 안내용
"""

from __future__ import annotations

import re

ALT_MAX = 2
ALT_MAX_CHARS = 600
FLAGGED_MAX = 20
SENTENCE_MAX_CHARS = 600

_SPLIT_RE = re.compile(r"(?<=[.!?。])\s+|\n+")
_WS_RE = re.compile(r"\s+")


def split_sentences_keep(text: str) -> list[str]:
    """원문을 문장으로 나눈다(앞뒤 공백 제거, 빈 문장 제외)."""
    return [s.strip() for s in _SPLIT_RE.split(text or "") if s and s.strip()]


def flagged_sentences(text: str, findings, ignored=(), limit: int = FLAGGED_MAX) -> list[dict]:
    """검출어가 들어 있는 문장 [{sentence, words, reasons}] — 원문 순서, 문장 중복 없이, 최대 limit개."""
    ignore = {w for w in (ignored or ()) if w}
    items: list[tuple[str, str]] = []
    for f in findings or []:
        if not isinstance(f, dict):
            continue
        w = str(f.get("word") or "").strip()
        if not w or w in ignore:
            continue
        items.append((w, str(f.get("reason") or f.get("problem") or "").strip()))
    if not items:
        return []
    out: list[dict] = []
    for sent in split_sentences_keep(text):
        words: list[str] = []
        reasons: list[str] = []
        for w, r in items:
            if w in sent and w not in words:
                words.append(w)
                if r and r not in reasons:
                    reasons.append(r)
        if words:
            out.append(
                {"sentence": sent[:SENTENCE_MAX_CHARS], "words": words, "reasons": reasons[:4]}
            )
            if len(out) >= max(1, int(limit)):
                break
    return out


def normalize_alternatives(parsed, max_n: int = ALT_MAX, max_chars: int = ALT_MAX_CHARS) -> list[str]:
    """{"alternatives": [...]} 또는 목록 → 정리된 대안 문자열(빈 값·중복 제외, 한 줄, 길이 상한)."""
    if isinstance(parsed, dict):
        raw = parsed.get("alternatives")
    else:
        raw = parsed
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        if isinstance(item, dict):
            item = item.get("text") or item.get("sentence") or ""
        if not isinstance(item, str):
            continue
        s = _WS_RE.sub(" ", item).strip()[:max_chars]
        if s and s not in out:
            out.append(s)
        if len(out) >= max_n:
            break
    return out


def compliant_alternatives(alts, flagged_words=(), custom_words=()) -> list[str]:
    """규칙 기반 금지 패턴(사용자 금칙어 포함)이 없고 원래 검출어가 남지 않은 대안만 돌려준다."""
    from core.rules import rule_based_filter

    words = [w for w in (flagged_words or ()) if w]
    out: list[str] = []
    for a in alts or []:
        if not isinstance(a, str) or not a.strip():
            continue
        if any(w in a for w in words):
            continue
        if rule_based_filter(a, list(custom_words or []), include_hints=False):
            continue
        out.append(a)
    return out


# 대략적 토큰 추정: 시스템 지시문 ~1,200 토큰 + 문장, 출력(사고 포함) 넉넉히.
_SYS_TOKENS = 1_200
_OUT_BASE_TOKENS = 1_500


def estimate_alt_cost_usd(model: str, sentence_chars: int, *, on: str | None = None) -> float:
    """대안 제안 1회 호출 비용의 대략적 상한(USD). 가격표에 없는 모델은 0."""
    from core.gemini import MODEL_PRICES, POST_PROMO_PRICES, PRICE_PROMO_END

    import datetime as _dt

    day = on or _dt.date.today().isoformat()
    price = (POST_PROMO_PRICES.get(model) if day > PRICE_PROMO_END else None) or MODEL_PRICES.get(
        model or ""
    )
    if not price:
        return 0.0
    n = max(0, int(sentence_chars or 0))
    in_tok = _SYS_TOKENS + n * 2
    out_tok = _OUT_BASE_TOKENS + n * 4
    return round((in_tok * price[0] + out_tok * price[1]) / 1_000_000, 6)
