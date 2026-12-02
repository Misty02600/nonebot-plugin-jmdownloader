"""查询命令处理

jm查询 命令，群聊和私聊统一处理。
"""

from jmcomic import JmAlbumDetail
from nonebot import on_command
from nonebot.adapters.onebot.v11 import (
    ActionFailed,
    Bot,
    MessageEvent,
)
from nonebot.matcher import Matcher

from ...infra.jm_client import AvatarDownloadError
from ..runtime import get_jm_client
from .common import group_enabled_check, private_enabled_check
from .depends import Photo
from .messages import photo_result_node, send_forward_msg

# region 事件处理函数


async def query_handler(bot: Bot, event: MessageEvent, matcher: Matcher, photo: Photo):
    """处理查询请求（群聊和私聊都触发）"""
    client = get_jm_client()
    album: JmAlbumDetail | None = None
    if not photo.is_single_album:
        album = await client.get_album(photo.album_id)

    try:
        avatar = await client.download_avatar(photo.id)
    except AvatarDownloadError:
        avatar = None

    message_node = await photo_result_node(
        bot.self_id, "jm查询结果", photo, avatar, album
    )

    try:
        await send_forward_msg(bot, event, [message_node])
    except ActionFailed:
        await matcher.finish("查询结果发送失败", reply_message=True)


# endregion

# region 命令注册

jm_query = on_command(
    "jm查询",
    aliases={"JM查询"},
    block=True,
    handlers=[
        private_enabled_check,  # 1. 私聊功能开关检查（仅私聊，禁用时静默终止）
        group_enabled_check,  # 2. 群聊启用检查（仅群聊，未启用静默终止）
        query_handler,  # 3. 查询处理（群聊和私聊都触发）
    ],
)

# endregion
