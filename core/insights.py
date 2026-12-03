# -*- coding: utf-8 -*-
"""반 전체·초안 품질 보조 지표 (순수 로직·결정적, API 불필요).

- find_near_duplicate_sentences: 학생·영역 사이의 거의 같은 문장(글자 3-gram 자카드)
  — 역색인 + 접두 거르개(prefix filtering)로 O(N²) 전체 비교를 피한다.
- repeated_endings_chart_data: 종결 어미 분포·문장 길이 목록 (st.bar_chart용, endings.ending_stats 재사용)
- uncovered_observations: 관찰 메모 중 초안에 반영되지 않은 줄 (endings.fact_tokens + 핵심 명사 겹침)
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict

from core.endings import _token_in, ending_key, ending_stats, fact_tokens, split_sentences

# ──────────────────────────────────────────────
# 문장 단위 유사 문장
# ──────────────────────────────────────────────
_SPLIT_RE = re.compile(r"(?<=[.!?。])\s+|\n+")
_WS_RE = re.compile(r"\s+")


def _norm_sentence(s: str) -> str:
    return _WS_RE.sub(" ", s or "").strip()


def _grams(s: str) -> frozenset[str]:
    t = s.replace(" ", "")
    if len(t) < 3:
        return frozenset({t}) if t else frozenset()
    return frozenset(t[i : i + 3] for i in range(len(t) - 2))


def _as_items(items) -> list[tuple[str, str]]:
    """(이름, 본문) / (이름, 영역, 본문) / {'name','text'[, 'section']} → [(라벨, 본문)]."""
    out: list[tuple[str, str]] = []
    for it in items or []:
        if isinstance(it, dict):
            name = str(it.get("name") or "")
            sec = str(it.get("section") or "")
            label = f"{name} · {sec}" if sec else name
            out.append((label, str(it.get("text") or "")))
        elif isinstance(it, (list, tuple)) and len(it) >= 3:
            out.append((f"{it[0]} · {it[1]}", str(it[2] or "")))
        elif isinstance(it, (list, tuple)) and len(it) == 2:
            out.append((str(it[0]), str(it[1] or "")))
    return out


def find_near_duplicate_sentences(
    items,
    threshold: float = 0.6,
    min_len: int = 15,
    max_pairs: int = 500,
) -> list[dict]:
    """서로 다른 항목(학생·영역) 사이에서 글자 3-gram 자카드가 threshold 이상인 문장 쌍.

    items: [(이름, 본문)] 또는 [(이름, 영역, 본문)] 또는 [{'name','text','section'}].
    공백을 뺀 길이가 min_len 미만인 문장은 건너뛴다. 같은 항목 안의 쌍은 내지 않는다.
    반환: [{a, b, sentence_a, sentence_b, score}] — score 내림차순, 같으면 입력 순서. 최대 max_pairs개.
    """
    labeled = _as_items(items)
    thr = max(0.0, min(1.0, float(threshold)))
    sents: list[tuple[int, str, frozenset[str]]] = []  # (항목 번호, 문장, 3-gram)
    for idx, (_label, text) in enumerate(labeled):
        seen: set[str] = set()
        for raw in _SPLIT_RE.split(text):
            s = _norm_sentence(raw)
            if len(s.replace(" ", "")) < min_len or s in seen:
                continue
            seen.add(s)
            g = _grams(s)
            if g:
                sents.append((idx, s, g))
    if len(sents) < 2:
        return []

    # 접두 거르개: 전체에서 드문 gram부터 정렬해 앞쪽 |x| - ceil(t|x|) + 1개만 색인·조회한다.
    # 자카드 ≥ t인 두 집합은 이 접두에서 반드시 한 gram 이상을 공유한다(PPJoin 정리).
    df = Counter(g for _i, _s, gs in sents for g in gs)
    ordered = [sorted(gs, key=lambda g: (df[g], g)) for _i, _s, gs in sents]
    index: dict[str, list[int]] = defaultdict(list)
    found: list[tuple[float, int, int]] = []
    for k, (idx, _s, gs) in enumerate(sents):
        n = len(gs)
        p = n - math.ceil(thr * n) + 1 if thr > 0 else n
        prefix = ordered[k][: max(1, p)]
        cands: set[int] = set()
        for g in prefix:
            cands.update(index.get(g, ()))
        for c in cands:
            ci, _cs, cg = sents[c]
            if ci == idx:
                continue
            m = len(cg)
            # 길이 거르개: 자카드 상한 min/max < t면 건너뜀
            if min(n, m) < thr * max(n, m):
                continue
            inter = len(gs & cg)
            score = inter / (n + m - inter)
            if score >= thr:
                found.append((score, c, k))
        for g in prefix:
            index[g].append(k)

    found.sort(key=lambda x: (-x[0], x[1], x[2]))
    out = []
    for score, a, b in found[: max(0, int(max_pairs))]:
        ia, sa, _ = sents[a]
        ib, sb, _ = sents[b]
        out.append(
            {
                "a": labeled[ia][0],
                "b": labeled[ib][0],
                "sentence_a": sa,
                "sentence_b": sb,
                "score": round(score, 3),
            }
        )
    return out


# ──────────────────────────────────────────────
# 종결 어미 분포·문장 길이 (차트용)
# ──────────────────────────────────────────────
def repeated_endings_chart_data(text_or_texts) -> dict:
    """종결 어미 분포와 문장 길이 목록.

    입력: 본문 하나(str) 또는 여러 본문(list[str]) — 여러 개면 줄바꿈으로 이어 하나로 센다.
    반환:
      counts       {어미: 횟수} (횟수 내림차순)
      ending_rows  [{'어미': '~함', '횟수': n}] — pd.DataFrame(...).set_index('어미') 후 st.bar_chart
      lengths      [문장별 글자 수]
      length_rows  [{'문장': 1, '글자 수': n}]
      top, top_count, ratio, repeated, detail, sentences — endings.ending_stats와 같은 값
    """
    if isinstance(text_or_texts, (list, tuple)):
        text = "\n".join(str(t or "") for t in text_or_texts)
    else:
        text = str(text_or_texts or "")
    st = ending_stats(text)
    counts = dict(sorted(st["counts"].items(), key=lambda kv: (-kv[1], kv[0])))
    sents = split_sentences(text)
    lengths = [len(s) for s in sents]
    return {
        "counts": counts,
        "ending_rows": [{"어미": f"~{k}", "횟수": v} for k, v in counts.items()],
        "lengths": lengths,
        "length_rows": [{"문장": i + 1, "글자 수": n} for i, n in enumerate(lengths)],
        "endings": [ending_key(s) for s in sents],
        "top": st["top"],
        "top_count": st["top_count"],
        "ratio": st["ratio"],
        "repeated": st["repeated"],
        "detail": st["detail"],
        "sentences": st["sentences"],
    }


# ──────────────────────────────────────────────
# 관찰 메모 반영 확인
# ──────────────────────────────────────────────
_BULLET_RE = re.compile(r"^\s*(?:[-*•·○●▪▶►]+|\d+[.)]|[(（]?\d+[)）])\s*")
_HANGUL_WORD_RE = re.compile(r"[가-힣]{2,}")
# 낱말 끝에서 떼어 낼 조사·어미(긴 것부터)
_SUFFIXES = tuple(
    sorted(
        {
            "에게서", "으로써", "으로서", "에서는", "에서도", "까지", "부터", "에게", "에서", "으로",
            "하였음", "하였다", "하여", "하고", "하며", "했음", "했다", "한다", "하는", "해서",
            "함", "했", "한", "할", "하",
            "이며", "이고", "이다", "임",
            "을", "를", "이", "가", "은", "는", "의", "에", "와", "과", "도", "만", "로",
            "들",
        },
        key=len,
        reverse=True,
    )
)
# 메모에 흔하지만 내용을 가르지 않는 낱말
_STOP = frozenset(
    {
        "활동", "수업", "학생", "참여", "통해", "대해", "대한", "관련", "내용", "시간", "과정",
        "모습", "자신", "부분", "정도", "이후", "이번", "다음", "그리고", "또한", "있음", "있는",
        "있다", "보임", "가지", "하기", "위해", "위한", "등을", "매우", "많이", "같은",
    }
)


def _stem(word: str) -> str:
    for suf in _SUFFIXES:
        if word.endswith(suf) and len(word) - len(suf) >= 2:
            return word[: -len(suf)]
    return word


def observation_key_terms(line: str) -> dict:
    """메모 한 줄의 핵심 토큰: {'facts': 사실 토큰(숫자·따옴표·영문), 'nouns': 한글 핵심 낱말 줄기}."""
    s = _BULLET_RE.sub("", line or "")
    facts = sorted(fact_tokens(s))
    nouns: list[str] = []
    for w in _HANGUL_WORD_RE.findall(s):
        st = _stem(w)
        if len(st) >= 2 and st not in _STOP and w not in _STOP and st not in nouns:
            nouns.append(st)
    return {"facts": facts, "nouns": nouns}


def _split_lines(observations) -> list[str]:
    if isinstance(observations, str):
        lines = observations.splitlines()
    else:
        lines = [str(x or "") for x in (observations or [])]
    return [ln for ln in lines if ln.strip()]


def is_observation_covered(line: str, draft: str, min_ratio: float = 0.5) -> bool:
    """메모 한 줄이 초안에 반영됐는가.

    - 사실 토큰(숫자·따옴표 안 표현·영문)이 있으면 모두 초안에 있어야 한다.
    - 한글 핵심 낱말은 min_ratio 이상이 초안(공백 무시)에 있어야 한다.
    - 판단할 토큰이 하나도 없는 줄은 반영된 것으로 본다(오탐 방지).
    """
    terms = observation_key_terms(line)
    draft = draft or ""
    compact = re.sub(r"\s", "", draft)
    if terms["facts"] and not all(_token_in(t, draft) or t in compact for t in terms["facts"]):
        return False
    nouns = terms["nouns"]
    if not nouns:
        return True
    hit = sum(1 for n in nouns if n in compact)
    return hit / len(nouns) >= min_ratio


def uncovered_observations(observations_lines, draft: str, min_ratio: float = 0.5) -> list[str]:
    """관찰 메모(여러 줄 문자열 또는 줄 목록) 중 초안에 반영되지 않은 줄(앞뒤 공백 제거)을 입력 순서로."""
    return [
        ln.strip()
        for ln in _split_lines(observations_lines)
        if not is_observation_covered(ln, draft, min_ratio)
    ]
