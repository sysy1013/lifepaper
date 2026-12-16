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


# ──────────────────────────────────────────────
# 늘리기 결과 내용 가드: 재서술(중복)·문단 나눔·과도한 확장·근거 없는 목적/효과 서술
# (모두 로컬·결정적. source는 비교에만 쓰고 전송하지 않는다.)
# ──────────────────────────────────────────────

# 문단: 빈 줄(줄바꿈 2개 이상)로 나뉜 덩어리. 세특·창체·행특 본문은 한 문단이어야 한다.
_PARA_SPLIT_RE = re.compile(r"\n\s*\n")


def paragraph_count(text: str) -> int:
    """빈 줄로 나뉜 문단 수(빈 글 = 0)."""
    return len([p for p in _PARA_SPLIT_RE.split(text or "") if p.strip()])


def join_paragraphs(text: str) -> str:
    """줄바꿈·빈 줄을 공백 하나로 합쳐 한 문단으로 만든다(문장 내용은 그대로)."""
    return re.sub(r"[ \t]*\n[\s]*", " ", (text or "").strip())


# 내용 낱말(어간) 비교용: 낱말 끝 조사를 떼고 앞 2음절을 어간으로 본다(형태소 분석기 없이 근사).
_STEM_PARTICLES = tuple(
    sorted(
        (
            "에서는", "에서도", "으로는", "으로도", "에게서", "에서", "으로", "에게", "까지", "부터",
            "처럼", "보다", "에는", "에도", "와의", "과의", "들이", "들을", "들의", "들은", "들과",
            "들에", "를", "을", "이", "가", "은", "는", "의", "에", "로", "와", "과", "도", "만", "들",
        ),
        key=len,
        reverse=True,
    )
)
# 어느 문장에나 흔히 붙는 말(비교에서 뺀다). 1음절은 내용어(표·책·글)만 남기고 기능어를 뺀다.
_STOP_STEMS = frozenset(
    "과정 작업 내용 부분 활동 바탕 통해 통한 위해 위한 대한 대해 관한 관해 다양 구체 핵심 모습 방법 "
    "이를 이러 이와 이후 이에 그리 또한 하여 하는 하고 하며 하기 하면 하였 했음 있는 있음 있게 없는 "
    "함께 다른 같은 각각 서로 자신 스스로 직접 어떻 어떤 무엇 매우 더욱 특히 수업 시간 중심 따라 "
    "여러 모든 가지 하나 단계 학생 나누 살펴 생각 대하 위하 통하 관하 되는 되어 되었 된다 한다 "
    "것 수 등 및 더 또 잘 각 한 그 이 저 때 중 후 뒤 앞 안 밖 점 데 바 뿐 위 간 번 함 임 됨 음 "
    "해 하 등 곳 때문".split()
)
_HANGUL_WORD_RE = re.compile(r"[가-힣]+")

# 재서술 판정 기준(보수적으로 '확실한 중복'만 잡는다 — 근거는 아래 주석)
RESTATE_MIN_SHARED = 3  # 두 문장이 공유하는 내용 어간이 3개 이상
RESTATE_PAIR_RATIO = 0.6  # 짧은 쪽 문장 어간의 60% 이상이 겹치면 '같은 말 다시 쓰기'
RESTATE_FACT_RATIO = 0.6  # 원문·입력 한 문장(사실)의 어간 60% 이상을 떨어진 두 문장이 각각 다시 담으면 중복
# 근거: 사실을 '단계별로 나누어' 풀어 쓴 이웃 문장은 어간이 1~2개 겹치고(대상 낱말 하나 정도),
# 실측(생활과 윤리 라이브 결과)에서 앞 문장을 다시 풀어 쓴 문장은 같은 사실의 핵심 어간
# (표·근거·정리·비교 등) 3~4개를 다시 담았다. 3개·60%면 이웃 문장 나눠 쓰기는 통과하고 재서술은 걸린다.


def _stem(word: str) -> str:
    for p in _STEM_PARTICLES:
        if len(word) > len(p) and word.endswith(p):
            word = word[: -len(p)]
            break
    return word[:2]


def content_stems(sentence: str) -> set[str]:
    """문장의 내용 어간 집합(조사 제거·앞 2음절, 흔한 말 제외)."""
    out = set()
    for w in _HANGUL_WORD_RE.findall(sentence or ""):
        s = _stem(w)
        if s and s not in _STOP_STEMS:
            out.add(s)
    return out


def _norm_sent(s: str) -> str:
    return re.sub(r"[\s.,!?]", "", s or "")


