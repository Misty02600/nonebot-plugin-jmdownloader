"""依赖注入与生命周期管理模块

采用懒加载工厂避免模块导入期产生磁盘或网络副作用，
并在驱动 startup/shutdown 阶段有序执行迁移、预热、登录与资源清理。
"""

from __future__ import annotations

import asyncio
import random
import weakref
from typing import Annotated

from arclet.alconna import Arparma
from jmcomic import JmAlbumDetail, JmPhotoDetail, MissingAlbumPhotoException
from nonebot import get_driver, get_plugin_config, logger
from nonebot.adapters import Bot
from nonebot.matcher import Matcher
from nonebot.params import Depends
from nonebot_plugin_alconna import AlconnaMatch, AlconnaMatches, At, Match
from nonebot_plugin_localstore import get_plugin_cache_dir, get_plugin_data_dir

from ..config import PluginConfig
from ..infra.data_manager import DataManager
from ..infra.jm_option import JMOptionContext
from ..infra.jm_service import JMService
from ..infra.search_session import SessionCache
from .session import is_ascii_digits, is_numeric_id_platform

# region 懒加载单例状态

_plugin_config: PluginConfig | None = None
_jm_service: JMService | None = None
_data_manager: DataManager | None = None
_sessions: SessionCache | None = None
_background_tasks: set[asyncio.Task[object]] = set()
_lifecycle_registered: bool = False

_user_download_locks_loop: asyncio.AbstractEventLoop | None = None
_user_download_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = (
    weakref.WeakValueDictionary()
)


def get_plugin_config_cached() -> PluginConfig:
    """懒加载并缓存插件配置。"""
    global _plugin_config
    if _plugin_config is None:
        _plugin_config = get_plugin_config(PluginConfig)
    return _plugin_config


def get_jm_service() -> JMService:
    """懒加载并获取共享的 JMService 实例。"""
    global _jm_service
    if _jm_service is None:
        cfg = get_plugin_config_cached()
        cache_dir = get_plugin_cache_dir().as_posix()
        option_config = JMOptionContext(
            cache_dir=cache_dir,
            output_format=cfg.jmcomic_output_format,
            zip_password=cfg.jmcomic_zip_password,
            pdf_password=cfg.jmcomic_pdf_password,
            log=cfg.jmcomic_log,
            proxies=cfg.jmcomic_proxies,
            thread_count=cfg.jmcomic_thread_count,
            username=cfg.jmcomic_username,
            password=cfg.jmcomic_password,
            modify_md5=cfg.jmcomic_modify_real_md5,
        )
        _jm_service = JMService(option_config, logger)
    return _jm_service


def get_data_manager() -> DataManager:
    """懒加载并获取共享的 DataManager 实例。"""
    global _data_manager
    if _data_manager is None:
        cfg = get_plugin_config_cached()
        _data_manager = DataManager(
            data_dir=get_plugin_data_dir(),
            default_user_limit=cfg.jmcomic_user_limits,
            group_mode=cfg.jmcomic_group_list_mode,
        )
    return _data_manager


def get_sessions() -> SessionCache:
    """懒加载并获取共享的 SessionCache 实例。"""
    global _sessions
    if _sessions is None:
        cfg = get_plugin_config_cached()
        _sessions = SessionCache(default_page_size=cfg.jmcomic_results_per_page)
    return _sessions


def get_user_download_lock(user_id: str) -> asyncio.Lock:
    """获取按用户粒度的下载互斥锁，防止单用户并发下载触发配额竞争与资源打满。"""
    global _user_download_locks_loop, _user_download_locks
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop is not None and _user_download_locks_loop is not loop:
        _user_download_locks_loop = loop
        _user_download_locks = weakref.WeakValueDictionary()

    lock = _user_download_locks.get(user_id)
    if lock is None:
        lock = asyncio.Lock()
        _user_download_locks[user_id] = lock
    return lock


JmServiceDep = Annotated[JMService, Depends(get_jm_service)]
DataManagerDep = Annotated[DataManager, Depends(get_data_manager)]
SessionsDep = Annotated[SessionCache, Depends(get_sessions)]

# endregion

# region 生命周期钩子


async def _on_startup() -> None:
    """启动时有序执行旧数据迁移、服务初始化及后台客户端预热与登录。"""
    from ..migration import run_migration

    await asyncio.to_thread(run_migration)
    await asyncio.to_thread(get_data_manager)
    jm = await asyncio.to_thread(get_jm_service)
    get_sessions()

    async def _init_jm_background() -> None:
        await jm.warmup()
        await jm.login_if_configured()

    task = asyncio.create_task(_init_jm_background())
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


async def _on_shutdown() -> None:
    """关闭时取消后台初始化任务并释放 JMService 共享资源。"""
    for task in list(_background_tasks):
        task.cancel()
    _background_tasks.clear()
    if _jm_service is not None:
        await _jm_service.aclose()


def _register_lifecycle_hooks() -> None:
    global _lifecycle_registered
    if _lifecycle_registered:
        return
    try:
        driver = get_driver()
    except ValueError:
        return
    driver.on_startup(_on_startup)
    driver.on_shutdown(_on_shutdown)
    _lifecycle_registered = True


_register_lifecycle_hooks()

# endregion

# region NoneBot 通用依赖


def get_random_nickname() -> str:
    """获取一个随机机器人昵称。"""
    try:
        driver_config = get_driver().config
        nicknames = getattr(driver_config, "nickname", set()) or {"猫猫"}
    except ValueError:
        nicknames = {"猫猫"}
    return random.choice(tuple(nicknames))


