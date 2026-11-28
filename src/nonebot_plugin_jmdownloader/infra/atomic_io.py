"""原子文件写入辅助模块。"""

from __future__ import annotations

import contextlib
import os
import tempfile
import time
from pathlib import Path


def atomic_write_bytes(path: Path | str, data: bytes, *, retries: int = 5) -> None:
    """将字节数据原子写入目标路径。

    流程：
    1. 确保目标父目录存在；
    2. 在同目录创建唯一临时文件，写入后 flush + fsync；
    3. 使用 os.replace 原子替换目标文件（对 Windows 瞬态 PermissionError 进行短暂重试）；
    4. 任意阶段失败时尽力清理临时文件，避免残留文件阻塞后续写入。
    """
    if retries < 1:
        raise ValueError("retries 必须大于等于 1")

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            tmp_file.write(data)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())

        for attempt in range(1, retries + 1):
            try:
                os.replace(tmp_path, target)
                tmp_path = None
                return
            except PermissionError:
                if attempt >= retries:
                    raise
                time.sleep(0.02 * attempt)
    except BaseException:
        if tmp_path is not None:
            with contextlib.suppress(OSError):
                tmp_path.unlink(missing_ok=True)
        raise
