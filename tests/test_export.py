# -*- coding: utf-8 -*-
"""core.export: ZIP 파일명 안전화, 묶음 ZIP, NEIS 붙여넣기 정리."""

import io
import zipfile

import pytest

from core.export import (
    MAX_ZIP_NAME_CHARS,
    build_student_bundle,
    neis_paste_clean,
    neis_paste_report,
    safe_zip_name,
    safe_zip_names,
)
from core.rules import neis_bytes


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("../x", "_x"),
        ("..\\..\\evil.txt", "_.._evil.txt"),
        ("a/b", "a_b"),
        ("a:b*c?d\"e<f>g|h", "a_b_c_d_e_f_g_h"),
        ("CON", "_CON"),
        ("con.txt", "_con.txt"),
        ("COM1", "_COM1"),
        ("lpt9.TXT", "_lpt9.TXT"),
        ("CONSOLE", "CONSOLE"),
        ("김철수_수정본.txt", "김철수_수정본.txt"),
        ("  .hidden  ", "hidden"),
        ("이름.", "이름"),
    ],
)
def test_safe_zip_name_cases(raw, expected):
    assert safe_zip_name(raw) == expected


def test_safe_zip_name_control_chars():
    assert safe_zip_name("가" + chr(1) + "나" + chr(0x1F) + "다") == "가_나_다"
    assert safe_zip_name("a\x00b") == "a_b"
    assert safe_zip_name("줄\n바꿈") == "줄 바꿈"


def test_safe_zip_name_never_empty():
    for raw in ("", None, "...", "   ", ". . .", chr(0x200B)):
        out = safe_zip_name(raw)
        assert out and out.strip(". ")


def test_safe_zip_name_no_path_traversal():
    for raw in ("../../etc/passwd", "/abs/path", "C:\\Windows\\x", "..", "./a"):
        out = safe_zip_name(raw)
        assert "/" not in out and "\\" not in out
        assert not out.startswith(".")
        assert ".." + "/" not in out


def test_safe_zip_name_nfc():
    import unicodedata

    nfd = unicodedata.normalize("NFD", "김철수")
    assert safe_zip_name(nfd) == "김철수"


def test_safe_zip_name_length_cap_keeps_extension():
    out = safe_zip_name("가" * 200 + "_수정본.txt")
    assert len(out) <= MAX_ZIP_NAME_CHARS
    assert out.endswith(".txt")
    assert len(safe_zip_name("x" * 500)) == MAX_ZIP_NAME_CHARS


def test_safe_zip_names_dedupes_after_sanitize():
    out = safe_zip_names(["a/b.txt", "a:b.txt", "A_B.txt", "c.txt"])
    assert out[0] == "a_b.txt"
    assert len({n.lower() for n in out}) == 4
    assert out[1] == "a_b (2).txt"


def test_build_student_bundle_round_trip():
    data = build_student_bundle(
        [("../김철수_수정본.txt", "본문1"), ("김철수_수정본.txt", "본문2"), ("CON", b"raw")]
    )
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = zf.namelist()
        assert len(set(names)) == 3
        assert all("/" not in n and not n.startswith(".") for n in names)
        assert zf.read(names[0]).decode("utf-8") == "본문1"
        assert "_CON" in names


# ── NEIS 붙여넣기 정리 ──
def test_neis_paste_clean_normalizes_and_reports():
    zwsp, ideo = chr(0x200B), chr(0x3000)
    lq, rq = chr(0x201C), chr(0x201D)
    text = f"**탐구** 활동{ideo}중 {lq}질문{rq}을 던짐{zwsp}."
    clean, removed = neis_paste_clean(text)
    assert clean == '탐구 활동 중 "질문"을 던짐.'
    assert removed["U+200B ZERO WIDTH SPACE"] == 1
    assert removed["U+002A ASTERISK"] == 4
    assert "U+201C LEFT DOUBLE QUOTATION MARK" in removed
    assert "U+3000 IDEOGRAPHIC SPACE" in removed


def test_neis_paste_clean_plain_text_untouched():
    clean, removed = neis_paste_clean("평범한 문장임.")
    assert clean == "평범한 문장임."
    assert removed == {}


def test_neis_paste_report_bytes():
    lq, rq = chr(0x201C), chr(0x201D)
    text = f"{lq}가{rq}"
    rep = neis_paste_report(text)
    assert rep["clean"] == '"가"'
    assert rep["bytes_before"] == neis_bytes(text)
    assert rep["bytes_after"] == neis_bytes('"가"')
    assert rep["bytes_after"] <= rep["bytes_before"]
    assert rep["chars_before"] == 3 and rep["chars_after"] == 3


def test_neis_paste_clean_empty():
    assert neis_paste_clean("") == ("", {})
    assert neis_paste_clean(None) == ("", {})
