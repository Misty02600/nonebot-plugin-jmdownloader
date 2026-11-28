"""搜索会话管理模块"""

from __future__ import annotations

import asyncio
import weakref

from cachetools import TTLCache

from ..core.search_session import SearchSession


class SessionCache:
    """用户搜索会话缓存

    基于有界 TTLCache，默认最大容量 2048，默认 TTL 30 分钟。
    超过 TTL 或容量上限后自动淘汰，同时提供按用户的分页互斥锁。
    """

    def __init__(
        self,
        default_page_size: int = 20,
        ttl: float = 1800,
        maxsize: int = 2048,
    ):
        if maxsize <= 0:
            raise ValueError("maxsize 必须大于 0")
        self._cache: TTLCache[str, SearchSession] = TTLCache[str, SearchSession](
            maxsize=maxsize, ttl=ttl
        )
        self.default_page_size = default_page_size
        self.maxsize = maxsize
        self._locks_loop: asyncio.AbstractEventLoop | None = None
        self._locks: weakref.WeakValueDictionary[str, asyncio.Lock] = (
            weakref.WeakValueDictionary()
        )

    def create(
        self, user_id: str | int, query: str, results: list[str]
    ) -> SearchSession:
        """创建并保存新的搜索会话"""
        session = SearchSession(
            query=query, results=results, page_size=self.default_page_size
        )
        self.set(user_id, session)
        return session

    def get(self, user_id: str | int) -> SearchSession | None:
        """获取用户的搜索会话"""
        return self._cache.get(str(user_id))

    def set(self, user_id: str | int, session: SearchSession) -> None:
        """保存用户的搜索会话"""
        self._cache[str(user_id)] = session

    def remove(self, user_id: str | int) -> None:
        """移除用户的搜索会话"""
        self._cache.pop(str(user_id), None)

    def get_lock(self, user_id: str | int) -> asyncio.Lock:
        """获取指定用户的分页互斥锁，用于串行化并发翻页请求。"""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is not None and self._locks_loop is not loop:
            self._locks_loop = loop
            self._locks = weakref.WeakValueDictionary()

        key = str(user_id)
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock
