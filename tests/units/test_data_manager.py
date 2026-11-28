"""DataManager 与 atomic_io 单元测试。

直接针对真实 src/nonebot_plugin_jmdownloader/infra/data_manager.py 与 atomic_io.py 测试。
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import sys
from pathlib import Path
from typing import Any, cast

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
enums_module = cast(Any, sys.modules["nonebot_plugin_jmdownloader.core.enums"])

atomic_write_bytes = atomic_io_module.atomic_write_bytes
DataManager = data_manager_module.DataManager
GroupListMode = enums_module.GroupListMode


class TestAtomicWriteBytes:
    def test_creates_parent_dirs_and_writes(self, tmp_path: Path):
        target = tmp_path / "nested" / "dir" / "state.json"
        atomic_write_bytes(target, b'{"ok":true}')

        assert target.read_bytes() == b'{"ok":true}'
        assert list(target.parent.glob("*.tmp")) == []

    def test_leftover_part_or_tmp_never_blocks_write(self, tmp_path: Path):
        target = tmp_path / "user.json"
        (tmp_path / "user.json.part").write_bytes(b"stale boltons part")
        (tmp_path / ".user.json.stale.tmp").write_bytes(b"stale tmp")

        atomic_write_bytes(target, b'{"user_limits":{"u1":4}}')

        assert target.read_bytes() == b'{"user_limits":{"u1":4}}'

    def test_retries_transient_permission_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        target = tmp_path / "retry.json"
        real_replace = os.replace
        attempts = 0

        def flaky_replace(src: Any, dst: Any) -> None:
            nonlocal attempts
            attempts += 1
            if attempts < 3:
                raise PermissionError("transient AV lock")
            real_replace(src, dst)

        monkeypatch.setattr(atomic_io_module.os, "replace", flaky_replace)
        monkeypatch.setattr(atomic_io_module.time, "sleep", lambda _: None)

        atomic_write_bytes(target, b"after-retry", retries=4)

        assert attempts == 3
        assert target.read_bytes() == b"after-retry"
        assert list(tmp_path.glob("*.tmp")) == []

    def test_cleans_up_temp_file_on_permanent_replace_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        target = tmp_path / "fail.json"

        def always_fail(src: Any, dst: Any) -> None:
            raise PermissionError("locked permanently")

        monkeypatch.setattr(atomic_io_module.os, "replace", always_fail)
        monkeypatch.setattr(atomic_io_module.time, "sleep", lambda _: None)

        with pytest.raises(PermissionError, match="locked permanently"):
            atomic_write_bytes(target, b"payload", retries=2)

        assert not target.exists()
        assert list(tmp_path.glob("*.tmp")) == []

    def test_rejects_non_positive_retries(self, tmp_path: Path):
        with pytest.raises(ValueError, match="retries"):
            atomic_write_bytes(tmp_path / "x.json", b"x", retries=0)


class TestDataManagerPersistence:
    def test_init_creates_nested_dirs_and_default_restrictions(self, tmp_path: Path):
        data_dir = tmp_path / "deep" / "nested" / "data"
        dm = DataManager(
            data_dir, default_user_limit=5, group_mode=GroupListMode.BLACKLIST
        )

        assert (data_dir / "groups").is_dir()
        assert (data_dir / "restriction.json").is_file()
        assert "136494" in dm.restriction.restricted_ids
        assert "獵奇" in dm.restriction.restricted_tags

    def test_group_users_and_restriction_round_trip(self, tmp_path: Path):
        dm1 = DataManager(
            tmp_path, default_user_limit=5, group_mode=GroupListMode.BLACKLIST
        )
        group = dm1.get_group("123456")
        group.enabled = True
        group.folder_id = "folder_01"
        group.blacklist.add("u_bad")
        dm1.save_group("123456")

        hashed_group = "scene-0123456789abcdef"
        dm1.get_group(hashed_group).enabled = False
        dm1.save_group(hashed_group)

        dm1.users.decrease_limit("u1", 2, dm1.default_user_limit)
        dm1.save_users()

        dm1.restriction.restricted_ids.add("777777")
        dm1.restriction.restricted_tags.add("custom_tag")
        dm1.save_restriction()

        dm2 = DataManager(
            tmp_path, default_user_limit=5, group_mode=GroupListMode.BLACKLIST
        )
        loaded_group = dm2.get_group("123456")
        assert loaded_group.enabled is True
        assert loaded_group.folder_id == "folder_01"
        assert loaded_group.blacklist == {"u_bad"}
        assert dm2.get_group(hashed_group).enabled is False
        assert dm2.users.get_limit("u1", 5) == 3
        assert "777777" in dm2.restriction.restricted_ids
        assert "custom_tag" in dm2.restriction.restricted_tags

    def test_crash_leftover_part_and_tmp_do_not_block_saves(self, tmp_path: Path):
        dm = DataManager(
            tmp_path, default_user_limit=5, group_mode=GroupListMode.BLACKLIST
        )
        (tmp_path / "user.json.part").write_bytes(b"leftover")
        (tmp_path / "restriction.json.part").write_bytes(b"leftover")
        (tmp_path / "groups" / "100.json.part").write_bytes(b"leftover")
        (tmp_path / ".user.json.old.tmp").write_bytes(b"leftover")

        dm.users.decrease_limit("u1", 1, 5)
        dm.save_users()
        dm.restriction.restricted_ids.add("888888")
        dm.save_restriction()
        dm.get_group("100").enabled = True
        dm.save_group("100")

        reloaded = DataManager(
            tmp_path, default_user_limit=5, group_mode=GroupListMode.BLACKLIST
        )
        assert reloaded.users.get_limit("u1", 5) == 4
        assert "888888" in reloaded.restriction.restricted_ids
        assert reloaded.get_group("100").enabled is True


class TestDataManagerSecurityAndRecovery:
    @pytest.mark.parametrize(
        "bad_group_id",
        [
            "",
            "   ",
            " 123 ",
            "../user",
            "..\\user",
            "../../etc/passwd",
            "sub/group",
            "sub\\group",
            ".hidden",
            "..",
            "foo..bar",
            "123\x00evil",
            "/abs/path",
            "C:drive_rel",
            "C:\\Windows\\win",
            "123\n456",
        ],
    )
    def test_rejects_path_traversal_and_invalid_group_ids(
        self, tmp_path: Path, bad_group_id: str
    ):
        dm = DataManager(
            tmp_path, default_user_limit=5, group_mode=GroupListMode.BLACKLIST
        )
        dm.users.decrease_limit("u1", 1, 5)
        dm.save_users()
        before_user_bytes = (tmp_path / "user.json").read_bytes()

        with pytest.raises(ValueError, match="群"):
            dm.get_group(bad_group_id)

        with pytest.raises(ValueError, match="群"):
            dm.save_group(bad_group_id)

        assert (tmp_path / "user.json").read_bytes() == before_user_bytes

    async def test_save_group_async_rejects_traversal(self, tmp_path: Path):
        dm = DataManager(
            tmp_path, default_user_limit=5, group_mode=GroupListMode.BLACKLIST
        )
        with pytest.raises(ValueError, match="群"):
            await dm.save_group_async("../user")

    def test_corrupt_json_files_are_backed_up_and_recovered(self, tmp_path: Path):
        groups_dir = tmp_path / "groups"
        groups_dir.mkdir(parents=True, exist_ok=True)
        (tmp_path / "user.json").write_bytes(b"{not valid json")
        (tmp_path / "restriction.json").write_bytes(b'{"restricted_ids": [12345]}')
        (groups_dir / "999.json").write_bytes(b'{"enabled": "not-a-bool"}')

        dm = DataManager(
            tmp_path, default_user_limit=5, group_mode=GroupListMode.BLACKLIST
        )

        # user.json 恢复为空默认对象且留有损坏备份
        assert dm.users.user_limits == {}
        assert list(tmp_path.glob("user.json.corrupt.*"))

        # restriction.json 恢复并重新填充默认值
        assert "136494" in dm.restriction.restricted_ids
        assert list(tmp_path.glob("restriction.json.corrupt.*"))

        # 损坏群配置在懒加载时备份并回退默认 GroupConfig
        group = dm.get_group("999")
        assert group.folder_id is None
        assert group.blacklist == set()
        assert list(groups_dir.glob("999.json.corrupt.*"))


class TestDataManagerAsyncAndQuota:
    async def test_async_save_methods_persist(self, tmp_path: Path):
        dm = DataManager(
            tmp_path, default_user_limit=5, group_mode=GroupListMode.WHITELIST
        )

        dm.users.decrease_limit("u_async", 2, 5)
        await dm.save_users_async()

        dm.get_group("202").folder_id = "async_folder"
        await dm.save_group_async("202")

        dm.restriction.restricted_tags.add("async_tag")
        await dm.save_restriction_async()

        reloaded = DataManager(
            tmp_path, default_user_limit=5, group_mode=GroupListMode.WHITELIST
        )
        assert reloaded.users.get_limit("u_async", 5) == 3
        assert reloaded.get_group("202").folder_id == "async_folder"
        assert "async_tag" in reloaded.restriction.restricted_tags

    async def test_concurrent_reserve_user_limit_prevents_oversubscription(
        self, tmp_path: Path
    ):
        dm = DataManager(
            tmp_path, default_user_limit=2, group_mode=GroupListMode.BLACKLIST
        )

        results = await asyncio.gather(
            *(dm.reserve_user_limit("race_user", 1) for _ in range(6))
        )

        assert results.count(True) == 2
        assert results.count(False) == 4
        assert dm.users.get_limit("race_user", 2) == 0

        reloaded = DataManager(
            tmp_path, default_user_limit=2, group_mode=GroupListMode.BLACKLIST
        )
        assert reloaded.users.get_limit("race_user", 2) == 0

    async def test_reserve_user_limit_rolls_back_on_write_failure(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        dm = DataManager(
            tmp_path, default_user_limit=5, group_mode=GroupListMode.BLACKLIST
        )
        # 已有用户先预扣 1 次到 4
        assert await dm.reserve_user_limit("existing_user", 1) is True
        assert dm.users.get_limit("existing_user", 5) == 4

        def fail_write(path: Any, data: bytes) -> None:
            raise OSError("disk full")

        monkeypatch.setattr(data_manager_module, "atomic_write_bytes", fail_write)

        # 新用户写入失败应完全回滚（不残留键）
        with pytest.raises(OSError, match="disk full"):
            await dm.reserve_user_limit("brand_new_user", 1)
        assert "brand_new_user" not in dm.users.user_limits
        assert dm.users.get_limit("brand_new_user", 5) == 5

        # 已有用户写入失败应回滚至原值 4
        with pytest.raises(OSError, match="disk full"):
            await dm.reserve_user_limit("existing_user", 1)
        assert dm.users.get_limit("existing_user", 5) == 4

    async def test_refund_user_limit_caps_and_rolls_back_on_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        dm = DataManager(
            tmp_path, default_user_limit=3, group_mode=GroupListMode.BLACKLIST
        )
        assert await dm.reserve_user_limit("u1", 2) is True
        assert dm.users.get_limit("u1", 3) == 1

        await dm.refund_user_limit("u1", 1)
        assert dm.users.get_limit("u1", 3) == 2

        # 退回不超过 default_user_limit=3
        await dm.refund_user_limit("u1", 5)
        assert dm.users.get_limit("u1", 3) == 3

        reloaded = DataManager(
            tmp_path, default_user_limit=3, group_mode=GroupListMode.BLACKLIST
        )
        assert reloaded.users.get_limit("u1", 3) == 3

        # 写失败时退回同样回滚
        assert await dm.reserve_user_limit("u1", 1) is True
        assert dm.users.get_limit("u1", 3) == 2

        def fail_write(path: Any, data: bytes) -> None:
            raise OSError("io error")

        monkeypatch.setattr(data_manager_module, "atomic_write_bytes", fail_write)
        with pytest.raises(OSError, match="io error"):
            await dm.refund_user_limit("u1", 1)
        assert dm.users.get_limit("u1", 3) == 2

    def test_locks_survive_event_loop_change(self, tmp_path: Path):
        dm = DataManager(
            tmp_path, default_user_limit=5, group_mode=GroupListMode.BLACKLIST
        )

        assert asyncio.run(dm.reserve_user_limit("u_loop", 1)) is True
        assert asyncio.run(dm.reserve_user_limit("u_loop", 1)) is True
        assert dm.users.get_limit("u_loop", 5) == 3
