"""数据迁移模块

处理旧版本数据格式的迁移。
插件启动时调用 run_migration() 检测并执行迁移。
"""

from __future__ import annotations

import contextlib
import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

import msgspec

from .infra.atomic_io import atomic_write_bytes

if TYPE_CHECKING:
    from loguru import Logger

_SAFE_GROUP_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_LEGACY_RESERVED_KEYS = frozenset(
    {
        "restricted_tags",
        "restricted_ids",
        "forbidden_albums",
        "user_limits",
    }
)


def run_migration() -> None:
    """插件启动时运行迁移检测

    自动获取数据目录和 logger，检测并迁移旧数据。
    """
    from nonebot import logger, require

    require("nonebot_plugin_localstore")
    from nonebot_plugin_localstore import get_plugin_data_dir

    data_dir = get_plugin_data_dir()
    groups_dir = data_dir / "groups"
    restriction_path = data_dir / "restriction.json"
    user_path = data_dir / "user.json"

    # 确保目录存在
    data_dir.mkdir(parents=True, exist_ok=True)
    groups_dir.mkdir(parents=True, exist_ok=True)

    migrate_legacy_data(data_dir, groups_dir, restriction_path, user_path, logger)


def migrate_legacy_data(
    data_dir: Path,
    groups_dir: Path,
    restriction_path: Path,
    user_path: Path,
    logger: Logger,
) -> None:
    """检测并迁移旧格式数据

    支持的旧格式：
    - jmcomic_data.json（最旧）
    - group.json / config.json（过渡版本）
    """
    # 导入数据模型（避免循环导入）
    from .core.data_models import GroupConfig, RestrictionConfig, UserData

    # 以 restriction.json 作为迁移提交标记：仅当其存在时视为已完成迁移
    if restriction_path.exists():
        return

    # 尝试迁移各种旧格式
    legacy_path = data_dir / "jmcomic_data.json"
    if legacy_path.exists():
        _migrate_from_legacy_format(
            legacy_path,
            groups_dir,
            restriction_path,
            user_path,
            logger,
            RestrictionConfig,
            GroupConfig,
            UserData,
        )
        return

    old_group_path = data_dir / "group.json"
    if old_group_path.exists():
        _migrate_from_group_json(
            old_group_path,
            groups_dir,
            restriction_path,
            logger,
            RestrictionConfig,
            GroupConfig,
        )
        return

    old_config_path = data_dir / "config.json"
    if old_config_path.exists():
        _migrate_from_group_json(
            old_config_path,
            groups_dir,
            restriction_path,
            logger,
            RestrictionConfig,
            GroupConfig,
        )


def _read_legacy_dict(path: Path, logger: Logger) -> dict[str, Any] | None:
    """以 UTF-8 (兼容 BOM) 读取旧 JSON 文件并校验顶层为 dict。"""
    with path.open("r", encoding="utf-8-sig") as f:
        raw = json.load(f)
    if not isinstance(raw, dict):
        logger.error(
            f"旧数据文件根节点不是 JSON 对象，跳过迁移: path={path}, type={type(raw).__name__}"
        )
        return None
    return raw


def _coerce_str_set(raw: object, field_name: str, logger: Logger) -> set[str]:
    """将旧数据中的列表/集合严格清洗为 set[str]，无效条目记录告警并跳过。"""
    if raw is None:
        return set()
    if not isinstance(raw, (list, set, tuple)):
        logger.warning(
            f"迁移字段 {field_name} 类型无效（期望数组，实际 {type(raw).__name__}），已跳过"
        )
        return set()

    result: set[str] = set()
    for item in raw:
        if item is None or isinstance(item, bool) or not isinstance(item, (str, int)):
            logger.warning(f"迁移字段 {field_name} 包含无效条目 {item!r}，已跳过")
            continue
        text = str(item).strip()
        if not text:
            logger.warning(f"迁移字段 {field_name} 包含空条目，已跳过")
            continue
        result.add(text)
    return result


def _coerce_optional_str(raw: object, field_name: str, logger: Logger) -> str | None:
    """将旧数据中的可选字符串字段严格清洗为 str | None。"""
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool) or not isinstance(raw, (str, int)):
        logger.warning(
            f"迁移字段 {field_name} 类型无效（{type(raw).__name__}），已重置为 None"
        )
        return None
    return str(raw)


def _coerce_enabled(
    raw: object, group_id: str, logger: Logger
) -> bool | msgspec.UnsetType:
    """将旧数据中的群 enabled 字段严格清洗为 bool 或 UNSET。"""
    if raw is None:
        return msgspec.UNSET
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int) and raw in (0, 1):
        return bool(raw)
    if isinstance(raw, str):
        normalized = raw.strip().lower()
        if normalized in ("true", "1"):
            return True
        if normalized in ("false", "0"):
            return False
    logger.warning(
        f"群 {group_id} 的 enabled 值无效（{raw!r}），已重置为未设置（UNSET）"
    )
    return msgspec.UNSET


