# -*- coding: utf-8 -*-
"""Gemini 클라이언트 어댑터 + 프롬프트 + LLM 호출 로직 (검토/수정/품질/초안/교정/분량)."""

import hashlib
import json
import random
import re
import threading
import time

from core.aitell import HUMANIZE_RULES, ai_tell_report
from core.masking import apply_mask, remove_mask
from core.review import merge_findings, rule_findings_for_review, unmask_findings
from core.rules import HINT_TO_CATEGORY, neis_bytes, rule_based_filter
from core.security import sanitize_exception
from core.textclean import clean_ai_text, strip_invisible


# google-genai SDK는 import에 수 초가 걸리므로(첫 화면 지연) 처음 호출할 때 불러온다.
# 모듈 속성 gemini.genai / gemini.genai_types 접근도 지연 import로 그대로 동작한다(PEP 562).
def _genai():
    from google import genai

    return genai


def _types():
    from google.genai import types

    return types


def __getattr__(name: str):
    if name == "genai":
        return _genai()
    if name == "genai_types":
        return _types()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# genai.Client 생성은 SSL 컨텍스트 로드로 느리다 → API 키별로 하나를 재사용한다.
# 캐시 키는 키 원문 대신 SHA-256 해시를 쓴다(메모리 덤프·repr에 키가 드러나지 않게).
# Client 클래스 자체도 키에 넣어, 테스트가 Client를 바꿔 끼우면 새로 만든다.
_CLIENT_CACHE: dict[tuple, object] = {}
_CLIENT_LOCK = threading.Lock()
_CLIENT_CACHE_MAX = 4


def _get_client(api_key: str):
    client_cls = _genai().Client
    cache_key = (client_cls, hashlib.sha256((api_key or "").encode("utf-8")).hexdigest())
    with _CLIENT_LOCK:
        client = _CLIENT_CACHE.get(cache_key)
        if client is None:
            if len(_CLIENT_CACHE) >= _CLIENT_CACHE_MAX:
                _CLIENT_CACHE.clear()
            client = client_cls(api_key=api_key)
            _CLIENT_CACHE[cache_key] = client
        return client


def clear_client_cache() -> None:
    """재사용 중인 Gemini Client를 모두 버린다 (테스트·키 교체용)."""
    with _CLIENT_LOCK:
        _CLIENT_CACHE.clear()

MODEL_CHOICES = {
    "균형 (3.6 Flash — 권장)": "gemini-3.6-flash",
    "품질 우선 (3.8 Flash — 최고 품질·느림)": "gemini-3.8-flash",
    "속도·저가 우선 (3.1 Flash-Lite — 최속)": "gemini-3.1-flash-lite",
    "이전 기본 (3.0 Flash)": "gemini-3-flash-preview",
}
DEFAULT_MODEL = "gemini-3.6-flash"
_FALLBACK_ORDER = ("gemini-3.6-flash", "gemini-3-flash-preview", "gemini-flash-latest", "gemini-flash-lite-latest")

_active_model = DEFAULT_MODEL


def set_active_model(name: str) -> None:
    global _active_model
    _active_model = name


def get_active_model() -> str:
    return _active_model


def get_fallback_models() -> tuple[str, ...]:
    """활성 모델을 제외한 폴백 순서."""
    return tuple(m for m in _FALLBACK_ORDER if m != get_active_model())


# ──────────────────────────────────────────────
# Gemini 클라이언트 어댑터 + 호출 재시도 래퍼
# ──────────────────────────────────────────────
class _GeminiModel:
    """google-genai Client를 감싸 기존 .generate_content(prompt) 인터페이스를 유지한다."""

    def __init__(self, api_key: str, system_instruction: str, config: dict):
        self._client = _get_client(api_key)
        self._system_instruction = system_instruction
        self._config_kwargs = dict(config)
        self._config = _types().GenerateContentConfig(
            system_instruction=system_instruction, **config
        )

    def _config_without_thinking_config(self):
        """thinking_config를 뺀 동일 설정 (사고 끄기를 거부하는 모델용 폴백)."""
        kwargs = {k: v for k, v in self._config_kwargs.items() if k != "thinking_config"}
        return _types().GenerateContentConfig(
            system_instruction=self._system_instruction, **kwargs
        )

    def generate_content(self, prompt: "str | list", model_name: str | None = None):
        # prompt는 문자열 또는 [Part(이미지/PDF)..., 지시문 문자열] 리스트 (contents= 그대로 전달)
        try:
            return self._client.models.generate_content(
                model=model_name or get_active_model(),
                contents=prompt,
                config=self._config,
            )
        except Exception as e:
            # 일부 모델은 thinking_budget=0을 거부한다. 그 경우에만 사고 설정을 빼고 1회 재시도.
            if "thinking" not in str(e).lower():
                raise
            return self._client.models.generate_content(
                model=model_name or get_active_model(),
                contents=prompt,
                config=self._config_without_thinking_config(),
            )


# 사고(thinking) 사용 규칙:
# 검출·교정처럼 답이 정해진 작업은 사고를 끄고(속도·비용 이득, 품질 동일),
# 문장을 새로 쓰거나 평가하는 작업은 켠 채로 둔다.
def _make_model(
    api_key: str,
    system_instruction: str,
    temperature: float,
    json_mode: bool = False,
    *,
    thinking: bool = True,
) -> _GeminiModel:
    config: dict = {"temperature": temperature}
    if json_mode:
        config["response_mime_type"] = "application/json"
    if not thinking:
        config["thinking_config"] = _types().ThinkingConfig(thinking_budget=0)
    return _GeminiModel(api_key, system_instruction, config)



_RETRYABLE_MARKERS = (
    "429", "500", "503", "quota", "rate limit", "resource exhausted",
    "deadline", "timeout", "timed out", "unavailable", "internal error",
    "overloaded", "connection",
)


def _is_retryable_error(e: Exception) -> bool:
    msg = str(e).lower()
    if _is_billing_error(e):
        return False  # 크레딧 소진·결제 문제는 재시도해도 회복되지 않는다
    return any(m in msg for m in _RETRYABLE_MARKERS)


# 크레딧 소진·결제 관련 오류를 나타내는 문구 (일시적 rate limit과 구분).
_BILLING_MARKERS = ("prepayment", "credits are depleted", "billing", "quota_exceeded")


def _is_billing_error(e: Exception) -> bool:
    msg = str(e).lower()
    return any(m in msg for m in _BILLING_MARKERS)


class GeminiCreditError(RuntimeError):
    """API 키의 크레딧이 소진되었거나 결제 문제로 호출이 막힌 경우."""


_CREDIT_MESSAGE = (
    "Gemini API 사용 크레딧이 모두 소진되었거나 결제가 중단되었습니다. "
    "Google AI Studio(ai.studio/projects)에서 크레딧을 충전하거나 "
    "다른 API 키로 교체한 뒤 다시 시도해 주세요."
)


def _gemini_text(model, prompt: str, max_attempts: int = 3) -> str:
    """generate_content를 재시도(지수 백오프)와 함께 호출하고 본문 텍스트를 반환한다.

    모든 응답에서 보이지 않는 서식·제어 유니코드(제로폭·양방향 제어·태그 문자 등)를 지운다
    (core.textclean.strip_invisible — 보이는 글자는 바꾸지 않아 JSON·전사 경로에도 안전).
    """
    last_error: Exception | None = None
    for attempt in range(max_attempts):
        try:
            response = model.generate_content(prompt)
            text = strip_invisible(response.text or "").strip()
            if not text:
                raise ValueError("Gemini가 빈 응답을 반환했습니다.")
            return text
        except Exception as e:
            last_error = e
            # 크레딧 소진은 재시도·폴백이 무의미하므로 즉시 친절한 메시지로 중단한다.
            if _is_billing_error(e):
                raise GeminiCreditError(_CREDIT_MESSAGE) from e
            empty = isinstance(e, ValueError) and "빈 응답" in str(e)
            if attempt == max_attempts - 1:
                if _is_retryable_error(e):
                    for fallback_model in get_fallback_models():
                        try:
                            response = model.generate_content(prompt, model_name=fallback_model)
                            text = strip_invisible(response.text or "").strip()
                            if text:
                                return text
                        except Exception:
                            pass
                # 원본 예외 유형은 유지하고 메시지의 키·토큰만 가린다
                raise sanitize_exception(e)
            if not (empty or _is_retryable_error(e)):
                raise sanitize_exception(e)
            time.sleep(2 * (2**attempt) + random.random())
    raise last_error  # pragma: no cover — 위에서 항상 raise됨


def _strip_code_fence(raw: str) -> str:
    return re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.MULTILINE).strip()


def _gemini_json(model, prompt: str, parse_attempts: int = 2):
    """JSON 응답을 기대하는 호출. 파싱 실패 시 전체 호출을 1회 더 재시도한다."""
    for attempt in range(parse_attempts):
        raw = _strip_code_fence(_gemini_text(model, prompt))
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            if attempt == parse_attempts - 1:
                raise


