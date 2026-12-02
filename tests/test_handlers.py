"""通过已注册的 Matcher 验证命令、权限、上传和搜索。"""

import asyncio
from types import SimpleNamespace

import pytest
from nonebot.adapters.onebot.v11 import ActionFailed, Bot, MessageSegment

from .fake import (
    BOT_ID,
    GROUP_ID,
    SUPERUSER_ID,
    USER_ID,
    MessageContaining,
    album_detail,
    message_event,
    photo_detail,
    write_pdf,
)

NEXT_PAGE_HINT = "搜索有更多结果，使用'jm下一页'指令查看更多"


def create_bot(ctx):
    """让 NoneBug 记录发送，同时保留 OneBot V11 的事件和权限类型。"""
    return ctx.create_bot(base=Bot, self_id=str(BOT_ID))


@pytest.fixture
def enabled_group(runtime_state):
    from nonebot_plugin_jmdownloader.bot.runtime import get_storage

    storage = get_storage()
    storage.get_group(GROUP_ID).enabled = True
    storage.get_group(GROUP_ID).folder_id = "folder-id"
    storage.save_group(GROUP_ID)
    return storage


@pytest.fixture
def local_sdk(monkeypatch):
    """隔离 JM 客户端的网络操作并生成真实的可上传 PDF。"""
    from nonebot_plugin_jmdownloader.infra.jm_client import (
        AvatarDownloadError,
        JmClient,
    )

    calls = []

    async def get_photo(self, content_id):
        calls.append(("photo", content_id))
        return photo_detail(content_id, pages=5 if content_id == "99" else 2)

    async def get_album(self, content_id):
        calls.append(("album", content_id))
        return album_detail(content_id)

    async def download_photo(self, photo, password):
        calls.append(("download", photo.id))
        write_pdf(self.output_dir / f"{photo.id}.pdf", password)

    async def download_album(self, album, episodes, name, password):
        calls.append(("download_album", album.id, episodes))
        write_pdf(self.output_dir / f"{name}.pdf", password)

    async def missing_avatar(self, content_id):
        raise AvatarDownloadError(content_id)

    monkeypatch.setattr(JmClient, "get_photo", get_photo)
    monkeypatch.setattr(JmClient, "get_album", get_album)
    monkeypatch.setattr(JmClient, "download_photo", download_photo)
    monkeypatch.setattr(JmClient, "download_album", download_album)
    monkeypatch.setattr(JmClient, "download_avatar", missing_avatar)
    return calls


@pytest.mark.parametrize("command", ["JM下载", "jm下载集"])
@pytest.mark.parametrize("group", [True, False], ids=["group", "private"])
async def test_upload_path_and_lease_cover_onebot_api(
    app, runtime_state, enabled_group, local_sdk, monkeypatch, command, group
):
    from nonebot_plugin_jmdownloader.bot.handlers import download
    from nonebot_plugin_jmdownloader.bot.runtime import get_output_cache
    from nonebot_plugin_jmdownloader.infra.storage import JmStorage

    album = command == "jm下载集"
    matcher = download.jm_album_download if album else download.jm_download
    event = message_event(f"/{command} 41" + (" 3,1" if album else ""), group=group)
    cache = get_output_cache()
    name = "album_41_ep_1_3.pdf" if album else "41.pdf"
    path = cache.output_dir / name
    api = "upload_group_file" if group else "upload_private_file"
    params = {"file": str(path), "name": name}
    params.update(
        {"group_id": GROUP_ID, "folder_id": "folder-id"}
        if group
        else {"user_id": USER_ID}
    )

    attempted = asyncio.Event()
    pending_cleanup = None
    original_call = Bot.call_api

    async def clear_cache():
        attempted.set()
        await cache.clear()

    async def observed_api(bot, api_name, **data):
        nonlocal pending_cleanup
        if api_name == api:
            pending_cleanup = asyncio.create_task(clear_cache())
            await asyncio.wait_for(attempted.wait(), timeout=3)
            completed, _ = await asyncio.wait({pending_cleanup}, timeout=0.05)
            assert not completed
            assert path.is_file()
        return await original_call(bot, api_name, **data)

    monkeypatch.setattr(Bot, "call_api", observed_api)
    async with app.test_matcher() as ctx:
        ctx.receive_event(create_bot(ctx), event)
        ctx.should_pass_rule(matcher)
        ctx.should_call_send(event, MessageContaining("你本周还有 3 次下载次数"))
        ctx.should_call_api(api, params)

    assert pending_cleanup is not None
    await asyncio.wait_for(pending_cleanup, timeout=3)
    assert not path.exists()
    assert local_sdk == (
        [("album", "41"), ("download_album", "41", [0, 2])]
        if album
        else [("photo", "41"), ("download", "41")]
    )
    reopened = JmStorage(runtime_state, 3, enabled_group.group_mode)
    assert reopened.users.get_limit(USER_ID) == 2


