"""搜索命令处理

jm搜索 和 jm下一页 命令，群聊和私聊统一处理。
"""

from __future__ import annotations

import asyncio

from arclet.alconna import Alconna, AllParam, Args, CommandMeta
from nonebot import logger
from nonebot.adapters import Bot, Event
from nonebot.exception import ActionFailed, ApiNotAvailable, NetworkError
from nonebot.matcher import Matcher
from nonebot_plugin_alconna import Match, UniMessage
from nonebot_plugin_alconna.uniseg import Receipt, SerializeFailed

from ...infra import ImageProcessingError, blur_image_async
from ...infra.jm_service import AvatarDownloadError
from .. import DataManagerDep, JmServiceDep, SessionsDep, VerifiedSession
from ..dependencies import RandomNickname
from ..nonebot_utils import recall_progress, send_forward_msg
from ..session import search_key
from .common import (
    group_enabled_check,
    on_jm_alconna,
    private_enabled_check,
    require_session,
    user_blacklist_check,
)

_SEARCH_CONCURRENCY = 5

# region 辅助函数


def _coerce_optional_id(value: object) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    text = str(value).strip()
    return text or None


async def _send_searching_notice(bot: Bot, event: Event, text: str) -> Receipt | None:
    """发送搜索进度提示；失败时不阻塞主流程。"""
    try:
        return await UniMessage(text).send(target=event, bot=bot)
    except (ActionFailed, NetworkError, ApiNotAvailable, SerializeFailed):
        logger.debug("发送搜索进度提示失败", exc_info=True)
        return None


async def build_search_result_messages(
    photo_ids: list[str],
    dm: DataManagerDep,
    jm: JmServiceDep,
    blocked_message: str,
) -> list[UniMessage]:
    """构建搜索结果消息列表：受限本子不下载封面，并发受信号量限制，绝不吞噬取消异常。"""
    sem = asyncio.Semaphore(_SEARCH_CONCURRENCY)

    async def _build_single(photo_id: str) -> UniMessage | None:
        async with sem:
            try:
                photo = await jm.get_photo(photo_id)
            except Exception:
                logger.debug(
                    f"搜索获取本子详情失败: photo_id={photo_id}", exc_info=True
                )
                return None

        if photo is None:
            return None

        if dm.restriction.is_photo_restricted(
            photo.id,
            list(photo.tags or []),
            album_id=_coerce_optional_id(getattr(photo, "album_id", None)),
        ):
            return UniMessage(blocked_message)

        message = UniMessage(jm.format_photo_info(photo))
        async with sem:
            try:
                avatar = await jm.download_avatar(photo.id)
                blurred = await blur_image_async(avatar)
                message.image(raw=blurred, mimetype="image/jpeg")
            except (AvatarDownloadError, ImageProcessingError, ValueError):
                pass
        return message

    results = await asyncio.gather(*(_build_single(pid) for pid in photo_ids))
    return [msg for msg in results if msg is not None]


# endregion

# region 搜索事件处理函数


async def search_handler(
    bot: Bot,
    event: Event,
    session_info: VerifiedSession,
    matcher: Matcher,
    query: Match[UniMessage],
    dm: DataManagerDep,
    jm: JmServiceDep,
    sessions: SessionsDep,
    nickname: RandomNickname,
) -> None:
    """处理搜索请求（群聊和私聊都触发）。"""
    query_text = query.result.extract_plain_text().strip() if query.available else ""
    if not query_text:
        await matcher.finish("请输入要搜索的内容")

    user_id = search_key(session_info)
    async with sessions.get_lock(user_id):
        searching_receipt = await _send_searching_notice(bot, event, "正在搜索中...")
        try:
            try:
                page = await jm.search(query_text)
            except Exception:
                logger.warning(f"搜索失败: query={query_text}", exc_info=True)
                await matcher.finish("搜索失败")

            session = sessions.create(
                user_id=user_id,
                query=query_text,
                results=list(page.iter_id()),
            )

            if not session.results:
                sessions.remove(user_id)
                await matcher.finish("未搜索到本子")

            current_results = session.get_current_page()
            blocked_message = f"{nickname}吃掉了一个不豪吃的本子"
            messages = await build_search_result_messages(
                current_results, dm, jm, blocked_message
            )
            if not messages:
                sessions.remove(user_id)
                await matcher.finish("搜索结果获取失败")

            try:
                await send_forward_msg(bot, event, messages, "jm搜索结果")
            except (ActionFailed, NetworkError, ApiNotAvailable):
                sessions.remove(user_id)
                await matcher.finish("搜索结果发送失败")

            session.advance_page(len(current_results))
            if session.has_remaining_results():
                sessions.set(user_id, session)
                await matcher.send("搜索有更多结果，使用'jm下一页'指令查看更多")
            else:
                sessions.remove(user_id)
                await matcher.send("已发送所有搜索结果")
        finally:
            await recall_progress(searching_receipt)