# ──────────────────────────────────────────────
# Gemini 문맥 심사 (LLM-as-a-Judge)
# ──────────────────────────────────────────────
SYSTEM_PROMPT = """너는 교육부 '학교생활기록부 기재요령'을 완벽하게 숙지한 심사관이다.
주어진 생기부 텍스트에서 아래 9가지 기준에 해당하는 '기재 금지 표현'을 모두 찾아라.

[심사 기준]
1. 상업적 명칭/특정 브랜드
   (예: 구글, 네이버, 삼성, 카카오, 유튜브, 오픈AI, 마이크로소프트, 패들렛, 줌, 챗GPT 등)
2. 교외상/교외 대회 수상 실적 (경시대회·올림피아드·공모전·콘테스트 참여 및 성적 포함)
3. 특정 대학/기관/강사명
   - 기관명 예시: 유네스코, OECD, UN, IMF, 통계청, 세계보건기구(WHO), 세계경제포럼 등
   - 단, 교육관련기관(교육부·교육청·교육지원청 및 그 직속기관)은 예외로 위반이 아니다.
4. 부모의 직업/사회적 지위를 암시하는 표현
5. 해외 활동 (어학연수, 해외 봉사, 해외 캠프·탐방, 교환학생 파견 등)
6. 논문/출판/특허 실적 (논문 투고·등재·게재, 도서 출간, 지식재산권 출원·등록)
7. 장학생/장학금 관련 내용
8. 재학 중인 학교 명칭
9. K-MOOC/MOOC/KOCW, 방과후학교 활동, 연구보고서(소논문) 실적(제목·연구주제·참여인원·소요시간) 언급
   - '소논문'이라는 단어가 전혀 등장하지 않아도, 특정 연구·탐구 활동의 제목(연구주제)을
     참여 인원 수 및/또는 소요 시간과 함께 구체적으로 명시하면 소논문 실적 기재로 보아
     이 기준의 위반으로 판단하라. 키워드 유무가 아니라 서술 내용으로 판단한다.
   - 단, 수학과제 탐구/사회문제 탐구/융합과학 탐구/과학과제 연구/사회과제 연구/윤리문제 탐구
     과목에서 실적을 제외한 특기사항 서술 자체는 위반이 아님에 유의한다.

[판단 원칙]
- 애매한 경우 놓치지 말고 최소 "주의"로 표시하라. 과소탐지보다 과탐지가 안전하다.
- 대회 명칭을 "행사", "프로그램", "활동" 등으로 바꿔 쓴 편법 기재도 실질적으로 대회 참여·수상을
  드러내면 위반으로 탐지하라.
- 공인어학시험·인증시험 성적, 모의고사 성적, 각종 점수·등급·석차도 기재 금지 대상이다.
- 문장만으로 위반 여부를 가를 수 없고 학교·교사가 사실관계를 확인해야 하는 경우(대회인지 수업
  활동인지, 방과후학교인지 정규 수업인지, 교외 활동인지 등)는 "주의"로 두고 reason에 무엇을
  확인해야 하는지 적는다. 명백한 위반만 "위반"으로 둔다.

[우회·변형 표현 판단 지침 — 키워드가 없어도 내용으로 판단]
- 특허: '특허 출원', '특허를 출원함', '특허 등록을 마침'처럼 띄어 쓰거나 조사를 넣어도 출원·등록 사실이면 위반.
- 부모 직업: '의사 어머니', '변호사 삼촌'처럼 조사 없이 붙은 직업명, '법조계에 계신 아버지',
  '가게를 경영하시는 아버지'처럼 분야·직장으로 돌려 말한 것도 직종·지위 암시로 위반.
  '부모의 직업 분포 통계'처럼 일반 주제로 다룬 것은 위반 아님.
- 대회 우회: '본선 진출', '예선 통과', '결선 무대', '우수 팀 선정', '전국 규모 토론 무대'는 대회 참여를
  드러내면 위반, 대회인지 불분명하면 "주의". 교내대회 '준비 과정'만 적어도 대회 참여 사실이 드러나면 위반.
- 자격 취득: 자격증 이름 없이 '국가기술자격 취득 과정', '필기 합격 후 실기 응시'처럼 취득·합격을 서술해도 위반.
  인증시험 성격이 불분명하면 "주의".
- 대학명: 'OO의대', 'OO과기대', 'OO대 교수', 이니셜 'A대'처럼 줄이거나 합성한 대학명도 위반.
  '희망 대학', '지역 대학'처럼 특정하지 않는 일반어는 위반 아님.
- 소논문 실적: '소논문' 단어가 없어도 연구 제목(주제)과 참여 인원·기간을 함께 적으면 위반.
- 축제명: 따옴표로 묶은 고유 축제·행사명('OO제', 'OO 한마당')은 학교 식별 정보로 위반.
  이름 없는 '학교 축제'는 위반 아님이나 수업 외 활동이라 "주의".
- 교외상: '구청장 표창', '시장 명의 상장', '공로패'처럼 교외 기관장·단체가 준 상은 위반.
- 인증시험: '한자 급수 시험', 'N급 합격', '검정 시험'처럼 급수·검정 시험 참여·합격은 위반.
- 장학: '장학 혜택', '등록금 감면 혜택을 받음'처럼 장학 수혜를 돌려 말해도 위반. 수업 주제로서 장학 제도 토론은 아님.
- 출간: '집필한 책이 서점에 유통됨', '출판되어 판매됨'는 도서 출간 사실로 위반.
  수업 시간에 함께 만든 학급 문집·학급 신문·모둠 책은 출간 실적이 아니므로 위반 아님.
- 해외: '해외 교육 나눔', '현지 봉사', '홈스테이'처럼 단어를 바꾼 해외 활동도 위반.
- 기관명: '바다숲해양연구소'처럼 지명·분야를 붙여 합성한 고유 기관명도 위반(교육관련기관은 예외).
- 강사명: '초빙 강사 OOO 박사님', 'OOO 교수님'처럼 실명이 드러나면 위반. 성명 없는 '외부 강사'는 위반 아님.
- 도서명(『』《》<>〈〉) 안의 상호·대학·기관명은 독서 기록으로 허용 — 위반으로 내지 않는다.

[출력 규칙 - 반드시 준수]
- 결과는 반드시 JSON 배열(List of Dicts)로만 반환한다. 다른 설명 문장을 절대 붙이지 않는다.
- 각 항목은 다음 6개의 키를 반드시 포함한다:
  "word": 원문에서 발견된 표현 그대로 (원문 텍스트와 완전히 동일한 문자열)
  "reason": 위반 사유 (위 9가지 기준 중 해당 항목)
  "basis": 해당 위반이 근거하는 기재요령 심사 기준(위 9가지 중 해당 항목명)을 짧게.
           끝에 근거 쪽수를 괄호로 붙인다 — 1~8번 기준은 "(2026 기재요령 p.18-19)",
           9번 기준은 "(2026 기재요령 p.118·149)". 그 밖의 쪽수는 지어내지 않는다.
  "severity": "위반"(명백한 기재 금지) 또는 "주의"(맥락상 문제 소지)
  "suggestion_1": 학생의 희망 진로와 연결한 대체 표현 1
  "suggestion_2": 학생의 희망 진로와 연결한 대체 표현 2
- 위반 사항이 없으면 빈 배열 []을 반환한다.

[출력 예시]
[{"word": "의사인 아버지", "reason": "부모의 직업 암시", "basis": "부모의 직업/사회적 지위 암시 표현 (2026 기재요령 p.18-19)", "severity": "위반", "suggestion_1": "가족의 헌신을 보며", "suggestion_2": "생명 존중의 가치를 배우며"}]
"""


# few-shot·조항 발췌 사용 시 SYSTEM_PROMPT 뒤에 붙는 근거 인용 규칙 (판단 원칙은 그대로)
CITED_RULE_APPENDIX = """
[근거 인용 규칙 - 반드시 준수]
- 각 항목에 7번째 키 "cited_rule"을 추가한다: 사용자 메시지의 [기재요령 조항 발췌]에 있는
  rule_id 중 하나를 그대로 적는다(예: "parent_status"). 발췌에 없는 조항·쪽수를 지어내지 않는다.
- 근거 조항을 고를 수 없을 만큼 애매하면 "severity"를 "주의"로 둔다.
- [판단 참고 예시]는 판단 기준만 참고하고, 예시 문장의 표현을 결과에 넣지 않는다.
"""
FEWSHOT_K = 6
UNVERIFIED_NOTE = "근거 미확인"


