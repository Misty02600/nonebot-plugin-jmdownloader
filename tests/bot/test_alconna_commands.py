"""所有 15 个 on_alconna 命令、跨平台语法归一化、Waiter 交互、群控与定时任务回归测试。"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import nonebot
import pytest
from nonebot.exception import ActionFailed
from nonebot.message import handle_event
from PIL import Image


def _setup_mock_env(tmp_path, monkeypatch, platform, session_factory):
    from jmcomic import JmPhotoDetail
    from nonebot_plugin_uninfo import Role, Scene, SceneType
    from nonebot_plugin_uninfo.adapters import INFO_FETCHER_MAPPING

    from nonebot_plugin_jmdownloader.bot import dependencies
    from nonebot_plugin_jmdownloader.core.enums import GroupListMode
    from nonebot_plugin_jmdownloader.infra.data_manager import DataManager
    from nonebot_plugin_jmdownloader.infra.jm_service import (
        AvatarDownloadError,
        JMService,
    )
    from nonebot_plugin_jmdownloader.infra.search_session import SessionCache

    name, bot, event_factory = platform
    session = session_factory(
        adapter=name, scope="QQClient" if name == "OneBot V11" else name
    )
    if name == "Discord":
        session.scene = Scene(
            "100", SceneType.CHANNEL_TEXT, parent=Scene("200", SceneType.GUILD)
        )
    session.member.roles = [Role("MEMBER", 1)]
    fetcher = SimpleNamespace(fetch=AsyncMock(return_value=session))
    monkeypatch.setitem(INFO_FETCHER_MAPPING, name, fetcher)

    dm = DataManager(tmp_path, 5, GroupListMode.WHITELIST)
    photo = Mock(spec=JmPhotoDetail)
    photo.id = "123456"
    photo.album_id = "123456"
    photo.tags = ["normal"]
    photo.page_arr = ["p1", "p2"]
    photo.is_single_album = True

    jm = Mock(spec=JMService)
    jm.output_dir = tmp_path / "cache"
    jm.get_photo = AsyncMock(return_value=photo)
    jm.format_photo_info.return_value = "JM123456 title"
    jm.download_avatar = AsyncMock(side_effect=AvatarDownloadError("unavailable"))
    output = tmp_path / "123456.pdf"
    output.write_bytes(b"%PDF-1.4\n%%EOF")
    jm.prepare_photo_file = AsyncMock(return_value=(str(output), ".pdf"))
    jm.search = AsyncMock(
        return_value=SimpleNamespace(iter_id=lambda: iter(["123456"]))
    )

    @asynccontextmanager
    async def cache_usage():
        yield

    jm.cache_usage = cache_usage

    sessions = SessionCache()
    monkeypatch.setattr(dependencies, "_jm_service", jm)
    monkeypatch.setattr(dependencies, "_data_manager", dm)
    monkeypatch.setattr(dependencies, "_sessions", sessions)

    sent: list[object] = []
    calls: list[tuple[str, dict[str, object]]] = []

    async def send(event, message, **kwargs):
        sent.append(message)
        return SimpleNamespace(
            message_id=99, chat=SimpleNamespace(id=100), id=99, channel_id=100
        )

    async def call_api(api, **kwargs):
        calls.append((api, kwargs))
        return {"message_id": 99}

    monkeypatch.setattr(bot, "send", AsyncMock(side_effect=send))
    monkeypatch.setattr(bot, "call_api", AsyncMock(side_effect=call_api))
    return SimpleNamespace(
        name=name,
        bot=bot,
        event=event_factory,
        session=session,
        fetcher=fetcher,
        dm=dm,
        jm=jm,
        photo=photo,
        sessions=sessions,
        sent=sent,
        calls=calls,
    )


def test_all_15_commands_use_on_alconna_and_no_matcher_permission():
    from nonebot_plugin_alconna.matcher import AlconnaMatcher

    plugin = nonebot.get_plugin("nonebot_plugin_jmdownloader")
    assert plugin is not None
    assert len(plugin.matcher) == 15
    for matcher in plugin.matcher:
        assert issubclass(matcher, AlconnaMatcher)
        assert matcher.priority == 5
        assert matcher.block is True
        assert not matcher.permission.checkers


async def test_non_command_messages_trigger_zero_uninfo_fetch(
    tmp_path, monkeypatch, platform, session_factory
):
    """普通聊天消息不得触发任何 uninfo.fetch() 平台 API 调用（修复 #11.9）。"""
    env = _setup_mock_env(tmp_path, monkeypatch, platform, session_factory)
    await handle_event(env.bot, env.event("hello normal chat message"))
    await handle_event(env.bot, env.event("jm下载123456"))
    env.fetcher.fetch.assert_not_awaited()
    assert not env.sent


