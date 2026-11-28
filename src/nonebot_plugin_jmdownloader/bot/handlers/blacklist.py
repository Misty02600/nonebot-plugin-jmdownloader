"""黑名单管理命令

jm拉黑、jm解除拉黑、jm黑名单 命令。
"""

from __future__ import annotations

from arclet.alconna import Alconna, Args, CommandMeta
from nonebot.adapters import Bot, Event
from nonebot.exception import ActionFailed, ApiNotAvailable, NetworkError
from nonebot.matcher import Matcher
from nonebot.permission import SUPERUSER
from nonebot.typing import T_State
from nonebot_plugin_alconna import At, Match, UniMessage
from nonebot_plugin_uninfo import Interface, Member, QueryInterface, Role, Session, User

from .. import DataManagerDep, VerifiedSession
from ..dependencies import resolve_target_user_id
from ..session import group_key, is_ascii_digits, is_superuser_id, role_level
from .common import (
    on_jm_alconna,
    require_group_admin,
    require_group_scene,
    require_session,
)

_TARGET_USER_ID_KEY = "_jmdownloader_target_user_id"

# 与 nonebot-plugin-uninfo Telegram 适配器的角色层级保持一致，确保
# creator (OWNER=100) > administrator (ADMINISTRATOR=10) > 其他成员 (MEMBER=1)
_TELEGRAM_STATUS_ROLES: dict[str, tuple[str, int]] = {
    "creator": ("OWNER", 100),
    "administrator": ("ADMINISTRATOR", 10),
}

# region 辅助函数


async def _fetch_telegram_member_fallback(
    bot: Bot, session: Session, target_id: str
) -> Member | None:
    """当 uninfo 的 Telegram 适配器因缺失 chat_id 无法查到成员时，直接回退 get_chat_member。"""
    if bot.adapter.get_name() != "Telegram":
        return None
    if not is_ascii_digits(target_id):
        return None

    member_scene = session.guild or session.scene
    scene_id = member_scene.id
    chat_id: int | str = (
        int(scene_id)
        if scene_id.lstrip("-").isascii() and scene_id.lstrip("-").isdigit()
        else scene_id
    )
    raw_member = await bot.call_api(
        "get_chat_member",
        chat_id=chat_id,
        user_id=int(target_id),
    )

    status: str | None = None
    if isinstance(raw_member, dict):
        raw_status = raw_member.get("status")
        if isinstance(raw_status, str):
            status = raw_status
    else:
        raw_status = getattr(raw_member, "status", None)
        if isinstance(raw_status, str):
            status = raw_status

    if not status:
        return None

    role_id, level = _TELEGRAM_STATUS_ROLES.get(status, ("MEMBER", 1))
    return Member(user=User(target_id), roles=[Role(role_id, level, status)])


async def check_can_operate(
    bot: Bot,
    event: Event,
    session: Session,
    interface: Interface | None,
    matcher: Matcher,
    target_id: str,
) -> None:
    """检查操作权限：超管可操作任意目标；非超管不可操作超管或同级/更高级成员，接口缺失时 fail-closed。"""
    if await SUPERUSER(bot, event):
        return

    if is_superuser_id(bot, target_id):
        await matcher.finish("权限不足，无法操作该用户")

    if interface is None:
        await matcher.finish("无法确认目标用户权限，操作已取消")

    member_scene = session.guild or session.scene
    try:
        target = await interface.get_member(
            member_scene.type, member_scene.id, target_id
        )
    except (
        ActionFailed,
        NetworkError,
        ApiNotAvailable,
        ValueError,
        KeyError,
        NotImplementedError,
    ):
        await matcher.finish("无法确认目标用户权限，操作已取消")

    if (target is None or not target.roles) and bot.adapter.get_name() == "Telegram":
        try:
            target = await _fetch_telegram_member_fallback(bot, session, target_id)
        except (
            ActionFailed,
            NetworkError,
            ApiNotAvailable,
            ValueError,
            KeyError,
            NotImplementedError,
        ):
            await matcher.finish("无法确认目标用户权限，操作已取消")

    if target is None or not target.roles:
        await matcher.finish("无法确认目标用户权限，操作已取消")
    if role_level(session.member) <= role_level(target):
        await matcher.finish("权限不足，无法操作该用户")


