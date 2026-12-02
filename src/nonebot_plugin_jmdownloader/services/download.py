"""解析下载章节并协调 SDK 下载、输出缓存和 PDF 副本。"""

import hashlib
from collections.abc import Awaitable, Callable

from jmcomic import JmAlbumDetail, JmPhotoDetail

from ..infra.jm_client import JmClient
from ..infra.output_cache import OutputCache
from ..infra.output_password import resolve_output_password
from ..infra.pdf_utils import prepare_verified_pdf_copy
from ..models import OutputFormat


def get_excessive_page_count(photo: JmPhotoDetail, max_pages: int) -> int | None:
    """仅在已知页数且超过启用的下载上限时返回实际页数。"""
    if max_pages <= 0:
        return None
    page_count = len(getattr(photo, "page_arr", None) or ())
    return page_count if page_count > max_pages else None


def parse_episode_selection(text: str, total: int) -> list[int]:
    """解析章节选择字符串，返回从0开始的索引列表。

    支持格式：
    - "1-5" → [0,1,2,3,4]
    - "1,3,5" → [0,2,4]
    - "1-3,5,7" → [0,1,2,4,6]

    Raises:
        ValueError: 格式无效或章节号越界
    """
    indices: set[int] = set()
    for part in text.split(","):
        part = part.strip()
        if "-" in part:
            start_s, end_s = part.split("-", 1)
            if not start_s.isdigit() or not end_s.isdigit():
                raise ValueError(f"无效的范围格式: {part}")
            start, end = int(start_s), int(end_s)
            if start < 1 or end > total or start > end:
                raise ValueError(f"章节范围 {start}-{end} 超出范围(共{total}话)")
            indices.update(range(start - 1, end))
        elif part.isdigit():
            num = int(part)
            if num < 1 or num > total:
                raise ValueError(f"章节 {num} 超出范围(共{total}话)")
            indices.add(num - 1)
        else:
            raise ValueError(f"无效的章节格式: {part}")
    return sorted(indices)


def _format_episode_selection_for_filename(episodes: list[int]) -> str:
    """将章节索引压缩为适合文件名的表达形式。"""
    if not episodes:
        return "all"

    display = [episode + 1 for episode in sorted(episodes)]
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
        ",".join(str(index) for index in episodes).encode(),
        usedforsecurity=False,
    ).hexdigest()[:8]
    return f"sel_{digest}"


def build_album_output_name(
    album_id: str | int, episodes: list[int] | None = None
) -> str:
    """构建本子集输出文件名（不含扩展名）。"""
    base_name = f"album_{album_id}"
    if episodes is None:
        return base_name
    return f"{base_name}_{_format_episode_selection_for_filename(episodes)}"


class DownloadService:
    """按当前输出配置准备可供上传的本子或本子集。"""

    def __init__(
        self,
        client: JmClient,
        cache: OutputCache,
        output_format: OutputFormat,
        *,
        pdf_password_template: str | None,
        zip_password_template: str | None,
        modify_md5: bool,
    ):
        self._client = client
        self._cache = cache
        self._format = output_format
        self._password_template = (
            pdf_password_template
            if output_format is OutputFormat.PDF
            else zip_password_template
        )
        self._modify_md5 = modify_md5

    async def prepare_photo_file(self, photo: JmPhotoDetail) -> tuple[str, str] | None:
        """准备单话产物，返回文件路径和扩展名。"""
        password = resolve_output_password(self._password_template, photo.id)
        return await self._prepare_file(
            str(photo.id),
            photo.id,
            password,
            lambda: self._client.download_photo(photo, password),
        )

    async def prepare_album_file(
        self, album: JmAlbumDetail, episodes: list[int] | None = None
    ) -> tuple[str, str] | None:
        """准备全部章节或指定章节的合并产物。"""
        name = build_album_output_name(album.id, episodes)
        password = resolve_output_password(self._password_template, album.id)
        return await self._prepare_file(
            name,
            album.id,
            password,
            lambda: self._client.download_album(album, episodes, name, password),
        )

    async def _prepare_file(
        self,
        name: str,
        content_id: str | int,
        password: str | None,
        download: Callable[[], Awaitable[None]],
    ) -> tuple[str, str] | None:
        """验证或生成稳定产物，按配置另行生成供本次发送的 PDF 副本。"""
        ext = self._format.ext
        path = self._cache.output_dir / f"{name}{ext}"
        if not await self._cache.prepare(path, content_id, password, download):
            return None
        if self._format is OutputFormat.PDF and self._modify_md5:
            copy_path = await prepare_verified_pdf_copy(path, name, password)
            return (str(copy_path), ext) if copy_path is not None else None
        return str(path), ext
