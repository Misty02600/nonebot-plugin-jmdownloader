"""章节选择、密码请求隔离和实际输出准备。"""

import asyncio
import threading
from pathlib import Path

import pikepdf
import pytest
from pydantic import ValidationError

from .fake import album_detail, photo_detail, write_pdf, write_zip


@pytest.mark.parametrize(
    ("text", "indices"),
    [("1", [0]), ("3,1-2,2, 4", [0, 1, 2, 3]), (" 2-4 ", [1, 2, 3])],
)
def test_parse_sorted_distinct_episode_selection(text, indices):
    from nonebot_plugin_jmdownloader.services.download import parse_episode_selection

    assert parse_episode_selection(text, 4) == indices


@pytest.mark.parametrize(
    "text", ["", "0", "5", "2-1", "0-2", "1-5", "1,,2", "1-2-3", "a"]
)
def test_rejects_invalid_episode_selection(text):
    from nonebot_plugin_jmdownloader.services.download import parse_episode_selection

    with pytest.raises(ValueError, match=r"章节|范围"):
        parse_episode_selection(text, 4)


@pytest.mark.parametrize(
    ("template", "content_id", "expected"),
    [
        (None, 123, None),
        ("", 123, None),
        ("{id}-{id}", 7, "7-7"),
        (" {id}-{other} ", "42", " 42-{other} "),
    ],
)
def test_resolve_password_template(template, content_id, expected):
    from nonebot_plugin_jmdownloader.infra.output_password import (
        resolve_output_password,
    )

    assert resolve_output_password(template, content_id) == expected


def test_config_keeps_legacy_mode_and_password_coercion():
    from nonebot_plugin_jmdownloader.config import PluginConfig
    from nonebot_plugin_jmdownloader.models import GroupListMode

    config = PluginConfig.model_validate(
        {
            "jmcomic_allow_groups": True,
            "jmcomic_zip_password": 123,
            "jmcomic_pdf_password": "",
        }
    )
    assert config.jmcomic_group_list_mode is GroupListMode.WHITELIST
    assert config.jmcomic_zip_password == "123"
    assert config.jmcomic_pdf_password is None

    with pytest.raises(ValidationError, match="jmcomic_results_per_page"):
        PluginConfig(jmcomic_results_per_page=0)


@pytest.fixture
def create_service(tmp_path):
    from nonebot_plugin_jmdownloader.infra.jm_client import JmClient
    from nonebot_plugin_jmdownloader.infra.jm_option import JMOptionContext
    from nonebot_plugin_jmdownloader.infra.output_cache import OutputCache
    from nonebot_plugin_jmdownloader.models import OutputFormat
    from nonebot_plugin_jmdownloader.services.download import DownloadService

    def create(format_name, *, pdf_password=None, zip_password=None, modify_md5=False):
        output_format = OutputFormat(format_name)
        client = JmClient(JMOptionContext(tmp_path, output_format))
        cache = OutputCache(tmp_path, output_format)
        return (
            client,
            cache,
            DownloadService(
                client,
                cache,
                output_format,
                pdf_password_template=pdf_password,
                zip_password_template=zip_password,
                modify_md5=modify_md5,
            ),
        )

    return create


async def test_concurrent_downloads_use_each_own_sdk_password(
    tmp_path, create_service, monkeypatch
):
    from nonebot_plugin_jmdownloader.infra import jm_client
    from nonebot_plugin_jmdownloader.infra.output_password import validate_output_file
    from nonebot_plugin_jmdownloader.models import OutputFormat

    downloader_barrier = threading.Barrier(2, timeout=5)

    class FakeDownloader:
        def __init__(self, option):
            self.option = option

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def download_by_photo_detail(self, photo):
            downloader_barrier.wait()
            kwargs = self.option.plugins.get("after_photo")[0]["kwargs"]
            assert kwargs["delete_original_file"] is False
            write_zip(tmp_path / f"{photo.id}.zip", kwargs["encrypt"]["password"])

    monkeypatch.setattr(jm_client, "JmDownloader", FakeDownloader)
    _, cache, service = create_service(
        "zip", pdf_password="pdf-{id}", zip_password="zip-{id}"
    )

    async def prepare(content_id):
        async with cache.usage():
            return await service.prepare_photo_file(photo_detail(content_id))

    ids = ["41", "42"]
    outputs = await asyncio.gather(*(prepare(content_id) for content_id in ids))
    for content_id, output in zip(ids, outputs, strict=True):
        assert output is not None
        path, ext = output
        assert ext == ".zip"
        assert validate_output_file(Path(path), OutputFormat.ZIP, f"zip-{content_id}")


async def test_album_selection_keeps_sdk_original_and_uses_album_password(
    tmp_path, create_service, monkeypatch
):
    from nonebot_plugin_jmdownloader.infra import jm_client

    emitted = []

    class FakeDownloader:
        def __init__(self, option):
            self.option = option

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def download_by_album_detail(self, album):
            kwargs = self.option.plugins.get("after_album")[0]["kwargs"]
            assert kwargs["filename_rule"] == "{Aoutput_name}"
            emitted.extend(episode[0] for episode in album.episode_list)
            write_pdf(
                tmp_path / f"{album.output_name}.pdf", kwargs["encrypt"]["password"]
            )

    monkeypatch.setattr(jm_client, "JmDownloader", FakeDownloader)
    _, cache, service = create_service(
        "pdf", pdf_password="album-{id}", zip_password="zip-{id}"
    )
    album = album_detail("51")

    async with cache.usage():
        result = await service.prepare_album_file(album, [0, 2])

    output = tmp_path / "album_51_ep_1_3.pdf"
    assert result == (str(output), ".pdf")
    assert emitted == ["41", "43"]
    assert [episode[0] for episode in album.episode_list] == ["41", "42", "43"]
    with pikepdf.open(output, password="album-51") as pdf:
        assert len(pdf.pages) == 1


async def test_md5_copy_keeps_password_and_leaves_stable_output(
    tmp_path, create_service, monkeypatch
):
    client, cache, service = create_service(
        "pdf", pdf_password="pdf-{id}", modify_md5=True
    )

    async def download(self, photo, password):
        write_pdf(tmp_path / f"{photo.id}.pdf", password)

    monkeypatch.setattr(type(client), "download_photo", download)
    stable = tmp_path / "41.pdf"

    async with cache.usage():
        result = await service.prepare_photo_file(photo_detail("41"))

    assert result is not None
    output, ext = result
    assert ext == ".pdf"
    copied = Path(output)
    assert copied != stable
    copied_bytes, stable_bytes = await asyncio.gather(
        asyncio.to_thread(copied.read_bytes), asyncio.to_thread(stable.read_bytes)
    )
    assert copied_bytes != stable_bytes
    with pikepdf.open(copied, password="pdf-41") as pdf:
        assert len(pdf.pages) == 1
