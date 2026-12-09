# -*- coding: utf-8 -*-
"""파일 텍스트 추출 (.txt / .hwp / .hwpx / .docx) 및 파일명·명렬표 유틸리티."""

import html
import io
import re
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections import Counter

# 업로드 문서 XML은 defusedxml로 푼다(DTD·엔티티 선언 금지 — XXE·billion laughs 방어).
# requirements.txt에 고정돼 있고, openpyxl도 설치돼 있으면 xlsx를 읽을 때 자동으로 쓴다.
# 없을 때(구 환경)는 표준 파서 + 아래 DTD 선검사(_reject_xml_dtd)로 같은 입력을 막는다.
try:
    import defusedxml.ElementTree as _SAFE_ET
    from defusedxml import DefusedXmlException as _DefusedError
except ImportError:  # pragma: no cover — requirements에 고정돼 있어 보통은 없음
    _SAFE_ET = None
    _DefusedError = ValueError

from core.lazy import lazy_module

# pandas·olefile은 표/HWP를 실제로 다룰 때 처음 불러온다(첫 화면 import 지연 방지).
pd = lazy_module("pandas")
olefile = lazy_module("olefile")


# ──────────────────────────────────────────────
# 파일 텍스트 추출 (.txt / .hwp / .hwpx)
# ──────────────────────────────────────────────
def _parse_hwp_body_text(data: bytes) -> str:
    """HWP 5.0 BodyText 섹션 레코드에서 본문 텍스트(HWPTAG_PARA_TEXT=67)를 추출한다."""
    out = []
    pos = 0
    n = len(data)
    while pos + 4 <= n:
        header = int.from_bytes(data[pos : pos + 4], "little")
        tag = header & 0x3FF
        size = (header >> 20) & 0xFFF
        pos += 4
        if size == 0xFFF:  # 확장 크기
            size = int.from_bytes(data[pos : pos + 4], "little")
            pos += 4
        if tag == 67:  # HWPTAG_PARA_TEXT
            chunk = data[pos : pos + size]
            i = 0
            while i + 2 <= len(chunk):
                code = int.from_bytes(chunk[i : i + 2], "little")
                if code in (10, 13):
                    out.append("\n")
                    i += 2
                elif code < 32:
                    # 문자 컨트롤(0, 24~31)은 2바이트, 인라인/확장 컨트롤은 16바이트
                    i += 2 if code in (0, 24, 25, 26, 27, 28, 29, 30, 31) else 16
                else:
                    out.append(chr(code))
                    i += 2
            out.append("\n")
        pos += size
    return "".join(out)


# ──────────────────────────────────────────────
# 압축 폭탄(decompression bomb) 방어 한도
# ──────────────────────────────────────────────
# 생기부 원문 파일은 보통 수백 KB 이하다. 아래 한도는 정상 문서를 넉넉히 통과시키되,
# 100KB → 100MB+ 로 부풀어 서버 메모리를 고갈시키는 파일을 막는다.
# (테스트는 이 상수들을 monkeypatch로 낮춰 작은 파일로 검증한다.)
MAX_DECOMPRESSED_BYTES = 20 * 1024 * 1024  # HWP 섹션 합계 / ZIP 엔트리 합계
MAX_ZIP_ENTRIES = 2000
MAX_COMPRESSION_RATIO = 200  # 전체 해제 크기 / 압축 크기
_RATIO_CHECK_MIN_BYTES = 1 * 1024 * 1024  # 이보다 작으면 압축률은 보지 않는다
MAX_PDF_PAGES = 50
MAX_EXTRACT_CHARS = 1_000_000  # 추출 텍스트 누적 상한(초과분은 잘라낸다)

_TOO_BIG_MSG = (
    "파일 압축을 풀면 크기가 너무 커서 읽을 수 없습니다(압축 폭탄 의심). "
    "내용만 복사해 붙여 넣거나 파일을 나눠서 올려 주세요."
)


def _inflate_limited(raw: bytes, limit: int) -> bytes:
    """raw deflate(-15) 스트림을 최대 limit 바이트까지만 푼다. 넘치면 ValueError."""
    d = zlib.decompressobj(-15)
    out = d.decompress(raw, max(1, limit))
    if d.unconsumed_tail:
        raise ValueError(_TOO_BIG_MSG)
    return out


