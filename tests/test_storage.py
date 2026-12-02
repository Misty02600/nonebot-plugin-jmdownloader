"""真实 JSON 读写、替换失败恢复和旧数据迁移。"""

import json

import pytest
from boltons import fileutils


@pytest.fixture
def open_store(tmp_path):
    from nonebot_plugin_jmdownloader.infra.storage import JmStorage
    from nonebot_plugin_jmdownloader.models import GroupListMode

    def open_existing():
        return JmStorage(tmp_path, 3, GroupListMode.BLACKLIST)

    return open_existing


def test_updates_survive_reopening_and_keep_disk_format(tmp_path, open_store):
    store = open_store()
    group = store.get_group(12)
    group.enabled = True
    group.folder_id = "folder"
    group.blacklist.add("73")
    store.save_group(12)
    store.restriction.restricted_ids.add("41")
    store.restriction.restricted_tags.add("test")
    store.save_restriction()
    store.users.decrease_limit(73, 1, store.default_user_limit)
    store.save_users()

    reopened = open_store()
    assert reopened.get_group("12").is_enabled(reopened.group_mode)
    assert reopened.get_group(12).blacklist == {"73"}
    assert reopened.restriction.is_photo_restricted("41")
    assert reopened.restriction.is_photo_restricted("42", ["test"])
    assert reopened.users.get_limit("73") == 2
    assert json.loads((tmp_path / "groups/12.json").read_bytes()) == {
        "enabled": True,
        "folder_id": "folder",
        "blacklist": ["73"],
    }
    assert json.loads((tmp_path / "user.json").read_bytes()) == {
        "user_limits": {"73": 2}
    }

    reopened.get_group(12).blacklist.discard("73")
    reopened.get_group(12).enabled = False
    reopened.save_group("12")
    assert not open_store().get_group(12).is_enabled(store.group_mode)
    assert not open_store().get_group(12).blacklist


@pytest.mark.parametrize(
    ("enabled", "expected"),
    [(None, (True, False)), (True, (True, True)), (False, (False, False))],
)
def test_reads_existing_group_modes(tmp_path, open_store, enabled, expected):
    from nonebot_plugin_jmdownloader.models import GroupListMode

    groups = tmp_path / "groups"
    groups.mkdir()
    data = {"folder_id": "legacy"}
    if enabled is not None:
        data["enabled"] = enabled
    (groups / "12.json").write_text(json.dumps(data), encoding="utf-8")

    group = open_store().get_group(12)
    assert group.folder_id == "legacy"
    assert (
        group.is_enabled(GroupListMode.WHITELIST),
        group.is_enabled(GroupListMode.BLACKLIST),
    ) == expected


def test_atomic_replace_failure_preserves_committed_file_for_retry(
    tmp_path, open_store, monkeypatch
):
    store = open_store()
    store.get_group(12).enabled = True
    store.save_group(12)
    target = tmp_path / "groups/12.json"
    original_bytes = target.read_bytes()
    store.get_group(12).enabled = False

    def fail_replace(*args, **kwargs):
        raise OSError("replacement blocked")

    with monkeypatch.context() as patch:
        patch.setattr(fileutils, "atomic_rename", fail_replace)
        with pytest.raises(OSError, match="replacement blocked"):
            store.save_group(12)

    assert target.read_bytes() == original_bytes
    assert list(target.parent.iterdir()) == [target]
    assert open_store().get_group(12).enabled is True

    store.save_group(12)
    assert open_store().get_group(12).enabled is False


@pytest.mark.parametrize("filename", ["jmcomic_data.json", "group.json", "config.json"])
def test_migrates_all_legacy_formats(tmp_path, open_store, filename):
    from nonebot_plugin_jmdownloader.models import GroupListMode

    legacy_group = {"folder_id": "old-folder", "enabled": None, "blacklist": ["73"]}
    payload = {
        "restricted_tags": ["old-tag"],
        "restricted_ids": ["41"],
        "forbidden_albums": ["42"],
    }
    if filename == "jmcomic_data.json":
        payload.update({"12": legacy_group, "user_limits": {"73": 1}})
    else:
        payload["groups"] = {"12": legacy_group}
    source = tmp_path / filename
    original = json.dumps(payload).encode()
    source.write_bytes(original)

    store = open_store()
    assert not source.exists()
    assert source.with_suffix(".json.bak").read_bytes() == original
    assert store.restriction.restricted_tags == {"old-tag"}
    assert store.restriction.restricted_ids == {"41", "42"}
    assert store.get_group(12).folder_id == "old-folder"
    assert store.get_group(12).blacklist == {"73"}
    assert store.get_group(12).is_enabled(GroupListMode.WHITELIST)
    assert not store.get_group(12).is_enabled(GroupListMode.BLACKLIST)
    assert "enabled" not in json.loads((tmp_path / "groups/12.json").read_bytes())
    if filename == "jmcomic_data.json":
        assert store.users.get_limit("73") == 1
    assert open_store().restriction.restricted_ids == {"41", "42"}


def test_current_layout_prevents_legacy_overwrite(tmp_path, open_store):
    store = open_store()
    store.restriction.restricted_ids = {"50"}
    store.save_restriction()
    legacy = tmp_path / "jmcomic_data.json"
    legacy.write_bytes(b'{"restricted_ids":["41"]}')

    assert open_store().restriction.restricted_ids == {"50"}
    assert legacy.is_file()
    assert not legacy.with_suffix(".json.bak").exists()
