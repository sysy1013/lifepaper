# -*- coding: utf-8 -*-
"""이미지 압축 폭탄 방어 (작은 이미지 + 낮춘 한도)."""

import io

import pytest
from PIL import Image

import core.ocr as ocr


def _png(w: int, h: int) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (255, 255, 255)).save(buf, format="PNG")
    return buf.getvalue()


def test_prepare_image_rejects_over_module_cap(monkeypatch):
    monkeypatch.setattr(ocr, "MAX_IMAGE_PIXELS", 100)
    with pytest.raises(ValueError) as e:
        ocr.prepare_image(_png(20, 20), "image/png")
    assert "이미지가 너무 큽니다" in str(e.value)


def test_prepare_image_converts_pil_bomb_error(monkeypatch):
    # PIL 자체 한도(2배 초과 → DecompressionBombError)도 ValueError로 바뀐다.
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)
    with pytest.raises(ValueError) as e:
        ocr.prepare_image(_png(20, 20), "image/png")  # 400px > 2*100
    assert "이미지가 너무 큽니다" in str(e.value)


def test_prepare_image_converts_pil_bomb_warning(monkeypatch):
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)
    with pytest.raises(ValueError) as e:
        ocr.prepare_image(_png(15, 10), "image/png")  # 150px: 경고 구간
    assert "이미지가 너무 큽니다" in str(e.value)


def test_prepare_image_normal_passes():
    out, mime = ocr.prepare_image(_png(50, 40), "image/png")
    assert mime == "image/jpeg" and out[:2] == b"\xff\xd8"


def test_pil_global_cap_is_hardened():
    ocr.prepare_image(_png(5, 5), "image/png")
    assert Image.MAX_IMAGE_PIXELS is not None
    assert Image.MAX_IMAGE_PIXELS <= ocr.MAX_IMAGE_PIXELS
