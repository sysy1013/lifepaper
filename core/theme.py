# -*- coding: utf-8 -*-
"""생기부 도우미 디자인 시스템 — Notion 디자인 시스템 각색(docs/design-spec.md).

색·폰트의 기본값은 .streamlit/config.toml([theme.light]/[theme.dark])이 정하고,
여기서는 Streamlit 테마가 다루지 못하는 부분(헤더·단계 제목·판정 요약·
세그먼트형 라디오·입력 포커스·알림 톤)만 CSS로 보강한다.

- 뉴트럴: 흰 바탕 · 따뜻한 회색 면 · 1px 헤어라인 · 버튼/입력 8px · 카드 12px 모서리
- 포인트: 보라(#5645D4) — 주요 버튼 채움·로고·현재 단계/선택 상태·포커스 링에만 쓴다
- 모드별 포인트: 초안 쓰기는 청록(#0F766E), 사용 안내는 회색 — 현재 단계 칩·스테퍼 현재 원·
  선택 카드·본문 주요 버튼에만 적용(모드 바 아래 .lp-mode-* 표식 + .stMain:has())
- 조용한 안내(.lp-note): 뉴트럴 옅은 면 + 헤어라인 + 왼쪽 회색 띠 — 경고(st.warning)보다 약해 보이게
- 판정 색: 옅은 바탕 + 진한 글자(WCAG AA) — 기재 불가 빨강 · 수정 필요 주황 ·
  확인 필요/교사 판단 필요 호박 · 권고 따뜻한 회색 · 통과 초록
- 글꼴은 기기에 설치된 한글 산세리프만 쓴다 — 외부 웹폰트 요청 없음

여기서 렌더하는 HTML은 모두 코드가 정한 정적 문자열이다. 동적 값은 html.escape를 거친다.
"""

import functools
import html
import re

import streamlit as st

