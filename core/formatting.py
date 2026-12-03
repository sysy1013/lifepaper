# -*- coding: utf-8 -*-
"""하이라이트 HTML 렌더링 / 검토 결과 DataFrame 변환."""

from __future__ import annotations

import html
import io
import re

from core.lazy import lazy_module
from core.rules import neis_bytes

# pandas는 표·엑셀을 만들 때 처음 불러온다(첫 화면 import 지연 방지).
pd = lazy_module("pandas")

# ──────────────────────────────────────────────
# CSV/XLSX 수식 주입(formula injection) 방지
# ──────────────────────────────────────────────
# 엑셀·한셀·구글 시트는 =, +, -, @, 탭, CR 로 시작하는 셀을 수식으로 해석할 수 있다.
# 학생 본문·Gemini 응답·파일명이 셀에 그대로 들어가므로 내보내기 직전에 무력화한다.
# 전각 ＝(FF1D) ＋(FF0B) －(FF0D) ＠(FF20): 일본어/한국어 IME 환경 엑셀은 전각 '＝'로 시작하는
# 입력을 수식으로 바꾸는 경우가 있고, 일부 스프레드시트는 가져올 때 NFKC 정규화를 한다.
# 텍스트 셀 앞에 작은따옴표 하나가 붙는 비용뿐이라 보수적으로 함께 막는다.
_FULLWIDTH_PREFIXES = (chr(0xFF1D), chr(0xFF0B), chr(0xFF0D), chr(0xFF20))
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r") + _FULLWIDTH_PREFIXES
# 앞쪽 공백: 일반 공백 + 전각 공백(U+3000) + NBSP(U+00A0). 보이지 않는 문자는 chr로 적는다.
_LEADING_WS = " " + chr(0x3000) + chr(0x00A0)
# 단독 기호는 빈 값 자리표시일 뿐 수식이 아니다
_PLACEHOLDERS = ("-", "+", chr(0xFF0D), chr(0xFF0B))


def neutralize_cell(v):
    """문자열이 (앞 공백 뒤) 수식 시작 문자로 시작하면 작은따옴표를 붙여 텍스트로 만든다.

    반각 = + - @ 탭 CR 과 전각 ＝ ＋ － ＠ 를 수식 시작 문자로 본다.
    문자열이 아닌 값(숫자·None 등)은 그대로 둔다 — 숫자 열의 음수는 건드리지 않는다.
    """
    if not isinstance(v, str):
        return v
    stripped = v.lstrip(_LEADING_WS)
    if stripped in _PLACEHOLDERS:
        return v  # 빈 값 자리표시 '-'는 수식이 아니다
    if stripped.startswith(_FORMULA_PREFIXES) or v.startswith(("\t", "\r")):
        return "'" + v
    return v


def neutralize_df(df: pd.DataFrame) -> pd.DataFrame:
    """DataFrame의 모든 문자열 셀(과 문자열 열 이름)을 neutralize_cell로 처리한 사본."""
    out = df.copy()
    for col in out.columns:
        if out[col].dtype == object or pd.api.types.is_string_dtype(out[col]):
            out[col] = out[col].map(neutralize_cell)
    out.columns = [neutralize_cell(c) for c in out.columns]
    return out


def safe_csv_bytes(df: pd.DataFrame) -> bytes:
    """수식 주입을 무력화한 CSV(utf-8-sig, 인덱스 없음) 바이트."""
    return neutralize_df(df).to_csv(index=False).encode("utf-8-sig")


def safe_xlsx_bytes(df: pd.DataFrame, sheet_name: str = "Sheet1") -> bytes:
    """수식 주입을 무력화한 단일 시트 엑셀(.xlsx, 인덱스 없음) 바이트.

    app.py 등에서 DataFrame을 직접 to_excel 하지 말고 이 함수를 쓴다.
    """
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        neutralize_df(df).to_excel(writer, sheet_name=sheet_name[:31] or "Sheet1", index=False)
    return buf.getvalue()