@pytest.mark.parametrize(
    "case", ["group_disabled", "private_disabled", "blacklist", "quota", "pages"]
)
async def test_download_intercepts_before_generation(
    app, enabled_group, local_sdk, monkeypatch, case
):
    from nonebot_plugin_jmdownloader.bot.handlers.download import jm_download
    from nonebot_plugin_jmdownloader.bot.runtime import plugin_config

    storage = enabled_group
    group = storage.get_group(GROUP_ID)
    content_id = "99" if case == "pages" else "41"
    event = message_event(f"jm下载 {content_id}", group=case != "private_disabled")
    if case == "group_disabled":
        group.enabled = False
        expected = "当前群聊未开启该功能"
    elif case == "private_disabled":
        monkeypatch.setattr(plugin_config, "jmcomic_allow_private", False)
        expected = "私聊功能已禁用"
    elif case == "blacklist":
        group.blacklist.add(str(USER_ID))
        expected = "你已被拉入本群黑名单"
    elif case == "quota":
        storage.users.decrease_limit(USER_ID, 3, storage.default_user_limit)
        expected = "你的下载次数已经用完了"
    else:
        expected = "超过单次下载限制(4页)"

    async with app.test_matcher() as ctx:
        ctx.receive_event(create_bot(ctx), event)
        ctx.should_call_send(event, MessageContaining(expected))
        ctx.should_finished(jm_download)

    assert local_sdk == ([("photo", "99")] if case == "pages" else [])
    assert storage.users.get_limit(USER_ID, 3) == (0 if case == "quota" else 3)


@pytest.mark.parametrize(
    ("role", "user_id", "punish", "api_fails"),
    [
        ("member", USER_ID, True, False),
        ("member", USER_ID, True, True),
        ("member", USER_ID, False, False),
        ("admin", USER_ID, True, False),
        ("owner", USER_ID, True, False),
        ("member", SUPERUSER_ID, True, False),
    ],
)
@pytest.mark.parametrize("album", [False, True], ids=["photo", "album"])
async def test_restricted_download_applies_group_punishment(
    app,
    runtime_state,
    enabled_group,
    local_sdk,
    monkeypatch,
    role,
    user_id,
    punish,
    api_fails,
    album,
):
    from nonebot_plugin_jmdownloader.bot.handlers import download
    from nonebot_plugin_jmdownloader.bot.runtime import plugin_config
    from nonebot_plugin_jmdownloader.infra.storage import JmStorage

    monkeypatch.setattr(plugin_config, "jmcomic_punish_on_violation", punish)
    storage = enabled_group
    if album:
        storage.restriction.restricted_ids.add("41")
    else:
        storage.restriction.restricted_tags.add("general")
    command = "JM下载集" if album else "jm下载"
    event = message_event(f"{command} 41", role=role, user_id=user_id)
    expected_punishment = punish and role == "member" and user_id != SUPERUSER_ID

    async with app.test_matcher() as ctx:
        ctx.receive_event(create_bot(ctx), event)
        if expected_punishment:
            ctx.should_call_api(
                "set_group_ban",
                {"group_id": GROUP_ID, "user_id": user_id, "duration": 86400},
                exception=ActionFailed() if api_fails else None,
            )
        ctx.should_call_send(
            event,
            MessageContaining(
                "你已被加入本群jm黑名单" if expected_punishment else "被禁止下载"
            ),
        )
        ctx.should_finished(
            download.jm_album_download if album else download.jm_download
        )

    reopened = JmStorage(runtime_state, 3, storage.group_mode)
    assert (
        str(user_id) in reopened.get_group(GROUP_ID).blacklist
    ) == expected_punishment
    assert not reopened.users.user_limits
    assert local_sdk == [("album" if album else "photo", "41")]