def build_analyze_prompts(
    text: str, major: str, use_fewshot: bool = True, rule_findings=None
) -> tuple[str, str]:
    """(system_prompt, user_prompt) 조립 (순수 함수). use_fewshot=False면 기존과 동일.

    rule_findings: 같은 text에 대한 rule_based_filter(text) 결과(사용자 금칙어 없이).
    주어지면 다시 계산하지 않는다(review_text의 중복 규칙 검사 제거용).
    """
    user_prompt = (
        f"[학생의 희망 진로/학과]\n{major if major.strip() else '미입력'}\n\n"
        f"[심사 대상 생기부 텍스트]\n{text}\n\n"
        "위 텍스트를 심사하여 JSON 배열로만 답하라."
    )
    if not use_fewshot:
        return SYSTEM_PROMPT, user_prompt
    from core.fewshot import format_fewshot_block, rulebook_excerpt, select_fewshots

    if rule_findings is None:
        rule_findings = rule_based_filter(text)
    hints = {
        HINT_TO_CATEGORY.get(f.get("rule_id"), f.get("rule_id")) for f in rule_findings
    }
    shots = select_fewshots(text, k=FEWSHOT_K, hint_categories=hints)
    user_prompt = (
        f"{rulebook_excerpt()}\n\n{format_fewshot_block(shots)}\n\n{user_prompt}"
    )
    return SYSTEM_PROMPT + CITED_RULE_APPENDIX, user_prompt


def _validate_cited_rule(entry: dict, item: dict) -> None:
    """cited_rule이 rulebook에 있는지 확인. 없거나 형식 불량이면 '주의'로 낮추고 note 표기."""
    from core.fewshot import resolve_cited_rule

    raw = item.get("cited_rule")
    rid, status = resolve_cited_rule(raw)
    entry["cited_rule"] = raw.strip() if isinstance(raw, str) else ""
    entry["cited_rule_status"] = status
    if rid:
        entry["rule_id"] = rid
        entry["note"] = ""
    else:
        entry["severity"] = "주의"
        entry["note"] = UNVERIFIED_NOTE


def analyze_with_gemini(
    text: str, major: str, api_key: str, use_fewshot: bool = True, rule_findings=None
) -> list[dict]:
    """전체 텍스트와 희망 진로를 Gemini에 전달하여 위반 표현 목록(JSON)을 받아온다.

    use_fewshot=True(기본): few-shot 예시와 기재요령 조항 발췌를 주입하고, 응답의
    cited_rule이 rulebook에 실제로 있는지 검증한다(키 추가만, 기존 키 유지).
    use_fewshot=False: 기존 프롬프트·반환 형식 그대로.
    """
    system_prompt, user_prompt = build_analyze_prompts(
        text, major, use_fewshot, rule_findings=rule_findings
    )
    model = _make_model(
        api_key, system_prompt, temperature=0.2, json_mode=True, thinking=False
    )

    parsed = _gemini_json(model, user_prompt)
    if not isinstance(parsed, list):
        raise ValueError("Gemini 응답이 JSON 배열 형식이 아닙니다.")

    results = []
    for item in parsed:
        if isinstance(item, dict) and item.get("word"):
            entry = {
                "word": str(item.get("word", "")).strip(),
                "reason": str(item.get("reason", "")).strip(),
                "basis": str(item.get("basis", "")).strip(),
                "severity": str(item.get("severity", "위반")).strip() or "위반",
                "suggestion_1": str(item.get("suggestion_1", "")).strip(),
                "suggestion_2": str(item.get("suggestion_2", "")).strip(),
            }
            if use_fewshot:
                _validate_cited_rule(entry, item)
            if _only_in_book_titles(text, entry):
                continue
            results.append(entry)
    return results


_BOOK_TITLE_RULES = ("brand", "university_name", "institution")


def _only_in_book_titles(text: str, entry: dict) -> bool:
    """상호·대학·기관명 지적이 원문의 도서명 표기(『』《》<>〈〉) 안에서만 나오면 True (허용 예외)."""
    from core.rulebook import inside_book_title, rule_id_for_finding

    if rule_id_for_finding(entry) not in _BOOK_TITLE_RULES:
        return False
    word = entry.get("word", "")
    positions = [m.start() for m in re.finditer(re.escape(word), text or "")] if word else []
    return bool(positions) and all(
        inside_book_title(text, p, p + len(word)) for p in positions
    )


def review_text(text: str, major: str, api_key: str, custom_words: list[str]) -> list[dict]:
    """규칙 기반 + Gemini 심사를 실행하고 병합된 위반 목록을 반환한다."""
    raw_rules = rule_based_filter(text, custom_words)
    # 사용자 금칙어가 없으면 few-shot 힌트용 rule_based_filter(text) 결과와 똑같으므로 재사용한다.
    # (금칙어가 있으면 seen·spans가 달라 힌트 집합이 바뀔 수 있어 따로 계산한다.)
    has_custom = any((w or "").strip() for w in (custom_words or []))
    gemini_findings = analyze_with_gemini(
        text, major, api_key, rule_findings=None if has_custom else raw_rules
    )
    return merge_findings(
        rule_findings_for_review(text, custom_words, raw_rules), gemini_findings
    )


def review_text_masked(
    text: str,
    major: str,
    api_key: str,
    custom_words: list[str],
    mask_map: list[tuple[str, str]],
) -> list[dict]:
    """개인정보를 마스킹한 상태로 검토하고, 결과의 토큰을 원래 단어로 복원한다.

    본문(text)뿐 아니라 희망 진로/학과(major)도 교사 자유 입력이므로 전송 전에
    함께 마스킹한다.
    """
    findings = review_text(
        apply_mask(text, mask_map),
        apply_mask(major, mask_map),
        api_key,
        custom_words,
    )
    return unmask_findings(findings, mask_map)


def review_text_masked_multi(
    segments: list[tuple[str, str]],
    major: str,
    api_key: str,
    custom_words: list[str],
    mask_map: list[tuple[str, str]],
) -> list[dict]:
    """과목별로 분리된 세그먼트를 각각 검토하고, 각 finding에 subject를 태깅해 합친다."""
    all_findings: list[dict] = []
    for subject, content in segments:
        findings = review_text_masked(content, major, api_key, custom_words, mask_map)
        for f in findings:
            f["subject"] = subject
        all_findings.extend(findings)
    return all_findings


# ──────────────────────────────────────────────
# Gemini 수정본 자동 생성 (검토 결과 반영)
# ──────────────────────────────────────────────
REWRITE_SYSTEM_PROMPT = """너는 교육부 '학교생활기록부 기재요령'을 완벽히 숙지한 대한민국 고등학교 교사다.
검토에서 발견된 기재 금지 표현 목록과 대체 표현 추천을 반영하여 생기부 텍스트의 '수정본'을 작성한다.

[수정 원칙]
1. 위반 표현만 자연스럽게 대체하거나 삭제하고, 나머지 문장·문체·구성은 원문 그대로 유지한다.
2. 대체 표현 추천을 참고하되, 문맥에 맞게 자연스럽게 다듬는다.
3. 원문에 없는 새로운 사실을 추가하지 않는다.
4. 수정 후에도 기재 금지 사항(상업적 명칭, 교외상, 특정 대학/기관, 부모 직업,
   해외 활동, 논문/특허, 장학금, 학교 명칭, 각종 성적·점수)이 남지 않도록 한다.

[출력 규칙]
- 수정된 전체 본문만 출력한다. 설명, 제목, 마크다운 서식을 붙이지 않는다.

아래 문장 원칙은 위반 표현을 바꿔 쓰는 부분에 적용한다(나머지 원문 유지 원칙이 우선).
""" + HUMANIZE_RULES + "\n"


def rewrite_with_gemini(
    text: str, findings: list[dict], major: str, api_key: str
) -> str:
    """검토 결과(위반 목록)를 반영한 수정본 전문을 생성한다.

    1차 수정본에 규칙 기반 검사(rule_based_filter)로 걸리는 금지 표현이 남아있으면,
    해당 표현을 알려주고 한 번 더 수정을 요청한다(2차 시도).
    """
    model = _make_model(api_key, REWRITE_SYSTEM_PROMPT, temperature=0.3)
    findings_lines = "\n".join(
        f"- 「{f['word']}」 (사유: {f['reason']}) → 추천: {f['suggestion_1']} / {f['suggestion_2']}"
        for f in findings
    )
    prompt = (
        f"[학생의 희망 진로/학과]\n{major.strip() or '미입력'}\n\n"
        f"[원문]\n{text}\n\n"
        f"[검토에서 발견된 위반 표현과 대체 추천]\n{findings_lines}\n\n"
        "위 위반 표현을 모두 반영하여 수정된 전체 본문만 출력하라."
    )
    result = clean_ai_text(_gemini_text(model, prompt))

    # 교사 판단 힌트(확인 필요)는 '남은 금지 표현'이 아니므로 재요청 대상에서 뺀다.
    remaining = rule_based_filter(result, [], include_hints=False)
    if remaining:
        words = ", ".join(f"「{f['word']}」" for f in remaining)
        retry_prompt = (
            f"{prompt}\n\n"
            f"[1차 수정본]\n{result}\n\n"
            f"[여전히 남아있는 금지 표현]\n{words}\n\n"
            "위 표현을 반드시 제거하거나 대체하여 수정된 전체 본문만 출력하라."
        )
        result = clean_ai_text(_gemini_text(model, retry_prompt))

    return result