_CSS = """
<style>
/* 외부 웹폰트·CDN을 불러오지 않는다(학생 정보를 다루는 화면에서 제3자 요청 차단).
   아래 글꼴 이름은 기기에 설치돼 있을 때만 쓰이는 순수 대체 목록이다. */
:root {
  --lp-sans: Pretendard, "Apple SD Gothic Neo", "Malgun Gothic", "Noto Sans KR",
             system-ui, -apple-system, sans-serif;

  /* Notion 계열 따뜻한 뉴트럴 — 대비(흰 바탕): 본문 17.4 · 보조 12.3 · 흐림 6.8 */
  --lp-bg: #FFFFFF;
  --lp-surface: #FFFFFF;
  --lp-subtle: #FAFAF9;
  --lp-sunken: #F6F5F4;
  --lp-text: #1A1A1A;
  --lp-text-2: #37352F;
  --lp-muted: #5D5B54;
  --lp-line: #E5E3DF;
  --lp-line-strong: #C8C4BE;

  /* 포인트 보라 — 흰 글자 on accent 6.57:1 / on hover 8.77:1, accent 글자 on 흰 바탕 6.57:1 */
  --lp-accent: #5645D4;
  --lp-accent-hover: #4534B3;
  --lp-accent-text: #5645D4;
  --lp-accent-soft: #EFEBFB;
  --lp-accent-line: #DDD5F7;
  --lp-on-accent: #FFFFFF;
  --lp-ring: 0 0 0 3px rgba(86,69,212,0.22);

  /* 모드별 포인트 — 초안 쓰기 = 차분한 청록(흰 글자 on draft 5.47:1 · on hover 7.58:1,
     draft 글자 on 흰 바탕 5.47:1 · on 옅은 면 4.84:1), 사용 안내 = 뉴트럴 회색.
     현재 단계 칩·스테퍼 현재 원·선택 카드·본문 주요 버튼에만 쓴다(.lp-mode-* 표식). */
  --lp-draft: #0F766E;
  --lp-draft-hover: #115E59;
  --lp-draft-text: #0F766E;
  --lp-draft-soft: #E6F4F2;
  --lp-draft-line: #BFE3DE;
  --lp-neutral: #4A4843;
  --lp-neutral-hover: #37352F;
  --lp-neutral-text: #5D5B54;
  --lp-neutral-soft: #F1F0EE;
  --lp-neutral-line: #C8C4BE;

  /* 입력창 테두리·라디오 동그라미 등 비텍스트 경계 — 흰 바탕 4.33:1 · 가라앉은 면 3.97:1 */
  --lp-ctl-border: #7D7973;
  /* 보조 버튼·업로드 영역 테두리 — 흰 바탕 3.18:1 (헤어라인 --lp-line은 장식용이라 그대로) */
  --lp-btn-border: #949089;
  /* 세그먼트형 라디오의 선택된 칸 */
  --lp-seg-on: #FFFFFF;
  --lp-seg-on-shadow: 0 1px 2px rgba(15,15,15,0.08), 0 1px 6px rgba(15,15,15,0.06);

  --lp-shadow-sm: 0 1px 2px rgba(15,15,15,0.04);
  --lp-shadow: 0 1px 2px rgba(15,15,15,0.04), 0 4px 12px rgba(15,15,15,0.06);
  /* 작업 카드 hover 테두리 — 헤어라인보다 한 단계 진하게(비텍스트 3:1) */
  --lp-card-hover: #949089;

  /* 판정 — 글자 / 바탕 / 테두리 / 막대(채움) */
  --v-ban: #B42318; --v-ban-bg: #FEF3F2; --v-ban-line: #FECDCA; --v-ban-fill: #F04438;
  --v-fix: #B93815; --v-fix-bg: #FEF6EE; --v-fix-line: #F9DBAF; --v-fix-fill: #EF6820;
  --v-chk: #93370D; --v-chk-bg: #FFFAEB; --v-chk-line: #FEDF89; --v-chk-fill: #F79009;
  /* '확인 필요' 하이라이트 점선 밑줄 — 옅은 바탕(#FFFAEB) 위 3.3:1 (채움색 #F79009는 3:1 미달) */
  --v-chk-dash: #DC6803;
  --v-jdg: #854A0E; --v-jdg-bg: #FEFBE8; --v-jdg-line: #FDE272; --v-jdg-fill: #EAAA08;
  --v-adv: #5D5B54; --v-adv-bg: #F1F0EE; --v-adv-line: #E5E3DF; --v-adv-fill: #A4A097;
  --v-ok:  #067647; --v-ok-bg:  #ECFDF3; --v-ok-line:  #ABEFC6; --v-ok-fill:  #17B26A;
}
/*__LP_DARK_TOKENS__*/

/* ── 본문 폭·여백 (8px 간격 체계) ── */
.stMain .block-container { max-width: 920px; padding-top: 2.5rem; padding-bottom: 5rem; }
.stApp, .stMain, [data-testid="stSidebar"] { font-family: var(--lp-sans); }
.stMain h1, .stMain h2, .stMain h3, .stMain h4 { letter-spacing: -0.02em; color: var(--lp-text); }
.stMain h3 { font-size: 18px; font-weight: 700; }
.stMain [data-testid="stMarkdownContainer"] p,
.stMain [data-testid="stMarkdownContainer"] li { line-height: 1.7; }
/* 한글은 어절 단위로 줄바꿈(긴 영문·URL은 overflow-wrap이 받아 줌) */
.stApp [data-testid="stMarkdownContainer"], .stApp [data-testid="stCaptionContainer"],
.stApp [data-testid="stWidgetLabel"], .stApp [data-testid="stAlertContainer"],
.stApp [data-testid="stMarkdownContainer"] :is(p, li, span, div, b, strong) { word-break: keep-all; }
.stMain [data-testid="stCaptionContainer"] { font-size: 14px; line-height: 1.6; color: var(--lp-muted); }
.stMain hr { margin: 24px 0 !important; border-color: var(--lp-line) !important; }
@media (max-width: 640px) {
  .stMain .block-container { padding-left: 16px; padding-right: 16px; padding-top: 1.5rem; }
}

/* ── 상단 헤더: 작은 로고 마크 + 제목 + 한 줄 설명 ── */
.lp-hero {
  display: flex; align-items: flex-start; gap: 16px;
  padding: 0 0 24px; margin: 0 0 24px;
  border-bottom: 1px solid var(--lp-line);
}
.lp-mark {
  flex: none; width: 40px; height: 40px; margin-top: 2px;
  display: inline-flex; align-items: center; justify-content: center;
  border-radius: 8px; background: var(--lp-accent); color: var(--lp-on-accent);
  box-shadow: 0 1px 2px rgba(15,15,15,0.10), inset 0 -2px 0 rgba(0,0,0,0.12);
}
.lp-mark svg { width: 22px; height: 22px; display: block; }
.lp-hero-text { min-width: 0; }
.lp-hero-row { display: flex; align-items: center; flex-wrap: wrap; gap: 8px 10px; }
.lp-hero-title {
  font-size: 28px !important; font-weight: 700 !important; line-height: 1.25 !important;
  letter-spacing: -0.03em; color: var(--lp-text);
  margin: 0 !important; padding: 0 !important; scroll-margin-top: 0;
}
/* 원시 HTML h1/h3도 Streamlit이 제목 래퍼 + 앵커 링크 아이콘을 붙인다 — 로고 제목·단계 제목에선 숨긴다 */
.lp-hero [data-testid="stHeadingWithActionElements"],
.lp-step [data-testid="stHeadingWithActionElements"] { margin: 0 !important; padding: 0 !important; }
.lp-hero [data-testid="stHeaderActionElements"],
.lp-step [data-testid="stHeaderActionElements"] { display: none !important; }
.lp-hero-tag {
  font-size: 13px; font-weight: 600; line-height: 1; white-space: nowrap;
  padding: 6px 10px; border-radius: 6px;
  color: var(--lp-accent-text); background: var(--lp-accent-soft);
}
.lp-hero-sub { margin: 8px 0 0; font-size: 14.5px; line-height: 1.6; color: var(--lp-muted); }
@media (max-width: 640px) {
  .lp-hero { gap: 12px; padding-bottom: 16px; margin-bottom: 16px; }
  .lp-mark { width: 36px; height: 36px; border-radius: 8px; }
  .lp-mark svg { width: 20px; height: 20px; }
  .lp-hero-title { font-size: 22px; }
  .lp-hero-sub { font-size: 14.5px; }
  .lp-hero-tag { display: none; }
}

/* ── 단계 제목 (1 → 2 → 3 …) ── */
.lp-step { display: flex; align-items: center; gap: 12px; margin: 32px 0 16px; }
[data-testid="stColumn"] .lp-step { margin-top: 0; }
/* :has()를 모르는 브라우저는 이 규칙 하나만 버린다(목록에 섞으면 위 규칙까지 함께 무효) */
[data-testid="stElementContainer"]:has(hr) + [data-testid="stElementContainer"] .lp-step { margin-top: 0; }
.lp-step-n {
  flex: none; width: 28px; height: 28px; border-radius: 50%;
  display: inline-flex; align-items: center; justify-content: center;
  background: var(--lp-accent-soft); color: var(--lp-accent-text);
  box-shadow: inset 0 0 0 1px var(--lp-accent-line);
  font-weight: 700; font-size: 14px; line-height: 1; font-variant-numeric: tabular-nums;
}
.lp-step-t {
  font-size: 19px !important; font-weight: 700 !important; line-height: 1.35 !important;
  letter-spacing: -0.02em; color: var(--lp-text); margin: 0 !important; padding: 0 !important;
}
@media (max-width: 640px) { .lp-step-t { font-size: 17px !important; } }

/* ── 단계 안 소제목 (이모지 없이 작고 차분하게) ── */
.lp-sub {
  font-size: 15px; font-weight: 600; line-height: 1.4; letter-spacing: -0.01em;
  color: var(--lp-muted); margin: 16px 0 8px; padding: 0;
}

/* ── 사이드바 ── */
[data-testid="stSidebar"] { border-right: 1px solid var(--lp-line); }
[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] { padding-top: 0.5rem; }
[data-testid="stSidebar"] h2 { font-size: 18px !important; font-weight: 700 !important; letter-spacing: -0.02em; }
[data-testid="stSidebar"] .stButton > button { width: 100%; }
[data-testid="stSidebar"] hr { margin: 20px 0 !important; border-color: var(--lp-line) !important; }
.lp-side-label {
  display: flex; align-items: center; gap: 8px;
  margin: 24px 0 8px; font-size: 13px; font-weight: 700; line-height: 1;
  letter-spacing: 0.06em; color: var(--lp-muted);
}
.lp-side-label::after { content: ""; flex: 1; height: 1px; background: var(--lp-line); }

/* ── 조용한 안내 (뉴트럴 면 + 왼쪽 회색 띠) ──
   보라는 주요 버튼·로고·현재 단계에만 — 안내가 경고(st.warning)보다 눈에 띄지 않게 */
.lp-note {
  font-size: 14px; line-height: 1.65; color: var(--lp-text-2);
  background: var(--lp-subtle); border: 1px solid var(--lp-line);
  box-shadow: inset 3px 0 0 var(--lp-line-strong);
  border-radius: 12px; padding: 12px 16px 12px 18px; margin: 4px 0 12px;
}
.lp-note b { color: var(--lp-text); font-weight: 650; }
.lp-note p { margin: 0; }
.lp-note p + p { margin-top: 8px; }

/* ── 판정 요약: 분포 막대 + 건수 칩 ── */
.lp-summary {
  border: 1px solid var(--lp-line); border-radius: 12px;
  background: var(--lp-surface); box-shadow: var(--lp-shadow-sm);
  padding: 16px; margin: 8px 0 12px;
}
.lp-summary-head {
  display: flex; align-items: baseline; justify-content: space-between; gap: 8px;
  margin-bottom: 12px; font-size: 14px; font-weight: 600; color: var(--lp-muted);
}
.lp-summary-total b {
  font-size: 22px; font-weight: 700; color: var(--lp-text);
  font-variant-numeric: tabular-nums; letter-spacing: -0.02em; margin-right: 2px;
}
.lp-bar {
  display: flex; gap: 2px; height: 8px; margin-bottom: 14px;
  border-radius: 999px; overflow: hidden; background: var(--lp-sunken);
}
.lp-bar span { display: block; min-width: 6px; flex-basis: 0; }
.lp-chips { display: flex; flex-wrap: wrap; gap: 8px; }
.lp-chip {
  display: inline-flex; align-items: center; gap: 8px; min-height: 32px;
  padding: 0 12px; border-radius: 999px; border: 1px solid transparent;
  font-size: 14px; font-weight: 600; line-height: 1;
}
.lp-chip b { font-variant-numeric: tabular-nums; font-weight: 700; }
.lp-chip::before { content: ""; width: 8px; height: 8px; border-radius: 50%; background: var(--dot, currentColor); }
.lp-v-ban { color: var(--v-ban); background: var(--v-ban-bg); border-color: var(--v-ban-line); --dot: var(--v-ban-fill, var(--v-ban)); }
.lp-v-fix { color: var(--v-fix); background: var(--v-fix-bg); border-color: var(--v-fix-line); --dot: var(--v-fix-fill, var(--v-fix)); }
.lp-v-chk { color: var(--v-chk); background: var(--v-chk-bg); border-color: var(--v-chk-line); --dot: var(--v-chk-fill, var(--v-chk)); }
.lp-v-jdg { color: var(--v-jdg); background: var(--v-jdg-bg); border-color: var(--v-jdg-line); --dot: var(--v-jdg-fill, var(--v-jdg)); }
.lp-v-adv { color: var(--v-adv); background: var(--v-adv-bg); border-color: var(--v-adv-line); --dot: var(--v-adv-fill, var(--v-adv)); }
.lp-v-ok  { color: var(--v-ok);  background: var(--v-ok-bg);  border-color: var(--v-ok-line);  --dot: var(--v-ok-fill, var(--v-ok)); }
.lp-bar .lp-v-ban { background: var(--v-ban-fill, var(--v-ban)); }
.lp-bar .lp-v-fix { background: var(--v-fix-fill, var(--v-fix)); }
.lp-bar .lp-v-chk { background: var(--v-chk-fill, var(--v-chk)); }
.lp-bar .lp-v-jdg { background: var(--v-jdg-fill, var(--v-jdg)); }
.lp-bar .lp-v-adv { background: var(--v-adv-fill, var(--v-adv)); }
.lp-bar .lp-v-ok  { background: var(--v-ok-fill, var(--v-ok)); }

/* ── 하이라이트 원문 박스 ── */
.lp-doc {
  border: 1px solid var(--lp-line); border-radius: 12px;
  padding: 16px 20px; line-height: 1.9; font-size: 15.5px;
  background: var(--lp-surface); color: var(--lp-text);
  overflow-wrap: anywhere; word-break: keep-all;
}
/* 하이라이트는 .lp-hl-ban / .lp-hl-chk 클래스로 잡는다.
   클래스가 없는 예전 출력용 대체: 인라인 style 문자열 매칭
   (브라우저가 rgb(...)로 다시 쓰므로 두 표기 모두). !important는 인라인 style을 이기기 위함. */
.lp-hl-ban, .lp-doc span[style*="yellow"], .lp-doc span[style*="255, 255, 0"] {
  background: var(--v-ban-bg) !important; color: var(--v-ban) !important;
  border-bottom: 0 !important; font-weight: 700;
  box-shadow: inset 0 -2px 0 var(--v-ban-fill, var(--v-ban)); border-radius: 4px; padding: 1px 3px;
}
.lp-hl-chk, .lp-doc span[style*="fff3cd"], .lp-doc span[style*="255, 243, 205"] {
  /* 기재 불가(실선 밑줄)와 색 말고도 구별되게 점선 밑줄 */
  background: var(--v-chk-bg) !important; color: var(--v-chk) !important;
  border-bottom: 2px dashed var(--v-chk-dash, var(--v-chk)) !important;
  box-shadow: none; border-radius: 4px 4px 0 0; padding: 1px 3px;
}

/* ── 세그먼트형 라디오 (모드·입력 방식) ── */
[class*="st-key-lp_seg"] [data-testid="stElementContainer"],
[class*="st-key-lp_seg"] [data-testid="stRadio"] { width: 100% !important; }
[class*="st-key-lp_seg"] [data-testid="stWidgetLabel"] p { font-size: 14px; font-weight: 600; color: var(--lp-muted); }
[class*="st-key-lp_seg"] [role="radiogroup"] {
  display: flex; flex-wrap: wrap; gap: 4px;
  padding: 4px; border-radius: 10px; background: var(--lp-sunken);
  width: 100%; box-sizing: border-box;
}
/* 1.68+: 각 옵션이 래퍼 div로 한 번 더 감싸짐 → 래퍼를 flex 칸으로, label은 칸을 채움.
   1.59–1.62: label이 radiogroup의 직계 자식(래퍼 없음) → 아래 '> div' 규칙은 매칭 안 됨. */
[class*="st-key-lp_seg"] [role="radiogroup"] > div { flex: 1 1 auto; display: flex; margin: 0 !important; }
[class*="st-key-lp_seg"] [data-testid="stRadioOption"] {
  flex: 1 1 auto; margin: 0 !important; justify-content: center;
  min-height: 44px; padding: 8px 16px; border-radius: 6px; cursor: pointer;
  transition: background-color .15s ease, box-shadow .15s ease;
}
[class*="st-key-lp_seg"] [data-testid="stRadioOption"] div:has([data-testid="stMarkdownContainer"]) { width: 100%; justify-content: center; }
[class*="st-key-lp_seg"] [data-testid="stRadioOption"] p {
  font-weight: 500 !important; font-size: 14.5px; text-align: center; color: var(--lp-text-2);
}
[class*="st-key-lp_seg"] [data-testid="stRadioOption"]:hover { background: rgba(120,118,113,0.12); }
[class*="st-key-lp_seg"] [data-testid="stRadioOption"]:has(input:checked) {
  background: var(--lp-seg-on);
  box-shadow: inset 0 0 0 1.5px var(--lp-accent-text), var(--lp-seg-on-shadow);
}
[class*="st-key-lp_seg"] [data-testid="stRadioOption"]:has(input:checked) p { font-weight: 700 !important; color: var(--lp-accent-text) !important; }
[class*="st-key-lp_seg"] [data-testid="stRadioOption"]:has(input:focus-visible) {
  outline: 2px solid var(--lp-accent-text); outline-offset: 2px;
}
@media (max-width: 640px) {
  [class*="st-key-lp_seg"] [data-testid="stRadio"],
  [class*="st-key-lp_seg"] [data-testid="stRadio"] > div { width: 100% !important; }
  [class*="st-key-lp_seg"] [role="radiogroup"] { flex-direction: column; align-items: stretch; width: 100%; box-sizing: border-box; }
  [class*="st-key-lp_seg"] [role="radiogroup"] > div,
  [class*="st-key-lp_seg"] [data-testid="stRadioOption"] { min-height: 44px; width: 100%; box-sizing: border-box; }
}

/* ════ 라디오 동그라미 DOM 의존 블록 (취약 선택자 — 여기에만 모아 둔다) ════
   Streamlit/BaseWeb 라디오의 동그라미는 data-testid가 없는 익명 div라서
   "라벨 글(stMarkdownContainer)의 형제 div"로 잡는다. 1.62까지는 label>div>div>원, 1.68은
   label>div>원으로 깊이가 달라 고정 경로 대신 :has()로 깊이 무관하게 잡는다.
   Streamlit 업그레이드 뒤 세그먼트 칸에 동그라미가 다시 보이거나 일반 라디오
   테두리가 흐려지면 이 블록만 고치면 된다. (깨져도 기능엔 영향 없음, 모양만 바뀜) */
/* 세그먼트형: 동그라미를 숨기고 칸 전체를 선택 영역으로 */
[class*="st-key-lp_seg"] [data-testid="stRadioOption"] div:has(> [data-testid="stMarkdownContainer"]) > div:not([data-testid]),
[class*="st-key-lp_cards"] [data-testid="stRadioOption"] div:has(> [data-testid="stMarkdownContainer"]) > div:not([data-testid]) { display: none !important; }
/* 일반 라디오: 선택 안 된 동그라미 테두리를 또렷하게 (비텍스트 대비 ≥3:1) */
[data-testid="stRadioOption"]:not(:has(input:checked)) div:has(> [data-testid="stMarkdownContainer"]) > div:not([data-testid]) {
  /* 1.62까지: 바깥 원 배경+안쪽 흰 원(14px)으로 테두리 표현 / 1.68: border로 표현, 안쪽 원 0px.
     배경 대신 테두리를 칠해 두 구조 모두 같은 1px 링이 되게 한다. */
  background-color: transparent !important;
  border: 1px solid var(--lp-ctl-border) !important;
  box-sizing: border-box !important;
}
/* ════ 라디오 동그라미 블록 끝 ════ */

/* ── 버튼: 주요 = 포인트 채움, 보조 = 고스트 ── (모서리는 config.toml buttonRadius 8px 한 곳에서) */
.stButton > button, .stDownloadButton > button, .stFormSubmitButton > button {
  min-height: 44px; padding: 0 18px; font-weight: 600; letter-spacing: -0.01em;
  transition: background-color .15s ease, border-color .15s ease, box-shadow .15s ease;
}
.stMain [data-testid="stBaseButton-secondary"] {
  background: transparent; border: 1px solid var(--lp-btn-border); color: var(--lp-text);
}
.stMain [data-testid="stBaseButton-secondary"]:hover:not(:disabled) {
  background: var(--lp-sunken); border-color: var(--lp-btn-border); color: var(--lp-text);
}
[data-testid="stBaseButton-primary"] {
  min-height: 48px; font-size: 15.5px; font-weight: 700;
  background: var(--lp-accent); border-color: var(--lp-accent); color: var(--lp-on-accent);
  box-shadow: 0 1px 2px rgba(15,15,15,0.10);
}
[data-testid="stBaseButton-primary"]:hover:not(:disabled) {
  background: var(--lp-accent-hover); border-color: var(--lp-accent-hover); color: var(--lp-on-accent);
}
/* 키보드 포커스: 옅은 링 대신 또렷한 2px 외곽선 (밝음 6.57:1 · 어두움 8.34:1) */
.stButton > button:focus-visible, .stDownloadButton > button:focus-visible,
.stFormSubmitButton > button:focus-visible {
  outline: 2px solid var(--lp-accent-text) !important; outline-offset: 2px !important;
  box-shadow: none !important;
}
/* 그 밖의 키보드로 닿는 요소도 같은 2px 외곽선 */
.stApp a:focus-visible, .stApp summary:focus-visible,
.stApp [role="checkbox"]:focus-visible, .stApp [role="switch"]:focus-visible,
[data-testid="stFileUploader"] button:focus-visible,
[data-testid="stButtonGroup"] button:focus-visible {
  outline: 2px solid var(--lp-accent-text) !important; outline-offset: 2px !important;
}
/* :has() 규칙은 따로 — 모르는 브라우저(구형 Firefox ESR)가 위 목록 전체를 버리지 않게 */
.stApp label:has(> input[type="checkbox"]:focus-visible) {
  outline: 2px solid var(--lp-accent-text) !important; outline-offset: 2px !important;
}
@media (max-width: 640px) {
  .stMain .stButton > button[data-testid="stBaseButton-primary"] { width: 100%; }
}

/* ── 손가락 탭 영역 최소 44px ── */
[data-testid="stCheckbox"] label, [data-testid="stToggle"] label,
.stCheckbox label, .stToggle label,
[data-testid="stRadioOption"],
[data-testid="stButtonGroup"] button,
[data-testid="stFileUploader"] button,
[data-testid="stFileUploaderDeleteBtn"] button,
[data-testid="stNumberInputStepDown"], [data-testid="stNumberInputStepUp"],
[data-testid="stSidebarCollapseButton"] button,
[data-testid="stMainMenu"] button, [data-testid="stMainMenuButton"] {
  min-height: 44px;
}
[data-testid="stCheckbox"] label, [data-testid="stToggle"] label,
.stCheckbox label, .stToggle label { align-items: center; }
[data-testid="stFileUploaderDeleteBtn"] button,
[data-testid="stNumberInputStepDown"], [data-testid="stNumberInputStepUp"],
[data-testid="stSidebarCollapseButton"] button,
[data-testid="stMainMenu"] button, [data-testid="stMainMenuButton"] {
  min-width: 44px;
}

/* ── 입력창: 넉넉한 높이 · 둥근 모서리 · 포인트 포커스 링 ── */
[data-testid="stTextInputRootElement"], [data-testid="stNumberInputContainer"],
[data-baseweb="select"] > div { min-height: 44px; }
.stTextArea textarea { font-size: 16px; line-height: 1.7; padding: 12px 16px; }
/* 16px 미만이면 iOS가 포커스 때 화면을 확대한다 */
.stTextInput input, .stNumberInput input, [data-baseweb="select"] input { font-size: 16px; }
/* 입력 바탕은 면 색(밝음 흰색 · 어두움 #202020) — 바깥 래퍼와 안쪽 input/textarea 모두 */
[data-testid="stTextInputRootElement"], [data-testid="stTextAreaRootElement"],
[data-testid="stNumberInputContainer"],
[data-testid="stTextInputRootElement"] input, [data-testid="stTextAreaRootElement"] textarea,
[data-testid="stNumberInputContainer"] input,
[data-testid="stTextInputRootElement"] > div, [data-testid="stTextAreaRootElement"] > div {
  background-color: var(--lp-surface) !important;
}
.stApp input::placeholder, .stApp textarea::placeholder { color: var(--lp-muted); opacity: 1; }
.stMain .stTextArea textarea { min-height: 120px; }
/* 테두리 비텍스트 대비 ≥3:1 — 원래 테두리는 투명으로 두고 안쪽 1px 선 하나만 보이게(이중선 방지).
   포커스 규칙이 아래에 있어 border-color·box-shadow를 포인트 색으로 덮어쓴다. */
[data-testid="stTextInputRootElement"],
[data-testid="stTextAreaRootElement"],
[data-testid="stNumberInputContainer"],
[data-baseweb="select"] > div {
  border-color: transparent !important; box-shadow: inset 0 0 0 1px var(--lp-ctl-border);
}
[data-testid="stTextInputRootElement"]:focus-within,
[data-testid="stTextAreaRootElement"]:focus-within,
[data-testid="stNumberInputContainer"]:focus-within,
[data-baseweb="select"] > div:focus-within {
  border-color: var(--lp-accent-text) !important;
  box-shadow: 0 0 0 1px var(--lp-accent-text), var(--lp-ring);
}
[data-testid="stWidgetLabel"] p { font-weight: 600; }

/* ── 파일 올리기 영역 ── */
[data-testid="stFileUploaderDropzone"] {
  border: 1.5px dashed var(--lp-btn-border); border-radius: 12px;
  background: var(--lp-subtle); padding: 20px;
}
[data-testid="stFileUploaderDropzone"]:hover { border-color: var(--lp-accent); }

/* ── 알림: 꽉 찬 박스 대신 왼쪽 띠 + 옅은 바탕 ── */
[data-testid="stAlertContainer"] {
  border-radius: 12px; box-shadow: inset 3px 0 0 currentColor;
  padding: 12px 16px 12px 18px; font-size: 14px; line-height: 1.6;
}
[data-testid="stAlertContainer"] p { font-size: 14px; line-height: 1.6; }

/* ── 지표 카드 ── */
[data-testid="stMetric"] {
  background: var(--lp-surface); border: 1px solid var(--lp-line);
  border-radius: 12px; padding: 14px 16px;
}
[data-testid="stMetricLabel"] p { font-size: 14px; color: var(--lp-muted); font-weight: 600; }
[data-testid="stMetricValue"] { font-variant-numeric: tabular-nums; font-weight: 700; font-size: 24px; letter-spacing: -0.02em; }

/* ── 펼침 패널 · 표 ── */
[data-testid="stExpander"] details { border-radius: 12px; border-color: var(--lp-line); }
[data-testid="stExpander"] summary { min-height: 44px; }
[data-testid="stExpander"] summary p { font-weight: 600; }
[data-testid="stDataFrame"] { border-radius: 12px; }
.stMain [data-testid="stMarkdownContainer"] table { border-collapse: collapse; font-size: 14px; }
.stMain [data-testid="stMarkdownContainer"] th { background: var(--lp-subtle); font-weight: 650; }
.stMain [data-testid="stMarkdownContainer"] th,
.stMain [data-testid="stMarkdownContainer"] td { border-color: var(--lp-line) !important; padding: 8px 12px; vertical-align: top; }
/* 좁은 화면: 표만 가로로 밀어 보기(본문 전체가 가로 스크롤되지 않게) */
@media (max-width: 640px) {
  .stMain [data-testid="stMarkdownContainer"] table {
    display: block; overflow-x: auto; max-width: 100%; -webkit-overflow-scrolling: touch;
  }
}

/* 긴 텍스트가 가로 스크롤을 만들지 않도록 */
.stMain [data-testid="stMarkdownContainer"] { overflow-wrap: anywhere; }
.stMain [data-testid="stText"] { white-space: pre-wrap; overflow-wrap: anywhere; }

/* ════ 구조 리뉴얼 (docs/design-renewal.md) — 평면 카드 · 스텝 · 판정 배너 ════
   카드는 평면 + 1px 헤어라인 + 12px 모서리, 기본 그림자 없음(hover·선택만 level 1).
   그라데이션·장식 그림자·움직이는 효과 없음. 버튼 모서리는 config.toml 한 곳에서. */

/* ── 첫 화면 소개(제목 한 줄 + 설명 + 신뢰 한 줄) ── */
.lp-intro { margin: 8px 0 24px; }
.lp-intro-t {
  font-size: 22px !important; font-weight: 600 !important; line-height: 1.35 !important;
  letter-spacing: -0.02em; color: var(--lp-text); margin: 0 0 4px !important; padding: 0 !important;
}
.lp-intro [data-testid="stHeadingWithActionElements"] { margin: 0 !important; padding: 0 !important; }
.lp-intro [data-testid="stHeaderActionElements"] { display: none !important; }
.lp-intro-sub { margin: 0; font-size: 16px; line-height: 1.6; color: var(--lp-text-2); }
.lp-intro .lp-trust { margin: 8px 0 0; font-size: 14px; line-height: 1.6; color: var(--lp-muted); }

/* ── 카드형 라디오 (작업 고르기 · 입력 방식 · 작성 영역) ──
   라디오 위젯은 그대로 두고 옵션 칸만 카드처럼 보이게 한다(위젯 key·옵션 문자열 불변). */
[class*="st-key-lp_cards"] [data-testid="stElementContainer"],
[class*="st-key-lp_cards"] [data-testid="stRadio"] { width: 100% !important; }
[class*="st-key-lp_cards"] [data-testid="stWidgetLabel"] p { font-size: 14px; font-weight: 600; color: var(--lp-muted); }
[class*="st-key-lp_cards"] [role="radiogroup"] {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 12px;
  width: 100%; box-sizing: border-box; align-items: stretch;
}
[class*="st-key-lp_cards"] [role="radiogroup"] > div { display: flex; margin: 0 !important; min-width: 0; }
[class*="st-key-lp_cards"] [data-testid="stRadioOption"] {
  flex: 1 1 auto; width: 100%; box-sizing: border-box; margin: 0 !important;
  min-height: 112px; padding: 20px; border-radius: 12px; cursor: pointer;
  display: flex; align-items: flex-start;
  border: 1px solid var(--lp-line); background: var(--lp-surface);
  transition: border-color .12s ease, box-shadow .12s ease, background-color .12s ease;
}
[class*="st-key-lp_cards"] [data-testid="stRadioOption"] p {
  font-size: 17px; font-weight: 600 !important; line-height: 1.4; color: var(--lp-text);
}
[class*="st-key-lp_cards"] [data-testid="stRadioOption"] [data-testid="stCaptionContainer"],
[class*="st-key-lp_cards"] [data-testid="stRadioOption"] [data-testid="stCaptionContainer"] p {
  margin-top: 4px; font-size: 14.5px; font-weight: 400 !important; line-height: 1.55; color: var(--lp-muted);
}
[class*="st-key-lp_cards"] [data-testid="stRadioOption"] div:has(> [data-testid="stCaptionContainer"]) { padding-left: 0 !important; }
[class*="st-key-lp_cards"] [data-testid="stRadioOption"]:hover {
  border-color: var(--lp-card-hover); box-shadow: var(--lp-shadow-sm);
}
[class*="st-key-lp_cards"] [data-testid="stRadioOption"]:has(input:checked) {
  border-color: var(--lp-accent-text);
  box-shadow: inset 0 0 0 1px var(--lp-accent-text); background: var(--lp-accent-soft);
}
[class*="st-key-lp_cards"] [data-testid="stRadioOption"]:has(input:checked) p { color: var(--lp-accent-text) !important; }
[class*="st-key-lp_cards"] [data-testid="stRadioOption"]:has(input:checked) [data-testid="stCaptionContainer"] p { color: var(--lp-text-2) !important; }
[class*="st-key-lp_cards"] [data-testid="stRadioOption"]:has(input:focus-visible) {
  outline: 2px solid var(--lp-accent-text); outline-offset: 2px;
}
/* 입력 방식·작성 영역 카드는 낮게 */
[class*="st-key-lp_cards_input"] [data-testid="stRadioOption"],
[class*="st-key-lp_cards_act"] [data-testid="stRadioOption"] { min-height: 76px; padding: 14px 16px; }
[class*="st-key-lp_cards_input"] [role="radiogroup"],
[class*="st-key-lp_cards_act"] [role="radiogroup"] { grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 8px; }
[class*="st-key-lp_cards_input"] [data-testid="stRadioOption"] p,
[class*="st-key-lp_cards_act"] [data-testid="stRadioOption"] p { font-size: 16px; }
@media (max-width: 640px) {
  [class*="st-key-lp_cards"] [role="radiogroup"] { grid-template-columns: 1fr; }
  [class*="st-key-lp_cards"] [data-testid="stRadioOption"] { min-height: 72px; padding: 14px 16px; }
}

/* ── 단계 카드 (st.container(border=True, key="lp_card_…")) ── */
[class*="st-key-lp_card_"] {
  border-radius: 12px; padding: 20px 24px; margin-bottom: 24px;
  background: var(--lp-surface); box-shadow: none;
}
[class*="st-key-lp_card_"] .lp-step { margin-top: 0; }
@media (max-width: 640px) { [class*="st-key-lp_card_"] { padding: 16px; } }

/* ── 단계 제목 오른쪽 상태 칩 ── */
.lp-step-status {
  margin-left: auto; flex: none; display: inline-flex; align-items: center; min-height: 28px;
  padding: 0 10px; border-radius: 999px; font-size: 14px; font-weight: 600; line-height: 1;
  color: var(--lp-muted); background: var(--lp-sunken); border: 1px solid var(--lp-line);
}
.lp-step-status.is-now { color: var(--lp-accent-text); background: var(--lp-accent-soft); border-color: var(--lp-accent-line); }
.lp-step-status.is-done { color: var(--v-ok); background: var(--v-ok-bg); border-color: var(--v-ok-line); }

/* ── 진행 표시(스테퍼) — 작은 원 + 글자, 굵은 막대 없음 ── */
.lp-stepper {
  display: flex !important; flex-wrap: wrap; align-items: center; gap: 8px;
  list-style: none; margin: 0 0 24px !important; padding: 0 !important; counter-reset: s;
}
.lp-stepper li {
  display: flex; align-items: center; gap: 8px; margin: 0 !important; padding: 0;
  font-size: 15px; font-weight: 500; line-height: 1.4; color: var(--lp-muted);
}
.lp-stepper li + li::before {
  content: ""; width: 24px; height: 1px; background: var(--lp-line-strong); margin-right: 0;
}
.lp-stepper .n {
  flex: none; width: 26px; height: 26px; border-radius: 50%;
  display: inline-flex; align-items: center; justify-content: center;
  font-size: 14px; font-weight: 700; line-height: 1; font-variant-numeric: tabular-nums;
  color: var(--lp-muted); background: var(--lp-sunken); box-shadow: inset 0 0 0 1px var(--lp-line-strong);
}
.lp-stepper .n svg { width: 14px; height: 14px; display: block; }
.lp-stepper li.is-done { color: var(--lp-text-2); }
.lp-stepper li.is-done .n { color: var(--v-ok); background: var(--v-ok-bg); box-shadow: inset 0 0 0 1px var(--v-ok-line); }
.lp-stepper li.is-now { color: var(--lp-text); font-weight: 700; }
.lp-stepper li.is-now .n { background: var(--lp-accent); color: var(--lp-on-accent); box-shadow: none; }
.lp-stepper-m { display: none; }
.lp-sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
@media (max-width: 640px) {
  /* 좁은 화면: 단계 목록은 화면에서만 감추고(.lp-sr 방식) 화면 읽기 프로그램엔 그대로 읽힌다 —
     보이는 'n/전체' 한 줄(.lp-stepper-m)은 aria-hidden이라 중복으로 읽히지 않는다 */
  .lp-stepper {
    position: absolute !important; width: 1px !important; height: 1px !important;
    overflow: hidden !important; clip: rect(0 0 0 0) !important; white-space: nowrap !important;
    margin: 0 !important;
  }
  .lp-stepper-m { display: block; margin: 0 0 16px; }
  .lp-stepper-m p { margin: 0 0 6px !important; font-size: 15px; font-weight: 600; color: var(--lp-text); }
  .lp-progress { height: 4px; border-radius: 999px; background: var(--lp-sunken); overflow: hidden; }
  .lp-progress span { display: block; height: 100%; background: var(--lp-accent); }
}

/* ── 판정 배너 (결과 맨 위 한 줄) — 의미색 옅은 바탕 + 왼쪽 띠, 알림과 같은 문법 ── */
.lp-verdict-banner {
  border-radius: 12px; padding: 12px 16px 12px 18px; margin: 0 0 12px;
  font-size: 17px; font-weight: 700; line-height: 1.45; letter-spacing: -0.01em;
}
.lp-verdict-banner .sub { display: block; margin-top: 2px; font-size: 14px; font-weight: 500; }
.lp-verdict-banner.is-ban { background: var(--v-ban-bg); box-shadow: inset 4px 0 0 var(--v-ban-fill); color: var(--v-ban); }
.lp-verdict-banner.is-chk { background: var(--v-chk-bg); box-shadow: inset 4px 0 0 var(--v-chk-fill); color: var(--v-chk); }
.lp-verdict-banner.is-ok  { background: var(--v-ok-bg);  box-shadow: inset 4px 0 0 var(--v-ok-fill);  color: var(--v-ok); }

/* ── 이슈 카드 (원문 → 수정 제안) ── */
[class*="st-key-lp_issue_"] { border-radius: 12px; padding: 14px 16px; margin-bottom: 8px; box-shadow: none; background: var(--lp-subtle); }
.lp-issue-head { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin-bottom: 6px; }
.lp-issue-head .lp-chip { min-height: 28px; }
.lp-issue-line { font-size: 14px; color: var(--lp-muted); font-variant-numeric: tabular-nums; }
.lp-issue-body { font-size: 16px; line-height: 1.7; color: var(--lp-text); overflow-wrap: anywhere; }
.lp-issue-body .arrow { color: var(--lp-muted); margin: 0 6px; }
.lp-issue-body b { font-weight: 700; }

/* ── 파일 드롭존(크게) ── */
.st-key-lp_drop [data-testid="stFileUploaderDropzone"] {
  min-height: 160px; display: flex; flex-direction: column; align-items: center; justify-content: center;
  text-align: center; gap: 8px;
}
.st-key-lp_drop [data-testid="stFileUploaderDropzone"]::before { content: "📄"; font-size: 28px; line-height: 1; }
@media (max-width: 640px) { .st-key-lp_drop [data-testid="stFileUploaderDropzone"] { min-height: 120px; } }

/* ── 화면 아래에 붙는 실행 영역 ── */
[class*="st-key-lp_action"] {
  position: sticky; bottom: 0; z-index: 5; background: var(--lp-bg);
  border-top: 1px solid var(--lp-line); padding: 12px 0 calc(12px + env(safe-area-inset-bottom));
}
/* 1.5x+: 키 컨테이너를 같은 높이의 stLayoutWrapper가 한 번 더 감싸서 위 sticky는 움직일 틈이 없다
   (실제 브라우저 확인) — 감싸는 래퍼를 붙인다. 붙는 범위는 본문 세로 블록 안: 실행 영역보다 위(입력)를
   지날 때만 화면 아래에 붙고, 아래(결과)로 내려가면 제자리에 놓여 결과를 가리지 않는다.
   :has()를 모르는 브라우저는 붙지 않을 뿐(따로 둔 규칙이라 다른 규칙엔 영향 없음). */
[data-testid="stLayoutWrapper"]:has(> [class*="st-key-lp_action"]) { position: sticky; bottom: 0; z-index: 5; }
@media (max-width: 640px) {
  [class*="st-key-lp_action"] [data-testid="stBaseButton-primary"] { min-height: 56px; width: 100%; }
}

/* ── 안내 체크리스트 카드 ── */
.lp-check-t { font-size: 17px; font-weight: 600; color: var(--lp-text); margin: 0 0 8px; }
.lp-check { list-style: none; margin: 0 !important; padding: 0 !important; counter-reset: c; }
.lp-check li {
  display: flex; align-items: flex-start; gap: 10px; margin: 0 0 8px !important;
  font-size: 16px; line-height: 1.55; color: var(--lp-text-2);
}
.lp-check li::before {
  counter-increment: c; content: counter(c);
  flex: none; width: 26px; height: 26px; border-radius: 50%;
  display: inline-flex; align-items: center; justify-content: center;
  font-size: 14px; font-weight: 700; color: var(--lp-muted);
  background: var(--lp-sunken); box-shadow: inset 0 0 0 1px var(--lp-line-strong);
}
.lp-check.is-plain li::before { content: "•"; counter-increment: none; }

/* ── 사이드바 다시 펼치기 버튼: 손가락 탭 최소 44px ── */
[data-testid="stExpandSidebarButton"],
[data-testid="stSidebarCollapsedControl"] button {
  min-width: 44px !important; min-height: 44px !important;
  width: 44px !important; height: 44px !important;
}

/* ════ 모드별 포인트 (검토 = 보라 · 초안 쓰기 = 청록 · 사용 안내 = 회색) ════
   app.py가 모드 바 바로 아래에 .lp-mode-intro.lp-mode-{review|draft|guide} 줄을 그린다.
   본문(.stMain)이 그 표식을 품으면 --lp-mode-* 값을 바꾸고, 아래 곳만 그 값을 쓴다:
   현재 단계 칩 · 스테퍼 현재 원 · 선택 카드 · 본문 세그먼트 선택 칸 · 본문 주요 버튼.
   로고·포커스 링·입력 포커스·모드 바는 그대로 보라(사이드바도 .stMain 밖이라 그대로).
   :has()는 Streamlit 1.59–1.68 모두에서 DOM 구조와 무관하게 동작한다(표식은 클래스로만 찾음). */
.stMain:has(.lp-mode-draft) {
  --lp-mode: var(--lp-draft); --lp-mode-hover: var(--lp-draft-hover);
  --lp-mode-text: var(--lp-draft-text); --lp-mode-soft: var(--lp-draft-soft);
  --lp-mode-line: var(--lp-draft-line);
}
.stMain:has(.lp-mode-guide) {
  --lp-mode: var(--lp-neutral); --lp-mode-hover: var(--lp-neutral-hover);
  --lp-mode-text: var(--lp-neutral-text); --lp-mode-soft: var(--lp-neutral-soft);
  --lp-mode-line: var(--lp-neutral-line);
}
.stMain:has(:is(.lp-mode-draft, .lp-mode-guide)) .lp-step-n {
  background: var(--lp-mode-soft); color: var(--lp-mode-text); box-shadow: inset 0 0 0 1px var(--lp-mode-line);
}
.stMain:has(:is(.lp-mode-draft, .lp-mode-guide)) .lp-step-status.is-now {
  color: var(--lp-mode-text); background: var(--lp-mode-soft); border-color: var(--lp-mode-line);
}
.stMain:has(:is(.lp-mode-draft, .lp-mode-guide)) .lp-stepper li.is-now .n,
.stMain:has(:is(.lp-mode-draft, .lp-mode-guide)) .lp-progress span { background: var(--lp-mode); color: var(--lp-on-accent); }
.stMain:has(:is(.lp-mode-draft, .lp-mode-guide)) [class*="st-key-lp_cards"] [data-testid="stRadioOption"]:has(input:checked) {
  border-color: var(--lp-mode-text);
  box-shadow: inset 0 0 0 1px var(--lp-mode-text); background: var(--lp-mode-soft);
}
.stMain:has(:is(.lp-mode-draft, .lp-mode-guide)) [class*="st-key-lp_cards"] [data-testid="stRadioOption"]:has(input:checked) p { color: var(--lp-mode-text) !important; }
.stMain:has(:is(.lp-mode-draft, .lp-mode-guide)) [class*="st-key-lp_cards"] [data-testid="stRadioOption"]:has(input:checked) [data-testid="stCaptionContainer"] p { color: var(--lp-text-2) !important; }
/* 본문 세그먼트(분량 기준 등)의 선택 칸도 모드 색 — 포커스 외곽선은 보라 그대로, 모드 바(lp_seg_mode)는 제외 */
.stMain:has(:is(.lp-mode-draft, .lp-mode-guide)) [class*="st-key-lp_seg"]:not(.st-key-lp_seg_mode) [data-testid="stRadioOption"]:has(input:checked) {
  box-shadow: inset 0 0 0 1.5px var(--lp-mode-text), var(--lp-seg-on-shadow);
}
.stMain:has(:is(.lp-mode-draft, .lp-mode-guide)) [class*="st-key-lp_seg"]:not(.st-key-lp_seg_mode) [data-testid="stRadioOption"]:has(input:checked) p { color: var(--lp-mode-text) !important; }
.stMain:has(:is(.lp-mode-draft, .lp-mode-guide)) [data-testid="stBaseButton-primary"] {
  background: var(--lp-mode); border-color: var(--lp-mode); color: var(--lp-on-accent);
}
.stMain:has(:is(.lp-mode-draft, .lp-mode-guide)) [data-testid="stBaseButton-primary"]:hover:not(:disabled) {
  background: var(--lp-mode-hover); border-color: var(--lp-mode-hover); color: var(--lp-on-accent);
}
/* 사용 안내의 주요 버튼은 회색 채움이면 '꺼진 버튼'처럼 보인다 — 기본 보라로 되돌린다 */
.stMain:has(.lp-mode-guide) [data-testid="stBaseButton-primary"] {
  background: var(--lp-accent); border-color: var(--lp-accent); color: var(--lp-on-accent);
}
.stMain:has(.lp-mode-guide) [data-testid="stBaseButton-primary"]:hover:not(:disabled) {
  background: var(--lp-accent-hover); border-color: var(--lp-accent-hover); color: var(--lp-on-accent);
}

/* ── 모드 바 아래 한 줄 소개 (모드마다 다른 문장) ── */
.lp-mode-intro {
  display: flex; align-items: center; gap: 8px; margin: 4px 0 8px;
  font-size: 15px; line-height: 1.55; color: var(--lp-text-2);
}
.lp-mode-intro::before {
  content: ""; flex: none; width: 8px; height: 8px; border-radius: 50%; background: var(--lp-accent);
}
.lp-mode-intro.lp-mode-draft::before { background: var(--lp-draft); }
.lp-mode-intro.lp-mode-guide::before { background: var(--lp-neutral); }
/* 첫 화면에선 문장 없이 표식만 — 빈 줄 자리를 차지하지 않게 감춘다 */
.lp-mode-intro.is-marker { display: none !important; }
[data-testid="stElementContainer"]:has(> * .lp-mode-intro.is-marker) { display: none !important; }

/* ── 첫 화면 작업 카드: 카드마다 작은 색 표식(검토 보라 · 초안 청록 · 안내 회색) ──
   1.68+는 옵션마다 래퍼 div, 1.59–1.62는 label이 직계 자식 → 두 경로를 함께 적는다. */
.st-key-lp_cards_mode [data-testid="stRadioOption"] { position: relative; padding-right: 48px; }
.st-key-lp_cards_mode [data-testid="stRadioOption"]::after {
  content: ""; position: absolute; top: 22px; right: 22px;
  width: 10px; height: 10px; border-radius: 50%;
  background: var(--lp-card-tint, var(--lp-accent));
  box-shadow: 0 0 0 6px var(--lp-card-tint-soft, var(--lp-accent-soft));
}
.st-key-lp_cards_mode [role="radiogroup"] > [data-testid="stRadioOption"]:nth-child(1),
.st-key-lp_cards_mode [role="radiogroup"] > :nth-child(1) > [data-testid="stRadioOption"] {
  --lp-card-tint: var(--lp-accent); --lp-card-tint-soft: var(--lp-accent-soft);
}
.st-key-lp_cards_mode [role="radiogroup"] > [data-testid="stRadioOption"]:nth-child(2),
.st-key-lp_cards_mode [role="radiogroup"] > :nth-child(2) > [data-testid="stRadioOption"] {
  --lp-card-tint: var(--lp-draft); --lp-card-tint-soft: var(--lp-draft-soft);
}
.st-key-lp_cards_mode [role="radiogroup"] > [data-testid="stRadioOption"]:nth-child(3),
.st-key-lp_cards_mode [role="radiogroup"] > :nth-child(3) > [data-testid="stRadioOption"] {
  --lp-card-tint: var(--lp-neutral); --lp-card-tint-soft: var(--lp-neutral-soft);
}
@media (max-width: 640px) {
  .st-key-lp_cards_mode [data-testid="stRadioOption"]::after { top: 18px; right: 18px; }
}

/* 움직임 줄이기: 전환·장식 애니메이션은 끄되, 진행 중임을 알리는 스피너는 계속 돈다 */
@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after { transition: none !important; scroll-behavior: auto !important; }
  :not([data-testid="stSpinner"] *, [data-testid="stSpinnerIcon"],
       [data-testid="stExpanderIconSpinner"], [data-testid="stExpanderIconSpinner"] *,
       [data-testid="stStatusWidget"] *) {
    animation: none !important;
  }
}
</style>
"""