def restated_sentences(after: str, before: str = "", source: str | None = None) -> list[int]:
    """after에서 앞 내용을 다른 말로 다시 쓴(재서술·중복) 문장 번호(0부터) 목록.

    원문(before)에 그대로 있던 문장은 문제 삼지 않는다(늘리기가 새로 만든 문장만 본다).
    - 쌍 비교: 앞 문장과 내용 어간 RESTATE_MIN_SHARED개 이상, 짧은 쪽의 RESTATE_PAIR_RATIO 이상 겹침
    - 사실 비교: 원문·입력의 한 사실 문장을 서로 떨어진(사이에 문장이 있는) 두 문장이 각각
      RESTATE_FACT_RATIO 이상 다시 담음 — 같은 사실을 뒤에서 한 번 더 풀어 쓴 꼴
    """
    sents = _sentences(after or "")
    old = {_norm_sent(s) for s in _sentences(before or "")}
    stems = [content_stems(s) for s in sents]
    facts = [
        f for f in (content_stems(s) for s in _sentences((before or "") + "\n" + (source or "")))
        if len(f) >= RESTATE_MIN_SHARED
    ]
    out: list[int] = []
    for j in range(1, len(sents)):
        if _norm_sent(sents[j]) in old or len(stems[j]) < RESTATE_MIN_SHARED:
            continue
        hit = False
        for i in range(j):
            shared = stems[i] & stems[j]
            small = min(len(stems[i]), len(stems[j]))
            if (
                small >= RESTATE_MIN_SHARED
                and len(shared) >= RESTATE_MIN_SHARED
                and len(shared) / small >= RESTATE_PAIR_RATIO
            ):
                hit = True
                break
            if j - i >= 2:
                for f in facts:
                    need = max(RESTATE_MIN_SHARED, math.ceil(len(f) * RESTATE_FACT_RATIO))
                    if len(f & stems[i]) >= need and len(f & stems[j]) >= need:
                        hit = True
                        break
                if hit:
                    break
        if hit:
            out.append(j)
    return out


# 과도한 확장: 늘린 결과(공백 제외)가 입력 자료(공백 제외)의 이 배수를 넘으면 지어낸 내용으로 본다.
# 근거: 입력의 사실을 생기부 문장으로 옮길 때 붙는 조사·연결 어미·대상/방법 풀이는 대략 1.3~1.7배다.
# 2배를 넘으면 입력에 없는 목적·효과·재서술로 채운 것이다(라이브 사례: 입력 149자 → 478자(약 3.2배),
# 늘어난 몫 대부분이 '미처 다루지 못한 예시', '전달력을 높이도록', '부족한 점을 채우고자' 같은 덧붙임).
# 늘리기 전 원문이 이미 이보다 길면 원문 길이까지는 허용한다(줄이기·같은 길이는 막지 않음).
# 보충 질문 답은 호출부가 source에 더해 넘기므로 그만큼 상한이 늘어난다.
EXPAND_SOURCE_MAX_RATIO = 2.0
OVER_EXPAND_REASON = "입력 분량에 비해 너무 늘어남"


def _nospace_len(text: str) -> int:
    return len(re.sub(r"\s", "", text or ""))


def expand_cap_nospace(before: str, source: str | None) -> int | None:
    """늘리기 결과가 넘지 말아야 할 공백 제외 글자 수. 입력 자료가 없으면 None(판단 안 함)."""
    src = _nospace_len(source)
    if not src:
        return None
    return max(_nospace_len(before), int(src * EXPAND_SOURCE_MAX_RATIO))


def over_expansion_reason(before: str, after: str, source: str | None) -> str:
    cap = expand_cap_nospace(before, source)
    n = _nospace_len(after)
    if cap is None or n <= cap:
        return ""
    return (
        f"{OVER_EXPAND_REASON}(입력 {_nospace_len(source)}자 → 결과 {n}자, "
        f"공백 빼고 {cap}자까지)"
    )


