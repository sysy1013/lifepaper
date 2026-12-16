# -*- coding: utf-8 -*-
"""종결 어미 분포·'AI 티 줄이기' 결과 검증 (순수 로직·결정적, API 불필요).

문장 분리·어미 키·'같은 어미 반복' 판정은 core.aitell 내부 구현을 그대로 가져다 써서
AI 티 점검 화면과 판정 기준이 어긋나지 않게 한다(로직 중복 없음).
core.gemini.polish_natural이 AI 결과를 받은 뒤 validate_polish로 통과 여부를 정한다.
판별기 회피 보장이 아니라 '사실은 그대로, 문체만 덜 단조롭게'를 확인하는 안전장치다.
"""

from __future__ import annotations

import math
import re
from collections import Counter

from core.aitell import _ending, _ending_findings, _sentences, ai_tell_report, ungrounded_modifiers
from core.rules import collect_style_issues, neis_bytes, rule_based_filter

# 한글 음절 받침 번호 (유니코드 한글 음절 = 0xAC00 + (초성*21 + 중성)*28 + 종성)
_JONG_M = 16  # ㅁ (함·임·됨·음·보임·드러남)
_JONG_LM = 10  # ㄻ (이끎·삶)
_HANGUL_FIRST, _HANGUL_LAST = 0xAC00, 0xD7A3
_WORD_RE = re.compile(r"[가-힣A-Za-z0-9]+")

# 사실 토큰: 숫자열, 따옴표·낫표 안 표현, 마스킹 토큰, 영문 낱말
_Q = (
    (chr(0x300C), chr(0x300D)),  # 「 」
    (chr(0x300E), chr(0x300F)),  # 『 』
    (chr(0x201C), chr(0x201D)),  # “ ”
    (chr(0x2018), chr(0x2019)),  # ‘ ’
    ('"', '"'),
    ("'", "'"),
    (chr(0x300A), chr(0x300B)),  # 《 》 (마스킹 토큰 《비공개n》 포함)
    ("<", ">"),
)
_QUOTE_RES = [re.compile(re.escape(a) + r"([^" + re.escape(a + b) + r"\n]{1,40})" + re.escape(b)) for a, b in _Q]
_DIGIT_RE = re.compile(r"\d+(?:[.,]\d+)*")
_LATIN_RE = re.compile(r"[A-Za-z][A-Za-z0-9+#.\-]*")


def split_sentences(text: str) -> list[str]:
    """AI 티 점검과 같은 기준으로 문장을 나눈다."""
    return _sentences(text)


def ending_key(sentence: str) -> str:
    """AI 티 점검과 같은 종결 어미 키('함'·'임'·'보임'·'드러남'…)."""
    return _ending(sentence)


def _is_nominal_syllable(ch: str) -> bool:
    code = ord(ch)
    if not (_HANGUL_FIRST <= code <= _HANGUL_LAST):
        return False
    return (code - _HANGUL_FIRST) % 28 in (_JONG_M, _JONG_LM)


def ending_class(sentence: str) -> str:
    """문장 끝 갈래.

    - 'compound:<어미>' : '보임'·'드러남'·'돋보임' 같은 묶음 어미
    - 'nominal:<글자>'  : 받침 ㅁ/ㄻ 명사형 종결('~함'·'~임'·'~됨'·'~음'·'~이끎')
    - 'plain'           : 서술형 종결('~했다', '~한다', '~해요') — 개조식 아님
    - 'noun'            : 명사(구)로 끝남('~한 태도', '~탐구')
    - ''                : 낱말 없음
    """
    words = _WORD_RE.findall(sentence or "")
    if not words:
        return ""
    key = _ending(sentence)
    if len(key) >= 2:
        return f"compound:{key}"
    if words[-1][-1] in _PLAIN_FINAL and len(words[-1]) >= 2:
        return "plain"
    if _is_nominal_syllable(words[-1][-1]):
        return f"nominal:{key}"
    return "noun"


