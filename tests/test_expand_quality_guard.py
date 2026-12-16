# -*- coding: utf-8 -*-
"""늘리기(기본·풍부하게) 내용 가드 + 다듬기 '끝말 콕 집어' 보정 (라이브 회귀, 가짜 데이터).

라이브 사례(과목 '생활과 윤리', 입력 약 150자)에서 '✨ 풍부하게 늘리기'가 478자·두 문단으로 늘리며
① 앞 문장을 다른 말로 다시 쓰고 ② 문단을 나누고 ③ 입력 분량의 3배 넘게 늘리고
④ '미처 다루지 못한 예시', '전달력을 높이고 ~하도록', '부족한 점을 채우고자 애씀' 같은
입력에 없는 목적·효과를 붙였다. 자동 다듬기 뒤에도 '~함'이 10문장 중 5번 남았다.
모든 Gemini 호출은 가짜 — 실제 API를 부르지 않는다. 자료는 지어낸 예시다.
"""
import pytest

from core import gemini
from core.endings import (
    EXPAND_SOURCE_MAX_RATIO,
    OVER_EXPAND_REASON,
    ending_fix_instruction,
    ending_fix_plan,
    ending_variety_reason,
    expand_cap_nospace,
    join_paragraphs,
    length_guard_reason,
    paragraph_count,
    repair_expansion,
    restated_sentences,
    ungrounded_claims,
    validate_polish,
)
from core.length import THIN_INPUT_NOTE, UNIT_BYTES, UNIT_CHARS, adjust_to_target, expand_cap, measure

SOURCE = (
    "환경 윤리 토론에서 개발과 보전의 갈등 사례를 조사하여 발표함. 찬반 입장을 정리하고 표로 비교함. "
    "모둠 보고서 작성 시 자료를 정리하고 발표 대본을 작성함. 수업 중 질문을 하고 친구 발표에 보충 의견을 제시함."
)
BEFORE = (
    "환경 윤리 토론에서 개발과 보전이 맞서는 사례를 조사해 발표함. 찬반 입장의 근거를 정리한 뒤 표로 비교하였으며, "
    "모둠 보고서를 쓰며 자료를 정리하고 발표 대본을 작성함. 수업 중 궁금한 점을 질문하고 친구의 발표에 보충 의견을 더함."
)
# 라이브 결과를 본뜬 나쁜 늘리기: 재서술 + 두 문단 + 과확장 + 입력에 없는 목적·효과
BAD = (
    "환경 윤리 토론에서 개발과 보전이 맞서는 사례를 조사해 발표하며 갈등의 원인을 파악하고자 함. "
    "찬반 입장의 근거를 정리한 뒤 표로 비교함. "
    "모둠 보고서를 쓰며 자료를 정리하고, 전달력을 높이고 모둠의 생각을 전하도록 발표 대본의 문장을 다듬었음. "
    "수업 중 핵심 개념에 관해 지속적으로 물으며 부족한 점을 채우고자 애씀. "
    "친구의 발표에서 미처 다루지 못한 구체적인 예시를 보충 의견으로 제안함.\n\n"
    "표를 만드는 작업에서는 반대 의견의 핵심 근거들이 찬성 의견의 근거와 어떻게 다른지 정리하여 비교함. "
    "개발과 보전이 맞서는 사례를 조사하는 과정에서 토론 주제를 깊이 살펴봄. "
    "모둠 보고서의 자료를 정리하는 일을 맡아 발표 대본까지 작성함. "
    "질문을 통해 궁금한 점을 해결하곤 함. 친구의 발표를 듣고 보충 의견을 제시함."
)
# 좋은 늘리기: 한 문단, 입력 사실만 이어 쓴 글(재서술·목적/효과 덧붙임 없음)
GOOD = (
    "환경 윤리 토론에서 개발과 보전이 맞서는 사례를 조사해 발표하며 두 입장이 부딪치는 지점을 짚음. "
    "이어 찬반 입장의 근거를 정리한 뒤 표로 나란히 놓고 비교하였음. "
    "모둠 보고서를 쓸 때는 조사한 자료를 정리하는 일과 발표 대본 작성을 맡았으며, "
    "수업 중에는 궁금한 점을 질문하고 친구의 발표를 들은 뒤 보충 의견을 더함."
)


