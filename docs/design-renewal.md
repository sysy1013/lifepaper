# 생기부 도우미 구조 리뉴얼 설계 (절제된 현대 웹 · 카드 · 스텝 흐름)

> 상태: 구현 완료(①~⑧) + 디자인팀 4렌즈 검토 반영(아래 6장). 기준: Streamlit 1.68.0(requirements.txt) — 1.59 이상에서 동작하는 블록만 사용.
> 선행 문서: `docs/design-spec.md`(팔레트·글자·대비 규칙은 그대로 따른다. 이 문서는 **배치·구조**를 바꾼다).

## 0. 왜 다시 하나

지난 개편은 색·모서리만 바꿨다. 화면 구조(모드 라디오 한 줄 → 긴 세로 나열 → 사이드바 설정 9묶음)는 그대로라
"처음 들어왔을 때 뭘 눌러야 하는지"가 여전히 안 보인다. 이번에는 **첫 화면·단계·결과의 뼈대**를 바꾼다.

목표 인상: "차분한 작업 도구. 열면 짧은 제목 한 줄과 작업 카드 3장이 보이고, 하나를 고르면 위에 얇은 진행 표시가 생기며, 화면마다 보라 버튼은 하나뿐이다."
톤: Linear·Notion·Stripe 대시보드·Vercel·Claude 류의 **절제된** 현대 웹 — 튀는 그라데이션·큰 히어로 연출·장식 일러스트 없음. 구조(카드·여백·글자 위계)로 정돈감을 만든다.

## 0-1. 레퍼런스 조사 (근거)

조사 자료: VoltAgent/awesome-design-md의 `design-md/{linear.app, stripe, vercel, notion, claude}/DESIGN.md` 원문(2026-12-08 수집, 각 24–41KB). 마케팅 페이지 분석이므로 **히어로 장식(Stripe·Vercel 메시 그라데이션, Notion 네이비 띠·스티커 점)은 마케팅 전용으로 보고 제외**하고, 다섯 곳이 공통으로 쓰는 "제품 UI 쪽 규칙"만 뽑았다.

| 패턴 | 근거(원문 요지) | 이 앱 적용 |
|---|---|---|
| P1. 카드 = 평면 + 1px 헤어라인, 모서리 12px | Linear feature-card `rounded.lg 12px`·1px hairline / Stripe card-feature 12px·hairline·"optional Level 1" / Notion card-base 12px·hairline / Claude feature-card 12px. 16px 이상은 "큰 목업 패널"에만. | 단계 카드·작업 카드·이슈 카드 모두 12px + 헤어라인. 16px 쓰지 않음. |
| P2. 그림자는 거의 없음, 깊이는 면 단계로 | Linear "depth is carried by surface ladder + hairline… resists drop shadows" / Claude "color-block first, shadow rare" / Notion Level 0 기본, hover만 `0 1px 2px rgba(15,15,15,.04)` / Vercel 쓸 때도 "작은 오프셋을 겹친" 옅은 그림자. | 기본 그림자 0. 바탕(`--lp-bg`) 위 카드(`--lp-surface`)·옅은 면(`--lp-subtle`) 단계로 구분. hover·선택만 level 1. |
| P3. 포인트 색 하나, 쓰는 곳 제한 | Linear "lavender… the single chromatic accent… brand mark, focus rings, and a few" / Notion 보라 = 주요 버튼. | 보라 = 주요 버튼·선택 상태·현재 단계·포커스만(기존 design-spec 4장 유지). |
| P4. 선택/추천 표시는 테두리·면 한 단계 | Notion pricing-card-featured `2px solid primary` / Linear featured = surface-2 lift / Claude featured = 면 반전. | 선택된 작업 카드 = 2px 보라 글자색 테두리 + 옅은 보라 바탕. 채움 색 버튼처럼 보이지 않게. |
| P5. 버튼 8px(알약 아님) | Linear·Notion·Claude 버튼 `rounded.md 8px`("Notion… 8px buttons distinguish it from pill-button-everywhere brands"). 알약은 Stripe만. | 기존 `buttonRadius` 8px 유지. 알약(999px)은 판정 칩·상태 배지에만. |
| P6. 바깥 여백 크게, 안쪽 촘촘 | Vercel "large gaps + tight interior, never the other way around" / Linear 패널 안 24px, 구획 사이 크게 / Claude 카드 안 32px. | 카드 사이 24–32px, 카드 안 제목↔설명 4–8px, 설명↔조작 16px. 카드 안 padding 20–24px. `st.divider()` 대신 여백+카드 경계. |
| P7. 글자 위계는 굵기·자간으로 | 다섯 곳 모두 제목 600(Stripe 300), 큰 제목일수록 음수 자간(-0.6 ~ -1.4px), 본문 400·자간 0, 캡션은 흐린 색. | 제목 600·-0.02em(기존), 카드 제목 17px/600, 설명 14.5px 흐린 글자. 이모지는 작은 아이콘(20px) 역할만. |
| P8. 작은 기능 카드 = 아이콘·제목·한 줄 | Claude feature-card "small icon at top, title, body description" / Linear feature-card. | 작업 카드·체크리스트 카드 구조. |
| P9. 탭은 알약/밑줄 세그먼트 | Notion pill-tab(활성 = 진한 채움) · segmented-tab(밑줄 2px). | 진행 중 모드 전환은 지금의 세그먼트 바 유지(이미 Notion 세그먼트 스타일). |
| P10. 3열 → 2열 → 1열 | Vercel 반응형 "3-up → 2-up → 1-up", 카드 모양은 모든 폭에서 유지. | 작업 카드·체크리스트 카드 모바일 1열. |
| P11. 터치 44px 이상 | Vercel "44 × 44 px floor". | 기존 규칙(주요 48px) 유지. |

