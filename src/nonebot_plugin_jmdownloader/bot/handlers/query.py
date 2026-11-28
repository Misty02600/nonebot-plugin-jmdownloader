"""查询命令处理

jm查询 命令，群聊和私聊统一处理。
"""

from __future__ import annotations

from arclet.alconna import Alconna, Args, CommandMeta, MultiVar
from jmcomic import JmAlbumDetail
from nonebot import logger
from nonebot.adapters import Bot, Event
from nonebot.exception import ActionFailed, ApiNotAvailable, NetworkError
from nonebot.matcher import Matcher
from nonebot_plugin_alconna import UniMessage

from ...infra import ImageProcessingError, blur_image_async
from ...infra.jm_service import AvatarDownloadError
from .. import DataManagerDep, JmServiceDep
from ..dependencies import Photo
from ..nonebot_utils import send_forward_msg
from .common import (
    group_enabled_check,
    on_jm_alconna,
    private_enabled_check,
    require_session,
    user_blacklist_check,
)


def _coerce_optional_id(value: object) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    text = str(value).strip()
    return text or None


# region 事件处理函数


async def query_handler(
    bot: Bot,
    event: Event,
    matcher: Matcher,
    photo: Photo,
    dm: DataManagerDep,
    jm: JmServiceDep,
) -> None:
    """处理查询请求（群聊和私聊都触发，全局屏蔽但不施加群惩罚）。"""
    album: JmAlbumDetail | None = None
    if not photo.is_single_album:
        try:
            album = await jm.get_album_from_photo(photo)
        except Exception:
            logger.warning(f"获取所属本子集失败: photo_id={photo.id}", exc_info=True)
            album = None

    combined_tags: list[str] = list(photo.tags or [])
    if album is not None and album.tags:
        combined_tags.extend(album.tags)
    album_id = (
        _coerce_optional_id(album.id)
        if album is not None
        else _coerce_optional_id(getattr(photo, "album_id", None))
    )

    if dm.restriction.is_photo_restricted(photo.id, combined_tags, album_id=album_id):
        await matcher.finish("该本子（或其tag）被禁止查询！")

    message = UniMessage()
    message += jm.format_photo_info(photo, album)

    try:
        avatar_bytes = await jm.download_avatar(photo.id)
        avatar_bytes = await blur_image_async(avatar_bytes)
        message.image(raw=avatar_bytes, mimetype="image/jpeg")
    except (AvatarDownloadError, ImageProcessingError, ValueError):
        pass

    try:
        await send_forward_msg(bot, event, [message], "jm查询结果")
    except (ActionFailed, NetworkError, ApiNotAvailable):
        await matcher.finish("查询结果发送失败")


# endregion

# region 命令注册

jm_query = on_jm_alconna(
    Alconna(
        "jm查询",
        Args["photo_id?", str]["extra?", MultiVar(str, "*")],
        meta=CommandMeta(strict=False),
    ),
    aliases={"JM查询", "Jm查询", "jM查询"},
    handlers=[
        require_session,  # 1. 安全会话校验（fail-closed）
        private_enabled_check,  # 2. 私聊功能开关检查
        group_enabled_check,  # 3. 群聊启用检查
        user_blacklist_check,  # 4. 群聊黑名单检查
        query_handler,  # 5. 查询处理
    ],
)

# endregion