@pytest.mark.parametrize("platform", ["Discord"], indirect=True)
async def test_discord_leading_bot_mention_matches_alconna(
    app, tmp_path, monkeypatch, platform, session_factory
):
    from nonebot_plugin_jmdownloader.bot.handlers.download import jm_download

    env = _setup_mock_env(tmp_path, monkeypatch, platform, session_factory)
    ev = env.event("<@12345> /jm下载 123456")
    async with app.test_matcher(jm_download) as ctx:
        ctx.receive_event(env.bot, ev)
        ctx.should_pass_rule(jm_download)
        ctx.should_pass_permission(jm_download)
    env.jm.prepare_photo_file.assert_awaited_once_with(env.photo)


@pytest.mark.parametrize("platform", ["Telegram"], indirect=True)
async def test_telegram_cmd_at_bot_username_matches_and_ignores_other_bot(
    app, tmp_path, monkeypatch, platform, session_factory
):
    from nonebot.adapters.telegram.event import Event as TelegramEvent

    from nonebot_plugin_jmdownloader.bot.handlers.download import jm_download
    from nonebot_plugin_jmdownloader.bot.handlers.search import jm_search

    env = _setup_mock_env(tmp_path, monkeypatch, platform, session_factory)
    env.bot.username = "my_jm_bot"

    def _make_tg_event(msg_id: int, text: str, entities: list[dict[str, object]]):
        return TelegramEvent.parse_event(
            {
                "update_id": msg_id,
                "message": {
                    "message_id": msg_id,
                    "date": 0,
                    "chat": {"id": 100, "type": "group"},
                    "from": {"id": 42, "is_bot": False, "first_name": "U"},
                    "text": text,
                    "entities": entities,
                },
            }
        )

    # 1. Realistic Telegram bot_command + mention split for THIS bot (/jm下载@my_jm_bot 123456)
    ev_split_self = _make_tg_event(
        50001,
        "/jm下载@my_jm_bot 123456",
        [
            {"offset": 0, "length": 3, "type": "bot_command"},
            {"offset": 5, "length": 10, "type": "mention"},
        ],
    )
    async with app.test_matcher(jm_download) as ctx:
        ctx.receive_event(env.bot, ev_split_self)
        ctx.should_pass_rule(jm_download)
        ctx.should_pass_permission(jm_download)
    env.jm.prepare_photo_file.assert_awaited_once_with(env.photo)

    # 2. Realistic split for OTHER bot on jm下载 -> MUST NOT match / hijack
    ev_split_other_dl = _make_tg_event(
        50002,
        "/jm下载@other_bot 123456",
        [
            {"offset": 0, "length": 3, "type": "bot_command"},
            {"offset": 5, "length": 10, "type": "mention"},
        ],
    )
    async with app.test_matcher(jm_download) as ctx:
        ctx.receive_event(env.bot, ev_split_other_dl)
        ctx.should_not_pass_rule(jm_download)

    # 3. Realistic split for OTHER bot on jm搜索 -> MUST NOT hijack live search
    ev_split_other_search = _make_tg_event(
        50003,
        "/jm搜索@other_bot hello",
        [
            {"offset": 0, "length": 3, "type": "bot_command"},
            {"offset": 5, "length": 10, "type": "mention"},
        ],
    )
    async with app.test_matcher(jm_search) as ctx:
        ctx.receive_event(env.bot, ev_split_other_search)
        ctx.should_not_pass_rule(jm_search)
    env.jm.search.assert_not_awaited()

    # 4. Single-segment plain text for THIS bot vs OTHER bot
    ev_plain_self = _make_tg_event(50004, "/jm下载@my_jm_bot 123456", [])
    async with app.test_matcher(jm_download) as ctx:
        ctx.receive_event(env.bot, ev_plain_self)
        ctx.should_pass_rule(jm_download)
        ctx.should_pass_permission(jm_download)
    assert env.jm.prepare_photo_file.await_count == 2

    ev_plain_other = _make_tg_event(50005, "/jm下载@other_bot 123456", [])
    async with app.test_matcher(jm_download) as ctx:
        ctx.receive_event(env.bot, ev_plain_other)
        ctx.should_not_pass_rule(jm_download)

    # 5. Unknown bot.username (None) MUST fail closed for BOTH split and plain `/cmd@bot`
    env.bot.username = None
    ev_unknown_split = _make_tg_event(
        50006,
        "/jm下载@my_jm_bot 123456",
        [
            {"offset": 0, "length": 3, "type": "bot_command"},
            {"offset": 5, "length": 10, "type": "mention"},
        ],
    )
    async with app.test_matcher(jm_download) as ctx:
        ctx.receive_event(env.bot, ev_unknown_split)
        ctx.should_not_pass_rule(jm_download)

    ev_unknown_plain = _make_tg_event(50007, "/jm下载@my_jm_bot 123456", [])
    async with app.test_matcher(jm_download) as ctx:
        ctx.receive_event(env.bot, ev_unknown_plain)
        ctx.should_not_pass_rule(jm_download)


