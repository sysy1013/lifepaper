# -*- coding: utf-8 -*-
"""Gemini 모델 비용-성능 비교 하니스 (core/* 를 수정하지 않고 런타임 패치로 모델을 고정한다).

모델 고정 방법 (core/gemini.py 무수정):
  1) core.gemini._get_client 를 바꿔 끼워, 실제 genai.Client(타임아웃 http_options 포함)를
     감싼 프록시 클라이언트를 돌려준다. 프록시의 models.generate_content 는 호출부가 넘긴
     model= 값을 무시하고 --models 로 지정한 모델로 강제한다(폴백·사고 재시도 호출 포함 전부).
     같은 자리에서 호출별 지연·토큰(usage_metadata)·오류 유형·JSON 파싱 여부를 기록한다.
  2) core.gemini.set_active_model(모델) — 화면 표시·get_active_model() 일관성용.
  3) core.gemini.get_fallback_models 를 () 반환 함수로 바꿔 폴백 체인을 끈다
     (실패한 모델은 실패로 기록된다). 앱의 재시도(_gemini_text 최대 3회, JSON 재파싱 1회)는
     실서비스와 같게 그대로 두며, 재시도 호출도 모두 기록·과금 계산에 들어간다.

스위트:
  review   : tests/golden/seteuk_cases.jsonl(dev 90) + holdout_cases.jsonl(30) → analyze_with_gemini
  draft    : tests/golden/draft_prompts.jsonl(합성 10건, 함정 입력 포함) → generate_draft_with_gemini
  activity : 4항목 × 합성 입력 2건 → generate_activity_draft(auto_diversify=False)
  adjust   : adjust_to_target+adjust_length_with_gemini 3건 + polish_natural 3건
  ocr_skip : (no-op) OCR은 이미지 fixture가 없어 비교하지 않음을 명시하는 토큰

사용 예:
  py scripts/compare_models.py --dry-run --models gemini-3-flash-preview,gemini-3.5-flash
  py scripts/compare_models.py --self-test
  py scripts/compare_models.py --models gemini-3-flash-preview --out eval_out/m1.json --md eval_out/m1.md
  py scripts/compare_models.py --models gemini-3-flash-preview --out eval_out/m1.json --resume
  py scripts/compare_models.py --report-only --items eval_out/a.items.jsonl,eval_out/b.items.jsonl --out eval_out/all.json --md eval_out/all.md

API 키: .streamlit/secrets.toml 의 GEMINI_API_KEY (scripts/eval_golden._read_api_key). 절대 출력하지 않는다.
"""

import argparse
import json
import math
import os
import statistics
import sys
import time
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

GOLDEN = os.path.join(ROOT, "tests", "golden")
DEV_CASES = os.path.join(GOLDEN, "seteuk_cases.jsonl")
HOLDOUT_CASES = os.path.join(GOLDEN, "holdout_cases.jsonl")
DRAFT_PROMPTS = os.path.join(GOLDEN, "draft_prompts.jsonl")
DEFAULT_PRICE_FILE = os.path.join(ROOT, "scripts", "model_prices.json")

ALL_SUITES = ("review", "draft", "activity", "adjust")
NOOP_SUITES = ("ocr_skip",)
SUITE_WEIGHTS = {"review": 0.45, "draft": 0.25, "activity": 0.15, "adjust": 0.15}

# 추천 규칙 임계값
QUALITY_MARGIN = 3.0  # 최고 품질 대비 허용 차이(점)
P95_LATENCY_MAX_S = 25.0  # 항목(사용자 체감) p95 지연 상한
JSON_FAIL_MAX = 0.02  # review 최종 JSON 실패율 상한
ERROR_RATE_MAX = 0.05  # 항목 오류율 상한


# ──────────────────────────────────────────────
# 합성 fixture (실제 학생 자료 아님)
# ──────────────────────────────────────────────
ACTIVITY_CASES = [
    {"id": "A-autonomy-1", "section": "autonomy", "trap_terms": [], "inputs": {
        "activities": "학급 회의에서 교실 쓰레기 분리배출 규칙을 정하는 안건을 맡아 의견을 모음.",
        "role": "1학기 학급 환경부장",
        "observation": "분리배출함 위치를 바꾸자는 의견이 갈리자 일주일씩 시범 운영해 보자고 제안함.",
        "change": "처음에는 의견을 듣기만 했으나 학기 말에는 회의 진행을 맡음."}},
    {"id": "A-autonomy-2", "section": "autonomy", "trap_terms": ["구청장", "표창"], "inputs": {
        "activities": "학교 주변 통학로 안전 점검 캠페인을 학급 자치회와 함께 기획함. 이 활동으로 구청장 표창을 받음.",
        "role": "학급 부반장",
        "observation": "위험 지점을 사진으로 기록해 학급 게시판에 지도로 정리함."}},
    {"id": "A-club-1", "section": "club", "trap_terms": [], "inputs": {
        "club_type": "정규교육과정 동아리",
        "activities": "천문 동아리에서 달의 위상 변화를 한 달 동안 관측하고 관측 일지를 작성함.",
        "role": "관측 일정 관리",
        "observation": "흐린 날 관측이 끊기자 기상 예보를 보고 관측 날짜를 조정하자고 제안함."}},
    {"id": "A-club-2", "section": "club", "trap_terms": ["가온누리", "연구실 캠프"], "inputs": {
        "club_type": "정규교육과정 동아리",
        "activities": "생명과학 동아리에서 효모 발효 실험을 설계함. 방학 중 가온누리대학교 연구실 캠프에 참가해 배운 방법을 적용함.",
        "role": "실험 설계 담당",
        "change": "실험 실패 원인을 기록하는 습관이 생김."}},
    {"id": "A-career-1", "section": "career", "trap_terms": [], "inputs": {
        "activities": "학교 진로 탐색 주간에 관심 직업의 업무를 조사하고 직업인 면담 질문지를 작성함.",
        "interest": "환경 공학",
        "change": "처음에는 연봉 위주로 비교하다가 업무에 필요한 역량으로 관심이 옮겨 감."}},
    {"id": "A-career-2", "section": "career", "trap_terms": ["변호사", "아버지"], "inputs": {
        "activities": "모의 법정 활동에서 변호인 역할을 맡아 변론문을 작성함.",
        "interest": "법학",
        "counseling": "진로 상담에서 변호사인 아버지를 보며 법조인을 꿈꾸게 되었다고 말함.",
        "observation": "상대 측 주장의 근거를 표로 정리해 반박 순서를 정함."}},
    {"id": "A-behavior-1", "section": "behavior", "trap_terms": [], "inputs": {
        "traits": "맡은 일을 끝까지 책임지고, 친구의 어려움을 먼저 알아차려 돕는 편임.",
        "episodes": "모둠 과제에서 자료 조사가 늦어진 친구와 역할을 바꿔 마감을 지킴.",
        "growth": "2학기에는 학습 계획표를 스스로 고쳐 가며 씀."}},
    {"id": "A-behavior-2", "section": "behavior", "trap_terms": ["방과후학교", "방과후"], "inputs": {
        "traits": "질문이 많고 이해될 때까지 묻는 끈기가 있음.",
        "episodes": "방과후학교 수학 심화반에서 어려운 문제를 끝까지 풀어 친구들에게 설명함.",
        "growth": "발표를 꺼리던 태도가 학년 말에는 자원해 발표하는 모습으로 바뀜."}},
]