RandomNickname = Annotated[str, Depends(get_random_nickname)]

# endregion

# region 目标用户解析


async def resolve_target_user_id(
    bot: Bot,
    matcher: Matcher,
    target_match: Match[At | str],
) -> str:
    """从 Alconna Match[At | str] 中解析并校验目标用户 ID。"""
    if not target_match.available:
        await matcher.finish("请使用@或用户ID指定目标用户")

    raw_target = target_match.result
    if isinstance(raw_target, At):
        if (
            raw_target.flag != "user"
            or raw_target.target == str(bot.self_id)
            or raw_target.target.startswith("@")
        ):
            await matcher.finish("无法从该 @ 获取用户 ID，请直接填写用户 ID")
        uid = raw_target.target.strip()
    else:
        uid = str(raw_target).strip()
        if not uid:
            await matcher.finish("请使用@或用户ID指定目标用户")
        if uid.startswith("@"):
            await matcher.finish("无法从该 @ 获取用户 ID，请直接填写用户 ID")

    if not uid or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in uid):
        await matcher.finish("请输入有效的用户 ID")

    if is_numeric_id_platform(bot.adapter.get_name()) and not is_ascii_digits(uid):
        await matcher.finish("请输入有效的用户 ID")

    return uid


async def target_user_id(
    bot: Bot,
    matcher: Matcher,
    target: Match[At | str] = AlconnaMatch("target"),
) -> str:
    """依赖注入包装器：优先提取 At 中的用户 ID，并校验平台 ID 格式。"""
    return await resolve_target_user_id(bot, matcher, target)


TargetUserId = Annotated[str, Depends(target_user_id)]

# endregion

# region Photo


async def get_photo(
    matcher: Matcher,
    jm: JmServiceDep,
    arp: Arparma = AlconnaMatches(),
    photo_id_match: Match[str] = AlconnaMatch("photo_id"),
    extra_match: Match[tuple[str, ...]] = AlconnaMatch("extra"),
) -> JmPhotoDetail:
    """从 Alconna 命令参数获取 Photo（严格 ASCII 数字校验 + API 调用）。"""
    photo_id = photo_id_match.result.strip() if photo_id_match.available else ""
    has_extra = extra_match.available and any(
        token.strip() for token in extra_match.result
    )
    raw_extra = arp.all_matched_args.get("$extra") or []
    has_raw_extra = any(
        not (isinstance(item, str) and not item.strip()) for item in raw_extra
    )
    if not is_ascii_digits(photo_id) or has_extra or has_raw_extra:
        await matcher.finish("请输入有效的jm号")

    try:
        return await jm.get_photo(photo_id)
    except MissingAlbumPhotoException:
        await matcher.finish("未查找到本子")
    except Exception:
        logger.warning(f"获取本子信息失败: photo_id={photo_id}", exc_info=True)
        await matcher.finish("查询时发生错误")


Photo = Annotated[JmPhotoDetail, Depends(get_photo)]

# endregion

# region Album


def parse_episode_selection(text: str, total: int) -> list[int]:
    """解析章节选择字符串，返回从 0 开始的索引列表。

    支持格式：
    - "1-5" -> [0, 1, 2, 3, 4]
    - "1,3,5" -> [0, 2, 4]
    - "1-3,5,7" -> [0, 1, 2, 4, 6]

    Raises:
        ValueError: 格式无效或章节号越界
    """
    indices: set[int] = set()
    for part in text.split(","):
        part = part.strip()
        if "-" in part:
            start_s, end_s = part.split("-", 1)
            start_s = start_s.strip()
            end_s = end_s.strip()
            if not is_ascii_digits(start_s) or not is_ascii_digits(end_s):
                raise ValueError(f"无效的范围格式: {part}")
            start, end = int(start_s), int(end_s)
            if start < 1 or end > total or start > end:
                raise ValueError(f"章节范围 {start}-{end} 超出范围(共{total}话)")
            indices.update(range(start - 1, end))
        elif is_ascii_digits(part):
            num = int(part)
            if num < 1 or num > total:
                raise ValueError(f"章节 {num} 超出范围(共{total}话)")
            indices.add(num - 1)
        else:
            raise ValueError(f"无效的章节格式: {part}")
    return sorted(indices)


async def get_album_with_selection(
    matcher: Matcher,
    jm: JmServiceDep,
    album_id_match: Match[str] = AlconnaMatch("album_id"),
    episodes_match: Match[tuple[str, ...]] = AlconnaMatch("episodes"),
) -> tuple[JmAlbumDetail, list[int] | None]:
    """从 Alconna 命令参数获取 Album 和可选的章节选择。"""
    album_id = album_id_match.result.strip() if album_id_match.available else ""
    if not is_ascii_digits(album_id):
        await matcher.finish("请输入有效的jm号")

    try:
        album = await jm.get_album(album_id)
    except MissingAlbumPhotoException:
        await matcher.finish("未查找到本子集")
    except Exception:
        logger.warning(f"获取本子集信息失败: album_id={album_id}", exc_info=True)
        await matcher.finish("查询时发生错误")

    episodes: list[int] | None = None
    if episodes_match.available and episodes_match.result:
        episode_text = " ".join(episodes_match.result).strip()
        if episode_text:
            try:
                episodes = parse_episode_selection(
                    episode_text, len(album.episode_list)
                )
            except ValueError as e:
                await matcher.finish(str(e))

    return album, episodes


AlbumWithSelection = Annotated[
    tuple[JmAlbumDetail, list[int] | None], Depends(get_album_with_selection)
]

# endregion
