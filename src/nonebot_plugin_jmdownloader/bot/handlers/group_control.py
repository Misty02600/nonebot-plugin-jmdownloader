"""群功能控制命令

jm启用群、jm禁用群、开启jm、关闭jm、jm设置文件夹 命令。
"""

from __future__ import annotations

from arclet.alconna import Alconna, AllParam, Args, CommandMeta, MultiVar
from nonebot import logger
from nonebot.adapters import Bot, Event
from nonebot.exception import ActionFailed, ApiNotAvailable, NetworkError
from nonebot.matcher import Matcher
from nonebot_plugin_alconna import Match, UniMessage
from nonebot_plugin_waiter import waiter

from .. import DataManagerDep, VerifiedSession
from ..session import get_safe_session, group_key, is_ascii_digits, is_onebot_v11
from .common import (
    on_jm_alconna,
    require_group_admin,
    require_group_scene,
    require_session,
    require_superuser,
)

# region 辅助函数


def _find_folder_id_in_root(root_data: object, folder_name: str) -> str | None:
    """从 get_group_root_files 返回结果中安全查找指定名称的文件夹 ID。"""
    if not isinstance(root_data, dict):
        return None
    folders = root_data.get("folders") or []
    if not isinstance(folders, list):
        return None
    for folder_item in folders:
        if not isinstance(folder_item, dict):
            continue
        if folder_item.get("folder_name") == folder_name:
            folder_id = folder_item.get("folder_id") or folder_item.get("folderId")
            if isinstance(folder_id, str) and folder_id:
                return folder_id
    return None


def _extract_created_folder_id(create_result: object) -> tuple[bool, str | None]:
    """兼容 NapCat / LLOneBot / Lagrange / go-cqhttp 的 create_group_file_folder 返回结构。

    Returns:
        (api_ok, folder_id): api_ok 为 False 表示协议明确返回失败码；
        folder_id 为 None 时可由调用方回查根目录文件夹列表补取。
    """
    if create_result is None:
        return True, None
    if not isinstance(create_result, dict):
        return False, None

    # NapCat: {"result": {"retCode": 0, ...}, "groupItem": {"folderInfo": {"folderId": "..."}}}
    result_obj = create_result.get("result")
    if isinstance(result_obj, dict):
        ret_code = result_obj.get("retCode")
        if ret_code is not None and ret_code != 0:
            return False, None

    retcode = create_result.get("retcode")
    if retcode is not None and retcode != 0:
        return False, None

    group_item = create_result.get("groupItem")
    if isinstance(group_item, dict):
        folder_info = group_item.get("folderInfo")
        if isinstance(folder_info, dict):
            fid = folder_info.get("folderId") or folder_info.get("folder_id")
            if isinstance(fid, str) and fid:
                return True, fid

    for container in (
        create_result,
        create_result.get("data"),
        create_result.get("folderInfo"),
    ):
        if isinstance(container, dict):
            fid = container.get("folder_id") or container.get("folderId")
            if isinstance(fid, str) and fid:
                return True, fid

    return True, None


# endregion

# region 事件处理函数


async def set_folder_handler(
    bot: Bot,
    session: VerifiedSession,
    matcher: Matcher,
    folder_name: Match[UniMessage],
    dm: DataManagerDep,
) -> None:
    """设置本子储存文件夹（仅 OneBot V11 群文件支持）。"""
    if not is_onebot_v11(session):
        await matcher.finish("指定文件夹上传仅支持 OneBot V11 群文件")

    folder_text = (
        folder_name.result.extract_plain_text().strip() if folder_name.available else ""
    )
    if not folder_text:
        await matcher.finish("请输入要设置的文件夹名称")

    key = group_key(session)
    group_config = dm.get_group(key)
    group_id = int(session.scene.id)
    found_folder_id: str | None = None

    try:
        root_data = await bot.call_api("get_group_root_files", group_id=group_id)
        found_folder_id = _find_folder_id_in_root(root_data, folder_text)
    except (ActionFailed, NetworkError, ApiNotAvailable) as e:
        logger.warning(f"获取群根目录文件夹信息失败：{e}")

    if found_folder_id:
        group_config.folder_id = found_folder_id
        await dm.save_group_async(key)
        await matcher.finish("已设置本子储存文件夹")

    try:
        create_result = await bot.call_api(
            "create_group_file_folder", group_id=group_id, folder_name=folder_text
        )
    except (ActionFailed, NetworkError, ApiNotAvailable):
        logger.warning("创建文件夹失败", exc_info=True)
        await matcher.finish("未找到该文件夹,主动创建文件夹失败")

    api_ok, created_folder_id = _extract_created_folder_id(create_result)
    if not api_ok:
        await matcher.finish("未找到该文件夹,主动创建文件夹失败")

    if not created_folder_id:
        try:
            refreshed_root = await bot.call_api(
                "get_group_root_files", group_id=group_id
            )
            created_folder_id = _find_folder_id_in_root(refreshed_root, folder_text)
        except (ActionFailed, NetworkError, ApiNotAvailable) as e:
            logger.warning(f"创建后重新查询群文件夹失败：{e}")

    if not created_folder_id:
        await matcher.finish("未找到该文件夹,主动创建文件夹失败")

    group_config.folder_id = created_folder_id
    await dm.save_group_async(key)
    await matcher.finish("已设置本子储存文件夹")


