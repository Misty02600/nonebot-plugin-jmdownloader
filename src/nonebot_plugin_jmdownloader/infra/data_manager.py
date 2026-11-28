"""数据持久化管理器"""

from __future__ import annotations

import asyncio
import time
import weakref
from pathlib import Path
from typing import TypeVar

import msgspec
from nonebot import logger

from ..core.data_models import GroupConfig, RestrictionConfig, UserData
from ..core.enums import GroupListMode
from .atomic_io import atomic_write_bytes

_T = TypeVar("_T")


class DataManager:
    """插件数据管理器

    职责：
    - 管理数据文件路径与安全边界
    - 原子序列化/反序列化（含损坏恢复）
    - 群配置懒加载 + 缓存
    - 异步持久化与额度预扣/退回串行保护
    """

    def __init__(
        self,
        data_dir: Path,
        default_user_limit: int,
        group_mode: GroupListMode,
    ):
        """初始化数据管理器

        Args:
            data_dir: 数据目录路径
            default_user_limit: 默认用户下载次数
            group_mode: 群列表模式（WHITELIST / BLACKLIST）
        """
        self._data_dir: Path = data_dir
        self._groups_dir: Path = data_dir / "groups"
        self._restriction_path: Path = data_dir / "restriction.json"
        self._user_path: Path = data_dir / "user.json"
        self.default_user_limit: int = default_user_limit
        self.group_mode: GroupListMode = group_mode

        # 确保目录存在（支持递归创建父目录）
        self._data_dir.mkdir(parents=True, exist_ok=True)
        self._groups_dir.mkdir(parents=True, exist_ok=True)

        # 群配置缓存
        self._groups_cache: dict[str, GroupConfig] = {}

        # 按资源粒度的异步锁（懒绑定当前运行事件循环）
        self._locks_loop: asyncio.AbstractEventLoop | None = None
        self._locks: weakref.WeakValueDictionary[str, asyncio.Lock] = (
            weakref.WeakValueDictionary()
        )

        # 加载数据
        self.restriction: RestrictionConfig = self._load(
            self._restriction_path, RestrictionConfig
        )
        self.users: UserData = self._load(self._user_path, UserData)

        # 确保默认值
        if self.restriction.ensure_defaults():
            self.save_restriction()

    # region 内部辅助

    def _get_lock(self, key: str) -> asyncio.Lock:
        """获取指定资源键对应的异步锁，跨事件循环自动重置。"""
        loop = asyncio.get_running_loop()
        if self._locks_loop is not loop:
            self._locks_loop = loop
            self._locks = weakref.WeakValueDictionary()
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    def _resolve_group_path(self, group_id: str | int) -> Path:
        """校验群 ID 并返回受限在 groups 目录内的配置路径。"""
        raw_id = str(group_id)
        if (
            not raw_id
            or not raw_id.strip()
            or raw_id != raw_id.strip()
            or "\x00" in raw_id
            or "/" in raw_id
            or "\\" in raw_id
            or ":" in raw_id
            or ".." in raw_id
            or raw_id.startswith(".")
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_id)
        ):
            raise ValueError(f"非法的群 ID: {group_id!r}")

        groups_root = self._groups_dir.resolve()
        candidate = self._groups_dir / f"{raw_id}.json"
        resolved = candidate.resolve()
        if resolved.parent != groups_root or not resolved.is_relative_to(groups_root):
            raise ValueError(f"群配置路径越界: {group_id!r}")
        return candidate

    @staticmethod
    def _next_corrupt_backup_path(path: Path) -> Path:
        ts = int(time.time())
        candidate = path.with_name(f"{path.name}.corrupt.{ts}")
        index = 1
        while candidate.exists():
            candidate = path.with_name(f"{path.name}.corrupt.{ts}.{index}")
            index += 1
        return candidate

    # endregion

    # region 序列化/反序列化

    def _load(self, path: Path, cls: type[_T]) -> _T:
        """加载数据文件；若 JSON 损坏或结构不合法则备份并回退默认值。"""
        if not path.exists():
            return cls()
        try:
            return msgspec.json.decode(path.read_bytes(), type=cls)
        except (msgspec.DecodeError, msgspec.ValidationError) as exc:
            backup_path = self._next_corrupt_backup_path(path)
            logger.error(
                f"数据文件损坏，已回退默认配置: path={path}, backup={backup_path}, error={exc}"
            )
            try:
                path.replace(backup_path)
            except OSError as move_exc:
                logger.warning(
                    f"备份损坏数据文件失败: path={path}, backup={backup_path}, error={move_exc}"
                )
            return cls()

    def _save(self, path: Path, data: object) -> None:
        """原子保存数据文件。"""
        atomic_write_bytes(path, msgspec.json.encode(data))

    async def _save_async_unlocked(self, path: Path, data: object) -> None:
        """在调用方已持有资源锁的前提下，将序列化结果异步落盘。"""
        payload = msgspec.json.encode(data)
        await asyncio.to_thread(atomic_write_bytes, path, payload)

    # endregion

    # region 群配置（懒加载）

    def get_group(self, group_id: str | int) -> GroupConfig:
        """获取群配置（懒加载）"""
        key = str(group_id)
        path = self._resolve_group_path(key)
        if key not in self._groups_cache:
            self._groups_cache[key] = self._load(path, GroupConfig)
        return self._groups_cache[key]

    def save_group(self, group_id: str | int) -> None:
        """保存群配置"""
        key = str(group_id)
        path = self._resolve_group_path(key)
        config = self.get_group(key)
        self._save(path, config)

    async def save_group_async(self, group_id: str | int) -> None:
        """异步原子保存群配置"""
        key = str(group_id)
        path = self._resolve_group_path(key)
        async with self._get_lock(f"group:{key}"):
            config = self.get_group(key)
            await self._save_async_unlocked(path, config)

    # endregion

    # region 保存与额度管理

    def save_restriction(self) -> None:
        """保存限制配置"""
        self._save(self._restriction_path, self.restriction)

    async def save_restriction_async(self) -> None:
        """异步原子保存限制配置"""
        async with self._get_lock("restriction"):
            await self._save_async_unlocked(self._restriction_path, self.restriction)

    def save_users(self) -> None:
        """保存用户数据"""
        self._save(self._user_path, self.users)

    async def save_users_async(self) -> None:
        """异步原子保存用户数据"""
        async with self._get_lock("users"):
            await self._save_async_unlocked(self._user_path, self.users)

    async def reserve_user_limit(self, user_id: str | int, count: int = 1) -> bool:
        """在用户锁内原子预扣下载额度并持久化；落盘失败时回滚内存状态。"""
        if count < 0:
            raise ValueError("count 不能为负数")
        if count == 0:
            return True
        key = str(user_id)
        async with self._get_lock("users"):
            had_key = key in self.users.user_limits
            previous = self.users.user_limits.get(key)
            if not self.users.reserve_limit(key, count, self.default_user_limit):
                return False
            try:
                await self._save_async_unlocked(self._user_path, self.users)
            except BaseException:
                if had_key and previous is not None:
                    self.users.user_limits[key] = previous
                else:
                    self.users.user_limits.pop(key, None)
                raise
            return True

    async def refund_user_limit(self, user_id: str | int, count: int = 1) -> None:
        """在用户锁内退回下载额度并持久化；落盘失败时回滚内存状态。"""
        if count < 0:
            raise ValueError("count 不能为负数")
        if count == 0:
            return
        key = str(user_id)
        async with self._get_lock("users"):
            had_key = key in self.users.user_limits
            previous = self.users.user_limits.get(key)
            self.users.refund_limit(key, count, self.default_user_limit)
            try:
                await self._save_async_unlocked(self._user_path, self.users)
            except BaseException:
                if had_key and previous is not None:
                    self.users.user_limits[key] = previous
                else:
                    self.users.user_limits.pop(key, None)
                raise

    # endregion
