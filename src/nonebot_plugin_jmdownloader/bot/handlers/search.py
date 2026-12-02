"""搜索命令处理

jm搜索 和 jm下一页 命令，群聊和私聊统一处理。
"""

import asyncio

from nonebot import logger, on_command
from nonebot.adapters.onebot.v11 import (
    ActionFailed,
    Bot,
    MessageEvent,
    MessageSegment,
)
from nonebot.matcher import Matcher

from ..runtime import get_jm_client, get_sessions, get_storage
from .common import group_enabled_check, private_enabled_check
from .depends import ArgText
from .messages import blocked_search_result, photo_result_node, send_forward_msg

# region 辅助函数


async def build_search_result_messages(
    bot: Bot,
    photo_ids: list[str],
    blocked_message: str,
) -> list[MessageSegment]:
    """构建搜索结果消息列表"""
    client = get_jm_client()
    restrictions = get_storage().restriction
    photos = await asyncio.gather(
        *(client.get_photo(photo_id) for photo_id in photo_ids),
        return_exceptions=True,
    )
    avatars = await asyncio.gather(
        *(client.download_avatar(photo_id) for photo_id in photo_ids),
        return_exceptions=True,
    )

    messages = []

    for photo, avatar in zip(photos, avatars, strict=True):
        if photo is None or isinstance(photo, BaseException):
            continue

        if restrictions.find_restricted_tag(photo.tags) is not None:
            message_node = MessageSegment.node_custom(
                int(bot.self_id), "jm搜索结果", blocked_message
            )
        else:
            message_node = await photo_result_node(
                bot.self_id,
                "jm搜索结果",
                photo,
                None if isinstance(avatar, BaseException) else avatar,
            )
        messages.append(message_node)

    return messages


# endregion

# region 搜索事件处理函数


async def search_handler(
    bot: Bot,
    event: MessageEvent,
    matcher: Matcher,
    query: ArgText,
):
    """处理搜索请求（群聊和私聊都触发）"""
    client = get_jm_client()
    sessions = get_sessions()
    if not query:
        await matcher.finish("请输入要搜索的内容")

    searching_msg_id = (await matcher.send("正在搜索中..."))["message_id"]

    try:
        try:
            page = await client.search(query)
        except Exception:
            logger.warning(f"搜索失败: query={query}", exc_info=True)
            await matcher.finish("搜索失败", reply_message=True)

        session = sessions.create(
            user_id=event.user_id,
            query=query,
            results=list(page.iter_id()),
        )

        if not session.results:
            sessions.remove(event.user_id)
            await matcher.finish("未搜索到本子", reply_message=True)

        current_results = session.get_current_page()
        blocked_message = blocked_search_result()
        messages = await build_search_result_messages(
            bot, current_results, blocked_message
        )

        try:
            await send_forward_msg(bot, event, messages)
        except ActionFailed:
            sessions.remove(event.user_id)
            await matcher.finish("搜索结果发送失败", reply_message=True)

        session.advance_page(len(current_results))
        if session.has_remaining_results():
            sessions.set(event.user_id, session)
            await matcher.send("搜索有更多结果，使用'jm下一页'指令查看更多")
        else:
            sessions.remove(event.user_id)
            await matcher.send("已发送所有搜索结果")
    finally:
        await bot.delete_msg(message_id=searching_msg_id)


# endregion

# region 下一页事件处理函数


async def next_page_handler(
    bot: Bot,
    event: MessageEvent,
    matcher: Matcher,
):
    """处理下一页请求（群聊和私聊都触发）"""
    client = get_jm_client()
    sessions = get_sessions()
    user_id = event.user_id
    session = sessions.get(user_id)
    if not session:
        await matcher.finish("没有进行中的搜索，请先使用'jm搜索'命令")

    searching_msg_id = (await matcher.send("正在搜索更多内容..."))["message_id"]

    try:
        if session.needs_fetch_more():
            try:
                next_page = await client.search(
                    session.query, page=session.api_page + 1
                )
                new_ids = list(next_page.iter_id())
                if not session.append_results(new_ids) and new_ids:
                    logger.warning(
                        f"搜索下一页无新结果，停止取页: query={session.query}, "
                        f"page={session.api_page + 1}"
                    )
            except Exception:
                session.can_fetch_more = False
                logger.warning(
                    f"获取搜索下一页失败: query={session.query}, page={session.api_page + 1}",
                    exc_info=True,
                )
                await matcher.send("下一页获取失败", reply_message=True)

        current_results = session.get_current_page()
        if not current_results:
            sessions.remove(user_id)
            await matcher.finish("已显示所有搜索结果", reply_message=True)

        blocked_message = blocked_search_result()
        messages = await build_search_result_messages(
            bot, current_results, blocked_message
        )

        try:
            await send_forward_msg(bot, event, messages)
        except ActionFailed:
            sessions.remove(user_id)
            await matcher.finish("下一页结果发送失败", reply_message=True)

        session.advance_page(len(current_results))
        if session.has_remaining_results():
            await matcher.send("搜索有更多结果，使用'jm下一页'指令查看更多")
        else:
            sessions.remove(user_id)
            await matcher.send("已显示所有搜索结果")
    finally:
        await bot.delete_msg(message_id=searching_msg_id)


# endregion

# region 命令注册

jm_search = on_command(
    "jm搜索",
    aliases={"JM搜索"},
    block=True,
    handlers=[
        private_enabled_check,  # 1. 私聊功能开关检查（仅私聊，禁用时静默终止）
        group_enabled_check,  # 2. 群聊启用检查（仅群聊，未启用静默终止）
        search_handler,  # 3. 搜索处理（群聊和私聊都触发）
    ],
)

jm_next_page = on_command(
    "jm下一页",
    aliases={"JM下一页"},
    block=True,
    handlers=[
        private_enabled_check,  # 1. 私聊功能开关检查（仅私聊，禁用时静默终止）
        group_enabled_check,  # 2. 群聊启用检查（仅群聊，未启用静默终止）
        next_page_handler,  # 3. 下一页处理（群聊和私聊都触发）
    ],
)

# endregion