# endregion

# region 下一页事件处理函数


async def next_page_handler(
    bot: Bot,
    event: Event,
    session_info: VerifiedSession,
    matcher: Matcher,
    dm: DataManagerDep,
    jm: JmServiceDep,
    sessions: SessionsDep,
    nickname: RandomNickname,
) -> None:
    """处理下一页请求（按用户串行化分页并刷新会话 TTL）。"""
    user_id = search_key(session_info)
    async with sessions.get_lock(user_id):
        session = sessions.get(user_id)
        if not session:
            await matcher.finish("没有进行中的搜索，请先使用'jm搜索'命令")

        searching_receipt = await _send_searching_notice(
            bot, event, "正在搜索更多内容..."
        )
        try:
            fetch_failed = False
            if session.needs_fetch_more():
                try:
                    next_page = await jm.search(
                        session.query, page=session.api_page + 1
                    )
                    new_ids = list(next_page.iter_id())
                    if not session.append_results(new_ids) and new_ids:
                        logger.warning(
                            f"搜索下一页无新结果，停止取页: query={session.query}, "
                            f"page={session.api_page + 1}"
                        )
                except Exception:
                    fetch_failed = True
                    session.can_fetch_more = False
                    logger.warning(
                        f"获取搜索下一页失败: query={session.query}, page={session.api_page + 1}",
                        exc_info=True,
                    )

            current_results = session.get_current_page()
            if not current_results:
                sessions.remove(user_id)
                if fetch_failed:
                    await matcher.finish("下一页获取失败")
                await matcher.finish("已显示所有搜索结果")

            blocked_message = f"{nickname}吃掉了一个不豪吃的本子"
            messages = await build_search_result_messages(
                current_results, dm, jm, blocked_message
            )
            if not messages:
                await matcher.finish("下一页结果获取失败")

            try:
                await send_forward_msg(bot, event, messages, "jm搜索结果")
            except (ActionFailed, NetworkError, ApiNotAvailable):
                sessions.remove(user_id)
                await matcher.finish("下一页结果发送失败")

            session.advance_page(len(current_results))
            if session.has_remaining_results():
                sessions.set(user_id, session)
                await matcher.send("搜索有更多结果，使用'jm下一页'指令查看更多")
            else:
                sessions.remove(user_id)
                await matcher.send("已显示所有搜索结果")
        finally:
            await recall_progress(searching_receipt)


# endregion

# region 命令注册

jm_search = on_jm_alconna(
    Alconna("jm搜索", Args["query?", AllParam], meta=CommandMeta(strict=False)),
    aliases={"JM搜索", "Jm搜索", "jM搜索"},
    handlers=[
        require_session,  # 1. 安全会话校验（fail-closed）
        private_enabled_check,  # 2. 私聊功能开关检查
        group_enabled_check,  # 3. 群聊启用检查
        user_blacklist_check,  # 4. 群聊黑名单检查
        search_handler,  # 5. 搜索处理
    ],
)

jm_next_page = on_jm_alconna(
    Alconna("jm下一页"),
    aliases={"JM下一页", "Jm下一页", "jM下一页"},
    handlers=[
        require_session,  # 1. 安全会话校验（fail-closed）
        private_enabled_check,  # 2. 私聊功能开关检查
        group_enabled_check,  # 3. 群聊启用检查
        user_blacklist_check,  # 4. 群聊黑名单检查
        next_page_handler,  # 5. 下一页处理
    ],
)

# endregion