**제외한 것**: 메시 그라데이션·네이비 히어로 띠·파스텔 틴트 카드(Notion)·세리프 디스플레이(Claude)·검정 반전 띠(Vercel/Linear 다크) — 모두 마케팅 연출이며, 고령 교사용 작업 도구에서 경고(노랑·빨강 알림)와 시선 경쟁을 일으킨다.

## 1. 고정 원칙 (어기면 안 되는 것)

| 원칙 | 구체 규칙 |
|---|---|
| 고령 교사 | 화면당 주요(보라) 버튼 1개. 클릭 영역 ≥48px(주요)/44px(보조). 본문 16px↑. 쉬운 말(“검토하기”, “초안 만들기”). 숨은 기능보다 펼침 1단계까지만. |
| 경고 유지 | `st.warning(PRIVACY_SEND_WARNING)`·자동 마스킹 꺼짐·내보내기 평문·AI 초안 안내·이미지 동의·NEIS 최종 확인(⚠️)은 **펼침 안으로 넣지 않고** 지금 위치(또는 더 눈에 띄는 위치)에 그대로. 판정 의미색 변경 금지. `tests/test_theme.py::test_app_warnings_not_weakened` 문자열 유지. |
| 위젯 계약 | 위젯 key·라디오 옵션 문자열·버튼 라벨(`RUN_REVIEW_LABEL` 등)·`MODE_OPTIONS` 유지. 라디오는 **라디오 그대로 두고** `captions=` + CSS로 카드처럼 보이게 한다(`at.radio(key=...)` 테스트 7종 보존). |
| 외부 요청 없음 | 아이콘 = 이모지·인라인 SVG만(그라데이션 없음). 웹폰트·이미지 URL·CDN 금지(`test_theme_css_has_no_external_urls`). |
| 안전 블록만 | `st.container(border=True, key=...)`, `st.columns`, `st.expander`, `st.radio(captions=)`, `st.segmented_control`(이미 사용 중), `st.markdown(unsafe_allow_html)` + `core/theme.py` `_CSS`. 커스텀 컴포넌트·JS 주입 금지. |
| 버튼 모서리 | 버튼 radius는 `config.toml buttonRadius` 한 곳(`test_button_radius_single_source`). 새 CSS에서 버튼에 border-radius 금지. 카드·컨테이너 12px(P1). |
| 절제 | 그라데이션·큰 히어로·장식 그림자·애니메이션 금지. hover는 테두리 진하게 + level 1 그림자, 0.12s 전환만(감속 모션 설정 시 없음). |

## 2. 접근안 비교 (결정)

| 안 | 내용 | 장점 | 단점 |
|---|---|---|---|
| A. 스킨만 (지난번) | CSS 색·간격 | 위험 0 | 사용자가 "색만 바뀜"이라 거절 |
| B. 멀티페이지(`st.navigation`) | 홈/검토/초안/안내를 페이지로 분리 | 가장 "앱" 같음 | app.py 8.5k줄 전역 상태·`stop_run`·작업 파일 패널·AppTest 전부 재배선 → 회귀 위험 매우 큼 |
| **C. 단일 페이지 재배치 (채택)** | 같은 스크립트에서 헤더·모드 선택·단계·결과·사이드바의 **배치와 컨테이너**를 바꾸고, 라디오를 카드형으로 렌더 | 구조 변화가 분명 + 위젯 계약 유지 + 단계적 적용 가능 | CSS 선택자(`stRadioOption` 등) 의존 — Streamlit 업데이트 시 점검 필요(이미 `lp_seg`에서 같은 위험 감수 중) |

## 3. 우선순위 변경 목록 (8개)

각 항목: 파일·함수 / 모습 / 위험 / 영향 테스트.

---

### ① 홈/랜딩: 조용한 페이지 머리 + 작업 카드 3장 (1순위)

근거: P1·P2·P4·P6·P7·P8·P10. 큰 히어로·그라데이션 없음 — Linear/Notion 앱 첫 화면처럼 "제목 한 줄 + 고를 것"만.

**파일·함수**
- `core/theme.py`: `render_brand_header(subtitle)`는 그대로(로고 마크 + 제목 + 태그 + 헤어라인). 신규 `render_page_intro(title, sub, trust)` — 제목 22px/600·자간 -0.02em, 설명 16px 보조 글자, 신뢰 한 줄 14px 흐린 글자(🔒). 장식 없음. 새 CSS `[class*="st-key-lp_cards_mode"]`(작업 카드), `.lp-intro`.
- `app.py` 모드 선택부(6244–6265행 `with st.container(key="lp_seg_mode"): mode = st.radio(...)`):
  - 빈 상태 조건(6283행)을 `_is_fresh_session()`으로 추출해 재사용.
  - fresh면 바깥 컨테이너 key `lp_cards_mode`(카드 3장), 아니면 지금의 `lp_seg_mode`(얇은 세그먼트 바, P9). **안쪽 라디오 key=`MODE_KEY`·옵션=`MODE_OPTIONS`·`label_visibility="collapsed"` 그대로**, `captions=MODE_CAPTIONS`만 추가.
  - `MODE_CAPTIONS`(core/appkit.py 신규): `("생기부 글에서 쓰면 안 되는 표현을 찾아 고쳐요", "자기평가서·메모로 세특·창체·행특 초안을 만들어요", "처음이면 여기부터 · 3분 안내")`.
  - fresh일 때만 카드 위에 `render_page_intro("무엇을 할까요?", "작업을 고르면 단계별로 안내합니다.", "🔒 보내기 전 이름·학번을 자동으로 가립니다 · 결과는 이 창에만 잠시 보관")`. 신뢰 문구는 **추가 안내**이며 사이드바 `st.warning(PRIVACY_SEND_WARNING)`를 대체하지 않는다.
  - 이 고르는 화면엔 보라 버튼을 두지 않는다(카드가 주 조작). `btn_try_example`는 검토 1단계 빈 상태 카드(⑦)에 그대로(위치·key 불변).
  - 첫 방문 `st.info("💡 처음이신가요? …")`(6259행)는 카드의 '사용 안내' 설명이 대신 → fresh일 때 생략.