@pytest.mark.parametrize("platform", ["OneBot V11"], indirect=True)
async def test_ban_id_tag_commands_aliases_and_unicode_digit_rejection(
    app, tmp_path, monkeypatch, platform, session_factory
):
    from nonebot_plugin_jmdownloader.bot.handlers.ban_id_tag import (
        jm_forbid_id,
        jm_forbid_tag,
    )

    env = _setup_mock_env(tmp_path, monkeypatch, platform, session_factory)
    monkeypatch.setattr(env.bot.config, "superusers", {"onebot:42"})

    # Unicode superscript digit "²" must be rejected, valid ASCII IDs accepted
    async with app.test_matcher(jm_forbid_id) as ctx:
        ctx.receive_event(env.bot, env.event("/JM禁用ID ² ١٢٣"))
        ctx.should_pass_rule(jm_forbid_id)
        ctx.should_finished(jm_forbid_id)
    assert "²" not in env.dm.restriction.restricted_ids
    assert "请输入有效的jm号" in str(env.sent[-1])

    async with app.test_matcher(jm_forbid_id) as ctx:
        ctx.receive_event(env.bot, env.event("/jm禁用ID 777888 999000"))
        ctx.should_pass_rule(jm_forbid_id)
        ctx.should_finished(jm_forbid_id)
    assert {"777888", "999000"} <= env.dm.restriction.restricted_ids

    async with app.test_matcher(jm_forbid_tag) as ctx:
        ctx.receive_event(env.bot, env.event("/JM禁用TAG BadTag AnotherTag"))
        ctx.should_pass_rule(jm_forbid_tag)
        ctx.should_finished(jm_forbid_tag)
    assert {"BadTag", "AnotherTag"} <= env.dm.restriction.restricted_tags

    # Non-superuser silently finishes without modifying restrictions
    monkeypatch.setattr(env.bot.config, "superusers", set())
    before_count = len(env.sent)
    async with app.test_matcher(jm_forbid_id) as ctx:
        ctx.receive_event(env.bot, env.event("/jm禁用id 111222"))
        ctx.should_pass_rule(jm_forbid_id)
        ctx.should_finished(jm_forbid_id)
    assert "111222" not in env.dm.restriction.restricted_ids
    assert len(env.sent) == before_count