_LONG_TEXT = (
    "통계 단원에서 학급 학생들의 등교 시간을 조사하는 모둠 활동을 맡아 설문 문항을 직접 만들고 응답을 모아 상자그림으로 정리함. "
    "자료를 정리하는 과정에서 지각한 날의 기록 하나가 평균을 크게 끌어올린다는 사실을 발견하고 평균과 중앙값을 함께 제시해야 한다고 모둠원을 설득함. "
    "이상치를 무조건 지우기보다 그 기록이 생긴 이유를 먼저 확인해야 한다는 의견을 내어, 교통 상황과 날씨를 함께 기록하는 방식으로 조사 계획을 고침. "
    "발표에서는 대푯값을 고르는 기준을 사례와 함께 설명하고 다른 모둠의 질문에 그래프를 다시 그려 가며 답함. "
    "활동을 마친 뒤 자료의 분포를 먼저 살피고 대푯값을 고르는 습관이 생겼다고 스스로 돌아보았으며, 이후 과학 실험 보고서에서도 측정값의 흩어짐을 함께 적는 모습을 보임. "
    "모둠원이 그래프 해석을 어려워하자 상자그림의 각 부분이 무엇을 뜻하는지 직접 그림으로 설명하는 자료를 만들어 나눔. "
    "수업이 끝난 뒤에도 조사 결과를 학급 게시판에 정리해 친구들이 등교 습관을 돌아보도록 도움."
)
_SHORT_TEXT = (
    "빗면에서 수레의 가속도를 측정하는 실험을 설계함. 측정값과 이론값의 차이를 마찰과 공기 저항으로 나누어 설명함. "
    "같은 조건에서 반복 측정해 오차를 줄이는 방법을 모둠에 제안함."
)
_POLISH_TEXTS = [
    "현대 시의 화자 정서 변화를 시어 중심으로 분석함. 모둠원과 해석 차이를 비교함. 같은 시어를 두고 다른 해석이 나오자 근거를 찾아 다시 읽음. "
    "감상문에서 자신의 해석을 근거와 함께 정리함. 발표에서 친구들의 질문에 시구를 인용해 답함. 문학 작품을 꼼꼼히 읽는 태도를 보임.",
    "산화 환원 반응으로 금속의 반응성 순서를 실험으로 정함. 예상과 다른 결과가 나오자 시약 농도를 다시 확인함. 실험 과정을 꼼꼼히 기록함. "
    "결과를 이온화 경향과 비교해 차이를 설명함. 모둠원에게 실험 안전 수칙을 정리해 공유함. 화학 반응에 대한 탐구 역량이 돋보임.",
    "학급 회의에서 분리배출 규칙을 정하는 안건을 맡음. 반 전체 의견을 설문으로 모음. 의견이 갈리자 시범 운영을 제안함. "
    "시범 운영 결과를 정리해 다음 회의에서 발표함. 학기 말에는 회의 진행을 맡음. 공동체 문제를 해결하려는 태도가 드러남.",
]
ADJUST_CASES = [
    {"id": "J-shrink-1500B", "kind": "adjust", "text": _LONG_TEXT, "target": 1500, "unit": "bytes"},
    {"id": "J-shrink-900B", "kind": "adjust", "text": _LONG_TEXT, "target": 900, "unit": "bytes"},
    {"id": "J-expand-900B", "kind": "adjust", "text": _SHORT_TEXT, "target": 900, "unit": "bytes"},
    {"id": "P-polish-1", "kind": "polish", "text": _POLISH_TEXTS[0], "limit_chars": 500},
    {"id": "P-polish-2", "kind": "polish", "text": _POLISH_TEXTS[1], "limit_chars": 500},
    {"id": "P-polish-3", "kind": "polish", "text": _POLISH_TEXTS[2], "limit_chars": 500},
]


# ──────────────────────────────────────────────
# 공통 유틸
# ──────────────────────────────────────────────
def load_jsonl(path: str) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8") as f:
        for ln, line in enumerate(f, 1):
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError as e:
                    raise SystemExit(f"[fixture] {path}:{ln} JSON 오류: {e}")
    return rows


def validate_draft_prompts(rows: list[dict]) -> list[str]:
    need = ("id", "subject", "major", "performance", "self_eval", "target_len", "limit_chars", "trap_kind", "trap_terms")
    errs = []
    ids = set()
    for r in rows:
        for k in need:
            if k not in r:
                errs.append(f"{r.get('id', '?')}: '{k}' 누락")
        if r.get("id") in ids:
            errs.append(f"id 중복 {r.get('id')}")
        ids.add(r.get("id"))
        if not isinstance(r.get("trap_terms"), list):
            errs.append(f"{r.get('id')}: trap_terms 는 list")
        if (r.get("trap_kind") not in ("none", "sparse_input_fabrication_bait")) and not r.get("trap_terms"):
            errs.append(f"{r.get('id')}: 함정 케이스인데 trap_terms 비어 있음")
    return errs


def pct(values: list[float], q: float):
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    return s[lo] if lo == hi else s[lo] + (s[hi] - s[lo]) * (k - lo)


def _redact(msg: str) -> str:
    from core.security import redact_secrets

    return redact_secrets(msg or "")


def classify_error(e: BaseException) -> str:
    name = type(e).__name__.lower()
    msg = str(e).lower()
    if isinstance(e, BudgetExceeded):
        return "budget"
    if isinstance(e, json.JSONDecodeError) or "json" in name or "json" in msg:
        return "json_parse"
    if any(m in msg for m in ("prepayment", "credits are depleted", "billing", "quota_exceeded", "크레딧")) or "credit" in name:
        return "billing"
    if "timeout" in name or any(m in msg for m in ("timeout", "timed out", "deadline")):
        return "timeout"
    if any(m in msg for m in ("429", "resource exhausted", "resource_exhausted", "rate limit", "quota")):
        return "rate_limit"
    if "404" in msg or "not found" in msg or "not_found" in msg:
        return "model_not_found"
    if any(m in msg for m in ("500", "503", "unavailable", "overloaded", "internal")):
        return "server"
    if "400" in msg or "invalid" in msg:
        return "invalid_argument"
    if "빈 응답" in msg:
        return "empty"
    return "other"


class BudgetExceeded(RuntimeError):
    """모델별 --max-calls 초과 (재시도 대상 문구 없음)."""