**모습 (데스크톱, fresh)**
```
[■✓] 생기부 도우미  학교생활기록부 검토·작성                         ← 기존 헤더(헤어라인 아래)

무엇을 할까요?                                                        ← 22px/600
작업을 고르면 단계별로 안내합니다.                                     ← 16px 보조
🔒 보내기 전 이름·학번을 자동으로 가립니다 · 결과는 이 창에만 잠시 보관  ← 14px 흐린

┌──────────────────────┐ ┌──────────────────────┐ ┌──────────────────────┐
│ 🔍 기재 금지 표현 검토  │ │ ✍️ 초안 쓰기 (세특·창체·│ │ 📖 사용 안내           │  ← 17px/600 (옵션 문자열 그대로)
│                      │ │    행특)              │ │                      │
│ 생기부 글에서 쓰면 안   │ │ 자기평가서·메모로 세특  │ │ 처음이면 여기부터       │  ← 14.5px 흐린 (captions)
│ 되는 표현을 찾아 고쳐요 │ │ ·창체·행특 초안을 만들어요│ │ · 3분 안내             │
└──────────────────────┘ └──────────────────────┘ └──────────────────────┘
 카드: --lp-surface 바탕 · 1px 헤어라인 · 12px · 안쪽 20px · 그림자 없음 · min-height 112px
 hover: 헤어라인→--lp-btn-border + level1 그림자(0 1px 2px rgba(15,15,15,.04))
 선택: 2px --lp-accent-text 테두리 + --lp-accent-soft 바탕 (P4), 라디오 동그라미 숨김
        ↓ 32px 여백
(선택한 작업의 1단계 카드)
```
- 진행 중(fresh 아님)이면 소개 문단 없이 얇은 세그먼트 바만 → 작업 공간 확보.

**위험**: 중. 같은 위젯 key를 다른 바깥 컨테이너 key 아래 그려도 위젯 ID는 user key 기반이라 값 유지(1.59+) — fresh→진행 전환 직후 선택 유지 AppTest 1건으로 확인. `stRadioOption` DOM 의존(기존 `lp_seg`와 같은 수준).
**영향 테스트**: `test_mode_radio_hidden_label_addressable_by_key`(옵션·라벨 숨김 유지 → 통과), `test_empty_state_example_fills_textarea`(버튼 위치 불변 → 통과). 신규: `test_theme.py`에 `st-key-lp_cards_mode` 규칙 존재·CSS 전체에 `gradient` 없음·버튼 radius 없음; `test_copy_ia_app.py`에 fresh=`lp_cards_mode`, 입력 후=`lp_seg_mode` 전환·`MODE_CAPTIONS` 표시 테스트.

---

### ② 스텝 진행 바 + 번호·상태가 있는 단계 카드

근거: P6(구획 사이 여백·카드 경계로 구분, 구분선 제거), P1·P2(평면 카드), P3(현재 단계만 보라). 진행 표시는 Linear 이슈 상태처럼 작은 원+글자, 굵은 막대 없음.

**파일·함수**
- `core/theme.py`: `render_stepper(steps: list[str], current: int, container=None)` 신규 — `<ol class="lp-stepper">` 각 칸 `is-done`(✓ 초록 체크 아이콘 SVG) / `is-now`(보라 채움 번호) / `is-todo`(회색 번호). `aria-current="step"`. `render_step(n, title, container=None, status: str = "")` 확장 — status 있으면 오른쪽 작은 상태 칩(`완료`/`지금 할 일`/`선택`), 기존 호출 그대로 동작.
- `app.py`:
  - 검토 모드 맨 위(6271행 `render_review_length_settings()` 앞): `render_stepper(["글 넣기", "표현 찾기", "고치기", "내려받기"], current)`; current = 결과 없음→1, 결과 있음·수정본 없음→3, 수정본 있음→4. (2는 버튼 누르는 순간이라 결과 화면에서 ✓.)
  - 각 단계 블록을 `with st.container(border=True, key=f"lp_card_review_{n}"):`로 감싼다: 1 입력(6276~6475), 2 결과 요약+리포트(6586~6635), 3 표시된 곳(6637~6653), 4 수정본(6658~), 추가 점검(6769~)은 기본 접힌 `st.expander("➕ 추가 점검 — 문체·품질·오탈자")` — **단 안의 st.warning/st.error는 펼침 밖으로 끌어올리지 않아도 되는 항목만**(경고성 출력 없음 확인 후; 있으면 카드로 유지).
  - `st.divider()` 호출(6265·6587·6637·6657·6769행)은 카드 경계가 대신하므로 제거.

