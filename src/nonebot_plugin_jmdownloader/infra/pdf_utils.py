"""PDF 处理工具"""

import asyncio
import hashlib
import random
import struct
import time
from pathlib import Path

from loguru import logger

from ..models import OutputFormat
from .output_password import validate_output_file


def modify_pdf_md5(original_pdf_path: str, output_path: str) -> bool:
    """修改 PDF 文件的 MD5 值，但保持文件内容可用

    通过在文件末尾添加随机字节来改变 MD5。

    Args:
        original_pdf_path: 原始 PDF 文件路径
        output_path: 输出的 PDF 文件路径

    Returns:
        是否成功修改
    """
    try:
        # 读取原始 PDF
        with open(original_pdf_path, "rb") as f:
            content = f.read()

        # 生成随机字节
        random_bytes = struct.pack("d", random.random())

        # 添加随机注释到 PDF 末尾
        # PDF 规范允许在文件末尾添加注释，以 %%EOF 结尾
        # 我们在 %%EOF 之前添加随机内容作为注释
        if content.endswith(b"%%EOF"):
            # 如果 PDF 以 %%EOF 结尾，在它前面添加注释
            modified_content = (
                content[:-5] + b"\n% Random: " + random_bytes + b"\n%%EOF"
            )
        else:
            # 如果没有，直接在末尾添加注释和 EOF 标记
            modified_content = content + b"\n% Random: " + random_bytes + b"\n%%EOF"

        # 写入修改后的内容
        with open(output_path, "wb") as f:
            f.write(modified_content)

        return True
    except Exception:
        return False


async def prepare_verified_pdf_copy(
    source: Path, name: str, password: str | None
) -> Path | None:
    """生成不同 MD5 的 PDF 副本，验证失败时删除副本。"""
    suffix = hashlib.md5(
        str(time.time() + random.random()).encode(), usedforsecurity=False
    ).hexdigest()[:8]
    copy_path = source.with_name(f"{name}_{suffix}.pdf")
    if not await asyncio.to_thread(modify_pdf_md5, str(source), str(copy_path)):
        return None
    if await asyncio.to_thread(
        validate_output_file, copy_path, OutputFormat.PDF, password
    ):
        return copy_path
    await asyncio.to_thread(copy_path.unlink, missing_ok=True)
    logger.error(f"修改 MD5 后 PDF 密码状态验证失败: {copy_path}")
    return None
