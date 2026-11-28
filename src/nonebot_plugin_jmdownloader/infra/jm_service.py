"""JM API 服务

封装 jmcomic 库的操作，提供统一的异步接口。
"""

from __future__ import annotations

import asyncio
import hashlib
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from copy import copy
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import httpx
from jmcomic import (
    JmAlbumDetail,
    JmcomicClient,
    JmDownloader,
    JmModuleConfig,
    JmPhotoDetail,
)

from ..core.enums import OutputFormat
from .jm_option import (
    DownloadMode,
    JMOptionContext,
    copy_option_with_password,
    create_jm_option,
)
from .output_cache import OutputCache
from .output_password import resolve_output_password, validate_output_file
from .pdf_utils import is_ephemeral_md5_pdf_path, prepare_pdf_with_unique_md5

if TYPE_CHECKING:
    from loguru import Logger

_AVATAR_TIMEOUT_SECONDS = 15.0
_AVATAR_MIN_BYTES = 1024
_AVATAR_MAX_BYTES = 5 * 1024 * 1024
_NAMED_PROXIES: dict[str, str] = {
    "clash": "http://127.0.0.1:7890",
    "v2ray": "http://127.0.0.1:10809",
    "fiddler": "http://127.0.0.1:8888",
}


class AvatarDownloadError(Exception):
    description = "下载本子封面失败"


def _validate_numeric_id(value: str | int, label: str = "ID") -> str:
    """严格校验 ID 为非空 ASCII 数字字符串，防止路径穿越和 URL 注入。"""
    if isinstance(value, bool):
        raise ValueError(f"无效的 {label}: {value!r}")
    text = str(value)
    if not text or not (text.isascii() and text.isdigit()):
        raise ValueError(f"无效的 {label}: {value!r}")
    return text


def _resolve_httpx_proxy(proxies: str | None) -> tuple[str | None, bool]:
    """将 JMOptionContext.proxies 配置映射为 httpx (proxy, trust_env) 参数。"""
    raw = (proxies or "").strip()
    lowered = raw.lower()
    if lowered == "system":
        return None, True
    if lowered in ("", "none", "null"):
        return None, False
    if any(ch.isspace() for ch in raw):
        raise ValueError(f"非法的代理配置: {proxies!r}")
    if lowered in _NAMED_PROXIES:
        return _NAMED_PROXIES[lowered], False
    if "://" in raw:
        return raw, False
    return f"http://{raw}", False


def _format_episode_selection_for_filename(episodes: list[int]) -> str:
    """将章节索引压缩为适合文件名的表达形式。"""
    if not episodes:
        return "all"

    normalized = sorted(set(episodes))
    display = [episode + 1 for episode in normalized]
    chunks: list[str] = []
    start = prev = display[0]

    for current in display[1:]:
        if current == prev + 1:
            prev = current
            continue

        chunks.append(str(start) if start == prev else f"{start}-{prev}")
        start = prev = current

    chunks.append(str(start) if start == prev else f"{start}-{prev}")
    selection = "_".join(chunks)
    if len(selection) <= 40:
        return f"ep_{selection}"

    digest = hashlib.md5(
        ",".join(str(index) for index in normalized).encode(),
        usedforsecurity=False,
    ).hexdigest()[:8]
    return f"sel_{digest}"


def build_album_output_name(
    album_id: str | int, episodes: list[int] | None = None
) -> str:
    """构建本子集输出文件名（不含扩展名）。"""
    validated_id = _validate_numeric_id(album_id, "album_id")
    base_name = f"album_{validated_id}"
    if episodes is None:
        return base_name
    return f"{base_name}_{_format_episode_selection_for_filename(episodes)}"


def _extract_album_photo_ids(
    album: JmAlbumDetail,
    album_id: str,
    episodes: list[int] | None = None,
) -> list[str]:
    """提取本子集下载涉及的章节 ID，用于章节级并发隔离。"""
    episode_list = getattr(album, "episode_list", None)
    if not episode_list:
        return [album_id]

    selected = (
        [episode_list[i] for i in episodes]
        if episodes is not None
        else list(episode_list)
    )
    photo_ids: list[str] = []
    for entry in selected:
        candidate: str | int | None = None
        if isinstance(entry, (tuple, list)):
            if entry:
                candidate = entry[0]
        else:
            candidate = getattr(entry, "id", None)
        if candidate is not None:
            photo_ids.append(_validate_numeric_id(candidate, "photo_id"))

    return photo_ids or [album_id]