**모습**
```
 ①글 넣기 ───── ②표현 찾기 ───── ③고치기 ───── ④내려받기
   ✓ 완료          ✓ 완료         ● 지금        ○
┌─ 3  표시된 곳 고치기 ─────────────────────── [지금 할 일] ┐
│  …하이라이트·대체 표현…                                   │
└──────────────────────────────────────────────────────────┘
```
**위험**: 중. 큰 블록 들여쓰기 변경(diff 큼, 논리 불변). `stop_run()`은 컨테이너 안에서도 동작. `head_l/head_r` 컬럼은 카드 안으로 그대로 이동.
**영향 테스트**: 요소를 key/라벨로 찾는 AppTest는 영향 없음. `at.main` 인덱스 위치로 찾는 테스트가 있으면 깨짐 → 구현 전 `grep -n "at.main\[" tests` 확인. `test_theme.py`에 `.lp-stepper` 대비(번호 글자 ≥4.5:1)·`aria-current` 추가.

---

### ③ 입력 카드: 방식 카드 + 큰 드롭존 + 붙는 실행 버튼

근거: P8(아이콘·제목·한 줄 카드), P4(선택 = 테두리), P11(터치 44px+). 드롭존은 Vercel/Linear 업로드 패널처럼 옅은 면 + 점선, 장식 없음.

**파일·함수**
- `app.py` 6302행 `st.radio("입력 방식", [...], key="review_input_method")`: 컨테이너 key `lp_seg_input` → `lp_cards_input`, `captions=("한글·워드·PDF·명렬표 엑셀", "글을 복사해 그대로 붙이기", "캡처·사진·스캔본")` 추가. 옵션 문자열 불변. 같은 패턴을 `eval_input_method`, `activity_input_method`(5033·7246·7380행)에도.
- 파일 방식 안내 마크다운(6323~6331, 긴 2방법 설명) → 드롭존 아래 `st.caption` 한 줄 + `st.expander("반 전체를 한 번에 올리려면")`로 이동(경고·오류 아님 → 펼침 허용). `st.error("❌ 명렬표는 단독으로…")`는 그대로.
- 업로더를 `st.container(key="lp_drop")`로 감싸고 CSS: dropzone `min-height:160px`, 1.5px dashed `--lp-btn-border`, 12px 모서리, `--lp-subtle` 바탕, 가운데 정렬 `::before{content:"📄"; font-size:28px}`.
- 붙는 실행 영역: 6462~6474행(`run = st.button(RUN_REVIEW_LABEL, type="primary", …)` + `render_action_status`)을 `st.container(key="lp_action")`로 감싸고 CSS `position:sticky; bottom:0; z-index:5; background:var(--lp-bg); border-top:1px solid var(--lp-line); padding:12px 0` — 긴 입력에서도 버튼이 화면 아래에 붙어 보임. 초안 모드 주요 버튼(7699행 등), 활동 초안(5385행)도 같은 key 접두 `lp_action_*`.

**모습**
```
┌ 1  검토할 글 넣기 ─────────────────────────────────────────┐
│ ┌───────────────┐┌───────────────┐┌───────────────┐         │
│ │📁 파일 올리기   ││📋 붙여넣기     ││📷 화면 캡처·사진│         │
│ │한글·워드·PDF…  ││글을 복사해…    ││캡처·사진·스캔본 │         │
│ └───────────────┘└───────────────┘└───────────────┘         │
│ ╭┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄╮         │
│ ┆                 📄                               ┆         │
│ ┆   여기로 파일을 끌어오거나 [파일 선택]            ┆         │
│ ╰┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄╯         │
│ ▸ 반 전체를 한 번에 올리려면                                  │
└──────────────────────────────────────────────────────────────┘
══════════════════════════════ (화면 아래 고정) ══════════════
   [        🔍 금지 표현 찾기        ]   ℹ️ 준비됨 / 필요한 것
```
- 이미지 방식의 동의 체크·`st.warning("…가려지지 않아요")`·`자세히` 펼침은 **위치·문구 그대로**(카드 안 맨 위).

**위험**: 중하. sticky는 `stMain` 스크롤 컨테이너 기준 — 동작 안 하면 그냥 일반 위치(기능 손실 없음). 개인정보 미리보기·risk gate(`render_send_preview`)는 버튼 **위**에 남아야 하므로 sticky 컨테이너에 넣지 않는다(게이트 체크박스를 지나쳐 버튼만 보이는 일 방지).
**영향 테스트**: `test_image_input.py`/`test_copy_ia_app.py::test_image_consent_checkbox_present_and_gating`(문구·key 불변 → 통과). 파일 안내 문구를 단언하는 테스트 있으면 갱신 — 구현 전 `grep -rn "학생마다 파일 하나\|방법 2" tests`.

---

### ④ 결과: 판정 요약 카드 + 이슈 카드(원문→제안, 복사)

근거: P1(이슈 = 평면 카드 목록, Linear 이슈 목록식 한 줄 머리), P5(판정 칩만 알약), P7(제목·본문·근거 3단 위계). 판정 배너만 의미색 옅은 바탕(경고 약화 금지 원칙).