# 로고 마크: 문서 + 체크 (인라인 SVG, 외부 요청 없음)
_MARK_SVG = (
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">'
    '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/>'
    '<path d="M14 3v5h5"/><path d="m9 14.5 2 2 4-4.5"/></svg>'
)


# 어두운 테마 토큰 — 한 곳에서만 정의한다. build_css가 prefers-color-scheme 미디어 쿼리
# (대체 경로)와 .stApp light-dark() 블록(Streamlit 앱 테마를 따름) 두 곳에 함께 넣는다.
# 대비는 WCAG 계산값 기준:
# 흰 글자 on --lp-accent 5.62:1 / on --lp-accent-hover 4.63:1(hover는 더 밝게),
# --lp-accent-text on 배경 8.34:1, --lp-ctl-border on 배경 4.59:1(입력 면 4.25 · 가라앉은 면 4.0),
# --lp-btn-border on 배경 3.6:1 · 카드 면(#202020) 3.3:1, 본문 14.5:1 · 흐린 글자 7.04:1.
# 모드 포인트: 흰 글자 on --lp-draft 5.07 / hover 4.67, --lp-draft-text on 배경 9.8 · 옅은 면 6.7;
# 흰 글자 on --lp-neutral 5.24 / hover 4.61, 채움 on 배경 3.47(청록)·3.35(회색).
_DARK_TOKENS = """
  --lp-bg: #191919;
  --lp-surface: #202020;
  --lp-subtle: #202020;
  --lp-sunken: #252525;
  --lp-text: #E9E9E7;
  --lp-text-2: #CFCFCB;
  --lp-muted: #A5A49F;
  --lp-line: #2F2F2F;
  --lp-line-strong: #3F3F3F;

  --lp-accent: #6152DB;
  --lp-accent-hover: #7262E0;
  --lp-accent-text: #B4A9F7;
  --lp-accent-soft: rgba(97,82,219,0.18);
  --lp-accent-line: rgba(180,169,247,0.30);
  --lp-ring: 0 0 0 3px rgba(180,169,247,0.30);

  --lp-draft: #0E7C72;
  --lp-draft-hover: #12827A;
  --lp-draft-text: #5FD4C4;
  --lp-draft-soft: rgba(20,184,166,0.16);
  --lp-draft-line: rgba(95,212,196,0.30);
  --lp-neutral: #6E6C67;
  --lp-neutral-hover: #77756F;
  --lp-neutral-text: #CFCFCB;
  --lp-neutral-soft: rgba(164,160,151,0.14);
  --lp-neutral-line: rgba(164,160,151,0.30);

  --lp-ctl-border: #85827C;
  --lp-btn-border: #73716B;
  --lp-seg-on: #383838;
  --lp-seg-on-shadow: inset 0 0 0 1px #4A4A4A, 0 1px 2px rgba(0,0,0,.4);

  --lp-shadow-sm: 0 1px 2px rgba(0,0,0,0.35);
  --lp-shadow: 0 1px 2px rgba(0,0,0,0.35);
  --lp-card-hover: #75726C;

  --v-ban: #FDA29B; --v-ban-bg: rgba(240,68,56,0.14);  --v-ban-line: rgba(240,68,56,0.32);  --v-ban-fill: #F97066;
  --v-fix: #FDBA74; --v-fix-bg: rgba(239,104,32,0.14); --v-fix-line: rgba(239,104,32,0.32); --v-fix-fill: #F38744;
  --v-chk: #FEC84B; --v-chk-bg: rgba(247,144,9,0.13);  --v-chk-line: rgba(247,144,9,0.30);  --v-chk-fill: #FDB022;
  --v-chk-dash: #FDB022;
  --v-jdg: #FDE272; --v-jdg-bg: rgba(234,170,8,0.12);  --v-jdg-line: rgba(234,170,8,0.30);  --v-jdg-fill: #FAC515;
  --v-adv: #CFCFCB; --v-adv-bg: rgba(164,160,151,0.14); --v-adv-line: rgba(164,160,151,0.28); --v-adv-fill: #787671;
  --v-ok:  #75E0A7; --v-ok-bg:  rgba(23,178,106,0.14); --v-ok-line:  rgba(23,178,106,0.30); --v-ok-fill:  #47CD89;
"""

