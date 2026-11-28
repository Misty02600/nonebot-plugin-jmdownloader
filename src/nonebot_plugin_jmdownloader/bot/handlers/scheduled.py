"""定时任务

包含定时执行的任务，如重置用户下载次数和清理缓存。
"""

from __future__ import annotations

from nonebot import logger
from nonebot_plugin_apscheduler import scheduler

from ..dependencies import get_data_manager, get_jm_service


async def reset_user_limits() -> None:
    """每周一凌晨 0 点重置所有用户的下载次数。"""
    try:
        dm = get_data_manager()
        count = dm.users.reset_all(dm.default_user_limit)
        await dm.save_users_async()
        logger.info(f"已重置 {count} 个用户的下载次数")
    except Exception:
        logger.exception("刷新用户下载次数时出错")


async def clear_cache_dir() -> None:
    """每天凌晨 3 点清理缓存文件夹。"""
    try:
        jm = get_jm_service()
        await jm.clear_cache()
        logger.info(f"已成功清理缓存目录：{jm.output_dir}")
    except Exception:
        logger.exception("清理缓存目录失败")


scheduler.add_job(
    reset_user_limits,
    "cron",
    day_of_week="mon",
    hour=0,
    minute=0,
    id="jmdownloader_reset_user_limits",
    replace_existing=True,
    misfire_grace_time=3600,
    coalesce=True,
    max_instances=1,
)

scheduler.add_job(
    clear_cache_dir,
    "cron",
    hour=3,
    minute=0,
    id="jmdownloader_clear_cache_dir",
    replace_existing=True,
    misfire_grace_time=3600,
    coalesce=True,
    max_instances=1,
)
