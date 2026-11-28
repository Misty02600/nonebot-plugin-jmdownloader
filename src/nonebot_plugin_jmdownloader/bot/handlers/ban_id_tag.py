"""内容过滤命令

jm禁用id、jm禁用tag 命令。
"""

from __future__ import annotations

from arclet.alconna import Alconna, Args, CommandMeta, MultiVar
from nonebot.matcher import Matcher
from nonebot_plugin_alconna import Match

from .. import DataManagerDep
from ..session import is_ascii_digits
from .common import on_jm_alconna, require_superuser

# region 事件处理函数


async def forbid_ids_handler(
    matcher: Matcher, ids: Match[tuple[str, ...]], dm: DataManagerDep
) -> None:
    """禁用指定的 jm 号。"""
    raw_ids = ids.result if ids.available else ()
    jm_ids = [token.strip() for token in raw_ids if is_ascii_digits(token.strip())]
    if not jm_ids:
        await matcher.finish("请输入有效的jm号。可以用空格隔开多个jm号")

    for jm_id in jm_ids:
        dm.restriction.restricted_ids.add(jm_id)
    await dm.save_restriction_async()

    await matcher.finish("以下jm号已加入禁止下载列表：\n" + " ".join(jm_ids))


async def forbid_tags_handler(
    matcher: Matcher, tags: Match[tuple[str, ...]], dm: DataManagerDep
) -> None:
    """禁用指定的 tag。"""
    raw_tags = tags.result if tags.available else ()
    valid_tags = [token.strip() for token in raw_tags if token.strip()]
    if not valid_tags:
        await matcher.finish("请输入有效的tag。可以用空格隔开多个tag")

    for tag in valid_tags:
        dm.restriction.restricted_tags.add(tag)
    await dm.save_restriction_async()

    await matcher.finish("以下tag已加入禁止下载列表：\n" + " ".join(valid_tags))


# endregion

# region 命令注册

jm_forbid_id = on_jm_alconna(
    Alconna(
        "jm禁用id",
        Args["ids?", MultiVar(str, "*")],
        meta=CommandMeta(strict=False),
    ),
    aliases={"JM禁用id", "jm禁用ID", "JM禁用ID", "Jm禁用id", "Jm禁用ID"},
    handlers=[require_superuser, forbid_ids_handler],
)

jm_forbid_tag = on_jm_alconna(
    Alconna(
        "jm禁用tag",
        Args["tags?", MultiVar(str, "*")],
        meta=CommandMeta(strict=False),
    ),
    aliases={"JM禁用tag", "jm禁用TAG", "JM禁用TAG", "Jm禁用tag", "Jm禁用TAG"},
    handlers=[require_superuser, forbid_tags_handler],
)

# endregion