# ── A① 재서술(중복) ──
def test_restated_sentences_found_in_live_like_result():
    hits = restated_sentences(BAD, BEFORE, SOURCE)
    # 6번째('표를 만드는 작업에서는…') = 2번째 재서술, 7·8·10번째 = 1·3·5번째 재서술
    assert 5 in hits and 6 in hits and 7 in hits
    assert 0 not in hits  # 첫 문장은 비교 대상이 없음


def test_restated_none_for_good_and_original_sentences():
    assert restated_sentences(GOOD, BEFORE, SOURCE) == []
    # 원문에 그대로 있던 문장은 문제 삼지 않는다
    assert restated_sentences(BEFORE + " " + BEFORE.split(". ")[0] + ".", BEFORE, SOURCE) == []


def test_adjacent_step_split_is_not_restatement():
    # 한 사실을 이웃 두 문장으로 단계별로 나누어 쓴 것은 통과(겹치는 어간 1~2개)
    split = (
        "환경 윤리 토론에서 개발과 보전이 맞서는 사례를 조사함. 조사한 내용은 발표 자료로 묶어 발표함. "
        "찬반 입장의 근거를 정리한 뒤 표로 비교함."
    )
    assert restated_sentences(split, BEFORE, SOURCE) == []


# ── A④ 입력에 근거 없는 목적·효과·의도·평가 ──
@pytest.mark.parametrize(
    "word",
    ["파악하고자", "전달력", "높이고", "전하도록", "채우고자", "애씀", "미처", "구체적인 예시",
     "부족한 점", "지속적으로", "하곤 함"],
)
def test_ungrounded_claims_detect_live_phrases(word):
    assert word in ungrounded_claims(BAD, BEFORE + "\n" + SOURCE)


def test_claims_grounded_when_input_has_them():
    assert ungrounded_claims(GOOD, BEFORE + "\n" + SOURCE) == []
    # 입력에 있는 동사로 잇는 목적절('발표하기 위해')은 근거 있음
    assert ungrounded_claims("발표하기 위해 자료를 정리함.", SOURCE) == []
    # 입력에 그 표현이 있으면 근거 있음
    src = SOURCE + " 발표의 전달력을 높이도록 대본을 고침."
    assert ungrounded_claims("전달력을 높이도록 대본을 고침.", src) == []
    # 입력 자료가 없으면 판단하지 않는다
    assert ungrounded_claims(BAD, "") == []


# ── A② 문단 ──
def test_paragraph_split_detected_and_joined():
    assert paragraph_count(BAD) == 2 and paragraph_count(GOOD) == 1
    joined = join_paragraphs(BAD)
    assert paragraph_count(joined) == 1 and "\n" not in joined
    assert "문단이 나뉨" in length_guard_reason(BEFORE, GOOD + "\n\n" + "질문함.", SOURCE)


# ── A③ 과도한 확장 ──
def test_over_expansion_cap_and_supplement_raises_cap():
    cap = expand_cap_nospace(BEFORE, SOURCE)
    src_len = len("".join(SOURCE.split()))
    assert cap == max(len("".join(BEFORE.split())), int(src_len * EXPAND_SOURCE_MAX_RATIO))
    assert OVER_EXPAND_REASON in length_guard_reason(BEFORE, BAD, SOURCE)
    # 보충 질문 답으로 입력이 늘면 그 입력 기준으로 상한이 커진다
    supp = SOURCE + "\n결과·만든 것: 모둠 보고서, 찬반 비교표, 발표 대본 세 쪽 분량의 정리본"
    assert expand_cap_nospace(BEFORE, supp) > cap
    # 입력 자료가 없으면 상한 없음(판단 안 함)
    assert expand_cap_nospace(BEFORE, None) is None and expand_cap_nospace(BEFORE, "") is None
    # 줄이기·같은 길이는 막지 않는다
    assert OVER_EXPAND_REASON not in length_guard_reason(BEFORE, BEFORE, "짧은 입력함.")


