# -*- coding: utf-8 -*-
"""비용·신뢰성 감사 2차 — 사고 토큰 상한, compact 지침, 429·시한, 캐시 할인, 호출 수, 비용 안내.

라이브 API 호출 없음: genai.Client와 time.sleep을 모두 가짜로 바꾼다.
"""
import threading

import pytest

from core import gemini, schoolguide

MARK = "합성지침표식C2"
SYNTH = f"""머리말 {MARK}-HEAD
## 공통 (모든 서술형 항목)
- 공통 규칙 {MARK}-COMMON
## 학생부 기재 금지 내용
- 금지 규칙 {MARK}-BAN
## 교과학습발달상황 — 세특
- 교과 규칙 {MARK}-SUBJECT
## 창의적 체험활동
### 동아리활동
- 동아리 규칙 {MARK}-CLUB
## 행동특성 및 종합의견
- 본교: 부정적 특성 근거 필수 {MARK}-BEHAV
## 출결·기타 참고
- 기타 규칙 {MARK}-ETC
"""
ON = schoolguide.GuideContext(enabled=True, banned_names=())


@pytest.fixture
def synth(monkeypatch):
    monkeypatch.delenv(schoolguide.ENV_DISABLE, raising=False)
    monkeypatch.setattr(schoolguide, "_raw_sources", lambda: SYNTH)
    yield SYNTH


@pytest.fixture(autouse=True)
def _scale_default(monkeypatch):
    # Secrets 값에 기대지 않게 배율을 명시한다(기본 1).
    monkeypatch.setenv(gemini.THINKING_SCALE_KEY, "1")


@pytest.fixture
def sleeps(monkeypatch):
    out: list[float] = []
    monkeypatch.setattr("core.gemini.time.sleep", lambda s: out.append(float(s)))
    monkeypatch.setattr("core.gemini.random.random", lambda: 0.0)
    return out


class _Rec:
    def __init__(self):
        self.configs = []
        self.models = []
        self.systems = []
        self.replies: list = []


@pytest.fixture
def rec(monkeypatch, sleeps):
    r = _Rec()

    class _Models:
        def generate_content(self, model=None, contents=None, config=None):
            r.configs.append(config)
            r.models.append(model)
            r.systems.append(getattr(config, "system_instruction", "") or "")
            if r.replies:
                b = r.replies.pop(0)
                if isinstance(b, Exception):
                    raise b
                text = b
            else:
                js = getattr(config, "response_mime_type", None) == "application/json"
                text = '{"alternatives": ["실험을 정리함."]}' if js else "실험 과정을 정리함."

            class R:
                pass

            out = R()
            out.text = text
            out.usage_metadata = None
            return out

    class _C:
        def __init__(self, api_key=None, **kw):
            self.models = _Models()

    gemini.clear_client_cache()
    monkeypatch.setattr(gemini.genai, "Client", _C)
    yield r
    gemini.clear_client_cache()


def _budget(cfg):
    tc = getattr(cfg, "thinking_config", None)
    return None if tc is None else tc.thinking_budget


# ── 1) 사고 토큰 상한 ──
def test_budget_per_task_and_model():
    # 초안 생성(draft·activity)은 상한 없음(동적 사고) — 2048 상한에서 재서술·명사 반복이 늘어난
    # 라이브 관찰로 되돌림(core.gemini THINKING_BUDGETS 주석). 후속 고치기 작업만 1024.
    assert gemini._thinking_budget_for("draft", "gemini-3.6-flash") is None
    assert gemini._thinking_budget_for("activity", "gemini-3.8-flash") is None
    for t in ("refine", "polish", "alternatives", "rewrite"):
        assert gemini._thinking_budget_for(t, "gemini-3.6-flash") == 1024
    # Lite·모르는 모델·작업 미지정은 건드리지 않음
    assert gemini._thinking_budget_for("draft", "gemini-3.1-flash-lite") is None
    assert gemini._thinking_budget_for("draft", "gemini-9-unknown") is None
    assert gemini._thinking_budget_for(None, "gemini-3.6-flash") is None
    assert gemini._thinking_budget_for("quality", "gemini-3.6-flash") is None