_DARK_PLACEHOLDER = "/*__LP_DARK_TOKENS__*/"


def _current_theme_type() -> str | None:
    """Streamlit이 알려 주는 현재 테마('light'/'dark'). 모르면 None."""
    try:
        ctx = getattr(st, "context", None)
        value = getattr(getattr(ctx, "theme", None), "type", None)
    except Exception:
        return None
    return value if value in ("light", "dark") else None


_TOKEN_RE = re.compile(r"(--[\w-]+):\s*([^;]+);")
_COLOR_RE = re.compile(r"#[0-9A-Fa-f]{3,8}|rgba?\([^)]*\)")

# 그림자처럼 색 하나가 아닌 토큰은 부분마다 light-dark()로 짝을 맞춘다
# (밝음/어두움 값은 :root 블록·_DARK_TOKENS와 같다 — 테스트가 대조).
_PAIRED_LIGHT_DARK = {
    "--lp-ring": "0 0 0 3px light-dark(rgba(86,69,212,0.22), rgba(180,169,247,0.30))",
    "--lp-seg-on-shadow": (
        "inset 0 0 0 1px light-dark(transparent, #4A4A4A), "
        "0 1px 2px light-dark(rgba(15,15,15,0.08), rgba(0,0,0,.4)), "
        "0 1px 6px light-dark(rgba(15,15,15,0.06), transparent)"
    ),
    "--lp-shadow-sm": "0 1px 2px light-dark(rgba(15,15,15,0.04), rgba(0,0,0,0.35))",
    "--lp-shadow": (
        "0 1px 2px light-dark(rgba(15,15,15,0.04), rgba(0,0,0,0.35)), "
        "0 4px 12px light-dark(rgba(15,15,15,0.06), transparent)"
    ),
}