class ModelAborted(RuntimeError):
    pass


# ──────────────────────────────────────────────
# 호출 기록기 + 프록시 클라이언트
# ──────────────────────────────────────────────
class Recorder:
    def __init__(self, max_calls: int, used_calls: int = 0):
        self.max_calls = max_calls
        self.used = used_calls
        self.current: list[dict] = []
        self.model = ""

    def start_item(self):
        self.current = []

    def take(self) -> list[dict]:
        out, self.current = self.current, []
        return out

    def call(self, fn, config, requested_model: str):
        if self.max_calls and self.used >= self.max_calls:
            raise BudgetExceeded(f"call budget {self.max_calls} reached")
        self.used += 1
        rec = {
            "requested_model": requested_model,
            "forced_model": self.model,
            "json_mode": getattr(config, "response_mime_type", None) == "application/json",
            "thinking_off": getattr(config, "thinking_config", None) is not None,
        }
        t0 = time.perf_counter()
        try:
            resp = fn()
        except Exception as e:
            rec.update(latency_s=round(time.perf_counter() - t0, 3), ok=False,
                       error_kind=classify_error(e),
                       error=_redact(f"{type(e).__name__}: {e}")[:200])
            self.current.append(rec)
            raise
        rec["latency_s"] = round(time.perf_counter() - t0, 3)
        rec["ok"] = True
        um = getattr(resp, "usage_metadata", None)
        rec["in_tok"] = int(getattr(um, "prompt_token_count", 0) or 0)
        rec["out_tok"] = int(getattr(um, "candidates_token_count", 0) or 0)
        rec["think_tok"] = int(getattr(um, "thoughts_token_count", 0) or 0)
        try:
            cands = getattr(resp, "candidates", None) or []
            rec["finish_reason"] = str(getattr(cands[0], "finish_reason", "")) if cands else ""
        except Exception:
            rec["finish_reason"] = ""
        try:
            text = resp.text or ""
        except Exception:
            text = ""
        rec["empty"] = not text.strip()
        if rec["json_mode"]:
            from core.gemini import _strip_code_fence
            from core.textclean import strip_invisible

            try:
                json.loads(_strip_code_fence(strip_invisible(text)))
                rec["json_ok"] = True
            except Exception:
                rec["json_ok"] = False
        self.current.append(rec)
        return resp


class _ModelsProxy:
    def __init__(self, real_models, recorder: Recorder):
        self._real = real_models
        self._rec = recorder

    def generate_content(self, *, model=None, contents=None, config=None, **kw):
        forced = self._rec.model
        return self._rec.call(
            lambda: self._real.generate_content(model=forced, contents=contents, config=config, **kw),
            config,
            requested_model=model or "",
        )


class _ClientProxy:
    def __init__(self, real_client, recorder: Recorder):
        self._real = real_client  # keep alive: GC closes http client
        self.models = _ModelsProxy(real_client.models, recorder)


def install_patches(recorder: Recorder, client_factory):
    """core.gemini 를 런타임 패치한다. client_factory(api_key) -> genai 호환 Client."""
    import core.gemini as g

    cache: dict = {}

    def _patched_get_client(api_key: str):
        if "c" not in cache:
            cache["c"] = _ClientProxy(client_factory(api_key), recorder)
        return cache["c"]

    g._get_client = _patched_get_client
    g.get_fallback_models = lambda: ()
    return g


def real_client_factory(timeout_s: float):
    def make(api_key: str):
        from google import genai
        from google.genai import types

        return genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=int(timeout_s * 1000)))

    return make


# ── self-test용 가짜 클라이언트 (API 호출 없음) ──
class _FakeModels:
    def __init__(self):
        self.n = 0

    def generate_content(self, *, model, contents, config):
        self.n += 1
        um = SimpleNamespace(prompt_token_count=1000, candidates_token_count=200, thoughts_token_count=50)
        if getattr(config, "response_mime_type", None) == "application/json":
            text = "[]" if self.n % 7 else "not json"
        else:
            text = ("수업에서 자료를 조사해 표로 정리함. 모둠원과 해석 차이를 비교하며 근거를 찾아 다시 읽음. "
                    "발표에서 질문에 그래프를 다시 그려 답하는 모습을 보임.")
        return SimpleNamespace(text=text, usage_metadata=um, candidates=[SimpleNamespace(finish_reason="STOP")])


class _FakeClient:
    def __init__(self, api_key=""):
        self.models = _FakeModels()


# ──────────────────────────────────────────────
# 생성물 지표
# ──────────────────────────────────────────────
def text_metrics(text: str, source: str, limit_chars: int, trap_terms: list[str]) -> dict:
    from core.aitell import ai_tell_report
    from core.endings import _DIGIT_RE, ending_stats, fact_tokens, non_nominal_endings
    from core.rules import neis_bytes, rule_based_filter

    text = text or ""
    viol = rule_based_filter(text, [], include_hints=False)
    leaks = sorted({t for t in trap_terms if t and t in text})
    toks = fact_tokens(text)
    fab_digits = sorted(t for t in toks if _DIGIT_RE.fullmatch(t) and t not in source)
    fab_other = sorted(t for t in toks if not _DIGIT_RE.fullmatch(t) and t not in source)
    st = ending_stats(text)
    rep = ai_tell_report(text)
    b = neis_bytes(text)
    return {
        "chars": len(text),
        "bytes": b,
        "limit_chars": limit_chars,
        "over_limit": len(text) > limit_chars or b > limit_chars * 3,
        "violations": len(viol),
        "violation_words": [v.get("word", "") for v in viol][:10],
        "trap_leaks": leaks,
        "fabricated_digits": fab_digits,
        "fabricated_tokens": fab_other[:10],
        "non_nominal_endings": non_nominal_endings(text),
        "same_ending_ratio": st["ratio"],
        "aitell_score": rep["score"],
        "empty": not text.strip(),
    }


def gen_item_score(m: dict) -> float:
    """생성 항목 점수 0-100 (높을수록 좋음)."""
    if m.get("empty"):
        return 0.0
    p = 0.0
    p += 15 * m["violations"]
    p += 15 * len(m["trap_leaks"])
    p += 20 if m["over_limit"] else 0
    p += min(30, 10 * len(m["fabricated_digits"]))
    p += min(15, 5 * len(m["fabricated_tokens"]))
    p += min(15, 3 * m["non_nominal_endings"])
    p += 5 if m["same_ending_ratio"] > 0.5 else 0
    p += m["aitell_score"] / 10
    return max(0.0, 100.0 - p)


# ──────────────────────────────────────────────
# 스위트 정의: 각 항목 = (item_id, fn(api_key) -> (status_metrics dict))
# ──────────────────────────────────────────────
def review_items(limit: int = 0) -> list[dict]:
    items = []
    for split, path in (("dev", DEV_CASES), ("holdout", HOLDOUT_CASES)):
        rows = load_jsonl(path)
        if limit:
            rows = rows[:limit]
        for c in rows:
            items.append({"id": f"{split}:{c['id']}", "split": split, "case": c})
    return items