# endregion

# region 事件处理函数


async def can_operate_check(
    bot: Bot,
    event: Event,
    session: VerifiedSession,
    matcher: Matcher,
    state: T_State,
    target: Match[At | str],
    interface: Interface | None = QueryInterface(),
) -> None:
    """解析目标用户 ID 并校验角色层级权限。"""
    target_id = await resolve_target_user_id(bot, matcher, target)
    state[_TARGET_USER_ID_KEY] = target_id
    await check_can_operate(bot, event, session, interface, matcher, target_id)


async def ban_user_handler(
    bot: Bot,
    event: Event,
    session: VerifiedSession,
    matcher: Matcher,
    state: T_State,
    target: Match[At | str],
    dm: DataManagerDep,
) -> None:
    """将用户加入当前群的黑名单。"""
    target_id = state.get(_TARGET_USER_ID_KEY)
    if not isinstance(target_id, str):
        target_id = await resolve_target_user_id(bot, matcher, target)
    key = group_key(session)
    group_config = dm.get_group(key)
    group_config.blacklist.add(target_id)
    await dm.save_group_async(key)
    message = UniMessage.at(target_id).text("已加入本群jm黑名单")
    await message.finish(target=event, bot=bot)


async def unban_user_handler(
    bot: Bot,
    event: Event,
    session: VerifiedSession,
    matcher: Matcher,
    state: T_State,
    target: Match[At | str],
    dm: DataManagerDep,
) -> None:
    """将用户移出当前群的黑名单。"""
    target_id = state.get(_TARGET_USER_ID_KEY)
    if not isinstance(target_id, str):
        target_id = await resolve_target_user_id(bot, matcher, target)
    key = group_key(session)
    group_config = dm.get_group(key)
    group_config.blacklist.discard(target_id)
    await dm.save_group_async(key)
    message = UniMessage.at(target_id).text("已移出本群jm黑名单")
    await message.finish(target=event, bot=bot)


async def list_blacklist_handler(
    session: VerifiedSession, matcher: Matcher, dm: DataManagerDep
) -> None:
    """列出当前群的黑名单列表（纯文本排序展示，避免群发 @ 骚扰）。"""
    group_config = dm.get_group(group_key(session))
    if not group_config.blacklist:
        await matcher.finish("当前群的jm黑名单列表为空")

    lines = "\n".join(sorted(group_config.blacklist))
    await matcher.finish(f"当前群的jm黑名单列表：\n{lines}")


# endregion

# region 命令注册

jm_ban_user = on_jm_alconna(
    Alconna("jm拉黑", Args["target?", At | str], meta=CommandMeta(strict=False)),
    aliases={"JM拉黑", "Jm拉黑", "jM拉黑"},
    handlers=[
        require_session,
        require_group_scene,
        require_group_admin,
        can_operate_check,
        ban_user_handler,
    ],
)

jm_unban_user = on_jm_alconna(
    Alconna("jm解除拉黑", Args["target?", At | str], meta=CommandMeta(strict=False)),
    aliases={
        "JM解除拉黑",
        "Jm解除拉黑",
        "jM解除拉黑",
        "jm移除拉黑",
        "JM移除拉黑",
        "jm取消拉黑",
        "JM取消拉黑",
    },
    handlers=[
        require_session,
        require_group_scene,
        require_group_admin,
        can_operate_check,
        unban_user_handler,
    ],
)

jm_blacklist = on_jm_alconna(
    Alconna("jm黑名单"),
    aliases={"JM黑名单", "Jm黑名单", "jM黑名单"},
    handlers=[
        require_session,
        require_group_scene,
        require_group_admin,
        list_blacklist_handler,
    ],
)

# endregion