def _tokens(src: str) -> dict[str, str]:
    return {k: " ".join(v.split()) for k, v in _TOKEN_RE.findall(src)}


def _light_tokens() -> dict[str, str]:
    """_CSS 맨 앞 :root 블록(밝은 토큰)."""
    start = _CSS.index(":root {")
    return _tokens(_CSS[start:_CSS.index("}", start)])


@functools.lru_cache(maxsize=1)
def _light_dark_tokens() -> str:
    """어두운 토큰이 있는 모든 이름을 light-dark(밝음, 어두움)로 묶은 선언 목록."""
    light = _light_tokens()
    out = []
    for name, dark in _tokens(_DARK_TOKENS).items():
        if name in _PAIRED_LIGHT_DARK:
            value = _PAIRED_LIGHT_DARK[name]
        else:
            lv = light[name]
            if not (_COLOR_RE.fullmatch(lv) and _COLOR_RE.fullmatch(dark)):
                raise ValueError(f"{name}: 색 하나가 아닌 값은 _PAIRED_LIGHT_DARK에 짝을 적어야 합니다")
            value = f"light-dark({lv}, {dark})"
        out.append(f"    {name}: {value};")
    return "\n".join(out)


_NO_LIGHT_DARK = "@supports not (color: light-dark(#000, #fff))"


