"""输出缓存生命周期测试。"""

from __future__ import annotations

import asyncio
import sys
import threading
from pathlib import Path
from typing import Any, cast

import pikepdf
import pytest

from nonebot_plugin_jmdownloader.core.enums import OutputFormat

output_cache_module = cast(
    Any, sys.modules["nonebot_plugin_jmdownloader.infra.output_cache"]
)
OutputCache = output_cache_module.OutputCache


class DummyLogger:
    def __init__(self):
        self.errors: list[str] = []
        self.exceptions: list[str] = []

    def error(self, message: str):
        self.errors.append(message)

    def exception(self, message: str):
        self.exceptions.append(message)


def _create_cache(cache_dir: Path, logger: DummyLogger | None = None) -> Any:
    return OutputCache(
        cache_dir,
        OutputFormat.PDF,
        logger=cast(Any, logger or DummyLogger()),
    )


def _write_pdf(path: Path) -> None:
    with pikepdf.new() as pdf:
        pdf.add_blank_page()
        pdf.save(path)


@pytest.mark.asyncio
async def test_clear_removes_contents_and_preserves_directory(tmp_path: Path):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "output.pdf").write_bytes(b"cached")
    nested = cache_dir / "123" / "sub"
    nested.mkdir(parents=True)
    (nested / "00001.jpg").write_bytes(b"img")
    cache = _create_cache(cache_dir)

    await cache.clear()

    assert cache_dir.is_dir()
    assert list(cache_dir.iterdir()) == []


@pytest.mark.asyncio
async def test_clear_continues_when_single_entry_fails_to_delete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    locked_file = cache_dir / "locked.pdf"
    normal_file = cache_dir / "normal.pdf"
    locked_file.write_bytes(b"locked")
    normal_file.write_bytes(b"normal")
    logger = DummyLogger()
    cache = _create_cache(cache_dir, logger=logger)

    original_unlink = Path.unlink

    def flaky_unlink(self: Path, missing_ok: bool = False) -> None:
        if self.name == "locked.pdf":
            raise PermissionError("file in use")
        original_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", flaky_unlink)

    await cache.clear()

    assert cache_dir.is_dir()
    assert not normal_file.exists()
    assert locked_file.exists()
    assert logger.exceptions


@pytest.mark.asyncio
async def test_clear_waits_for_reader_and_blocks_another_reader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    cache = _create_cache(tmp_path)
    first_reader_entered = asyncio.Event()
    release_first_reader = asyncio.Event()
    cleanup_entered = asyncio.Event()
    release_cleanup = threading.Event()
    second_reader_entered = asyncio.Event()
    loop = asyncio.get_running_loop()

    def blocking_clear() -> None:
        loop.call_soon_threadsafe(cleanup_entered.set)
        release_cleanup.wait(timeout=2)

    monkeypatch.setattr(cache, "_clear_sync", blocking_clear)

    async def hold_first_reader() -> None:
        async with cache.usage():
            first_reader_entered.set()
            await release_first_reader.wait()

    async def enter_second_reader() -> None:
        async with cache.usage():
            second_reader_entered.set()

    first_reader = asyncio.create_task(hold_first_reader())
    await first_reader_entered.wait()
    cleanup = asyncio.create_task(cache.clear())
    await asyncio.sleep(0)

    assert not cleanup_entered.is_set()

    release_first_reader.set()
    await asyncio.wait_for(cleanup_entered.wait(), timeout=1)
    second_reader = asyncio.create_task(enter_second_reader())
    await asyncio.sleep(0)

    assert not second_reader_entered.is_set()

    release_cleanup.set()
    await asyncio.gather(first_reader, cleanup, second_reader)

    assert second_reader_entered.is_set()


@pytest.mark.asyncio
async def test_prepare_rejects_path_traversal_without_touching_outside_file(
    tmp_path: Path,
):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    outside = tmp_path / "secret.pdf"
    _write_pdf(outside)
    cache = _create_cache(cache_dir)

    async def never_called() -> None:
        raise AssertionError("download 不应被调用")

    with pytest.raises(ValueError, match="缓存目录范围"):
        await cache.prepare(cache_dir / ".." / "secret.pdf", "evil", None, never_called)

    with pytest.raises(ValueError, match="缓存目录范围"):
        await cache.prepare(cache_dir, "evil", None, never_called)

    assert outside.exists()


@pytest.mark.asyncio
async def test_output_locks_normalize_equivalent_paths(tmp_path: Path):
    cache_dir = tmp_path / "cache"
    (cache_dir / "sub").mkdir(parents=True)
    cache = _create_cache(cache_dir)
    calls = 0

    async def fake_download() -> None:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.03)
        _write_pdf(cache_dir / "123.pdf")

    results = await asyncio.gather(
        cache.prepare(cache_dir / "123.pdf", "123", None, fake_download),
        cache.prepare(cache_dir / "sub" / ".." / "123.pdf", "123", None, fake_download),
    )

    assert results == [True, True]
    assert calls == 1
    assert cache._output_locks == {}


@pytest.mark.asyncio
async def test_lock_photos_serializes_overlapping_sets_without_deadlock(tmp_path: Path):
    cache = _create_cache(tmp_path)
    active = 0
    max_active = 0

    async def worker(ids: list[str]) -> None:
        nonlocal active, max_active
        async with cache.lock_photos(ids):
            active += 1
            max_active = max(max_active, active)
            await asyncio.sleep(0.02)
            active -= 1

    await asyncio.wait_for(
        asyncio.gather(
            worker(["200", "100"]),
            worker(["100", "200"]),
            worker(["200"]),
        ),
        timeout=2,
    )

    assert max_active == 1
    assert cache._photo_locks == {}
