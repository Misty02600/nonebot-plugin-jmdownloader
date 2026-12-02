"""实测 NoneBot 启动钩子和已注册的 APScheduler 作业。"""

import asyncio
from datetime import UTC, datetime

from .fake import write_pdf


async def test_driver_starts_before_registered_warmup_finishes(startup_probe):
    assert startup_probe.driver_started_before_warmup_finished
    assert await asyncio.to_thread(startup_probe.finished.wait, 3)


async def test_monday_job_resets_existing_user_limits_on_disk(runtime_state):
    from nonebot_plugin_apscheduler import scheduler

    from nonebot_plugin_jmdownloader.bot import tasks
    from nonebot_plugin_jmdownloader.bot.runtime import get_storage
    from nonebot_plugin_jmdownloader.infra.storage import JmStorage

    store = get_storage()
    store.users.decrease_limit(17, 3, store.default_user_limit)
    store.users.decrease_limit(29, 1, store.default_user_limit)
    store.save_users()

    job = scheduler.get_job("reset_user_limits")
    assert job is not None
    assert job.func is tasks.reset_user_limits
    next_fire = job.trigger.get_next_fire_time(None, datetime(2026, 1, 6, tzinfo=UTC))
    assert next_fire.weekday() == 0
    assert (next_fire.hour, next_fire.minute) == (0, 0)
    await job.func()

    reopened = JmStorage(runtime_state, store.default_user_limit, store.group_mode)
    assert reopened.users.user_limits == {"17": 3, "29": 3}


async def test_daily_job_clears_cache_and_keeps_user_data(runtime_state):
    from nonebot_plugin_apscheduler import scheduler

    from nonebot_plugin_jmdownloader.bot import tasks
    from nonebot_plugin_jmdownloader.bot.runtime import get_output_cache, get_storage
    from nonebot_plugin_jmdownloader.infra.storage import JmStorage

    cache = get_output_cache()
    nested = cache.output_dir / "41"
    nested.mkdir()
    write_pdf(nested / "41.pdf")
    store = get_storage()
    store.users.decrease_limit(17, 2, store.default_user_limit)
    store.save_users()

    (job,) = [job for job in scheduler.get_jobs() if job.func is tasks.clear_cache_dir]
    next_fire = job.trigger.get_next_fire_time(None, datetime(2026, 1, 6, tzinfo=UTC))
    assert (next_fire.hour, next_fire.minute) == (3, 0)
    await job.func()

    assert cache.output_dir.is_dir()
    assert not list(cache.output_dir.iterdir())
    reopened = JmStorage(runtime_state, store.default_user_limit, store.group_mode)
    assert reopened.users.get_limit(17) == 1