**파일·함수**
- `app.py::render_review_summary`(2778): `st.container(key="lp_review_summary")` 위에 **판정 배너 한 줄** 추가 — `core/theme.py` 신규 `render_verdict_banner(level, title, sub)`:
  - 위반>0 → 빨강 계열 `🔴 위반 {n}건 — 꼭 고쳐야 해요`(검토 반영 후), 확인 필요만 → 호박 `🟡 확인 필요 {n}건 — 직접 확인해 주세요`, 0 → 초록 `🟢 찾은 항목 없음` + 기존 `st.success(NO_FINDINGS_MESSAGE)` **유지**(보장 아님 문구 포함).
  - 아래 4개 `st.metric`은 그대로(테스트가 라벨 `위반/확인 필요/오탈자` 단언).
- `render_issue_report`(934): 표 위에 **이슈 카드 목록** 신규 `render_issue_cards(rows, key, limit=10)`:
  - 행마다 `st.container(border=True, key=f"lp_issue_{key}_{i}")` → 왼쪽 판정 칩(HTML, 기존 `lp-chip` 클래스) + `줄 n`, 본문 `원문`(취소선 아님, 하이라이트 `lp-hl-ban`) `→` `수정 제안`(굵게), 오른쪽 아래 `st.code(수정 제안, language=None, wrap_lines=True)`(Streamlit 기본 복사 버튼 = 외부 요청 없음). 근거·판단 기준은 캡션 한 줄.
  - 10건 초과 시 `render_more_details` 패턴의 '더 보기' 버튼.
  - 기존 `st.dataframe`(판정 칸 색)은 `st.expander("📋 전체 표로 보기 · CSV 내려받기", expanded=False)` 안으로. **캡션(`RULES_BASIS_LABEL`·`REPORT_TRUST_NOTE`·`'AI 판단' 행은`·교사 판단 안내)은 펼침 밖 카드 목록 위에 유지.**
- 일괄 결과(6787~): 학생별 상세 펼침(`📄 이름…`) 라벨 유지, 위에 같은 판정 배너를 학생 수 기준으로("🔴 고칠 곳 있는 학생 7명 / 30명").

**모습**
```
┌ 2  검토 결과 ─────────────────────────────────────── [↶ 이전 결과] ┐
│ ▌🔴 고칠 곳 3곳 · 확인할 곳 2곳                                       │ ← 의미색 옅은 바탕 + 왼쪽 3px 띠(기존 알림과 같은 문법)
│  위반 3건 │ 확인 필요 2건 │ 분량 812/1500자 │ 오탈자 검사 전      │
│  [기재 불가 3][확인 필요 2]  ▬▬▬▬▬▬▬▬▬▬▬▬▬▬ (분포 막대)            │
│ 기재요령(2025) 기준 · 판정은 참고용이며 최종 판단은 교사가 합니다.   │
│ ┌──────────────────────────────────────────────────────────────┐ │
│ │ (기재 불가) 줄 2                                                │ │
│ │ 의사인 아버지의 영향을 받아  →  가족 관련 언급 삭제            │ │
│ │ 근거: 기재요령 p.18 부모 직업 기재 금지                        │ │
│ │ ┌ 수정 제안 ─────────────────────────────────────── [⧉ 복사] ┐ │ │
│ └──────────────────────────────────────────────────────────────┘ │
│ ▸ 📋 전체 표로 보기 · CSV 내려받기                                 │
└────────────────────────────────────────────────────────────────────┘
```
**위험**: 중. 카드 수가 많으면 렌더 느림 → limit 10 + 더 보기. 표를 펼침에 넣어도 AppTest는 펼침 안 요소를 찾으므로 `at.dataframe` 단언 유지.
**영향 테스트**: `test_copy_ia_app.py::test_no_findings_message`·`test_source_and_criteria_copy_present`(문구 위치만, 통과 예상), `test_review_fallback_app.py:93`(`at.dataframe` ≥1 — 펼침 안이어도 통과), `test_audit_app.py:189`(`at.dataframe[0]` — 카드에 dataframe 추가 금지로 순서 유지). 신규: 이슈 카드 수·`st.code` 수정 제안 존재 테스트.

---

### ⑤ 초안 쓰기: 3단계 스테퍼 흐름

근거: ②와 같은 스테퍼·카드 규칙 재사용(한 시스템), P8(작성 영역 카드).

**파일·함수**
- `app.py::render_draft_section_chooser`(4983): `작성 영역` 라디오(key `act_sec_choice`, 옵션 불변)를 컨테이너 `lp_cards_act_sec`로 바꿔 **카드 4장**(세특·자율·동아리·진로·행특 등 `ACT_SEC_CHOICES` 그대로, `captions`=각 NEIS 한도 "1,500자" 등 `NEIS_LIMITS`에서 계산). 분량 기준 라디오(`len_unit`)는 카드 아래 작은 세그먼트.
- 세특 흐름(7199~ `else:` 블록)과 `render_activity_draft`(5318) 공통 맨 위에 `render_stepper(["정보 넣기", "초안 만들기", "점검·내보내기"], current)`; current: 초안 없음→1, 초안 있음→3.
- 단계 카드: 1 `lp_card_draft_1`(과목명·진로·수행평가 내용·자기평가서 업로드·가져오기 펼침) → 주요 버튼 sticky(`lp_action_draft`) / 2 `lp_card_draft_2`(생성된 초안 + `DRAFT_EDIT_LABEL` 편집칸 + 분량 조절) / 3 `lp_card_draft_3`(AI 티 점검·기재 금지 점검·NEIS 내보내기·`FINAL_CHECK_TITLE`).
- `st.warning("🧑‍🏫 " + (meta.get("notice") or ACTIVITY_AI_NOTICE))`·AI 티 패널은 2단계 카드 **맨 위**(초안 바로 위)로 — 지금보다 더 앞.
- '버전 비교'(7990 `render_step(2, "버전 비교")`)는 2단계 카드 안 `st.segmented_control`(이미 1.59+)·혹은 기존 위젯 그대로, 단계 번호는 2-1로.

