# -*- coding: utf-8 -*-
"""업로드 문서 XML 파싱의 XXE·billion laughs 방어(defusedxml + DTD 선검사)."""
import io
import os
import zipfile

import pytest

from core import parsing

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NS = b'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
XXE = (
    b'<?xml version="1.0"?><!DOCTYPE d [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
    b"<w:document " + NS + b"><w:body><w:p><w:r><w:t>&xxe;</w:t></w:r></w:p></w:body></w:document>"
)
LAUGHS = (
    b'<?xml version="1.0"?><!DOCTYPE l [<!ENTITY a "aaaaaaaaaa">'
    b'<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;"><!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;&b;&b;">]>'
    b"<w:document " + NS + b"><w:body><w:p><w:r><w:t>&c;</w:t></w:r></w:p></w:body></w:document>"
)


def _zip(entries: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def test_defusedxml_pinned_and_used():
    req = open(os.path.join(ROOT, "requirements.txt"), encoding="utf-8").read()
    assert "defusedxml==" in req
    assert parsing._SAFE_ET is not None
    import openpyxl.xml

    assert openpyxl.xml.DEFUSEDXML  # openpyxl이 xlsx를 읽을 때 defusedxml을 쓴다


@pytest.mark.parametrize("xml", [XXE, LAUGHS])
def test_docx_xxe_and_laughs_rejected(xml):
    with pytest.raises(ValueError, match="DTD"):
        parsing.extract_docx_text(_zip({"word/document.xml": xml}))


@pytest.mark.parametrize("xml", [XXE, LAUGHS])
def test_safe_parser_rejects_even_without_precheck(monkeypatch, xml):
    # 선검사(정규식)를 우회한 입력이 와도 파서 단계(defusedxml)에서 막힌다.
    monkeypatch.setattr(parsing, "_reject_xml_dtd", lambda _x: None)
    with pytest.raises(ValueError, match="DTD"):
        parsing._safe_xml_fromstring(xml)


def test_docx_normal_parses():
    xml = (
        b'<?xml version="1.0" encoding="UTF-8"?><w:document ' + NS + b"><w:body>"
        b"<w:p><w:r><w:t>\xea\xb0\x80</w:t><w:tab/><w:t>B</w:t></w:r></w:p></w:body></w:document>"
    )
    assert parsing.extract_docx_text(_zip({"word/document.xml": xml})) == "가 B"


@pytest.mark.parametrize("xml", [XXE, LAUGHS])
def test_xlsx_with_dtd_rejected(xml):
    data = _zip({"[Content_Types].xml": b"<Types/>", "xl/worksheets/sheet1.xml": xml})
    with pytest.raises(ValueError, match="DTD"):
        parsing.check_xlsx_bytes(data)


def test_xlsx_utf16_dtd_rejected():
    data = _zip({"xl/workbook.xml": XXE.decode().encode("utf-16")})
    with pytest.raises(ValueError, match="DTD"):
        parsing.check_xlsx_bytes(data)


def test_real_xlsx_still_passes():
    pd = pytest.importorskip("pandas")
    buf = io.BytesIO()
    pd.DataFrame({"이름": ["가"], "점수": [1]}).to_excel(buf, index=False)
    parsing.check_xlsx_bytes(buf.getvalue())


def test_hwpx_entities_not_expanded():
    # HWPX는 XML 파서를 쓰지 않고 태그만 지운다 — 엔티티 선언이 있어도 펼쳐지지 않는다.
    sec = (
        b'<?xml version="1.0"?><!DOCTYPE s [<!ENTITY x "EXPANDED">]>'
        b"<hs:sec><hp:p><hp:run><hp:t>&x;\xeb\xb3\xb8\xeb\xac\xb8</hp:t></hp:run></hp:p></hs:sec>"
    )
    out = parsing.extract_hwpx_text(_zip({"Contents/section0.xml": sec}))
    assert "EXPANDED" not in out
    assert "본문" in out
