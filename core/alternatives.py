# -*- coding: utf-8 -*-
"""문장 대안 제안용 순수 도우미 (API 불필요).

- flagged_sentences: 검출 결과(findings)가 들어 있는 원문 문장 목록(문장마다 검출어·사유 묶음)
- normalize_alternatives: 모델 JSON 응답 → 대안 문자열 목록(최대 2개, 길이 상한)
- compliant_alternatives: 규칙 검사(금칙어 포함)를 통과하고 검출어가 남지 않은 대안만
- estimate_alt_cost_usd: 대안 1회 호출 비용 추정(USD, 호출 전) — 이전 호출의 실제 토큰 사용량이 있으면
  그 평균으로, 없으면 글자 수 기반 상한으로
- observed_row / actual_cost_usd: 호출 뒤 usage_metadata(capture_usage)로 실제 토큰·비용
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


OBSERVED_KEEP = 10  # 실제 사용량 기록은 최근 10회만


def _price_for(model: str, on: str | None):
    from core.gemini import MODEL_PRICES, POST_PROMO_PRICES, PRICE_PROMO_END

    import datetime as _dt

    day = on or _dt.date.today().isoformat()
    return (POST_PROMO_PRICES.get(model) if day > PRICE_PROMO_END else None) or MODEL_PRICES.get(
        model or ""
    )


def _num(v) -> int:
    if isinstance(v, bool):
        return 0
    try:
        return max(0, int(v or 0))
    except (TypeError, ValueError):
        return 0


def estimate_alt_cost_usd(
    model: str, sentence_chars: int, *, on: str | None = None, observed=None
) -> float:
    """대안 제안 1회 호출 비용 추정(USD, 호출 전 안내용). 가격표에 없는 모델은 0.

    observed(이전 대안 호출의 실제 사용량 [{input_tokens, output_tokens, chars}])가 있으면 그 평균
    토큰 수를 쓰고 문장 길이 차이만큼 보정한다. 없으면 글자 수 기반의 넉넉한 상한을 쓴다.
    """
    price = _price_for(model, on)
    if not price:
        return 0.0
    n = max(0, int(sentence_chars or 0))
    rows = [r for r in (observed or []) if isinstance(r, dict) and _num(r.get("input_tokens"))]
    if rows:
        k = len(rows)
        avg_in = sum(_num(r.get("input_tokens")) for r in rows) / k
        avg_out = sum(_num(r.get("output_tokens")) for r in rows) / k
        avg_chars = sum(_num(r.get("chars")) for r in rows) / k
        in_tok = max(0.0, avg_in + (n - avg_chars) * 2)
        out_tok = max(0.0, avg_out + (n - avg_chars) * 2)
    else:
        in_tok = _SYS_TOKENS + n * 2
        out_tok = _OUT_BASE_TOKENS + n * 4
    return round((in_tok * price[0] + out_tok * price[1]) / 1_000_000, 6)


def observed_row(usage, sentence_chars: int) -> dict | None:
    """capture_usage 결과(모델별) → 기록 1건 {input_tokens, output_tokens(사고 포함), chars}. 없으면 None."""
    from core.gemini import usage_totals

    t = usage_totals(usage)
    if not t["calls"] or not (t["input_tokens"] or t["output_tokens"] or t["thoughts_tokens"]):
        return None
    return {
        "input_tokens": t["input_tokens"],
        "output_tokens": t["output_tokens"] + t["thoughts_tokens"],
        "chars": max(0, int(sentence_chars or 0)),
    }


def actual_cost_usd(usage, *, on: str | None = None) -> tuple[float, dict] | None:
    """호출 뒤 실제 사용량(모델별, 폴백 모델 포함) → (USD, 합계 토큰). 사용량 정보가 없으면 None."""
    from core.gemini import estimate_cost, usage_totals

    t = usage_totals(usage)
    if not t["calls"]:
        return None
    est = estimate_cost(usage, on=on)
    return float(est["total_usd"]), t