def ending_stats(text: str) -> dict:
    """종결 어미 분포. repeated는 aitell '같은 어미 반복' 지적과 같은 판정이다.

    반환: {sentences, counts{어미: 횟수}, top, top_count, ratio, repeated, detail, classes}
    """
    sents = _sentences(text or "")
    ends = [e for e in (_ending(s) for s in sents) if e]
    counts = Counter(ends)
    top, top_count = counts.most_common(1)[0] if counts else ("", 0)
    found = _ending_findings(sents)
    return {
        "sentences": len(sents),
        "counts": dict(counts),
        "top": top,
        "top_count": top_count,
        "ratio": round(top_count / len(ends), 3) if ends else 0.0,
        "repeated": bool(found),
        "detail": found[0]["detail"] if found else "",
        "classes": dict(Counter(ending_class(s) for s in sents)),
    }


_PLAIN_FINAL = ("다", "요", "까")


def non_nominal_endings(text: str) -> int:
    """개조식이 아닌 종결 개수.

    check_draft의 style_endings(~했다·~한다·~입니다 …)와, 그 정규식이 놓치는 일반 서술형
    ('~모았다', '~모은다' 등 '다/요/까'로 끝나는 문장) 중 큰 값을 쓴다.
    """
    style = sum(
        1 for i in collect_style_issues(text or "") if i.get("rule_id") == "style_ending"
    )
    plain = sum(1 for s in _sentences(text or "") if ending_class(s) == "plain")
    return max(style, plain)


# 한글 수 표현('열 차례', '세 번', '다섯 명') — 숫자와 같은 사실 토큰으로 본다.
# '한'은 '한 번 더'·'한 가지'처럼 문체로 붙었다 빠지는 일이 잦아 넣지 않는다.
_HANGUL_NUM = r"(?:두|세|네|다섯|여섯|일곱|여덟|아홉|열|스무|서른|마흔|쉰|수십|수백|수천)"
_HANGUL_COUNT_RE = re.compile(
    r"(?<![가-힣])" + _HANGUL_NUM
    + r"\s?(?:차례|번째|번|회|명|권|편|개월|시간|주|달|해|가지|개)"
    # 뒤가 낱말 끝이거나 조사('열 차례에', '세 번을') — '세 주제', '두 해석' 같은 다른 낱말은 제외
    r"(?=$|[^가-힣]|[을를이가은는의에도만씩로와과](?![가-힣]))"
)
# 빠졌을 때는 문체 정리로 볼 수 있는 개수 틀('두 가지', '세 개')
_COUNT_FRAME_RE = re.compile(r"(?:가지|개)$")
# 원문에 없던 성과·평가·외부 인정 주장(지어낸 사실) — 원문에 같은 낱말이 없으면 실패
_CLAIM_RE = re.compile(
    r"학회|학술지|논문|대회|수상|입상|표창|칭찬(?:을\s?)?받|인정(?:을\s?)?받|호평|극찬|선발|1위|만점|"
    r"최우수|우수상|대상을|교수|전문가|언론|신문|방송|게재|초청|특허|출간|출판"
)


# ENDING_RULES가 금지하는 맺음(평가형). 다듬기·어미 바꾸기 결과에 새로 생기면 실패.
_BANNED_ENDING_RE = re.compile(r"돋보(?:임|였|이는)|인상적(?:임|이었|인)")


def _digit_in(tok: str, text: str) -> bool:
    """숫자 토큰이 text에 경계까지 맞게 있는가 ('3'이 '30' 안에 있는 것은 아님)."""
    return bool(re.search(r"(?<![\d.,])" + re.escape(tok) + r"(?![\d]|[.,]\d)", text))


def _latin_in(tok: str, text: str) -> bool:
    return bool(re.search(r"(?<![A-Za-z0-9])" + re.escape(tok) + r"(?![A-Za-z0-9])", text))


def _token_in(tok: str, text: str) -> bool:
    if _DIGIT_RE.fullmatch(tok):
        return _digit_in(tok, text)
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9+#.\-]*", tok):
        return _latin_in(tok, text)
    return tok in text


def _hangul_counts(text: str) -> set[str]:
    return {re.sub(r"\s", "", m.group()) for m in _HANGUL_COUNT_RE.finditer(text or "")}