@pytest.mark.parametrize(
    "raw,want", [("0.5", 512), ("off", None), ("0", None), ("0.01", 128), ("abc", 1024), ("", 1024)]
)
def test_budget_scale_env(monkeypatch, raw, want):
    # 배율 동작은 그대로 — 상한이 남은 polish(1024) 기준으로 확인(draft는 상한 없음).
    monkeypatch.setenv(gemini.THINKING_SCALE_KEY, raw)
    assert gemini._thinking_budget_for("polish", "gemini-3.6-flash") == want
    assert gemini._thinking_budget_for("draft", "gemini-3.6-flash") is None


def test_calls_send_capped_budget(rec):
    gemini.generate_draft_with_gemini(
        "정보", "", "실험을 정리함.", "", 300, "k", model="gemini-3.6-flash"
    )
    assert _budget(rec.configs[0]) is None  # 초안은 동적 사고(상한 없음)
    rec.configs.clear()
    gemini.suggest_sentence_alternatives(
        "토익을 봄.", [{"word": "토익"}], "", "k", model="gemini-3.6-flash"
    )
    assert _budget(rec.configs[0]) == 1024
    rec.configs.clear()
    gemini.polish_natural("실험을 정리함. 결과를 정리함.", "k", model="gemini-3.6-flash")
    assert rec.configs and all(_budget(c) == 1024 for c in rec.configs)


def test_quality_keeps_dynamic_and_detection_keeps_zero(rec):
    rec.replies = ['{"scores": [{"criterion": "구체성", "score": 4}]}']
    gemini.assess_quality_with_gemini("본문", "", "k", model="gemini-3.6-flash")
    assert _budget(rec.configs[0]) is None
    rec.configs.clear()
    rec.replies = ["[]"]
    gemini.proofread_with_gemini("본문", "k", model="gemini-3.6-flash")
    assert _budget(rec.configs[0]) == 0


def test_lite_draft_untouched(rec):
    gemini.generate_draft_with_gemini(
        "정보", "", "실험을 정리함.", "", 300, "k", model="gemini-3.1-flash-lite"
    )
    assert _budget(rec.configs[0]) is None


def test_scale_off_restores_previous_config(rec, monkeypatch):
    monkeypatch.setenv(gemini.THINKING_SCALE_KEY, "off")
    gemini.generate_draft_with_gemini(
        "정보", "", "실험을 정리함.", "", 300, "k", model="gemini-3.6-flash"
    )
    assert _budget(rec.configs[0]) is None


def test_budget_rejected_retries_without_thinking(rec):
    # 상한이 남은 polish로 확인(초안은 상한 없음). 재시도는 장부에 thinking_fallbacks로 남는다.
    rec.replies = [ValueError("thinking_budget is not supported for this model"), "실험 과정을 정리함."]
    with gemini.capture_usage() as acc:
        out = gemini.polish_natural("실험을 정리함. 결과를 정리함.", "k", model="gemini-3.6-flash")
    assert out
    assert _budget(rec.configs[0]) == 1024 and _budget(rec.configs[1]) is None
    assert gemini.thinking_fallback_count(acc) == 1
    assert gemini.estimate_cost(acc, on="2026-12-07")["total_usd"] == 0.0  # 비용 계산엔 영향 없음


def test_thinking_fallback_row_then_usage_ok():
    # 재시도 카운트가 먼저 만든 행에 사용량이 더해져도 KeyError 없이 누적된다.
    with gemini.capture_usage() as acc:
        gemini._record_thinking_fallback("gemini-3.6-flash")
        gemini._record_usage("gemini-3.6-flash", _Resp(10, 2))
    row = acc["gemini-3.6-flash"]
    assert row["calls"] == 1 and row["input_tokens"] == 10 and row["thinking_fallbacks"] == 1
    assert gemini.thinking_fallback_count({}) == 0 and gemini.thinking_fallback_count(None) == 0


