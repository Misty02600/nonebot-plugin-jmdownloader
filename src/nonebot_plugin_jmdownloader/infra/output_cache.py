"""输出缓存的并发、验证、发布与清理。"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, TypeVar

import aiorwlock

from ..core.enums import OutputFormat
from .output_password import validate_output_file

if TYPE_CHECKING:
    from loguru import Logger

_LockKeyT = TypeVar("_LockKeyT")
_ResultT = TypeVar("_ResultT")


@dataclass
class _OutputLockEntry:
    lock: asyncio.Lock
    users: int = 0


class OutputCache:
    """管理单进程内的输出缓存生命周期。"""

    def __init__(
        self,
        cache_dir: str | Path,
        output_format: OutputFormat,
        logger: Logger,
    ):
        self.output_dir = Path(cache_dir)
        self._output_format = output_format
        self._logger = logger
        self._cache_lock = aiorwlock.RWLock()
        self._output_locks: dict[Path, _OutputLockEntry] = {}
        self._photo_locks: dict[str, _OutputLockEntry] = {}

    def _ensure_inside_output_dir(self, path: Path) -> Path:
        """规范化路径并确保其严格位于缓存目录内部。"""
        base_dir = self.output_dir.resolve()
        resolved = path.resolve()
        if resolved == base_dir or not resolved.is_relative_to(base_dir):
            raise ValueError(f"输出路径超出缓存目录范围: {path}")
        return resolved

    @asynccontextmanager
    async def usage(self) -> AsyncIterator[None]:
        """持有共享租约，保护准备产物到外部消费完成的完整区间。

        Note:
            当前 handler 在最外层获取一次，以便让租约范围清晰覆盖准备和上传。不要在
            持有读锁时调用需要写锁的 `clear()`，依赖会拒绝读锁升级。
        """
        async with self._cache_lock.reader_lock:
            yield

    def _remove_directory_tree(self, directory: Path) -> None:
        """自底向上逐项删除目录内容，单项失败仅记录日志不中断其余清理。"""
        for root, dirs, files in os.walk(directory, topdown=False, followlinks=False):
            root_path = Path(root)
            for name in files:
                file_path = root_path / name
                try:
                    file_path.unlink(missing_ok=True)
                except OSError:
                    self._logger.exception(f"清理缓存文件失败: {file_path}")
            for name in dirs:
                dir_path = root_path / name
                try:
                    if dir_path.is_symlink():
                        dir_path.unlink(missing_ok=True)
                    else:
                        dir_path.rmdir()
                except OSError:
                    self._logger.exception(f"清理缓存子目录失败: {dir_path}")
        try:
            directory.rmdir()
        except OSError:
            self._logger.exception(f"清理缓存子目录失败: {directory}")

    def _clear_sync(self) -> None:
        """保留缓存根目录本身，逐项清理其下文件、符号链接与子目录。"""
        self.output_dir.mkdir(parents=True, exist_ok=True)
        base_dir = self.output_dir.resolve()
        try:
            entries = list(self.output_dir.iterdir())
        except OSError:
            self._logger.exception(f"列出缓存目录内容失败: {self.output_dir}")
            return

        for entry in entries:
            try:
                if entry.is_symlink() or not entry.is_dir():
                    entry.unlink(missing_ok=True)
                    continue
                if not entry.resolve().is_relative_to(base_dir):
                    self._logger.error(f"跳过缓存目录外的条目: {entry}")
                    continue
                self._remove_directory_tree(entry)
            except OSError:
                self._logger.exception(f"清理缓存条目失败: {entry}")

    async def clear(self) -> None:
        """等待缓存使用者退出后，在线程中独占清理缓存目录内容。"""
        async with self._cache_lock.writer_lock:
            await asyncio.to_thread(self._clear_sync)

    @staticmethod
    @asynccontextmanager
    async def _acquire_keyed_lock(
        locks: dict[_LockKeyT, _OutputLockEntry], key: _LockKeyT
    ) -> AsyncIterator[None]:
        entry = locks.setdefault(key, _OutputLockEntry(lock=asyncio.Lock()))
        entry.users += 1
        try:
            async with entry.lock:
                yield
        finally:
            entry.users -= 1
            if entry.users == 0 and locks.get(key) is entry:
                del locks[key]

    @asynccontextmanager
    async def _acquire_output_lock(self, output_path: Path) -> AsyncIterator[Path]:
        resolved = self._ensure_inside_output_dir(output_path)
        async with self._acquire_keyed_lock(self._output_locks, resolved):
            yield resolved

    @asynccontextmanager
    async def lock_photos(self, photo_ids: Iterable[str]) -> AsyncIterator[None]:
        """按排序顺序获取章节级锁，防止重叠下载并发写入同一 Bd_Pid 图片目录。"""
        ordered_ids = sorted({str(pid) for pid in photo_ids if str(pid)})
        async with AsyncExitStack() as stack:
            for photo_id in ordered_ids:
                await stack.enter_async_context(
                    self._acquire_keyed_lock(self._photo_locks, photo_id)
                )
            yield

    async def _discard(self, output_path: Path) -> None:
        resolved = self._ensure_inside_output_dir(output_path)
        try:
            await asyncio.to_thread(resolved.unlink, missing_ok=True)
        except OSError:
            self._logger.exception(f"清理无效输出失败: {resolved}")

    async def _prepare_locked(
        self,
        resolved_path: Path,
        content_id: str | int,
        password: str | None,
        download: Callable[[], Awaitable[None]],
        photo_ids: Iterable[str] | None = None,
    ) -> bool:
        try:
            is_current = await asyncio.to_thread(
                validate_output_file,
                resolved_path,
                self._output_format,
                password,
            )
            if is_current:
                return True

            await asyncio.to_thread(resolved_path.unlink, missing_ok=True)
            if photo_ids is not None:
                async with self.lock_photos(photo_ids):
                    await download()
            else:
                await download()

            if not await asyncio.to_thread(resolved_path.is_file):
                self._logger.error(
                    f"下载后输出文件不存在: {resolved_path}，可能是 "
                    f"{self._output_format} 插件执行失败"
                )
                await self._discard(resolved_path)
                return False

            is_valid = await asyncio.to_thread(
                validate_output_file,
                resolved_path,
                self._output_format,
                password,
            )
            if not is_valid:
                self._logger.error(
                    f"输出文件密码状态验证失败: id={content_id}, "
                    f"format={self._output_format}, path={resolved_path}"
                )
                await self._discard(resolved_path)
                return False

            return True
        except Exception:
            self._logger.exception(
                f"准备输出失败: id={content_id}, "
                f"format={self._output_format}, path={resolved_path}"
            )
            await self._discard(resolved_path)
            return False

    async def prepare(
        self,
        output_path: Path,
        content_id: str | int,
        password: str | None,
        download: Callable[[], Awaitable[None]],
        *,
        photo_ids: Iterable[str] | None = None,
    ) -> bool:
        """复用或重新生成一个经过验证的输出文件。

        Args:
            output_path: 最终输出路径（必须位于缓存目录内）。
            content_id: 用于日志定位的 photo 或 album ID。
            password: 当前请求解析后的密码；`None` 表示无密码。
            download: 缓存失效时生成目标文件的异步回调。
            photo_ids: 本次构建涉及的章节 ID 集合，用于避免 Bd_Pid 并发写冲突。

        Returns:
            输出存在且能以当前密码正确打开时返回 `True`。
        """
        resolved_path = self._ensure_inside_output_dir(output_path)
        async with self._acquire_output_lock(resolved_path):
            return await self._prepare_locked(
                resolved_path,
                content_id,
                password,
                download,
                photo_ids=photo_ids,
            )

    async def prepare_and_apply(
        self,
        output_path: Path,
        content_id: str | int,
        password: str | None,
        download: Callable[[], Awaitable[None]],
        on_ready: Callable[[Path], Awaitable[_ResultT | None]],
        *,
        photo_ids: Iterable[str] | None = None,
    ) -> _ResultT | None:
        """在持有同一输出路径锁的情况下准备缓存文件并执行后续操作。"""
        resolved_path = self._ensure_inside_output_dir(output_path)
        async with self._acquire_output_lock(resolved_path):
            ready = await self._prepare_locked(
                resolved_path,
                content_id,
                password,
                download,
                photo_ids=photo_ids,
            )
            if not ready:
                return None
            return await on_ready(resolved_path)
