"""插件共享的枚举、群配置、内容限制、用户额度与搜索会话。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import ClassVar

import msgspec


class OutputFormat(StrEnum):
    """输出文件格式"""

    PDF = "pdf"
    ZIP = "zip"

    @property
    def ext(self) -> str:
        return f".{self.value}"


class GroupListMode(StrEnum):
    """群列表模式"""

    WHITELIST = "whitelist"  # 默认允许，显式禁止的不能用
    BLACKLIST = "blacklist"  # 默认禁止，显式允许的能用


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
        photo_id: str,
        photo_tags: list[str] | None = None,
    ) -> bool:
        """检查 photo 是否受限

        当 photo ID 在禁止列表中，或 photo 包含任何禁止的标签时，返回 True。

        Args:
            photo_id: photo ID
            photo_tags: photo 的标签 ID 列表（可选）

        Returns:
            是否受限
        """
        # 检查 photo ID
        if str(photo_id) in self.restricted_ids:
            return True

        # 检查标签
        if photo_tags:
            for tag_id in photo_tags:
                if tag_id in self.restricted_tags:
                    return True

        return False

    def find_restricted_tag(
        self,
        photo_tags: list[str] | None = None,
    ) -> str | None:
        """查找第一个受限标签

        Args:
            photo_tags: photo 的标签 ID 列表

        Returns:
            第一个匹配的受限标签 ID，或 None
        """
        if not photo_tags:
            return None
        for tag_id in photo_tags:
            if tag_id in self.restricted_tags:
                return tag_id
        return None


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

    def reset_all(self, limit: int) -> int:
        count = len(self.user_limits)
        for user_id in self.user_limits:
            self.user_limits[user_id] = limit
        return count


@dataclass
class SearchSession:
    """用户搜索会话

    封装搜索状态和翻页逻辑。

    Attributes:
        query: 搜索关键词
        results: 已获取的所有结果 ID
        display_idx: 下一条待展示结果的索引
        api_page: 当前 API 页码
        page_size: 每页显示数量
        can_fetch_more: 是否允许继续取页，取尽、重复页或请求失败后停止
    """

    query: str
    results: list[str] = field(default_factory=list)
    display_idx: int = 0
    api_page: int = 1
    page_size: int = 20
    can_fetch_more: bool = field(init=False)

    # JM API 每页返回的数量（固定值）
    API_PAGE_SIZE: ClassVar[int] = 80

    def __post_init__(self) -> None:
        self.can_fetch_more = len(self.results) >= self.API_PAGE_SIZE

    def get_current_page(self) -> list[str]:
        """获取当前页的结果 ID 列表"""
        end_idx = self.display_idx + self.page_size
        return self.results[self.display_idx : end_idx]

    def has_remaining_results(self) -> bool:
        return self.display_idx < len(self.results) or self.can_fetch_more

    def needs_fetch_more(self) -> bool:
        """检查是否需要获取更多 API 数据"""
        next_end = self.display_idx + self.page_size * 2
        return next_end > len(self.results) and self.can_fetch_more

    def append_results(self, new_ids: list[str]) -> bool:
        """追加成功获取的 API 页，并更新是否允许继续取页。

        Args:
            new_ids: 新的结果 ID 列表

        Returns:
            有新 ID 时追加整页并返回 True；空页或整页 ID 均已缓存时
            返回 False，并停止后续取页。不对部分重叠的结果去重。
        """
        if not new_ids or set(new_ids).issubset(self.results):
            self.can_fetch_more = False
            return False
        self.results.extend(new_ids)
        self.api_page += 1
        self.can_fetch_more = len(new_ids) >= self.API_PAGE_SIZE
        return True

    def advance_page(self, result_count: int) -> None:
        """发送成功后按本次取出的 ID 数量推进，包含详情获取失败的条目。"""
        self.display_idx += result_count