def _coerce_user_limits(raw: object, logger: Logger) -> dict[str, int]:
    """将旧数据中的 user_limits 严格清洗为 dict[str, int]。"""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        logger.warning(
            f"迁移字段 user_limits 类型无效（期望对象，实际 {type(raw).__name__}），已跳过"
        )
        return {}

    result: dict[str, int] = {}
    for raw_uid, raw_limit in raw.items():
        if (
            raw_uid is None
            or isinstance(raw_uid, bool)
            or not isinstance(raw_uid, (str, int))
        ):
            logger.warning(f"user_limits 包含非法用户 ID {raw_uid!r}，已跳过")
            continue
        uid = str(raw_uid).strip()
        if not uid:
            logger.warning("user_limits 包含空用户 ID，已跳过")
            continue

        parsed_limit: int | None = None
        if isinstance(raw_limit, bool):
            parsed_limit = None
        elif isinstance(raw_limit, int):
            parsed_limit = raw_limit
        elif isinstance(raw_limit, str):
            try:
                parsed_limit = int(raw_limit.strip())
            except ValueError:
                parsed_limit = None

        if parsed_limit is None or parsed_limit < 0:
            logger.warning(
                f"用户 {uid} 的额度值无效（{raw_limit!r}），已跳过该用户记录"
            )
            continue
        result[uid] = parsed_limit

    return result


def _validate_group_path(
    raw_group_id: object, groups_dir: Path, logger: Logger
) -> tuple[str, Path] | None:
    """校验群 ID 安全性并确保目标文件位于 groups_dir 内。"""
    if (
        raw_group_id is None
        or isinstance(raw_group_id, bool)
        or not isinstance(raw_group_id, (str, int))
    ):
        logger.warning(f"跳过非法群 ID: {raw_group_id!r}")
        return None

    group_id = str(raw_group_id)
    if not _SAFE_GROUP_ID_RE.fullmatch(group_id):
        logger.warning(f"跳过不安全的群 ID: {group_id!r}")
        return None

    groups_root = groups_dir.resolve()
    group_path = groups_dir / f"{group_id}.json"
    resolved = group_path.resolve()
    if resolved.parent != groups_root or not resolved.is_relative_to(groups_root):
        logger.warning(f"跳过越界群配置路径: {group_id!r}")
        return None

    return group_id, group_path


def _encode_and_verify(data: object, model_type: type[Any]) -> bytes:
    """编码为 JSON 并执行严格 msgspec 往返解码校验，确保落盘数据可被 DataManager 加载。"""
    encoded = msgspec.json.encode(data)
    msgspec.json.decode(encoded, type=model_type)
    return encoded


def _build_restriction_config(
    old_data: dict[str, Any], RestrictionConfig: type[Any], logger: Logger
) -> Any:
    """从旧数据构造经严格类型清洗的 RestrictionConfig。"""
    restricted_tags = _coerce_str_set(
        old_data.get("restricted_tags"), "restricted_tags", logger
    )
    restricted_ids = _coerce_str_set(
        old_data.get("restricted_ids"), "restricted_ids", logger
    )
    restricted_ids.update(
        _coerce_str_set(old_data.get("forbidden_albums"), "forbidden_albums", logger)
    )
    return RestrictionConfig(
        restricted_tags=restricted_tags,
        restricted_ids=restricted_ids,
    )


def _build_group_config(
    group_id: str, group_data: dict[str, Any], GroupConfig: type[Any], logger: Logger
) -> Any:
    """从旧群字典构造经严格类型清洗的 GroupConfig。"""
    return GroupConfig(
        folder_id=_coerce_optional_str(
            group_data.get("folder_id"), f"group[{group_id}].folder_id", logger
        ),
        enabled=_coerce_enabled(group_data.get("enabled"), group_id, logger),
        blacklist=_coerce_str_set(
            group_data.get("blacklist"), f"group[{group_id}].blacklist", logger
        ),
    )


def _backup_legacy_file(source_path: Path) -> Path:
    """原子重命名备份旧文件，若 .bak 已存在则依次选用 .bak.1, .bak.2 ... 避免覆盖。"""
    base_name = f"{source_path.name}.bak"
    backup_path = source_path.with_name(base_name)
    index = 1
    while backup_path.exists():
        backup_path = source_path.with_name(f"{base_name}.{index}")
        index += 1
    source_path.replace(backup_path)
    return backup_path