**모습**
```
 ①정보 넣기 ────── ②초안 만들기 ────── ③점검·내보내기
┌ 작성 영역 ──────────────────────────────────────────────┐
│ [📘 교과 세특 1,500자][🏫 자율 500자][🎨 동아리 500자][🧭 진로 700자][🧑 행특 500자] │
└────────────────────────────────────────────────────────┘
┌ 1  무엇을 바탕으로 쓸까요? ─────────────────────────────┐
│ 과목명 [        ]   희망 진로(선택) [        ]           │
│ 수행평가·활동 내용 [                              ]      │
│ ▸ 📄 수행평가 자료에서 요약 가져오기 (선택)               │
└────────────────────────────────────────────────────────┘
════════════  [   ✍️ 초안 만들기   ]  예상 비용 약 ₩…  ════════
```
**위험**: 중상(분기 많음: 세특 단일/일괄, 창체·행특 섹션). 단계 2개 블록(단일·일괄)만 카드화하고 일괄 표는 기존 구조 유지로 범위 제한.
**영향 테스트**: `test_activity_app.py`(17회 `act_sec_choice` 사용·expander 라벨 "이 영역에서 쓰면 안 되는 것"·`at.metric` — 라벨·옵션 불변이면 통과), `test_length_expand_app.py`, `test_polish_app.py`, `test_batch_flow_app.py:223`(`📄 101` 펼침 3개 — 유지). 이모지를 옵션 문자열에 넣으면 깨지므로 **이모지는 captions에만**.

---

### ⑥ 사이드바 최소화 (3묶음)

근거: Notion/Linear 사이드바 = 작은 그룹 라벨 + 접힌 항목, 본문과 같은 면 단계(P2). 단 개인정보 묶음은 접지 않는다(원칙).

**파일·함수**: `app.py` `with st.sidebar:` 블록(3973~4218).

새 순서:
1. `st.header("⚙️ 설정")` 제거 → 작은 라벨 `render_side_label("🔒 개인정보")`. 그 아래 **그대로**: `st.error(AI_OFF_MESSAGE)`(키 없을 때), `st.warning(PRIVACY_SEND_WARNING)`, `PRIVACY_LINE` 펼침, 가릴 단어, 자동 마스킹 토글, `st.warning("⚠️ 자동 마스킹 꺼짐 …")`, 명단·프리셋 가림 캡션. (개인정보는 줄이지 않는다.)
2. `render_side_label("⚙️ 설정")` 아래 펼침 **1개**: 기존 `st.expander("⚙️ 고급 설정")` 라벨 유지, 안에 순서대로 — `render_sub("학교 프리셋")` + 프리셋 위젯들(기존 `🏫 학교 프리셋 (선택)` 펼침을 해체해 안으로; Streamlit은 펼침 중첩 불가), `render_sub("본교 지침")` + 토글·캡션, `render_sub("AI")` 모델·자동 다듬기·자동 늘리기, `render_sub("금칙어")` 사용자 정의 금칙어, 심사 기준.
3. `render_side_label("📁 작업 파일·기록")`: `💾 작업 파일 저장·불러오기` 펼침(라벨 유지), `🕘 이번 세션 작업 이력` 펼침, 비용 안내(`_COST_BOX`), 제외 목록.
4. 맨 아래 고정: `🗑️ 작업 내용 모두 지우기`(보조 버튼, 그대로) + AI 호출 한도 경고(그대로).

**모습**
```
🔒 개인정보
 ⚠️ 입력한 글은 외부 서버(Google Gemini)로…   ← warning 그대로
 ▸ 🔒 자세히 …
 가릴 단어 [            ]
 🛡️ 자동 마스킹 (권장)  ●━
⚙️ 설정
 ▸ ⚙️ 고급 설정  (학교 프리셋 · 본교 지침 · AI · 금칙어)
📁 작업 파일·기록
 ▸ 💾 작업 파일 저장·불러오기
 ▸ 🕘 이번 세션 작업 이력
 비용(추정) $0.01
─────────────
 [ 🗑️ 작업 내용 모두 지우기 ]
```
**위험**: 중하. 본교 지침 토글은 `schoolguide.is_available()`일 때만 → 펼침 안으로 옮겨도 동작 동일, 단 '켜짐'이 안 보이게 되므로 펼침 밖에 캡션 1줄(`📘 본교 지침 반영 중`) 유지. 프리셋 펼침 해체로 `PRESET_*` 위젯 순서 변경만.
**영향 테스트**: `test_copy_ia_app.py:118`(`⚙️ 고급 설정` 라벨 유지 → 통과), `test_schoolguide.py:380·427`(펼침 라벨에 "본교 지침"이 **없어야** 함 — 펼침 라벨은 '고급 설정'이라 통과, 단 380행 수집 방식 확인), `test_known_limits.py:583`(`💾 작업 파일` 펼침 유지), `test_cost_sidebar_app.py`, `test_workfile_app.py`. 프리셋 펼침 라벨 `🏫 학교 프리셋 (선택)`을 단언하는 테스트가 있으면 갱신(현재 grep 결과 없음).

