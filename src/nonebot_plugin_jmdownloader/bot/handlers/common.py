"""公共前置检查与 Alconna 命令注册辅助模块

所有权限与场景检查均作为命令匹配后的首个 handler 执行，
避免普通聊天消息触发 uninfo 平台 API 调用。
"""

from __future__ import annotations

import re
from typing import Any

from arclet.alconna import Alconna
from nonebot.adapters import Bot, Event
from nonebot.matcher import Matcher
from nonebot.permission import SUPERUSER
from nonebot_plugin_alconna import At, Extension, Text, UniMessage, on_alconna
from nonebot_plugin_alconna.matcher import AlconnaMatcher

from .. import DataManagerDep, SafeSessionDep, VerifiedSession
from ..dependencies import get_plugin_config_cached
from ..session import group_key, is_admin

_TELEGRAM_CMD_MENTION_RE = re.compile(r"^(\S+?)@([A-Za-z0-9_]+)(\s.*|$)", re.DOTALL)


class JMCommandNormalizeExtension(Extension):
    """规范化跨平台命令输入：

    1. 剥离消息开头针对当前机器人的 @（如 Discord `<@bot> /jm下载 123` 或 OneBot `@bot /jm下载 123`）。
    2. 剥离 Telegram 命令中的 `@bot_username` 后缀（如 `/jm下载@mybot 123`）。
    """

    @property
    def priority(self) -> int:
        return 10

    @property
    def id(self) -> str:
        return "jmdownloader:command_normalize"

    async def receive_wrapper(
        self, bot: Bot, event: Event, command: Alconna, receive: UniMessage
    ) -> UniMessage:
        segs = list(receive)
        changed = False
        adapter_name = bot.adapter.get_name()
        bot_username_raw = getattr(bot, "username", None)
        bot_username = (
            bot_username_raw.strip()
            if isinstance(bot_username_raw, str) and bot_username_raw.strip()
            else None
        )

        # 1. 剥离前导空白及针对当前机器人的前导 At 段（绝不原地修改缓存中的 UniMessage）
        while segs:
            first = segs[0]
            if isinstance(first, Text) and not first.text.strip():
                segs.pop(0)
                changed = True
                continue
            if isinstance(first, At) and first.flag == "user":
                is_self_id = first.target == str(bot.self_id)
                is_tg_self_username = (
                    adapter_name == "Telegram"
                    and bot_username is not None
                    and first.target.startswith("@")
                    and first.target[1:].casefold() == bot_username.casefold()
                )
                if is_self_id or is_tg_self_username:
                    segs.pop(0)
                    changed = True
                    if segs and isinstance(segs[0], Text):
                        stripped = segs[0].text.lstrip()
                        if stripped:
                            segs[0] = Text(stripped)
                        else:
                            segs.pop(0)
                    continue
            break

        # 2. 处理 Telegram `/cmd@bot_username` 后缀（严格比对 bot.username，未知时 fail-closed）
        if segs and isinstance(segs[0], Text) and adapter_name == "Telegram":
            prefixes = [
                p for p in (command.prefixes or []) if isinstance(p, str) and bool(p)
            ]
            check_prefixes = prefixes or ["/"]
            text = segs[0].text
            has_prefix = any(text.startswith(p) for p in check_prefixes)

            # 2a. 真实 Telegram 实体拆分：`/jm下载@my_jm_bot 123` 会被拆成
            #     [Text('/jm下载'), At('user', '@my_jm_bot'), Text(' 123')]
            if (
                has_prefix
                and len(segs) >= 2
                and not any(ch.isspace() for ch in text)
                and isinstance(segs[1], At)
                and segs[1].flag == "user"
                and segs[1].target.startswith("@")
                and len(segs[1].target) > 1
            ):
                mentioned_bot = segs[1].target[1:]
                if (
                    bot_username is not None
                    and mentioned_bot.casefold() == bot_username.casefold()
                ):
                    segs.pop(1)
                    if len(segs) >= 2 and isinstance(segs[1], Text):
                        segs[0] = Text(f"{text}{segs[1].text}")
                        segs.pop(1)
                    changed = True
                else:
                    # 指向其他机器人或本机 username 未知：粘回头部使 Alconna 拒绝匹配
                    glued = f"{text}{segs[1].target}"
                    segs.pop(1)
                    if len(segs) >= 2 and isinstance(segs[1], Text):
                        glued = f"{glued}{segs[1].text}"
                        segs.pop(1)
                    segs[0] = Text(glued)
                    changed = True
            else:
                # 2b. 单段文本形式：`/jm下载@my_jm_bot 123`
                match = _TELEGRAM_CMD_MENTION_RE.match(text)
                if match:
                    cmd_head, mentioned_bot, rest = match.groups()
                    head_has_prefix = any(
                        cmd_head.startswith(p) for p in check_prefixes
                    )
                    target_matches_self = (
                        bot_username is not None
                        and mentioned_bot.casefold() == bot_username.casefold()
                    )
                    if head_has_prefix and target_matches_self:
                        segs[0] = Text(f"{cmd_head}{rest}")
                        changed = True

        return UniMessage(segs) if changed else receive


