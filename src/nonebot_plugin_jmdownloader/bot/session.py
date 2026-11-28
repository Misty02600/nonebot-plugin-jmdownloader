"""跨平台状态标识与会话安全校验；保留 OneBot V11 的历史数据键。"""

from __future__ import annotations

import hashlib
import json
from typing import Annotated

from nonebot import logger
from nonebot.adapters import Bot, Event
from nonebot.matcher import Matcher
from nonebot.params import Depends
from nonebot_plugin_alconna.uniseg import SerializeFailed, get_target
from nonebot_plugin_uninfo import Member, Session
from nonebot_plugin_uninfo.adapters import INFO_FETCHER_MAPPING, alter_get_fetcher

_NUMERIC_ID_PLATFORMS = ("onebot", "discord", "telegram", "milky", "mirai")


def is_ascii_digits(value: str) -> bool:
    """严格判断字符串是否为非空 ASCII 数字。"""
    return bool(value) and value.isascii() and value.isdigit()


def is_numeric_id_platform(adapter_name: str) -> bool:
    """判断适配器是否使用纯数字用户 ID。"""
    normalized = adapter_name.strip().lower()
    return any(
        normalized == platform
        or normalized.startswith(f"{platform} ")
        or normalized.startswith(f"{platform}_")
        or normalized.startswith(f"{platform}-")
        for platform in _NUMERIC_ID_PLATFORMS
    )


def is_superuser_id(bot: Bot, user_id: str) -> bool:
    """使用与 NoneBot2 SUPERUSER 相同的规则检查指定用户 ID 是否为超级管理员。"""
    adapter_prefix = bot.adapter.get_name().split(maxsplit=1)[0].lower()
    return (
        f"{adapter_prefix}:{user_id}" in bot.config.superusers
        or user_id in bot.config.superusers
    )


def is_onebot_v11(session: Session) -> bool:
    return session.adapter == "OneBot V11" and session.scope == "QQClient"


def _key(kind: str, session: Session, *parts: object) -> str:
    platform = session.platform
    if isinstance(platform, set):
        platform = sorted(platform)
    raw = json.dumps(
        [session.adapter, session.scope, platform, *parts], ensure_ascii=False
    )
    return f"{kind}-{hashlib.sha256(raw.encode('utf-8')).hexdigest()}"


def _scene_parts(session: Session) -> list[str]:
    parts = [session.scene.id]
    parent = session.scene.parent
    while parent is not None:
        parts.append(parent.id)
        parent = parent.parent
    return list(reversed(parts))


def group_key(session: Session, path: str | None = None) -> str:
    parts = _scene_parts(session) if path is None else path.split("/")
    if is_onebot_v11(session):
        return parts[-1]
    # 标识经过哈希，平台中的斜杠、冒号等不会成为文件路径。
    return _key("scene", session, parts)


def user_key(session: Session) -> str:
    if is_onebot_v11(session):
        return session.user.id
    return _key("user", session, session.user.id)


def search_key(session: Session) -> str:
    return _key(
        "search",
        session,
        session.self_id,
        session.scene.type.value,
        _scene_parts(session),
        session.user.id,
    )


def role_level(member: Member | None) -> int:
    return member.role.level if member is not None and member.role is not None else 0


def is_admin(session: Session) -> bool:
    return session.member is not None and any(
        role.id in {"OWNER", "ADMINISTRATOR", "CHANNEL_ADMINISTRATOR"}
        for role in session.member.roles
    )


def _extract_event_id(event: Event, attr: str) -> str | None:
    """安全提取事件原生场景 ID，忽略 None、bool 及适配器 UNSET 哨兵对象。"""
    value = getattr(event, attr, None)
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, str)):
        text = str(value).strip()
        return text or None
    return None