# ──────────────────────────────────────────────
# Gemini 세특 품질 진단 (수석교사 루브릭)
# ──────────────────────────────────────────────
QUALITY_SYSTEM_PROMPT = """너는 학교생활기록부 기재를 컨설팅하는 대한민국 고등학교 수석교사다.
주어진 세특(세부능력 및 특기사항) 텍스트를 아래 5가지 루브릭 기준으로 각각 1~5점으로 평가하라.

[평가 루브릭]
1. 구체성: 활동이 추상적 칭찬이 아닌 구체적 사실·산출물·과정으로 서술되었는가
2. 개별성: 다른 학생에게 그대로 옮겨도 어색하지 않은 범용 문장이 아니라, 이 학생만의 고유한 모습이 드러나는가
3. 탐구 과정: 동기 → 과정 → 결과의 흐름이 논리적으로 이어지는가
4. 성장·변화: 배우고 느낀 점, 태도나 역량의 변화가 서술되었는가
5. 진로 연계 적절성: 진로와 자연스럽게 연결되면서도 과도하게 억지로 엮지 않았는가

[출력 규칙 - 반드시 준수]
반드시 아래 형식의 JSON 객체로만 반환한다. 다른 설명을 붙이지 않는다.
{
  "scores": [
    {"criterion": "구체성", "score": 4, "comment": "한 줄 평가"},
    {"criterion": "개별성", "score": 3, "comment": "한 줄 평가"},
    {"criterion": "탐구 과정", "score": 4, "comment": "한 줄 평가"},
    {"criterion": "성장·변화", "score": 2, "comment": "한 줄 평가"},
    {"criterion": "진로 연계", "score": 5, "comment": "한 줄 평가"}
  ],
  "overall": "수석교사로서의 총평 2~3문장",
  "improvements": ["가장 시급한 개선 제안 1", "개선 제안 2", "개선 제안 3"]
}
"""


def assess_quality_with_gemini(text: str, major: str, api_key: str) -> dict:
    """세특 텍스트를 수석교사 루브릭으로 평가한 결과(JSON)를 받아온다."""
    model = _make_model(api_key, QUALITY_SYSTEM_PROMPT, temperature=0.3, json_mode=True)
    prompt = (
        f"[학생의 희망 진로/학과]\n{major.strip() or '미입력'}\n\n"
        f"[평가 대상 세특 텍스트]\n{text}\n\n"
        "위 텍스트를 루브릭으로 평가하여 JSON으로만 답하라."
    )
    parsed = _gemini_json(model, prompt)
    if not isinstance(parsed, dict) or "scores" not in parsed:
        raise ValueError("Gemini 응답이 기대한 JSON 형식이 아닙니다.")
    return parsed


def quality_avg(q: dict) -> float | None:
    scores = q.get("scores", [])
    if not scores:
        return None
    return sum(float(s.get("score", 0)) for s in scores) / len(scores)


# ──────────────────────────────────────────────
# Gemini 세특 초안 생성 / 재생성
# ──────────────────────────────────────────────
DRAFT_SYSTEM_PROMPT = """너는 교육부 '학교생활기록부 기재요령'을 완벽히 숙지한 대한민국 고등학교 교사다.
'과목별 세부능력 및 특기사항(세특)' 초안을 작성한다.

[작성 원칙]
1. 교사가 학생을 관찰하여 기록하는 시점으로 서술한다. 학생 이름이나 인칭 대명사는 쓰지 않는다.
2. 문장은 개조식 명사형 어미('~함', '~임', '~보임', '~드러남' 등)로 끝맺되, 같은 어미를 반복하지 않는다.
3. 활동 동기 → 탐구 과정 → 배우고 느낀 점 → 후속 활동/성장 의 흐름으로 구성한다.
4. 학생의 희망 진로와 자연스럽게 연결하되, 특정 대학·기관명은 쓰지 않는다.
   과도하게 진로와 엮지 말고 해당 과목에 대한 역량이 드러나도록 쓴다.
5. '적극적으로 참여함', '성실한 태도', '최선을 다함' 같은 상투적 표현 대신
   구체적 행동과 산출물이 드러나는 서술을 사용한다.
6. 다음 기재 금지 사항을 절대 포함하지 않는다:
   상업적 명칭/특정 브랜드, 교외상/교외 대회, 특정 대학/기관/강사명, 부모의 직업/지위 암시,
   해외 활동, 논문/출판/특허, 장학생/장학금, 재학 중인 학교 명칭,
   공인어학성적·모의고사 성적 등 각종 점수·등급.
7. 제공된 자료(수행평가 내용, 학생 자기평가서)에 있는 사실만 활용한다.
   자료에 없는 구체적 사실(수치, 수상 실적, 자료명 등)을 지어내지 않는다.
   교육적 의미 부여, 성장 과정 서술 등 일반적 표현으로 다듬는 것은 허용된다.
8. 학생 자기평가서가 제공된 경우 그 내용을 우선 활용하고, 수행평가 내용으로 보완한다.
9. 요청된 목표 분량(공백 포함 글자 수)에 최대한 가깝게 작성한다.

[출력 규칙]
- 완성된 세특 초안 본문만 출력한다. 제목, 인사말, 부가 설명, 마크다운 서식을 붙이지 않는다.

""" + HUMANIZE_RULES + "\n"


# NEIS 항목별 작성 원칙 (세특 외 항목은 성격에 맞는 서술 지침을 추가로 주입)
CATEGORY_GUIDES: dict[str, str] = {
    "세특": (
        "1. 활동 동기 → 탐구 과정 → 배우고 느낀 점 → 후속 성장의 흐름으로 구성한다.\n"
        "2. 해당 과목에 대한 역량과 사고의 깊이가 드러나도록 서술한다.\n"
        "3. 진로와 자연스럽게 연결하되 과도하게 억지로 엮지 않는다."
    ),
    "자율·자치활동": (
        "1. 학급·학교 공동체 활동에 참여하는 태도와 자치 활동에서의 역할 수행을 중심으로 쓴다.\n"
        "2. 리더십·협력·배려가 드러나는 구체적 장면을 담는다.\n"
        "3. 행사명을 나열하지 말고, 그 안에서 맡은 역할과 실제 기여를 중심으로 서술한다.\n"
        "4. 과목 역량보다 공동체 안에서의 성장과 태도 변화에 초점을 둔다."
    ),
    "동아리활동": (
        "1. 동아리 활동의 지속성과 주도성이 드러나도록 쓴다.\n"
        "2. 부원과의 협업 과정, 동아리 안에서의 역할을 구체적으로 담는다.\n"
        "3. 동아리 주제에 대한 심화 탐구와 산출물을 중심으로 서술한다.\n"
        "4. 학업·교과와의 억지스러운 연계는 지양하고 동아리 활동 자체의 의미를 살린다."
    ),
    "진로활동": (
        "1. 자기이해 → 진로 탐색 → 진로 설계의 흐름으로 구성한다.\n"
        "2. 진로 관련 활동에서의 능동성과 탐색 과정을 구체적으로 서술한다.\n"
        "3. 탐색 과정에서 나타난 관심의 변화·확장을 담는다.\n"
        "4. 특정 대학·직업을 단정 짓지 말고 열린 탐색의 관점으로 쓴다."
    ),
    "행동특성 및 종합의견": (
        "1. 담임 교사가 1년간 종합 관찰한 시점에서 서술한다.\n"
        "2. 인성·학업 태도·대인 관계·성장 변화를 종합적으로 담는다.\n"
        "3. 장점 중심으로 쓰되 근거 있는 구체적 사례를 함께 제시한다.\n"
        "4. 추천서에 준하는 신뢰성 있는 서술로, 막연한 칭찬을 지양한다."
    ),
}


def category_for_neis_item(neis_item: str) -> str:
    """사이드바 NEIS 항목 라벨을 작성 항목(작성 원칙) 카테고리로 매핑한다.

    라벨의 부분 문자열로 판별하여 향후 라벨 문구가 바뀌어도 견디도록 한다.
    알 수 없는 항목은 기본값 '세특'으로 처리한다.
    """
    item = neis_item or ""
    if "행동특성" in item:
        return "행동특성 및 종합의견"
    if "자율" in item or "자치" in item:
        return "자율·자치활동"
    if "동아리" in item:
        return "동아리활동"
    if "진로" in item:
        return "진로활동"
    return "세특"


def _style_example_parts(style_examples: list[str] | None) -> list[str]:
    """문체 참고 예시가 있으면 예시 섹션 + 내용 차용 금지 지시 파트 목록을 반환한다."""
    examples = [ex.strip() for ex in (style_examples or []) if ex and ex.strip()]
    if not examples:
        return []
    parts = [f"[문체 참고 예시 {i}]\n{ex}" for i, ex in enumerate(examples, start=1)]
    parts.append(
        "위 문체 참고 예시는 문체·어미·구성 방식만 참고하고, "
        "예시에 담긴 내용·사실·활동은 절대 가져오지 않는다."
    )
    return parts