@pytest.mark.parametrize("platform", ["OneBot V11"], indirect=True)
async def test_group_control_aliases_enable_here_and_folder_schemas(
    app, tmp_path, monkeypatch, platform, session_factory
):
    from nonebot_plugin_uninfo import Role

    from nonebot_plugin_jmdownloader.bot.handlers.group_control import (
        jm_disable_group,
        jm_enable_here,
        jm_set_folder,
    )

    env = _setup_mock_env(tmp_path, monkeypatch, platform, session_factory)
    monkeypatch.setattr(env.bot.config, "superusers", {"onebot:42"})

    # Newly added JM禁用群 / jm关闭群 aliases + non-ASCII digit rejection
    async with app.test_matcher(jm_disable_group) as ctx:
        ctx.receive_event(env.bot, env.event("/JM关闭群 ²"))
        ctx.should_pass_rule(jm_disable_group)
        ctx.should_finished(jm_disable_group)
    assert "请输入有效的群号" in str(env.sent[-1])

    async with app.test_matcher(jm_disable_group) as ctx:
        ctx.receive_event(env.bot, env.event("/JM禁用群 100"))
        ctx.should_pass_rule(jm_disable_group)
        ctx.should_finished(jm_disable_group)
    assert env.dm.get_group("100").enabled is False

    # 开启jm enables current group
    async with app.test_matcher(jm_enable_here) as ctx:
        ctx.receive_event(env.bot, env.event("/开启JM"))
        ctx.should_pass_rule(jm_enable_here)
        ctx.should_finished(jm_enable_here)
    assert env.dm.get_group("100").enabled is True

    # Folder creation across NapCat / LLOneBot / go-cqhttp (including folders: None)
    env.session.member.roles = [Role("ADMINISTRATOR", 10)]
    api_responses = iter(
        [
            {"folders": None},  # initial get_group_root_files returns null folders
            {"folder_id": "llonebot-folder-1"},  # LLOneBot direct folder_id
        ]
    )
    monkeypatch.setattr(
        env.bot,
        "call_api",
        AsyncMock(side_effect=lambda api, **kw: next(api_responses)),
    )
    async with app.test_matcher(jm_set_folder) as ctx:
        ctx.receive_event(env.bot, env.event("/jm设置文件夹 我的本子"))
        ctx.should_pass_rule(jm_set_folder)
        ctx.should_finished(jm_set_folder)
    assert env.dm.get_group("100").folder_id == "llonebot-folder-1"

    # go-cqhttp returns empty dict on create -> falls back to re-querying root files
    api_responses_2 = iter(
        [
            {"folders": []},
            {},
            {"folders": [{"folder_name": "LagrangeDir", "folder_id": "lag-99"}]},
        ]
    )
    monkeypatch.setattr(
        env.bot,
        "call_api",
        AsyncMock(side_effect=lambda api, **kw: next(api_responses_2)),
    )
    async with app.test_matcher(jm_set_folder) as ctx:
        ctx.receive_event(env.bot, env.event("/jm设置文件夹 LagrangeDir"))
        ctx.should_pass_rule(jm_set_folder)
        ctx.should_finished(jm_set_folder)
    assert env.dm.get_group("100").folder_id == "lag-99"


