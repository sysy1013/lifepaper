# -*- coding: utf-8 -*-
"""이미지 입력(학생부 캡처·사진·스캔) 전처리·업로드 한도 검증 (순수 로직, API 불필요).

전사(글자 읽기)는 core/gemini.py의 transcribe_images_with_gemini가 담당한다.
여기서는 Gemini로 보내기 전 이미지 용량을 줄이고, 업로드 한도를 검증한다.
"""

import io
import warnings

# 압축 폭탄 이미지 방어: 픽셀 수 상한(약 4천만 = 6300x6300). 학생부 캡처·A4 300dpi 스캔
# (약 2500x3500 = 9백만)은 넉넉히 통과한다. 수 KB PNG가 수 GB 비트맵으로 풀리는 것을 막는다.
MAX_IMAGE_PIXELS = 40_000_000
# 업로드 허용 형식(png/jpg/webp)의 디코더만 쓴다. 확장자를 바꾼 TGA·PSD·FITS 등이
# Pillow의 다른 디코더(취약점 이력 다수)로 들어가지 못하게 내용 기준으로도 막는다.
ALLOWED_PIL_FORMATS = ("PNG", "JPEG", "WEBP")
_TOO_BIG_MSG = "이미지가 너무 큽니다. 해상도를 낮추거나 화면 캡처로 다시 올려 주세요."


def _harden_pil(Image) -> None:
    """PIL 전역 한도를 MAX_IMAGE_PIXELS 이하로 낮춘다(더 낮게 설정돼 있으면 그대로)."""
    cur = Image.MAX_IMAGE_PIXELS
    if cur is None or cur > 40_000_000:
        Image.MAX_IMAGE_PIXELS = 40_000_000

# Gemini 인라인 요청은 20MB 미만이어야 하므로(공식 문서) 여유를 두고 18MB로 제한한다.
UNCERTAIN_MARK = "⟦?⟧"

MAX_FILE_BYTES = 15 * 1024 * 1024
MAX_TOTAL_BYTES = 18 * 1024 * 1024
MAX_FILES = 10
MAX_LONG_SIDE = 3000
JPEG_QUALITY = 90

ALLOWED_EXTENSIONS = ("png", "jpg", "jpeg", "webp", "pdf")
IMAGE_MIME_BY_EXT = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
    "pdf": "application/pdf",
}


def _ext(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def mime_for_name(name: str) -> str:
    """파일명 확장자로 MIME 타입을 돌려준다 (허용되지 않은 확장자면 ValueError)."""
    ext = _ext(name)
    if ext not in IMAGE_MIME_BY_EXT:
        raise ValueError(
            f"지원하지 않는 파일 형식입니다: {name} "
            "(png·jpg·jpeg·webp 이미지 또는 pdf만 올릴 수 있습니다)"
        )
    return IMAGE_MIME_BY_EXT[ext]


def _mb(n: int) -> str:
    return f"{n / (1024 * 1024):.1f}MB"


def validate_uploads(files: list[tuple[str, int]]) -> None:
    """(파일명, 바이트 크기) 목록이 업로드 한도를 지키는지 검증한다.

    위반 시 한국어 메시지의 ValueError를 낸다. 통과하면 None.
    한도: 최대 10개, 파일당 15MB, 합계 18MB, 확장자 png/jpg/jpeg/webp/pdf.
    """
    if not files:
        raise ValueError("읽을 이미지(또는 PDF)를 먼저 올려 주세요.")
    if len(files) > MAX_FILES:
        raise ValueError(
            f"한 번에 최대 {MAX_FILES}개까지 올릴 수 있습니다. (현재 {len(files)}개)"
        )
    total = 0
    for name, size in files:
        mime_for_name(name)  # 확장자 검증
        if size > MAX_FILE_BYTES:
            raise ValueError(
                f"파일 하나는 {_mb(MAX_FILE_BYTES)} 이하만 올릴 수 있습니다: "
                f"{name} ({_mb(size)})"
            )
        total += size
    if total > MAX_TOTAL_BYTES:
        raise ValueError(
            f"한 번에 올리는 파일 합계는 {_mb(MAX_TOTAL_BYTES)} 이하여야 합니다. "
            f"(현재 {_mb(total)}) 파일 수를 줄이거나 나눠서 읽어 주세요."
        )


def prepare_image(data: bytes, mime: str) -> tuple[bytes, str]:
    """Gemini 전송용으로 이미지를 정리한다.

    - PDF는 변환하지 않고 그대로 통과한다(용량 한도는 validate_uploads가 검증).
    - 이미지: EXIF 회전 보정 → 긴 변 3000px 초과 시 축소 → RGBA/P 등은 RGB로 변환
      → JPEG(품질 90)로 재인코딩해 (bytes, "image/jpeg")를 돌려준다.
    - 이미지를 열 수 없으면 한국어 메시지의 ValueError.
    """
    if mime == "application/pdf":
        return data, mime

    from PIL import Image, ImageOps, UnidentifiedImageError

    _harden_pil(Image)
    try:
        with warnings.catch_warnings():
            # PIL은 한도 초과 시 경고(1~2배) 또는 오류(2배 초과)를 낸다 → 둘 다 거부
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            img = Image.open(io.BytesIO(data), formats=ALLOWED_PIL_FORMATS)
            w, h = img.size
            if w * h > MAX_IMAGE_PIXELS:
                raise ValueError(_TOO_BIG_MSG)
            img.load()
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as e:
        raise ValueError(_TOO_BIG_MSG) from e
    except (UnidentifiedImageError, OSError) as e:
        raise ValueError(
            "이미지 파일을 열 수 없습니다. 손상되었거나 지원하지 않는 형식입니다."
        ) from e

    img = ImageOps.exif_transpose(img)

    long_side = max(img.size)
    if long_side > MAX_LONG_SIDE:
        scale = MAX_LONG_SIDE / long_side
        new_size = (max(1, round(img.width * scale)), max(1, round(img.height * scale)))
        img = img.resize(new_size, Image.LANCZOS)

    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        # 투명 배경은 흰색으로 합성한다(검은 배경이 되면 글자가 안 보일 수 있음).
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[-1])
        img = bg
    elif img.mode != "RGB":
        img = img.convert("RGB")

    out = io.BytesIO()
    img.save(out, format="JPEG", quality=JPEG_QUALITY)
    return out.getvalue(), "image/jpeg"