def build_draft_prompt(
    subject: str,
    major: str,
    performance: str,
    self_eval: str,
    target_len: int,
    style_examples: list[str] | None = None,
    category: str = "세특",
    observations: str = "",
) -> str:
    """세특 초안 생성용 프롬프트 본문을 조립한다 (순수 함수)."""
    parts = [
        f"[작성 항목]\n{category}",
        f"[과목명]\n{subject.strip() or '미입력'}",
        f"[학생의 희망 진로/학과]\n{major.strip() or '미입력'}",
        f"[목표 분량]\n공백 포함 약 {target_len}자",
    ]
    if performance.strip():
        parts.append(f"[수행평가 활동 내용 (교사 입력)]\n{performance.strip()}")
    if observations.strip():
        memo_lines = "\n".join(
            f"- {line.strip()}" for line in observations.splitlines() if line.strip()
        )
        parts.append(f"[교사 관찰 메모 (학기 중 기록)]\n{memo_lines}")
        parts.append(
            "교사 관찰 메모의 사실들을 자연스러운 서사로 통합하여 반영하라. "
            "메모에 없는 사실을 지어내지 않는다."
        )
    if self_eval.strip():
        parts.append(f"[학생 자기평가서 원문]\n{self_eval.strip()}")
        parts.append("학생 자기평가서 내용을 우선 활용하고, 수행평가 내용으로 보완하여 작성하라.")
    elif not observations.strip():
        parts.append("학생 자기평가서가 없으므로 수행평가 활동 내용을 기반으로 작성하라.")

    if category != "세특" and category in CATEGORY_GUIDES:
        parts.append(f"[이 항목의 작성 원칙]\n{CATEGORY_GUIDES[category]}")
        parts.append(
            "위 항목의 성격에 맞게 서술하되, 기재 금지 사항과 개조식 문체 원칙은 동일하게 지킨다."
        )

    parts.extend(_style_example_parts(style_examples))

    parts.append("위 자료를 바탕으로 세특 초안 본문만 출력하라.")

    return "\n\n".join(parts)


def generate_draft_with_gemini(
    subject: str,
    major: str,
    performance: str,
    self_eval: str,
    target_len: int,
    api_key: str,
    style_examples: list[str] | None = None,
    category: str = "세특",
    observations: str = "",
) -> str:
    """입력 자료를 바탕으로 세특 초안을 생성한다."""
    model = _make_model(api_key, DRAFT_SYSTEM_PROMPT, temperature=0.7)
    prompt = build_draft_prompt(
        subject,
        major,
        performance,
        self_eval,
        target_len,
        style_examples,
        category,
        observations,
    )
    return clean_ai_text(_gemini_text(model, prompt))


def refine_draft_with_gemini(
    draft: str,
    feedback: str,
    target_len: int,
    api_key: str,
    context: dict | None = None,
) -> str:
    """기존 초안에 교사 피드백을 반영하여 재작성한다.

    context가 있으면 최초 생성에 쓰인 원자료(과목·수행평가·자기평가서)를 함께 전달해
    재생성을 반복해도 원자료에 없는 사실이 끼어들지 않도록 한다.
    """
    model = _make_model(api_key, DRAFT_SYSTEM_PROMPT, temperature=0.7)
    category = (context or {}).get("category") or "세특"
    parts = [f"[작성 항목]\n{category}"]
    if context:
        if context.get("subject"):
            parts.append(f"[과목명]\n{context['subject']}")
        if context.get("performance"):
            parts.append(f"[수행평가 활동 내용 (원자료)]\n{context['performance']}")
        if context.get("observations"):
            parts.append(f"[교사 관찰 메모 (원자료)]\n{context['observations']}")
        if context.get("self_eval"):
            parts.append(f"[학생 자기평가서 원문 (원자료)]\n{context['self_eval']}")
    parts.append(f"[기존 세특 초안]\n{draft}")
    parts.append(f"[교사 피드백]\n{feedback.strip()}")
    parts.append(f"[목표 분량]\n공백 포함 약 {target_len}자")
    if category != "세특" and category in CATEGORY_GUIDES:
        parts.append(f"[이 항목의 작성 원칙]\n{CATEGORY_GUIDES[category]}")
    if context:
        parts.extend(_style_example_parts(context.get("style_examples")))
    parts.append(
        "기존 초안을 교사 피드백에 맞게 수정하여 세특 초안 본문만 출력하라. "
        "피드백과 무관한 부분은 최대한 유지하고, "
        "원자료에 없는 새로운 사실을 추가하지 않는다."
    )
    return clean_ai_text(_gemini_text(model, "\n\n".join(parts)))


# ──────────────────────────────────────────────
# Gemini 수행평가 자료 요약 (학생 제출물 → 활동 요약)
# ──────────────────────────────────────────────
ACTIVITY_SUMMARY_SYSTEM_PROMPT = """너는 교사가 세특을 쓸 수 있도록 학생이 제출한 수행평가 자료를 요약해 주는 조수다.

[요약 원칙]
1. 학생이 실제로 수행한 활동, 탐구 과정, 사용한 방법, 만든 산출물, 발견한 내용을 중심으로 정리한다.
2. 4~7개의 짧은 항목으로 쓰고, 각 항목은 '- '로 시작하는 한 줄로 끝맺는다.
3. 자료에 없는 내용을 절대 지어내지 않는다. 추측·평가·칭찬을 쓰지 않고 사실만 적는다.
4. 세특 문체(개조식 어미)로 바꾸지 말고, 교사가 읽고 쓰기 쉬운 담백한 서술로 쓴다.
5. 학생 이름·학번 등이 자료에 있으면 그대로 두고 임의로 지우지 않는다.

[출력 규칙]
- 요약 항목만 출력한다. 제목, 머리말, 마무리 문장, 마크다운 서식을 붙이지 않는다.
"""


def summarize_activity_with_gemini(text: str, api_key: str, subject: str = "") -> str:
    """수행평가 제출물에서 '학생이 실제로 한 일'을 요약한다."""
    model = _make_model(api_key, ACTIVITY_SUMMARY_SYSTEM_PROMPT, temperature=0.3)
    parts = []
    if subject.strip():
        parts.append(f"[과목명]\n{subject.strip()}")
    parts.append(f"[학생이 제출한 수행평가 자료 원문]\n{text}")
    parts.append("위 자료에서 학생이 실제로 한 일을 요약 항목만으로 출력하라.")
    return _gemini_text(model, "\n\n".join(parts)).strip()


# ──────────────────────────────────────────────
# Gemini 오탈자·맞춤법 검사
# ──────────────────────────────────────────────
PROOFREAD_SYSTEM_PROMPT = """너는 한국어 맞춤법·표기 교정 전문가이자 고등학교 생기부 감수자다.
주어진 텍스트에서 오탈자, 맞춤법 오류, 띄어쓰기 오류, 조사 오용, 명백한 단어 중복을 찾아라.

[주의]
- 생기부 특유의 개조식 명사형 어미('~함', '~임', '~보임' 등)는 오류가 아니다.
- 문장 스타일이나 내용에 대한 제안은 하지 않는다. 표기 오류만 찾는다.

[출력 규칙 - 반드시 준수]
- JSON 배열로만 반환한다. 다른 설명을 붙이지 않는다.
- 각 항목: {"wrong": "원문 그대로의 오류 부분", "correct": "교정안", "reason": "오류 유형 한 줄"}
- "wrong"은 원문 텍스트와 완전히 동일한 문자열이어야 한다.
- 오류가 없으면 빈 배열 []을 반환한다.
"""


def proofread_with_gemini(text: str, api_key: str) -> list[dict]:
    """텍스트의 오탈자·맞춤법 오류 목록(JSON)을 받아온다."""
    model = _make_model(
        api_key, PROOFREAD_SYSTEM_PROMPT, temperature=0.1, json_mode=True, thinking=False
    )
    parsed = _gemini_json(
        model, f"[검사 대상 텍스트]\n{text}\n\n오탈자·표기 오류를 JSON 배열로만 답하라."
    )
    if not isinstance(parsed, list):
        raise ValueError("Gemini 응답이 JSON 배열 형식이 아닙니다.")
    return [
        {
            "wrong": str(i.get("wrong", "")).strip(),
            "correct": str(i.get("correct", "")).strip(),
            "reason": str(i.get("reason", "")).strip(),
        }
        for i in parsed
        if isinstance(i, dict) and i.get("wrong")
    ]


# ──────────────────────────────────────────────
# Gemini 분량 조절 (줄이기/늘리기)
# ──────────────────────────────────────────────
ADJUST_SYSTEM_PROMPT = """너는 대한민국 고등학교 교사이며 생기부 문장 분량 조절 전문가다.
원문의 사실·내용·개조식 문체를 그대로 유지하면서 목표 글자 수(공백 포함)에 맞게 본문을 줄이거나 늘린다.

[조절 원칙]
1. 줄일 때: 중복 표현과 군더더기 수식어를 먼저 정리하고, 핵심 사실·활동·성장 서술은 유지한다.
2. 늘릴 때: 원문에 없는 새로운 사실(수치, 자료명, 활동, 수상 등)을 지어내지 않는다.
   이미 있는 내용의 과정·의미·배운 점을 자연스럽게 풀어 쓴다.
3. 개조식 명사형 어미와 문장 순서를 최대한 유지한다.
4. 목표 글자 수 ±5% 이내로 맞춘다.

[출력 규칙]
- 조절된 본문만 출력한다. 설명·제목·서식을 붙이지 않는다.

아래 문장 원칙은 줄이거나 풀어 쓰며 새로 고치는 부분에 적용한다(사실 유지·목표 분량이 우선).
""" + HUMANIZE_RULES + "\n"