# ──────────────────────────────────────────────
# 하이라이트 렌더링 / 분량 표시
# ──────────────────────────────────────────────
HIGHLIGHT_STYLE = "background-color: yellow; color: red; font-weight: bold;"
HIGHLIGHT_STYLE_CAUTION = (
    "background-color: #fff3cd; color: #856404; font-weight: bold; "
    "border-bottom: 2px solid #ffc107;"
)
# 테마(CSS)가 속성 선택자 대신 클래스로 하이라이트를 꾸밀 수 있게 붙이는 클래스.
# 인라인 style은 호환을 위해 그대로 둔다(테마 CSS가 없으면 인라인 스타일로 보임).
HIGHLIGHT_CLASS = "lp-hl-ban"
HIGHLIGHT_CLASS_CAUTION = "lp-hl-chk"


def highlight_text(
    original: str, words: list[str], severities: dict[str, str] | None = None
) -> str:
    """원본 텍스트에서 위반 단어들을 <span> 하이라이트 처리한 HTML을 만든다.

    원문을 단일 패스로 스캔하므로 검출어끼리 겹쳐도 span이 중첩되지 않는다.
    긴 단어를 정규식 대안(|) 앞에 두어 같은 위치에서는 긴 매치가 우선한다.

    severities: {검출어: "위반"/"주의"} — "주의"는 노란색 스타일, 그 외/미지정은 위반 스타일.
    """
    unique_words = sorted({w for w in words if w.strip()}, key=len, reverse=True)
    if not unique_words:
        return html.escape(original).replace("\n", "<br>")

    severities = severities or {}
    pattern = "|".join(re.escape(w) for w in unique_words)
    parts = []
    last = 0
    for m in re.finditer(pattern, original):
        matched = m.group()
        parts.append(html.escape(original[last : m.start()]))
        if severities.get(matched) == "주의":
            cls, style = HIGHLIGHT_CLASS_CAUTION, HIGHLIGHT_STYLE_CAUTION
        else:
            cls, style = HIGHLIGHT_CLASS, HIGHLIGHT_STYLE
        parts.append(
            f'<span class="{cls}" style="{style}">{html.escape(matched)}</span>'
        )
        last = m.end()
    parts.append(html.escape(original[last:]))

    # 줄바꿈 유지
    return "".join(parts).replace("\n", "<br>")


def build_student_report(b: dict, neis_limit: int = 0) -> str:
    """일괄 검토 결과 dict 하나를 학생별 종합 리포트(plain text)로 조립한다.

    b 키: name, text, findings(list), 선택적 revised / quality / proofread.
    dict에 없는 섹션은 리포트에서 통째로 생략한다.
    """
    div = "─" * 40
    name = b.get("name", "")
    text = b.get("text", "")
    lines: list[str] = []

    # 헤더
    lines.append(f"생기부 검토 리포트 — {name}")
    lines.append(f"글자 수 (공백 포함): {len(text):,}자")
    if neis_limit > 0:
        if len(text) > neis_limit:
            lines.append(
                f"NEIS 제한 초과: {len(text):,}자 / {neis_limit:,}자 "
                f"({len(text) - neis_limit:,}자 초과)"
            )
        else:
            lines.append(f"NEIS 제한 이내: {len(text):,}자 / {neis_limit:,}자")

    # 검출된 기재 금지 표현
    lines.append(div)
    lines.append("[검출된 기재 금지 표현]")
    findings = b.get("findings", [])
    if findings:
        for f in findings:
            sev = f.get("severity", "위반")
            basis = f.get("basis", "")
            meta = f"{sev}/{f.get('reason', '')}"
            if basis:
                meta += f" · {basis}"
            lines.append(
                f"- 「{f.get('word', '')}」 ({meta}) "
                f"→ 추천: {f.get('suggestion_1', '')} / {f.get('suggestion_2', '')}"
            )
    else:
        lines.append("검출 없음")

    # 수정본
    if b.get("revised"):
        lines.append(div)
        lines.append("[수정본]")
        lines.append(b["revised"])

    # 품질 진단
    q = b.get("quality")
    if q:
        lines.append(div)
        lines.append("[품질 진단]")
        scores = q.get("scores", [])
        for s in scores:
            lines.append(
                f"{s.get('criterion', '')} {s.get('score', '-')}/5 — {s.get('comment', '')}"
            )
        if scores:
            avg = sum(float(s.get("score", 0)) for s in scores) / len(scores)
            lines.append(f"종합 평균: {avg:.1f} / 5.0")
        if q.get("overall"):
            lines.append(f"총평: {q['overall']}")
        improvements = q.get("improvements", [])
        if improvements:
            lines.append("개선 제안:")
            for i, imp in enumerate(improvements, 1):
                lines.append(f"  {i}. {imp}")

    # 오탈자
    proofread = b.get("proofread")
    if proofread is not None:
        lines.append(div)
        lines.append("[오탈자]")
        if proofread:
            for it in proofread:
                lines.append(
                    f"- {it.get('wrong', '')} → {it.get('correct', '')} "
                    f"({it.get('reason', '')})"
                )
        else:
            lines.append("발견된 오탈자 없음")

    return "\n".join(lines)


