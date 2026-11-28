"""图片处理工具"""

from __future__ import annotations

import asyncio
from io import BytesIO

from PIL import Image, ImageFilter, UnidentifiedImageError

MAX_IMAGE_PIXELS = 20_000_000
MAX_BLUR_DIMENSION = (1024, 1024)


class ImageProcessingError(Exception):
    """图片解码或处理失败异常。"""


def _to_image_stream(
    image_bytes: bytes | bytearray | memoryview | BytesIO,
) -> BytesIO:
    if isinstance(image_bytes, BytesIO):
        return BytesIO(image_bytes.getvalue())
    if isinstance(image_bytes, (bytes, bytearray, memoryview)):
        return BytesIO(image_bytes)
    raise ImageProcessingError(f"不支持的图片数据类型: {type(image_bytes).__name__}")


def _blur_image(
    image_bytes: bytes | bytearray | memoryview | BytesIO,
) -> BytesIO:
    """对图片进行安全缩略、色彩空间转换与高斯模糊处理。

    Args:
        image_bytes: 图片原始字节或 BytesIO

    Returns:
        模糊处理后的 JPEG 图片 BytesIO

    Raises:
        ImageProcessingError: 图片无法解码、像素超限或格式损坏时
    """
    stream = _to_image_stream(image_bytes)
    try:
        with Image.open(stream) as img:
            if (
                img.width <= 0
                or img.height <= 0
                or img.width * img.height > MAX_IMAGE_PIXELS
            ):
                raise ImageProcessingError(
                    f"图片尺寸超出安全限制: {img.width}x{img.height}"
                )

            rgb_img = img.convert("RGB")
            try:
                rgb_img.thumbnail(MAX_BLUR_DIMENSION)
                blurred_image = rgb_img.filter(ImageFilter.GaussianBlur(radius=7))
                try:
                    output = BytesIO()
                    blurred_image.save(output, format="JPEG")
                    output.seek(0)
                    return output
                finally:
                    blurred_image.close()
            finally:
                rgb_img.close()
    except ImageProcessingError:
        raise
    except (
        UnidentifiedImageError,
        Image.DecompressionBombError,
        OSError,
        ValueError,
    ) as exc:
        raise ImageProcessingError(f"处理图片失败: {exc}") from exc


async def blur_image_async(
    image_bytes: bytes | bytearray | memoryview | BytesIO,
) -> BytesIO:
    """异步对图片进行模糊处理。

    Args:
        image_bytes: 图片原始字节或 BytesIO

    Returns:
        模糊处理后的 JPEG 图片 BytesIO

    Raises:
        ImageProcessingError: 图片无法解码、像素超限或格式损坏时
    """
    return await asyncio.to_thread(_blur_image, image_bytes)