def _old_browser_fallback(theme_type: str | None) -> str:
    """light-dark()를 모르는 구형 브라우저용: 서버가 아는 앱 테마로 .stApp 토큰을 고정한다.

    미디어 쿼리(OS 테마)만으로는 앱 메뉴에서 강제한 테마와 어긋날 수 있어서다. 서버 값은
    재실행 때만 바뀌므로 새 브라우저에선 쓰지 않는다(@supports not). 테마를 모르면 넣지 않는다.
    """
    if theme_type == "dark":
        body = _DARK_TOKENS
    elif theme_type == "light":
        light = _light_tokens()
        body = "\n" + "\n".join(
            f"  {name}: {light[name]};" for name in _tokens(_DARK_TOKENS) if name in light
        ) + "\n"
    else:
        return ""
    return f"\n/* 구형 브라우저: 앱 테마({theme_type}) 고정 */\n{_NO_LIGHT_DARK} {{\n  .stApp {{{body}  }}\n}}"


def build_css(theme_type: str | None = None) -> str:
    """디자인 시스템 CSS 문자열.

    페이지가 열린 채 기기 테마가 바뀌어도(재실행 없음) 토큰이 따라가도록 두 테마 값을 모두 보내
    브라우저가 고르게 한다.
    1) :root 밝은 토큰 + @media (prefers-color-scheme: dark) 어두운 토큰 — 기본 대체 경로
       (OS 테마를 실시간으로 따른다)
    2) light-dark()를 아는 브라우저: .stApp에 light-dark(밝음, 어두움) 토큰. Streamlit은 .stApp에
       color-scheme: light|dark를 현재 앱 테마대로 건다 — 메뉴에서 강제한 테마든 '시스템 설정'이든
       그 값을 그대로 따라가므로 OS와 앱 테마가 달라도(강제 선택) 어긋나지 않고, 전환도 즉시 반영된다.
    3) light-dark()를 모르는 구형 브라우저: theme_type(서버가 아는 앱 테마)으로 .stApp 토큰을 고정
       (@supports not 안 — 새 브라우저의 결과는 theme_type과 무관하게 같다).
    한계: .stApp 밖(body 바로 아래) 팝오버·툴팁은 :root 토큰(OS 테마)을 따른다 — docs/design-spec.md.
    """
    dark = (
        "@media (prefers-color-scheme: dark) {\n  :root {" + _DARK_TOKENS + "  }\n}\n"
        "/* Streamlit 앱 테마(.stApp color-scheme)를 그대로 따른다 — 강제 선택·실시간 전환 모두 */\n"
        "@supports (color: light-dark(#000, #fff)) {\n  .stApp {\n"
        + _light_dark_tokens()
        + "\n  }\n}"
        + _old_browser_fallback(theme_type)
    )
    return _CSS.replace(_DARK_PLACEHOLDER, dark)


