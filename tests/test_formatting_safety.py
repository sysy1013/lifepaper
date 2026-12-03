# -*- coding: utf-8 -*-
"""formatting 안전장치: 전각 수식 접두 무력화, safe_xlsx_bytes, 명렬표 왕복."""

import io

import pandas as pd
import pytest

from core.formatting import (
    build_roster_roundtrip,
    neutralize_cell,
    neutralize_df,
    safe_csv_bytes,
    safe_xlsx_bytes,
)
from core.rules import neis_bytes

FW_EQ, FW_PLUS, FW_MINUS, FW_AT = chr(0xFF1D), chr(0xFF0B), chr(0xFF0D), chr(0xFF20)


@pytest.mark.parametrize("ch", ["=", "+", "-", "@", FW_EQ, FW_PLUS, FW_MINUS, FW_AT])
def test_neutralize_cell_formula_prefixes(ch):
    assert neutralize_cell(f"{ch}SUM(A1)") == f"'{ch}SUM(A1)"
    # 앞 공백(전각 공백 포함) 뒤에 와도 막는다
    assert neutralize_cell(chr(0x3000) + ch + "1").startswith("'")


@pytest.mark.parametrize("v", ["-", "+", FW_MINUS, FW_PLUS, "일반 텍스트", "", 3, -5, None])
def test_neutralize_cell_leaves_safe_values(v):
    assert neutralize_cell(v) == v or (v is None and neutralize_cell(v) is None)


def test_safe_csv_and_xlsx_neutralize():
    df = pd.DataFrame({"이름": [FW_EQ + "HYPERLINK(1)"], "=열": ["ok"]})
    csv = safe_csv_bytes(df).decode("utf-8-sig")
    assert "'" + FW_EQ in csv and "'=열" in csv
    back = pd.read_excel(io.BytesIO(safe_xlsx_bytes(df, "시트")))
    assert back.iloc[0]["이름"].startswith("'")
    assert list(back.columns)[1] == "'=열"


def test_neutralize_df_does_not_mutate_input():
    df = pd.DataFrame({"a": ["=1"]})
    neutralize_df(df)
    assert df.iloc[0]["a"] == "=1"


# ── 명렬표 왕복 ──
def _roster():
    return pd.DataFrame(
        {
            "번호": [1, 2, 3, 4, 5],
            "이름": ["김철수", "이영희", None, "김철수", "박민수"],
            "내용": ["원문A", "원문B", "원문C", "원문D", None],
        }
    )


def test_roundtrip_by_name_preserves_rows_and_order():
    df = _roster()
    batch = [
        {"name": "김철수 (2)", "text": "원문D", "revised": "수정D"},
        {"name": "김철수", "text": "원문A", "revised": "수정A"},
        {"name": "이영희", "text": "원문B", "error": "시간 초과"},
    ]
    out = build_roster_roundtrip(df, batch, "내용", name_col="이름")
    assert list(out["번호"]) == [1, 2, 3, 4, 5]  # 행·순서 유지
    assert list(out.columns)[:3] == ["번호", "이름", "내용"]  # 원본 열 그대로
    assert list(out["수정본"]) == ["수정A", "", "", "수정D", ""]
    assert out.loc[0, "상태"] == "수정됨"
    assert out.loc[1, "상태"].startswith("오류")
    assert out.loc[2, "상태"] == "빈 행"  # 이름 없음
    assert out.loc[4, "상태"] == "빈 행"  # 내용 없음
    assert out.loc[0, "NEIS 바이트"] == neis_bytes("수정A")
    assert pd.isna(out.loc[2, "NEIS 바이트"])  # 빈 행은 빈 값
    # 원본 DataFrame은 바뀌지 않는다
    assert "수정본" not in df.columns


def test_roundtrip_by_text_when_no_name_col():
    df = pd.DataFrame({"내용": ["같은 글", "", "같은 글", "다른 글"]})
    batch = [
        {"name": "a", "text": "같은 글", "revised": "고친 1"},
        {"name": "b", "text": "같은 글", "revised": "고친 2"},
        {"name": "c", "text": "다른 글", "revised": "다른 글"},
    ]
    out = build_roster_roundtrip(df, batch, "내용")
    assert list(out["수정본"]) == ["고친 1", "", "고친 2", "다른 글"]
    assert list(out["상태"]) == ["수정됨", "빈 행", "수정됨", "변경 없음"]


def test_roundtrip_unprocessed_and_column_collision():
    df = pd.DataFrame({"이름": ["김"], "내용": ["원문"], "수정본": ["기존"]})
    out = build_roster_roundtrip(df, [], "내용", name_col="이름")
    assert out.loc[0, "수정본"] == "기존"  # 기존 열은 보존
    assert out.loc[0, "수정본 (생성)"] == ""
    assert out.loc[0, "상태"] == "미처리"
    assert out.loc[0, "NEIS 바이트"] == neis_bytes("원문")


def test_roundtrip_xlsx_export_is_neutralized():
    df = pd.DataFrame({"이름": ["김"], "내용": ["원문"]})
    out = build_roster_roundtrip(df, [{"name": "김", "text": "원문", "revised": "=1+1"}], "내용", "이름")
    back = pd.read_excel(io.BytesIO(safe_xlsx_bytes(out)))
    assert back.iloc[0]["수정본"] == "'=1+1"