@pytest.mark.parametrize("group", [True, False], ids=["group", "private"])
async def test_upload_api_failure_preserves_scene_specific_quota_behavior(
    app, enabled_group, local_sdk, group
):
    from nonebot_plugin_jmdownloader.bot.handlers.download import jm_download
    from nonebot_plugin_jmdownloader.bot.runtime import get_output_cache

    event = message_event("jm下载 41", group=group)
    path = get_output_cache().output_dir / "41.pdf"
    params = {"file": str(path), "name": path.name}
    params.update(
        {"group_id": GROUP_ID, "folder_id": "folder-id"}
        if group
        else {"user_id": USER_ID}
    )
    async with app.test_matcher() as ctx:
        ctx.receive_event(create_bot(ctx), event)
        ctx.should_call_send(event, MessageContaining("开始下载"))
        ctx.should_call_api(
            "upload_group_file" if group else "upload_private_file",
            params,
            exception=ActionFailed(),
        )
        ctx.should_call_send(event, "发送文件失败")
        if not group:
            ctx.should_finished(jm_download)
    assert enabled_group.users.get_limit(USER_ID, 3) == (2 if group else 3)


@pytest.mark.parametrize("group", [True, False], ids=["group", "private"])
async def test_query_sends_forward_to_current_scene(
    app, enabled_group, local_sdk, group
):
    from nonebot_plugin_jmdownloader.bot.handlers.query import jm_query

    event = message_event("JM查询 41", group=group)
    payload = {"group_id": GROUP_ID} if group else {"user_id": USER_ID}
    payload["messages"] = [
        MessageSegment.node_custom(BOT_ID, "jm查询结果", MessageContaining("jm41"))
    ]

    async with app.test_matcher() as ctx:
        ctx.receive_event(create_bot(ctx), event)
        ctx.should_pass_rule(jm_query)
        ctx.should_call_api(
            "send_group_forward_msg" if group else "send_private_forward_msg", payload
        )


async def test_search_fetches_next_api_page_and_ends_session(
    app, enabled_group, local_sdk, monkeypatch
):
    from nonebot_plugin_jmdownloader.bot.handlers.search import jm_next_page, jm_search
    from nonebot_plugin_jmdownloader.bot.runtime import get_sessions, plugin_config
    from nonebot_plugin_jmdownloader.infra.jm_client import JmClient

    monkeypatch.setattr(plugin_config, "jmcomic_results_per_page", 80)
    pages = {1: [str(index) for index in range(100, 180)], 2: ["180", "181"]}
    requests = []

    async def search(self, query, page=1):
        requests.append((query, page))
        return SimpleNamespace(iter_id=lambda: iter(pages[page]))

    monkeypatch.setattr(JmClient, "search", search)
    search_event = message_event("JM搜索 sample")
    next_event = message_event("jm下一页", message_id=2)
    no_session = message_event("JM下一页", message_id=3)
    async with app.test_matcher() as ctx:
        bot = create_bot(ctx)
        ctx.receive_event(bot, search_event)
        ctx.should_pass_rule(jm_search)
        ctx.should_call_send(search_event, "正在搜索中...", result={"message_id": 101})
        ctx.should_call_api(
            "send_group_forward_msg",
            {
                "group_id": GROUP_ID,
                "messages": [
                    MessageSegment.node_custom(
                        BOT_ID, "jm搜索结果", MessageContaining(f"jm{content_id} |")
                    )
                    for content_id in pages[1]
                ],
            },
        )
        ctx.should_call_send(search_event, NEXT_PAGE_HINT)
        ctx.should_call_api("delete_msg", {"message_id": 101})

        ctx.receive_event(bot, next_event)
        ctx.should_pass_rule(jm_next_page)
        ctx.should_call_send(
            next_event, "正在搜索更多内容...", result={"message_id": 102}
        )
        ctx.should_call_api(
            "send_group_forward_msg",
            {
                "group_id": GROUP_ID,
                "messages": [
                    MessageSegment.node_custom(
                        BOT_ID, "jm搜索结果", MessageContaining(f"jm{content_id} |")
                    )
                    for content_id in pages[2]
                ],
            },
        )
        ctx.should_call_send(next_event, "已显示所有搜索结果")
        ctx.should_call_api("delete_msg", {"message_id": 102})

        ctx.receive_event(bot, no_session)
        ctx.should_call_send(no_session, MessageContaining("没有进行中的搜索"))
        ctx.should_finished(jm_next_page)

    assert requests == [("sample", 1), ("sample", 2)]
    assert get_sessions().get(USER_ID) is None