def adjust_length_with_gemini(
    text: str, target_len: int, api_key: str, *, retry: bool = True
) -> str:
    """본문을 목표 글자 수(공백 포함)에 맞게 조절한다. retry면 크게 벗어날 때 1회 재조정.

    글을 줄이고 늘리는 단순 편집이라 사고(thinking)를 끈다(켜면 호출당 수십 초 걸림).
    core.length.adjust_to_target이 결과를 직접 재어 재시도하므로 그쪽에서는 retry=False로 부른다.
    """
    model = _make_model(api_key, ADJUST_SYSTEM_PROMPT, temperature=0.3, thinking=False)
    prompt = (
        f"[원문 — 공백 포함 {len(text)}자]\n{text}\n\n"
        f"[목표 분량]\n공백 포함 {target_len}자 (±5% 이내)\n\n"
        "조절된 본문만 출력하라."
    )
    result = clean_ai_text(_gemini_text(model, prompt))

    if retry and target_len and abs(len(result) - target_len) / target_len > 0.10:
        direction = "더 줄여라" if len(result) > target_len else "더 늘려라"
        retry_prompt = (
            f"[원문 — 공백 포함 {len(result)}자]\n{result}\n\n"
            f"[목표 분량]\n공백 포함 {target_len}자 (±5% 이내). "
            f"현재 {len(result)}자이므로 {direction}.\n\n"
            "조절된 본문만 출력하라."
        )
        result = clean_ai_text(_gemini_text(model, retry_prompt))
    return result


# ──────────────────────────────────────────────
# Gemini 이미지 전사 (학생부 캡처·사진·스캔 PDF → 텍스트)
# ──────────────────────────────────────────────
TRANSCRIBE_SYSTEM_PROMPT = """너는 학교생활기록부 캡처·사진·스캔 문서의 글자를 그대로 옮겨 적는 전사(轉寫) 담당자다.
옮겨 적은 글은 교사가 오탈자·기재 금지 표현을 검토하는 데 쓰이므로, 원문과 한 글자도 달라서는 안 된다.

[전사 원칙 — 반드시 준수]
1. 원문 그대로 전사한다. 오탈자·띄어쓰기·맞춤법·문장부호를 절대 고치지 않는다(교정 금지).
   틀린 글자, 잘못 띄어 쓴 곳, 빠진 마침표, 겹친 공백도 보이는 그대로 옮긴다.
2. 읽기 불확실한 글자는 추측하지 말고 한 글자마다 ⟦?⟧로 표시한다.
3. 표 머리글(과목·세부능력 및 특기사항 등 칸 제목), 쪽번호, 워터마크, 출력 일시·머리말·꼬리말은 제외한다.
4. 각 과목의 세부능력 및 특기사항은 "과목명: 내용" 형식의 한 줄 블록으로 출력한다.
   학기 표기가 있으면 "(1학기)과목명: 내용"처럼 앞에 붙인다. 과목 사이에는 빈 줄을 하나 둔다.
   과목 구분이 없는 글이면 본문만 그대로 옮긴다.
5. 한 과목 내용이 여러 줄로 줄바꿈되어 있어도 한 줄로 이어 붙이되, 줄 끝 낱말 사이에는 원문대로
   띄어쓰기 한 칸을 둔다(원문에 없는 글자를 더하지 않는다).
6. 해석·요약·설명·인사말·마크다운 서식을 붙이지 않는다. 전사본만 출력한다.
"""

VERIFY_SYSTEM_PROMPT = """너는 학교생활기록부 이미지와 그 전사본을 한 글자씩 대조하는 검수자다.
전사본이 이미지와 다른 곳(글자·띄어쓰기·문장부호·누락·추가)을 모두 찾아라.
이미지 속 원문의 오탈자를 교정하려 하지 말고, 오직 '이미지와 전사본의 차이'만 보고한다.

[출력 규칙 - 반드시 준수]
- JSON 배열로만 반환한다. 다른 설명을 붙이지 않는다.
- 각 항목: {"transcript": "전사본의 해당 부분 그대로", "image": "이미지에 실제로 보이는 글자", "note": "차이 설명 한 줄"}
- 차이가 없으면 빈 배열 []을 반환한다.
"""


def _to_parts(parts) -> list:
    """(bytes, mime) 튜플 또는 genai Part 목록을 genai Part 목록으로 바꾼다."""
    out = []
    for p in parts or []:
        if isinstance(p, tuple):
            data, mime = p
            out.append(_types().Part.from_bytes(data=data, mime_type=mime))
        else:
            out.append(p)
    return out


def _make_vision_model(api_key: str, system_instruction: str, json_mode: bool = False):
    """이미지 판독용 모델: temperature 0, 사고 끔, (SDK가 지원하면) 고해상도 판독."""
    genai_types = _types()
    config: dict = {
        "temperature": 0.0,
        "thinking_config": genai_types.ThinkingConfig(thinking_budget=0),
    }
    if json_mode:
        config["response_mime_type"] = "application/json"
    try:
        high = genai_types.MediaResolution.MEDIA_RESOLUTION_HIGH
        genai_types.GenerateContentConfig(media_resolution=high)  # 지원 여부 확인
        config["media_resolution"] = high
    except Exception:
        pass  # 구버전 SDK: 기본 해상도로 진행
    return _GeminiModel(api_key, system_instruction, config)


def transcribe_images_with_gemini(parts, api_key: str) -> str:
    """학생부 이미지·스캔 PDF를 교정 없이 그대로 전사한 텍스트를 돌려준다.

    parts: (bytes, mime) 튜플 또는 genai Part 목록. 비어 있으면 호출하지 않고 ValueError.
    """
    contents = _to_parts(parts)
    if not contents:
        raise ValueError("읽을 이미지(또는 PDF)가 없습니다.")
    model = _make_vision_model(api_key, TRANSCRIBE_SYSTEM_PROMPT)
    instruction = (
        "위 이미지(또는 PDF)의 글자를 전사 원칙에 따라 원문 그대로 옮겨 적어라. "
        "오탈자·띄어쓰기를 고치지 말고, 불확실한 글자는 ⟦?⟧로 표시하고, "
        "과목별로 '과목명: 내용' 형식으로 전사본만 출력하라."
    )
    raw = _gemini_text(model, contents + [instruction])
    return re.sub(r"^```[a-z]*\s*|\s*```$", "", raw.strip()).strip()


def verify_transcription_with_gemini(
    parts,
    transcript: str,
    api_key: str,
    mask_map: list[tuple[str, str]] | None = None,
) -> list[dict]:
    """이미지와 전사본을 대조해 불일치 목록 [{transcript, image, note}]을 돌려준다.

    mask_map이 주어지면 전사본 텍스트는 마스킹한 뒤 전송하고(이미지는 마스킹할 수 없어
    그대로 전송된다), 응답의 토큰은 원래 표현으로 복원한다.
    """
    contents = _to_parts(parts)
    if not contents:
        raise ValueError("대조할 이미지(또는 PDF)가 없습니다.")
    if not (transcript or "").strip():
        raise ValueError("대조할 전사본이 비어 있습니다.")
    mask_map = mask_map or []
    masked = apply_mask(transcript, mask_map)
    model = _make_vision_model(api_key, VERIFY_SYSTEM_PROMPT, json_mode=True)
    note = (
        "전사본의 《비공개n》 표시는 개인정보를 가린 자리이므로 차이로 보고하지 말라.\n"
        if mask_map
        else ""
    )
    instruction = (
        f"[전사본]\n{masked}\n\n"
        f"{note}"
        "위 이미지와 전사본을 한 글자씩 대조해 차이를 JSON 배열로만 답하라."
    )
    parsed = _gemini_json(model, contents + [instruction])
    if not isinstance(parsed, list):
        raise ValueError("Gemini 응답이 JSON 배열 형식이 아닙니다.")
    return [
        {
            "transcript": remove_mask(str(i.get("transcript", "")).strip(), mask_map),
            "image": remove_mask(str(i.get("image", "")).strip(), mask_map),
            "note": remove_mask(str(i.get("note", "")).strip(), mask_map),
        }
        for i in parsed
        if isinstance(i, dict) and (i.get("transcript") or i.get("image"))
    ]


