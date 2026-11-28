"""领域数据模型

定义业务实体的结构，不包含持久化逻辑。
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, ClassVar

import msgspec

if TYPE_CHECKING:
    from .enums import GroupListMode

# region GroupConfig


class GroupConfig(msgspec.Struct, omit_defaults=True):
    """单个群的配置数据

    Attributes:
        folder_id: 群文件夹 ID
        enabled: 是否启用功能（UNSET 表示使用默认值）
        blacklist: 群黑名单用户 ID 集合
    """

    folder_id: str | None = None
    enabled: bool | msgspec.UnsetType = msgspec.UNSET
    blacklist: set[str] = msgspec.field(default_factory=set)

    def is_enabled(self, mode: GroupListMode) -> bool:
        """根据列表模式检查群是否启用功能

        Args:
            mode: 群列表模式（WHITELIST / BLACKLIST）

        Returns:
            是否启用功能
        """
        # StrEnum 的 value 就是字符串，直接比较值
        match (str(mode), self.enabled):
            # 白名单模式：True 和 UNSET 可以，False 不能
            case ("whitelist", False):
                return False
            case ("whitelist", _):  # True or UNSET
                return True
            # 黑名单模式：只有 True 可以
            case ("blacklist", True):
                return True
            case _:  # blacklist + (False or UNSET)
                return False


# endregion


# region RestrictionConfig


class RestrictionConfig(msgspec.Struct, omit_defaults=True):
    """内容限制配置"""

    DEFAULT_RESTRICTED_TAGS: ClassVar[frozenset[str]] = frozenset(
        {
            "獵奇",
            "重口",
            "YAOI",
            "yaoi",
            "男同",
            "血腥",
            "猎奇",
            "虐杀",
            "恋尸癖",
        }
    )
    DEFAULT_RESTRICTED_IDS: ClassVar[frozenset[str]] = frozenset(
        {
            "136494",
            "323666",
            "350234",
            "363848",
            "405848",
            "454278",
            "481481",
            "559716",
            "611650",
            "629252",
            "69658",
            "626487",
            "400002",
            "208092",
            "253199",
            "382596",
            "418600",
            "279464",
            "565616",
            "222458",
        }
    )

    restricted_tags: set[str] = msgspec.field(default_factory=set)
    restricted_ids: set[str] = msgspec.field(default_factory=set)

    def ensure_defaults(self) -> bool:
        """确保默认受限标签和 ID 存在"""
        modified = False
        if not self.restricted_tags:
            self.restricted_tags = set(self.DEFAULT_RESTRICTED_TAGS)
            modified = True
        if not self.restricted_ids:
            self.restricted_ids = set(self.DEFAULT_RESTRICTED_IDS)
            modified = True
        return modified

    def is_photo_restricted(
        self,
        photo_id: str | int,
        tags: Iterable[str] | None = None,
        *,
        album_id: str | int | None = None,
        extra_ids: Iterable[str | int] | None = None,
    ) -> bool:
        """检查 photo / album 及其关联 ID 与标签是否受限。

        当 photo_id、album_id 或 extra_ids 命中禁止列表，
        或 tags 中包含任意受限标签（忽略大小写）时返回 True。
        """
        candidate_ids = [str(photo_id)]
        if album_id is not None:
            candidate_ids.append(str(album_id))
        if extra_ids is not None:
            candidate_ids.extend(str(eid) for eid in extra_ids if eid is not None)

        if any(cid and cid in self.restricted_ids for cid in candidate_ids):
            return True

        return self.find_restricted_tag(tags) is not None

    def find_restricted_tag(
        self,
        tags: Iterable[str] | None = None,
    ) -> str | None:
        """查找第一个受限标签（忽略大小写）。"""
        if not tags or not self.restricted_tags:
            return None
        normalized_restricted = {
            tag.strip().casefold()
            for tag in self.restricted_tags
            if isinstance(tag, str) and tag.strip()
        }
        if not normalized_restricted:
            return None
        for tag in tags:
            if not isinstance(tag, str):
                continue
            normalized = tag.strip().casefold()
            if normalized and normalized in normalized_restricted:
                return tag
        return None


# endregion


# region UserData


class UserData(msgspec.Struct, omit_defaults=True):
    """用户数据"""

    user_limits: dict[str, int] = msgspec.field(default_factory=dict)

    def get_limit(self, user_id: str | int, default: int = 5) -> int:
        """获取用户剩余次数"""
        return self.user_limits.get(str(user_id), default)

    def has_limit(self, user_id: str | int, default: int = 5) -> bool:
        """检查用户是否有剩余次数"""
        return self.get_limit(user_id, default) > 0

    def decrease_limit(
        self, user_id: str | int, amount: int = 1, default: int = 5
    ) -> int:
        user_id = str(user_id)
        current = self.get_limit(user_id, default)
        new_limit = max(0, current - amount)
        self.user_limits[user_id] = new_limit
        return new_limit

    def reserve_limit(
        self, user_id: str | int, count: int = 1, default_limit: int = 5
    ) -> bool:
        """检查并扣减指定次数，额度不足时返回 False 且不修改记录。"""
        if count < 0:
            raise ValueError("count 不能为负数")
        if count == 0:
            return True
        key = str(user_id)
        current = self.get_limit(key, default_limit)
        if current < count:
            return False
        self.user_limits[key] = current - count
        return True

    def refund_limit(
        self, user_id: str | int, count: int = 1, default_limit: int = 5
    ) -> None:
        """退回指定次数，上限不超过 default_limit。"""
        if count < 0:
            raise ValueError("count 不能为负数")
        if count == 0:
            return
        key = str(user_id)
        current = self.get_limit(key, default_limit)
        self.user_limits[key] = min(default_limit, current + count)

    def reset_all(self, limit: int) -> int:
        count = len(self.user_limits)
        for user_id in self.user_limits:
            self.user_limits[user_id] = limit
        return count


# endregion