class JMService:
    """封装 JM 客户端操作，提供统一的异步接口。"""

    def __init__(self, config: JMOptionContext, logger: Logger):
        self._config = config
        self._photo_option = create_jm_option(config, mode="photo")
        self._album_option = create_jm_option(config, mode="album")
        self._logger = logger
        self._client_lock = threading.Lock()
        self._http_client: httpx.AsyncClient | None = None
        self._output_cache = OutputCache(
            self._photo_option.dir_rule.base_dir,
            config.output_format,
            logger,
        )

    async def warmup(self) -> bool:
        """异步预热 JM 客户端（可选）。"""

        def _sync_warmup() -> None:
            self._get_client()
            with self._client_lock:
                self._album_option.build_jm_client()

        try:
            self._logger.info("正在预热JM客户端...")
            await asyncio.to_thread(_sync_warmup)
        except Exception as e:
            self._logger.warning(f"JM客户端预热失败: {e}")
            return False
        else:
            self._logger.info("JM客户端预热成功")
            return True

    async def login_if_configured(self) -> bool:
        """若配置了账号密码，在线程中执行登录并同步 cookies。"""
        username = self._config.username
        password = self._config.password
        if not username or not password:
            return False

        def _sync_login() -> None:
            client = self._get_client()
            client.login(username, password)
            cookies: dict[str, Any] | None = None
            try:
                raw_cookies = client["cookies"]
                if raw_cookies:
                    cookies = dict(raw_cookies)
            except (KeyError, TypeError):
                cookies = None

            if cookies:
                with self._client_lock:
                    self._photo_option.update_cookies(cookies)
                    self._album_option.update_cookies(cookies)
                    album_client = self._album_option.build_jm_client()
                    if album_client is not client:
                        album_client["cookies"] = dict(cookies)

        try:
            await asyncio.to_thread(_sync_login)
        except Exception as e:
            self._logger.warning(f"JM账号登录失败: {e}")
            return False
        else:
            self._logger.info("JM账号登录成功")
            return True

    def _get_client(self) -> JmcomicClient:
        with self._client_lock:
            return self._photo_option.build_jm_client()

    def _get_http_client(self) -> httpx.AsyncClient:
        if self._http_client is not None and not self._http_client.is_closed:
            return self._http_client

        proxy: str | None = None
        trust_env = False
        try:
            proxy, trust_env = _resolve_httpx_proxy(self._config.proxies)
            self._http_client = httpx.AsyncClient(
                proxy=proxy,
                trust_env=trust_env,
                timeout=httpx.Timeout(_AVATAR_TIMEOUT_SECONDS),
                follow_redirects=True,
            )
        except Exception as e:
            self._logger.warning(
                f"封面下载代理配置无效 ({self._config.proxies!r})，回退为直连: {e}"
            )
            self._http_client = httpx.AsyncClient(
                proxy=None,
                trust_env=False,
                timeout=httpx.Timeout(_AVATAR_TIMEOUT_SECONDS),
                follow_redirects=True,
            )
        return self._http_client

    async def aclose(self) -> None:
        """关闭共享异步 HTTP 客户端。"""
        if self._http_client is not None and not self._http_client.is_closed:
            await self._http_client.aclose()
        self._http_client = None

    @property
    def output_dir(self) -> Path:
        return self._output_cache.output_dir

    def _build_safe_output_path(self, filename: str) -> Path:
        """构造输出路径并确保严格位于缓存目录内。"""
        output_path = self.output_dir / filename
        base_dir = self.output_dir.resolve()
        resolved = output_path.resolve()
        if resolved == base_dir or not resolved.is_relative_to(base_dir):
            raise ValueError(f"输出路径超出缓存目录范围: {output_path}")
        return output_path

    @asynccontextmanager
    async def cache_usage(self) -> AsyncIterator[None]:
        """持有缓存共享租约，保护准备产物到外部消费完成的完整区间。

        Note:
            当前 handler 在最外层获取一次，以便让租约范围清晰覆盖准备和上传。不要在
            持有读锁时调用需要写锁的 `clear_cache()`，依赖会拒绝读锁升级。
        """
        async with self._output_cache.usage():
            yield

    async def clear_cache(self) -> None:
        """等待缓存使用者退出后，在线程中独占清理缓存目录并释放实体缓存。"""
        await self._output_cache.clear()
        for detail_cls in (JmAlbumDetail, JmPhotoDetail):
            getindex = getattr(detail_cls, "getindex", None)
            cache_clear = getattr(getindex, "cache_clear", None)
            if callable(cache_clear):
                cache_clear()

    def cleanup_ephemeral_output(self, file_path: str) -> None:
        """安全删除本次下载产生的临时 MD5 副本，绝不删除标准缓存文件。"""
        if (
            not self._config.modify_md5
            or self._config.output_format != OutputFormat.PDF
        ):
            return
        base_dir = self.output_dir.resolve()
        target = Path(file_path).resolve()
        if target == base_dir or not target.is_relative_to(base_dir):
            return
        if not is_ephemeral_md5_pdf_path(target):
            return
        try:
            target.unlink(missing_ok=True)
        except OSError:
            self._logger.warning(f"清理临时 MD5 副本失败: {target}")

    def get_album_output_name(
        self, album: JmAlbumDetail, episodes: list[int] | None = None
    ) -> str:
        """返回本子集输出文件名（不含扩展名）。"""
        return build_album_output_name(album.id, episodes)

    async def get_photo(self, photo_id: str) -> JmPhotoDetail:
        """异步获取本子信息。

        Raises:
            MissingAlbumPhotoException: 当 photo 不存在时
            ValueError: 当 photo_id 非合法数字 ID 时
        """
        validated_id = _validate_numeric_id(photo_id, "photo_id")
        return await asyncio.to_thread(
            lambda: self._get_client().get_photo_detail(validated_id)
        )

    async def get_album(self, album_id: str) -> JmAlbumDetail:
        """异步获取本子集信息。

        Raises:
            MissingAlbumPhotoException: 当 album 不存在时
            ValueError: 当 album_id 非合法数字 ID 时
        """
        validated_id = _validate_numeric_id(album_id, "album_id")
        return await asyncio.to_thread(
            lambda: self._get_client().get_album_detail(validated_id)
        )

    async def get_album_from_photo(self, photo: JmPhotoDetail) -> JmAlbumDetail:
        """从 Photo 获取所属 Album。"""
        return await self.get_album(photo.album_id)

    def _resolve_password(self, content_id: str | int) -> str | None:
        template = (
            self._config.pdf_password
            if self._config.output_format == OutputFormat.PDF
            else self._config.zip_password
        )
        return resolve_output_password(template, content_id)

    def _create_request_downloader(
        self, mode: DownloadMode, password: str | None
    ) -> JmDownloader:
        base_option = self._photo_option if mode == "photo" else self._album_option
        request_option = copy_option_with_password(
            base_option, mode, self._config.output_format, password
        )
        with self._client_lock:
            downloader = JmDownloader(base_option)
        downloader.option = request_option
        return downloader

    async def download_photo(self, photo: JmPhotoDetail) -> None:
        """异步下载本子。"""
        photo_id = _validate_numeric_id(photo.id, "photo_id")
        password = self._resolve_password(photo_id)

        def _sync() -> None:
            downloader = self._create_request_downloader("photo", password)
            with downloader as dler:
                dler.begin_manifest(photo)
                try:
                    dler.download_by_photo_detail(photo)
                finally:
                    dler.finish_manifest(photo)
                dler.raise_if_has_exception()

        await asyncio.to_thread(_sync)

    async def download_album(
        self, album: JmAlbumDetail, episodes: list[int] | None = None
    ) -> None:
        """异步下载本子集。

        episodes: 从0开始的章节索引列表，None 表示全部。
        """
        album_id = _validate_numeric_id(album.id, "album_id")
        _extract_album_photo_ids(album, album_id, episodes)
        password = self._resolve_password(album_id)
        album_for_download = copy(album)
        cast(Any, album_for_download).output_name = self.get_album_output_name(
            album, episodes
        )
        if episodes is not None:
            album_for_download.episode_list = [album.episode_list[i] for i in episodes]

        def _sync() -> None:
            downloader = self._create_request_downloader("album", password)
            with downloader as dler:
                dler.begin_manifest(album_for_download)
                try:
                    dler.download_by_album_detail(album_for_download)
                finally:
                    dler.finish_manifest(album_for_download)
                dler.raise_if_has_exception()

        await asyncio.to_thread(_sync)

    async def _prepare_output(
        self,
        *,
        output_name: str,
        content_id: str,
        photo_ids: list[str],
        download: Callable[[], Awaitable[None]],
    ) -> tuple[str, str] | None:
        fmt = self._config.output_format
        ext = fmt.ext
        file_path = self._build_safe_output_path(f"{output_name}{ext}")
        password = self._resolve_password(content_id)

        if fmt == OutputFormat.PDF and self._config.modify_md5:

            async def _create_ephemeral_copy(
                base_path: Path,
            ) -> tuple[str, str] | None:
                modified_path = await prepare_pdf_with_unique_md5(
                    str(base_path), str(self.output_dir), output_name
                )
                if modified_path is None:
                    return None
                is_valid = await asyncio.to_thread(
                    validate_output_file, modified_path, fmt, password
                )
                if not is_valid:
                    await asyncio.to_thread(Path(modified_path).unlink, missing_ok=True)
                    self._logger.error(
                        f"修改 MD5 后 PDF 密码状态验证失败: {modified_path}"
                    )
                    return None
                return (modified_path, ext)

            return await self._output_cache.prepare_and_apply(
                file_path,
                content_id,
                password,
                download,
                _create_ephemeral_copy,
                photo_ids=photo_ids,
            )

        ready = await self._output_cache.prepare(
            file_path,
            content_id,
            password,
            download,
            photo_ids=photo_ids,
        )
        if not ready:
            return None

        return (str(file_path), ext)

    async def prepare_photo_file(self, photo: JmPhotoDetail) -> tuple[str, str] | None:
        """下载并准备输出文件，返回 (文件路径, 扩展名) 或 None。"""
        photo_id = _validate_numeric_id(photo.id, "photo_id")
        return await self._prepare_output(
            output_name=photo_id,
            content_id=photo_id,
            photo_ids=[photo_id],
            download=lambda: self.download_photo(photo),
        )

    async def prepare_album_file(
        self, album: JmAlbumDetail, episodes: list[int] | None = None
    ) -> tuple[str, str] | None:
        """下载并准备本子集输出文件，返回 (文件路径, 扩展名) 或 None。

        episodes: 从0开始的章节索引列表，None 表示全部。
        """
        album_id = _validate_numeric_id(album.id, "album_id")
        output_name = self.get_album_output_name(album, episodes)
        photo_ids = _extract_album_photo_ids(album, album_id, episodes)
        return await self._prepare_output(
            output_name=output_name,
            content_id=album_id,
            photo_ids=photo_ids,
            download=lambda: self.download_album(album, episodes),
        )

    async def search(self, query: str, page: int = 1):
        """异步搜索本子。"""
        return await asyncio.to_thread(
            lambda: self._get_client().search_site(search_query=query, page=page)
        )

    async def download_avatar(self, photo_id: int | str) -> BytesIO:
        """下载本子封面。

        Raises:
            ValueError: 当 photo_id 非合法数字 ID 时
            AvatarDownloadError: 所有域名均失败时
        """
        validated_id = _validate_numeric_id(photo_id, "photo_id")
        http_client = self._get_http_client()

        for domain in JmModuleConfig.DOMAIN_IMAGE_LIST:
            url = f"https://{domain}/media/albums/{validated_id}.jpg"
            try:
                async with http_client.stream(
                    "GET", url, timeout=_AVATAR_TIMEOUT_SECONDS
                ) as response:
                    response.raise_for_status()
                    content_type = (
                        response.headers.get("content-type", "")
                        .split(";", 1)[0]
                        .strip()
                        .lower()
                    )
                    if not content_type.startswith("image/"):
                        self._logger.debug(
                            f"下载{validated_id}封面失败: domain={domain}, "
                            f"非图片响应 Content-Type={content_type!r}"
                        )
                        continue

                    content_length = response.headers.get("content-length")
                    if content_length is not None:
                        try:
                            if int(content_length) > _AVATAR_MAX_BYTES:
                                self._logger.debug(
                                    f"下载{validated_id}封面失败: domain={domain}, "
                                    f"响应过大({content_length})"
                                )
                                continue
                        except ValueError:
                            pass

                    chunks = bytearray()
                    too_large = False
                    async for chunk in response.aiter_bytes():
                        chunks.extend(chunk)
                        if len(chunks) > _AVATAR_MAX_BYTES:
                            too_large = True
                            break

                    if too_large:
                        self._logger.debug(
                            f"下载{validated_id}封面失败: domain={domain}, 内容超过大小限制"
                        )
                        continue

                    if len(chunks) >= _AVATAR_MIN_BYTES:
                        return BytesIO(bytes(chunks))

                    self._logger.debug(
                        f"下载{validated_id}封面失败: domain={domain}, 内容过小"
                    )
            except (httpx.HTTPStatusError, httpx.RequestError) as e:
                self._logger.debug(
                    f"下载{validated_id}封面失败: domain={domain}, error={e}"
                )

        self._logger.warning(f"下载{validated_id}封面失败")
        raise AvatarDownloadError(validated_id)

    @staticmethod
    def format_photo_info(
        photo: JmPhotoDetail, album: JmAlbumDetail | None = None
    ) -> str:
        """格式化本子信息（ID、标题、作者、标签、本子集信息）。"""
        lines = [
            f"jm{photo.id} | {photo.title}",
            f"🎨 作者: {photo.author}",
            "🔖 标签: " + " ".join(f"#{tag}" for tag in (photo.tags or [])),
        ]

        if album:
            album_index = getattr(photo, "album_index", None)
            episode_index = album_index if album_index is not None else "?"
            lines.append(
                f"📚 第{episode_index}话 | jm{album.id} (共{len(album.episode_list)}话)"
            )

        return "\n".join(lines)

    @staticmethod
    def format_album_info(album: JmAlbumDetail) -> str:
        """格式化本子集信息（ID、标题、作者、标签、章节数）。"""
        lines = [
            f"jm{album.id} | {album.name}",
            f"🎨 作者: {album.author}",
            "🔖 标签: " + " ".join(f"#{tag}" for tag in (album.tags or [])),
            f"📚 共{len(album.episode_list)}话",
        ]
        return "\n".join(lines)
