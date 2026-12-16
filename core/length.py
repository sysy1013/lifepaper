# -*- coding: utf-8 -*-
"""분량(글자 수·NEIS 바이트) 맞추기 — AI 조절 결과를 실제로 재고, 넘치면 로컬로 다듬는다.

AI(Gemini)는 바이트를 직접 세지 못하고 글자 수도 정확히 지키지 못한다. 그래서
1) 매 결과의 실제 글자 수/바이트를 재고, 2) 결과에서 다시 구한 글자당 바이트 비율과
모델의 과대·과소 경향(요청 글자 수 대비 실제 글자 수)을 반영해 목표를 고쳐 재시도하며,
3) 끝까지 상한을 넘으면 문장 경계에서 뒷문장을 덜어내는 결정적(로컬) 다듬기로 상한을 지킨다.
늘리기는 절대 내용을 지어내 채우지 않는다(못 채우면 그대로 두고 알린다).
"""

from __future__ import annotations

import re
import unicodedata
from typing import Callable

from core.endings import OVER_EXPAND_REASON, expand_cap_nospace
from core.rules import neis_bytes

# 입력이 얇아 더 늘리면 없는 내용이 섞일 때의 안내(교사용 쉬운 말).
THIN_INPUT_NOTE = "입력 내용이 적어 더 늘리면 없는 내용이 섞여요. 아래 질문에 답하면 그 내용으로 늘려요"


def expand_cap(text: str, source: str | None, unit: str) -> int | None:
    """늘리기 상한(unit 기준): 입력 자료 분량 × core.endings.EXPAND_SOURCE_MAX_RATIO(공백 제외)를
    지금 본문의 공백·바이트 비율로 환산한다. 입력 자료가 없으면 None(상한 없음).
    가드(length_guard_reason의 과도한 확장 검사)와 같은 기준이라, 이 값을 넘게 요청하면 탈락한다.
    """
    cap = expand_cap_nospace(text, source)
    if cap is None:
        return None
    body = re.sub(r"\s", "", text or "")
    per = measure(text, unit) / max(len(body), 1)  # 공백 제외 1글자당 unit
    return int(cap * per)

UNIT_CHARS = "chars"
UNIT_BYTES = "bytes"

# 목표 아래쪽 허용 폭(목표의 8%) — 상한(목표)은 넘으면 안 된다.
DEFAULT_TOLERANCE = 0.08
# 바이트·상한 기준으로 AI에 요청할 때 살짝 덜 요청해 넘칠 가능성을 줄인다.
SAFETY_MARGIN = 0.97

# 문장 끝: 마침표·물음표·느낌표 뒤가 공백/줄바꿈/끝일 때 (3.5 같은 소수점은 제외)
_SENT_END = re.compile(r"[.!?。…]+(?=\s|$)")
# 이미 문장 끝 부호로 끝났으면 마침표를 덧붙이지 않는다('탐구함….' 이중 부호 방지)
_ENDS_WITH_PUNCT = (".", "!", "?", "。", "…")


def _close_sentence(s: str) -> str:
    s = s.rstrip().rstrip(",").rstrip()
    return s if s.endswith(_ENDS_WITH_PUNCT) else s + "."
# 절 경계: 쉼표 뒤 공백
_CLAUSE_END = re.compile(r",(?=\s)")


def measure(text: str, unit: str) -> int:
    """unit 기준 분량. chars=공백 포함 글자 수, bytes=NEIS 바이트(한글 3B).

    조합형(NFD) 한글이 자모 수만큼 과대 계산되지 않도록 완성형(NFC)으로 맞춰 잰다.
    """
    text = unicodedata.normalize("NFC", text or "")
    return neis_bytes(text) if unit == UNIT_BYTES else len(text)


def unit_label(unit: str) -> str:
    return "B" if unit == UNIT_BYTES else "자"


