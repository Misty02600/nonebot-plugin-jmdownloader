"""jm_service 单元测试。"""

from __future__ import annotations

import asyncio
import sys
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, cast

import httpx
import pikepdf
import pytest
import pyzipper
from jmcomic import JmAlbumDetail, JmModuleConfig, JmPhotoDetail

from nonebot_plugin_jmdownloader.core.enums import OutputFormat

jm_service_module = cast(
    Any, sys.modules["nonebot_plugin_jmdownloader.infra.jm_service"]
)
jm_option_module = cast(Any, sys.modules["nonebot_plugin_jmdownloader.infra.jm_option"])
output_password = cast(
    Any, sys.modules["nonebot_plugin_jmdownloader.infra.output_password"]
)
JMOptionContext = jm_option_module.JMOptionContext
JMService = jm_service_module.JMService
AvatarDownloadError = jm_service_module.AvatarDownloadError


class DummyLogger:
    def __init__(self):
        self.errors: list[str] = []
        self.exceptions: list[str] = []
        self.warnings: list[str] = []
        self.infos: list[str] = []
        self.debugs: list[str] = []

    def error(self, message: str):
        self.errors.append(message)

    def exception(self, message: str):
        self.exceptions.append(message)

    def info(self, message: str):
        self.infos.append(message)

    def warning(self, message: str):
        self.warnings.append(message)

    def debug(self, message: str):
        self.debugs.append(message)


def _plugin_kwargs(option, mode: str):
    hook = "after_photo" if mode == "photo" else "after_album"
    return option.plugins.get(hook)[0]["kwargs"]


def _write_pdf(path: Path, password: str | None) -> None:
    with pikepdf.new() as pdf:
        pdf.add_blank_page()
        if password is None:
            pdf.save(path)
        else:
            pdf.save(
                path,
                encryption=pikepdf.Encryption(user=password, owner=password),
            )


def _write_zip(path: Path, password: str | None) -> None:
    if password is None:
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("content.txt", b"content")
        return

    with pyzipper.AESZipFile(path, "w", pyzipper.ZIP_DEFLATED) as archive:
        archive.setencryption(pyzipper.WZ_AES, nbits=128)
        archive.setpassword(password.encode())
        archive.writestr("content.txt", b"content")


def _write_output(
    path: Path, output_format: OutputFormat, password: str | None
) -> None:
    if output_format == OutputFormat.PDF:
        _write_pdf(path, password)
    else:
        _write_zip(path, password)


class TestConstruction:
    def test_constructor_rejects_unsupported_output_format(self):
        config = JMOptionContext(
            cache_dir="cache",
            output_format=cast(Any, "rar"),
        )

        with pytest.raises(ValueError, match="不支持的输出格式"):
            JMService(config, logger=cast(Any, DummyLogger()))


