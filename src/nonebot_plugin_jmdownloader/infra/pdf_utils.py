"""PDF 处理工具"""

from __future__ import annotations

import asyncio
import os
import re
import secrets
import shutil
from pathlib import Path
from typing import BinaryIO

EPHEMERAL_MD5_SUFFIX_RE = re.compile(r"_md5_[0-9a-f]{8}\.pdf$")
_COPY_CHUNK_SIZE = 64 * 1024
_TAIL_INSPECT_BYTES = 64
_MAX_UNIQUE_NAME_ATTEMPTS = 8


def is_ephemeral_md5_pdf_path(path: str | Path) -> bool:
    """判断路径文件名是否符合临时 MD5 副本命名模式。"""
    return bool(EPHEMERAL_MD5_SUFFIX_RE.search(Path(path).name))


def _copy_exact_bytes(src: BinaryIO, dst: BinaryIO, remaining: int) -> None:
    """流式复制指定字节数。"""
    while remaining > 0:
        chunk = src.read(min(_COPY_CHUNK_SIZE, remaining))
        if not chunk:
            break
        dst.write(chunk)
        remaining -= len(chunk)


def _find_trailing_eof_offset(
    src: BinaryIO, file_size: int
) -> tuple[int | None, bytes]:
    """仅检查 PDF 文件尾部字节，定位末尾 %%EOF 的偏移位置。"""
    inspect_size = min(file_size, _TAIL_INSPECT_BYTES)
    if inspect_size == 0:
        return None, b""

    src.seek(file_size - inspect_size, os.SEEK_SET)
    tail = src.read(inspect_size)
    stripped = tail.rstrip(b"\r\n")
    if not stripped.endswith(b"%%EOF"):
        return None, tail[-1:]

    trailing_ws = len(tail) - len(stripped)
    eof_offset = file_size - trailing_ws - len(b"%%EOF")
    before_eof_index = len(stripped) - len(b"%%EOF") - 1
    if before_eof_index >= 0:
        prev_byte = stripped[before_eof_index : before_eof_index + 1]
    elif eof_offset > 0:
        src.seek(eof_offset - 1, os.SEEK_SET)
        prev_byte = src.read(1)
    else:
        prev_byte = b""

    return eof_offset, prev_byte


def _open_output_file(output_path: Path, exclusive: bool) -> BinaryIO:
    if exclusive:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        fd = os.open(output_path, flags, 0o600)
        try:
            return os.fdopen(fd, "wb")
        except Exception:
            os.close(fd)
            output_path.unlink(missing_ok=True)
            raise
    return output_path.open("wb")


def modify_pdf_md5(
    original_pdf_path: str | Path,
    output_path: str | Path,
    *,
    exclusive: bool = False,
) -> bool:
    """流式修改 PDF 文件的 MD5 值，保持文件内容合法可用。

    通过在末尾 %%EOF 前追加纯 ASCII 十六进制随机注释来改变 MD5。

    Args:
        original_pdf_path: 原始 PDF 文件路径
        output_path: 输出的 PDF 文件路径
        exclusive: 为 True 时使用 O_EXCL 独占创建，目标已存在则抛出 FileExistsError

    Returns:
        是否成功修改
    """
    src_path = Path(original_pdf_path)
    dst_path = Path(output_path)
    created_output = False

    try:
        if src_path.resolve() == dst_path.resolve():
            return False

        random_token = secrets.token_hex(8).encode("ascii")

        with src_path.open("rb") as src:
            src.seek(0, os.SEEK_END)
            file_size = src.tell()
            eof_offset, prev_byte = _find_trailing_eof_offset(src, file_size)
            src.seek(0, os.SEEK_SET)

            with _open_output_file(dst_path, exclusive=exclusive) as dst:
                created_output = True
                if eof_offset is not None:
                    _copy_exact_bytes(src, dst, eof_offset)
                    prefix = b"" if prev_byte in (b"\n", b"\r") else b"\n"
                else:
                    shutil.copyfileobj(src, dst, length=_COPY_CHUNK_SIZE)
                    prefix = b"" if prev_byte in (b"\n", b"\r") else b"\n"

                dst.write(prefix + b"% Random: " + random_token + b"\n%%EOF\n")

        return True
    except FileExistsError:
        if exclusive:
            raise
        return False
    except Exception:
        if created_output:
            dst_path.unlink(missing_ok=True)
        return False


async def modify_pdf_md5_async(
    original_pdf_path: str | Path,
    output_path: str | Path,
    *,
    exclusive: bool = False,
) -> bool:
    """异步版本的 modify_pdf_md5"""
    return await asyncio.to_thread(
        modify_pdf_md5, original_pdf_path, output_path, exclusive=exclusive
    )


def _prepare_pdf_with_unique_md5_sync(
    src_path: str,
    cache_dir: str,
    photo_id: str,
) -> str | None:
    cache_root = Path(cache_dir).resolve()
    if not photo_id or "/" in photo_id or "\\" in photo_id or ".." in photo_id:
        raise ValueError(f"非法的 PDF 输出标识: {photo_id!r}")

    for _ in range(_MAX_UNIQUE_NAME_ATTEMPTS):
        random_suffix = secrets.token_hex(4)
        dest_path = Path(cache_dir) / f"{photo_id}_md5_{random_suffix}.pdf"
        resolved_dest = dest_path.resolve()
        if resolved_dest.parent != cache_root or not resolved_dest.is_relative_to(
            cache_root
        ):
            raise ValueError(f"目标 PDF 路径超出缓存目录范围: {dest_path}")

        try:
            ok = modify_pdf_md5(src_path, dest_path, exclusive=True)
        except FileExistsError:
            continue
        except Exception:
            dest_path.unlink(missing_ok=True)
            return None

        if ok:
            return str(dest_path)
        dest_path.unlink(missing_ok=True)
        return None

    return None


async def prepare_pdf_with_unique_md5(
    src_path: str,
    cache_dir: str,
    photo_id: str,
) -> str | None:
    """复制 PDF 并修改 MD5，在缓存目录内独占生成唯一临时文件。

    Args:
        src_path: 源 PDF 文件路径
        cache_dir: 缓存目录
        photo_id: 用于生成文件名的基础标识（禁止路径穿越）

    Returns:
        新文件路径，失败返回 None

    Raises:
        ValueError: photo_id 导致目标路径逃逸缓存目录时
    """
    return await asyncio.to_thread(
        _prepare_pdf_with_unique_md5_sync, src_path, cache_dir, photo_id
    )
