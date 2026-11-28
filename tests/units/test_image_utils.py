"""图片处理工具单元测试。"""

from __future__ import annotations

import importlib.util
import sys
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from PIL import Image


def _load_image_utils() -> Any:
    module_name = "nonebot_plugin_jmdownloader.infra.image_utils"
    if module_name in sys.modules:
        return sys.modules[module_name]
    module_path = (
        Path(__file__).parents[2]
        / "src"
        / "nonebot_plugin_jmdownloader"
        / "infra"
        / "image_utils.py"
    )
    spec = importlib.util.spec_from_file_location(module_name, module_path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


image_utils = _load_image_utils()
ImageProcessingError = image_utils.ImageProcessingError


def _make_image_bytes(
    mode: str,
    fmt: str,
    size: tuple[int, int] = (64, 64),
) -> bytes:
    color: Any
    match mode:
        case "RGBA":
            color = (120, 40, 200, 128)
        case "LA":
            color = (128, 200)
        case "CMYK":
            color = (10, 20, 30, 40)
        case "L" | "1":
            color = 128 if mode == "L" else 1
        case _:
            color = (200, 100, 50)

    buf = BytesIO()
    with Image.new(mode, size, color) as img:
        img.save(buf, format=fmt)
    return buf.getvalue()


class TestBlurImage:
    @pytest.mark.parametrize(
        ("mode", "fmt"),
        [
            ("RGB", "JPEG"),
            ("RGBA", "PNG"),
            ("LA", "PNG"),
            ("P", "PNG"),
            ("L", "PNG"),
            ("1", "PNG"),
            ("CMYK", "JPEG"),
        ],
    )
    def test_blur_image_handles_all_modes_and_returns_jpeg(self, mode: str, fmt: str):
        raw = _make_image_bytes(mode, fmt)

        for payload in (raw, BytesIO(raw)):
            result = image_utils._blur_image(payload)
            assert isinstance(result, BytesIO)
            with Image.open(result) as out_img:
                assert out_img.format == "JPEG"
                assert out_img.mode == "RGB"
                assert out_img.size == (64, 64)

    def test_blur_image_downscales_large_dimensions_to_thumbnail_bound(self):
        raw = _make_image_bytes("RGB", "PNG", size=(2400, 1200))

        result = image_utils._blur_image(raw)

        with Image.open(result) as out_img:
            assert out_img.format == "JPEG"
            assert out_img.width <= 1024
            assert out_img.height <= 1024

    def test_blur_image_rejects_pixel_limit_exceeded(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        raw = _make_image_bytes("RGB", "PNG", size=(100, 100))
        monkeypatch.setattr(image_utils, "MAX_IMAGE_PIXELS", 5_000)

        with pytest.raises(ImageProcessingError, match="尺寸超出安全限制"):
            image_utils._blur_image(raw)

    def test_blur_image_rejects_html_payload(self):
        html_bytes = b"<html><body>Cloudflare challenge</body></html>" * 50

        with pytest.raises(ImageProcessingError, match="处理图片失败"):
            image_utils._blur_image(html_bytes)

    def test_blur_image_wraps_decompression_bomb_error(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        def raise_bomb(*_args, **_kwargs):
            raise Image.DecompressionBombError("too many pixels")

        monkeypatch.setattr(image_utils.Image, "open", raise_bomb)

        with pytest.raises(ImageProcessingError, match="处理图片失败"):
            image_utils._blur_image(b"anything")

    @pytest.mark.asyncio
    async def test_blur_image_async_succeeds_and_propagates_error(self):
        raw = _make_image_bytes("RGBA", "PNG")
        result = await image_utils.blur_image_async(BytesIO(raw))
        with Image.open(result) as out_img:
            assert out_img.format == "JPEG"
            assert out_img.mode == "RGB"

        with pytest.raises(ImageProcessingError):
            await image_utils.blur_image_async(b"not an image")