def trim_to_limit(text: str, limit: int, unit: str) -> tuple[str, str]:
    """상한 limit 이하가 되도록 뒤쪽부터 문장 단위로 덜어낸다. (결과, 방법 설명)을 돌려준다.

    1) 문장 경계(마침표 뒤)에서 들어가는 가장 긴 앞부분을 쓴다.
    2) 첫 문장조차 넘치면 그 문장의 쉼표 절 경계에서 자르고 마침표로 닫는다.
    3) 그래도 넘치면 낱말 경계(공백)에서 자르고 마침표로 닫는다. 낱말 중간은 자르지 않는다.
    """
    text = text.rstrip()
    if measure(text, unit) <= limit:
        return text, ""
    best = ""
    for m in _SENT_END.finditer(text):
        cand = text[: m.end()].rstrip()
        if measure(cand, unit) <= limit:
            best = cand
        else:
            break
    if best:
        return best, "뒷문장 덜어냄"

    # 첫 문장도 넘침 → 절 경계
    for m in reversed(list(_CLAUSE_END.finditer(text))):
        cand = _close_sentence(text[: m.start()])
        if measure(cand, unit) <= limit:
            return cand, "문장 일부(쉼표 뒤) 덜어냄 — 끝맺음 확인 필요"
    # 낱말 경계
    words = [m.start() for m in re.finditer(r"\s", text)]
    for pos in reversed(words):
        cand = _close_sentence(text[:pos])
        if measure(cand, unit) <= limit:
            return cand, "낱말 경계에서 잘라냄 — 끝맺음 확인 필요"
    return "", "상한이 너무 작아 다듬을 수 없음"


def _result(text, ok, unit, tries, note, trimmed=False) -> dict:
    return {
        "text": text,
        "ok": ok,
        "final_len": len(text),
        "final_bytes": neis_bytes(text),
        "final": measure(text, unit),
        "unit": unit,
        "tries": tries,
        "note": note,
        "trimmed": trimmed,
        "rejected": [],
        "short": False,
    }


ACTION_EXPAND = "expand"
ACTION_SHRINK = "shrink"
ACTION_OK = "ok"


def length_action(current: int, target: int, tolerance: float = DEFAULT_TOLERANCE) -> str:
    """분량 조절 버튼 종류. 목표의 (1-tolerance) 미만=늘리기, 목표 초과=줄이기, 그 사이=ok."""
    target = int(target or 0)
    if target <= 0:
        return ACTION_OK
    if current > target:
        return ACTION_SHRINK
    if current < int(target * (1 - tolerance)):
        return ACTION_EXPAND
    return ACTION_OK


def length_header(current: int, target: int, unit: str) -> str:
    """'📏 분량 — 현재 380자 / 목표 500자 (76%)' 한 줄."""
    u = unit_label(unit)
    pct = round(current * 100 / target) if target else 0
    return f"📏 분량 — 현재 {current:,}{u} / 목표 {int(target):,}{u} ({pct}%)"