async def enable_groups_handler(
    session: VerifiedSession,
    matcher: Matcher,
    groups: Match[tuple[str, ...]],
    dm: DataManagerDep,
) -> None:
    """启用指定群号，可用空格隔开多个群。"""
    raw_groups = groups.result if groups.available else ()
    onebot = is_onebot_v11(session)
    group_ids = [
        g.strip()
        for g in raw_groups
        if g.strip() and (not onebot or is_ascii_digits(g.strip()))
    ]
    if not group_ids:
        await matcher.finish("请输入有效的群号。可以用空格隔开多个群")

    for group_id_str in group_ids:
        key = group_key(session, group_id_str)
        dm.get_group(key).enabled = True
        await dm.save_group_async(key)

    await matcher.finish("以下群已启用jm插件功能：\n" + " ".join(group_ids))


async def disable_groups_handler(
    session: VerifiedSession,
    matcher: Matcher,
    groups: Match[tuple[str, ...]],
    dm: DataManagerDep,
) -> None:
    """禁用指定群号，可用空格隔开多个群。"""
    raw_groups = groups.result if groups.available else ()
    onebot = is_onebot_v11(session)
    group_ids = [
        g.strip()
        for g in raw_groups
        if g.strip() and (not onebot or is_ascii_digits(g.strip()))
    ]
    if not group_ids:
        await matcher.finish("请输入有效的群号。可以用空格隔开多个群")

    for group_id_str in group_ids:
        key = group_key(session, group_id_str)
        dm.get_group(key).enabled = False
        await dm.save_group_async(key)

    await matcher.finish("以下群已禁用jm插件功能：\n" + " ".join(group_ids))


async def enable_here_handler(
    session: VerifiedSession, matcher: Matcher, dm: DataManagerDep
) -> None:
    """启用当前群。"""
    key = group_key(session)
    group = dm.get_group(key)
    group.enabled = True
    await dm.save_group_async(key)
    await matcher.finish("已启用本群jm功能！")


async def disable_here_handler(
    bot: Bot,
    session: VerifiedSession,
    matcher: Matcher,
    dm: DataManagerDep,
) -> None:
    """通过严格绑定发起用户与发起场景的 waiter 进行二次确认后关闭当前群功能。"""
    origin_user_id = session.user.id
    origin_group_key = group_key(session)
    origin_bot_id = bot.self_id
    origin_adapter = bot.adapter.get_name()

    @waiter(waits=["message"], matcher=matcher, keep_session=False, block=True)
    async def confirm_waiter(reply_bot: Bot, reply_event: Event) -> str | None:
        if (
            reply_bot.self_id != origin_bot_id
            or reply_bot.adapter.get_name() != origin_adapter
        ):
            return None
        try:
            if reply_event.get_user_id() != origin_user_id:
                return None
        except ValueError:
            return None

        reply_session = await get_safe_session(reply_bot, reply_event)
        if reply_session is None or reply_session.scene.is_private:
            return None
        if (
            reply_session.user.id != origin_user_id
            or group_key(reply_session) != origin_group_key
        ):
            return None
        return reply_event.get_message().extract_plain_text().strip()

    await matcher.send("禁用后只能请求神秘存在再次开启该功能！发送'确认'关闭")
    resp = await confirm_waiter.wait(timeout=60)
    if resp is None:
        await matcher.finish("操作已超时，已取消关闭本群jm功能")
    if resp != "确认":
        await matcher.finish("已取消关闭本群jm功能")

    group = dm.get_group(origin_group_key)
    group.enabled = False
    await dm.save_group_async(origin_group_key)
    await matcher.finish("已禁用本群jm功能！")


# endregion

# region 命令注册

jm_set_folder = on_jm_alconna(
    Alconna(
        "jm设置文件夹",
        Args["folder_name?", AllParam],
        meta=CommandMeta(strict=False),
    ),
    aliases={"JM设置文件夹", "Jm设置文件夹", "jM设置文件夹"},
    handlers=[
        require_session,
        require_group_scene,
        require_group_admin,
        set_folder_handler,
    ],
)

jm_enable_group = on_jm_alconna(
    Alconna(
        "jm启用群",
        Args["groups?", MultiVar(str, "*")],
        meta=CommandMeta(strict=False),
    ),
    aliases={
        "JM启用群",
        "Jm启用群",
        "jM启用群",
        "jm开启群",
        "JM开启群",
        "Jm开启群",
        "jM开启群",
    },
    handlers=[require_superuser, require_session, enable_groups_handler],
)

jm_disable_group = on_jm_alconna(
    Alconna(
        "jm禁用群",
        Args["groups?", MultiVar(str, "*")],
        meta=CommandMeta(strict=False),
    ),
    aliases={
        "JM禁用群",
        "Jm禁用群",
        "jM禁用群",
        "jm关闭群",
        "JM关闭群",
        "Jm关闭群",
        "jM关闭群",
    },
    handlers=[require_superuser, require_session, disable_groups_handler],
)

jm_enable_here = on_jm_alconna(
    Alconna("开启jm"),
    aliases={"开启JM", "开启Jm", "开启jM"},
    handlers=[
        require_superuser,
        require_session,
        require_group_scene,
        enable_here_handler,
    ],
)

jm_disable_here = on_jm_alconna(
    Alconna("关闭jm"),
    aliases={"关闭JM", "关闭Jm", "关闭jM"},
    handlers=[
        require_session,
        require_group_scene,
        require_group_admin,
        disable_here_handler,
    ],
)

# endregion