---

### ⑦ 빈 상태 + 사용 안내를 그림 체크리스트로

근거: P8(Claude feature-card 3열: 아이콘·제목·짧은 목록), P10. 그림 = 이모지·번호 원만.

**파일·함수**
- 빈 상태(6283~6297, key `lp_empty_state`): 3칸 columns 카드 `① 글 넣기 📋 → ② 찾기 🔍 → ③ 고치기 ✏️`, 각 한 줄 설명. `EMPTY_STATE_STEPS` 상수 문자열은 **그대로 마크다운으로 첫 줄에 유지**(테스트가 "① 붙여넣기/파일" 단언). `btn_try_example`는 이 카드 안 그대로(①에서 옮기지 않음).
- `render_guide`(2942): 맨 위 **3분 체크리스트** — `st.container(border=True)` 3장(검토 4줄 / 초안 4줄 / 지키기 3줄: "🔒 이름은 자동으로 가려요", "⚠️ AI 결과는 꼭 직접 확인", "📘 기재요령 기준이에요"). 각 줄 앞 큰 숫자 원 + 이모지 아이콘(CSS `.lp-check li`). 기존 상세 본문(전체 흐름·FAQ 등)은 아래 `st.expander` 묶음으로("자세한 사용법", "자주 묻는 질문", "개인정보는 이렇게 다뤄요" — 이 마지막은 `expanded=True`).

**모습**
```
┌ 📖 3분 안내 ───────────────────────────────────────────┐
│ ┌ 🔍 검토 ───────┐┌ ✍️ 초안 ───────┐┌ 🔒 꼭 지킬 것 ─────┐ │
│ │ ① 글 넣기      ││ ① 영역 고르기  ││ 이름은 자동 가림   │ │
│ │ ② 찾기 누르기  ││ ② 내용 넣기    ││ AI 결과 직접 확인  │ │
│ │ ③ 표시 고치기  ││ ③ 만들기       ││ 기재요령 기준      │ │
│ │ ④ 내려받기     ││ ④ 점검·내보내기 ││                  │ │
│ └───────────────┘└───────────────┘└──────────────────┘ │
│ ▸ 자세한 사용법   ▸ 자주 묻는 질문   ▾ 개인정보는 이렇게 다뤄요 │
└────────────────────────────────────────────────────────┘
```
**위험**: 낮음.
**영향 테스트**: `test_copy_ia_app.py::test_mode_radio_hidden_label_addressable_by_key`(안내 마크다운에 "스캔본은"·"철자가 같은 표현만"·"상한 이내가 될 때까지 재시도" — 펼침 안 마크다운도 AppTest가 수집 → 통과, 문구 삭제 금지), `test_empty_state_example_fills_textarea`.

---

### ⑧ 모바일 순서 + 토큰·CSS 정리 (+ design-spec 갱신)

**파일·함수**: `core/theme.py` `_CSS` 신규 블록(아래), `_DARK_TOKENS`에 `--lp-card-hover`(hover 테두리) 추가, `docs/design-spec.md` 3·4장에 작업 카드·스테퍼·이슈 카드·sticky 규칙과 "그라데이션 금지"를 추가하고 0-1 레퍼런스 표를 출처로 링크.

신규 CSS 요약
```css
.lp-intro h2 { font-size:22px; font-weight:600; letter-spacing:-0.02em; margin:24px 0 4px; }
.lp-intro p { margin:0; color:var(--lp-text-2); } .lp-intro .lp-trust { font-size:14px; color:var(--lp-muted); margin-top:8px; }
[class*="st-key-lp_cards"] [role="radiogroup"] { display:grid; grid-template-columns:repeat(auto-fit,minmax(200px,1fr)); gap:12px; }
[class*="st-key-lp_cards"] [data-testid="stRadioOption"] { min-height:112px; padding:20px; border-radius:12px;
  border:1px solid var(--lp-line); background:var(--lp-surface); align-items:flex-start; }
[class*="st-key-lp_cards"] [data-testid="stRadioOption"]:has(input:checked) {
  box-shadow: inset 0 0 0 2px var(--lp-accent-text); background: var(--lp-accent-soft); }
/* 입력 방식·작성 영역 카드는 min-height 76px 변형: [class*="st-key-lp_cards_input"], [class*="st-key-lp_cards_act"] */
[class*="st-key-lp_card_"] { border-radius:12px; padding:20px 24px; margin-bottom:24px; }  /* border=True 컨테이너, 그림자 없음 */
[class*="st-key-lp_action"] { position:sticky; bottom:0; z-index:5; background:var(--lp-bg);
  border-top:1px solid var(--lp-line); padding:12px 0 calc(12px + env(safe-area-inset-bottom)); }
.lp-stepper { display:flex; gap:8px; counter-reset:s; } .lp-stepper li.is-now .n { background:var(--lp-accent); color:#fff; }
.lp-verdict-banner.is-ban { background:var(--v-ban-bg); border-left:4px solid var(--v-ban-fill); color:var(--v-ban); }
@media (prefers-reduced-motion: reduce) { 카드 hover transform 없음 }
```

