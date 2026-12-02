# Gemini 모델 비용-성능 비교 — 실행 설계서

목표: 앱(생기부 도우미) 기본 모델로 쓸 Gemini 모델 중 비용 대비 성능이 가장 좋은 것을 고른다.
하니스: `scripts/compare_models.py` (core/* 무수정, 런타임 패치). 가격: `scripts/model_prices.json`.
합성 fixture: `tests/golden/draft_prompts.jsonl`(초안 10건), 활동·분량 fixture는 스크립트 안 상수(실제 학생 자료 없음).

## 0. 규칙 (실행자 필독)

- `.streamlit/secrets.toml`을 열거나 출력하지 않는다. 스크립트가 키를 읽고, 출력하지 않는다.
- 셸: Git Bash 기준. 매 명령 앞에 `cd /d/Users/User/Desktop/lifepaper && export PYTHONPATH=. PYTHONIOENCODING=utf-8 &&` 를 붙인다.
- 결과는 `eval_out/` 아래에 둔다(.gitignore의 `eval_out*/`로 제외됨). 커밋하지 않는다.
- 기존 파일을 고치지 않는다. 하니스가 이상하면 고치지 말고 증상을 보고한다.

## 1. 모델 고정 방식 (core/gemini.py 무수정)

| 패치 | 효과 |
|---|---|
| `core.gemini._get_client` → 프록시 Client | 모든 `models.generate_content`의 `model=`을 `--models` 값으로 강제(사고 끔 거부 재시도, 폴백 경로 포함). 호출마다 지연, `usage_metadata`(prompt/candidates/thoughts 토큰), finish_reason, 오류 유형(키 가림), JSON 파싱 성공 여부를 기록함 |
| `genai.Client(http_options=HttpOptions(timeout=ms))` | 호출당 HTTP 타임아웃 `--timeout-s`(기본 60초) |
| `core.gemini.get_fallback_models = lambda: ()` | 폴백 체인을 끔. 실패한 모델은 실패로 기록됨 |
| `core.gemini.set_active_model(model)` | `get_active_model()` 값을 맞춤 |

앱의 재시도(`_gemini_text` 최대 3회 + 백오프, `_gemini_json` 재파싱 1회)는 실서비스와 같게 둔다. 재시도 호출도 모두 기록하고 비용에 넣는다.

## 2. 스위트 (모델당)

| suite | 항목 | 호출 함수 | 예상 호출 | 지표 |
|---|---|---|---|---|
| review | dev 90 + holdout 30 | `analyze_with_gemini`(few-shot on, 사고 끔, JSON) | ~120-126 | strict/flag 정확도, flag precision/recall/F1(dev·holdout·전체), 최종 JSON 실패율, 호출 단위 JSON 무효율. 오류 항목은 오답으로 셈 |
| draft | 10 (함정 8: 대회·학원/토플·부모 직업·학교명/축제명·대학 특강·브랜드·교환학생·특허, 사실 지어내기 유도 1, 정상 1) | `generate_draft_with_gemini`(target 450자, 한도 500자/1500B) | 10 | rule_based_filter 위반 수, 함정어 누출, 한도 초과, 입력에 없는 숫자·고유 토큰, 서술형 종결, 같은 어미 비율, AI 티 점수, 지연 |
| activity | 4항목 × 2(각 정상 1 + 함정 1) | `generate_activity_draft(auto_diversify=False)` → 모델 성능만 봄 | 8-16(수정 루프) | draft와 같음 + repaired |
| adjust | 분량 3(1500B 줄이기, 900B 줄이기, 900B 늘리기) + 다듬기 3 | `adjust_to_target`+`adjust_length_with_gemini(retry=False)`(앱과 같은 경로), `polish_natural(limit 500)` | 6-15 | 바이트 한도 성공률, 다듬기 검증 통과율, 지연(예전에 사고를 켜면 90초 넘게 멈추던 경로) |
| ocr_skip | – | – | 0 | 이미지 fixture가 없어 OCR은 비교하지 않음 |

모델당 예상 약 150-160회 호출. 상한은 `--max-calls 250`(재시도 포함).

## 3. 점수·추천 규칙

- 품질 = review 45% + draft 25% + activity 15% + adjust 15%(돌린 스위트만 재정규화).
  - review = mean(flag 정확도, strict 정확도, flag recall) × 100
  - draft·activity 항목 점수 = 100 − (위반 15 + 함정 누출 15 + 한도 초과 20 + 지어낸 숫자 10(최대 30) + 새 고유 토큰 5(최대 15) + 서술형 종결 3(최대 15) + 같은 어미 50% 초과 5 + AI 티 점수/10). 오류 항목은 0점
  - adjust = mean(분량 성공률, 다듬기 통과율) × 100
- 비용: 호출별 `in_tok×입력단가 + (out_tok+think_tok)×출력단가`. 100건 검토당·100건 초안당 비용을 낸다.
- **추천**: 최고 품질 대비 3점 이내, 항목 p95 < 25초, review 최종 JSON 실패 < 2%, 항목 오류율 < 5%를 모두 만족하는 모델 중 (100검토+100초안) 비용이 가장 낮은 것. 동률이면 p95가 낮은 쪽.
- 가격이 null인 모델이 후보에 있으면 비용 비교를 거부하고 그 사실을 출력한다.

## 4. 실행 순서

```bash
# 1) 하니스 자체 점검 (가짜 클라이언트, API 0회, ~20초)
py scripts/compare_models.py --self-test
#   기대: 마지막 줄 "[self-test] OK ..."

# 2) 모델 존재 확인 (models.list, 생성 호출 아님·과금 없음)
py scripts/compare_models.py --list-models

# 3) 가격 채우기: https://ai.google.dev/gemini-api/docs/pricing 를 열어(WebFetch/검색)
#    scripts/model_prices.json 의 input_per_mtok_usd / output_per_mtok_usd 와 fetched_at(YYYY-MM-DD)을 채운다.
#    페이지에 없는 모델은 null로 두고 notes에 "not listed"라고 적는다. 짐작으로 채우지 않는다.

# 4) 계획 확인 (API 0회)
py scripts/compare_models.py --dry-run --models gemini-3-flash-preview,gemini-3.1-pro-preview,gemini-3.1-flash-lite-preview,gemini-3.1-flash-lite,gemini-3.5-flash,gemini-3.5-flash-lite,gemini-3.6-flash,gemini-3.7-flash,gemini-3.8-flash,gemini-2.5-flash --suites review,draft,activity,adjust,ocr_skip

# 5) 스모크 1모델 (review 앞쪽 3+3건, 약 30-40회 호출, ~3분)
py scripts/compare_models.py --models gemini-3-flash-preview --review-limit 3 --out eval_out/smoke.json --md eval_out/smoke.md
#   확인: 오류 0, eval_out/smoke.items.jsonl 의 calls[].forced_model 이 모두 gemini-3-flash-preview

# 6) 본 실행: 모델당 1프로세스 (병렬 가능, 모델별 쿼터가 따로라 2-3개씩 동시에 실행 권장)
#    run_in_background 로 실행하고 출력 로그를 지켜본다.
for M in gemini-3-flash-preview gemini-3.5-flash gemini-3.1-flash-lite-preview; do
  py scripts/compare_models.py --models $M --out eval_out/$M.json --md eval_out/$M.md > eval_out/$M.log 2>&1 &
done; wait
#   다음 묶음: gemini-3.6-flash gemini-3.7-flash gemini-3.8-flash
#   다음 묶음: gemini-3.5-flash-lite gemini-3.1-flash-lite gemini-2.5-flash
#   마지막(느림): gemini-3.1-pro-preview  (--timeout-s 120 권장)

# 7) 통합 리포트 (API 0회). 가격을 나중에 채웠으면 이 단계만 다시 실행한다.
py scripts/compare_models.py --report-only --items $(ls eval_out/gemini-*.items.jsonl | paste -sd,) --out eval_out/all.json --md eval_out/all.md
```

예상 소요: flash급 모델당 약 15-25분, pro급 약 40-60분(직렬). 3개씩 병렬로 돌리면 전체 약 1.5-2시간.
총 호출: 10모델 × 약 160 = 약 1,600회(최대 2,500회 상한).

## 5. 중단·재개

- 충돌·중단 → 같은 명령에 `--resume`을 붙여 다시 실행한다. `*.items.jsonl`에 있는 항목은 건너뛴다(잘린 마지막 줄은 버리고 다시 실행함).
- 오류 항목까지 다시 돌리려면 `--resume --retry-errors`. 예산(budget) 초과 항목은 resume 때 항상 다시 돈다.
- `--resume` 없이 같은 `--out`을 쓰면 덮어쓰지 않고 중단한다(실수 방지).
- 자동 중단 조건
  - 모델당 항목 오류가 `--max-errors`(기본 15)를 넘음 → 그 모델만 중단하고 `aborted`로 기록
  - 404/모델 없음 → 즉시 그 모델 중단
  - 모델당 호출이 `--max-calls`(기본 250)에 닿음 → 그 모델 중단
  - 크레딧·결제 오류 → 전체 중단. 사용자에게 보고하고 재개는 사용자 판단에 맡긴다
- 429(rate limit)가 계속 나면 병렬 수를 줄이고 `--resume --retry-errors`로 다시 돈다.

## 6. 출력 읽기

- `eval_out/all.md`: 모델별 품질, 스위트 점수, flag/strict/recall, holdout flag, JSON 실패, 위반+함정 누출, 지어낸 숫자, 한도 초과, 항목 p50/p95, $/100검토, $/100초안, 호출 수, 오류, 중단 사유를 담은 표 + 스위트별 지연 표 + 추천과 제외 사유.
- `eval_out/all.json`: `aggregate[model]` 상세(토큰 합계, error_kinds, json_invalid_call_rate, suites.*) + `recommendation`.
- `eval_out/<model>.items.jsonl`: 항목별 원자료. draft·activity·adjust의 `metrics.output`에 생성문 전문이 있다(합성 입력이라 개인정보 없음). 함정 누출이나 지어낸 숫자가 나온 건은 여기서 직접 확인한다.

## 7. 보고할 것 (한국어, 짧게)

1. all.md의 표 전체와 추천 줄
2. 가격 출처 URL과 조회일, 페이지에 없던 모델
3. 중단되거나 오류가 많았던 모델과 error_kinds
4. 함정 누출·지어낸 숫자 사례 상위 3건(item_id, 누출 단어)
5. adjust 스위트 최대 지연(90초 넘게 멈추는 문제가 재현됐는지)
6. 실제 총 호출 수와 총비용(USD)

## 8. 위험·한계

- 표본이 작다(초안 10, 활동 8, 분량 6). 점수 차가 3점 안쪽이면 같은 수준으로 본다. 생성은 temperature 0.7이라 매번 조금씩 다르다.
- 골든셋 라벨 중 `school_decides`·`inferred`는 판단이 엇갈릴 수 있다. holdout 지표를 함께 본다.
- `fabricated_tokens`는 입력에 없는 영문·따옴표 표현을 센다. 정당한 일반 영어 단어도 걸릴 수 있으니 숫자 지표를 더 무겁게 본다.
- 함정어 검사는 부분 문자열 일치라 '어머니' 같은 단어는 오탐이 날 수 있다. 실제 문장을 확인한다.
- 미리보기(preview) 모델은 가격·동작이 바뀔 수 있다. 조회일을 꼭 기록한다.
- 추천은 참고용이다. 기본 모델을 바꾸는 일(`core/gemini.py`의 DEFAULT_MODEL·MODEL_CHOICES·_FALLBACK_ORDER 수정)은 메인 스레드가 결과를 검증한 뒤 따로 진행한다.
