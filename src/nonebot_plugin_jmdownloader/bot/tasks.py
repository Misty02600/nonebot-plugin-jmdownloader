"""定时任务

包含定时执行的任务，如重置用户下载次数和清理缓存。
"""

from nonebot import logger
from nonebot_plugin_apscheduler import scheduler

from .runtime import get_output_cache, get_storage


@scheduler.scheduled_job(
    "cron", day_of_week="mon", hour=0, minute=0, id="reset_user_limits"
)
async def reset_user_limits() -> None:
    """每周一凌晨零点恢复已记录用户的下载额度。"""
    try:
        count = get_storage().reset_user_limits()
        logger.info(f"已重置 {count} 个用户的下载次数")
    except Exception as e:
        logger.error(f"刷新用户下载次数时出错：{e}")


@scheduler.scheduled_job("cron", hour=3, minute=0)
async def clear_cache_dir() -> None:
    """每天凌晨三点独占清理缓存目录。"""
    try:
        cache = get_output_cache()
        await cache.clear()
        logger.info(f"已成功清理缓存目录：{cache.output_dir}")
    except Exception as e:
        logger.error(f"清理缓存目录失败：{e}")
