"""下载命令处理

jm下载 和 jm下载集 命令，群聊和私聊统一处理。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path

from arclet.alconna import Alconna, Args, CommandMeta, MultiVar
from jmcomic import JmAlbumDetail, JmPhotoDetail
from nonebot import logger
from nonebot.adapters import Bot, Event
from nonebot.exception import ActionFailed, ApiNotAvailable, NetworkError
from nonebot.matcher import Matcher
from nonebot.permission import SUPERUSER
from nonebot_plugin_alconna import UniMessage
from nonebot_plugin_alconna.uniseg import SerializeFailed

from .. import DataManagerDep, JmServiceDep, VerifiedSession
from ..dependencies import (
    AlbumWithSelection,
    Photo,
    get_plugin_config_cached,
    get_user_download_lock,
)
from ..nonebot_utils import send_file
from ..session import group_key, is_admin, is_ascii_digits, is_onebot_v11, user_key
from .common import (
    group_enabled_check,
    on_jm_alconna,
    private_enabled_check,
    require_session,
    user_blacklist_check,
)

# region 辅助函数


def _coerce_optional_id(value: object) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    text = str(value).strip()
    return text or None


def _coerce_positive_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str):
        stripped = value.strip()
        if is_ascii_digits(stripped):
            parsed = int(stripped)
            return parsed if parsed > 0 else None
    return None


def _extract_selected_episode_entries(
    album: JmAlbumDetail, episodes: list[int] | None
) -> list[object]:
    episode_list = getattr(album, "episode_list", None) or []
    if episodes is None:
        return list(episode_list)
    return [episode_list[i] for i in episodes if 0 <= i < len(episode_list)]


def _extract_episode_id(entry: object) -> str | None:
    if isinstance(entry, (tuple, list)):
        if entry:
            return _coerce_optional_id(entry[0])
        return None
    entry_id = _coerce_optional_id(getattr(entry, "id", None))
    if entry_id is not None:
        return entry_id
    return _coerce_optional_id(entry)


def _extract_selected_episode_ids(
    album: JmAlbumDetail, episodes: list[int] | None
) -> list[str]:
    ids: list[str] = []
    for entry in _extract_selected_episode_entries(album, episodes):
        ep_id = _extract_episode_id(entry)
        if ep_id:
            ids.append(ep_id)
    return ids


def build_progress_message(
    photo: JmPhotoDetail, remaining_limit: int | None, jm: JmServiceDep
) -> str:
    """构建进度消息。"""
    info = jm.format_photo_info(photo)
    if remaining_limit is not None:
        return f"你本周还有 {remaining_limit} 次下载次数，开始下载...\n{info}"
    return f"开始下载...\n{info}"


def build_album_progress_message(
    album: JmAlbumDetail,
    episodes: list[int] | None,
    remaining_limit: int | None,
    jm: JmServiceDep,
) -> str:
    """构建本子集进度消息。"""
    info = jm.format_album_info(album)
    if episodes is not None:
        ep_display = ", ".join(str(i + 1) for i in episodes)
        info += f"\n📖 选择章节: 第{ep_display}话"
    prefix = (
        f"你本周还有 {remaining_limit} 次下载次数，开始下载..."
        if remaining_limit is not None
        else "开始下载..."
    )
    return f"{prefix}\n{info}"


async def _send_progress_text(matcher: Matcher, text: str, fallback_text: str) -> None:
    """发送进度提示；主消息被风控拦截时安全回退，避免中断下载流程。"""
    try:
        await matcher.send(text)
    except ActionFailed:
        try:
            await matcher.send(fallback_text)
        except (ActionFailed, NetworkError, ApiNotAvailable) as e:
            logger.warning(f"发送下载进度回退消息失败: {e}")
    except (NetworkError, ApiNotAvailable) as e:
        logger.warning(f"发送下载进度消息失败: {e}")


async def _check_file_size_limit(
    file_path: str, *, is_su: bool, matcher: Matcher
) -> None:
    """在发送前检查产物大小是否超过配置上限（超管豁免）。"""
    if is_su:
        return
    max_size_mb = get_plugin_config_cached().jmcomic_max_file_size_mb
    if max_size_mb <= 0:
        return

    try:
        size_bytes = await asyncio.to_thread(lambda: Path(file_path).stat().st_size)
    except OSError:
        await matcher.finish("下载失败")

    max_bytes = max_size_mb * 1024 * 1024
    if size_bytes > max_bytes:
        size_mb = size_bytes / (1024 * 1024)
        await matcher.finish(
            f"文件大小 {size_mb:.1f} MB，超过单次发送限制({max_size_mb} MB)，未扣除下载次数"
        )


# endregion

# region 前置检查 handler


async def download_limit_check(
    bot: Bot,
    event: Event,
    session: VerifiedSession,
    matcher: Matcher,
    dm: DataManagerDep,
) -> None:
    """下载次数快速前置检查（群聊和私聊都触发，超管不限制）。"""
    if await SUPERUSER(bot, event):
        return
    if not dm.users.has_limit(user_key(session), dm.default_user_limit):
        await matcher.finish("你的下载次数已经用完了！")


async def enforce_restriction(
    bot: Bot,
    event: Event,
    session: VerifiedSession,
    matcher: Matcher,
    dm: DataManagerDep,
    photo_id: str,
    tags: list[str],
    label: str,
    *,
    album_id: str | None = None,
    extra_ids: list[str] | None = None,
) -> None:
    """全局内容限制（私聊与群组/频道均阻止）；仅群组/频道对普通成员执行惩罚。"""
    if not dm.restriction.is_photo_restricted(
        photo_id,
        tags,
        album_id=album_id,
        extra_ids=extra_ids,
    ):
        return

    if session.scene.is_private:
        await matcher.finish(f"该{label}（或其tag）被禁止下载！")

    privileged = await SUPERUSER(bot, event) or is_admin(session)
    known_role = session.member is not None and bool(session.member.roles)
    if (
        get_plugin_config_cached().jmcomic_punish_on_violation
        and known_role
        and not privileged
    ):
        key = group_key(session)
        group = dm.get_group(key)
        if is_onebot_v11(session):
            try:
                await bot.call_api(
                    "set_group_ban",
                    group_id=int(session.scene.id),
                    user_id=int(session.user.id),
                    duration=86400,
                )
            except (ActionFailed, NetworkError, ApiNotAvailable):
                pass
        group.blacklist.add(session.user.id)
        await dm.save_group_async(key)
        message = UniMessage.at(session.user.id).text(
            f"该{label}（或其tag）被禁止下载！\n你已被加入本群jm黑名单"
        )
        await message.finish(target=event, bot=bot)
    await matcher.finish(f"该{label}（或其tag）被禁止下载！")


async def photo_restriction_check(
    bot: Bot,
    event: Event,
    session: VerifiedSession,
    matcher: Matcher,
    photo: Photo,
    dm: DataManagerDep,
) -> None:
    """检查单本的内容限制（双向核对 photo.id 与 photo.album_id，先于页数检查执行）。"""
    await enforce_restriction(
        bot,
        event,
        session,
        matcher,
        dm,
        photo.id,
        list(photo.tags or []),
        "本子",
        album_id=_coerce_optional_id(getattr(photo, "album_id", None)),
    )


async def page_count_check(
    bot: Bot, event: Event, matcher: Matcher, photo: Photo
) -> None:
    """检查单本页数是否超过限制（群聊和私聊都触发，超管豁免）。"""
    if await SUPERUSER(bot, event):
        return
    max_pages = get_plugin_config_cached().jmcomic_max_page_count
    if max_pages <= 0:
        return

    page_arr = getattr(photo, "page_arr", None)
    if not page_arr:
        return

    page_count = len(page_arr)
    if page_count > max_pages:
        await matcher.finish(
            f"该本子共 {page_count} 页，超过单次下载限制({max_pages}页)"
        )


async def album_enabled_check(matcher: Matcher) -> None:
    """本子集下载功能开关检查。"""
    if not get_plugin_config_cached().jmcomic_allow_album_download:
        await matcher.finish("本子集下载功能未启用")


async def album_restriction_check(
    bot: Bot,
    event: Event,
    session: VerifiedSession,
    matcher: Matcher,
    selection: AlbumWithSelection,
    dm: DataManagerDep,
) -> None:
    """检查本子集内容限制（核对 album.id、标签以及所选章节的全部 photo_id）。"""
    album, episodes = selection
    episode_ids = _extract_selected_episode_ids(album, episodes)
    await enforce_restriction(
        bot,
        event,
        session,
        matcher,
        dm,
        album.id,
        list(album.tags or []),
        "本子集",
        extra_ids=episode_ids,
    )


async def album_page_count_check(
    bot: Bot,
    event: Event,
    matcher: Matcher,
    selection: AlbumWithSelection,
    jm: JmServiceDep,
) -> None:
    """检查本子集所选章节总页数是否超过单次下载限制（超管豁免）。"""
    if await SUPERUSER(bot, event):
        return
    max_pages = get_plugin_config_cached().jmcomic_max_page_count
    if max_pages <= 0:
        return

    album, episodes = selection
    total_pages: int | None = None

    if episodes is None:
        total_pages = _coerce_positive_int(getattr(album, "page_count", None))

    if total_pages is None:
        entries = _extract_selected_episode_entries(album, episodes)
        counted = 0
        photo_ids_to_fetch: list[str] = []
        for entry in entries:
            entry_page_arr = getattr(entry, "page_arr", None)
            if isinstance(entry_page_arr, (list, tuple)):
                counted += len(entry_page_arr)
                continue
            entry_pages = _coerce_positive_int(getattr(entry, "page_count", None))
            if entry_pages is not None:
                counted += entry_pages
                continue
            ep_id = _extract_episode_id(entry)
            if ep_id and is_ascii_digits(ep_id):
                photo_ids_to_fetch.append(ep_id)

        if photo_ids_to_fetch:
            sem = asyncio.Semaphore(5)

            async def _fetch_pages(ep_id: str) -> int:
                async with sem:
                    try:
                        ep_photo = await jm.get_photo(ep_id)
                    except Exception:
                        logger.warning(
                            f"获取章节页数失败: album_id={album.id}, photo_id={ep_id}",
                            exc_info=True,
                        )
                        return 0
                ep_page_arr = getattr(ep_photo, "page_arr", None)
                if isinstance(ep_page_arr, (list, tuple)):
                    return len(ep_page_arr)
                return _coerce_positive_int(getattr(ep_photo, "page_count", None)) or 0

            counts = await asyncio.gather(
                *(_fetch_pages(ep_id) for ep_id in photo_ids_to_fetch)
            )
            counted += sum(counts)

        if counted > 0:
            total_pages = counted

    if total_pages is not None and total_pages > max_pages:
        await matcher.finish(
            f"所选本子集共 {total_pages} 页，超过单次下载限制({max_pages}页)"
        )


# endregion

# region 下载与上传事务流程


async def upload_prepared_file(
    bot: Bot,
    event: Event,
    session: VerifiedSession,
    matcher: Matcher,
    dm: DataManagerDep,
    file_path: str,
    name: str,
) -> None:
    """上传已准备好的文件，屏蔽底层适配器/IO异常并给出友好提示。"""
    folder_id = None
    if not session.scene.is_private:
        folder_id = dm.get_group(group_key(session)).folder_id
    try:
        await send_file(bot, event, session, file_path, name, folder_id)
    except SerializeFailed:
        await matcher.finish("当前平台不支持文件发送，未扣除下载次数")
    except (ActionFailed, NetworkError, ApiNotAvailable, OSError, TimeoutError):
        logger.warning(f"发送文件失败: name={name}", exc_info=True)
        await matcher.finish("发送文件失败，未扣除下载次数")


async def _run_download_pipeline(
    *,
    bot: Bot,
    event: Event,
    session: VerifiedSession,
    matcher: Matcher,
    dm: DataManagerDep,
    jm: JmServiceDep,
    build_progress: Callable[[int | None], str],
    fallback_progress: str,
    prepare_file: Callable[[], Awaitable[tuple[str, str] | None]],
    build_upload_name: Callable[[str], str],
    log_label: str,
) -> None:
    """串行化单用户下载并执行原子额度预扣、准备、体积校验、上传、临时副本清理及失败退额。"""
    is_su = await SUPERUSER(bot, event)
    uid_key = user_key(session)

    async with get_user_download_lock(uid_key):
        reserved = False
        remaining_before: int | None = None
        if not is_su:
            reserved = await dm.reserve_user_limit(uid_key, 1)
            if not reserved:
                await matcher.finish("你的下载次数已经用完了！")
            remaining_before = dm.users.get_limit(uid_key, dm.default_user_limit) + 1

        upload_succeeded = False
        try:
            await _send_progress_text(
                matcher, build_progress(remaining_before), fallback_progress
            )
            async with jm.cache_usage():
                try:
                    result = await prepare_file()
                except Exception:
                    logger.warning(f"下载失败: {log_label}", exc_info=True)
                    await matcher.finish("下载失败")

                if result is None:
                    await matcher.finish("下载失败")

                file_path, ext = result
                try:
                    await _check_file_size_limit(
                        file_path, is_su=is_su, matcher=matcher
                    )
                    await upload_prepared_file(
                        bot,
                        event,
                        session,
                        matcher,
                        dm,
                        file_path,
                        build_upload_name(ext),
                    )
                    upload_succeeded = True
                finally:
                    jm.cleanup_ephemeral_output(file_path)
        finally:
            if reserved and not upload_succeeded:
                try:
                    await dm.refund_user_limit(uid_key, 1)
                except Exception:
                    logger.exception(f"退回用户下载次数失败: user_key={uid_key}")


async def download_and_upload(
    bot: Bot,
    event: Event,
    session: VerifiedSession,
    matcher: Matcher,
    photo: Photo,
    dm: DataManagerDep,
    jm: JmServiceDep,
) -> None:
    """所有平台共用单本下载流程；缓存租约与临时 MD5 清理覆盖上传全过程。"""
    await _run_download_pipeline(
        bot=bot,
        event=event,
        session=session,
        matcher=matcher,
        dm=dm,
        jm=jm,
        build_progress=lambda remaining: build_progress_message(photo, remaining, jm),
        fallback_progress="本子信息可能被屏蔽，已开始下载",
        prepare_file=lambda: jm.prepare_photo_file(photo),
        build_upload_name=lambda ext: f"{photo.id}{ext}",
        log_label=f"photo_id={photo.id}",
    )


async def album_download_and_upload(
    bot: Bot,
    event: Event,
    session: VerifiedSession,
    matcher: Matcher,
    selection: AlbumWithSelection,
    dm: DataManagerDep,
    jm: JmServiceDep,
) -> None:
    """下载并发送本子集；缓存租约与临时 MD5 清理覆盖上传全过程。"""
    album, episodes = selection
    output_name = jm.get_album_output_name(album, episodes)
    await _run_download_pipeline(
        bot=bot,
        event=event,
        session=session,
        matcher=matcher,
        dm=dm,
        jm=jm,
        build_progress=lambda remaining: build_album_progress_message(
            album, episodes, remaining, jm
        ),
        fallback_progress="本子集信息可能被屏蔽，已开始下载",
        prepare_file=lambda: jm.prepare_album_file(album, episodes),
        build_upload_name=lambda ext: f"{output_name}{ext}",
        log_label=f"album_id={album.id}",
    )


# endregion

# region 命令注册

jm_download = on_jm_alconna(
    Alconna(
        "jm下载",
        Args["photo_id?", str]["extra?", MultiVar(str, "*")],
        meta=CommandMeta(strict=False),
    ),
    aliases={"JM下载", "Jm下载", "jM下载"},
    handlers=[
        require_session,  # 1. 安全会话校验（fail-closed）
        private_enabled_check,  # 2. 私聊功能开关检查
        group_enabled_check,  # 3. 群聊启用检查
        user_blacklist_check,  # 4. 群聊黑名单检查
        download_limit_check,  # 5. 下载次数快速预检
        photo_restriction_check,  # 6. 全局内容限制检查（先于页数限制）
        page_count_check,  # 7. 页数限制检查（超管豁免）
        download_and_upload,  # 8. 原子预扣额度、准备、体积检查、上传与失败退额
    ],
)

jm_album_download = on_jm_alconna(
    Alconna(
        "jm下载集",
        Args["album_id?", str]["episodes?", MultiVar(str, "*")],
        meta=CommandMeta(strict=False),
    ),
    aliases={"JM下载集", "Jm下载集", "jM下载集"},
    handlers=[
        require_session,  # 1. 安全会话校验（fail-closed）
        album_enabled_check,  # 2. 本子集功能开关检查
        private_enabled_check,  # 3. 私聊功能开关检查
        group_enabled_check,  # 4. 群聊启用检查
        user_blacklist_check,  # 5. 群聊黑名单检查
        download_limit_check,  # 6. 下载次数快速预检
        album_restriction_check,  # 7. 全局内容限制检查（含全部所选章节）
        album_page_count_check,  # 8. 本子集总页数检查（超管豁免）
        album_download_and_upload,  # 9. 原子预扣额度、准备、体积检查、上传与失败退额
    ],
)

# endregion