# ──────────────────────────────────────────────
# 창의적 체험활동(자율·자치/동아리/진로) + 행동특성 및 종합의견 초안 생성
# 근거·한도·금지 사항: core/activities.py (2026 기재요령(고등) 인쇄쪽 인용)
# 마스킹 계약: generate_activity_draft는 이미 마스킹된 자료를 받는다(기존 초안 함수와 동일).
#             마스킹·복원까지 하려면 generate_activity_draft_masked를 쓴다.
# ──────────────────────────────────────────────
ACTIVITY_SYSTEM_PROMPT_BASE = """너는 교육부 '학교생활기록부 기재요령'(2026학년도, 고등학교)을 숙지한 대한민국 고등학교 교사다.
아래 [작성 항목]의 특기사항 초안을 교사가 직접 관찰한 기록처럼 작성한다.

[공통 작성 원칙]
1. 교사가 학생을 관찰하여 기록하는 시점으로 서술한다. 학생 이름·인칭 대명사는 쓰지 않는다.
2. 문장은 개조식 명사형 어미('~함', '~임', '~보임', '~드러남' 등)로 끝맺는다.
3. 제공된 입력 자료에 있는 사실만 쓴다. 자료에 없는 활동·수치·역할·기간·산출물·결과를 지어내지 않는다.
   자료가 부족하면 분량을 채우려고 내용을 만들지 말고 짧게 쓴다.
4. 《비공개n》 표시는 개인정보를 가린 자리다. 본문에 그대로 옮기지 말고 일반 표현으로 쓰거나 뺀다.
5. 아래 [이 항목의 기재 금지 사항]에 해당하는 내용은 입력 자료에 있더라도 절대 쓰지 않는다.
6. 요청된 목표 분량(공백 포함 글자 수)을 넘지 않는다.

[출력 규칙]
- 완성된 특기사항 본문만 출력한다. 제목, 인사말, 부가 설명, 마크다운 서식, 글머리표, 번호를 붙이지 않는다.
"""

ACTIVITY_AI_NOTICE = (
    "AI 초안입니다. 2026 기재요령 p.19에 따라 그대로 입력할 수 없으며, 학생의 실제 수행과 다른 "
    "허위·과장 여부와 기재요령 유의사항 준수 여부를 교사가 최종 확인해야 합니다."
)


def build_activity_system_prompt(section, inputs: dict | None = None) -> str:
    """항목별 시스템 프롬프트 (공통 원칙 + 항목 작성 원칙 + 금지 사항 + 자연스러운 문체 원칙)."""
    from core.activities import (
        CLUB_TYPE_SELF,
        SELF_CLUB_LIMIT_CHARS,
        effective_limit_chars,
        forbidden_hints,
        get_section,
        guide_lines,
    )
    from core.aitell import NATURAL_STYLE_RULES

    sec = get_section(section)
    limit = effective_limit_chars(sec, inputs)
    guide = "\n".join(f"- {g}" for g in guide_lines(sec))
    forbidden = "\n".join(f"- {h}" for h in forbidden_hints(sec))
    parts = [
        ACTIVITY_SYSTEM_PROMPT_BASE,
        f"[작성 항목]\n{sec.name} (입력 주체: {sec.writer}, NEIS 한도 {limit}자 = {limit * 3}Byte)",
        f"[이 항목의 작성 원칙]\n{guide}",
        f"[이 항목의 기재 금지 사항]\n{forbidden}",
        NATURAL_STYLE_RULES,
        HUMANIZE_RULES,
    ]
    if limit == SELF_CLUB_LIMIT_CHARS:
        parts.append(
            f"[자율동아리 특칙]\n{CLUB_TYPE_SELF}는 동아리명을 포함해 {SELF_CLUB_LIMIT_CHARS}자 이내의 "
            "간단한 동아리 소개 한 구절만 쓴다(예: 소외 계층을 위한 봉사동아리). 개인 활동 평가는 쓰지 않는다."
        )
    return "\n\n".join(parts)


def build_activity_user_prompt(
    section,
    inputs: dict,
    major: str = "",
    style_examples: list[str] | None = None,
    target_len: int | None = None,
) -> str:
    """항목별 사용자 프롬프트 (입력 자료 + 목표 분량 + 문체 참고 예시)."""
    from core.activities import effective_limit_chars, get_section

    sec = get_section(section)
    limit = effective_limit_chars(sec, inputs)
    target = target_len or int(limit * 0.9)
    target = min(target, limit)
    parts = [f"[작성 항목]\n{sec.name}"]
    if (major or "").strip():
        parts.append(f"[학생의 희망 진로/학과 (참고용, 억지로 엮지 않음)]\n{major.strip()}")
    for f in sec.inputs:
        value = str((inputs or {}).get(f.key) or "").strip()
        if value:
            parts.append(f"[{f.label}]\n{value}")
    parts.append(f"[목표 분량]\n공백 포함 약 {target}자, {limit}자를 넘지 않음")
    parts.extend(_style_example_parts(style_examples))
    parts.append(f"위 입력 자료만 바탕으로 {sec.name} 특기사항 초안 본문만 출력하라.")
    return "\n\n".join(parts)


def generate_activity_draft(
    section,
    inputs: dict,
    major: str,
    style_examples: list[str] | None,
    api_key: str,
    target_len: int | None = None,
    custom_words: list[str] | None = None,
    auto_diversify: bool | None = None,
) -> dict:
    """창체(자율·자치/동아리/진로)·행특 초안을 생성하고 규칙 검사 후 필요하면 1회 수정한다.

    inputs: core.activities.SECTIONS[section].inputs의 key → 값(이미 마스킹된 문자열).
    auto_diversify(None이면 모듈 AUTO_DIVERSIFY): 수정 루프 뒤 '같은 어미 반복'·AI 티가 크면
    polish_natural을 1회(검증 실패 시 재시도 1회) 돌리고 검증을 통과한 경우에만 바꾼다.
    반환: {"text", "repaired", "violations"(남은 위반 설명 줄), "check"(check_draft 결과),
           "ai_tell"(aitell 리포트), "notice"(교사 최종 확인 안내),
           "endings_diversified"(bool), "endings_note"(적용/생략 안내, 대상 아니면 "")}
    예외: 입력 자료가 비면 ValueError, 정규 외 학교스포츠클럽이면 ActivityNotAllowed(ValueError).
    """
    from core.activities import check_draft, get_section, input_text_present, violation_lines
    from core.aitell import ai_tell_report

    sec = get_section(section)
    if not input_text_present(sec, inputs):
        raise ValueError("입력 자료가 비어 있습니다. 실제 활동 내용을 입력해야 초안을 만들 수 있습니다.")
    system_prompt = build_activity_system_prompt(sec, inputs)  # 스포츠클럽이면 여기서 예외
    user_prompt = build_activity_user_prompt(sec, inputs, major, style_examples, target_len)
    model = _make_model(api_key, system_prompt, temperature=0.7)

    text = clean_ai_text(_gemini_text(model, user_prompt))
    check = check_draft(sec, text, inputs, custom_words)
    problems = violation_lines(check)
    repaired = False
    if problems:
        repair_prompt = (
            f"{user_prompt}\n\n"
            f"[1차 초안]\n{text}\n\n"
            "[1차 초안의 문제]\n" + "\n".join(f"- {p}" for p in problems) + "\n\n"
            "위 문제를 모두 고친 초안 본문만 출력하라. 금지 표현은 일반적인 표현으로 바꾸거나 빼고, "
            "입력 자료에 없는 사실은 추가하지 않는다."
        )
        text = clean_ai_text(_gemini_text(model, repair_prompt))
        check = check_draft(sec, text, inputs, custom_words)
        problems = violation_lines(check)
        repaired = True
    pol = auto_polish_text(
        text,
        api_key,
        limit_chars=check["limit_chars"],
        custom_words=custom_words,
        enabled=AUTO_DIVERSIFY if auto_diversify is None else auto_diversify,
    )
    if pol["changed"]:
        text = pol["text"]
        check = check_draft(sec, text, inputs, custom_words)
        problems = violation_lines(check)
    return {
        "text": text,
        "repaired": repaired,
        "violations": problems,
        "check": check,
        "ai_tell": ai_tell_report(text),
        "notice": ACTIVITY_AI_NOTICE,
        "endings_diversified": pol["changed"],
        "endings_note": pol["note"],
    }


def generate_activity_draft_masked(
    section,
    inputs: dict,
    major: str,
    style_examples: list[str] | None,
    api_key: str,
    mask_map: list[tuple[str, str]],
    target_len: int | None = None,
    custom_words: list[str] | None = None,
    auto_diversify: bool | None = None,
) -> dict:
    """입력·진로·문체 예시를 마스킹해 생성하고, 결과를 복원한 뒤 원문 기준으로 다시 검사한다.

    복원하면 가렸던 단어(학교명 등)가 되살아날 수 있으므로 복원본을 mask 단어를 금칙어로 넣어
    재검사하고 그 결과를 check/violations에 반영한다(추가 API 호출 없음).
    자동 'AI 티 줄이기'는 복원본 기준으로 분량·금칙어를 재야 하므로 여기서(마스킹해 전송) 돌린다.
    """
    from core.activities import check_draft, violation_lines
    from core.aitell import ai_tell_report

    mask_map = mask_map or []
    enabled = AUTO_DIVERSIFY if auto_diversify is None else auto_diversify
    masked_inputs = {
        k: apply_mask(v, mask_map) if isinstance(v, str) else v for k, v in (inputs or {}).items()
    }
    result = generate_activity_draft(
        section,
        masked_inputs,
        apply_mask(major or "", mask_map),
        [apply_mask(x, mask_map) for x in (style_examples or [])],
        api_key,
        target_len=target_len,
        custom_words=custom_words,
        auto_diversify=False,
    )
    text = remove_mask(result["text"], mask_map)
    words = list(custom_words or []) + [w for w, _t in mask_map]
    check = check_draft(section, text, inputs, words)
    pol = auto_polish_text(
        text,
        api_key,
        limit_chars=check["limit_chars"],
        custom_words=words,
        mask_map=mask_map,
        enabled=enabled,
    )
    if pol["changed"]:
        text = pol["text"]
        check = check_draft(section, text, inputs, words)
    result.update(
        text=text,
        check=check,
        violations=violation_lines(check),
        ai_tell=ai_tell_report(text),
        endings_diversified=pol["changed"],
        endings_note=pol["note"],
    )
    return result