def on_jm_alconna(
    command: Alconna,
    *,
    aliases: set[str] | None = None,
    handlers: list[Any] | None = None,
) -> type[AlconnaMatcher]:
    """统一注册 JM 插件 Alconna 命令响应器。

    不绑定 matcher 级 permission / group_scene rule，确保非命令聊天零 uninfo API 开销。
    """
    return on_alconna(
        command,
        aliases=aliases,
        extensions=[JMCommandNormalizeExtension()],
        use_cmd_start=True,
        block=True,
        auto_send_output=False,
        skip_for_unmatch=True,
        priority=5,
        handlers=handlers,
    )


async def require_session(session: SafeSessionDep, matcher: Matcher) -> None:
    """会话完整性前置检查：无法安全获取会话上下文时立即 fail-closed 终止。"""
    if session is None:
        await matcher.finish()


async def require_group_scene(session: VerifiedSession, matcher: Matcher) -> None:
    """管理命令仅在群组或频道中响应，私聊静默终止。"""
    if session.scene.is_private:
        await matcher.finish()


async def require_superuser(bot: Bot, event: Event, matcher: Matcher) -> None:
    """仅超级管理员可执行，非超管静默终止。"""
    if not await SUPERUSER(bot, event):
        await matcher.finish()


async def require_group_admin(
    bot: Bot, event: Event, session: VerifiedSession, matcher: Matcher
) -> None:
    """仅超级管理员或群组/频道管理员可执行，无权限时静默终止。"""
    if not (await SUPERUSER(bot, event) or is_admin(session)):
        await matcher.finish()


async def private_enabled_check(session: VerifiedSession, matcher: Matcher) -> None:
    """私聊功能开关检查：私聊功能禁用时终止（仅私聊触发）。"""
    if (
        session.scene.is_private
        and not get_plugin_config_cached().jmcomic_allow_private
    ):
        await matcher.finish("私聊功能已禁用")


async def group_enabled_check(
    session: VerifiedSession, matcher: Matcher, dm: DataManagerDep
) -> None:
    """群聊启用检查：群未启用时终止（仅群聊触发）。"""
    if session.scene.is_private:
        return
    group = dm.get_group(group_key(session))
    if not group.is_enabled(dm.group_mode):
        await matcher.finish("当前群聊未开启该功能")


async def user_blacklist_check(
    bot: Bot,
    event: Event,
    session: VerifiedSession,
    matcher: Matcher,
    dm: DataManagerDep,
) -> None:
    """黑名单检查：检查普通用户是否在群黑名单中（仅群聊触发，超管免受限制）。"""
    if session.scene.is_private:
        return
    if await SUPERUSER(bot, event):
        return
    group = dm.get_group(group_key(session))
    if session.user.id in group.blacklist:
        await matcher.finish("你已被拉入本群黑名单，无法使用此功能")