def apply_theme() -> None:
    """디자인 시스템 CSS를 주입한다. set_page_config 직후 매 실행마다 호출한다.

    테마 판정은 브라우저가 한다(build_css 참고) — 재실행 없이 테마가 바뀌어도 토큰이 따라간다.
    _current_theme_type은 light-dark()를 모르는 구형 브라우저 대체 블록에만 쓰인다
    (표 색은 verdict_cell_style_themed가 따로 판정).
    """
    st.markdown(build_css(_current_theme_type()), unsafe_allow_html=True)


def render_brand_header(subtitle: str = "") -> None:
    """작은 로고 마크 + 제목 + 한 줄 설명의 상단 헤더를 렌더한다."""
    sub = f'<p class="lp-hero-sub">{html.escape(subtitle)}</p>' if subtitle else ""
    st.markdown(
        '<div class="lp-hero">'
        f'<span class="lp-mark">{_MARK_SVG}</span>'
        '<div class="lp-hero-text">'
        '<div class="lp-hero-row">'
        '<h1 class="lp-hero-title">생기부 도우미</h1>'
        '<span class="lp-hero-tag">학교생활기록부 검토·작성</span>'
        "</div>"
        f"{sub}"
        "</div></div>",
        unsafe_allow_html=True,
    )


def render_page_intro(title: str, sub: str = "", trust: str = "", container=None) -> None:
    """첫 화면 소개: 제목 한 줄(22px/600) + 설명(16px) + 신뢰 한 줄(14px 흐린 글자). 장식 없음."""
    target = container if container is not None else st
    sub_html = f'<p class="lp-intro-sub">{html.escape(sub)}</p>' if sub else ""
    trust_html = f'<p class="lp-trust">{html.escape(trust)}</p>' if trust else ""
    target.markdown(
        '<div class="lp-intro">'
        f'<h2 class="lp-intro-t">{html.escape(title)}</h2>'
        f"{sub_html}{trust_html}"
        "</div>",
        unsafe_allow_html=True,
    )


MODE_ACCENT_SLUGS = ("review", "draft", "guide")


def mode_intro_html(slug: str, text: str = "") -> str:
    """모드 바 아래 한 줄 소개 + 모드 표식(.lp-mode-{slug}).

    본문(.stMain)이 이 표식을 품으면 CSS가 모드별 포인트 색을 고른다.
    text가 비면 보이지 않는 표식만 남긴다(첫 화면 — 카드 설명이 대신함).
    """
    slug = slug if slug in MODE_ACCENT_SLUGS else "review"
    if not text:
        return f'<p class="lp-mode-intro lp-mode-{slug} is-marker" aria-hidden="true"></p>'
    return f'<p class="lp-mode-intro lp-mode-{slug}">{html.escape(text)}</p>'


def render_mode_intro(slug: str, text: str = "", container=None) -> None:
    target = container if container is not None else st
    target.markdown(mode_intro_html(slug, text), unsafe_allow_html=True)


# 완료 단계 체크 아이콘 (인라인 SVG, 외부 요청 없음)
_CHECK_SVG = (
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" '
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">'
    '<path d="m5 12.5 4.5 4.5L19 7.5"/></svg>'
)

STEP_STATUS_CLASS = {"완료": "is-done", "지금 할 일": "is-now"}


def stepper_html(steps: list[str], current: int) -> str:
    """진행 표시 HTML. current는 1부터 — 앞 단계는 완료(✓), current는 지금, 뒤는 남음."""
    total = len(steps)
    cur = max(1, min(int(current), total)) if total else 0
    items = []
    for i, label in enumerate(steps, start=1):
        if i < cur:
            cls, mark, state = "is-done", _CHECK_SVG, "완료"
        elif i == cur:
            cls, mark, state = "is-now", str(i), "지금"
        else:
            cls, mark, state = "is-todo", str(i), "남음"
        aria = ' aria-current="step"' if i == cur else ""
        items.append(
            f'<li class="{cls}"{aria}><span class="n">{mark}</span>'
            f'<span class="t">{html.escape(label)}</span>'
            f'<span class="lp-sr">({state})</span></li>'
        )
    pct = round(cur / total * 100) if total else 0
    now_label = html.escape(steps[cur - 1]) if total else ""
    return (
        f'<ol class="lp-stepper" aria-label="진행 단계">{"".join(items)}</ol>'
        f'<div class="lp-stepper-m" aria-hidden="true"><p>{cur}/{total} · {now_label}</p>'
        f'<div class="lp-progress"><span style="width:{pct}%"></span></div></div>'
    )