async def test_admin_blacklist_commands_enforce_role_order(app, enabled_group):
    from nonebot_plugin_jmdownloader.bot.handlers.blacklist import (
        jm_ban_user,
        jm_blacklist,
        jm_unban_user,
    )

    target = 20002
    at = MessageSegment.at(target)
    denied = message_event(MessageSegment.text("JM拉黑 ") + at, role="admin")
    ban = message_event(MessageSegment.text("jm拉黑 ") + at, role="owner", message_id=2)
    listing = message_event("jm黑名单", role="admin", message_id=3)
    unban = message_event(
        MessageSegment.text("JM取消拉黑 ") + at, role="owner", message_id=4
    )
    async with app.test_matcher() as ctx:
        bot = create_bot(ctx)
        ctx.receive_event(bot, denied)
        ctx.should_call_api(
            "get_group_member_info",
            {"group_id": GROUP_ID, "user_id": target},
            result={"role": "owner"},
        )
        ctx.should_call_send(denied, "权限不足，无法操作该用户")
        ctx.should_finished(jm_ban_user)

        ctx.receive_event(bot, ban)
        ctx.should_call_api(
            "get_group_member_info",
            {"group_id": GROUP_ID, "user_id": target},
            result={"role": "admin"},
        )
        ctx.should_call_send(ban, at + "已加入本群jm黑名单")
        ctx.should_finished(jm_ban_user)

        ctx.receive_event(bot, listing)
        ctx.should_call_send(listing, MessageContaining(str(at)))
        ctx.should_finished(jm_blacklist)

        ctx.receive_event(bot, unban)
        ctx.should_call_api(
            "get_group_member_info",
            {"group_id": GROUP_ID, "user_id": target},
            result={"role": "admin"},
        )
        ctx.should_call_send(unban, at + "已移出本群jm黑名单")
        ctx.should_finished(jm_unban_user)

    assert not enabled_group.get_group(GROUP_ID).blacklist


async def test_group_folder_command_requires_permission_and_persists_selection(
    app, enabled_group
):
    from nonebot_plugin_jmdownloader.bot.handlers.group_control import jm_set_folder

    denied = message_event("jm设置文件夹 Library")
    allowed = message_event("JM设置文件夹 Library", role="admin", message_id=2)
    async with app.test_matcher() as ctx:
        bot = create_bot(ctx)
        ctx.receive_event(bot, denied)
        ctx.should_not_pass_permission(jm_set_folder)
        ctx.receive_event(bot, allowed)
        ctx.should_call_api(
            "get_group_root_files",
            {"group_id": GROUP_ID},
            result={
                "folders": [{"folder_name": "Library", "folder_id": "library-folder"}]
            },
        )
        ctx.should_call_send(allowed, "已设置本子储存文件夹")
        ctx.should_finished(jm_set_folder)

    assert enabled_group.get_group(GROUP_ID).folder_id == "library-folder"


async def test_group_toggle_commands_include_confirmation(app, enabled_group):
    from nonebot_plugin_jmdownloader.bot.handlers.group_control import (
        jm_disable_group,
        jm_disable_here,
        jm_enable_group,
        jm_enable_here,
    )

    enable_groups = message_event("jm开启群 301", user_id=SUPERUSER_ID)
    disable_groups = message_event("jm禁用群 302", user_id=SUPERUSER_ID, message_id=2)
    enable_here = message_event("开启JM", user_id=SUPERUSER_ID, message_id=3)
    disable_here = message_event("关闭jm", role="admin", message_id=4)
    confirm = message_event("确认", role="admin", message_id=5)
    async with app.test_matcher() as ctx:
        bot = create_bot(ctx)
        ctx.receive_event(bot, enable_groups)
        ctx.should_call_send(enable_groups, MessageContaining("301"))
        ctx.should_finished(jm_enable_group)
        ctx.receive_event(bot, disable_groups)
        ctx.should_call_send(disable_groups, MessageContaining("302"))
        ctx.should_finished(jm_disable_group)
        ctx.receive_event(bot, enable_here)
        ctx.should_call_send(enable_here, "已启用本群jm功能！")
        ctx.should_finished(jm_enable_here)
        ctx.receive_event(bot, disable_here)
        ctx.should_call_send(disable_here, MessageContaining("发送'确认'关闭"))
        ctx.should_rejected(jm_disable_here)
        ctx.receive_event(bot, confirm)
        ctx.should_call_send(confirm, "已禁用本群jm功能！")

    assert enabled_group.get_group(301).enabled is True
    assert enabled_group.get_group(302).enabled is False
    assert enabled_group.get_group(GROUP_ID).enabled is False