def test_expand_cap_units():
    c = expand_cap(BEFORE, SOURCE, UNIT_CHARS)
    b = expand_cap(BEFORE, SOURCE, UNIT_BYTES)
    assert c and b and b > c  # 바이트 기준이 더 큼(한글 3B)
    assert expand_cap(BEFORE, None, UNIT_CHARS) is None


# ── 가드 전체: 나쁜 결과 탈락, 좋은 결과 통과 ──
def test_guard_rejects_live_bad_result_all_reasons():
    why = length_guard_reason(BEFORE, BAD, SOURCE)
    for s in ("목적·효과·평가", "다시 쓴 문장", "문단이 나뉨", OVER_EXPAND_REASON):
        assert s in why, s


def test_guard_passes_good_prose():
    assert length_guard_reason(BEFORE, GOOD, SOURCE) == ""


def test_repair_drops_restated_and_joins_paragraphs():
    fixed = repair_expansion(BEFORE, BAD, SOURCE)
    assert paragraph_count(fixed) == 1
    assert "표를 만드는 작업" not in fixed
    assert restated_sentences(fixed, BEFORE, SOURCE) == []
    # 목적·효과 덧붙임은 지우지 않는다(문장 구조라 가드에서 탈락시킴)
    assert length_guard_reason(BEFORE, fixed, SOURCE) != ""


# ── 재시도 경로: 사유를 다음 요청에 싣고, 끝내 탈락하면 원문 유지 + 쉬운 안내 ──
def test_adjust_to_target_all_over_expanded_keeps_original_with_tip():
    calls = []

    def fn(text, ask, avoid=None):
        calls.append(avoid)
        return BAD

    fn.accepts_avoid = True
    res = adjust_to_target(
        BEFORE, len(BAD) + 20, UNIT_CHARS, fn,
        reject_fn=lambda a: length_guard_reason(BEFORE, a, SOURCE),
    )
    assert res["text"] == BEFORE and res["short"] and not res["ok"]
    assert res["note"] == THIN_INPUT_NOTE
    assert len(calls) == 3  # 호출 상한 그대로
    assert calls[0] is None and calls[1] and OVER_EXPAND_REASON in calls[1]


def test_adjust_to_target_plain_fn_unchanged():
    seen = []

    def fn(text, ask):  # avoid를 받지 않는 예전 함수
        seen.append(ask)
        return GOOD

    res = adjust_to_target(
        BEFORE, measure(GOOD, UNIT_CHARS) + 2, UNIT_CHARS, fn,
        reject_fn=lambda a: length_guard_reason(BEFORE, a, SOURCE),
    )
    assert res["text"] == GOOD and res["ok"] and len(seen) == 1


def test_adjust_length_joins_paragraphs_and_sends_avoid(monkeypatch):
    monkeypatch.setattr(gemini, "_make_model", lambda *a, **k: object())
    sent = []
    monkeypatch.setattr(
        gemini, "_gemini_text", lambda m, p, *a, **k: sent.append(p) or "첫 문단임.\n\n둘째 문단임."
    )
    out = gemini.adjust_length_with_gemini(
        "원문임.", 30, "k", retry=False, enrich=True, avoid="입력에 없던 목적·효과·평가 서술: 「미처」"
    )
    assert out == "첫 문단임. 둘째 문단임."
    assert "검증에 실패한 이유" in sent[0] and "「미처」" in sent[0] and "한 문단" in sent[0]
    # 원문이 여러 문단이면 합치지 않는다
    out2 = gemini.adjust_length_with_gemini("가임.\n\n나임.", 30, "k", retry=False)
    assert "\n" in out2
    # avoid가 없으면 사유 칸이 없다
    gemini.adjust_length_with_gemini("원문임.", 30, "k", retry=False)
    assert "검증에 실패한 이유" not in sent[-1]


def test_length_adjust_fn_masks_avoid(monkeypatch):
    import app  # noqa: F401  (Streamlit 앱 모듈 — 함수만 쓴다)

    seen = {}

    def fake_adjust(text, target, key, **kw):
        seen.update(kw)
        seen["text"] = text
        return text

    monkeypatch.setattr(app, "adjust_length_with_gemini", fake_adjust)
    fn = app._length_adjust_fn("k", [("홍길동", "《비공개1》")], enrich=True)
    assert getattr(fn, "accepts_avoid", False)
    fn("홍길동이 발표함.", 50, avoid="「홍길동이 미처」")
    assert "홍길동" not in seen["avoid"] and "《비공개1》" in seen["avoid"]
    assert "홍길동" not in seen["text"] and seen["enrich"] is True


# ── B 프롬프트 ──
def test_prompts_have_no_restate_rules():
    r = gemini.NO_RESTATE_RULES
    for s in ("다른 말로 다시 쓰지 않는다", "재서술 = 중복", "한 문단", "목적·효과", "그 길이에서 멈춘다",
              "~하곤 함", "~하고자 함", "1~2번"):
        assert s in r, s
    for p in (gemini.ADJUST_SYSTEM_PROMPT, gemini.ENRICH_SYSTEM_PROMPT, gemini.POLISH_SYSTEM_PROMPT):
        assert r in p
    assert "~하곤 함·~애씀은 쓰지 않는다" in gemini.ENDING_RULES


# ── C 끝말 콕 집어 보정 ──
LIVE_POLISHED = (  # 자동 다듬기 뒤 라이브 결과 모양: 10문장 중 '~함' 5번
    "환경 윤리 토론에서 개발과 보전이 맞서는 사례를 조사해 발표함. 찬반 입장의 근거를 정리한 뒤 표로 비교하였음. "
    "모둠 보고서를 쓰며 자료를 정리함. 발표 대본을 작성하는 일도 맡음. 수업 중 궁금한 점을 질문함. "
    "토론 주제와 관련된 사례를 다시 살펴봄. 친구의 발표를 들은 뒤 보충 의견을 더함. 발표 내용을 표와 연결해 설명했음. "
    "모둠원과 자료를 나누어 정리함. 질문을 정리해 발표 뒤에 다시 물음."
)


def test_fix_plan_live_polished_result():
    assert ending_variety_reason(LIVE_POLISHED)
    plan = ending_fix_plan(LIVE_POLISHED)
    assert plan["sentences"] == 10 and plan["cap"] == 2
    keys = plan["keys"]
    keep = [k for i, k in enumerate(keys, 1) if i not in plan["fix"]]
    assert all(keep.count(k) <= plan["cap"] for k in set(keep))
    ins = ending_fix_instruction(LIVE_POLISHED)
    assert "번째 문장의 끝말을" in ins and "1번 ~함" in ins
    assert "·".join(str(i) for i in plan["fix"]) in ins


def test_fix_instruction_empty_when_varied():
    # 이웃 같은 끝말(~음 ~음)만 있으면 그 번호만 짚고, 지금 끝말(~음)은 권하지 않는다
    two = "자료를 조사해 발표 내용을 짚음. 찬반 근거를 표로 비교하였음. 보충 의견을 더함."
    ins = ending_fix_instruction(two)
    assert "→ 2번째 문장의 끝말을" in ins and "「~음(" not in ins
    varied = "자료를 조사함. 결과를 표로 정리했음. 발표 대본은 모둠의 몫임. 질문이 이어짐. 보충 의견을 더함."
    assert not ending_variety_reason(varied) and ending_fix_instruction(varied) == ""


ORIG = (
    "환경 윤리 토론에서 개발과 보전이 맞서는 사례를 조사함. 조사한 사례를 바탕으로 모둠 발표를 준비함. "
    "찬반 입장의 근거를 정리함. 정리한 근거를 표로 비교함. 모둠 보고서의 자료를 정리함. "
    "발표 대본을 작성함. 수업 중 궁금한 점을 질문함. 친구의 발표에 보충 의견을 더함."
)
FIRST = (  # 검증은 통과하지만 끝말 기준 미달(~함 5/8, 2가지)
    "환경 윤리 토론에서 개발과 보전이 맞서는 사례를 조사함. 조사한 사례를 바탕으로 모둠 발표를 준비했음. "
    "찬반 입장의 근거를 정리함. 정리한 근거를 표로 비교했음. 모둠 보고서의 자료를 정리함. "
    "발표 대본을 작성했음. 수업 중 궁금한 점을 질문함. 친구의 발표에 보충 의견을 더함."
)
SECOND = (
    "환경 윤리 토론에서 개발과 보전이 맞서는 사례를 조사하고, 이를 바탕으로 모둠 발표를 준비함. "
    "찬반 입장의 근거를 정리한 뒤 표로 비교했음. 모둠 보고서의 자료를 정리하는 일과 발표 대본 작성은 직접 맡은 몫임. "
    "수업 중에는 궁금한 점을 질문함. 친구의 발표에는 보충 의견이 더해짐."
)