def _commit_staged_migration(
    staged_files: list[tuple[Path, bytes]],
    source_path: Path,
) -> Path:
    """按序原子落盘（restriction.json 位于末尾作为提交标记）并原子备份旧文件；失败全量回滚。"""
    written_paths: list[Path] = []
    try:
        for target_path, payload in staged_files:
            atomic_write_bytes(target_path, payload)
            written_paths.append(target_path)
        return _backup_legacy_file(source_path)
    except BaseException:
        for written in reversed(written_paths):
            with contextlib.suppress(OSError):
                written.unlink(missing_ok=True)
        raise


def _migrate_from_legacy_format(
    legacy_path: Path,
    groups_dir: Path,
    restriction_path: Path,
    user_path: Path,
    logger: Logger,
    RestrictionConfig: type[Any],
    GroupConfig: type[Any],
    UserData: type[Any],
) -> None:
    """从最旧格式 jmcomic_data.json 迁移"""
    logger.info(f"检测到旧数据文件，开始迁移: {legacy_path}")

    try:
        old_data = _read_legacy_dict(legacy_path, logger)
        if old_data is None:
            return

        # 1. 在内存中构建、编码并往返校验所有目标文件
        staged_files: list[tuple[Path, bytes]] = []

        group_count = 0
        for key, value in old_data.items():
            if key in _LEGACY_RESERVED_KEYS:
                continue
            if not isinstance(value, dict):
                continue
            if not (isinstance(key, str) and key.isascii() and key.isdigit()):
                logger.warning(f"跳过非数字旧群键: {key!r}")
                continue
            validated = _validate_group_path(key, groups_dir, logger)
            if validated is None:
                continue
            group_id, group_path = validated
            group_config = _build_group_config(group_id, value, GroupConfig, logger)
            staged_files.append(
                (group_path, _encode_and_verify(group_config, GroupConfig))
            )
            group_count += 1

        new_users = UserData(
            user_limits=_coerce_user_limits(old_data.get("user_limits"), logger)
        )
        if new_users.user_limits:
            staged_files.append((user_path, _encode_and_verify(new_users, UserData)))

        new_global = _build_restriction_config(old_data, RestrictionConfig, logger)
        # restriction.json 最后写入，充当原子提交标记
        staged_files.append(
            (restriction_path, _encode_and_verify(new_global, RestrictionConfig))
        )

        # 2. 按序原子写入并在任一环节失败时回滚
        backup_path = _commit_staged_migration(staged_files, legacy_path)

        logger.info(
            f"数据迁移完成！\n"
            f"  - 群配置数: {group_count}\n"
            f"  - 用户限制数: {len(new_users.user_limits)}\n"
            f"  - 旧文件已备份至: {backup_path}"
        )

    except Exception as e:
        logger.error(f"数据迁移失败: {e}")


def _migrate_from_group_json(
    old_path: Path,
    groups_dir: Path,
    restriction_path: Path,
    logger: Logger,
    RestrictionConfig: type[Any],
    GroupConfig: type[Any],
) -> None:
    """从上一版本 group.json / config.json 迁移"""
    logger.info(f"检测到上一版本数据文件，开始迁移: {old_path}")

    try:
        old_data = _read_legacy_dict(old_path, logger)
        if old_data is None:
            return

        # 1. 在内存中构建、编码并往返校验所有目标文件
        staged_files: list[tuple[Path, bytes]] = []

        raw_groups = old_data.get("groups")
        if raw_groups is None:
            groups: dict[str, Any] = {}
        elif isinstance(raw_groups, dict):
            groups = raw_groups
        else:
            logger.warning(
                f"迁移字段 groups 类型无效（期望对象，实际 {type(raw_groups).__name__}），已跳过"
            )
            groups = {}

        group_count = 0
        for raw_group_id, group_data in groups.items():
            if not isinstance(group_data, dict):
                logger.warning(f"群 {raw_group_id!r} 配置不是对象，已跳过")
                continue
            validated = _validate_group_path(raw_group_id, groups_dir, logger)
            if validated is None:
                continue
            group_id, group_path = validated
            group_config = _build_group_config(
                group_id, group_data, GroupConfig, logger
            )
            staged_files.append(
                (group_path, _encode_and_verify(group_config, GroupConfig))
            )
            group_count += 1

        new_global = _build_restriction_config(old_data, RestrictionConfig, logger)
        # restriction.json 最后写入，充当原子提交标记
        staged_files.append(
            (restriction_path, _encode_and_verify(new_global, RestrictionConfig))
        )

        # 2. 按序原子写入并在任一环节失败时回滚
        backup_path = _commit_staged_migration(staged_files, old_path)

        logger.info(
            f"上一版本数据迁移完成！群配置数: {group_count}，旧文件已备份至: {backup_path}"
        )

    except Exception as e:
        logger.error(f"数据迁移失败: {e}")