def findings_to_df(findings: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(findings)
    if "severity" not in df.columns:
        df["severity"] = "위반"
    if "source" not in df.columns:
        df["source"] = "-"
    has_basis = any(str(f.get("basis", "")).strip() for f in findings)
    if has_basis and "basis" not in df.columns:
        df["basis"] = ""
    df = df.rename(
        columns={
            "word": "발견된 표현",
            "reason": "위반 사유",
            "basis": "근거",
            "severity": "구분",
            "suggestion_1": "대체 추천 1",
            "suggestion_2": "대체 추천 2",
            "source": "검출 단계",
        }
    )
    cols = ["구분", "발견된 표현", "위반 사유"]
    if has_basis:
        cols.append("근거")
    cols += ["대체 추천 1", "대체 추천 2", "검출 단계"]
    return df[cols]


# ──────────────────────────────────────────────
# 일괄 검토 종합 결과 엑셀(.xlsx) 생성
# ──────────────────────────────────────────────
def build_batch_workbook(batch: list[dict], neis_limit: int = 0) -> bytes:
    """일괄 검토 결과(list of dict)를 여러 시트의 엑셀 통합문서(bytes)로 조립한다.

    시트 구성:
    - "요약": 학생/글자 수/위반/주의/(품질 평균)/(오탈자)
    - "검출 상세": 검출 항목별 행 (학생/검출어/심각도/사유/근거/추천1/추천2)
    - "수정본": 학생/수정본 (revised가 있는 항목만, 없으면 시트 생략)
    - "품질 진단": 학생/기준별 점수/종합/총평 (품질 결과가 있으면)

    batch 각 항목 키: name, text, findings(list), 선택적 revised/quality/proofread.
    빈 batch는 요약 시트만 있는 통합문서를 반환한다.
    """
    batch = batch or []
    any_quality = any(b.get("quality") for b in batch)
    any_proofread = any(b.get("proofread") is not None for b in batch)

    # 요약 시트
    summary_rows = []
    for b in batch:
        text = b.get("text", "")
        findings = b.get("findings", [])
        n_violation = sum(1 for f in findings if f.get("severity", "위반") == "위반")
        n_caution = len(findings) - n_violation
        row = {
            "학생": b.get("name", ""),
            "글자 수": len(text),
            "NEIS 바이트": neis_bytes(text),
            "위반": n_violation,
            "주의": n_caution,
        }
        if neis_limit > 0:
            row["분량"] = (
                f"{len(text) - neis_limit}자 초과"
                if len(text) > neis_limit
                else "이내"
            )
        if any_quality:
            q = b.get("quality")
            scores = q.get("scores", []) if q else []
            row["품질(평균)"] = (
                round(sum(float(s.get("score", 0)) for s in scores) / len(scores), 1)
                if scores
                else "-"
            )
        if any_proofread:
            pr = b.get("proofread")
            row["오탈자"] = len(pr) if pr is not None else "-"
        summary_rows.append(row)
    summary_df = pd.DataFrame(summary_rows) if summary_rows else pd.DataFrame(
        columns=["학생", "글자 수", "위반", "주의"]
    )

    # 검출 상세 시트
    detail_rows = []
    for b in batch:
        for f in b.get("findings", []):
            detail_rows.append(
                {
                    "학생": b.get("name", ""),
                    "검출어": f.get("word", ""),
                    "심각도": f.get("severity", "위반"),
                    "사유": f.get("reason", ""),
                    "근거": f.get("basis", ""),
                    "추천1": f.get("suggestion_1", ""),
                    "추천2": f.get("suggestion_2", ""),
                }
            )
    detail_df = pd.DataFrame(detail_rows) if detail_rows else pd.DataFrame(
        columns=["학생", "검출어", "심각도", "사유", "근거", "추천1", "추천2"]
    )

    # 수정본 시트 (revised가 있는 항목만)
    revised_rows = [
        {"학생": b.get("name", ""), "수정본": b["revised"]}
        for b in batch
        if b.get("revised")
    ]

    # 품질 진단 시트
    quality_rows = []
    for b in batch:
        q = b.get("quality")
        if not q:
            continue
        row = {"학생": b.get("name", "")}
        scores = q.get("scores", [])
        for s in scores:
            row[str(s.get("criterion", ""))] = s.get("score", "-")
        if scores:
            row["종합"] = round(
                sum(float(s.get("score", 0)) for s in scores) / len(scores), 1
            )
        row["총평"] = q.get("overall", "")
        quality_rows.append(row)

    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        neutralize_df(summary_df).to_excel(writer, sheet_name="요약", index=False)
        if batch:
            neutralize_df(detail_df).to_excel(writer, sheet_name="검출 상세", index=False)
        if revised_rows:
            neutralize_df(pd.DataFrame(revised_rows)).to_excel(
                writer, sheet_name="수정본", index=False
            )
        if quality_rows:
            neutralize_df(pd.DataFrame(quality_rows)).to_excel(
                writer, sheet_name="품질 진단", index=False
            )
    return buf.getvalue()


# ──────────────────────────────────────────────
# 나이스 입력용 엑셀(.xlsx) 생성
# ──────────────────────────────────────────────
def build_neis_workbook(batch: list[dict], neis_limit: int = 0) -> bytes:
    """나이스에 그대로 붙여넣을 수 있도록 이름·내용만 담은 단일 시트 엑셀을 만든다.

    시트 "나이스 입력" 열: 이름 / 내용(수정본 우선, 없으면 원문) / 글자 수 /
    NEIS 바이트 / 제한 초과. neis_limit>0이면 바이트 제한(neis_limit*3) 기준으로
    "초과"/"이내"를 표기하고, 제한이 없으면 "-"로 둔다. error 항목은 제외한다.
    """
    batch = batch or []
    byte_limit = neis_limit * 3
    cols = ["이름", "내용", "글자 수", "NEIS 바이트", "제한 초과"]
    rows = []
    for b in batch:
        if b.get("error"):
            continue
        content = b.get("revised") or b.get("text", "")
        nbytes = neis_bytes(content)
        if neis_limit > 0:
            over = "초과" if nbytes > byte_limit else "이내"
        else:
            over = "-"
        rows.append(
            {
                "이름": b.get("name", ""),
                "내용": content,
                "글자 수": len(content),
                "NEIS 바이트": nbytes,
                "제한 초과": over,
            }
        )
    df = pd.DataFrame(rows) if rows else pd.DataFrame(columns=cols)

    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        neutralize_df(df).to_excel(writer, sheet_name="나이스 입력", index=False)
    return buf.getvalue()


# ──────────────────────────────────────────────
# 명렬표 왕복(roundtrip): 원본 명렬표에 수정본 열 덧붙이기
# ──────────────────────────────────────────────
ROUNDTRIP_COLS = ("수정본", "NEIS 바이트", "상태")


def _blank(v) -> bool:
    if v is None:
        return True
    try:
        if pd.isna(v):
            return True
    except (TypeError, ValueError):
        pass
    return not str(v).strip()


def _free_col(df, label: str) -> str:
    """원본에 같은 이름 열이 있으면 ' (생성)'을 붙여 겹치지 않게 한다."""
    col = label
    while col in df.columns:
        col += " (생성)"
    return col


def build_roster_roundtrip(
    df: pd.DataFrame,
    batch: list[dict],
    text_col: str,
    name_col: str | None = None,
) -> pd.DataFrame:
    """원본 명렬표 DataFrame 오른쪽에 수정본 / NEIS 바이트 / 상태 열을 덧붙인 사본을 돌려준다.

    - 원본 행 순서·빈 행·다른 열은 그대로 유지한다(교사가 원래 파일 그대로 다시 쓰도록).
    - 행↔batch 대응: name_col이 있으면 parse_roster_table과 같은 규칙(빈 이름/내용 제외,
      중복 이름 순번)으로 만든 이름을 batch의 name과 맞춘다. 없으면 원문(strip)이 batch의
      text와 같은 항목을 위에서부터 차례로 짝짓는다.
    - 상태: 수정됨 / 변경 없음 / 오류: … / 미처리 / 빈 행
    - NEIS 바이트는 수정본(없으면 원문) 기준. 빈 행은 빈 값.
    xlsx/csv로 내보낼 때는 safe_xlsx_bytes / safe_csv_bytes를 거친다(수식 주입 방지).
    """
    from core.parsing import unique_names

    batch = batch or []
    out = df.copy()
    n = len(out)
    revised_col: list = [""] * n
    bytes_col: list = [None] * n
    status_col: list = ["빈 행"] * n

    # 각 행이 명렬표 처리 대상인지 / 대응 batch 항목
    included: list[int] = []
    for pos in range(n):
        row = out.iloc[pos]
        if _blank(row[text_col]) or (name_col is not None and _blank(row[name_col])):
            continue
        included.append(pos)

    matched: dict[int, dict] = {}
    if name_col is not None:
        names = unique_names([str(out.iloc[p][name_col]).strip() for p in included])
        by_name = {}
        for b in batch:
            by_name.setdefault(b.get("name", ""), b)
        for pos, nm in zip(included, names):
            if nm in by_name:
                matched[pos] = by_name[nm]
    else:
        queue: dict[str, list[dict]] = {}
        for b in batch:
            queue.setdefault(str(b.get("text", "")).strip(), []).append(b)
        for pos in included:
            key = str(out.iloc[pos][text_col]).strip()
            if queue.get(key):
                matched[pos] = queue[key].pop(0)

    for pos in included:
        original = str(out.iloc[pos][text_col]).strip()
        b = matched.get(pos)
        if b is None:
            status_col[pos] = "미처리"
            bytes_col[pos] = neis_bytes(original)
            continue
        if b.get("error"):
            status_col[pos] = f"오류: {b.get('error')}"
            bytes_col[pos] = neis_bytes(original)
            continue
        revised = b.get("revised") or ""
        content = revised or original
        revised_col[pos] = revised
        bytes_col[pos] = neis_bytes(content)
        status_col[pos] = "수정됨" if revised and revised.strip() != original else "변경 없음"

    for label, values in zip(ROUNDTRIP_COLS, (revised_col, bytes_col, status_col)):
        out[_free_col(out, label)] = values
    return out