@pytest.mark.parametrize("platform", ["Discord"], indirect=True)
async def test_disable_here_waiter_cross_channel_isolation_and_confirmation(
    tmp_path, monkeypatch, platform, session_factory
):
    """验证关闭jm通过 waiter 严格绑定原用户+原频道，跨频道/他人回复绝不误关其他频道。"""
    from nonebot_plugin_uninfo import Role, Scene, SceneType
    from nonebot_plugin_uninfo.adapters import INFO_FETCHER_MAPPING

    from nonebot_plugin_jmdownloader.bot.session import group_key

    env = _setup_mock_env(tmp_path, monkeypatch, platform, session_factory)

    # Dynamic fetcher returning true channel session per event
    async def dynamic_fetch(bot, event):
        ch_id = str(getattr(event, "channel_id", "100"))
        g_id = getattr(event, "guild_id", None)
        u_id = str(event.get_user_id())
        if not isinstance(g_id, (int, str)):
            return session_factory(
                adapter="Discord", scope="Discord", private=True, user_id=u_id
            )
        s = session_factory(
            adapter="Discord",
            scope="Discord",
            private=False,
            role="ADMINISTRATOR",
            user_id=u_id,
            scene_id=ch_id,
            parent_id=str(g_id),
        )
        s.scene = Scene(
            ch_id, SceneType.CHANNEL_TEXT, parent=Scene(str(g_id), SceneType.GUILD)
        )
        s.member.roles = [Role("ADMINISTRATOR", 10)]
        return s

    monkeypatch.setitem(
        INFO_FETCHER_MAPPING,
        "Discord",
        SimpleNamespace(fetch=AsyncMock(side_effect=dynamic_fetch)),
    )

    ch_a_session = await dynamic_fetch(
        env.bot, env.event("/关闭jm", scene_id=100, guild_id=200)
    )
    ch_b_session = await dynamic_fetch(
        env.bot, env.event("确认", scene_id=101, guild_id=200)
    )
    key_a = group_key(ch_a_session)
    key_b = group_key(ch_b_session)

    # 1. Start /关闭jm in Channel A
    task = asyncio.create_task(
        handle_event(
            env.bot, env.event("/关闭jm", user_id=42, scene_id=100, guild_id=200)
        )
    )
    await asyncio.sleep(0.05)
    assert any("发送'确认'关闭" in str(m) for m in env.sent)

    # 2. Same user says "确认" in Channel B or DM -> MUST BE IGNORED, neither A nor B disabled!
    await handle_event(
        env.bot, env.event("确认", user_id=42, scene_id=101, guild_id=200)
    )
    await handle_event(env.bot, env.event("确认", private=True, user_id=42))
    await asyncio.sleep(0.02)
    assert not task.done()
    assert env.dm.get_group(key_b).enabled is not False
    assert env.dm.get_group(key_a).enabled is not False

    # 3. Different user says "确认" in Channel A -> MUST BE IGNORED!
    await handle_event(
        env.bot, env.event("确认", user_id=99, scene_id=100, guild_id=200)
    )
    await asyncio.sleep(0.02)
    assert not task.done()

    # 4. Original user says " 确认 " (with spaces) in Channel A -> disables ONLY Channel A!
    await handle_event(
        env.bot, env.event(" 确认 ", user_id=42, scene_id=100, guild_id=200)
    )
    await asyncio.wait_for(task, timeout=2.0)
    assert env.dm.get_group(key_a).enabled is False
    assert env.dm.get_group(key_b).enabled is not False
    assert "已禁用本群jm功能" in str(env.sent[-1])

    # 5. Cancellation reply ("取消") cancels cleanly
    env.dm.get_group(key_a).enabled = True
    task_cancel = asyncio.create_task(
        handle_event(
            env.bot, env.event("/关闭JM", user_id=42, scene_id=100, guild_id=200)
        )
    )
    await asyncio.sleep(0.05)
    await handle_event(
        env.bot, env.event("不关了", user_id=42, scene_id=100, guild_id=200)
    )
    await asyncio.wait_for(task_cancel, timeout=2.0)
    assert env.dm.get_group(key_a).enabled is True
    assert "已取消关闭" in str(env.sent[-1])

    # 6. Prompt send failure (ActionFailed) must NOT leak priority=0 waiter matcher
    from nonebot.matcher import matchers

    before_prio0 = len(matchers[0])
    monkeypatch.setattr(
        env.bot, "send", AsyncMock(side_effect=ActionFailed("prompt failed"))
    )
    await handle_event(
        env.bot, env.event("/关闭jm", user_id=42, scene_id=100, guild_id=200)
    )
    assert len(matchers[0]) == before_prio0


