"""NoneBot 启动时在后台预热 JMComic 客户端。"""

import asyncio

from nonebot import get_driver

from .runtime import get_jm_client

_background_tasks: set[asyncio.Task[bool]] = set()


@get_driver().on_startup
async def warmup_jm_client() -> None:
    """安排后台预热，让 Bot 启动与 SDK 建立连接并行。"""
    task = asyncio.create_task(get_jm_client().warmup())
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