class _Stub:
    def __init__(self, system_instruction):
        self.system_instruction = system_instruction


@pytest.fixture
def fake(monkeypatch):
    state = {"outputs": [], "calls": []}

    def make_model(api_key, system_instruction, *a, **k):
        return _Stub(system_instruction)

    def text(model, prompt, *a, **k):
        state["calls"].append(prompt)
        out = state["outputs"].pop(0)
        if isinstance(out, BaseException):
            raise out
        return out

    monkeypatch.setattr(gemini, "_make_model", make_model)
    monkeypatch.setattr(gemini, "_gemini_text", text)
    return state


def test_samples_validate_as_expected():
    assert validate_polish(ORIG, FIRST, limit_chars=500)["ok"] and ending_variety_reason(FIRST)
    assert validate_polish(ORIG, SECOND, limit_chars=500)["ok"] and not ending_variety_reason(SECOND)


def test_polish_prompt_has_sentence_numbers(fake):
    p = gemini._polish_prompt(ORIG, 500)
    assert "[끝말 콕 집어 바꾸기]" in p and "번째 문장의 끝말을" in p and "1번 ~함" in p
    assert "[끝말 콕 집어 바꾸기]" not in gemini._polish_prompt(SECOND, 500)


def test_polish_second_pass_pinpoints_first_result(fake):
    fake["outputs"] = [FIRST, SECOND]
    res = gemini.polish_natural(ORIG, "k", limit_chars=500)
    assert res["changed"] and res["text"] == SECOND and res["calls"] == 2
    second = fake["calls"][1]
    plan_nums = "·".join(str(i) for i in ending_fix_plan(FIRST)["fix"])
    assert FIRST in second and f"{plan_nums}번째 문장의 끝말을" in second
    assert "직전 결과의 끝말이 기준에 못 미침" in second
    # 허용 분량은 처음 원문 기준
    assert f"{int(len(ORIG) * 0.8)}~{int(len(ORIG) * 1.08)}자" in second


def test_polish_second_pass_failure_keeps_first(fake):
    bad_second = SECOND.replace("조사하고", "3회 조사하고")  # 새 숫자 → 검증 실패
    fake["outputs"] = [FIRST, bad_second]
    res = gemini.polish_natural(ORIG, "k", limit_chars=500)
    assert res["changed"] and res["text"] == FIRST and res["calls"] == 2


def test_polish_second_pass_error_keeps_first(fake):
    fake["outputs"] = [FIRST, ConnectionError("down")]
    res = gemini.polish_natural(ORIG, "k", limit_chars=500)
    assert res["changed"] and res["text"] == FIRST and res["calls"] == 2


def test_polish_no_second_pass_when_first_is_varied(fake):
    fake["outputs"] = [SECOND]
    res = gemini.polish_natural(ORIG, "k", limit_chars=500)
    assert res["text"] == SECOND and res["calls"] == 1


def test_polish_second_pass_masks_names(fake):
    orig = ORIG.replace("친구의", "홍길동의")
    first = FIRST.replace("친구의", "홍길동의")
    second = SECOND.replace("친구의", "홍길동의")
    fake["outputs"] = [first.replace("홍길동", "《비공개1》"), second.replace("홍길동", "《비공개1》")]
    res = gemini.polish_natural(orig, "k", limit_chars=500, mask_map=[("홍길동", "《비공개1》")])
    assert res["text"] == second and res["calls"] == 2
    assert all("홍길동" not in p for p in fake["calls"])
