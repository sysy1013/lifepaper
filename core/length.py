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

from core.rules import neis_bytes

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
    }


def adjust_to_target(
    text: str,
    target: int,
    unit: str,
    adjust_fn: Callable[[str, int], str],
    max_tries: int = 3,
    tolerance: float = DEFAULT_TOLERANCE,
) -> dict:
    """text를 unit 기준 target(상한)에 맞춘다.

    adjust_fn(원문, 요청 글자 수) -> 조절된 본문. 마스킹·복원은 adjust_fn 안에서 처리해
    여기서는 항상 실제(복원된) 본문으로 분량을 잰다. 첫 호출이 실패하면 예외를 그대로 올리고,
    이후 재시도가 실패하면 그때까지의 최선 결과를 쓴다.

    반환: {text, ok, final_len, final_bytes, final, unit, tries, note, trimmed}
    ok = 목표×(1-tolerance) ≤ 결과 ≤ 목표.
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

    # 첫 요청 글자 수: 현재 본문의 글자당 단위 비율로 환산
    cur = text
    ratio = len(cur) / max(measure(cur, unit), 1)  # 글자 / 단위
    margin = SAFETY_MARGIN if unit == UNIT_BYTES else 1.0
    ask = max(int(round(target * ratio * margin)), 20)

    candidates: list[str] = []
    tries = 0
    for _ in range(max(max_tries, 1)):
        try:
            res = (adjust_fn(text, ask) or "").strip()
        except Exception:
            if not candidates:
                raise
            break
        tries += 1
        if not res:
            continue
        candidates.append(res)
        if in_band(res):
            return _result(res, True, unit, tries, "")
        # 실제 결과에서 비율·모델 경향을 다시 구해 요청 글자 수를 고친다.
        ratio = len(res) / max(measure(res, unit), 1)
        bias = len(res) / max(ask, 1)  # 요청 대비 실제 글자 수
        needed_chars = target * ratio * margin
        new_ask = max(int(round(needed_chars / max(bias, 0.2))), 20)
        if new_ask == ask:
            new_ask = ask - 1 if measure(res, unit) > target else ask + 1
        ask = new_ask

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
    size, untrimmed, best, how = max(feasible, key=lambda x: (x[0], x[1]))
    trimmed = not untrimmed
    ok = size >= lower
    notes = []
    if trimmed:
        notes.append(f"AI 결과가 상한을 넘어 로컬에서 {how}")
    if not ok:
        notes.append(
            "목표보다 짧습니다 — 사실을 지어내지 않고 늘릴 수 있는 한계일 수 있어 그대로 두었습니다."
            if measure(text, unit) < target
            else "목표보다 많이 짧아졌습니다 — 결과를 확인해 주세요."
        )
    return _result(best, ok, unit, tries, " / ".join(notes), trimmed)


def summary_line(target: int, res: dict) -> str:
    """'목표 1500B → 결과 1488B ✓' 형식 요약."""
    u = unit_label(res["unit"])
    mark = "✓" if res["ok"] else "⚠️"
    line = f"목표 {int(target):,}{u} → 결과 {res['final']:,}{u} {mark}"
    if res.get("note"):
        line += f" ({res['note']})"
    return line
