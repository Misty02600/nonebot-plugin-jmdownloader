"""JMComic SDK 和封面 HTTP 请求的异步客户端。"""

from __future__ import annotations

import asyncio
from copy import copy
from io import BytesIO
from pathlib import Path
from typing import Any, cast

import httpx
from jmcomic import (
    JmAlbumDetail,
    JmcomicClient,
    JmDownloader,
    JmModuleConfig,
    JmPhotoDetail,
)
from loguru import logger

from .jm_option import (
    DownloadMode,
    JMOptionContext,
    copy_option_with_password,
    create_jm_option,
)


class AvatarDownloadError(Exception):
    description = "下载本子封面失败"


class JmClient:
    """封装 JM 客户端操作，提供统一的异步接口。"""

    def __init__(self, config: JMOptionContext):
        self._config = config
        self._photo_option = create_jm_option(config, mode="photo")
        self._album_option = create_jm_option(config, mode="album")

    @property
    def output_dir(self) -> Path:
        """返回 SDK 解析后的绝对缓存路径。"""
        return Path(self._photo_option.dir_rule.base_dir)

    async def warmup(self) -> bool:
        """异步预热 JM 客户端（可选）。"""
        try:
            logger.info("正在预热JM客户端...")
            await asyncio.to_thread(self._get_client)
        except Exception as e:
            logger.warning(f"JM客户端预热失败: {e}")
            return False
        else:
            logger.info("JM客户端预热成功")
            return True

    def _get_client(self) -> JmcomicClient:
        return self._photo_option.build_jm_client()

    async def get_photo(self, photo_id: str) -> JmPhotoDetail:
        """异步获取本子信息。

        Raises:
            MissingAlbumPhotoException: 当 photo 不存在时
        """
        return await asyncio.to_thread(self._get_client().get_photo_detail, photo_id)

    async def get_album(self, album_id: str) -> JmAlbumDetail:
        """异步获取本子集信息。

        Raises:
            MissingAlbumPhotoException: 当 album 不存在时
        """
        return await asyncio.to_thread(self._get_client().get_album_detail, album_id)

    def _create_request_downloader(
        self, mode: DownloadMode, password: str | None
    ) -> JmDownloader:
        base_option = self._photo_option if mode == "photo" else self._album_option
        request_option = copy_option_with_password(
            base_option, mode, self._config.output_format, password
        )
        downloader = JmDownloader(base_option)
        downloader.option = request_option
        return downloader

    async def download_photo(self, photo: JmPhotoDetail, password: str | None) -> None:
        """异步下载本子。"""

        def _sync() -> None:
            downloader = self._create_request_downloader("photo", password)
            with downloader as dler:
                dler.download_by_photo_detail(photo)

        await asyncio.to_thread(_sync)

    async def download_album(
        self,
        album: JmAlbumDetail,
        episodes: list[int] | None,
        output_name: str,
        password: str | None,
    ) -> None:
        """异步下载本子集。

        episodes: 从0开始的章节索引列表，None 表示全部。
        """
        album_for_download = copy(album)
        cast(Any, album_for_download).output_name = output_name
        if episodes is not None:
            album_for_download.episode_list = [album.episode_list[i] for i in episodes]

        def _sync() -> None:
            downloader = self._create_request_downloader("album", password)
            with downloader as dler:
                dler.download_by_album_detail(album_for_download)

        await asyncio.to_thread(_sync)

    async def search(self, query: str, page: int = 1):
        """异步搜索本子。"""
        return await asyncio.to_thread(
            self._get_client().search_site, search_query=query, page=page
        )

    async def download_avatar(self, photo_id: int | str) -> BytesIO:
        """下载本子封面。

        Raises:
            AvatarDownloadError: 所有域名均失败时
        """
        async with httpx.AsyncClient() as http_client:
            for domain in JmModuleConfig.DOMAIN_IMAGE_LIST:
                url = f"https://{domain}/media/albums/{photo_id}.jpg"
                try:
                    response = await http_client.get(url, timeout=40)
                    response.raise_for_status()
                    if len(response.content) >= 1024:
                        return BytesIO(response.content)
                    logger.debug(f"下载{photo_id}封面失败: domain={domain},内容过小")
                except (httpx.HTTPStatusError, httpx.RequestError) as e:
                    logger.debug(f"下载{photo_id}封面失败: domain={domain}, error={e}")

        logger.warning(f"下载{photo_id}封面失败")
        raise AvatarDownloadError(photo_id)