def fact_tokens(text: str) -> set[str]:
    """그대로 남아야 하는 토큰: 숫자열, 따옴표·낫표 안 표현, 《비공개n》, 영문 낱말."""
    text = text or ""
    toks = set(_DIGIT_RE.findall(text)) | set(_LATIN_RE.findall(text))
    for rx in _QUOTE_RES:
        toks |= {m.strip() for m in rx.findall(text) if m.strip()}
    return {t.strip(".,-") for t in toks if t.strip(".,-")}


def fact_token_problems(before: str, after: str) -> list[str]:
    """사실 토큰 비교. 빠진 토큰·새로 생긴 숫자·새 사실 주장이 있으면 사유 줄을 돌려준다.

    - 숫자·영문 낱말은 경계까지 맞춰 비교한다('3'→'30'은 빠진 것이자 새 숫자).
    - 한글 수 표현('열 차례')도 숫자처럼 본다. 빠진 개수 틀('두 가지')은 문체 정리로 허용.
    - 원문에 없던 성과·외부 인정 낱말('학회', '칭찬받음', '수상' 등)이 생기면 지어낸 사실로 본다.
    """
    before, after = before or "", after or ""
    probs = []
    b, a = fact_tokens(before), fact_tokens(after)
    missing = sorted(t for t in b if not _token_in(t, after))
    hb, ha = _hangul_counts(before), _hangul_counts(after)
    no_space_after = re.sub(r"\s", "", after)
    missing += sorted(t for t in hb - ha if t not in no_space_after and not _COUNT_FRAME_RE.search(t))
    if missing:
        probs.append("원문의 숫자·고유 표현이 빠짐: " + ", ".join(f"「{t}」" for t in missing[:5]))
    new_digits = sorted(t for t in a if _DIGIT_RE.fullmatch(t) and not _digit_in(t, before))
    no_space_before = re.sub(r"\s", "", before)
    new_digits += sorted(t for t in ha - hb if t not in no_space_before)
    if new_digits:
        probs.append("원문에 없는 숫자가 생김: " + ", ".join(f"「{t}」" for t in new_digits[:5]))
    claims = []
    for m in _CLAIM_RE.finditer(after):
        key = re.sub(r"\s", "", m.group())
        if key not in no_space_before and key not in claims:
            claims.append(key)
    if claims:
        probs.append("원문에 없는 사실(성과·평가)이 생김: " + ", ".join(f"「{t}」" for t in claims[:5]))
    return probs


def _violation_words(text: str, custom_words) -> set[str]:
    return {
        f["word"]
        for f in rule_based_filter(text or "", list(custom_words or []), include_hints=False)
    }


def _violations(text: str, custom_words) -> int:
    return len(_violation_words(text, custom_words))


