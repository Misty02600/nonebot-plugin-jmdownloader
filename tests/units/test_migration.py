"""migration 模块单元测试。

直接测试真实 src/nonebot_plugin_jmdownloader/migration.py 并验证结果可被真实 DataManager 加载。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any, cast

import msgspec
import pytest

_SRC_ROOT = Path(__file__).parents[2] / "src" / "nonebot_plugin_jmdownloader"


def _load_submodule(module_name: str, subpath: str) -> Any:
    if module_name in sys.modules:
        return sys.modules[module_name]
    module_path = _SRC_ROOT / subpath
    spec = importlib.util.spec_from_file_location(module_name, module_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load {module_name} from {module_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


atomic_io_module = _load_submodule(
    "nonebot_plugin_jmdownloader.infra.atomic_io", "infra/atomic_io.py"
)
data_manager_module = _load_submodule(
    "nonebot_plugin_jmdownloader.infra.data_manager", "infra/data_manager.py"
)
migration_module = _load_submodule(
    "nonebot_plugin_jmdownloader.migration", "migration.py"
)
enums_module = cast(Any, sys.modules["nonebot_plugin_jmdownloader.core.enums"])

migrate_legacy_data = migration_module.migrate_legacy_data
DataManager = data_manager_module.DataManager
GroupListMode = enums_module.GroupListMode


class _StubLogger:
    def __init__(self) -> None:
        self.infos: list[str] = []
        self.warnings: list[str] = []
        self.errors: list[str] = []

    def info(self, msg: str, *args: object, **kwargs: object) -> None:
        self.infos.append(str(msg))

    def warning(self, msg: str, *args: object, **kwargs: object) -> None:
        self.warnings.append(str(msg))

    def error(self, msg: str, *args: object, **kwargs: object) -> None:
        self.errors.append(str(msg))


def _run_migrate(data_dir: Path, logger: _StubLogger | None = None) -> _StubLogger:
    stub = logger or _StubLogger()
    groups_dir = data_dir / "groups"
    groups_dir.mkdir(parents=True, exist_ok=True)
    migrate_legacy_data(
        data_dir=data_dir,
        groups_dir=groups_dir,
        restriction_path=data_dir / "restriction.json",
        user_path=data_dir / "user.json",
        logger=stub,
    )
    return stub


class TestMigrationFormats:
    def test_migrate_legacy_jmcomic_data_json_and_load_with_data_manager(
        self, tmp_path: Path
    ):
        legacy_payload = {
            "restricted_tags": ["tag1", "tag2"],
            "restricted_ids": ["111", "222"],
            "forbidden_albums": ["333"],
            "user_limits": {"u1": 3, "u2": 5},
            "123456": {
                "folder_id": "folder_abc",
                "enabled": True,
                "blacklist": ["user_a", "user_b"],
            },
            "789012": {
                "enabled": False,
            },
        }
        legacy_path = tmp_path / "jmcomic_data.json"
        legacy_path.write_text(json.dumps(legacy_payload), encoding="utf-8")

        stub = _run_migrate(tmp_path)

        assert stub.errors == []
        assert not legacy_path.exists()
        assert (tmp_path / "jmcomic_data.json.bak").is_file()

        dm = DataManager(
            tmp_path, default_user_limit=5, group_mode=GroupListMode.BLACKLIST
        )
        assert dm.restriction.restricted_tags == {"tag1", "tag2"}
        assert dm.restriction.restricted_ids == {"111", "222", "333"}
        assert dm.users.user_limits == {"u1": 3, "u2": 5}

        g1 = dm.get_group("123456")
        assert g1.folder_id == "folder_abc"
        assert g1.enabled is True
        assert g1.blacklist == {"user_a", "user_b"}

        g2 = dm.get_group("789012")
        assert g2.enabled is False
        assert g2.folder_id is None
        assert g2.blacklist == set()

    @pytest.mark.parametrize("filename", ["group.json", "config.json"])
    def test_migrate_group_and_config_json(self, tmp_path: Path, filename: str):
        payload = {
            "restricted_tags": ["t1"],
            "restricted_ids": ["100"],
            "forbidden_albums": ["200"],
            "groups": {
                "10001": {
                    "folder_id": "f1",
                    "enabled": True,
                    "blacklist": ["u1"],
                },
                "scene-deadbeef": {
                    "enabled": False,
                    "blacklist": [],
                },
            },
        }
        old_path = tmp_path / filename
        old_path.write_text(json.dumps(payload), encoding="utf-8")

        stub = _run_migrate(tmp_path)

        assert stub.errors == []
        assert not old_path.exists()
        assert (tmp_path / f"{filename}.bak").is_file()

        dm = DataManager(
            tmp_path, default_user_limit=5, group_mode=GroupListMode.BLACKLIST
        )
        assert dm.restriction.restricted_tags == {"t1"}
        assert dm.restriction.restricted_ids == {"100", "200"}
        assert dm.get_group("10001").folder_id == "f1"
        assert dm.get_group("10001").enabled is True
        assert dm.get_group("10001").blacklist == {"u1"}
        assert dm.get_group("scene-deadbeef").enabled is False

    def test_utf8_bom_supported_for_both_formats(self, tmp_path: Path):
        dir_legacy = tmp_path / "legacy"
        dir_legacy.mkdir()
        (dir_legacy / "jmcomic_data.json").write_bytes(
            b"\xef\xbb\xbf"
            + json.dumps({"restricted_tags": ["bom_tag"]}).encode("utf-8")
        )
        stub1 = _run_migrate(dir_legacy)
        assert stub1.errors == []
        dm1 = DataManager(
            dir_legacy, default_user_limit=5, group_mode=GroupListMode.BLACKLIST
        )
        assert dm1.restriction.restricted_tags == {"bom_tag"}

        dir_group = tmp_path / "group"
        dir_group.mkdir()
        (dir_group / "group.json").write_bytes(
            b"\xef\xbb\xbf"
            + json.dumps({"groups": {"123": {"enabled": True}}}).encode("utf-8")
        )
        stub2 = _run_migrate(dir_group)
        assert stub2.errors == []
        dm2 = DataManager(
            dir_group, default_user_limit=5, group_mode=GroupListMode.BLACKLIST
        )
        assert dm2.get_group("123").enabled is True


class TestMigrationEdgeCasesAndSafety:
    @pytest.mark.parametrize("raw_json", ["[1, 2, 3]", '"plain string"', "null", "42"])
    def test_non_dict_root_json_rejected_without_writing_files(
        self, tmp_path: Path, raw_json: str
    ):
        legacy_path = tmp_path / "jmcomic_data.json"
        legacy_path.write_text(raw_json, encoding="utf-8")

        stub = _run_migrate(tmp_path)

        assert stub.errors
        assert legacy_path.exists()
        assert not (tmp_path / "restriction.json").exists()
        assert not (tmp_path / "user.json").exists()
        assert list((tmp_path / "groups").glob("*.json")) == []

    def test_null_fields_coalesced_cleanly(self, tmp_path: Path):
        legacy_path = tmp_path / "jmcomic_data.json"
        legacy_path.write_text(
            json.dumps(
                {
                    "restricted_tags": None,
                    "restricted_ids": None,
                    "forbidden_albums": None,
                    "user_limits": None,
                    "10001": {
                        "folder_id": None,
                        "enabled": None,
                        "blacklist": None,
                    },
                }
            ),
            encoding="utf-8",
        )

        stub = _run_migrate(tmp_path)
        assert stub.errors == []
        assert not legacy_path.exists()

        dm = DataManager(
            tmp_path, default_user_limit=5, group_mode=GroupListMode.BLACKLIST
        )
        group = dm.get_group("10001")
        assert group.folder_id is None
        assert group.enabled is msgspec.UNSET
        assert group.blacklist == set()

        # group.json 的 groups: null 也不能崩溃
        dir_group = tmp_path / "null_groups"
        dir_group.mkdir()
        (dir_group / "group.json").write_text(
            json.dumps({"restricted_tags": None, "groups": None}),
            encoding="utf-8",
        )
        stub2 = _run_migrate(dir_group)
        assert stub2.errors == []
        assert (dir_group / "restriction.json").exists()

    def test_strict_type_coercion_round_trips_into_real_data_manager(
        self, tmp_path: Path
    ):
        legacy_payload = {
            "restricted_tags": ["yaoi", 999, None, True, {"bad": 1}, ""],
            "restricted_ids": [136494, "323666", False, 12.5],
            "forbidden_albums": [405848, None],
            "user_limits": {
                "123": "5",
                "456": 3,
                "bad_bool": True,
                "bad_str": "not_an_int",
                "bad_neg": -2,
                "bad_float": 3.5,
            },
            "123456": {
                "folder_id": 42,
                "enabled": 1,
                "blacklist": [12345678, "u2", True, None, ["nested"]],
            },
            "654321": {
                "folder_id": True,
                "enabled": 0,
                "blacklist": "not-a-list",
            },
            "111222": {
                "enabled": "invalid_bool",
                "blacklist": [],
            },
        }
        (tmp_path / "jmcomic_data.json").write_text(
            json.dumps(legacy_payload), encoding="utf-8"
        )

        stub = _run_migrate(tmp_path)

        assert stub.errors == []
        assert stub.warnings  # 非法条目有告警

        # 真实 DataManager 严格 msgspec 解码不能报错
        dm = DataManager(
            tmp_path, default_user_limit=5, group_mode=GroupListMode.BLACKLIST
        )
        assert dm.restriction.restricted_tags == {"yaoi", "999"}
        assert dm.restriction.restricted_ids == {"136494", "323666", "405848"}
        assert dm.users.user_limits == {"123": 5, "456": 3}

        g1 = dm.get_group("123456")
        assert g1.folder_id == "42"
        assert g1.enabled is True
        assert g1.blacklist == {"12345678", "u2"}

        g2 = dm.get_group("654321")
        assert g2.folder_id is None
        assert g2.enabled is False
        assert g2.blacklist == set()

        g3 = dm.get_group("111222")
        assert g3.enabled is msgspec.UNSET

    def test_path_traversal_rejected_in_group_json_and_legacy_json(
        self, tmp_path: Path
    ):
        # 1. group.json 路径穿越尝试
        dir_group = tmp_path / "case_group"
        dir_group.mkdir()
        (dir_group / "group.json").write_text(
            json.dumps(
                {
                    "restricted_tags": ["t1"],
                    "groups": {
                        "../../escaped": {"enabled": True, "blacklist": ["u1"]},
                        "../restriction": {"enabled": True},
                        "../user": {"enabled": True},
                        ".hidden": {"enabled": True},
                        "sub/dir": {"enabled": True},
                        "C:evil": {"enabled": True},
                        "123456": {"enabled": True, "blacklist": ["ok_u"]},
                    },
                }
            ),
            encoding="utf-8",
        )

        stub1 = _run_migrate(dir_group)
        assert stub1.errors == []
        assert stub1.warnings
        assert not (tmp_path / "escaped.json").exists()
        assert not (dir_group / "user.json").exists()
        assert not (dir_group / "groups" / ".hidden.json").exists()
        assert (dir_group / "groups" / "123456.json").is_file()

        dm = DataManager(
            dir_group, default_user_limit=5, group_mode=GroupListMode.BLACKLIST
        )
        assert dm.restriction.restricted_tags == {"t1"}
        assert dm.get_group("123456").blacklist == {"ok_u"}

        # 2. jmcomic_data.json 中的非法键也不能越界写入
        dir_legacy = tmp_path / "case_legacy"
        dir_legacy.mkdir()
        (dir_legacy / "jmcomic_data.json").write_text(
            json.dumps(
                {
                    "../escaped_legacy": {"enabled": True},
                    "10001": {"enabled": True},
                }
            ),
            encoding="utf-8",
        )
        stub2 = _run_migrate(dir_legacy)
        assert stub2.errors == []
        assert not (tmp_path / "escaped_legacy.json").exists()
        assert (dir_legacy / "groups" / "10001.json").is_file()

    def test_partial_failure_rolls_back_all_files_and_allows_retry(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        legacy_path = tmp_path / "jmcomic_data.json"
        legacy_path.write_text(
            json.dumps(
                {
                    "restricted_tags": ["t1"],
                    "user_limits": {"u1": 2},
                    "100": {"enabled": True},
                    "200": {"enabled": False},
                }
            ),
            encoding="utf-8",
        )

        real_atomic_write = atomic_io_module.atomic_write_bytes
        write_order: list[str] = []

        def fail_on_restriction(path: Path | str, data: bytes) -> None:
            p = Path(path)
            write_order.append(p.name)
            if p.name == "restriction.json":
                raise OSError("simulated crash before commit marker")
            real_atomic_write(p, data)

        monkeypatch.setattr(migration_module, "atomic_write_bytes", fail_on_restriction)

        stub_fail = _run_migrate(tmp_path)
        assert stub_fail.errors
        # 验证写入顺序：groups/*.json 和 user.json 先于 restriction.json
        assert write_order[-1] == "restriction.json"
        assert "100.json" in write_order[:-1]
        assert "200.json" in write_order[:-1]
        assert "user.json" in write_order[:-1]

        # 失败后已写出的所有文件必须回滚清理，且旧文件保持原样
        assert legacy_path.is_file()
        assert not (tmp_path / "restriction.json").exists()
        assert not (tmp_path / "user.json").exists()
        assert list((tmp_path / "groups").glob("*.json")) == []

        # 故障恢复后重新启动应能完整重试成功
        monkeypatch.setattr(migration_module, "atomic_write_bytes", real_atomic_write)
        stub_retry = _run_migrate(tmp_path)
        assert stub_retry.errors == []
        assert not legacy_path.exists()
        assert (tmp_path / "jmcomic_data.json.bak").is_file()

        dm = DataManager(
            tmp_path, default_user_limit=5, group_mode=GroupListMode.BLACKLIST
        )
        assert dm.restriction.restricted_tags == {"t1"}
        assert dm.users.user_limits == {"u1": 2}
        assert dm.get_group("100").enabled is True
        assert dm.get_group("200").enabled is False

    def test_skips_when_commit_marker_restriction_json_exists(self, tmp_path: Path):
        (tmp_path / "restriction.json").write_text(
            json.dumps({"restricted_tags": ["new_tag"]}), encoding="utf-8"
        )
        legacy_path = tmp_path / "jmcomic_data.json"
        legacy_path.write_text(
            json.dumps({"restricted_tags": ["old_tag"]}), encoding="utf-8"
        )

        _run_migrate(tmp_path)

        assert legacy_path.is_file()
        dm = DataManager(
            tmp_path, default_user_limit=5, group_mode=GroupListMode.BLACKLIST
        )
        assert dm.restriction.restricted_tags == {"new_tag"}

    def test_non_clobbering_atomic_backup_picks_incremental_suffix(
        self, tmp_path: Path
    ):
        (tmp_path / "jmcomic_data.json.bak").write_text("backup-0", encoding="utf-8")
        (tmp_path / "jmcomic_data.json.bak.1").write_text("backup-1", encoding="utf-8")
        legacy_path = tmp_path / "jmcomic_data.json"
        legacy_content = json.dumps({"restricted_tags": ["fresh"]})
        legacy_path.write_text(legacy_content, encoding="utf-8")

        stub = _run_migrate(tmp_path)

        assert stub.errors == []
        assert not legacy_path.exists()
        assert (tmp_path / "jmcomic_data.json.bak").read_text(
            encoding="utf-8"
        ) == "backup-0"
        assert (tmp_path / "jmcomic_data.json.bak.1").read_text(
            encoding="utf-8"
        ) == "backup-1"
        assert (tmp_path / "jmcomic_data.json.bak.2").read_text(
            encoding="utf-8"
        ) == legacy_content
