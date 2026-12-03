# -*- coding: utf-8 -*-
"""일괄 작업 도우미(appkit 추가분)·관찰 메모 열 파싱·초안 내보내기 단위 테스트 (API 불필요)."""
import io

import pandas as pd
import pytest

from core.appkit import (
    build_draft_neis_workbook,
    build_eval_roundtrip,
    draft_retry_indices,
    drafts_to_review_inputs,
    merge_mask_words,
    nav_step,
    review_retry_indices,
    visible_detail_names,
)
from core.parsing import (
    eval_row_source,
    guess_notes_column,
    parse_eval_table,
    parse_eval_table_with_notes,
)


# ── 재시도 대상 ──
def test_review_retry_indices_only_ai_failed_with_text():
    batch = [
        {"name": "a", "text": "본문", "error": "", "ai_ok": True},
        {"name": "b", "text": "본문", "error": "", "ai_ok": False},
        {"name": "c", "text": "", "error": "빈 파일", "ai_ok": True},
        {"name": "d", "text": "  ", "error": "", "ai_ok": False},
        None,
    ]
    assert review_retry_indices(batch) == [1]


def test_draft_retry_indices_skips_read_errors():
    batch = [
        {"name": "a", "draft": "x", "error": ""},
        {"name": "b", "draft": "", "error": "429 rate"},
        {"name": "c", "draft": "", "error": "빈 파일"},
        None,
    ]
    inputs = [("a", "t", "", ""), ("b", "t", "", ""), ("c", "", "빈 파일", ""), ("d", "t", "", "")]
    assert draft_retry_indices(batch, inputs) == [1, 3]
    assert draft_retry_indices(batch, inputs[:2]) == [1]


def test_drafts_to_review_inputs_keeps_success_only():
    batch = [
        {"name": "a", "draft": "초안A", "error": "", "row_major": "의예과"},
        {"name": "b", "draft": "", "error": "실패"},
        {"name": "c", "draft": "  ", "error": ""},
    ]
    assert drafts_to_review_inputs(batch) == [("a", "초안A", "", "의예과")]


def test_nav_and_visible_names():
    names = ["a", "b", "c"]
    assert nav_step(names, "b", 1) == "c"
    assert nav_step(names, "c", 1) == "c"
    assert nav_step(names, "a", -1) == "a"
    assert nav_step(names, "zz", 1) == "a"
    assert nav_step([], "a", 1) is None
    many = [f"s{i}" for i in range(30)]
    assert visible_detail_names(many, "s1", 20) == many[:20]
    assert visible_detail_names(many, "s25", 20) == many[:20] + ["s25"]


def test_merge_mask_words_dedup_order():
    assert merge_mask_words(["홍길동", " 김철수 "], ["김철수", "", "이영희"]) == ["홍길동", "김철수", "이영희"]


# ── 관찰 메모 열 ──
def _eval_df():
    return pd.DataFrame(
        {
            "이름": ["김철수", "이영희", None, "박민수", "김철수"],
            "활동": ["데이터 분석", None, "행", None, "코딩"],
            "교사 관찰 메모": ["질문이 많음", "발표를 자청함", "메모", None, ""],
        }
    )


def test_parse_eval_table_with_notes_is_superset_of_old():
    df = _eval_df()
    old = parse_eval_table(df, "이름", ["활동"])
    new = parse_eval_table_with_notes(df, "이름", ["활동"])
    assert [e[:3] for e in new] == old and all(e[3] == "" for e in new)


def test_parse_eval_table_with_notes_reads_notes_and_excludes_from_content():
    df = _eval_df()
    out = parse_eval_table_with_notes(df, "이름", ["활동", "교사 관찰 메모"], None, "교사 관찰 메모")
    assert out == [
        ("김철수", "[활동] 데이터 분석", "", "질문이 많음"),
        ("이영희", "", "", "발표를 자청함"),  # 문항이 비어도 메모가 있으면 포함
        ("김철수 (2)", "[활동] 코딩", "", ""),
    ]
    assert guess_notes_column(df) == "교사 관찰 메모"
    assert eval_row_source(df.iloc[1], ["활동"], "교사 관찰 메모") == "발표를 자청함"


# ── 내보내기 ──
def test_draft_neis_workbook_no_formulas_or_tokens():
    openpyxl = pytest.importorskip("openpyxl")
    batch = [
        {"name": "김철수", "draft": "=HYPERLINK(\"x\")로 시작하는 초안" + "가" * 10, "error": ""},
        {"name": "실패", "draft": "", "error": "429"},
    ]
    for use_bytes in (True, False):
        data = build_draft_neis_workbook(batch, 5, use_bytes)
        wb = openpyxl.load_workbook(io.BytesIO(data))
        ws = wb["나이스 입력"]
        values = [c.value for row in ws.iter_rows() for c in row]
        assert all(getattr(c, "data_type", "") != "f" for row in ws.iter_rows() for c in row)
        assert any(isinstance(v, str) and v.startswith("'=") for v in values)
        assert "실패" not in values
        assert not any(isinstance(v, str) and "비공개" in v for v in values)
        assert "초과" in values


def test_eval_roundtrip_preserves_row_order_and_blank_rows():
    df = pd.DataFrame(
        {
            "이름": ["김철수", None, "이영희", "   ", "김철수"],
            "활동": ["A", "B", "C", None, "D"],
            "교사 관찰 메모": [None, None, None, None, None],
        }
    )
    batch = [
        {"name": "김철수", "draft": "초안1", "error": ""},
        {"name": "이영희", "draft": "", "error": "실패 사유"},
        {"name": "김철수 (2)", "draft": "초안2", "error": ""},
    ]
    out = build_eval_roundtrip(df, batch, "이름", ["활동"], "교사 관찰 메모")
    assert len(out) == len(df)
    assert list(out["활동"].fillna("")) == ["A", "B", "C", "", "D"]
    assert list(out["세특 초안"]) == ["초안1", "", "", "", "초안2"]
    status = list(out["상태"])
    assert status[0] == "초안 생성" and status[4] == "초안 생성"
    assert status[1] == "빈 행" and status[3] == "빈 행"
    assert status[2].startswith("오류")
    assert "__lp_src__" not in out.columns