def _check_zip(zf: zipfile.ZipFile) -> None:
    """ZIP 기반 문서(hwpx/docx)의 엔트리 수·해제 합계·압축률을 검사한다."""
    infos = zf.infolist()
    if len(infos) > MAX_ZIP_ENTRIES:
        raise ValueError(
            f"파일 안의 항목이 너무 많습니다({len(infos):,}개). 손상되었거나 비정상적인 파일입니다."
        )
    total = sum(max(0, i.file_size) for i in infos)
    if total > MAX_DECOMPRESSED_BYTES:
        raise ValueError(_TOO_BIG_MSG)
    compressed = sum(max(0, i.compress_size) for i in infos)
    if total >= _RATIO_CHECK_MIN_BYTES and total > MAX_COMPRESSION_RATIO * max(1, compressed):
        raise ValueError(_TOO_BIG_MSG)


MAX_TABLE_COLS = 200  # 명렬표·엑셀 자기평가서 열 수 상한(정상 표는 수십 열 이하)

_TOO_MANY_COLS_MSG = (
    "표의 열이 너무 많아 읽을 수 없습니다(최대 {max:,}열). 필요한 열만 남겨 다시 올려 주세요."
)
_NOT_XLSX_MSG = "엑셀(xlsx) 파일 형식이 아니거나 손상되었습니다. 다시 저장해 올려 주세요."