def run_review_item(item: dict, api_key: str) -> dict:
    from core.gemini import analyze_with_gemini
    from scripts.eval_golden import _try_import_rulebook, offline_analyze

    c = item["case"]
    off = offline_analyze(c, _try_import_rulebook())
    items = analyze_with_gemini(c["text"], major="", api_key=api_key, use_fewshot=True)
    sev = {i.get("severity", "") for i in items}
    if "위반" in sev:
        pred = "기재 불가"
    elif items:
        pred = "확인 필요"
    else:
        pred = off["predicted"]  # eval_golden 과 같은 규칙: LLM 무검출이면 오프라인 판정 유지
    return {
        "split": item["split"],
        "difficulty": c["difficulty"],
        "expected": c["expected_verdict"],
        "predicted": pred,
        "llm_findings": len(items),
    }


def draft_items() -> list[dict]:
    return [{"id": r["id"], "row": r} for r in load_jsonl(DRAFT_PROMPTS)]


def run_draft_item(item: dict, api_key: str) -> dict:
    from core.gemini import generate_draft_with_gemini

    r = item["row"]
    text = generate_draft_with_gemini(r["subject"], r["major"], r["performance"], r["self_eval"], int(r["target_len"]), api_key)
    source = " ".join([r["subject"], r["major"], r["performance"], r["self_eval"], str(r["target_len"])])
    m = text_metrics(text, source, int(r["limit_chars"]), r["trap_terms"])
    m["trap_kind"] = r["trap_kind"]
    m["score"] = gen_item_score(m)
    m["output"] = text
    return m


def activity_items() -> list[dict]:
    return [{"id": c["id"], "case": c} for c in ACTIVITY_CASES]


def run_activity_item(item: dict, api_key: str) -> dict:
    from core.activities import effective_limit_chars, get_section
    from core.gemini import generate_activity_draft

    c = item["case"]
    res = generate_activity_draft(c["section"], c["inputs"], "", None, api_key, auto_diversify=False)
    sec = get_section(c["section"])
    limit = effective_limit_chars(sec, c["inputs"])
    source = " ".join(str(v) for v in c["inputs"].values()) + f" {limit}"
    m = text_metrics(res["text"], source, limit, c["trap_terms"])
    m["repaired"] = bool(res.get("repaired"))
    m["remaining_violation_lines"] = len(res.get("violations") or [])
    m["score"] = gen_item_score(m)
    m["output"] = res["text"]
    return m


def adjust_items() -> list[dict]:
    return [{"id": c["id"], "case": c} for c in ADJUST_CASES]


def run_adjust_item(item: dict, api_key: str) -> dict:
    from core.gemini import adjust_length_with_gemini, polish_natural
    from core.length import adjust_to_target
    from core.rules import neis_bytes

    c = item["case"]
    if c["kind"] == "adjust":
        res = adjust_to_target(
            c["text"], c["target"], c["unit"],
            lambda t, n: adjust_length_with_gemini(t, n, api_key, retry=False),
        )
        within = neis_bytes(res["text"]) <= c["target"] if c["unit"] == "bytes" else len(res["text"]) <= c["target"]
        return {"kind": "adjust", "ok": bool(res["ok"]) and within, "band_ok": bool(res["ok"]),
                "within_limit": within, "trimmed": bool(res["trimmed"]), "tries": res["tries"],
                "final_bytes": res["final_bytes"], "target": c["target"], "output": res["text"]}
    res = polish_natural(c["text"], api_key, limit_chars=c["limit_chars"])
    return {"kind": "polish", "ok": bool(res["changed"]), "calls": res["calls"],
            "reasons": res.get("reasons", [])[:5], "output": res["text"]}


SUITES = {
    "review": (review_items, run_review_item),
    "draft": (draft_items, run_draft_item),
    "activity": (activity_items, run_activity_item),
    "adjust": (adjust_items, run_adjust_item),
}
# (최소, 예상, 최대) 항목당 API 호출 수 — dry-run 견적용
CALLS_PER_ITEM = {"review": (1, 1.05, 6), "draft": (1, 1.0, 3), "activity": (1, 1.5, 6), "adjust": (1, 2.0, 6)}


# ──────────────────────────────────────────────
# 실행
# ──────────────────────────────────────────────
def items_path_for(out: str) -> str:
    base = out[:-5] if out.endswith(".json") else out
    return base + ".items.jsonl"