def count_uncertain(transcript: str) -> int:
    """전사본에 남은 판독 불확실 표시(⟦?⟧) 개수."""
    return (transcript or "").count(UNCERTAIN_MARK)


# ── 읽은 글 이상 신호(환각 의심) — 경고만 하고 막지는 않는다 ──
# 그림 1장에 들어갈 수 있는 글자 수의 넉넉한 상한(공백 제외). 보수적으로 잡아 정상 사용에서
# 경고가 뜨지 않게 한다: 작은 조각 캡처에 긴 글이 나왔을 때(그림에 없는 글을 지어낸 경우)를 잡는다.
TX_PX_PER_CHAR = 250  # 글자 1자에 필요한 최소 화소 면적(작은 글씨·줄 간격 포함, 넉넉하게)
TX_CHARS_PER_IMAGE_MIN = 300  # 아주 작은 그림이라도 이만큼은 허용
TX_CHARS_PER_IMAGE_MAX = 6000  # 빽빽한 한 쪽(A4·NEIS 화면)도 넘기 어려운 양
# 되풀이 판단: 이 길이 이상 문장이 2번 이상, 또는 이 길이 이상 덩어리가 연달아 3번 이상
TX_REPEAT_MIN_SENTENCE = 20
TX_REPEAT_MIN_RUN = 20


def _image_size(data: bytes) -> tuple[int, int] | None:
    try:
        from PIL import Image

        _harden_pil(Image)
        with Image.open(io.BytesIO(data), formats=ALLOWED_PIL_FORMATS) as img:
            return img.size
    except Exception:
        return None


def transcript_char_cap(parts) -> int | None:
    """그림 묶음에서 나올 수 있는 읽은 글 글자 수(공백 제외)의 넉넉한 상한.

    parts: (bytes, mime) 목록(전처리된 그림). 그림 1장 상한 =
    min(TX_CHARS_PER_IMAGE_MAX, max(TX_CHARS_PER_IMAGE_MIN, 가로×세로 ÷ TX_PX_PER_CHAR)).
    PDF처럼 쪽 수·크기를 모르는 것이 하나라도 있으면 None(검사하지 않음).
    """
    total = 0
    items = list(parts or [])
    if not items:
        return None
    for data, mime in items:
        if not str(mime).startswith("image/"):
            return None
        size = _image_size(data)
        if not size:
            return None
        w, h = size
        total += min(TX_CHARS_PER_IMAGE_MAX, max(TX_CHARS_PER_IMAGE_MIN, (w * h) // TX_PX_PER_CHAR))
    return total


def transcript_too_long(text: str, cap: int | None) -> bool:
    """읽은 글(공백·⟦?⟧ 제외 글자 수)이 상한보다 길면 True. cap이 없으면 False."""
    if not cap:
        return False
    body = (text or "").replace(UNCERTAIN_MARK, "?")
    n = sum(1 for ch in body if not ch.isspace())
    return n > cap


def repeated_sentences(text: str) -> int:
    """같은 문장·같은 덩어리가 되풀이된 곳 수(모델이 같은 글을 반복해 지어낸 신호).

    - 문장(마침표·물음표·느낌표·줄바꿈으로 나눔, 공백 정리, 과목명 머리 제외)이
      TX_REPEAT_MIN_SENTENCE자 이상이고 2번 이상 나오면 1곳.
    - 마침표 없이 같은 덩어리(TX_REPEAT_MIN_RUN자 이상)가 연달아 3번 이상 나오면 1곳.
    """
    import re

    text = text or ""
    if not text.strip():
        return 0
    seen: dict[str, int] = {}
    for raw in re.split(r"(?<=[.!?。])\s+|\n+", text):
        s = " ".join(raw.split())
        # '과목명: ' 머리는 떼고 본다(머리만 같고 내용이 다른 경우는 반복이 아님)
        s = re.sub(r"^(?:\(\d학기\))?[^:\s][^:]{0,24}:\s*", "", s)
        if len(s) >= TX_REPEAT_MIN_SENTENCE:
            seen[s] = seen.get(s, 0) + 1
    hits = sum(1 for c in seen.values() if c >= 2)
    flat = " ".join(text.split())[:20000]
    for m in re.finditer(rf"(.{{{TX_REPEAT_MIN_RUN},200}}?)\1\1", flat, re.S):
        if len(set(m.group(1).replace(" ", ""))) >= 5:  # '-----' 같은 줄긋기는 제외
            hits += 1
            break
    return hits