# ──────────────────────────────────────────────
# Gemini 'AI 티 줄이기' — 어미 다양화 + 상투어·번역투 완화를 한 번의 호출로
# 결과는 core.endings.validate_polish로 검증하고, 통과하지 못하면 원문을 그대로 돌려준다.
# 판별기 회피 보장이 아니며, 최종 확인은 교사 몫(2026 기재요령 p.19).
# ──────────────────────────────────────────────
AUTO_DIVERSIFY = True  # 초안 생성 뒤 자동 다듬기 기본값 (UI 토글·인자로 끌 수 있음)
POLISH_TOLERANCE = 0.08
POLISH_SKIPPED_NOTE = "어미 자동 다양화 생략(검증 실패)"
POLISH_ERROR_NOTE = "어미 자동 다양화 생략(AI 호출 실패)"

POLISH_SYSTEM_PROMPT = """너는 대한민국 고등학교 교사이며 학교생활기록부 문장을 다듬는 퇴고 담당자다.
주어진 생기부 본문의 '사실'은 한 글자도 바꾸지 않고, 문장의 결만 사람이 쓴 것처럼 자연스럽게 다듬는다.

[반드시 지킬 것 — 아래 문장 원칙보다 항상 우선]
1. 모든 사실·숫자·이름·고유 표현·활동 순서를 그대로 둔다. 숫자와 따옴표·낫표 안 표현, 《비공개n》 표시, 영문 낱말은 글자 그대로 남긴다.
2. 새로운 사실(활동·수치·역할·기간·산출물·결과·감정)을 절대 더하지 않는다. 없는 내용으로 빈자리를 채우지 않는다.
3. 개조식 명사형 종결을 유지한다(~함, ~음, ~임, ~됨, ~보임, ~드러남, ~돋보임, ~기록함, '~한 점이 눈에 띔' 같은 명사구 맺음). '~했다', '~한다', '~입니다' 같은 서술형 종결을 쓰지 않는다.
4. 같은 종결 어미가 이어지면 내용에 맞는 다른 동사로 바꿔 맺는다. 뜻이 그대로일 때만 두 문장을 합치거나 한 문장을 나눈다.
5. 분량은 원문 글자 수의 ±8% 안에서 유지하고, 주어진 글자·NEIS Byte 한도를 넘지 않는다.
6. 기재 금지 표현을 새로 만들지 않는다. 학생 이름·1인칭·2인칭·인칭 대명사를 쓰지 않는다.
7. 마크다운·글머리표·번호·제목·설명 없이 다듬은 본문만 출력한다.

""" + HUMANIZE_RULES + "\n"


def _polish_prompt(text: str, limit_chars: int | None, reasons: list[str] | None = None) -> str:
    """전송용(마스킹된) 본문으로 다듬기 요청문을 만든다. 실패 사유는 숫자·마스킹 토큰만 담는다."""
    from core.endings import ending_stats

    rep = ai_tell_report(text or "")
    st = ending_stats(text)
    parts = [f"[원문 — 공백 포함 {len(text)}자, {neis_bytes(text)}Byte]\n{text}"]
    if limit_chars:
        parts.append(f"[한도]\n{int(limit_chars)}자 이내, {int(limit_chars) * 3}Byte 이내")
    parts.append(
        f"[허용 분량]\n{int(len(text) * (1 - POLISH_TOLERANCE))}~{int(len(text) * (1 + POLISH_TOLERANCE))}자"
    )
    if st["top_count"]:
        parts.append(
            f"[현재 종결 어미]\n「~{st['top']}」 {st['top_count']}/{st['sentences']}문장 — 내용에 맞게 다양하게 바꿀 것"
        )
    hints = [f"- {f['title']}: {f['hint']}" for f in rep["findings"]]
    if hints:
        parts.append("[고칠 지점 (AI 티 점검)]\n" + "\n".join(hints))
    if reasons:
        parts.append(
            "[직전 결과가 검증에 실패한 이유 — 이번에는 반드시 피할 것]\n"
            + "\n".join(f"- {r}" for r in reasons)
        )
    parts.append("사실은 그대로 두고 문장만 자연스럽게 다듬은 본문만 출력하라.")
    return "\n\n".join(parts)


def polish_natural(
    text: str,
    api_key: str,
    *,
    limit_chars: int | None = None,
    custom_words: list[str] | None = None,
    mask_map: list[tuple[str, str]] | None = None,
) -> dict:
    """어미 다양화 + 상투어·번역투 완화를 Gemini 1회(검증 실패 시 사유를 붙여 1회 더)로 처리한다.

    text는 실제(복원된) 본문. mask_map이 있으면 마스킹해 보내고 결과를 복원한 뒤 검증한다
    (사실 토큰은 마스킹된 전송본끼리, 분량·금칙어·종결·AI 티는 복원본끼리 비교).
    검증(core.endings.validate_polish)을 끝내 통과하지 못하면 원문을 그대로 돌려준다.
    첫 호출의 API 오류는 그대로 올린다(호출부가 safe_error로 표시). 재시도 호출 오류는 원문 유지.
    반환: {text, changed, before_stats, after_stats, note, calls, reasons}
    """
    from core.endings import change_summary, ending_stats, validate_polish

    original = text or ""
    mask_map = mask_map or []
    words = list(custom_words or []) + [w for w, _t in mask_map]
    sent = apply_mask(original, mask_map)
    model = _make_model(api_key, POLISH_SYSTEM_PROMPT, temperature=0.4)

    def attempt(reasons):
        raw = clean_ai_text(_gemini_text(model, _polish_prompt(sent, limit_chars, reasons)))
        restored = remove_mask(raw, mask_map)
        v = validate_polish(
            original,
            restored,
            limit_chars=limit_chars,
            custom_words=words,
            tolerance=POLISH_TOLERANCE,
            fact_before=sent,
            fact_after=raw,
        )
        return restored, v

    calls = 1
    out_text, v = attempt(None)
    if not v["ok"]:
        # 실패 사유에는 숫자·《비공개n》 등 전송본에 있던 토큰만 들어간다(원래 단어 아님).
        retry_reasons = [r for r in v["reasons"]]
        try:
            calls = 2
            out_text, v = attempt(retry_reasons)
        except Exception:
            pass
    if v["ok"]:
        return {
            "text": out_text,
            "changed": True,
            "before_stats": v["before_stats"],
            "after_stats": v["after_stats"],
            "note": f"어미 자동 다양화 적용됨 ({change_summary(v)})",
            "calls": calls,
            "reasons": [],
        }
    return {
        "text": original,
        "changed": False,
        "before_stats": ending_stats(original),
        "after_stats": ending_stats(original),
        "note": POLISH_SKIPPED_NOTE,
        "calls": calls,
        "reasons": list(v["reasons"]),
    }


def diversify_endings(text: str, api_key: str, **kwargs) -> dict:
    """어미 다양화(= polish_natural, 상투어·번역투 완화를 같은 호출에서 함께 처리)."""
    return polish_natural(text, api_key, **kwargs)


def polish_natural_masked(
    text: str, api_key: str, mask_map: list[tuple[str, str]], **kwargs
) -> dict:
    """마스킹 계약 래퍼: mask_map으로 가려 보내고 복원본으로 검증한다."""
    return polish_natural(text, api_key, mask_map=mask_map, **kwargs)


def auto_polish_text(
    text: str,
    api_key: str,
    *,
    limit_chars: int | None = None,
    custom_words: list[str] | None = None,
    mask_map: list[tuple[str, str]] | None = None,
    enabled: bool = True,
) -> dict:
    """초안 생성 직후 자동 다듬기. 대상이 아니거나 꺼져 있으면 호출하지 않는다(calls=0).

    예외를 올리지 않는다: API 오류는 원문 유지 + POLISH_ERROR_NOTE (오류 문구는 싣지 않음).
    반환: {text, changed, note, calls}
    """
    from core.endings import needs_polish

    if not enabled or not (api_key or "").strip() or not needs_polish(text):
        return {"text": text, "changed": False, "note": "", "calls": 0}
    try:
        res = polish_natural(
            text, api_key, limit_chars=limit_chars, custom_words=custom_words, mask_map=mask_map
        )
    except Exception:
        return {"text": text, "changed": False, "note": POLISH_ERROR_NOTE, "calls": 1}
    return {
        "text": res["text"],
        "changed": res["changed"],
        "note": res["note"],
        "calls": res["calls"],
    }