def expand_gain_small(before: int, final: int, unit: str) -> bool:
    """늘리기 전(before)→후(final) 차이가 없거나 미미한가(원문의 5% 미만, 최소 5자·15B)."""
    floor = 15 if unit == UNIT_BYTES else 5
    return int(final) - int(before) < max(-(-int(before) * 5 // 100), floor)


def short_input_tip(
    final: int, unit: str, before: int | None = None, *, ask_below: bool = False
) -> str:
    """늘리기가 목표에 못 미쳤을 때 교사에게 보여 줄 안내(쉬운 말, 용어 없음).

    before(늘리기 전 분량)가 있고 거의 늘지 않았으면 '더 늘릴 수 없었어요'로 정확히 알린다.
    ask_below=True면 바로 아래 질문 칸(보충 입력)을 가리킨다.
    """
    u = unit_label(unit)
    if before is not None and expand_gain_small(before, final, unit):
        head = f"입력 자료가 적어 더 늘릴 수 없었어요(지금 {final:,}{u})."
    else:
        head = f"입력 자료가 적어 {final:,}{u}까지 늘렸어요."
    if ask_below:
        return head + " 아래 질문에 짧게 답해 주시면 그 내용을 넣어 다시 만들어요(빈칸은 비워 두셔도 돼요)."
    return head + (
        " 이런 내용을 적으면 더 길어져요: 탐구 과정·결과 / 만든 결과물 / 선생님이 본 장면 / "
        "이후 활동 — 입력칸에 더 적은 뒤 다시 만들어 주세요."
    )


# 늘리기 결과에 원문·입력에 없던 평가 부사·정도 수식어(core.aitell.GROUNDED_MODIFIERS)만 섞였으면
# 그 낱말만 지워 후보를 살린다(결과 전체를 버리면 한 글자도 못 늘어난다). 지운 뒤에도 가드를
# 다시 통과해야 쓴다. '처음에는 ~점차' 같은 변화 서사는 문장 구조라 지우지 않고 탈락시킨다.
_STRIPPABLE_MOD = re.compile(
    r"(?:구체적으로|명확(?:히|하게)|바르게|정확(?:히|하게)|꼼꼼(?:히|하게)|끝까지|스스로|다각도로|"
    r"면밀(?:히|하게)|철저(?:히|하게)|미세한|세밀(?:한|하게|히)|정밀(?:한|하게|히)|"
    r"정량적(?:으로|인)?|심층적(?:으로|인)?)"
)


def strip_ungrounded_modifiers(text: str, ref: str | None) -> str:
    """text에서 ref(원문+입력 자료)에 근거 없는 평가 부사·수식어 낱말만 지운다.

    지울 수 없는 것(변화 서사 표지, 낱말 중간·조사가 붙은 꼴)이 있으면 text를 그대로 돌려준다.
    """
    from core.aitell import ungrounded_modifiers

    words = ungrounded_modifiers(text or "", ref)
    if not words or any(not _STRIPPABLE_MOD.fullmatch(w) for w in words):
        return text
    out = text
    for w in sorted(words, key=len, reverse=True):
        rx = re.compile(r"(?<![가-힣])" + re.escape(w) + r"(?:\s+|(?=[,.]))")
        out = rx.sub("", out)
    out = re.sub(r"[ \t]{2,}", " ", out).strip()
    if ungrounded_modifiers(out, ref):
        return text
    return out


# 자동 늘리기: 입력 자료가 초안보다 짧거나 목표의 절반도 안 되면 늘릴 근거가 부족하다고 본다.
AUTO_EXPAND_SOURCE_RATIO = 0.5


def source_rich_enough(text: str, source: str | None, target: int, unit: str) -> bool:
    """입력 자료(source)가 초안을 더 늘릴 만큼 있어 보이는지(공백 제외 분량으로 비교).

    - 입력이 초안보다 길어야 하고(초안이 입력을 거의 다 옮겼으면 늘릴 거리가 없음)
    - 목표의 AUTO_EXPAND_SOURCE_RATIO 이상이어야 한다.
    """
    src = re.sub(r"\s", "", source or "")
    if not src:
        return False
    body = re.sub(r"\s", "", text or "")
    s = measure(src, unit)
    return s > measure(body, unit) and s >= int(target) * AUTO_EXPAND_SOURCE_RATIO


def auto_expand(
    text: str,
    target: int,
    unit: str,
    adjust_fn: Callable[[str, int], str],
    *,
    source: str | None,
    reject_fn: Callable[[str], str] | None = None,
    enabled: bool = True,
    max_tries: int = 3,
    tolerance: float = DEFAULT_TOLERANCE,
    repair_fn: Callable[[str], str] | None = None,
) -> dict:
    """생성 직후 자동 분량 보정(늘리기만). 실패·가드 탈락·조건 불충족이면 원문을 그대로 둔다.

    반환: {text, applied, reason, final, tries}
      reason: off / empty / not_short / thin_source / rejected / no_gain / error / ""(적용)
    호출은 adjust_to_target과 같은 상한(max_tries)을 쓴다 — 목표 범위에 들면 1회로 끝난다.
    """
    base = {"text": text, "applied": False, "final": measure(text, unit), "tries": 0}
    if not enabled:
        return {**base, "reason": "off"}
    if not (text or "").strip() or int(target or 0) <= 0:
        return {**base, "reason": "empty"}
    if length_action(measure(text, unit), target, tolerance) != ACTION_EXPAND:
        return {**base, "reason": "not_short"}
    if not source_rich_enough(text, source, target, unit):
        return {**base, "reason": "thin_source"}
    try:
        res = adjust_to_target(
            text, target, unit, adjust_fn,
            max_tries=max_tries, tolerance=tolerance, reject_fn=reject_fn,
            repair_fn=repair_fn,
        )
    except Exception:
        return {**base, "reason": "error"}
    out = (res.get("text") or "").strip()
    if res.get("rejected") and out == text.strip():
        return {**base, "tries": res["tries"], "reason": "rejected"}
    if not out or measure(out, unit) <= measure(text, unit) or measure(out, unit) > int(target):
        return {**base, "tries": res["tries"], "reason": "no_gain"}
    return {
        "text": out, "applied": True, "final": measure(out, unit),
        "tries": res["tries"], "reason": "",
    }


# '✨ 풍부하게 늘리기' 결과 아래에 보이는 확인 안내(쉬운 말).
EXPAND_REVIEW_TIP = "풀어 쓴 문장이 실제 활동과 맞는지 확인해 주세요"


def auto_expand_note(final: int, unit: str) -> str:
    """자동 보정이 일어났을 때 결과 위 한 줄."""
    return f"입력 내용 안에서 분량을 {final:,}{unit_label(unit)}로 보강했어요"


def adjust_to_target(
    text: str,
    target: int,
    unit: str,
    adjust_fn: Callable[[str, int], str],
    max_tries: int = 3,
    tolerance: float = DEFAULT_TOLERANCE,
    reject_fn: Callable[[str], str] | None = None,
    repair_fn: Callable[[str], str] | None = None,
) -> dict:
    """text를 unit 기준 target(상한)에 맞춘다.

    repair_fn(결과) -> 고친 결과: reject_fn에 걸린 결과를 한 번 고쳐(예: 근거 없는 수식어
    낱말만 지움) 다시 reject_fn을 통과하면 그 결과를 후보로 쓴다(호출 횟수는 그대로).

    adjust_fn(원문, 요청 글자 수) -> 조절된 본문. 마스킹·복원은 adjust_fn 안에서 처리해
    여기서는 항상 실제(복원된) 본문으로 분량을 잰다. 첫 호출이 실패하면 예외를 그대로 올리고,
    이후 재시도가 실패하면 그때까지의 최선 결과를 쓴다.

    reject_fn(결과) -> 탈락 사유(빈 문자열이면 통과). 입력에 없던 수식어·숫자·성과처럼
    지어낸 흔적이 있는 AI 결과를 후보에서 뺀다(로컬 판정, 호출 횟수는 그대로).

    반환: {text, ok, final_len, final_bytes, final, unit, tries, note, trimmed, rejected, short}
    ok = 목표×(1-tolerance) ≤ 결과 ≤ 목표. short = 늘리기였는데 하한에 못 미침.
    """
    target = int(target)
    if target <= 0:
        raise ValueError("목표 분량은 1 이상이어야 합니다.")
    lower = int(target * (1 - tolerance))
    if not (text or "").strip():
        # 빈 원문은 AI를 부르지 않는다(지어낸 내용으로 채우는 것을 막음).
        return _result(text or "", False, unit, 0, "원문이 비어 있어 분량을 조절하지 않았습니다.")

    def in_band(t: str) -> bool:
        return lower <= measure(t, unit) <= target

    if in_band(text):
        return _result(text, True, unit, 0, "이미 목표 범위입니다.")
    expanding = measure(text, unit) < lower
    rejected: list[str] = []

    # 첫 요청 글자 수: 현재 본문의 글자당 단위 비율로 환산
    cur = text
    ratio = len(cur) / max(measure(cur, unit), 1)  # 글자 / 단위
    margin = SAFETY_MARGIN if unit == UNIT_BYTES else 1.0
    ask = max(int(round(target * ratio * margin)), 20)

    candidates: list[str] = []
    tries = 0
    # adjust_fn이 avoid(직전 결과가 가드에 걸린 사유)를 받으면 다음 요청에 실어 같은 실수를 피하게 한다
    # (호출 횟수는 그대로 max_tries). 가짜 함수 등 받지 않는 함수는 예전처럼 (본문, 글자 수)만 받는다.
    takes_avoid = bool(getattr(adjust_fn, "accepts_avoid", False))
    for _ in range(max(max_tries, 1)):
        try:
            if takes_avoid and rejected:
                res = (adjust_fn(text, ask, avoid=rejected[-1]) or "").strip()
            else:
                res = (adjust_fn(text, ask) or "").strip()
        except Exception:
            if not candidates:
                raise
            break
        tries += 1
        if not res:
            continue
        why = reject_fn(res) if reject_fn else ""
        if why and repair_fn:
            fixed = (repair_fn(res) or "").strip()
            if fixed and fixed != res and not reject_fn(fixed):
                res, why = fixed, ""
        if why:
            rejected.append(why)
        else:
            candidates.append(res)
            if in_band(res):
                return {**_result(res, True, unit, tries, ""), "rejected": rejected}
        # 실제 결과에서 비율·모델 경향을 다시 구해 요청 글자 수를 고친다.
        ratio = len(res) / max(measure(res, unit), 1)
        bias = len(res) / max(ask, 1)  # 요청 대비 실제 글자 수
        needed_chars = target * ratio * margin
        new_ask = max(int(round(needed_chars / max(bias, 0.2))), 20)
        if new_ask == ask:
            new_ask = ask - 1 if measure(res, unit) > target else ask + 1
        ask = new_ask

    if not candidates and rejected:
        # 모든 결과가 가드에서 탈락: 넘치는 원문은 로컬로 덜어내고, 아니면 원문 유지.
        guard_note = "입력에 없던 표현이 섞여 AI 결과를 쓰지 않았습니다"
        if measure(text, unit) > target:
            t, how = trim_to_limit(text, target, unit)
            if t:
                res = _result(
                    t, in_band(t), unit, tries, f"{guard_note} — 원문에서 {how}", True
                )
                return {**res, "rejected": rejected}
        if expanding and any(OVER_EXPAND_REASON in r for r in rejected):
            # 입력이 얇아 더 늘리면 없는 내용이 섞이는 경우: 보충 질문으로 이끈다(쉬운 말).
            res = _result(text, False, unit, tries, THIN_INPUT_NOTE)
        else:
            res = _result(text, False, unit, tries, f"{guard_note} — 원문을 유지했습니다.")
        return {**res, "rejected": rejected, "short": expanding}
    if not candidates:
        return _result(text, False, unit, tries, "AI가 빈 결과를 돌려주어 원문을 유지했습니다.")

    # 상한 이하 후보(넘친 후보는 로컬 다듬기) 중 가장 긴 것을 고른다.
    feasible: list[tuple[int, int, str, str]] = []  # (분량, 다듬음여부(0우선), 본문, 설명)
    for c in candidates:
        if measure(c, unit) <= target:
            feasible.append((measure(c, unit), 1, c, ""))
        else:
            t, how = trim_to_limit(c, target, unit)
            if t:
                feasible.append((measure(t, unit), 0, t, how))
    if not feasible:
        best = min(candidates, key=lambda c: measure(c, unit))
        return _result(
            best, False, unit, tries, "목표에 맞추지 못했습니다 — 직접 줄여 주세요."
        )
    if expanding:
        # 늘리기인데 원문보다 짧아진 후보는 고르지 않는다(원문이 더 나음).
        cur = measure(text, unit)
        feasible.append((cur, 1, text, ""))
    size, untrimmed, best, how = max(feasible, key=lambda x: (x[0], x[1]))
    trimmed = not untrimmed
    ok = size >= lower
    notes = []
    if trimmed:
        notes.append(f"AI 결과가 상한을 넘어 로컬에서 {how}")
    if rejected:
        notes.append(f"입력에 없던 표현이 섞인 결과 {len(rejected)}개는 쓰지 않았습니다")
    if not ok:
        notes.append(
            "목표보다 짧습니다 — 사실을 지어내지 않고 늘릴 수 있는 한계일 수 있어 그대로 두었습니다."
            if measure(text, unit) < target
            else "목표보다 많이 짧아졌습니다 — 결과를 확인해 주세요."
        )
    res = _result(best, ok, unit, tries, " / ".join(notes), trimmed)
    return {**res, "rejected": rejected, "short": expanding and not ok}


def summary_line(target: int, res: dict) -> str:
    """'목표 1500B → 결과 1488B ✓' 형식 요약."""
    u = unit_label(res["unit"])
    mark = "✓" if res["ok"] else "⚠️"
    line = f"목표 {int(target):,}{u} → 결과 {res['final']:,}{u} {mark}"
    if res.get("note"):
        line += f" ({res['note']})"
    return line
