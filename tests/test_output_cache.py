"""文件缓存的验证、重建和并发租约。"""

import asyncio
import shutil
import threading

import pytest

from .fake import write_pdf, write_zip


@pytest.fixture
def cache(tmp_path):
    from nonebot_plugin_jmdownloader.infra.output_cache import OutputCache
    from nonebot_plugin_jmdownloader.models import OutputFormat

    return OutputCache(tmp_path, OutputFormat.ZIP)


@pytest.mark.parametrize("expected_password", [None, "含空格 password"])
@pytest.mark.parametrize("format_name", ["pdf", "zip"])
def test_file_validation_checks_encryption_and_corruption(
    tmp_path, format_name, expected_password
):
    from nonebot_plugin_jmdownloader.infra.output_password import validate_output_file
    from nonebot_plugin_jmdownloader.models import OutputFormat

    output_format = OutputFormat(format_name)
    output = tmp_path / f"test.{format_name}"
    writer = write_pdf if format_name == "pdf" else write_zip
    writer(output, expected_password)

    assert validate_output_file(output, output_format, expected_password)
    assert not validate_output_file(output, output_format, "wrong")
    if expected_password is not None:
        assert not validate_output_file(output, output_format, None)

    output.write_bytes(b"invalid")
    assert not validate_output_file(output, output_format, expected_password)


async def test_current_output_is_reused_then_rebuilt_for_new_password(cache):
    from nonebot_plugin_jmdownloader.infra.output_password import validate_output_file
    from nonebot_plugin_jmdownloader.models import OutputFormat

    target = cache.output_dir / "41.zip"
    write_zip(target, "old")
    old = target.read_bytes()

    async def download():
        write_zip(target, "new")

    async with cache.usage():
        assert await cache.prepare(target, "41", "old", download)
        assert target.read_bytes() == old
        assert await cache.prepare(target, "41", "new", download)
        assert validate_output_file(target, OutputFormat.ZIP, "new")
        assert not validate_output_file(target, OutputFormat.ZIP, "old")


@pytest.mark.parametrize("bad_output", ["missing", "plaintext", "exception"])
async def test_failed_generation_leaves_no_output_and_can_retry(cache, bad_output):
    target = cache.output_dir / "41.zip"

    async def invalid_download():
        if bad_output != "missing":
            write_zip(target)
        if bad_output == "exception":
            raise OSError("downloader crashed")

    async def valid_download():
        write_zip(target, "secret")

    async with cache.usage():
        assert not await cache.prepare(target, "41", "secret", invalid_download)
        assert not target.exists()
        assert await cache.prepare(target, "41", "secret", valid_download)


async def test_same_path_generation_is_shared_and_different_paths_make_progress(cache):
    first_path = cache.output_dir / "41.zip"
    other_path = cache.output_dir / "42.zip"
    first_started = asyncio.Event()
    second_request = asyncio.Event()
    release_first = asyncio.Event()
    generated = []

    async def download_first():
        generated.append(first_path)
        first_started.set()
        await release_first.wait()
        write_zip(first_path)

    async def download_other():
        generated.append(other_path)
        write_zip(other_path)

    async def prepare_first():
        async with cache.usage():
            second_request.set()
            return await cache.prepare(first_path, "41", None, download_first)

    async def prepare_other():
        async with cache.usage():
            return await cache.prepare(other_path, "42", None, download_other)

    readers = [asyncio.create_task(prepare_first())]
    try:
        await asyncio.wait_for(first_started.wait(), timeout=3)
        second_request.clear()
        readers.append(asyncio.create_task(prepare_first()))
        await asyncio.wait_for(second_request.wait(), timeout=3)
        assert await asyncio.wait_for(prepare_other(), timeout=3)
    finally:
        release_first.set()
        assert await asyncio.wait_for(asyncio.gather(*readers), timeout=3) == [
            True
        ] * len(readers)

    assert generated == [first_path, other_path]
    assert first_path.is_file()
    assert other_path.is_file()


async def test_clear_waits_for_old_lease_and_blocks_new_lease(cache, monkeypatch):
    path = cache.output_dir / "leased.zip"
    write_zip(path)
    deleting = asyncio.Event()
    deletion_allowed = threading.Event()
    reader_attempted = asyncio.Event()
    reader_entered = asyncio.Event()
    clear_attempted = asyncio.Event()
    loop = asyncio.get_running_loop()
    real_remove_tree = shutil.rmtree

    def blocked_remove_tree(directory):
        loop.call_soon_threadsafe(deleting.set)
        if not deletion_allowed.wait(timeout=5):
            raise TimeoutError("test did not release cleanup")
        real_remove_tree(directory)

    monkeypatch.setattr(shutil, "rmtree", blocked_remove_tree)

    async def clear():
        clear_attempted.set()
        await cache.clear()

    async def new_reader():
        reader_attempted.set()
        async with cache.usage():
            reader_entered.set()
            assert not path.exists()

    tasks = []
    try:
        async with cache.usage():
            tasks.append(asyncio.create_task(clear()))
            await asyncio.wait_for(clear_attempted.wait(), timeout=3)
            assert not deleting.is_set()
            assert path.is_file()

        await asyncio.wait_for(deleting.wait(), timeout=3)
        tasks.append(asyncio.create_task(new_reader()))
        await asyncio.wait_for(reader_attempted.wait(), timeout=3)
        assert not reader_entered.is_set()
        assert path.is_file()
    finally:
        deletion_allowed.set()
        await asyncio.wait_for(asyncio.gather(*tasks), timeout=3)

    assert reader_entered.is_set()
    assert cache.output_dir.is_dir()
    assert list(cache.output_dir.iterdir()) == []