def validate_polish(
    before: str,
    after: str,
    *,
    limit_chars: int | None = None,
    custom_words=None,
    tolerance: float = 0.08,
    shrink_tolerance: float = 0.20,
    fact_before: str | None = None,
    fact_after: str | None = None,
    source: str | None = None,
) -> dict:
    """AI가 다듬은 결과(after)를 원문(before)과 비교해 통과 여부를 정한다.

    규칙(하나라도 어기면 실패):
      a) 기재 금지 의심(rule_based_filter + custom_words) 낱말이 새로 생기지 않음(개수·집합 모두)
      b) 글자 수가 +tolerance 이하로 늘고 -shrink_tolerance 이하로 줄어듦(비대칭: 요약·평가
         맺음 삭제로 짧아지는 것은 넉넉히 허용), 한도(limit_chars 글자·limit_chars*3 NEIS Byte) 이내
         (원문이 이미 한도를 넘었으면 원문보다 늘지 않음)
      f) 원문(before)·입력 자료(source)에 없던 평가 부사·정도 수식어가 새로 생기지 않음
      g) '돋보임'·'인상적임' 맺음이 새로 생기지 않음
      h) 원문에 종결 어미 연속·몰림(ending_variety_reason)이 있었으면 나아져야 함
      c) AI 티가 나아짐: 점수가 오르지 않고, 원문에 '같은 어미 반복'이 있었으면 그 비율이 줄어듦,
         없었으면 점수가 줄어듦
      d) 숫자·따옴표/낫표 표현·마스킹 토큰·영문 낱말이 모두 남고 새 숫자가 없음
         (fact_before/fact_after가 있으면 그것으로 비교 — 마스킹된 전송본끼리 비교할 때)
      e) 개조식이 아닌 종결이 늘지 않음
    반환: {ok, reasons, before_stats, after_stats, before_score, after_score}
    """
    before, after = before or "", (after or "").strip()
    reasons: list[str] = []
    bs, as_ = ending_stats(before), ending_stats(after)
    b_score, a_score = ai_tell_report(before)["score"], ai_tell_report(after)["score"]
    out = {
        "ok": False,
        "reasons": reasons,
        "before_stats": bs,
        "after_stats": as_,
        "before_score": b_score,
        "after_score": a_score,
    }
    if not after:
        reasons.append("빈 결과")
        return out
    if after == before.strip():
        reasons.append("바뀐 곳이 없음")
        return out

    # a) 기재 금지 의심 표현
    # 개수가 아니라 낱말 집합으로 비교한다('서울대'→'연세대'처럼 바꿔치기해도 잡힘).
    wb, wa = _violation_words(before, custom_words), _violation_words(after, custom_words)
    new_words = sorted(wa - wb)
    if len(wa) > len(wb):
        reasons.append(f"기재 금지 의심 표현이 늘어남({len(wb)}→{len(wa)}건)")
    if new_words:
        reasons.append(
            "원문에 없던 기재 금지 의심 표현이 생김: " + ", ".join(f"「{w}」" for w in new_words[:5])
        )

    # b) 분량·한도
    n_b, n_a = len(before), len(after)
    allow_up = max(math.ceil(n_b * tolerance), 2)
    allow_down = max(math.ceil(n_b * shrink_tolerance), 2)
    if n_a - n_b > allow_up:
        reasons.append(f"분량이 +{round(tolerance * 100)}%를 넘게 늘어남({n_b}→{n_a}자)")
    elif n_b - n_a > allow_down:
        reasons.append(f"분량이 -{round(shrink_tolerance * 100)}%를 넘게 줄어듦({n_b}→{n_a}자)")
    if limit_chars:
        lim_b = int(limit_chars) * 3
        cap_chars = max(int(limit_chars), n_b)
        cap_bytes = max(lim_b, neis_bytes(before))
        if n_a > cap_chars or neis_bytes(after) > cap_bytes:
            reasons.append(
                f"한도 초과({n_a}자/{neis_bytes(after)}Byte, 한도 {limit_chars}자/{lim_b}Byte)"
            )

    # c) AI 티 개선 (입력에 없는 수식어를 지운 것도 개선으로 본다)
    mods_fixed = bool(source) and len(ungrounded_modifiers(after, source)) < len(
        ungrounded_modifiers(before, source)
    )
    vb = ending_variety_reason(before)
    if (
        vb
        and not ending_variety_improved(before, after)
        and not (a_score < b_score or mods_fixed)
    ):
        # 어미 연속·몰림만 있던 글: 그 문제가 나아져야 통과. 요약·평가 맺음 삭제 등 다른 개선이
        # 있으면(점수 하락·수식어 제거) 그 개선은 살린다 — 남은 단조로움은 고칠 곳 목록에 뜬다.
        reasons.append(f"종결 어미 연속·몰림이 줄지 않음({ending_variety_reason(after)})")
    if a_score > b_score:
        reasons.append(f"AI 티 점수가 오름({b_score}→{a_score})")
    elif mods_fixed:
        pass
    elif bs["repeated"]:
        if not (as_["ratio"] < bs["ratio"] or not as_["repeated"]):
            reasons.append(
                f"같은 어미 반복이 줄지 않음(「~{bs['top']}」 {bs['top_count']}회 → "
                f"「~{as_['top']}」 {as_['top_count']}회)"
            )
    elif vb:
        pass  # 위에서 어미 연속·몰림 개선 여부로 판정함
    elif a_score >= b_score:
        reasons.append(f"AI 티 점수가 줄지 않음({b_score}→{a_score})")

    # d) 사실 토큰
    reasons.extend(
        fact_token_problems(
            before if fact_before is None else fact_before,
            after if fact_after is None else fact_after,
        )
    )

    # g) 금지 맺음('돋보임'·'인상적임')이 새로 생기지 않음(어미를 바꾸다 생기는 경우 차단)
    new_banned = sorted(
        {m.group() for m in _BANNED_ENDING_RE.finditer(after)}
        - {m.group() for m in _BANNED_ENDING_RE.finditer(before)}
    )
    if new_banned:
        reasons.append("쓰지 않는 맺음말이 생김: " + ", ".join(f"「{w}」" for w in new_banned))

    # e) 개조식 종결
    eb, ea = non_nominal_endings(before), non_nominal_endings(after)
    if ea > eb:
        reasons.append(f"개조식이 아닌 종결이 늘어남({eb}→{ea}곳)")

    # f) 근거 없는 평가 부사·수식어 (원문·입력 자료 어디에도 없던 말)
    new_mods = ungrounded_modifiers(after, before + "\n" + (source or ""))
    if new_mods:
        reasons.append(
            "원문·입력에 없던 평가 부사·수식어가 생김: " + ", ".join(f"「{w}」" for w in new_mods[:5])
        )

    out["ok"] = not reasons
    return out