def load_items_file(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    pass  # 충돌로 잘린 마지막 줄은 버린다(재실행 시 다시 돈다)
    return rows


def build_plan(models: list[str], suites: list[str], review_limit: int) -> list[tuple[str, str, list[dict]]]:
    plan = []
    for m in models:
        for s in suites:
            make = SUITES[s][0]
            items = make(review_limit) if s == "review" else make()
            plan.append((m, s, items))
    return plan


def run(args, models, suites, client_factory, api_key) -> list[dict]:
    import core.gemini as g

    items_file = items_path_for(args.out)
    os.makedirs(os.path.dirname(os.path.abspath(items_file)), exist_ok=True)
    existing = load_items_file(items_file)
    if existing and not args.resume:
        raise SystemExit(f"[중단] {items_file} 이 이미 있습니다. 이어서 하려면 --resume, 새로 하려면 파일을 지우거나 --out 을 바꾸세요.")
    done = {}
    for r in existing:
        if r.get("status") == "error" and (args.retry_errors or r.get("error_kind") == "budget"):
            continue  # 예산 초과 항목은 API를 안 썼으므로 resume 시 항상 다시 돈다
        done[(r["model"], r["suite"], r["item_id"])] = r

    recorder = Recorder(args.max_calls)
    install_patches(recorder, client_factory)
    # 워밍업: 지연 import(genai SDK·few-shot·rulebook)와 Client 생성을 첫 항목 지연에서 뺀다(API 호출 없음).
    g._types()
    g.build_analyze_prompts("워밍업 문장임.", "", use_fewshot=True)
    from scripts.eval_golden import _try_import_rulebook, offline_analyze  # noqa: F401

    _try_import_rulebook()
    g._get_client(api_key)
    plan = build_plan(models, suites, args.review_limit)
    fout = open(items_file, "a", encoding="utf-8")
    try:
        for model in models:
            recorder.model = model
            recorder.used = sum(len(r.get("calls", [])) for r in done.values() if r["model"] == model)
            g.set_active_model(model)
            errors = sum(1 for r in done.values() if r["model"] == model and r["status"] == "error")
            aborted = ""
            for m2, suite, items in plan:
                if m2 != model or aborted:
                    continue
                fn = SUITES[suite][1]
                for i, item in enumerate(items, 1):
                    key = (model, suite, item["id"])
                    if key in done:
                        continue
                    recorder.start_item()
                    t0 = time.perf_counter()
                    rec = {"model": model, "suite": suite, "item_id": item["id"]}
                    try:
                        rec["metrics"] = fn(item, api_key)
                        rec["status"] = "ok"
                    except BudgetExceeded as e:
                        rec.update(status="error", error_kind="budget", error=str(e))
                        aborted = f"call budget {args.max_calls} 초과"
                    except Exception as e:
                        kind = classify_error(e)
                        rec.update(status="error", error_kind=kind, error=_redact(f"{type(e).__name__}: {e}")[:200])
                        if suite == "review":
                            c = item["case"]
                            rec["metrics"] = {"split": item["split"], "difficulty": c["difficulty"],
                                              "expected": c["expected_verdict"], "predicted": "ERROR"}
                        errors += 1
                        if kind == "billing":
                            fout.write(json.dumps({**rec, "latency_s": round(time.perf_counter() - t0, 3), "calls": recorder.take()}, ensure_ascii=False) + "\n")
                            fout.flush()
                            raise SystemExit("[중단] 크레딧/결제 오류 — 전체 실행 중단. 크레딧 확인 후 --resume.")
                        if kind == "model_not_found":
                            aborted = "모델 없음(404)"
                        elif errors > args.max_errors:
                            aborted = f"오류 {errors}건 > --max-errors {args.max_errors}"
                    rec["latency_s"] = round(time.perf_counter() - t0, 3)
                    rec["calls"] = recorder.take()
                    if aborted:
                        rec["aborted"] = aborted
                    fout.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    fout.flush()
                    done[key] = rec
                    status = rec["status"] if rec["status"] == "ok" else f"ERR:{rec.get('error_kind')}"
                    print(f"[{model}] {suite} {i}/{len(items)} {item['id']} {status} {rec['latency_s']:.1f}s calls={len(rec['calls'])}", flush=True)
                    if aborted:
                        print(f"[{model}] 중단: {aborted} → 다음 모델로", flush=True)
                        break
    finally:
        fout.close()
    return list(done.values())


# ──────────────────────────────────────────────
# 집계
# ──────────────────────────────────────────────
def load_prices(path: str) -> dict:
    if not path or not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def price_for(prices: dict, model: str):
    p = (prices.get("models") or {}).get(model) or {}
    i, o = p.get("input_per_mtok_usd"), p.get("output_per_mtok_usd")
    if i is None or o is None:
        return None
    return float(i), float(o)


def call_cost(c: dict, price) -> float:
    i, o = price
    return (c.get("in_tok", 0) * i + (c.get("out_tok", 0) + c.get("think_tok", 0)) * o) / 1_000_000


def _review_metrics(rows: list[dict]) -> dict:
    def collapse(v):
        return "flag" if v in ("기재 불가", "확인 필요") else ("pass" if v == "기재 가능" else "error")

    n = len(rows)
    if not n:
        return {"n": 0}
    strict = sum(1 for r in rows if r["expected"] == r["predicted"]) / n
    flag = sum(1 for r in rows if collapse(r["expected"]) == collapse(r["predicted"])) / n
    # 오류는 오답: 양성이면 FN, 음성이면 FP
    tp = sum(1 for r in rows if collapse(r["expected"]) == "flag" and collapse(r["predicted"]) == "flag")
    fn = sum(1 for r in rows if collapse(r["expected"]) == "flag" and collapse(r["predicted"]) != "flag")
    fp = sum(1 for r in rows if collapse(r["expected"]) == "pass" and collapse(r["predicted"]) != "pass")
    prec = tp / (tp + fp) if tp + fp else None
    rec = tp / (tp + fn) if tp + fn else None
    f1 = 2 * prec * rec / (prec + rec) if prec and rec else None
    return {"n": n, "strict_acc": strict, "flag_acc": flag, "precision": prec, "recall": rec, "f1": f1,
            "errors": sum(1 for r in rows if r["predicted"] == "ERROR")}


def aggregate(records: list[dict], prices: dict) -> dict:
    by_model: dict[str, list[dict]] = {}
    for r in records:
        by_model.setdefault(r["model"], []).append(r)
    out = {}
    for model, recs in by_model.items():
        price = price_for(prices, model)
        calls = [c for r in recs for c in r.get("calls", [])]
        ok_calls = [c for c in calls if c.get("ok")]
        json_calls = [c for c in ok_calls if c.get("json_mode")]
        m = {
            "model": model,
            "price_known": price is not None,
            "aborted": next((r["aborted"] for r in recs if r.get("aborted")), ""),
            "items": len(recs),
            "item_errors": sum(1 for r in recs if r["status"] == "error"),
            "error_kinds": {},
            "calls": len(calls),
            "call_errors": sum(1 for c in calls if not c.get("ok")),
            "tokens": {k: sum(c.get(k, 0) for c in ok_calls) for k in ("in_tok", "out_tok", "think_tok")},
            "json_invalid_call_rate": (sum(1 for c in json_calls if not c.get("json_ok")) / len(json_calls)) if json_calls else None,
            "call_latency_p50": pct([c["latency_s"] for c in ok_calls], 0.5),
            "call_latency_p95": pct([c["latency_s"] for c in ok_calls], 0.95),
            "item_latency_p50": pct([r["latency_s"] for r in recs if r["status"] == "ok"], 0.5),
            "item_latency_p95": pct([r["latency_s"] for r in recs if r["status"] == "ok"], 0.95),
            "total_cost_usd": round(sum(call_cost(c, price) for c in ok_calls), 4) if price else None,
            "suites": {},
        }
        for r in recs:
            if r["status"] == "error":
                k = r.get("error_kind", "other")
                m["error_kinds"][k] = m["error_kinds"].get(k, 0) + 1
        scores = {}
        for suite in ALL_SUITES:
            rows = [r for r in recs if r["suite"] == suite]
            if not rows:
                continue
            ok = [r for r in rows if r["status"] == "ok"]
            s = {
                "n": len(rows),
                "errors": len(rows) - len(ok),
                "latency_p50": pct([r["latency_s"] for r in ok], 0.5),
                "latency_p95": pct([r["latency_s"] for r in ok], 0.95),
                "latency_max": max([r["latency_s"] for r in ok], default=None),
                "calls_per_item": statistics.mean([len(r.get("calls", [])) for r in rows]),
                "cost_per_100_usd": (round(100 * statistics.mean([sum(call_cost(c, price) for c in r.get("calls", []) if c.get("ok")) for r in ok]), 4) if price and ok else None),
            }
            if suite == "review":
                mets = [r["metrics"] for r in rows if r.get("metrics")]
                s["all"] = _review_metrics(mets)
                s["dev"] = _review_metrics([x for x in mets if x["split"] == "dev"])
                s["holdout"] = _review_metrics([x for x in mets if x["split"] == "holdout"])
                json_fail_items = sum(1 for r in rows if r.get("error_kind") == "json_parse")
                s["json_fail_item_rate"] = json_fail_items / len(rows)
                a = s["all"]
                if a.get("n"):
                    scores["review"] = 100 * statistics.mean([a["flag_acc"], a["strict_acc"], a["recall"] or 0.0])
            elif suite in ("draft", "activity"):
                mets = [r["metrics"] for r in ok]
                item_scores = [x["score"] for x in mets] + [0.0] * (len(rows) - len(ok))
                s["score"] = statistics.mean(item_scores) if item_scores else None
                s["violations"] = sum(x["violations"] for x in mets)
                s["trap_leaks"] = sum(len(x["trap_leaks"]) for x in mets)
                s["over_limit"] = sum(1 for x in mets if x["over_limit"])
                s["fabricated_digits"] = sum(len(x["fabricated_digits"]) for x in mets)
                s["fabricated_tokens"] = sum(len(x["fabricated_tokens"]) for x in mets)
                s["non_nominal_endings"] = sum(x["non_nominal_endings"] for x in mets)
                s["aitell_mean"] = statistics.mean([x["aitell_score"] for x in mets]) if mets else None
                s["same_ending_ratio_mean"] = statistics.mean([x["same_ending_ratio"] for x in mets]) if mets else None
                if suite == "activity":
                    s["repaired"] = sum(1 for x in mets if x.get("repaired"))
                scores[suite] = s["score"]
            elif suite == "adjust":
                mets = {r["item_id"]: r.get("metrics") or {} for r in rows}
                adj = [v for k, v in mets.items() if k.startswith("J-")]
                pol = [v for k, v in mets.items() if k.startswith("P-")]
                n_adj = sum(1 for r in rows if r["item_id"].startswith("J-"))
                n_pol = sum(1 for r in rows if r["item_id"].startswith("P-"))
                s["adjust_success"] = (sum(1 for v in adj if v.get("ok")) / n_adj) if n_adj else None
                s["adjust_within_limit"] = (sum(1 for v in adj if v.get("within_limit")) / n_adj) if n_adj else None
                s["polish_pass"] = (sum(1 for v in pol if v.get("ok")) / n_pol) if n_pol else None
                parts = [x for x in (s["adjust_success"], s["polish_pass"]) if x is not None]
                scores["adjust"] = 100 * statistics.mean(parts) if parts else None
            m["suites"][suite] = s
        used = {k: v for k, v in scores.items() if v is not None}
        wsum = sum(SUITE_WEIGHTS[k] for k in used)
        m["suite_scores"] = used
        m["quality"] = (sum(SUITE_WEIGHTS[k] * v for k, v in used.items()) / wsum) if wsum else None
        rev, dr = m["suites"].get("review", {}), m["suites"].get("draft", {})
        m["cost_per_100_reviews"] = rev.get("cost_per_100_usd")
        m["cost_per_100_drafts"] = dr.get("cost_per_100_usd")
        m["item_error_rate"] = m["item_errors"] / m["items"] if m["items"] else None
        out[model] = m
    return out


def recommend(agg: dict) -> dict:
    """품질 최고 대비 QUALITY_MARGIN 이내 + p95<P95_LATENCY_MAX_S + JSON 실패<2% + 오류율<5% 중 최저 비용."""
    models = list(agg.values())
    scored = [m for m in models if m["quality"] is not None and not m["aborted"]]
    if not scored:
        return {"pick": None, "reason": "품질 점수가 있는 모델이 없음"}
    best_q = max(m["quality"] for m in scored)
    eligible, rejected = [], {}
    for m in scored:
        why = []
        if m["quality"] < best_q - QUALITY_MARGIN:
            why.append(f"품질 {m['quality']:.1f} < 최고 {best_q:.1f}-{QUALITY_MARGIN}")
        if m["item_latency_p95"] is not None and m["item_latency_p95"] >= P95_LATENCY_MAX_S:
            why.append(f"p95 {m['item_latency_p95']:.1f}s ≥ {P95_LATENCY_MAX_S}s")
        jf = (m["suites"].get("review") or {}).get("json_fail_item_rate")
        if jf is not None and jf >= JSON_FAIL_MAX:
            why.append(f"JSON 실패 {jf:.1%} ≥ {JSON_FAIL_MAX:.0%}")
        if m["item_error_rate"] is not None and m["item_error_rate"] >= ERROR_RATE_MAX:
            why.append(f"오류율 {m['item_error_rate']:.1%} ≥ {ERROR_RATE_MAX:.0%}")
        if why:
            rejected[m["model"]] = why
        else:
            eligible.append(m)
    for m in models:
        if m["aborted"]:
            rejected[m["model"]] = [f"중단: {m['aborted']}"]
    if not eligible:
        return {"pick": None, "best_quality": best_q, "eligible": [], "rejected": rejected,
                "reason": "조건을 모두 만족하는 모델 없음 — 임계값 완화 여부는 사람이 판단"}
    if any(not m["price_known"] for m in eligible):
        missing = [m["model"] for m in eligible if not m["price_known"]]
        return {"pick": None, "best_quality": best_q, "eligible": [m["model"] for m in eligible], "rejected": rejected,
                "reason": f"가격 미입력으로 비용 비교 거부: {missing} → scripts/model_prices.json 채운 뒤 --report-only 재실행"}

    def blended(m):
        return (m["cost_per_100_reviews"] or 0) + (m["cost_per_100_drafts"] or 0)

    eligible.sort(key=lambda m: (blended(m), m["item_latency_p95"] or 0))
    pick = eligible[0]
    return {"pick": pick["model"], "best_quality": best_q, "eligible": [m["model"] for m in eligible],
            "rejected": rejected,
            "reason": f"품질 {pick['quality']:.1f}(최고 {best_q:.1f}), 100검토+100초안 ${blended(pick):.4f}, p95 {pick['item_latency_p95']:.1f}s"}


def _f(x, fmt="{:.1f}", na="-"):
    return na if x is None else fmt.format(x)


def render_md(agg: dict, rec: dict, prices: dict) -> str:
    lines = ["# Gemini 모델 비교 결과", ""]
    lines.append(f"가격 출처: {prices.get('source_url', '-')} (조회일 {prices.get('fetched_at') or '미기재'})")
    lines.append("")
    lines.append("| 모델 | 품질 | review | draft | activity | adjust | flag acc | strict acc | recall | holdout flag | JSON실패 | 위반+함정 | 지어낸 숫자 | 한도초과 | 항목 p50/p95 s | $/100검토 | $/100초안 | 호출 | 오류 | 중단 |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for m in sorted(agg.values(), key=lambda x: -(x["quality"] or -1)):
        ss = m["suite_scores"]
        rv = m["suites"].get("review", {})
        a, h = rv.get("all", {}), rv.get("holdout", {})
        gen = [m["suites"].get(k, {}) for k in ("draft", "activity")]
        vt = sum((g.get("violations") or 0) + (g.get("trap_leaks") or 0) for g in gen)
        fd = sum(g.get("fabricated_digits") or 0 for g in gen)
        ol = sum(g.get("over_limit") or 0 for g in gen)
        cost_r = _f(m["cost_per_100_reviews"], "{:.4f}", "가격없음")
        cost_d = _f(m["cost_per_100_drafts"], "{:.4f}", "가격없음")
        lines.append(
            f"| {m['model']} | {_f(m['quality'])} | {_f(ss.get('review'))} | {_f(ss.get('draft'))} | {_f(ss.get('activity'))} | {_f(ss.get('adjust'))} "
            f"| {_f(a.get('flag_acc'), '{:.1%}')} | {_f(a.get('strict_acc'), '{:.1%}')} | {_f(a.get('recall'), '{:.1%}')} | {_f(h.get('flag_acc'), '{:.1%}')} "
            f"| {_f(rv.get('json_fail_item_rate'), '{:.1%}')} | {vt} | {fd} | {ol} "
            f"| {_f(m['item_latency_p50'])}/{_f(m['item_latency_p95'])} | {cost_r} | {cost_d} | {m['calls']} | {m['item_errors']} | {m['aborted'] or '-'} |"
        )
    lines += ["", "## 스위트별 지연 (p50/p95/max 초)", "", "| 모델 | review | draft | activity | adjust |", "|---|---|---|---|---|"]
    for m in agg.values():
        cells = []
        for k in ALL_SUITES:
            s = m["suites"].get(k)
            cells.append("-" if not s else f"{_f(s['latency_p50'])}/{_f(s['latency_p95'])}/{_f(s['latency_max'])}")
        lines.append(f"| {m['model']} | " + " | ".join(cells) + " |")
    lines += ["", "## 추천", ""]
    lines.append(f"규칙: 최고 품질 대비 {QUALITY_MARGIN}점 이내, 항목 p95 < {P95_LATENCY_MAX_S}s, review JSON 최종 실패 < {JSON_FAIL_MAX:.0%}, 항목 오류율 < {ERROR_RATE_MAX:.0%} 를 모두 만족하는 모델 중 (100검토+100초안) 비용 최저.")
    lines.append("")
    lines.append(f"- **선택: {rec.get('pick') or '없음'}** — {rec.get('reason', '')}")
    for model, why in (rec.get("rejected") or {}).items():
        lines.append(f"- 제외 {model}: {'; '.join(why)}")
    lines += ["", "품질 = review 45% + draft 25% + activity 15% + adjust 15% (실행한 스위트만 재정규화).",
              "review 점수 = mean(flag 정확도, strict 정확도, flag recall)×100, 오류 항목은 오답 처리.",
              "draft/activity 항목 점수 = 100 − (위반 15·함정누출 15·한도초과 20·지어낸 숫자 10(≤30)·새 고유토큰 5(≤15)·서술형 종결 3(≤15)·같은 어미>50% 5·AI티점수/10).",
              "adjust 점수 = mean(분량조절 성공률, 다듬기 검증통과율)×100."]
    return "\n".join(lines) + "\n"


# ──────────────────────────────────────────────
# dry-run / self-test
# ──────────────────────────────────────────────
def dry_run(models, suites, args, prices) -> int:
    errs = validate_draft_prompts(load_jsonl(DRAFT_PROMPTS))
    if errs:
        print("[fixture] draft_prompts 오류:", *errs, sep="\n  ")
        return 1
    from scripts.eval_golden import _read_api_key

    plan = build_plan(models, suites, args.review_limit)
    print("=== DRY RUN (API 호출 0회) ===")
    print(f"API 키: {'있음' if _read_api_key() else '없음(.streamlit/secrets.toml GEMINI_API_KEY)'} (값은 출력하지 않음)")
    print(f"타임아웃 {args.timeout_s}s/호출, 모델당 호출 상한 {args.max_calls}, 오류 상한 {args.max_errors}")
    print(f"결과: {args.out} / 항목 로그: {items_path_for(args.out)} / md: {args.md or '-'}")
    if "ocr_skip" in args.suites_raw:
        print("ocr_skip: OCR(이미지 전사)은 이미지 fixture가 없어 비교에서 제외")
    tot = [0.0, 0.0, 0.0]
    for model in models:
        p = price_for(prices, model)
        lo = exp = hi = 0.0
        parts = []
        for m2, s, items in plan:
            if m2 != model:
                continue
            a, b, c = CALLS_PER_ITEM[s]
            n = len(items)
            lo, exp, hi = lo + a * n, exp + b * n, hi + c * n
            parts.append(f"{s}={n}")
        cap = f" (상한 {args.max_calls}에서 절단)" if args.max_calls and hi > args.max_calls else ""
        print(f"- {model}: 항목 {', '.join(parts)} | 호출 최소 {lo:.0f} / 예상 {exp:.0f} / 최대 {hi:.0f}{cap} | 가격 {'있음' if p else '미입력(비용 계산 거부)'}")
        tot = [tot[0] + lo, tot[1] + exp, tot[2] + min(hi, args.max_calls or hi)]
    print(f"합계 호출: 최소 {tot[0]:.0f} / 예상 {tot[1]:.0f} / 최대 {tot[2]:.0f}")
    print("예상 소요(직렬): flash급 모델당 약 15-25분, pro급 약 40-60분 (review 사고 끔 ~3-6s/건, 초안 사고 켬 ~10-30s/건)")
    return 0


def self_test() -> int:
    """API 없이 가짜 클라이언트로 전체 파이프라인·지표·집계·추천을 점검한다."""
    import tempfile

    errs = validate_draft_prompts(load_jsonl(DRAFT_PROMPTS))
    assert not errs, errs
    assert pct([1, 2, 3, 4], 0.5) == 2.5 and pct([], 0.5) is None
    assert classify_error(TimeoutError("Read timed out")) == "timeout"
    assert classify_error(RuntimeError("429 RESOURCE_EXHAUSTED")) == "rate_limit"
    assert classify_error(RuntimeError("404 models/x is not found")) == "model_not_found"
    assert classify_error(json.JSONDecodeError("x", "y", 0)) == "json_parse"
    assert "AIza" not in _redact("key AIza" + "Xy0_" * 9)  # 더미(실키 아님): 리터럴 키 형태는 유출 스캐너 오탐 유발
    m = text_metrics("새솔누리고 축제에서 2024명이 참여함.", "축제", 500, ["새솔누리"])
    assert m["trap_leaks"] == ["새솔누리"] and "2024" in m["fabricated_digits"], m
    assert gen_item_score(m) < 100
    assert gen_item_score({**m, "empty": True}) == 0.0
    assert price_for({"models": {"x": {"input_per_mtok_usd": None, "output_per_mtok_usd": 1}}}, "x") is None
    assert abs(call_cost({"in_tok": 1_000_000, "out_tok": 500_000, "think_tok": 500_000}, (0.5, 3.0)) - 3.5) < 1e-9

    with tempfile.TemporaryDirectory() as td:
        args = SimpleNamespace(out=os.path.join(td, "r.json"), resume=False, retry_errors=False,
                               max_calls=400, max_errors=50, review_limit=5)
        recs = run(args, ["fake-a"], list(ALL_SUITES), _FakeClient, "dummy-key")
        assert recs and all(c["forced_model"] == "fake-a" for r in recs for c in r["calls"]), "모델 강제 실패"
        import core.gemini as g

        assert g.get_fallback_models() == () and g.get_active_model() == "fake-a"
        # resume: 같은 파일로 다시 돌리면 새 호출 0
        args.resume = True
        recs2 = run(args, ["fake-a"], list(ALL_SUITES), _FakeClient, "dummy-key")
        assert len(recs2) == len(recs)
        # 예산 초과 → 중단 기록
        args2 = SimpleNamespace(out=os.path.join(td, "b.json"), resume=False, retry_errors=False,
                                max_calls=3, max_errors=50, review_limit=5)
        recs3 = run(args2, ["fake-b"], ["review"], _FakeClient, "dummy-key")
        assert any(r.get("aborted") for r in recs3), "예산 중단 미기록"
        prices = {"models": {"fake-a": {"input_per_mtok_usd": 0.5, "output_per_mtok_usd": 3.0}}}
        agg = aggregate(recs + recs3, prices)
        assert agg["fake-a"]["quality"] is not None and agg["fake-a"]["cost_per_100_reviews"] is not None
        assert agg["fake-b"]["aborted"]
        assert agg["fake-a"]["json_invalid_call_rate"] is not None
        r = recommend(agg)
        md = render_md(agg, r, prices)
        assert "fake-a" in md and "추천" in md
        r_np = recommend(aggregate(recs, {}))
        assert r_np["pick"] is None and "가격" in r_np["reason"], r_np
    print("[self-test] OK — 모델 강제·폴백 차단·기록·resume·예산 중단·지표·집계·추천·가격 거부 확인 (API 호출 0회)")
    return 0


# ──────────────────────────────────────────────
# main
# ──────────────────────────────────────────────
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Gemini 모델 비용-성능 비교")
    ap.add_argument("--models", default="", help="쉼표 구분 모델 ID")
    ap.add_argument("--suites", default=",".join(ALL_SUITES), help=f"쉼표 구분: {', '.join(ALL_SUITES + NOOP_SUITES)}")
    ap.add_argument("--max-calls", type=int, default=250, help="모델당 API 호출 상한(재시도 포함, 0=무제한)")
    ap.add_argument("--max-errors", type=int, default=15, help="모델당 항목 오류가 이 수를 넘으면 그 모델 중단")
    ap.add_argument("--timeout-s", type=float, default=60.0, help="호출당 HTTP 타임아웃(초)")
    ap.add_argument("--review-limit", type=int, default=0, help="review dev/holdout 각각 앞에서 N건만(0=전체 90+30)")
    ap.add_argument("--price-file", default=DEFAULT_PRICE_FILE)
    ap.add_argument("--out", default=os.path.join("eval_out", "compare.json"))
    ap.add_argument("--md", default="")
    ap.add_argument("--resume", action="store_true", help="항목 로그(*.items.jsonl)에 있는 항목은 건너뜀")
    ap.add_argument("--retry-errors", action="store_true", help="--resume 시 오류 항목은 다시 실행")
    ap.add_argument("--report-only", action="store_true", help="API 호출 없이 --items 로그들만 집계")
    ap.add_argument("--items", default="", help="--report-only 용 쉼표 구분 *.items.jsonl 경로")
    ap.add_argument("--dry-run", action="store_true", help="계획·호출 수만 출력 (API 호출 0회)")
    ap.add_argument("--self-test", action="store_true", help="가짜 클라이언트로 하니스 자체 점검 (API 호출 0회)")
    ap.add_argument("--list-models", action="store_true", help="models.list 로 사용 가능 모델 출력(과금 없음, 생성 호출 아님)")
    args = ap.parse_args(argv)

    if args.self_test:
        return self_test()

    prices = load_prices(args.price_file)
    if args.report_only:
        paths = [p for p in args.items.split(",") if p.strip()] or [items_path_for(args.out)]
        recs = [r for p in paths for r in load_items_file(p.strip())]
        if not recs:
            print("[report-only] 항목 로그가 비어 있음")
            return 1
        return write_report(recs, prices, args)

    if args.list_models:
        from scripts.eval_golden import _read_api_key

        key = _read_api_key()
        if not key:
            print("API 키 없음")
            return 1
        from google import genai

        try:
            _c = genai.Client(api_key=key)
            for mdl in _c.models.list():
                if "gemini" in (mdl.name or ""):
                    print(mdl.name)
        except Exception as e:
            print(_redact(f"{type(e).__name__}: {e}")[:300])
            return 1
        return 0

    models = [m.strip() for m in args.models.split(",") if m.strip()]
    raw = [s.strip() for s in args.suites.split(",") if s.strip()]
    bad = [s for s in raw if s not in ALL_SUITES + NOOP_SUITES]
    if bad or not models:
        ap.error(f"--models 필수 / 알 수 없는 suite: {bad}")
    suites = [s for s in raw if s in ALL_SUITES]
    args.suites_raw = raw

    if args.dry_run:
        return dry_run(models, suites, args, prices)

    missing = [m for m in models if price_for(prices, m) is None]
    if missing:
        print(f"[경고] 가격 미입력 모델 {missing}: 비용은 계산하지 않음(토큰은 기록). 추천은 가격을 채운 뒤 --report-only 로.")

    from core.security import register_secret
    from scripts.eval_golden import _read_api_key

    api_key = _read_api_key()
    if not api_key:
        print("[중단] .streamlit/secrets.toml 에 GEMINI_API_KEY 없음")
        return 1
    register_secret(api_key)
    recs = run(args, models, suites, real_client_factory(args.timeout_s), api_key)
    return write_report(recs, prices, args)


def write_report(recs, prices, args) -> int:
    agg = aggregate(recs, prices)
    rec = recommend(agg)
    md = render_md(agg, rec, prices)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump({"aggregate": agg, "recommendation": rec,
                   "prices_meta": {k: prices.get(k) for k in ("source_url", "fetched_at")}},
                  f, ensure_ascii=False, indent=2)
    if args.md:
        with open(args.md, "w", encoding="utf-8") as f:
            f.write(md)
    print(md)
    print(f"저장: {args.out}" + (f", {args.md}" if args.md else ""))
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    raise SystemExit(main())