# 입력에 근거 없는 목적·효과·의도·평가 서술. (정규식, 근거로 볼 어간들)
# 어간 하나라도 원문·입력(공백 제거)에 있으면 근거 있음. 어간이 비면 매치 낱말 자체를 본다.
# '~하도록'·'~고자'·'~기 위해'는 앞 동사 어간(앞 2음절)이 원문·입력에 있으면(이미 한 활동을 잇는
# 목적) 허용하고, 없으면 새로 만든 목적절로 본다.
_PURPOSE_RES = (
    re.compile(r"([가-힣]+?)(?:하|되|이|히|리|우|기)?도록"),
    re.compile(r"([가-힣]+?)(?:하|되)?고자(?!료)"),
    re.compile(r"([가-힣]+?)(?:하)?기\s?위(?:해|하여|한)"),
)
UNGROUNDED_CLAIM_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"미처", "미처"),
    (r"구체적인\s?(?:예시|사례|방안|근거|예)", "구체적"),
    (r"부족한\s?(?:점|부분)", "부족"),
    (r"(?:전달력|이해도|완성도|설득력|논리성|사고력|탐구력|표현력)", ""),
    # 효과 동사('~을 높이고'): 같은 동사 어간(앞 2음절)이 원문·입력에 있으면 근거 있음('@2')
    (r"(?:높이|넓히|키우|기르|채우|향상시키|증진시키|강화하|심화하)(?:고|며|어|여|는|기|려|었|였)", "@2"),
    (r"(?:높임|넓힘|키움|채움|향상함|증진함|강화함|심화함)", "@2"),
    (r"애(?:쓰|썼|씀|써)", "애쓰|애썼|애씀|애써"),
    (r"노력(?:함|했|하[며고였는])", "노력"),
    (r"(?:하|되|보|읽|묻|찾|쓰|듣|나누|살피)곤\s?(?:함|했|하였)", "곤"),
    (r"지속적(?:으로|인)", "지속"),
    (r"꾸준(?:히|하게)", "꾸준"),
)
_CLAIM_PATTERN_RES = tuple((re.compile(p), stems) for p, stems in UNGROUNDED_CLAIM_PATTERNS)


def ungrounded_claims(after: str, ref: str | None) -> list[str]:
    """after에 있지만 원문·입력(ref)에는 근거가 없는 목적·효과·의도·평가 서술(나온 순서·중복 없음).

    ref가 비면 판단할 근거가 없으므로 빈 목록.
    """
    src = re.sub(r"\s", "", ref or "")
    if not src or not (after or "").strip():
        return []
    hits: list[tuple[int, str]] = []
    for rx in _PURPOSE_RES:
        for m in rx.finditer(after):
            word = m.group()
            stem = re.sub(r"\s", "", m.group(1))[:2]
            if re.sub(r"\s", "", word) in src or (len(stem) == 2 and stem in src):
                continue
            hits.append((m.start(), word))
    for rx, stems in _CLAIM_PATTERN_RES:
        for m in rx.finditer(after):
            word = m.group()
            flat = re.sub(r"\s", "", word)
            if stems == "@2":
                keys: tuple[str, ...] = (flat[:2],)
            elif stems:
                keys = tuple(s for s in stems.split("|") if s)
            else:
                keys = (flat,)
            if any(k in src for k in keys):
                continue
            hits.append((m.start(), word))
    out: list[str] = []
    for _pos, w in sorted(hits):
        if w not in out:
            out.append(w)
    return out


