# -*- coding: utf-8 -*-
"""파일 파싱 견고성: 압축 폭탄 방어, HWPX/DOCX 줄바꿈·탭, 섹션 순서, TXT 인코딩,
과목 분리 확장, unique_names 충돌 (네트워크·API 없음)."""

import io
import zipfile
import zlib

import pytest

import core.parsing as parsing
from core.parsing import (
    ExtractedText,
    decode_text_bytes,
    extract_docx_text,
    extract_hwpx_text,
    read_uploaded_file,
    split_by_subject,
    unique_names,
)

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _zip(entries: dict[str, bytes | str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _raw_deflate(data: bytes) -> bytes:
    c = zlib.compressobj(9, zlib.DEFLATED, -15)
    return c.compress(data) + c.flush()


class _Upload:
    def __init__(self, name: str, data: bytes):
        self.name = name
        self._data = data

    def getvalue(self) -> bytes:
        return self._data


# ── 압축 폭탄: HWP(raw deflate) ──
def test_inflate_limited_ok_under_limit():
    raw = _raw_deflate(b"a" * 1000)
    assert parsing._inflate_limited(raw, 1000) == b"a" * 1000


def test_inflate_limited_raises_over_limit():
    raw = _raw_deflate(b"a" * 5000)  # 수십 바이트 → 5000바이트
    with pytest.raises(ValueError) as e:
        parsing._inflate_limited(raw, 1000)
    assert "너무 커서" in str(e.value)


class _FakeStream:
    def __init__(self, data):
        self._d = data

    def read(self):
        return self._d


class _FakeOle:
    """olefile.OleFileIO 대체: FileHeader(압축 플래그) + BodyText 섹션들."""

    sections: dict = {}

    def __init__(self, _fp):
        pass

    def openstream(self, entry):
        if entry == "FileHeader":
            hdr = bytearray(40)
            hdr[36] = 1  # compressed
            return _FakeStream(bytes(hdr))
        return _FakeStream(type(self).sections[entry[1]])

    def listdir(self):
        return [["BodyText", k] for k in type(self).sections]

    def exists(self, _name):
        return False

    def close(self):
        pass


def _para_record(text: str) -> bytes:
    body = text.encode("utf-16-le")
    header = 67 | (len(body) << 20)
    return header.to_bytes(4, "little") + body


def test_extract_hwp_text_bomb_raises(monkeypatch):
    sections = {"Section0": _raw_deflate(b"\x00" * 50_000)}
    fake = type("_O", (_FakeOle,), {"sections": sections})
    monkeypatch.setattr(parsing, "olefile", type("M", (), {"OleFileIO": fake}))
    monkeypatch.setattr(parsing, "MAX_DECOMPRESSED_BYTES", 10_000)
    with pytest.raises(ValueError):
        parsing.extract_hwp_text(b"fake")


def test_extract_hwp_text_budget_is_total_across_sections(monkeypatch):
    # 섹션 하나는 한도 이내여도 합계가 넘치면 거부한다.
    chunk = _raw_deflate(_para_record("가" * 1000))  # 약 2KB
    sections = {f"Section{i}": chunk for i in range(5)}
    fake = type("_O", (_FakeOle,), {"sections": sections})
    monkeypatch.setattr(parsing, "olefile", type("M", (), {"OleFileIO": fake}))
    monkeypatch.setattr(parsing, "MAX_DECOMPRESSED_BYTES", 5000)
    with pytest.raises(ValueError):
        parsing.extract_hwp_text(b"fake")


def test_extract_hwp_text_normal_sections_numeric_order(monkeypatch):
    sections = {
        "Section10": _raw_deflate(_para_record("열번째")),
        "Section2": _raw_deflate(_para_record("두번째")),
    }
    fake = type("_O", (_FakeOle,), {"sections": sections})
    monkeypatch.setattr(parsing, "olefile", type("M", (), {"OleFileIO": fake}))
    text = parsing.extract_hwp_text(b"fake")
    assert text.index("두번째") < text.index("열번째")


# ── 압축 폭탄: ZIP(hwpx/docx) ──
def test_hwpx_total_uncompressed_cap(monkeypatch):
    monkeypatch.setattr(parsing, "MAX_DECOMPRESSED_BYTES", 10_000)
    data = _zip({"Contents/section0.xml": "<hp:p>" + "가" * 10_000 + "</hp:p>"})
    with pytest.raises(ValueError) as e:
        extract_hwpx_text(data)
    assert "압축" in str(e.value)


def test_docx_total_uncompressed_cap(monkeypatch):
    monkeypatch.setattr(parsing, "MAX_DECOMPRESSED_BYTES", 10_000)
    data = _zip({"word/document.xml": "<a>" + " " * 20_000 + "</a>"})
    with pytest.raises(ValueError):
        extract_docx_text(data)


def test_zip_entry_count_cap(monkeypatch):
    monkeypatch.setattr(parsing, "MAX_ZIP_ENTRIES", 5)
    data = _zip({f"x{i}.xml": "<a/>" for i in range(6)})
    with pytest.raises(ValueError) as e:
        extract_hwpx_text(data)
    assert "항목" in str(e.value)


def test_zip_compression_ratio_cap(monkeypatch):
    monkeypatch.setattr(parsing, "_RATIO_CHECK_MIN_BYTES", 1000)
    monkeypatch.setattr(parsing, "MAX_COMPRESSION_RATIO", 10)
    data = _zip({"word/document.xml": "<a>" + "a" * 50_000 + "</a>"})
    with pytest.raises(ValueError):
        extract_docx_text(data)


def test_zip_lying_header_is_still_capped(monkeypatch):
    # 헤더 크기 검사를 통과하더라도 실제 읽기도 예산으로 제한된다.
    budget = [100]
    data = _zip({"a.xml": "x" * 1000})
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        with pytest.raises(ValueError):
            parsing._read_zip_entry(zf, "a.xml", budget)


def test_normal_docx_passes_default_caps():
    xml = (
        f'<w:document xmlns:w="{W_NS}"><w:body>'
        f"<w:p><w:r><w:t>정상 문서</w:t></w:r></w:p></w:body></w:document>"
    )
    assert extract_docx_text(_zip({"word/document.xml": xml})) == "정상 문서"


# ── PDF 페이지·글자 수 상한 ──
class _Page:
    def __init__(self, t):
        self.t = t

    def extract_text(self):
        return self.t


def _patch_pdf(monkeypatch, pages):
    import pypdf

    class _R:
        def __init__(self, _s):
            self.pages = pages

    monkeypatch.setattr(pypdf, "PdfReader", _R)


def test_pdf_page_cap(monkeypatch):
    calls = []

    class _P(_Page):
        def extract_text(self):
            calls.append(1)
            return self.t

    _patch_pdf(monkeypatch, [_P(f"페이지 {i} 본문이 충분히 길게 들어 있음.") for i in range(20)])
    monkeypatch.setattr(parsing, "MAX_PDF_PAGES", 3)
    text = parsing.extract_pdf_text(b"%PDF")
    assert len(calls) == 3
    assert "페이지 2" in text and "페이지 3" not in text


def test_pdf_text_length_cap(monkeypatch):
    _patch_pdf(monkeypatch, [_Page("가" * 100) for _ in range(10)])
    monkeypatch.setattr(parsing, "MAX_EXTRACT_CHARS", 250)
    text = parsing.extract_pdf_text(b"%PDF")
    assert len(text) <= 250


def test_safe_render_dpi_caps_giant_pages():
    # 14400pt(200인치) 정사각 페이지를 200dpi로 그리면 16억 픽셀 → dpi를 낮춘다.
    dpi = parsing._safe_render_dpi(14400, 14400, 200, 40_000_000)
    assert dpi < 200
    assert (200 * dpi) ** 2 <= 40_000_000
    # A4는 그대로
    assert parsing._safe_render_dpi(595, 842, 200, 40_000_000) == 200


# ── HWPX: 섹션 숫자 정렬, lineBreak/tab ──
def test_hwpx_sections_numeric_order():
    data = _zip(
        {
            "Contents/section10.xml": "<hp:p><hp:t>열</hp:t></hp:p>",
            "Contents/section2.xml": "<hp:p><hp:t>둘</hp:t></hp:p>",
            "Contents/section1.xml": "<hp:p><hp:t>하나</hp:t></hp:p>",
        }
    )
    text = extract_hwpx_text(data)
    assert text.index("하나") < text.index("둘") < text.index("열")


def test_hwpx_linebreak_and_tab():
    xml = (
        "<hp:p><hp:run><hp:t>첫줄<hp:lineBreak/>둘째줄</hp:t>"
        '<hp:t>가<hp:tab width="4000" leader="0"/>나</hp:t></hp:run></hp:p>'
        "<hp:p><hp:tbl><hp:t>표</hp:t></hp:tbl></hp:p>"
    )
    text = extract_hwpx_text(_zip({"Contents/section0.xml": xml}))
    assert "첫줄\n둘째줄" in text
    assert "가 나" in text
    assert "표" in text


# ── DOCX: br/cr/tab ──
def test_docx_br_cr_tab():
    xml = (
        f'<w:document xmlns:w="{W_NS}"><w:body>'
        "<w:p><w:pPr><w:tabs><w:tab w:val=\"left\" w:pos=\"720\"/></w:tabs></w:pPr>"
        "<w:r><w:t>가</w:t><w:tab/><w:t>나</w:t><w:br/><w:t>다</w:t><w:cr/><w:t>라</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>둘째 문단</w:t></w:r></w:p>"
        "</w:body></w:document>"
    )
    text = extract_docx_text(_zip({"word/document.xml": xml}))
    # 문단 속성의 탭 정의는 공백을 만들지 않는다.
    assert text == "가 나\n다\n라\n둘째 문단"


# ── TXT 인코딩 ──
@pytest.mark.parametrize(
    "data,enc",
    [
        ("안녕 하세요".encode("utf-8"), "utf-8"),
        (b"\xef\xbb\xbf" + "안녕 하세요".encode("utf-8"), "utf-8-sig"),
        ("안녕 하세요".encode("utf-16"), "utf-16"),
        ("안녕 하세요".encode("cp949"), "cp949"),
    ],
)
def test_decode_text_bytes_encodings(data, enc):
    text, got, lossy = decode_text_bytes(data)
    assert text == "안녕 하세요"
    assert got == enc
    assert lossy is False


def test_decode_text_bytes_utf16_without_bom():
    text, enc, _ = decode_text_bytes("hello world".encode("utf-16-le"))
    assert text == "hello world" and enc == "utf-16-le"


def test_decode_text_bytes_garbage_never_crashes():
    text, _, lossy = decode_text_bytes(b"ok \x80\xff\xfe\x81 end")
    assert lossy is True
    assert "ok" in text and "end" in text


def test_decode_text_bytes_empty():
    assert decode_text_bytes(b"")[0] == ""


def test_read_uploaded_file_txt_strips_bom_and_invisible_and_flags():
    zwsp = chr(0x200B)
    data = b"\xef\xbb\xbf" + f"가{zwsp}나".encode("utf-8")
    out = read_uploaded_file(_Upload("a.txt", data))
    assert out == "가나"
    assert isinstance(out, str) and isinstance(out, ExtractedText)
    assert out.encoding == "utf-8-sig" and out.lossy is False

    bad = read_uploaded_file(_Upload("b.txt", b"abc \xff\xfe\x80"))
    assert bad.lossy is True


def test_read_uploaded_file_strips_invisible_from_docx():
    zwsp = chr(0x200B)
    xml = f'<w:document xmlns:w="{W_NS}"><w:body><w:p><w:r><w:t>가{zwsp}나</w:t></w:r></w:p></w:body></w:document>'
    out = read_uploaded_file(_Upload("a.docx", _zip({"word/document.xml": xml})))
    assert out == "가나"


def test_extracted_text_pickles():
    import pickle

    t = ExtractedText("본문", encoding="cp949", lossy=True)
    back = pickle.loads(pickle.dumps(t))
    assert back == "본문" and back.encoding == "cp949" and back.lossy is True


# ── split_by_subject 확장 ──
def test_split_fullwidth_colon_and_parens():
    text = "국어：시를 낭송함.\n（1학기）수학: 함수를 탐구함."
    assert split_by_subject(text) == [("국어", "시를 낭송함."), ("수학", "함수를 탐구함.")]


def test_split_latin_roman_numerals_and_acronym():
    text = "수학I: 가나다.\n영어II: 라마바.\nAI 수학: 사아자.\n영어 II: 차카타."
    assert [s for s, _ in split_by_subject(text)] == ["수학I", "영어II", "AI 수학", "영어 II"]


def test_split_ignores_false_headings_in_body():
    text = (
        "국어: 시를 읽음.\n주제: 환경.\n목표: 이해.\n결론: 정리함.\n느낀점: 보람.\n"
        "수학: 함수를 탐구함."
    )
    segs = split_by_subject(text)
    assert [s for s, _ in segs] == ["국어", "수학"]
    assert "주제: 환경." in segs[0][1] and "느낀점: 보람." in segs[0][1]


def test_split_rejects_latin_only_or_lowercase_word_headers():
    text = "AI: 가나다.\nNote: 라마바."
    assert split_by_subject(text) == [("", text)]
    text2 = "학생은 Python: 가나다.\n학생은 Java: 라마바."
    assert split_by_subject(text2) == [("", text2)]


# ── unique_names ──
def test_unique_names_never_collides_with_existing_suffix():
    out = unique_names(["김철수", "김철수", "김철수 (2)"])
    assert len(set(out)) == 3
    assert out[0] == "김철수" and out[2] == "김철수 (2)"


def test_unique_names_many_collisions_all_unique():
    names = ["a", "a (2)", "a", "a", "a (3)", "a (2)"]
    out = unique_names(names)
    assert len(set(out)) == len(names)
