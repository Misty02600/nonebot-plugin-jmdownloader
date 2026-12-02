"""OneBot V11 消息组装和合并转发。"""

import random
from io import BytesIO

from jmcomic import JmAlbumDetail, JmPhotoDetail
from nonebot import get_driver
from nonebot.adapters.onebot.v11 import (
    Bot,
    GroupMessageEvent,
    Message,
    MessageEvent,
    MessageSegment,
)

from ...infra.image_utils import blur_image_async


async def send_forward_msg(
    bot: Bot, event: MessageEvent, messages: list[MessageSegment]
):
    """发送合并转发消息（根据事件类型选择 API）"""
    if isinstance(event, GroupMessageEvent):
        await bot.call_api(
            "send_group_forward_msg", group_id=event.group_id, messages=messages
        )
    else:
        await bot.call_api(
            "send_private_forward_msg", user_id=event.user_id, messages=messages
        )


def format_photo_info(photo: JmPhotoDetail, album: JmAlbumDetail | None = None) -> str:
    """格式化本子信息（ID、标题、作者、标签、本子集信息）。"""
    lines = [
        f"jm{photo.id} | {photo.title}",
        f"🎨 作者: {photo.author}",
        "🔖 标签: " + " ".join(f"#{tag}" for tag in (photo.tags or [])),
    ]

    if album:
        album_index = getattr(photo, "album_index", None)
        episode_index = album_index + 1 if album_index is not None else "?"
        lines.append(
            f"📚 第{episode_index}话 | jm{album.id} (共{len(album.episode_list)}话)"
        )

    return "\n".join(lines)


def format_album_info(album: JmAlbumDetail) -> str:
    """格式化本子集信息（ID、标题、作者、标签、章节数）。"""
    lines = [
        f"jm{album.id} | {album.name}",
        f"🎨 作者: {album.author}",
        "🔖 标签: " + " ".join(f"#{tag}" for tag in (album.tags or [])),
        f"📚 共{len(album.episode_list)}话",
    ]
    return "\n".join(lines)


def build_progress_message(photo: JmPhotoDetail, remaining_limit: int | None) -> str:
    """构建进度消息"""
    info = format_photo_info(photo)
    if remaining_limit is not None:
        return f"你本周还有 {remaining_limit} 次下载次数，开始下载...\n{info}"
    return f"开始下载...\n{info}"


def build_album_progress_message(
    album: JmAlbumDetail,
    episodes: list[int] | None,
    remaining_limit: int | None,
) -> str:
    """构建本子集进度消息"""
    info = format_album_info(album)
    if episodes is not None:
        ep_display = ", ".join(str(i + 1) for i in episodes)
        info += f"\n📖 选择章节: 第{ep_display}话"
    prefix = (
        f"你本周还有 {remaining_limit} 次下载次数，开始下载..."
        if remaining_limit is not None
        else "开始下载..."
    )
    return f"{prefix}\n{info}"


async def photo_result_node(
    self_id: str,
    nickname: str,
    photo: JmPhotoDetail,
    avatar: BytesIO | None,
    album: JmAlbumDetail | None = None,
) -> MessageSegment:
    """组装含本子信息和可选模糊封面的转发节点。"""
    message = Message(format_photo_info(photo, album))
    if avatar is not None:
        message += MessageSegment.image(await blur_image_async(avatar))
    return MessageSegment.node_custom(int(self_id), nickname, message)


def blocked_search_result() -> str:
    """使用机器人昵称生成被限制搜索结果的占位文字。"""
    nicknames = get_driver().config.nickname or {"猫猫"}
    nickname = random.choice(tuple(nicknames))
    return f"{nickname}吃掉了一个不豪吃的本子"