def test_fallback_model_gets_its_own_budget_rule(rec):
    # 3.6 → 일시 오류 3회 → 폴백(3-flash-preview: 상한 대상). 상한이 남은 alternatives로 확인.
    rec.replies = [RuntimeError("503 unavailable")] * 3 + ['{"alternatives": ["실험을 정리함."]}']
    gemini.suggest_sentence_alternatives(
        "토익을 봄.", [{"word": "토익"}], "", "k", model="gemini-3.6-flash"
    )
    assert rec.models[3] == gemini.get_fallback_models("gemini-3.6-flash")[0]
    assert _budget(rec.configs[3]) == 1024


# ── 2) compact 지침 · 검토 항목 발췌 ──
def test_compact_only_ban(synth):
    out = schoolguide.guide_for("common", compact=True)
    assert f"{MARK}-BAN" in out
    for k in ("HEAD", "COMMON", "SUBJECT", "CLUB", "BEHAV", "ETC"):
        assert f"{MARK}-{k}" not in out
    beh = schoolguide.guide_for("behavior", compact=True)
    assert f"{MARK}-BAN" in beh and f"{MARK}-BEHAV" in beh and f"{MARK}-COMMON" not in beh


def test_review_focus_sections(synth):
    full = schoolguide.guide_for("review")
    assert all(f"{MARK}-{k}" in full for k in ("SUBJECT", "CLUB", "BEHAV", "ETC"))
    sub = schoolguide.guide_for("review", focus="subject")
    assert all(f"{MARK}-{k}" in sub for k in ("HEAD", "COMMON", "BAN", "SUBJECT"))
    assert all(f"{MARK}-{k}" not in sub for k in ("CLUB", "BEHAV", "ETC"))
    assert schoolguide.guide_for("review", focus="nonsense") == full


def test_review_guide_focus_mapping():
    assert gemini.review_guide_focus("물리학") == "subject"
    assert gemini.review_guide_focus("행동특성 및 종합의견") == "behavior"
    assert gemini.review_guide_focus("동아리활동") == "club"
    assert gemini.review_guide_focus("") is None
    assert gemini.review_guide_focus("과목 미상") is None


def test_style_calls_send_compact_block(rec, synth):
    with schoolguide.activated(ON):
        gemini.polish_natural("실험을 정리함. 결과를 정리함.", "k")
        gemini.adjust_length_with_gemini("실험을 정리함.", 300, "k", retry=False)
        gemini.suggest_sentence_alternatives("토익을 봄.", [{"word": "토익"}], "", "k")
    assert rec.systems
    for sys_p in rec.systems:
        assert schoolguide.GUIDE_RULES in sys_p
        assert f"{MARK}-BAN" in sys_p and f"{MARK}-COMMON" not in sys_p


def test_analyze_focus_keeps_review_rule(rec, synth):
    rec.replies = ["[]"]
    with schoolguide.activated(ON):
        gemini.analyze_with_gemini("실험을 정리함.", "", "k", use_fewshot=False, guide_focus="subject")
    sys_p = rec.systems[0]
    assert schoolguide.REVIEW_GUIDE_RULE in sys_p
    assert f"{MARK}-SUBJECT" in sys_p and f"{MARK}-BEHAV" not in sys_p


def test_multi_passes_focus_only_when_guide_active(monkeypatch, synth):
    seen = []

    def fake(text, major, api_key, custom_words, mask_map, **kw):
        seen.append(kw.get("guide_focus"))
        return []

    monkeypatch.setattr(gemini, "review_text_masked", fake)
    segs = [("물리학", "a"), ("행동특성 및 종합의견", "b"), ("", "c")]
    gemini.review_text_masked_multi(segs, "", "k", [], [])
    assert seen == [None, None, None]
    seen.clear()
    with schoolguide.activated(ON):
        gemini.review_text_masked_multi(segs, "", "k", [], [])
    assert seen == ["subject", "behavior", None]