def length_guard_reason(
    before: str, after: str, source: str | None = None, custom_words=None
) -> str:
    """분량 조절(특히 늘리기) 결과가 원문·입력 자료 밖 내용을 지어냈는지 로컬로 본다.

    다음 중 하나라도 있으면 사유 문자열, 없으면 "":
      - 원문·입력에 없던 평가 부사·정도 수식어(ungrounded_modifiers)
      - 원문·입력에 없던 숫자, 성과·외부 인정 표현(fact_token_problems — 빠진 토큰은 줄이기라 허용)
      - 원문에 없던 기재 금지 의심 표현
    source는 로컬 판정에만 쓴다(전송 없음).
    """
    after = (after or "").strip()
    if not after:
        return ""
    ref = (before or "") + "\n" + (source or "")
    probs: list[str] = []
    mods = ungrounded_modifiers(after, ref)
    if mods:
        probs.append("입력에 없던 수식어: " + ", ".join(f"「{w}」" for w in mods[:5]))
    probs += [
        p for p in fact_token_problems(ref, after) if not p.startswith("원문의 숫자·고유 표현이 빠짐")
    ]
    new_words = sorted(_violation_words(after, custom_words) - _violation_words(before, custom_words))
    if new_words:
        probs.append("기재 금지 의심 표현이 생김: " + ", ".join(f"「{w}」" for w in new_words[:5]))
    return " / ".join(probs)


# 종결 어미 다양성(결정적 검사). ENDING_RULES(프롬프트)와 같은 기준(core.aitell 상수 하나)을 로컬에서 센다.
# - 같은 어미(ending_key)가 이웃 문장에 연달아 나오면 실패(ENDING_MAX_RUN = 1)
# - 문장 3개 이상에서 한 어미가 ending_cap(n) = max(2, n×25%)번을 넘으면 실패
# - 문장 5개 이상이면 서로 다른 어미 4종 이상
from core.aitell import (  # noqa: E402  (기준값 재노출: 호출부·테스트 호환)
    ENDING_KINDS_MIN_SENTS,
    ENDING_MAX_RUN,
    ENDING_MAX_SHARE,
    ENDING_MIN_CAP,
    ENDING_MIN_KINDS,
    ENDING_SHARE_MIN_SENTS,
    ending_cap,
)


def _ending_keys(text: str) -> list[str]:
    return [e for e in (_ending(s) for s in _sentences(text or "")) if e]


def _longest_run(keys: list[str]) -> tuple[str, int]:
    best_key, best, cur = "", 0, 0
    for i, k in enumerate(keys):
        cur = cur + 1 if i and keys[i - 1] == k else 1
        if cur > best:
            best_key, best = k, cur
    return best_key, best


def ending_variety_metrics(text: str) -> dict:
    """{n, run_key, run, top, top_count, share, kinds} — 종결 어미 연속·몰림·가짓수 수치."""
    keys = _ending_keys(text)
    run_key, run = _longest_run(keys)
    top, top_count = Counter(keys).most_common(1)[0] if keys else ("", 0)
    return {
        "n": len(keys),
        "run_key": run_key,
        "run": run,
        "top": top,
        "top_count": top_count,
        "share": (top_count / len(keys)) if keys else 0.0,
        "kinds": len(set(keys)),
    }