@pytest.mark.parametrize("platform", ["Telegram"], indirect=True)
async def test_search_empty_results_ttl_refresh_and_image_error_handling(
    app, tmp_path, monkeypatch, platform, session_factory
):
    from nonebot_plugin_jmdownloader.bot.handlers import search
    from nonebot_plugin_jmdownloader.bot.session import search_key

    env = _setup_mock_env(tmp_path, monkeypatch, platform, session_factory)

    # All get_photo failing -> must NOT claim success or advance page
    env.jm.get_photo = AsyncMock(side_effect=RuntimeError("boom"))
    async with app.test_matcher(search.jm_search) as ctx:
        ctx.receive_event(env.bot, env.event("/jm搜索 failure"))
        ctx.should_pass_rule(search.jm_search)
        ctx.should_finished(search.jm_search)
    assert "搜索结果获取失败" in str(env.sent[-1])
    assert env.sessions.get(search_key(env.session)) is None

    # Corrupt avatar triggers ImageProcessingError -> handled cleanly, text still sent
    env.jm.get_photo = AsyncMock(return_value=env.photo)
    env.jm.download_avatar = AsyncMock(return_value=BytesIO(b"not-a-valid-image"))
    msgs = await search.build_search_result_messages(
        ["123456"], env.dm, env.jm, "blocked"
    )
    assert len(msgs) == 1
    assert "JM123456" in str(msgs[0])

    # Valid avatar attaches Image with explicit mimetype="image/jpeg"
    img_buf = BytesIO()
    Image.new("RGBA", (8, 8), color=(255, 0, 0, 128)).save(img_buf, format="PNG")
    img_buf.seek(0)
    env.jm.download_avatar = AsyncMock(return_value=img_buf)
    msgs_ok = await search.build_search_result_messages(
        ["123456"], env.dm, env.jm, "blocked"
    )
    assert len(msgs_ok) == 1
    img_segs = [s for s in msgs_ok[0] if s.type == "image"]
    assert len(img_segs) == 1
    assert img_segs[0].mimetype == "image/jpeg"

    # Next page refreshes session TTL via sessions.set()
    set_spy = Mock(wraps=env.sessions.set)
    monkeypatch.setattr(env.sessions, "set", set_spy)
    env.jm.search = AsyncMock(
        return_value=SimpleNamespace(iter_id=lambda: iter([str(i) for i in range(45)]))
    )
    async with app.test_matcher(search.jm_search) as ctx:
        ctx.receive_event(env.bot, env.event("/jm搜索 many"))
        ctx.should_pass_rule(search.jm_search)
    calls_before = set_spy.call_count
    async with app.test_matcher(search.jm_next_page) as ctx:
        ctx.receive_event(env.bot, env.event("/jm下一页"))
        ctx.should_pass_rule(search.jm_next_page)
    assert set_spy.call_count == calls_before + 1


@pytest.mark.parametrize("platform", ["Telegram"], indirect=True)
async def test_query_handles_album_and_image_errors_cleanly(
    app, tmp_path, monkeypatch, platform, session_factory
):
    from nonebot_plugin_jmdownloader.bot.handlers.query import jm_query

    env = _setup_mock_env(tmp_path, monkeypatch, platform, session_factory)
    env.photo.is_single_album = False
    env.jm.get_album_from_photo = AsyncMock(side_effect=RuntimeError("network err"))
    env.jm.download_avatar = AsyncMock(return_value=BytesIO(b"corrupted"))
    async with app.test_matcher(jm_query) as ctx:
        ctx.receive_event(env.bot, env.event("/jm查询 123456"))
        ctx.should_pass_rule(jm_query)
    assert any("JM123456" in str(m) for m in env.sent)


async def test_scheduled_jobs_config_and_execution(tmp_path, monkeypatch):
    from nonebot_plugin_apscheduler import scheduler

    from nonebot_plugin_jmdownloader.bot import dependencies
    from nonebot_plugin_jmdownloader.bot.handlers.scheduled import (
        clear_cache_dir,
        reset_user_limits,
    )
    from nonebot_plugin_jmdownloader.core.enums import GroupListMode
    from nonebot_plugin_jmdownloader.infra.data_manager import DataManager

    reset_job = scheduler.get_job("jmdownloader_reset_user_limits")
    clear_job = scheduler.get_job("jmdownloader_clear_cache_dir")
    assert reset_job is not None
    assert clear_job is not None
    assert reset_job.misfire_grace_time == 3600
    assert clear_job.misfire_grace_time == 3600
    assert reset_job.coalesce is True
    assert clear_job.coalesce is True
    assert reset_job.max_instances == 1
    assert clear_job.max_instances == 1

    dm = DataManager(tmp_path, 5, GroupListMode.WHITELIST)
    dm.users.user_limits["u1"] = 1
    jm = SimpleNamespace(output_dir=tmp_path / "cache", clear_cache=AsyncMock())
    monkeypatch.setattr(dependencies, "_data_manager", dm)
    monkeypatch.setattr(dependencies, "_jm_service", jm)

    await reset_user_limits()
    assert dm.users.get_limit("u1") == 5

    await clear_cache_dir()
    jm.clear_cache.assert_awaited_once()

    # Fallback error path in download progress does not crash when fallback send also fails
    from nonebot_plugin_jmdownloader.bot.handlers.download import _send_progress_text

    bad_matcher = SimpleNamespace(send=AsyncMock(side_effect=ActionFailed("fail")))
    await _send_progress_text(bad_matcher, "main", "fallback")
    assert bad_matcher.send.await_count == 2