# ── 3) 429 · 시간 초과 · 호출 전체 시한 ──
class _Stub:
    def __init__(self, behaviors):
        self.behaviors = list(behaviors)
        self.calls = 0
        self.model_names = []
        self.timeouts = []

    def generate_content(self, prompt, model_name=None):
        self.timeouts.append(gemini._attempt_timeout_s())
        b = self.behaviors[min(self.calls, len(self.behaviors) - 1)]
        self.calls += 1
        self.model_names.append(model_name)
        if isinstance(b, Exception):
            raise b

        class R:
            text = b

        return R()


def test_rate_limit_follows_retry_delay(sleeps):
    m = _Stub([RuntimeError("429 RESOURCE_EXHAUSTED {'retryDelay': '37s'}")] * 2 + ["ok"])
    assert gemini._gemini_text(m, "p") == "ok"
    assert sleeps == [37.0, 37.0] and m.calls == 3


def test_rate_limit_delay_capped_and_no_fallback(sleeps):
    m = _Stub([RuntimeError("429 quota exceeded. Please retry in 300s")])
    with pytest.raises(RuntimeError, match="429"):
        gemini._gemini_text(m, "p")
    assert sleeps == [60.0, 60.0]
    assert m.calls == 3 and all(n is None for n in m.model_names)  # 폴백 없음


def test_rate_limit_default_backoff(sleeps):
    m = _Stub([RuntimeError("429 rate limit")])
    with pytest.raises(RuntimeError):
        gemini._gemini_text(m, "p")
    assert sleeps == list(gemini.RATE_LIMIT_BACKOFF_S)


def test_timeout_falls_back_immediately(sleeps):
    m = _Stub([RuntimeError("The read operation timed out"), "fallback ok"])
    assert gemini._gemini_text(m, "p", model_name="gemini-3.6-flash") == "fallback ok"
    assert sleeps == [] and m.calls == 2
    assert m.model_names[1] == gemini.get_fallback_models("gemini-3.6-flash")[0]


def test_attempt_timeout_shrinks_with_deadline(sleeps, monkeypatch):
    monkeypatch.setattr(gemini, "CALL_DEADLINE_S", 40)
    m = _Stub([RuntimeError("503 unavailable")] * 2 + ["ok"])
    assert gemini._gemini_text(m, "p") == "ok"
    # 첫 시도: min(90, 40)=40, 이후 남은 시간(40 - 대기 합)
    assert m.timeouts[0] == pytest.approx(40, abs=0.5)
    assert m.timeouts[2] == pytest.approx(40 - sum(sleeps), abs=0.5)
    assert gemini._attempt_timeout_s() is None  # 시도 밖에서는 해제


def test_deadline_stops_waiting(sleeps, monkeypatch):
    monkeypatch.setattr(gemini, "CALL_DEADLINE_S", 30)
    m = _Stub([RuntimeError("429 retry in 20s")])
    with pytest.raises(RuntimeError):
        gemini._gemini_text(m, "p")
    # 20s 대기 뒤 다시 20s(+여유 5s)는 30s 시한을 넘기므로 한 번만 기다리고 포기
    assert sleeps == [20.0] and m.calls == 2