class TestRequestOptionIsolation:
    @pytest.mark.asyncio
    async def test_concurrent_ids_use_isolated_passwords(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        captured: dict[str, str] = {}
        manifest_events: list[tuple[str, str]] = []

        class FakeDownloader:
            def __init__(self, option):
                self.option = option

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def begin_manifest(self, detail):
                manifest_events.append(("begin", str(detail.id)))

            def finish_manifest(self, detail):
                manifest_events.append(("finish", str(detail.id)))

            def raise_if_has_exception(self):
                manifest_events.append(("check", "ok"))

            def download_by_photo_detail(self, photo):
                time.sleep(0.02)
                captured[str(photo.id)] = _plugin_kwargs(self.option, "photo")[
                    "encrypt"
                ]["password"]

        monkeypatch.setattr(jm_service_module, "JmDownloader", FakeDownloader)
        service = JMService(
            JMOptionContext(
                cache_dir=str(tmp_path),
                output_format=OutputFormat.ZIP,
                zip_password="zip-{id}",
            ),
            logger=cast(Any, DummyLogger()),
        )
        photos = [type("Photo", (), {"id": value})() for value in ("123", "456")]

        await asyncio.gather(
            *(service.download_photo(cast(Any, photo)) for photo in photos)
        )

        assert captured == {"123": "zip-123", "456": "zip-456"}
        assert "encrypt" not in _plugin_kwargs(service._photo_option, "photo")
        assert ("begin", "123") in manifest_events
        assert ("finish", "123") in manifest_events
        assert ("begin", "456") in manifest_events
        assert ("finish", "456") in manifest_events


class TestDownloadAndManifest:
    @pytest.mark.asyncio
    async def test_download_photo_raises_when_client_init_fails(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        config = JMOptionContext(cache_dir="cache")
        option = jm_service_module.create_jm_option(config)

        def fail_build_client():
            raise OSError("network down")

        monkeypatch.setattr(option, "build_jm_client", fail_build_client)
        monkeypatch.setattr(
            jm_service_module,
            "create_jm_option",
            lambda _config, mode="photo": option,
        )
        service = JMService(config, logger=cast(Any, DummyLogger()))
        photo = type("Photo", (), {"id": "123"})()

        with pytest.raises(OSError, match="network down"):
            await service.download_photo(cast(Any, photo))

    @pytest.mark.asyncio
    async def test_download_album_does_not_mutate_shared_album_and_runs_manifest(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        captured: list[Any] = []
        captured_options: list[Any] = []
        lifecycle: list[str] = []

        class FakeDownloader:
            def __init__(self, option):
                self.option = option

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def begin_manifest(self, _detail):
                lifecycle.append("begin")

            def download_by_album_detail(self, album):
                lifecycle.append("download")
                captured.append(album)
                captured_options.append(self.option)

            def finish_manifest(self, _detail):
                lifecycle.append("finish")

            def raise_if_has_exception(self):
                lifecycle.append("check")

        monkeypatch.setattr(jm_service_module, "JmDownloader", FakeDownloader)
        service = JMService(
            JMOptionContext(cache_dir=str(tmp_path), pdf_password="{id}"),
            logger=cast(Any, DummyLogger()),
        )
        original_episodes = [
            ("1001", "1", "ep1"),
            ("1002", "2", "ep2"),
            ("1003", "3", "ep3"),
        ]
        album = type("Album", (), {"id": "123", "episode_list": original_episodes})()

        await service.download_album(cast(Any, album), [0, 2])

        assert lifecycle == ["begin", "download", "finish", "check"]
        assert album.episode_list == original_episodes
        assert captured[0] is not album
        assert captured[0].episode_list == [original_episodes[0], original_episodes[2]]
        assert captured[0].output_name == "album_123_ep_1_3"
        assert _plugin_kwargs(captured_options[0], "album")["encrypt"] == {
            "password": "123"
        }
        assert "encrypt" not in _plugin_kwargs(service._album_option, "album")

    @pytest.mark.asyncio
    async def test_partial_download_failure_discards_output_and_prevents_cache_poisoning(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        output = tmp_path / "123.pdf"

        class PartialFailDownloader:
            def __init__(self, option):
                self.option = option
                self.finished = False

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def begin_manifest(self, _detail):
                pass

            def download_by_photo_detail(self, _photo):
                # 模拟部分页失败后插件仍然输出了残缺 PDF
                _write_pdf(output, None)

            def finish_manifest(self, _detail):
                self.finished = True

            def raise_if_has_exception(self):
                raise RuntimeError("部分下载失败: 19/20 图片失败")

        monkeypatch.setattr(jm_service_module, "JmDownloader", PartialFailDownloader)
        logger = DummyLogger()
        service = JMService(
            JMOptionContext(cache_dir=str(tmp_path)),
            logger=cast(Any, logger),
        )
        photo = type("Photo", (), {"id": "123"})()

        result = await service.prepare_photo_file(cast(Any, photo))

        assert result is None
        assert not output.exists()
        assert logger.exceptions


class TestPrepareOutput:
    @pytest.mark.asyncio
    async def test_prepare_album_file_uses_album_id_and_selection_output_name(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        service = JMService(
            JMOptionContext(cache_dir=str(tmp_path), pdf_password="album-{id}"),
            logger=cast(Any, DummyLogger()),
        )
        album = type("Album", (), {"id": "123"})()

        async def fake_download(received_album, episodes=None):
            output = tmp_path / (
                f"{service.get_album_output_name(received_album, episodes)}.pdf"
            )
            _write_pdf(output, "album-123")

        monkeypatch.setattr(service, "download_album", fake_download)

        result = await service.prepare_album_file(cast(Any, album), [0, 1, 2])

        expected = tmp_path / "album_123_ep_1-3.pdf"
        assert result == (str(expected), ".pdf")
        assert output_password.validate_output_file(
            expected, OutputFormat.PDF, "album-123"
        )

    @pytest.mark.asyncio
    async def test_overlapping_photo_and_album_downloads_serialize_on_shared_photo_id(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        service = JMService(
            JMOptionContext(cache_dir=str(tmp_path)),
            logger=cast(Any, DummyLogger()),
        )
        active_on_1001 = 0
        max_active_on_1001 = 0

        async def fake_photo_download(photo):
            nonlocal active_on_1001, max_active_on_1001
            active_on_1001 += 1
            max_active_on_1001 = max(max_active_on_1001, active_on_1001)
            await asyncio.sleep(0.03)
            _write_pdf(tmp_path / f"{photo.id}.pdf", None)
            active_on_1001 -= 1

        async def fake_album_download(album, episodes=None):
            nonlocal active_on_1001, max_active_on_1001
            active_on_1001 += 1
            max_active_on_1001 = max(max_active_on_1001, active_on_1001)
            await asyncio.sleep(0.03)
            name = service.get_album_output_name(album, episodes)
            _write_pdf(tmp_path / f"{name}.pdf", None)
            active_on_1001 -= 1

        monkeypatch.setattr(service, "download_photo", fake_photo_download)
        monkeypatch.setattr(service, "download_album", fake_album_download)

        photo = type("Photo", (), {"id": "1001"})()
        album = type(
            "Album",
            (),
            {
                "id": "1000",
                "episode_list": [("1001", "1", "ep1"), ("1002", "2", "ep2")],
            },
        )()

        photo_res, album_res = await asyncio.gather(
            service.prepare_photo_file(cast(Any, photo)),
            service.prepare_album_file(cast(Any, album)),
        )

        assert photo_res == (str(tmp_path / "1001.pdf"), ".pdf")
        assert album_res == (str(tmp_path / "album_1000.pdf"), ".pdf")
        assert max_active_on_1001 == 1
        assert service._output_cache._photo_locks == {}

    @pytest.mark.asyncio
    @pytest.mark.parametrize("output_format", list(OutputFormat))
    async def test_valid_cache_is_reused(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        output_format: OutputFormat,
    ):
        password = "password-{id}"
        service = JMService(
            JMOptionContext(
                cache_dir=str(tmp_path),
                output_format=output_format,
                pdf_password=password,
                zip_password=password,
            ),
            logger=cast(Any, DummyLogger()),
        )
        photo = type("Photo", (), {"id": "123"})()
        calls = 0

        async def fake_download(_photo):
            nonlocal calls
            calls += 1
            _write_output(
                tmp_path / f"123{output_format.ext}", output_format, "password-123"
            )

        monkeypatch.setattr(service, "download_photo", fake_download)

        first = await service.prepare_photo_file(cast(Any, photo))
        second = await service.prepare_photo_file(cast(Any, photo))

        assert (
            first
            == second
            == (str(tmp_path / f"123{output_format.ext}"), output_format.ext)
        )
        assert calls == 1

    @pytest.mark.asyncio
    async def test_password_change_rebuilds_only_on_next_prepare(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        photo = type("Photo", (), {"id": "123"})()
        first_service = JMService(
            JMOptionContext(cache_dir=str(tmp_path), pdf_password="first"),
            logger=cast(Any, DummyLogger()),
        )

        async def first_download(_photo):
            _write_pdf(tmp_path / "123.pdf", "first")

        monkeypatch.setattr(first_service, "download_photo", first_download)
        await first_service.prepare_photo_file(cast(Any, photo))

        second_service = JMService(
            JMOptionContext(cache_dir=str(tmp_path), pdf_password="second"),
            logger=cast(Any, DummyLogger()),
        )
        calls = 0

        async def second_download(_photo):
            nonlocal calls
            calls += 1
            _write_pdf(tmp_path / "123.pdf", "second")

        monkeypatch.setattr(second_service, "download_photo", second_download)

        assert output_password.validate_output_file(
            tmp_path / "123.pdf", OutputFormat.PDF, "first"
        )
        result = await second_service.prepare_photo_file(cast(Any, photo))

        assert result == (str(tmp_path / "123.pdf"), ".pdf")
        assert calls == 1
        assert output_password.validate_output_file(
            tmp_path / "123.pdf", OutputFormat.PDF, "second"
        )

    @pytest.mark.asyncio
    async def test_invalid_cached_file_is_regenerated(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        service = JMService(
            JMOptionContext(cache_dir=str(tmp_path), pdf_password="{id}"),
            logger=cast(Any, DummyLogger()),
        )
        photo = type("Photo", (), {"id": "123"})()
        output = tmp_path / "123.pdf"
        _write_pdf(output, None)
        calls = 0

        async def fake_download(_photo):
            nonlocal calls
            calls += 1
            _write_pdf(output, "123")

        monkeypatch.setattr(service, "download_photo", fake_download)

        result = await service.prepare_photo_file(cast(Any, photo))

        assert result == (str(output), ".pdf")
        assert calls == 1
        assert output_password.validate_output_file(output, OutputFormat.PDF, "123")

    @pytest.mark.asyncio
    async def test_existing_valid_output_is_reused(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        service = JMService(
            JMOptionContext(cache_dir=str(tmp_path)),
            logger=cast(Any, DummyLogger()),
        )
        photo = type("Photo", (), {"id": "123"})()
        output = tmp_path / "123.pdf"
        _write_pdf(output, None)
        calls = 0

        async def fake_download(_photo):
            nonlocal calls
            calls += 1
            _write_pdf(output, None)

        monkeypatch.setattr(service, "download_photo", fake_download)

        result = await service.prepare_photo_file(cast(Any, photo))

        assert result == (str(output), ".pdf")
        assert calls == 0

    @pytest.mark.asyncio
    async def test_missing_output_after_download_returns_none(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        logger = DummyLogger()
        service = JMService(
            JMOptionContext(cache_dir=str(tmp_path)),
            logger=cast(Any, logger),
        )
        photo = type("Photo", (), {"id": "123"})()

        async def fake_download(_photo):
            pass

        monkeypatch.setattr(service, "download_photo", fake_download)

        result = await service.prepare_photo_file(cast(Any, photo))

        assert result is None
        assert logger.errors

    @pytest.mark.asyncio
    async def test_plaintext_output_is_rejected_when_password_is_required(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        logger = DummyLogger()
        service = JMService(
            JMOptionContext(cache_dir=str(tmp_path), pdf_password="{id}"),
            logger=cast(Any, logger),
        )
        photo = type("Photo", (), {"id": "123"})()
        output = tmp_path / "123.pdf"

        async def fake_download(_photo):
            _write_pdf(output, None)

        monkeypatch.setattr(service, "download_photo", fake_download)

        result = await service.prepare_photo_file(cast(Any, photo))

        assert result is None
        assert not output.exists()
        assert logger.errors

    @pytest.mark.asyncio
    async def test_same_output_concurrency_downloads_once(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        service = JMService(
            JMOptionContext(cache_dir=str(tmp_path)),
            logger=cast(Any, DummyLogger()),
        )
        photo = type("Photo", (), {"id": "123"})()
        calls = 0

        async def fake_download(_photo):
            nonlocal calls
            calls += 1
            await asyncio.sleep(0.03)
            _write_pdf(tmp_path / "123.pdf", None)

        monkeypatch.setattr(service, "download_photo", fake_download)

        first, second = await asyncio.gather(
            service.prepare_photo_file(cast(Any, photo)),
            service.prepare_photo_file(cast(Any, photo)),
        )

        assert first == second == (str(tmp_path / "123.pdf"), ".pdf")
        assert calls == 1
        assert service._output_cache._output_locks == {}

    @pytest.mark.asyncio
    async def test_different_outputs_can_prepare_concurrently(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        service = JMService(
            JMOptionContext(cache_dir=str(tmp_path)),
            logger=cast(Any, DummyLogger()),
        )
        active = 0
        max_active = 0

        async def fake_download(photo):
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            await asyncio.sleep(0.03)
            _write_pdf(tmp_path / f"{photo.id}.pdf", None)
            active -= 1

        monkeypatch.setattr(service, "download_photo", fake_download)
        photos = [type("Photo", (), {"id": value})() for value in ("123", "456")]

        await asyncio.gather(
            *(service.prepare_photo_file(cast(Any, photo)) for photo in photos)
        )

        assert max_active == 2
        assert service._output_cache._output_locks == {}

    @pytest.mark.asyncio
    @pytest.mark.parametrize("password_template", [None, "{id}"])
    async def test_modify_md5_copy_preserves_password_and_ephemeral_cleanup(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        password_template: str | None,
    ):
        service = JMService(
            JMOptionContext(
                cache_dir=str(tmp_path),
                pdf_password=password_template,
                modify_md5=True,
            ),
            logger=cast(Any, DummyLogger()),
        )
        photo = type("Photo", (), {"id": "123"})()
        password = "123" if password_template else None

        async def fake_download(_photo):
            _write_pdf(tmp_path / "123.pdf", password)

        monkeypatch.setattr(service, "download_photo", fake_download)

        result = await service.prepare_photo_file(cast(Any, photo))

        assert result is not None
        modified_path, ext = result
        assert ext == ".pdf"
        modified_file = tmp_path / Path(modified_path).name
        assert modified_file == Path(modified_path)
        assert modified_file != tmp_path / "123.pdf"
        assert output_password.validate_output_file(
            modified_path, OutputFormat.PDF, password
        )

        # cleanup_ephemeral_output 仅删除临时 MD5 副本，绝不删除标准缓存或目录外文件
        canonical_sel = tmp_path / "album_123_sel_deadbeef.pdf"
        _write_pdf(canonical_sel, None)
        outside = tmp_path.parent / "123_md5_deadbeef.pdf"
        _write_pdf(outside, None)
        try:
            service.cleanup_ephemeral_output(modified_path)
            service.cleanup_ephemeral_output(str(tmp_path / "123.pdf"))
            service.cleanup_ephemeral_output(str(canonical_sel))
            service.cleanup_ephemeral_output(str(outside))

            assert not modified_file.exists()
            assert (tmp_path / "123.pdf").exists()
            assert canonical_sel.exists()
            assert outside.exists()
        finally:
            outside.unlink(missing_ok=True)


class TestAsyncClientAndLogin:
    @pytest.mark.asyncio
    async def test_client_resolution_never_runs_on_main_event_loop_thread(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        main_thread_id = threading.get_ident()
        call_threads: list[int] = []

        class FakeClient:
            def get_photo_detail(self, photo_id: str):
                return {"photo": photo_id}

            def get_album_detail(self, album_id: str):
                return {"album": album_id}

            def search_site(self, search_query: str, page: int = 1):
                return {"query": search_query, "page": page}

        fake_client = FakeClient()
        service = JMService(
            JMOptionContext(cache_dir=str(tmp_path)),
            logger=cast(Any, DummyLogger()),
        )

        def tracked_get_client():
            call_threads.append(threading.get_ident())
            return fake_client

        monkeypatch.setattr(service, "_get_client", tracked_get_client)

        assert await service.get_photo("123") == {"photo": "123"}
        assert await service.get_album("456") == {"album": "456"}
        assert await service.search("test", page=2) == {"query": "test", "page": 2}
        assert len(call_threads) == 3
        assert all(tid != main_thread_id for tid in call_threads)

    @pytest.mark.asyncio
    async def test_login_if_configured_runs_in_worker_thread_and_syncs_cookies(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        main_thread_id = threading.get_ident()
        login_calls: list[tuple[str, str, int]] = []

        class FakeClient:
            def __init__(self):
                self._data: dict[str, Any] = {"cookies": {}}

            def login(self, username: str, password: str):
                login_calls.append((username, password, threading.get_ident()))
                self._data["cookies"] = {"AVS": "session-token"}

            def __getitem__(self, key: str):
                return self._data[key]

            def __setitem__(self, key: str, value: Any):
                self._data[key] = value

        photo_client = FakeClient()
        album_client = FakeClient()
        logger = DummyLogger()
        service = JMService(
            JMOptionContext(
                cache_dir=str(tmp_path),
                username="alice",
                password="${LITERAL_SECRET}",
            ),
            logger=cast(Any, logger),
        )
        monkeypatch.setattr(
            service._photo_option, "build_jm_client", lambda: photo_client
        )
        monkeypatch.setattr(
            service._album_option, "build_jm_client", lambda: album_client
        )

        assert await service.login_if_configured() is True
        assert len(login_calls) == 1
        assert login_calls[0][0] == "alice"
        assert login_calls[0][1] == "${LITERAL_SECRET}"
        assert login_calls[0][2] != main_thread_id
        assert album_client["cookies"] == {"AVS": "session-token"}

    @pytest.mark.asyncio
    async def test_login_if_configured_skips_when_unconfigured_and_handles_failure(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        unconfigured = JMService(
            JMOptionContext(cache_dir=str(tmp_path)),
            logger=cast(Any, DummyLogger()),
        )
        assert await unconfigured.login_if_configured() is False

        logger = DummyLogger()
        failing = JMService(
            JMOptionContext(
                cache_dir=str(tmp_path), username="alice", password="wrong"
            ),
            logger=cast(Any, logger),
        )

        class BrokenClient:
            def login(self, _u: str, _p: str):
                raise RuntimeError("bad credentials")

        monkeypatch.setattr(failing, "_get_client", lambda: BrokenClient())

        assert await failing.login_if_configured() is False
        assert logger.warnings


class TestSecurityValidationAndAvatar:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("bad_id", ["../secret", "/etc/passwd", "123\n", "٢", ""])
    async def test_invalid_ids_are_rejected(self, tmp_path: Path, bad_id: str):
        service = JMService(
            JMOptionContext(cache_dir=str(tmp_path)),
            logger=cast(Any, DummyLogger()),
        )

        with pytest.raises(ValueError, match="无效"):
            await service.get_photo(bad_id)
        with pytest.raises(ValueError, match="无效"):
            await service.get_album(bad_id)
        with pytest.raises(ValueError, match="无效"):
            await service.prepare_photo_file(cast(Any, type("P", (), {"id": bad_id})()))
        with pytest.raises(ValueError, match="无效"):
            await service.prepare_album_file(cast(Any, type("A", (), {"id": bad_id})()))
        with pytest.raises(ValueError, match="无效"):
            await service.download_avatar(bad_id)

    @pytest.mark.asyncio
    async def test_download_avatar_validates_content_type_size_and_reuses_client(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(
            JmModuleConfig,
            "DOMAIN_IMAGE_LIST",
            ["bad-html.example", "too-big.example", "good.example"],
        )

        def handler(request: httpx.Request) -> httpx.Response:
            host = request.url.host
            if host == "bad-html.example":
                return httpx.Response(
                    200,
                    headers={"content-type": "text/html; charset=utf-8"},
                    content=b"<html>" + b"x" * 2048 + b"</html>",
                )
            if host == "too-big.example":
                return httpx.Response(
                    200,
                    headers={"content-type": "image/jpeg"},
                    content=b"\xff\xd8"
                    + b"a" * (jm_service_module._AVATAR_MAX_BYTES + 10),
                )
            return httpx.Response(
                200,
                headers={"content-type": "image/jpeg"},
                content=b"\xff\xd8" + b"b" * 2048,
            )

        service = JMService(
            JMOptionContext(cache_dir=str(tmp_path)),
            logger=cast(Any, DummyLogger()),
        )
        shared_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        service._http_client = shared_client

        try:
            avatar = await service.download_avatar("123456")
            assert len(avatar.getvalue()) == 2050
            assert service._http_client is shared_client
        finally:
            await service.aclose()

        assert shared_client.is_closed

    @pytest.mark.asyncio
    async def test_download_avatar_raises_when_all_domains_return_non_image(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(JmModuleConfig, "DOMAIN_IMAGE_LIST", ["waf.example"])

        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                headers={"content-type": "text/html"},
                content=b"<html>blocked</html>" * 200,
            )

        service = JMService(
            JMOptionContext(cache_dir=str(tmp_path)),
            logger=cast(Any, DummyLogger()),
        )
        service._http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

        try:
            with pytest.raises(AvatarDownloadError):
                await service.download_avatar("123456")
        finally:
            await service.aclose()

    @pytest.mark.parametrize(
        ("proxies", "expected"),
        [
            ("system", (None, True)),
            ("", (None, False)),
            ("none", (None, False)),
            ("clash", ("http://127.0.0.1:7890", False)),
            ("v2ray", ("http://127.0.0.1:10809", False)),
            ("127.0.0.1:8080", ("http://127.0.0.1:8080", False)),
            ("http://proxy.local:3128", ("http://proxy.local:3128", False)),
        ],
    )
    def test_resolve_httpx_proxy(self, proxies: str, expected: tuple[str | None, bool]):
        assert jm_service_module._resolve_httpx_proxy(proxies) == expected


class TestFormattingAndCacheClear:
    def test_format_photo_info_uses_one_based_album_index_directly(self):
        photo = type(
            "Photo",
            (),
            {
                "id": "1001",
                "title": "测试章节",
                "author": "作者A",
                "tags": ["tag1", "tag2"],
                "album_index": 1,
            },
        )()
        album = type(
            "Album",
            (),
            {
                "id": "1000",
                "episode_list": [("1001", "1", "ep1"), ("1002", "2", "ep2")],
            },
        )()

        formatted = JMService.format_photo_info(cast(Any, photo), cast(Any, album))

        assert "📚 第1话 | jm1000 (共2话)" in formatted

    def test_episode_selection_hash_normalizes_order_and_duplicates(self):
        long_a = [i * 2 for i in range(30)]
        long_b = [*reversed(long_a), long_a[0], long_a[5]]

        name_a = jm_service_module.build_album_output_name("123", long_a)
        name_b = jm_service_module.build_album_output_name("123", long_b)

        assert name_a.startswith("album_123_sel_")
        assert name_a == name_b

    @pytest.mark.asyncio
    async def test_clear_cache_clears_jm_entity_lru_caches(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        cleared: list[str] = []

        class DummyGetIndex:
            def __init__(self, label: str):
                self._label = label

            def cache_clear(self) -> None:
                cleared.append(self._label)

        monkeypatch.setattr(JmAlbumDetail, "getindex", DummyGetIndex("album"))
        monkeypatch.setattr(JmPhotoDetail, "getindex", DummyGetIndex("photo"))
        service = JMService(
            JMOptionContext(cache_dir=str(tmp_path)),
            logger=cast(Any, DummyLogger()),
        )

        await service.clear_cache()

        assert cleared == ["album", "photo"]


class TestWarmup:
    @pytest.mark.asyncio
    async def test_warmup_reports_failure(self, monkeypatch: pytest.MonkeyPatch):
        service = JMService(
            JMOptionContext(cache_dir="cache"),
            logger=cast(Any, logger := DummyLogger()),
        )

        def fail_client():
            raise OSError("network down")

        monkeypatch.setattr(service, "_get_client", fail_client)

        assert await service.warmup() is False
        assert logger.exceptions == []