def length_guard_reason(
    before: str, after: str, source: str | None = None, custom_words=None
) -> str:
    """분량 조절(특히 늘리기) 결과가 원문·입력 자료 밖 내용을 지어냈는지 로컬로 본다.

    다음 중 하나라도 있으면 사유 문자열, 없으면 "":
      - 원문·입력에 없던 평가 부사·정도 수식어(ungrounded_modifiers)
      - 원문·입력에 없던 숫자, 성과·외부 인정 표현(fact_token_problems — 빠진 토큰은 줄이기라 허용)
      - 원문에 없던 기재 금지 의심 표현
      - 원문·입력에 근거 없는 목적·효과·의도·평가 서술(ungrounded_claims)
      - 앞 내용을 다른 말로 다시 쓴 문장(restated_sentences)
      - 원문에 없던 문단 나눔(빈 줄)
      - 입력 분량 대비 과도한 확장(over_expansion_reason, 입력 자료가 있을 때만)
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
    claims = ungrounded_claims(after, ref)
    if claims:
        probs.append(
            "입력에 없던 목적·효과·평가 서술: " + ", ".join(f"「{w}」" for w in claims[:5])
        )
    restated = restated_sentences(after, before, source)
    if restated:
        probs.append(
            "앞 내용을 다른 말로 다시 쓴 문장(중복): "
            + "·".join(str(i + 1) for i in restated[:5])
            + "번째 문장"
        )
    if paragraph_count(after) > max(paragraph_count(before), 1):
        probs.append("문단이 나뉨(한 문단으로 써야 함)")
    over = over_expansion_reason(before, after, source)
    if over:
        probs.append(over)
    return " / ".join(probs)


def repair_expansion(before: str, after: str, source: str | None = None) -> str:
    """가드에 걸린 늘리기 결과를 로컬로 고친다(지어낸 내용을 새로 만들지 않는 방향으로만).

    - 문단 나눔을 한 문단으로 합침
    - 앞 내용을 다시 쓴 문장(restated_sentences)을 뺌 — 같은 사실이 앞에 이미 있으므로 사실 손실 없음
    고친 결과는 호출부가 가드를 다시 통과시켜야 쓴다.
    """
    out = join_paragraphs(after) if paragraph_count(after) > max(paragraph_count(before), 1) else (after or "").strip()
    drop = set(restated_sentences(out, before, source))
    if drop:
        sents = _sentences(out)
        out = " ".join(
            s if s.endswith((".", "!", "?")) else s + "."
            for k, s in enumerate(sents)
            if k not in drop
        )
    return out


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


# '콕 집어' 어미 보정: 바꿀 문장 번호와 권할 끝말(다듬기 요청문에 그대로 싣는다).
# 권할 끝말 후보(ending_key 기준 — '했음'·'였음'·'물음'은 모두 '음'으로 센다).
_SUGGEST_ENDINGS: tuple[tuple[str, str], ...] = (
    ("음", "~음(했음·였음·물음)"),
    ("임", "~임"),
    ("됨", "~됨"),
    ("", "입력 동사의 명사형(만듦·나눔·고침·씀)"),
)


def ending_fix_plan(text: str) -> dict:
    """문장별 현재 끝말과, 기준(이웃 같은 끝말 금지·한 끝말 ending_cap(n) 이하·5문장 이상 4종 이상)을
    맞추려면 끝말을 바꿔야 할 문장 번호(1부터)를 결정적으로 고른다.

    반환: {sentences, keys[끝말 키 목록], fix[바꿀 문장 번호], suggest[권할 끝말 설명], cap}
    """
    sents = _sentences(text or "")
    keys = [_ending(s) for s in sents]
    idx = [i for i, k in enumerate(keys) if k]
    n = len(idx)
    cap = ending_cap(n) if n >= ENDING_SHARE_MIN_SENTS else n
    marked: set[int] = set()
    # 1) 이웃 같은 끝말: 연속 구간에서 두 번째·네 번째…를 바꾼다
    for a, b in zip(idx, idx[1:]):
        if keys[a] == keys[b] and a not in marked:
            marked.add(b)
    # 2) 몰림: 바꾸지 않을 문장 중 한 끝말이 cap을 넘으면 뒤에서부터 더 바꾼다
    for k in set(keys[i] for i in idx):
        keep = [i for i in idx if keys[i] == k and i not in marked]
        while len(keep) > cap:
            marked.add(keep.pop())
    # 3) 가짓수: 바꿀 문장마다 새 끝말이 하나씩 생긴다고 보고, 그래도 모자라면 가장 흔한 끝말에서 더 바꾼다
    if n >= ENDING_KINDS_MIN_SENTS:
        while True:
            keep = [i for i in idx if i not in marked]
            kinds = len({keys[i] for i in keep}) + min(len(marked), len(_SUGGEST_ENDINGS))
            if kinds >= ENDING_MIN_KINDS or not keep:
                break
            top = Counter(keys[i] for i in keep).most_common(1)[0][0]
            marked.add([i for i in keep if keys[i] == top][-1])
    counts = Counter(keys[i] for i in idx if i not in marked)
    leaving = {keys[i] for i in marked}  # 바꿀 문장의 지금 끝말은 권하지 않는다
    suggest = [
        label
        for k, label in _SUGGEST_ENDINGS
        if not k or (counts.get(k, 0) < cap and k not in leaving)
    ]
    return {
        "sentences": len(sents),
        "keys": keys,
        "fix": sorted(i + 1 for i in marked),
        "suggest": suggest,
        "cap": cap,
    }


def ending_fix_instruction(text: str) -> str:
    """다듬기 요청문에 넣을 '문장 번호별 끝말 바꾸기' 지시. 고칠 곳이 없으면 ""."""
    plan = ending_fix_plan(text)
    if not plan["fix"]:
        return ""
    cur = ", ".join(
        f"{i + 1}번 ~{k}" if k else f"{i + 1}번 (끝말 없음)" for i, k in enumerate(plan["keys"])
    )
    nums = "·".join(str(i) for i in plan["fix"])
    return (
        f"문장별 현재 끝말: {cur}\n"
        f"→ {nums}번째 문장의 끝말을 " + "·".join(f"「{s}」" for s in plan["suggest"])
        + " 중 내용에 맞는 것으로 바꿀 것.\n"
        f"바꾼 뒤에도 이웃 문장 끝말이 겹치지 않게, 한 끝말은 {plan['cap']}번 이하로 둔다. "
        "문장을 합치면 합친 문장의 끝말도 이웃과 겹치지 않게 한다. 동사·사실·숫자는 그대로 둔다."
    )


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