def _variety_flags(m: dict) -> tuple[bool, bool, bool]:
    run_bad = m["run"] > ENDING_MAX_RUN
    share_bad = m["n"] >= ENDING_SHARE_MIN_SENTS and m["top_count"] > ending_cap(m["n"])
    kinds_bad = m["n"] >= ENDING_KINDS_MIN_SENTS and m["kinds"] < ENDING_MIN_KINDS
    return run_bad, share_bad, kinds_bad


def ending_variety_reason(text: str) -> str:
    """종결 어미가 단조로우면 쉬운 말 사유, 아니면 "" (API 불필요·결정적)."""
    m = ending_variety_metrics(text)
    run_bad, share_bad, kinds_bad = _variety_flags(m)
    probs = []
    if run_bad:
        probs.append(f"「~{m['run_key']}」으로 끝나는 문장이 {m['run']}개 연달아 나옴")
    if share_bad:
        probs.append(
            f"「~{m['top']}」 어미가 {m['n']}문장 중 {m['top_count']}문장"
            f"({round(m['share'] * 100)}%)에 몰림"
        )
    if kinds_bad:
        probs.append(f"{m['n']}문장의 끝말이 {m['kinds']}가지뿐임({ENDING_MIN_KINDS}가지 이상 권장)")
    return " / ".join(probs)


def ending_variety_improved(before: str, after: str) -> bool:
    """after가 before보다 어미 연속·몰림·가짓수가 나아졌는가(문제가 사라졌거나, 하나가 나아지고
    다른 것은 나빠지지 않음)."""
    if not ending_variety_reason(after):
        return True
    b, a = ending_variety_metrics(before), ending_variety_metrics(after)

    def gaps(m):  # (연속 초과, 몰림 초과, 가짓수 부족) — 문장을 합쳐 문장 수가 줄어도 공정하게 비교
        return (
            max(0, m["run"] - ENDING_MAX_RUN),
            max(0, m["top_count"] - ending_cap(m["n"])) if m["n"] >= ENDING_SHARE_MIN_SENTS else 0,
            max(0, ENDING_MIN_KINDS - m["kinds"]) if m["n"] >= ENDING_KINDS_MIN_SENTS else 0,
        )

    gb, ga = gaps(b), gaps(a)
    return all(x <= y for x, y in zip(ga, gb)) and sum(ga) < sum(gb)


def needs_polish(text: str, min_score: int = 30, source: str | None = None) -> bool:
    """자동 다듬기 대상: '같은 어미 반복'·역량형/요약형 맺음·짧은 문장 나열(list_style)이 있거나,
    AI 티 점수가 min_score 이상이거나, 입력 자료(source)에 없는 평가 부사·수식어가 있거나,
    종결 어미가 연달아 같거나 한 어미에 몰림(ending_variety_reason)."""
    if not (text or "").strip():
        return False
    rep = ai_tell_report(text)
    kinds = {f["kind"] for f in rep["findings"]}
    return (
        bool(kinds & {"repeated_ending", "summary_closing", "list_style", "repeated_link"})
        or rep["score"] >= min_score
        or bool(ungrounded_modifiers(text, source))
        or bool(ending_variety_reason(text))
    )


def change_summary(v: dict) -> str:
    """'문장 6→4개 · 같은 어미 5→2회 · AI 티 점수 46→22' 형식 요약(문장 수는 바뀐 때만)."""
    bs, as_ = v["before_stats"], v["after_stats"]
    parts = []
    if bs.get("sentences") and as_.get("sentences") and bs["sentences"] != as_["sentences"]:
        parts.append(f"문장 {bs['sentences']}→{as_['sentences']}개")
    if bs["top_count"]:
        after_cnt = as_["counts"].get(bs["top"], 0)
        parts.append(f"같은 어미 {bs['top_count']}→{after_cnt}회")
    parts.append(f"AI 티 점수 {v['before_score']}→{v['after_score']}")
    return " · ".join(parts)