def check_xlsx_bytes(data: bytes) -> None:
    """xlsx(ZIP) 압축 폭탄 사전 검사: pandas/openpyxl로 열기 전에 엔트리 수·해제 합계·압축률을 본다.

    openpyxl은 엔트리를 헤더에 적힌 크기까지만 풀므로(넘치면 CRC 오류) 헤더 검사로 충분하다.
    문제가 있으면 사용자에게 보여도 되는 문구로 ValueError.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            _check_zip(zf)
            # XML 부품에 DTD·엔티티 선언이 있으면 거부(XXE·billion laughs) — openpyxl 파서 설정과 무관하게.
            budget = [MAX_DECOMPRESSED_BYTES]
            for name in zf.namelist():
                if name.lower().endswith((".xml", ".rels", ".vml")):
                    _reject_xml_dtd(_read_zip_entry(zf, name, budget))
    except (zipfile.BadZipFile, zlib.error, EOFError):
        raise ValueError(_NOT_XLSX_MSG) from None


def check_table_columns(df, max_cols: int | None = None) -> None:
    """읽은 표의 열 수가 상한(MAX_TABLE_COLS)을 넘으면 ValueError."""
    limit = MAX_TABLE_COLS if max_cols is None else int(max_cols)
    if int(getattr(df, "shape", (0, 0))[1]) > limit:
        raise ValueError(_TOO_MANY_COLS_MSG.format(max=limit))


_XML_DTD_MSG = "문서 내부 구조가 비정상입니다(DTD 선언). 다른 형식으로 저장해 올려 주세요."
_XML_DTD_RE = re.compile(rb"<!\s*(?:DOCTYPE|ENTITY)", re.IGNORECASE)


def _reject_xml_dtd(xml: bytes) -> None:
    """DTD·엔티티 선언이 든 XML은 거부(billion laughs·외부 엔티티 방어; 새 의존성 없이).

    정상 DOCX 본문(word/document.xml)에는 DOCTYPE이 없다. UTF-16 문서도 잡도록 NUL을 뺀 뒤 본다.
    """
    if _XML_DTD_RE.search(xml) or _XML_DTD_RE.search(xml.replace(b"\x00", b"")):
        raise ValueError(_XML_DTD_MSG)



def _safe_xml_fromstring(xml: bytes):
    """DTD·엔티티를 허용하지 않는 XML 파싱(defusedxml, 없으면 표준 파서 — 선검사 통과분만)."""
    _reject_xml_dtd(xml)
    if _SAFE_ET is None:  # pragma: no cover
        return ET.fromstring(xml)
    try:
        return _SAFE_ET.fromstring(xml, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except _DefusedError:
        raise ValueError(_XML_DTD_MSG) from None


def _read_zip_entry(zf: zipfile.ZipFile, name: str, budget: list[int]) -> bytes:
    """엔트리를 남은 예산(budget[0]) 이하로만 읽는다. 헤더 크기를 속인 파일도 막는다."""
    with zf.open(name) as f:
        data = f.read(budget[0] + 1)
    if len(data) > budget[0]:
        raise ValueError(_TOO_BIG_MSG)
    budget[0] -= len(data)
    return data


def extract_hwp_text(file_bytes: bytes) -> str:
    """HWP(한글 5.0) 파일에서 본문 텍스트를 추출한다. 실패 시 미리보기(PrvText)로 대체.

    압축 섹션은 합계 MAX_DECOMPRESSED_BYTES까지만 풀고, 넘치면 ValueError.
    """
    ole = olefile.OleFileIO(io.BytesIO(file_bytes))
    try:
        file_header = ole.openstream("FileHeader").read()
        compressed = bool(file_header[36] & 1)

        sections = sorted(
            (e for e in ole.listdir() if e[0] == "BodyText"),
            key=lambda e: int(re.sub(r"\D", "", e[1]) or 0),
        )
        texts = []
        budget = MAX_DECOMPRESSED_BYTES
        for entry in sections:
            raw = ole.openstream(entry).read()
            if compressed:
                raw = _inflate_limited(raw, budget)
            elif len(raw) > budget:
                raise ValueError(_TOO_BIG_MSG)
            budget -= len(raw)
            texts.append(_parse_hwp_body_text(raw))

        body = "\n".join(t for t in texts if t.strip())
        if body.strip():
            return body

        if ole.exists("PrvText"):
            return ole.openstream("PrvText").read().decode("utf-16-le", errors="ignore")
        return ""
    finally:
        ole.close()


_HWPX_SECTION_RE = re.compile(r"Contents/section(\d+)\.xml$")
_HWPX_LINEBREAK_RE = re.compile(r"<(?:\w+:)?lineBreak\b[^>]*>")
_HWPX_TAB_RE = re.compile(r"<(?:\w+:)?tab\b[^>]*>")
_HWPX_PARA_END_RE = re.compile(r"</(?:\w+:)?p>")


def extract_hwpx_text(file_bytes: bytes) -> str:
    """HWPX(OWPML) 파일에서 본문 텍스트를 추출한다.

    섹션은 번호(정수) 순서로 읽는다(section10이 section2 뒤). 문단 끝은 줄바꿈,
    lineBreak는 줄바꿈, tab은 공백으로 바꾼 뒤 태그를 지운다.
    """
    with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
        _check_zip(zf)
        sections = []
        for n in zf.namelist():
            m = _HWPX_SECTION_RE.match(n)
            if m:
                sections.append((int(m.group(1)), n))
        sections.sort()
        budget = [MAX_DECOMPRESSED_BYTES]
        texts = []
        for _, name in sections:
            xml = _read_zip_entry(zf, name, budget).decode("utf-8", errors="ignore")
            xml = _HWPX_LINEBREAK_RE.sub("\n", xml)
            xml = _HWPX_TAB_RE.sub(" ", xml)
            xml = _HWPX_PARA_END_RE.sub("\n", xml)
            texts.append(re.sub(r"<[^>]+>", "", xml))
        return html.unescape("\n".join(texts))


def extract_docx_text(data: bytes) -> str:
    """DOCX(Word) 파일의 word/document.xml에서 본문 텍스트를 추출한다.

    w:p 문단 내 런(w:r)의 w:t를 이어 붙이고(w:br/w:cr → 줄바꿈, w:tab → 공백),
    문단은 줄바꿈으로 구분한다. 문단 속성(w:pPr/w:tabs)의 탭 정의는 무시한다.
    """
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        _check_zip(zf)
        xml = _read_zip_entry(zf, "word/document.xml", [MAX_DECOMPRESSED_BYTES])
    root = _safe_xml_fromstring(xml)
    t_tag, br_tag, cr_tag, tab_tag = (f"{ns}t", f"{ns}br", f"{ns}cr", f"{ns}tab")
    paragraphs = []
    for para in root.iter(f"{ns}p"):
        parts: list[str] = []
        for run in para.iter(f"{ns}r"):
            for child in run:
                if child.tag == t_tag:
                    parts.append(child.text or "")
                elif child.tag in (br_tag, cr_tag):
                    parts.append("\n")
                elif child.tag == tab_tag:
                    parts.append(" ")
        paragraphs.append("".join(parts))
    return "\n".join(paragraphs).rstrip()


# ──────────────────────────────────────────────
# 스캔(이미지) PDF 로컬 OCR
# ──────────────────────────────────────────────
# 텍스트 레이어가 이 길이 미만이면 스캔 PDF로 보고 OCR로 넘어간다.
_PDF_TEXT_MIN_CHARS = 30

# 문서 한 덩어리를 통째로 읽게 하는 설정(--psm 6).
# 기본 자동 분할은 한글 보고서에서 줄을 통째로 놓치는 경우가 많아 실측 후 고정했다.
OCR_CONFIG = "--psm 6"


def ocr_available() -> bool:
    """tesseract 실행 파일과 pytesseract가 모두 준비되어 있는지 확인한다."""
    import os
    import shutil

    try:
        import pytesseract
    except Exception:
        return False

    cmd = getattr(getattr(pytesseract, "pytesseract", None), "tesseract_cmd", None)
    if cmd and os.path.isfile(cmd):
        return True
    return shutil.which("tesseract") is not None


def _ocr_max_pixels() -> int:
    from core.ocr import MAX_IMAGE_PIXELS

    return MAX_IMAGE_PIXELS


def _safe_render_dpi(width_pt: float, height_pt: float, dpi: int, max_pixels: int) -> int:
    """페이지(포인트 단위)를 dpi로 렌더링한 픽셀 수가 max_pixels를 넘지 않도록 dpi를 낮춘다.

    거대한 페이지 크기를 선언한 PDF가 수 GB 픽스맵을 만드는 것을 막는다. 최소 1dpi.
    """
    w_in = max(float(width_pt), 1.0) / 72.0
    h_in = max(float(height_pt), 1.0) / 72.0
    if w_in * h_in * dpi * dpi <= max_pixels:
        return dpi
    return max(1, int((max_pixels / (w_in * h_in)) ** 0.5))


def ocr_pdf_text(data: bytes, max_pages: int = 10, dpi: int = 200) -> str:
    """스캔(이미지) PDF를 페이지별로 렌더링해 로컬 OCR로 글자를 읽는다.

    이미지는 외부로 전송하지 않는다. 한국어+영어 인식을 시도한다.
    """
    if not ocr_available():
        raise RuntimeError(
            "이 서버에서는 스캔 문서 글자 인식(OCR)을 사용할 수 없습니다."
        )

    import fitz  # PyMuPDF
    import pytesseract
    from PIL import Image

    texts: list[str] = []
    max_pixels = _ocr_max_pixels()
    with fitz.open(stream=data, filetype="pdf") as doc:
        for page_no in range(min(max_pages, MAX_PDF_PAGES, doc.page_count)):
            page = doc[page_no]
            page_dpi = _safe_render_dpi(page.rect.width, page.rect.height, dpi, max_pixels)
            pix = page.get_pixmap(dpi=page_dpi)
            with Image.open(io.BytesIO(pix.tobytes("png")), formats=("PNG",)) as img:
                try:
                    page_text = pytesseract.image_to_string(
                        img, lang="kor+eng", config=OCR_CONFIG
                    )
                except Exception as e:
                    # 한국어 학습 데이터(kor.traineddata)가 없으면 영어만으로 재시도
                    if "kor" not in str(e):
                        raise
                    page_text = pytesseract.image_to_string(
                        img, lang="eng", config=OCR_CONFIG
                    )
            texts.append(page_text)
    return "\n".join(texts).strip()


def extract_pdf_text(data: bytes) -> str:
    """PDF 파일에서 페이지별 텍스트를 추출해 줄바꿈으로 이어 붙인다.

    텍스트 레이어가 거의 없는 스캔 이미지 PDF는 로컬 OCR로 자동 대체한다.
    (이미지는 외부로 전송하지 않는다.) OCR도 불가능하면 ValueError를 낸다.
    """
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    # 앞쪽 MAX_PDF_PAGES쪽만, 누적 MAX_EXTRACT_CHARS자까지만 읽는다(초과분은 버림).
    chunks: list[str] = []
    total = 0
    for i, page in enumerate(reader.pages):
        if i >= MAX_PDF_PAGES or total >= MAX_EXTRACT_CHARS:
            break
        chunk = page.extract_text() or ""
        chunks.append(chunk)
        total += len(chunk) + 1
    text = "\n".join(chunks)[:MAX_EXTRACT_CHARS].strip()
    if len(text) >= _PDF_TEXT_MIN_CHARS:
        return text

    if ocr_available():
        try:
            ocr_text = ocr_pdf_text(data)
        except Exception:
            ocr_text = ""
        if ocr_text.strip():
            return ocr_text.strip()

    if text:
        return text

    raise ValueError(
        "PDF에서 텍스트를 찾지 못했습니다. 스캔한 이미지 PDF로 보입니다. "
        "글자를 선택할 수 있는 PDF나 한글(.hwp/.hwpx)·워드(.docx) 파일을 올려 주세요."
    )


class ExtractedText(str):
    """추출 결과 문자열 + 부가 정보. str을 그대로 상속하므로 기존 호출부는 바뀌지 않는다.

    - encoding: 텍스트 파일을 읽은 인코딩(그 외 형식은 "")
    - lossy: 디코딩 중 깨진 바이트를 U+FFFD로 대체했으면 True (교사 안내용 경고 플래그)
    """

    encoding: str = ""
    lossy: bool = False

    def __new__(cls, value: str, encoding: str = "", lossy: bool = False):
        obj = super().__new__(cls, value)
        obj.encoding = encoding
        obj.lossy = lossy
        return obj


_REPLACEMENT = chr(0xFFFD)


def decode_text_bytes(data: bytes) -> tuple[str, str, bool]:
    """텍스트 파일 바이트를 (문자열, 인코딩, 손실 여부)로 디코딩한다. 절대 예외를 내지 않는다.

    순서: BOM(utf-8-sig / utf-16) → utf-8 → cp949 → 둘 중 깨진 글자가 적은 쪽을 replace로.
    """
    data = bytes(data or b"")
    if data.startswith(b"\xef\xbb\xbf"):
        s = data[3:].decode("utf-8", errors="replace")
        return s, "utf-8-sig", _REPLACEMENT in s
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        s = data.decode("utf-16", errors="replace")
        return s, "utf-16", _REPLACEMENT in s
    # BOM 없는 UTF-16(영문이 섞이면 NUL 바이트가 많다). 보통 텍스트에는 NUL이 없다.
    if len(data) >= 4 and len(data) % 2 == 0 and data.count(b"\x00") * 4 >= len(data):
        le = data[1::2].count(b"\x00") >= data[0::2].count(b"\x00")
        enc = "utf-16-le" if le else "utf-16-be"
        s = data.decode(enc, errors="replace")
        return s, enc, _REPLACEMENT in s
    for enc in ("utf-8", "cp949"):
        try:
            return data.decode(enc), enc, False
        except UnicodeDecodeError:
            pass
    u = data.decode("utf-8", errors="replace")
    c = data.decode("cp949", errors="replace")
    if c.count(_REPLACEMENT) < u.count(_REPLACEMENT):
        return c, "cp949", True
    return u, "utf-8", True


def _clean_extracted(text: str) -> str:
    """BOM·제로폭 문자·제어 문자 등 보이지 않는 문자를 지운다(보이는 글자는 그대로).

    조합형(NFD) 한글은 완성형(NFC)으로, CRLF/CR 줄바꿈은 LF로 맞춘다(글자 수 과대·검출 누락 방지).
    """
    from core.textclean import normalize_input, strip_invisible

    return strip_invisible(normalize_input(text or ""))


def read_uploaded_file(uploaded_file) -> str:
    """업로드 파일의 확장자에 따라 텍스트를 추출한다.

    반환값은 str 하위 클래스 ExtractedText(.encoding/.lossy 속성)다. 보이지 않는 문자는 제거한다.
    텍스트 파일은 어떤 인코딩이어도 예외 없이 읽고, 깨진 바이트가 있으면 lossy=True.
    """
    name = uploaded_file.name.lower()
    # read()는 재실행 시 포인터가 끝에 있어 빈 값이 될 수 있으므로 getvalue() 사용
    data = uploaded_file.getvalue()
    if name.endswith(".hwp"):
        return ExtractedText(_clean_extracted(extract_hwp_text(data)))
    if name.endswith(".hwpx"):
        return ExtractedText(_clean_extracted(extract_hwpx_text(data)))
    if name.endswith(".docx"):
        return ExtractedText(_clean_extracted(extract_docx_text(data)))
    if name.endswith(".pdf"):
        return ExtractedText(_clean_extracted(extract_pdf_text(data)))
    text, enc, lossy = decode_text_bytes(data)
    return ExtractedText(_clean_extracted(text), encoding=enc, lossy=lossy)


# ──────────────────────────────────────────────
# '과목명: 내용' 형식 텍스트의 과목별 분리
# ──────────────────────────────────────────────
# 과목명은 한글·로마숫자(Ⅰ~Ⅻ)·가운뎃점으로 이루어지며, '사회와 문화'처럼
# 공백이 들어간 과목명도 있으므로 공백으로 이어진 낱말 묶음까지 허용한다.
# 학생부 캡처 전사본은 '(1학기)과목명: 내용'처럼 학기 접두가 붙을 수 있다 → 접두는 허용하되
# 반환 과목명에서는 제외한다(학기는 따로 보관하지 않음).
# 전각 괄호·콜론('（1학기）국어：')도 허용한다. 낱말 끝의 라틴 로마숫자·숫자('수학I', '영어II')와
# 대문자 약어 낱말('AI 수학')도 허용하되, 과목명에는 한글이 반드시 하나 이상 있어야 한다.
_SUBJ_TOKEN = r"(?:[가-힣Ⅰ-Ⅻ·]{1,12}(?:[IVX]{1,4}|[0-9]{1,2})?|[A-Z]{1,4})"
_SUBJECT_HEADER_RE = re.compile(
    r"^(?:[(（][1-4]학기[)）][ \t]*)?"
    rf"({_SUBJ_TOKEN}(?: {_SUBJ_TOKEN}){{0,3}})[:：]\s*(?=\S)",
    re.MULTILINE,
)
_SUBJECT_NAME_MIN = 2
_SUBJECT_NAME_MAX = 15
_HANGUL_RE = re.compile(r"[가-힣]")
# 본문 속 소제목('주제: …', '느낀점: …')은 과목 헤더가 아니다 → 앞 과목 본문에 남긴다.
_NON_SUBJECT_LABELS = frozenset(
    {
        "주제", "목표", "결론", "느낀점", "느낀 점", "배운점", "배운 점", "소감",
        "동기", "방법", "과정", "결과", "참고", "출처", "예시", "비고", "질문", "답변",
        "탐구 주제", "탐구 동기", "탐구 과정", "탐구 결과", "활동 내용", "후속 활동",
    }
)


# 과목명으로 인정할 낱말 조각(교육과정 과목·영역명). 이 중 하나를 포함하거나 '(n학기)' 접두가
# 붙어야 과목 헤더로 본다 → '탐구 질문:'·'핵심 개념:' 같은 본문 소제목을 과목으로 오인하지 않는다.
_SUBJECT_STEMS = (
    "국어", "문학", "독서", "화법", "작문", "언어", "매체", "고전",
    "수학", "확률", "통계", "미적분", "기하", "대수", "경제 수학", "인공지능",
    "영어", "일본어", "중국어", "독일어", "프랑스어", "스페인어", "러시아어", "아랍어",
    "베트남어", "한문", "외국어",
    "사회", "역사", "한국사", "세계사", "동아시아", "지리", "윤리", "정치", "법과", "경제",
    "문화", "철학", "논리", "심리", "교육학", "종교", "보건", "환경", "생태", "진로",
    "과학", "물리", "화학", "생명", "지구", "천문", "융합", "탐구",
    "정보", "프로그래밍", "데이터", "소프트웨어", "기술", "가정", "공학", "로봇", "창의",
    "음악", "미술", "체육", "스포츠", "운동", "연극", "영화", "디자인", "예술", "감상",
    "자율", "동아리", "봉사", "행동특성", "창체", "교양", "실용", "여행", "직업", "경영",
)
# 과목명이 이 낱말로 끝나면 본문 소제목으로 본다('과학 탐구 질문', '핵심 개념').
_LABEL_TAILS = frozenset(
    {
        "질문", "개념", "내용", "주제", "동기", "결과", "과정", "계획", "소감", "정리", "요약",
        "의견", "생각", "평가", "방법", "목표", "결론", "느낀점", "배운점", "점", "참고", "출처",
        "예시", "비고", "답변", "키워드", "자료", "가설", "근거", "한계", "시사점", "메모", "핵심",
    }
)


def _is_subject_header(m) -> bool:
    name = m.group(1).strip()
    if not (
        _SUBJECT_NAME_MIN <= len(name) <= _SUBJECT_NAME_MAX
        and _HANGUL_RE.search(name) is not None
        and name not in _NON_SUBJECT_LABELS
    ):
        return False
    if name.split()[-1] in _LABEL_TAILS:
        return False
    has_semester = m.group(0).lstrip()[:1] in "(（"
    return has_semester or any(stem in name for stem in _SUBJECT_STEMS)


def subject_headers(text: str) -> list[str]:
    """split_by_subject와 같은 규칙으로 인정한 과목 헤더 이름 목록(나온 순서).

    '탐구 주제:' 같은 본문 소제목은 빠진다. 헤더가 1개뿐이어도 그대로 돌려준다(요약 표시용).
    """
    return [
        m.group(1).strip()
        for m in _SUBJECT_HEADER_RE.finditer(text or "")
        if _is_subject_header(m)
    ]


def split_by_subject(text: str) -> list[tuple[str, str]]:
    """'과목명: 내용' 형식으로 여러 과목이 붙어 있는 텍스트를 과목별로 분리한다.

    과목 헤더가 2개 미만이면 분리하지 않고 [("", text)]를 반환해
    기존 단일 텍스트 처리와 동일하게 동작한다. 첫 과목 헤더 앞에 본문이 있으면
    과목명 ""인 세그먼트로 맨 앞에 넣는다(검사에서 빠지지 않게).
    """
    matches = [m for m in _SUBJECT_HEADER_RE.finditer(text or "") if _is_subject_header(m)]
    if len(matches) < 2:
        return [("", text)]

    segments: list[tuple[str, str]] = []
    preamble = text[: matches[0].start()].strip()
    if preamble:
        segments.append(("", preamble))
    for i, m in enumerate(matches):
        subject = m.group(1).strip()
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        content = text[start:end].strip()
        if content:
            segments.append((subject, content))
    return segments


def file_stem(name: str) -> str:
    return re.sub(r"\.(hwp|hwpx|txt|docx|pdf)$", "", name, flags=re.IGNORECASE)


def unique_names(names: list[str]) -> list[str]:
    """중복된 파일명(stem)에 순번을 붙여 위젯 key·ZIP 내 파일명 충돌을 방지한다.

    붙인 순번이 원래 있던 이름('김철수 (2)')과 겹치지 않도록 건너뛰므로 결과는 항상 모두 다르다.
    각 이름의 첫 등장은 원래 이름을 그대로 쓴다.
    """
    reserved = set(names)
    used: set = set()
    counter: Counter = Counter()
    out = []
    for n in names:
        if n not in used:
            candidate = n
        else:
            k = max(counter[n], 1)
            while True:
                k += 1
                candidate = f"{n} ({k})"
                if candidate not in used and candidate not in reserved:
                    break
            counter[n] = k
        used.add(candidate)
        out.append(candidate)
    return out


# ──────────────────────────────────────────────
# 반 전체 명렬표(.csv/.xlsx) 파싱
# ──────────────────────────────────────────────
def _cell_str(row, col: str | None) -> str:
    """행에서 선택 열의 값을 공백 정리된 문자열로 읽는다. 열이 없거나 결측이면 ""."""
    if not col or col not in row.index:
        return ""
    value = row[col]
    if value is None or pd.isna(value):
        return ""
    return str(value).strip()


def parse_roster_table(
    df, name_col: str, text_col: str, major_col: str | None = None
) -> list[tuple[str, str, str]]:
    """명렬표 DataFrame에서 (이름, 내용, 진로) 목록을 만든다.

    이름 또는 내용이 비어 있는(공백·NaN) 행은 제외하고, 중복 이름은
    unique_names로 순번을 붙여 구분한다. 행 순서는 그대로 유지한다.
    major_col을 지정하지 않았거나 셀이 비었으면 진로는 ""가 된다.
    """
    names: list[str] = []
    texts: list[str] = []
    majors: list[str] = []
    for _, row in df.iterrows():
        name = row[name_col]
        text = row[text_col]
        name = "" if name is None else str(name).strip()
        text = "" if text is None else str(text).strip()
        # pandas NaN은 str() 시 "nan"이 되므로 원본이 결측인지 별도 확인
        if pd.isna(row[name_col]) or pd.isna(row[text_col]):
            continue
        if not name or not text:
            continue
        names.append(name)
        texts.append(text)
        majors.append(_cell_str(row, major_col))
    return list(zip(unique_names(names), texts, majors))


def guess_roster_columns(df) -> tuple[str, str]:
    """명렬표의 이름 열·내용 열을 추정한다.

    이름 열: 문자열 값의 평균 길이가 10 미만인 첫 열 (없으면 첫 열).
    내용 열: 문자열 평균 길이가 가장 긴 열 (없으면 마지막 열).
    """
    def mean_str_len(col) -> float:
        lengths = [len(str(v)) for v in df[col] if pd.notna(v)]
        return sum(lengths) / len(lengths) if lengths else 0.0

    columns = list(df.columns)
    name_col = None
    for col in columns:
        values = [v for v in df[col] if pd.notna(v)]
        if values and all(isinstance(v, str) for v in values) and mean_str_len(col) < 10:
            name_col = col
            break
    if name_col is None:
        name_col = columns[0]

    text_col = max(columns, key=mean_str_len) if columns else None
    if text_col is None:
        text_col = columns[-1]
    return name_col, text_col


# 희망 진로/학과 열로 보이는 헤더 키워드
_MAJOR_COLUMN_KEYWORDS = ("진로", "학과", "희망", "지망")


def guess_major_column(df) -> str | None:
    """진로/학과로 보이는 열 이름을 찾는다. 없으면 None."""
    for col in df.columns:
        label = str(col).strip().lower()
        if any(k in label for k in _MAJOR_COLUMN_KEYWORDS):
            return col
    return None


# ──────────────────────────────────────────────
# 엑셀 자기평가서(.csv/.xlsx) 일괄 파싱
# ──────────────────────────────────────────────
def parse_eval_table(
    df, name_col: str, content_cols: list[str], major_col: str | None = None
) -> list[tuple[str, str, str]]:
    """엑셀 자기평가서에서 (이름, 자기평가 텍스트, 진로) 목록을 만든다.

    선택한 문항 열들을 "[문항명] 값" 형태로 이어 붙인다(빈·NaN 셀은 건너뜀).
    이름이 비었거나 합쳐진 텍스트가 빈 행은 제외하고, 중복 이름은 순번을 붙인다.
    행 순서는 그대로 유지한다. major_col을 지정하지 않았거나 셀이 비었으면
    진로는 ""가 된다.
    """
    names: list[str] = []
    texts: list[str] = []
    majors: list[str] = []
    for _, row in df.iterrows():
        if pd.isna(row[name_col]):
            continue
        name = str(row[name_col]).strip()
        if not name:
            continue
        parts = []
        for col in content_cols:
            if pd.isna(row[col]):
                continue
            value = str(row[col]).strip()
            if value:
                parts.append(f"[{col}] {value}")
        merged = "\n\n".join(parts)
        if not merged:
            continue
        names.append(name)
        texts.append(merged)
        majors.append(_cell_str(row, major_col))
    return list(zip(unique_names(names), texts, majors))


# 학생별 교사 관찰 메모 열(선택)
NOTES_COLUMN_LABEL = "교사 관찰 메모"
_NOTES_COLUMN_KEYWORDS = ("관찰", "메모")


def guess_notes_column(df) -> str | None:
    """'교사 관찰 메모'처럼 관찰·메모가 들어간 열 이름을 찾는다. 없으면 None."""
    for col in df.columns:
        label = str(col).strip()
        if any(k in label for k in _NOTES_COLUMN_KEYWORDS):
            return col
    return None


def merge_eval_cells(row, content_cols) -> str:
    """한 행의 문항 열들을 '[문항명] 값'으로 이어 붙인다(빈·NaN 셀은 건너뜀)."""
    parts = []
    for col in content_cols or []:
        if col not in row.index or pd.isna(row[col]):
            continue
        value = str(row[col]).strip()
        if value:
            parts.append(f"[{col}] {value}")
    return "\n\n".join(parts)


def eval_row_source(row, content_cols, notes_col: str | None = None) -> str:
    """parse_eval_table_with_notes가 이 행을 처리 대상으로 보는지 판단하는 본문.

    문항 병합 본문, 없으면 관찰 메모. 둘 다 비면 ""(제외 대상). 명렬표 왕복용.
    """
    cols = [c for c in (content_cols or []) if c != notes_col]
    return merge_eval_cells(row, cols) or _cell_str(row, notes_col)


def parse_eval_table_with_notes(
    df,
    name_col: str,
    content_cols: list[str],
    major_col: str | None = None,
    notes_col: str | None = None,
) -> list[tuple[str, str, str, str]]:
    """parse_eval_table + 학생별 교사 관찰 메모 → (이름, 자기평가 텍스트, 진로, 관찰 메모).

    notes_col은 문항 병합에서 빠진다. 자기평가 문항이 비어도 관찰 메모가 있으면 포함한다.
    notes_col이 없으면 parse_eval_table과 같은 행·이름에 메모 ""를 붙인 결과와 같다.
    """
    cols = [c for c in (content_cols or []) if c != notes_col]
    names: list[str] = []
    texts: list[str] = []
    majors: list[str] = []
    notes: list[str] = []
    for _, row in df.iterrows():
        if pd.isna(row[name_col]):
            continue
        name = str(row[name_col]).strip()
        if not name:
            continue
        merged = merge_eval_cells(row, cols)
        note = _cell_str(row, notes_col)
        if not merged and not note:
            continue
        names.append(name)
        texts.append(merged)
        majors.append(_cell_str(row, major_col))
        notes.append(note)
    return list(zip(unique_names(names), texts, majors, notes))


def build_eval_template() -> bytes:
    """자기평가서 일괄 업로드용 엑셀 양식(.xlsx) 바이트를 생성한다."""
    df = pd.DataFrame(
        {
            "이름": ["김철수"],
            "활동 내용": ["파이썬으로 급식 잔반 데이터를 분석함"],
            "배우고 느낀 점": ["데이터 수집의 어려움과 협업의 중요성을 배움"],
            "진로 연계": ["데이터 분석 직무에 관심이 생김"],
            NOTES_COLUMN_LABEL: ["조사 결과를 그래프로 정리해 친구들에게 설명함"],
        }
    )
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="자기평가서")
    return buf.getvalue()