def _session_matches_event(session: Session, event: Event, bot: Bot) -> bool:
    """校验 uninfo Session 与当前事件的真实发送目标是否一致，防止缓存串台。"""
    target = None
    try:
        target = get_target(event, bot)
    except (
        NotImplementedError,
        SerializeFailed,
        AssertionError,
        ValueError,
        AttributeError,
    ):
        target = None

    if target is not None:
        if session.scene.is_private != target.private:
            return False
        if not target.private:
            thread_id = target.extra.get("message_thread_id")
            if thread_id is not None:
                thread_str = str(thread_id)
                chat_str = str(target.id)
                matches_thread = (
                    session.scene.id == thread_str
                    and session.scene.parent is not None
                    and session.scene.parent.id == chat_str
                )
                matches_chat = (
                    session.scene.id == chat_str and session.scene.parent is None
                )
                if not (matches_thread or matches_chat):
                    return False
            else:
                if session.scene.id != str(target.id):
                    return False
                if target.parent_id and (
                    session.scene.parent is None
                    or session.scene.parent.id != str(target.parent_id)
                ):
                    return False

    # 直接核对事件原生 guild_id / channel_id / group_id 字段，作为兜底与纵深防御
    guild_id = _extract_event_id(event, "guild_id")
    channel_id = _extract_event_id(event, "channel_id")
    if guild_id is not None:
        if session.scene.is_private:
            return False
        if session.scene.parent is not None:
            if session.scene.parent.id != guild_id:
                return False
            if channel_id is not None and session.scene.id != channel_id:
                return False
        elif session.scene.id != guild_id:
            return False
    elif target is None:
        group_id = _extract_event_id(event, "group_id")
        if group_id is not None:
            if session.scene.is_private or session.scene.id != group_id:
                return False
        elif channel_id is not None and not session.scene.is_private:
            if session.scene.id != channel_id:
                return False

    return True


def _invalidate_fetcher_cache(fetcher: object, event: Event) -> None:
    """清理 uninfo fetcher 中与当前事件冲突的 session_cache 条目。"""
    session_cache = getattr(fetcher, "session_cache", None)
    if not isinstance(session_cache, dict):
        return

    sess_id: str | None = None
    get_sid = getattr(fetcher, "get_session_id", None)
    if callable(get_sid):
        try:
            raw_sid = get_sid(event)
            if isinstance(raw_sid, str):
                sess_id = raw_sid
        except ValueError:
            sess_id = None

    if sess_id is None:
        try:
            sess_id = event.get_session_id()
        except ValueError:
            sess_id = None

    if sess_id is not None:
        session_cache.pop(sess_id, None)


async def get_safe_session(bot: Bot, event: Event) -> Session | None:
    """安全获取并校验当前事件的 uninfo Session，防范跨场景缓存污染与 None 绕过。"""
    adapter = bot.adapter.get_name()
    fetcher = INFO_FETCHER_MAPPING.get(adapter) or alter_get_fetcher(adapter)
    if fetcher is None:
        return None

    try:
        session = await fetcher.fetch(bot, event)
    except NotImplementedError:
        return None
    if session is None:
        return None

    if _session_matches_event(session, event, bot):
        return session

    logger.warning(
        f"检测到 uninfo 会话缓存与当前事件场景不一致，尝试失效缓存并重新获取: "
        f"adapter={adapter}, cached_scene={session.scene}"
    )
    _invalidate_fetcher_cache(fetcher, event)

    try:
        refreshed = await fetcher.fetch(bot, event)
    except NotImplementedError:
        return None
    if refreshed is None:
        return None

    if _session_matches_event(refreshed, event, bot):
        return refreshed

    logger.warning(
        f"重新获取 uninfo 会话后仍与当前事件场景不一致，已按 fail-closed 拒绝: "
        f"adapter={adapter}, refreshed_scene={refreshed.scene}"
    )
    return None


SafeSessionDep = Annotated[Session | None, Depends(get_safe_session)]


async def require_verified_session(
    session: SafeSessionDep, matcher: Matcher
) -> Session:
    """要求已通过安全校验的非空 Session；缺失时 fail-closed 立即终止。"""
    if session is None:
        await matcher.finish()
    return session


VerifiedSession = Annotated[Session, Depends(require_verified_session)]