async def test_superuser_can_update_global_restrictions(app, enabled_group):
    from nonebot_plugin_jmdownloader.bot.handlers.ban_id_tag import (
        jm_forbid_id,
        jm_forbid_tag,
    )

    denied = message_event("jm禁用id 77")
    add_id = message_event("JM禁用id ignored 77", user_id=SUPERUSER_ID, group=False)
    add_tag = message_event(
        "JM禁用tag sample", user_id=SUPERUSER_ID, group=False, message_id=2
    )
    async with app.test_matcher() as ctx:
        bot = create_bot(ctx)
        ctx.receive_event(bot, denied)
        ctx.should_not_pass_permission(jm_forbid_id)
        ctx.receive_event(bot, add_id)
        ctx.should_call_send(add_id, MessageContaining("77"))
        ctx.should_finished(jm_forbid_id)
        ctx.receive_event(bot, add_tag)
        ctx.should_call_send(add_tag, MessageContaining("sample"))
        ctx.should_finished(jm_forbid_tag)

    assert enabled_group.restriction.is_photo_restricted("77")
    assert enabled_group.restriction.is_photo_restricted("78", ["sample"])
    assert "ignored" not in enabled_group.restriction.restricted_ids


async def test_album_gate_and_invalid_selection_stop_before_upload(
    app, enabled_group, local_sdk, monkeypatch
):
    from nonebot_plugin_jmdownloader.bot.handlers.download import jm_album_download
    from nonebot_plugin_jmdownloader.bot.runtime import plugin_config

    enabled_group.users.decrease_limit(USER_ID, 1, enabled_group.default_user_limit)
    disabled = message_event("jm下载集 41")
    monkeypatch.setattr(plugin_config, "jmcomic_allow_album_download", False)
    async with app.test_matcher() as ctx:
        ctx.receive_event(create_bot(ctx), disabled)
        ctx.should_call_send(disabled, "本子集下载功能未启用")
        ctx.should_finished(jm_album_download)
    assert local_sdk == []

    invalid = message_event("jm下载集 41 4", message_id=2)
    monkeypatch.setattr(plugin_config, "jmcomic_allow_album_download", True)
    async with app.test_matcher() as ctx:
        ctx.receive_event(create_bot(ctx), invalid)
        ctx.should_pass_rule(jm_album_download)
        ctx.should_call_send(invalid, MessageContaining("章节 4 超出范围"))
    assert local_sdk == [("album", "41")]
    assert enabled_group.users.get_limit(USER_ID) == 2


async def test_superuser_private_download_ignores_quota_and_group_content_rules(
    app, enabled_group, local_sdk
):
    from nonebot_plugin_jmdownloader.bot.runtime import get_output_cache

    enabled_group.users.decrease_limit(
        SUPERUSER_ID, 3, enabled_group.default_user_limit
    )
    enabled_group.restriction.restricted_ids.add("41")
    enabled_group.get_group(GROUP_ID).blacklist.add(str(SUPERUSER_ID))
    event = message_event("jm下载 41", group=False, user_id=SUPERUSER_ID)
    path = get_output_cache().output_dir / "41.pdf"

    async with app.test_matcher() as ctx:
        ctx.receive_event(create_bot(ctx), event)
        ctx.should_call_send(event, MessageContaining("开始下载"))
        ctx.should_call_api(
            "upload_private_file",
            {"user_id": SUPERUSER_ID, "file": str(path), "name": "41.pdf"},
        )

    assert enabled_group.users.get_limit(SUPERUSER_ID) == 0
    assert local_sdk == [("photo", "41"), ("download", "41")]


async def test_private_search_masks_restricted_tag_and_cleans_progress_message(
    app, enabled_group, local_sdk, monkeypatch
):
    from nonebot_plugin_jmdownloader.bot.handlers.search import jm_search
    from nonebot_plugin_jmdownloader.infra.jm_client import JmClient

    async def search(self, query, page=1):
        return SimpleNamespace(iter_id=lambda: iter(["41"]))

    enabled_group.restriction.restricted_tags.add("general")
    monkeypatch.setattr(JmClient, "search", search)
    event = message_event("jm搜索 sample", group=False)
    async with app.test_matcher() as ctx:
        ctx.receive_event(create_bot(ctx), event)
        ctx.should_pass_rule(jm_search)
        ctx.should_call_send(event, "正在搜索中...", result={"message_id": 101})
        ctx.should_call_api(
            "send_private_forward_msg",
            {
                "user_id": USER_ID,
                "messages": [
                    MessageSegment.node_custom(
                        BOT_ID, "jm搜索结果", "猫猫吃掉了一个不豪吃的本子"
                    )
                ],
            },
        )
        ctx.should_call_send(event, "已发送所有搜索结果")
        ctx.should_call_api("delete_msg", {"message_id": 101})