def render_stepper(steps: list[str], current: int, container=None) -> None:
    """작업 흐름 맨 위 얇은 진행 표시(작은 원 + 글자). 모바일은 'n/전체 · 단계' 한 줄."""
    target = container if container is not None else st
    target.markdown(stepper_html(steps, current), unsafe_allow_html=True)


def render_step(n: int | str, title: str, container=None, status: str = "") -> None:
    """번호가 붙은 단계 제목. n은 순서 번호(또는 짧은 기호).

    status('완료'/'지금 할 일'/'선택' 등)가 있으면 오른쪽에 작은 상태 칩을 붙인다.
    """
    target = container if container is not None else st
    chip = ""
    if status:
        cls = STEP_STATUS_CLASS.get(status, "")
        chip = f'<span class="lp-step-status {cls}">{html.escape(status)}</span>'
    target.markdown(
        '<div class="lp-step">'
        f'<span class="lp-step-n">{html.escape(str(n))}</span>'
        f'<h3 class="lp-step-t">{html.escape(title)}</h3>'
        f"{chip}"
        "</div>",
        unsafe_allow_html=True,
    )


VERDICT_BANNER_CLASS = {"ban": "is-ban", "chk": "is-chk", "ok": "is-ok"}


def verdict_banner_html(level: str, title: str, sub: str = "") -> str:
    cls = VERDICT_BANNER_CLASS.get(level, "is-chk")
    sub_html = f'<span class="sub">{html.escape(sub)}</span>' if sub else ""
    return (
        f'<div class="lp-verdict-banner {cls}" role="status">'
        f"{html.escape(title)}{sub_html}</div>"
    )


def render_verdict_banner(level: str, title: str, sub: str = "", container=None) -> None:
    """결과 맨 위 판정 배너 한 줄. level: 'ban'(빨강) · 'chk'(주황) · 'ok'(초록)."""
    target = container if container is not None else st
    target.markdown(verdict_banner_html(level, title, sub), unsafe_allow_html=True)


def render_checklist(title: str, items: list[str], container=None, numbered: bool = True) -> None:
    """안내 체크리스트 카드 내용: 제목 + 번호 원(또는 점) 목록. 모두 escape."""
    target = container if container is not None else st
    cls = "lp-check" if numbered else "lp-check is-plain"
    lis = "".join(f"<li><span>{html.escape(t)}</span></li>" for t in items)
    target.markdown(
        f'<p class="lp-check-t">{html.escape(title)}</p><ol class="{cls}">{lis}</ol>',
        unsafe_allow_html=True,
    )


def render_sub(text: str, container=None) -> None:
    """단계 안 소제목(15px/600, 흐린 글자). 이모지 없이 짧게 쓴다.

    h4 대신 role=heading을 쓴다 — 원시 h태그는 Streamlit이 앵커 링크를 붙이기 때문.
    """
    target = container if container is not None else st
    target.markdown(
        f'<p class="lp-sub" role="heading" aria-level="4">{html.escape(text)}</p>',
        unsafe_allow_html=True,
    )


def render_side_label(text: str) -> None:
    """사이드바 그룹 라벨."""
    st.markdown(
        f'<div class="lp-side-label">{html.escape(text)}</div>', unsafe_allow_html=True
    )


def render_note(paragraphs: list[tuple[str, str, str]]) -> None:
    """조용한 안내 패널. 각 문단은 (앞, 굵게, 뒤) 세 조각 — 모두 escape된다."""
    body = "".join(
        f"<p>{html.escape(a)}<b>{html.escape(b)}</b>{html.escape(c)}</p>"
        for a, b, c in paragraphs
    )
    st.markdown(f'<div class="lp-note">{body}</div>', unsafe_allow_html=True)


# 판정 문자열 → 배지 클래스 (core/report.py VERDICT_* 와 일치)
VERDICT_CLASS = {
    "기재 불가": "lp-v-ban",
    "수정 필요": "lp-v-fix",
    "확인 필요": "lp-v-chk",
    "교사 판단 필요": "lp-v-jdg",
    "권고": "lp-v-adv",
    "통과": "lp-v-ok",
}

# st.dataframe Styler용 (판정 칸 글자색·바탕). 표는 캔버스로 그려져 CSS 변수를 못 쓰므로
# 불투명한 옅은 바탕 + 진한 글자로 밝은/어두운 테마 모두에서 대비(AA)를 지킨다.
VERDICT_CELL_STYLE = {
    "기재 불가": "color: #B42318; background-color: #FEF3F2; font-weight: 700;",
    "수정 필요": "color: #B93815; background-color: #FEF6EE; font-weight: 700;",
    "교사 판단 필요": "color: #854A0E; background-color: #FEFBE8; font-weight: 700;",
    "확인 필요": "color: #93370D; background-color: #FFFAEB; font-weight: 700;",
    "권고": "color: #5D5B54; background-color: #F1F0EE;",
    "통과": "color: #067647; background-color: #ECFDF3; font-weight: 700;",
}


# 어두운 테마용 — 어두운 바탕에 옅은 색 글자 + 반투명 바탕
VERDICT_CELL_STYLE_DARK = {
    "기재 불가": "color: #FDA29B; background-color: rgba(240,68,56,0.16); font-weight: 700;",
    "수정 필요": "color: #FDBA74; background-color: rgba(239,104,32,0.16); font-weight: 700;",
    "교사 판단 필요": "color: #FDE272; background-color: rgba(234,170,8,0.14); font-weight: 700;",
    "확인 필요": "color: #FEC84B; background-color: rgba(247,144,9,0.15); font-weight: 700;",
    "권고": "color: #CFCFCB; background-color: rgba(164,160,151,0.14);",
    "통과": "color: #75E0A7; background-color: rgba(23,178,106,0.16); font-weight: 700;",
}

_VERDICT_ORDER = ("기재 불가", "수정 필요", "교사 판단 필요", "확인 필요", "권고", "통과")


def verdict_cell_style(value, styles: dict | None = None) -> str:
    """판정 칸 값에 맞는 CSS. '확인 필요 · 교사 판단 필요'는 교사 판단 색을 쓴다."""
    table = styles if styles is not None else VERDICT_CELL_STYLE
    s = str(value)
    for key in _VERDICT_ORDER:
        if key in s:
            return table[key]
    return ""


def verdict_cell_style_themed(value) -> str:
    """현재 브라우저 테마(밝음/어두움)에 맞춘 판정 칸 CSS (st.dataframe Styler용)."""
    try:
        dark = getattr(st.context.theme, "type", None) == "dark"
    except Exception:
        dark = False
    return verdict_cell_style(value, VERDICT_CELL_STYLE_DARK if dark else None)


def render_verdict_chips(items: list[tuple[str, int]]) -> None:
    """(판정 라벨, 건수) 목록을 분포 막대 + 색 배지 줄로 렌더한다. 0건은 생략."""
    shown = [(label, int(n)) for label, n in items if n]
    if not shown:
        return
    total = sum(n for _, n in shown)
    bar = "".join(
        f'<span class="{VERDICT_CLASS.get(label, "lp-v-adv")}" '
        f'style="flex-grow:{n}"></span>'
        for label, n in shown
    )
    chips = "".join(
        f'<span class="lp-chip {VERDICT_CLASS.get(label, "lp-v-adv")}">'
        f"{html.escape(label)} <b>{n}</b></span>"
        for label, n in shown
    )
    st.markdown(
        '<div class="lp-summary">'
        '<div class="lp-summary-head"><span>판정별 건수</span>'
        f'<span class="lp-summary-total"><b>{total}</b>건</span></div>'
        f'<div class="lp-bar" aria-hidden="true">{bar}</div>'
        f'<div class="lp-chips">{chips}</div>'
        "</div>",
        unsafe_allow_html=True,
    )


def verdict_class(value) -> str:
    """판정 문자열(복합 라벨 포함) → 배지 클래스. '확인 필요 · 교사 판단 필요'는 교사 판단 색."""
    s = str(value)
    for key in _VERDICT_ORDER:
        if key in s:
            return VERDICT_CLASS[key]
    return "lp-v-adv"


def issue_highlight_class(verdict) -> str:
    """이슈 카드 원문 하이라이트 클래스 — 기재 불가·수정 필요 = 빨강 실선(lp-hl-ban),
    확인 필요·교사 판단 = 호박 점선(lp-hl-chk), 권고·오탈자 등 = 없음(굵게만)."""
    s = str(verdict)
    if "기재 불가" in s or "수정 필요" in s:
        return "lp-hl-ban"
    if "확인 필요" in s or "교사 판단" in s:
        return "lp-hl-chk"
    return ""


def issue_card_html(verdict: str, line, excerpt: str, suggestion: str) -> str:
    """이슈 카드 머리(판정 칩 + 줄) + 본문(원문 → 수정 제안). 모두 escape, 한 줄 HTML 블록."""
    def one_line(t) -> str:
        return html.escape(" ".join(str(t or "").split()))

    line_txt = f"줄 {html.escape(str(line))}" if str(line or "-") != "-" else ""
    sug = one_line(suggestion)
    hl = issue_highlight_class(verdict)
    body = (
        f'<span class="{hl}">{one_line(excerpt)}</span>' if hl else f"<b>{one_line(excerpt)}</b>"
    )
    if sug and sug != "-":
        body += f'<span class="arrow" aria-label="고치면">→</span><b>{sug}</b>'
    return (
        '<div class="lp-issue">'
        f'<div class="lp-issue-head"><span class="lp-chip {verdict_class(verdict)}">'
        f"{html.escape(str(verdict))}</span>"
        f'<span class="lp-issue-line">{line_txt}</span></div>'
        f'<div class="lp-issue-body">{body}</div>'
        "</div>"
    )