**모바일(≤640px) 순서**
```
1 헤더(얇게, 태그 숨김) ─ fresh면 "무엇을 할까요?" + 신뢰 한 줄
2 작업 카드 3장 → 1열 세로 쌓기(P10, 카드 min-height 72px, 제목·설명 2줄)
3 스테퍼 → "2/4 · 표현 찾기" 한 줄 텍스트 + 얇은 진행 막대(목록은 숨김)
4 단계 카드(입력 방식 카드 1열 → 드롭존 120px)
5 개인정보 미리보기·확인 체크
6 실행 버튼(하단 고정, 전폭 56px)
7 결과: 판정 배너 → 지표 2×2 → 이슈 카드 → 표 펼침(가로 스크롤)
사이드바: Streamlit 기본(모바일 접힘). 개인정보 경고는 사이드바 외에 첫 입력 카드 위 캡션 1줄로도 노출
  ("🔒 보내기 전 이름·학번을 자동으로 가려요 · 외부 서버(Gemini)로 전송") — 모바일에서 사이드바를 안 여는 교사 대비.
```
**위험**: 낮음~중(CSS만). hover 그림자는 다크 토큰(`--lp-shadow-sm`) 재사용.
**영향 테스트**: `test_theme.py` 전체(외부 URL 없음·버튼 radius 단일 출처·포커스·44px·폰트 하한·`.lp-note` 중립·보라 예약 규칙 `test_note_is_neutral_and_purple_reserved` — 선택 카드·현재 단계는 보라 예약 용도(선택 상태·현재 단계)라 규칙 안이지만, 테스트가 보라 사용 선택자를 열거하면 `lp_cards`·`.lp-stepper` 추가 필요). 신규: 스테퍼 현재 번호 흰 글자 on `--lp-accent` ≥4.5:1(라이트 6.6/다크 5.6 기존 값), 판정 배너 글자 대비 ≥4.5:1(라이트·다크).

## 4. 구현 순서·검증

1. ⑧ CSS·토큰·theme 헬퍼(`render_page_intro`, `render_stepper`, `render_verdict_banner`) + test_theme 추가 → 2. ① 홈 → 3. ③ 입력 → 4. ② 스테퍼·카드 → 5. ④ 결과 → 6. ⑥ 사이드바 → 7. ⑤ 초안 → 8. ⑦ 안내.
- 각 단계마다 `py -m pytest -m "not slow" -q -x`. 마지막에 전체 테스트 + 브라우저(라이트/다크, 375px·1280px) 스크린샷 확인.
- 구현 전 grep 점검: `at.main[` 인덱스 사용, "학생마다 파일 하나"/"방법 2" 문구 단언, `🏫 학교 프리셋` 라벨 단언.

## 5. 하지 않는 것 (YAGNI)

- 멀티페이지 전환, 커스텀 컴포넌트, JS 클립보드 셈(복사는 `st.code` 기본 버튼), 일러스트 이미지 파일, 애니메이션(감속 모션 존중 외 hover 0.15s 전환만), 판정 의미색 변경, 경고 문구 축약.

## 6. 검토 반영 (디자인팀 4렌즈)

- 신뢰·경고: 외부 전송 안내를 경고(⚠️)로 — 첫 화면 소개 아래 1회, 진행 중엔 검토·초안·창체/행특 1단계 카드. 자동 가리기 꺼짐·그림 입력이면 '가려요'라고 말하지 않는다(`send_trust_line`, `guide_checklists`). 세특 초안 AI 안내 st.warning. NEIS 마지막 확인은 펼침 밖 한 줄 경고 + 체크리스트. AI 티 등급·점수 한 줄은 '더 고치기' 밖.
- 판정색: '확인 필요' 배너 = 호박(--v-chk-*, 🟡). 이슈 카드 하이라이트는 판정별(기재 불가·수정 필요 실선 / 확인 필요·교사 판단 점선 / 권고·오탈자 굵게만).
- 접근성: :has() 선택자는 단독 규칙으로 분리(구형 브라우저가 목록 전체를 버리지 않게). 어두운 보조 버튼 테두리 #73716B, 확인 필요 점선 #DC6803. 모바일 스테퍼 목록은 .lp-sr 방식으로 감춤(읽기 프로그램엔 읽힘). light-dark() 모르는 브라우저는 서버 테마로 .stApp 토큰 고정.
- 첫 화면: 초안 입력 키까지 포함해 판정, 입력 중엔 카드 유지 → 실행 버튼을 누른 실행에서 접힘(화면 튐 방지).
- 붙는 실행 영역: 1.5x+는 stLayoutWrapper가 감싸 sticky가 안 먹던 것을 래퍼에 :has()로 적용(브라우저 확인: 입력 위에서만 붙고 결과는 가리지 않음). AI 꺼짐 안내는 바 밖으로.
- IA: 카드 제목 = 스테퍼(글 넣기 / 찾은 곳 보기 / 고치기 / 내려받기, 추가 점검은 '+'), 배너 말 = 지표(위반·확인 필요), 초안이 있으면 생성 버튼은 보조 '🔁 다시 만들기', 빈 상태 미니 카드 삭제.

### P3 (남은 일)

- 초안 결과 신호등을 `render_verdict_banner`로 통일(지금은 st.success/st.warning — 테스트가 고정).
- 일괄 검토 결과를 카드(`lp_card_batch_*`)로 감싸기.
- 실행 중(스크립트가 도는 동안) Streamlit이 지난 화면 요소를 잠시 남겨 붙는 바가 일시적으로 길어 보일 수 있음 — 실행이 끝나면 정상.
- 슬라이더·멀티셀렉트 탭 영역, 표 도구 막대(범위 밖).
