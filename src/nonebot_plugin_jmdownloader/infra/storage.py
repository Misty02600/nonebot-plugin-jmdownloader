"""群配置、内容限制和用户额度的 JSON 存储。"""

from __future__ import annotations

from pathlib import Path
from typing import TypeVar

import msgspec
from boltons.fileutils import atomic_save

from ..models import GroupConfig, GroupListMode, RestrictionConfig, UserData
from .migration import migrate_legacy_data

StoredModel = TypeVar("StoredModel", bound=msgspec.Struct)


class JmStorage:
    """加载全局限制和用户额度，按群号缓存配置并原子写入 JSON。"""

    def __init__(
        self,
        data_dir: Path,
        default_user_limit: int,
        group_mode: GroupListMode,
    ):
        """迁移旧数据后加载限制和额度。

        Args:
            data_dir: 数据目录路径
            default_user_limit: 默认用户下载次数
            group_mode: 群列表模式（WHITELIST / BLACKLIST）
        """
        self._groups_dir: Path = data_dir / "groups"
        self._restriction_path: Path = data_dir / "restriction.json"
        self._user_path: Path = data_dir / "user.json"
        self.default_user_limit: int = default_user_limit
        self.group_mode: GroupListMode = group_mode

        self._groups_dir.mkdir(parents=True, exist_ok=True)
        migrate_legacy_data(
            data_dir, self._groups_dir, self._restriction_path, self._user_path
        )

        self._groups_cache: dict[str, GroupConfig] = {}
        self.restriction: RestrictionConfig = self._load(
            self._restriction_path, RestrictionConfig
        )
        self.users: UserData = self._load(self._user_path, UserData)

        if self.restriction.ensure_defaults():
            self.save_restriction()

    def _load(self, path: Path, cls: type[StoredModel]) -> StoredModel:
        """加载数据文件"""
        if path.exists():
            return msgspec.json.decode(path.read_bytes(), type=cls)
        return cls()

    def _save(self, path: Path, data: msgspec.Struct) -> None:
        """原子保存数据文件"""
        with atomic_save(str(path), text_mode=False) as f:
            f.write(msgspec.json.encode(data))  # pyright: ignore[reportOptionalMemberAccess]

    def get_group(self, group_id: str | int) -> GroupConfig:
        """获取群配置（懒加载）"""
        group_id = str(group_id)
        if group_id not in self._groups_cache:
            path = self._groups_dir / f"{group_id}.json"
            self._groups_cache[group_id] = self._load(path, GroupConfig)
        return self._groups_cache[group_id]

    def save_group(self, group_id: str | int) -> None:
        """保存群配置"""
        group_id = str(group_id)
        config = self.get_group(group_id)
        path = self._groups_dir / f"{group_id}.json"
        self._save(path, config)

    def save_restriction(self) -> None:
        """保存限制配置"""
        self._save(self._restriction_path, self.restriction)

    def save_users(self) -> None:
        """保存用户数据"""
        self._save(self._user_path, self.users)

    def reset_user_limits(self) -> int:
        """将已记录用户恢复为默认额度，写盘后返回处理人数。"""
        count = self.users.reset_all(self.default_user_limit)
        self.save_users()
        return count