# 최악 경로 표 — 호출 1건(_gemini_json)당 generate 호출 수·대기 합 상한.
#   경로                                generate 호출       대기 합(random=0)
#   5xx 지속                            3 + 폴백 2 = 5      2 + 4 = 6s
#   시간 초과 지속                       1 + 폴백 2 = 3      0s (HTTP 대기는 시한 안)
#   429 지속(힌트 없음)                  3                   8 + 20 = 28s
#   429 지속(retryDelay≥60)             3                   60 + 60 = 120s (시한 150s)
#   JSON 깨짐(파싱 재시도)               2                   0s
#   지침 유출 재호출 + JSON 재시도         최대 4 raw 호출 — 모두 같은 시한(150s)을 나눠 씀
@pytest.mark.parametrize(
    "behavior,max_calls,max_sleep",
    [
        (RuntimeError("503 unavailable"), 5, 6.0),
        (RuntimeError("Deadline exceeded: timed out"), 3, 0.0),
        (RuntimeError("429 rate limit"), 3, 28.0),
        (RuntimeError("429 {'retryDelay': '90s'}"), 3, 120.0),
    ],
)
def test_worst_case_table(sleeps, behavior, max_calls, max_sleep):
    m = _Stub([behavior])
    with pytest.raises(Exception):
        gemini._gemini_json(m, "p", model_name="gemini-3.6-flash")
    assert m.calls <= max_calls
    assert sum(sleeps) <= max_sleep + 1e-6
    assert sum(sleeps) <= gemini.CALL_DEADLINE_S


def test_json_retry_count(sleeps):
    m = _Stub(["not json"])
    with pytest.raises(Exception):
        gemini._gemini_json(m, "p")
    assert m.calls == 2 and sleeps == []


def test_json_retries_share_one_deadline(sleeps, monkeypatch):
    # 첫 JSON 시도는 429 두 번 뒤 깨진 JSON, 두 번째 시도는 429가 계속 — 시한(60s)을 함께 쓴다.
    monkeypatch.setattr(gemini, "CALL_DEADLINE_S", 60)
    m = _Stub([RuntimeError("429 retry in 20s")] * 2 + ["broken"] + [RuntimeError("429 retry in 20s")])
    with pytest.raises(Exception):
        gemini._gemini_json(m, "p")
    assert sum(sleeps) <= 60
    assert sleeps == [20.0, 20.0]  # 두 번째 JSON 시도는 남은 시간이 없어 기다리지 않음


def test_guideleak_retry_shares_deadline(sleeps, monkeypatch):
    from core import guideleak

    monkeypatch.setattr(gemini, "CALL_DEADLINE_S", 50)
    monkeypatch.setattr(guideleak, "active_guide", lambda: "g")
    hits = iter([True, False])
    monkeypatch.setattr(guideleak, "detect", lambda *a, **k: next(hits, False))
    monkeypatch.setattr(guideleak, "retry_prompt", lambda p: p + "!")
    m = _Stub([RuntimeError("429 retry in 20s"), "leaky", RuntimeError("429 retry in 20s"), "clean"])
    assert gemini._gemini_text(m, "p") == "clean"
    assert sleeps == [20.0, 20.0] and sum(sleeps) <= 50


def test_nested_deadline_scope_is_shared():
    with gemini._deadline_scope() as a:
        with gemini._deadline_scope() as b:
            assert a is b
    with gemini._deadline_scope() as c:
        assert c is not a


# ── 5) 캐시 토큰 ──
class _Meta:
    def __init__(self, p, o, t=0, c=0):
        self.prompt_token_count = p
        self.candidates_token_count = o
        self.thoughts_token_count = t
        self.total_token_count = p + o + t
        self.cached_content_token_count = c


class _Resp:
    def __init__(self, *a):
        self.usage_metadata = _Meta(*a)


def test_cached_tokens_recorded_and_discounted():
    with gemini.capture_usage() as acc:
        gemini._record_usage("gemini-3.6-flash", _Resp(1_000_000, 0, 0, 1_000_000))
    assert acc["gemini-3.6-flash"]["cached_tokens"] == 1_000_000
    est = gemini.estimate_cost(acc, on="2026-12-07")["total_usd"]
    assert est == pytest.approx(0.75 * gemini.CACHED_INPUT_PRICE_RATIO)
    # 캐시 없는 기존 행(키 없음)은 이전과 같다
    old = {"gemini-3.6-flash": {"input_tokens": 1_000_000, "output_tokens": 0}}
    assert gemini.estimate_cost(old, on="2026-12-07")["total_usd"] == pytest.approx(0.75)


def test_cached_never_exceeds_prompt():
    with gemini.capture_usage() as acc:
        gemini._record_usage("gemini-3.6-flash", _Resp(10, 0, 0, 99))
    assert acc["gemini-3.6-flash"]["cached_tokens"] == 10


# ── 6) 실제 API 요청 수 ──
def test_api_call_count_includes_failures(rec):
    rec.replies = [RuntimeError("503 unavailable")] * 3 + ["초안 본문임."]
    before = gemini.api_call_count()
    t_before = gemini.api_call_count(thread=True)
    gemini.generate_draft_with_gemini("정보", "", "실험을 정리함.", "", 300, "k", model="gemini-3.6-flash")
    assert gemini.api_call_count() - before >= 4
    assert gemini.api_call_count(thread=True) - t_before >= 4


# ── 4) 비용 안내 도우미 ──
def test_promo_status_dates():
    s = gemini.promo_status(on="2026-12-07")
    assert s["phase"] == "promo" and s["days_left"] == 24
    assert gemini.promo_status(on="2026-12-31")["phase"] == "promo"
    assert gemini.promo_status(on="2027-01-01")["phase"] == "post"


def test_price_for_switches_after_promo():
    assert gemini.price_for("gemini-3.6-flash", on="2026-12-31") == (0.75, 3.75)
    assert gemini.price_for("gemini-3.6-flash", on="2027-01-01") == (1.50, 7.50)
    assert gemini.price_for("gemini-3.1-flash-lite", on="2027-01-01") == (0.25, 1.50)
    assert gemini.price_for("nope") is None


def test_draft_estimate_ratio_lite_vs_base():
    def ratio(day):
        b = gemini.estimate_draft_cost_usd("gemini-3.6-flash", 1000, 500, on=day)
        lite = gemini.estimate_draft_cost_usd("gemini-3.1-flash-lite", 1000, 500, on=day)
        return b / lite

    # 초안 사고 상한을 풀면서(동적 사고 3000토큰 가정) 기본 모델 추정치가 올라 비율이 커졌다
    # (2.7→3.0, 5.4→6.1). 문구는 model_cost_help가 가격표에서 계산하므로 범위만 확인한다.
    assert 2.6 <= ratio("2026-12-07") <= 3.4  # 안내 문구 '약 1/3.0'
    assert 5.2 <= ratio("2027-01-01") <= 6.8  # 할인 종료 후 '약 1/6.1'
    assert gemini.estimate_draft_cost_usd("nope", 1000, 500) == 0.0
    assert gemini.estimate_draft_cost_usd(
        "gemini-3.6-flash", 1000, 500, polish=False, on="2026-12-07"
    ) < gemini.estimate_draft_cost_usd("gemini-3.6-flash", 1000, 500, on="2026-12-07")


def test_track_usage_collects_from_worker_threads():
    ledger: dict = {}

    def job():
        gemini._record_usage("gemini-3.6-flash", _Resp(100, 10))
        return "x"

    wrapped = gemini.track_usage(job, ledger)
    ts = [threading.Thread(target=wrapped) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert ledger["gemini-3.6-flash"]["calls"] == 4
    assert ledger["gemini-3.6-flash"]["input_tokens"] == 400


def test_track_usage_records_even_on_error():
    ledger: dict = {}

    def boom():
        gemini._record_usage("gemini-3.6-flash", _Resp(5, 1))
        raise RuntimeError("x")

    with pytest.raises(RuntimeError):
        gemini.track_usage(boom, ledger)()
    assert ledger["gemini-3.6-flash"]["input_tokens"] == 5


def test_app_cost_helpers_source():
    """app.py 비용 안내 함수가 가격표 기반 문구를 쓰는지(정적 확인 — '1/8' 고정 문구 제거)."""
    import os

    src = open(
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py"),
        encoding="utf-8",
    ).read()
    assert "1/8" not in src
    for name in ("def model_cost_help", "def price_notice_text", "def render_cost_sidebar",
                 "def render_draft_cost_estimate", "track_usage(fn, AI_COST_LEDGER)"):
        assert name in src
