"""从当前命令提取参数并校验 JM 本子和本子集。"""

from typing import Annotated

from jmcomic import JmAlbumDetail, JmPhotoDetail, MissingAlbumPhotoException
from nonebot import logger
from nonebot.adapters.onebot.v11 import Message
from nonebot.matcher import Matcher
from nonebot.params import CommandArg, Depends

from ...services.download import parse_episode_selection
from ..runtime import get_jm_client


async def target_user_id(matcher: Matcher, arg: Message = CommandArg()) -> int:
    """解析并验证 @ 目标必填"""
    for seg in arg:
        if seg.type == "at" and seg.data.get("qq") and seg.data["qq"] != "all":
            return int(seg.data["qq"])
    await matcher.finish("请使用@指定目标用户")


TargetUserId = Annotated[int, Depends(target_user_id)]


async def get_arg_text(arg: Message = CommandArg()) -> str:
    """提取命令参数的纯文本

    NoneBot 的 EventPlainText() 是整条消息的文本（包含命令），
    而 CommandArg() 是去掉命令后的参数部分，但是 Message 类型。
    这个依赖提供命令参数的纯文本形式，并自动 strip。
    """
    return arg.extract_plain_text().strip()


ArgText = Annotated[str, Depends(get_arg_text)]


async def get_photo(photo_id: ArgText, matcher: Matcher) -> JmPhotoDetail:
    """从命令参数获取 Photo（验证 + API 调用）

    1. 验证 photo_id 格式（必须是数字）
    2. 调用 API 获取 photo 详情
    3. 失败时 finish 并提示用户
    """
    if not photo_id.isdigit():
        await matcher.finish("请输入有效的jm号")
    try:
        return await get_jm_client().get_photo(photo_id)
    except MissingAlbumPhotoException:
        await matcher.finish("未查找到本子")
    except Exception:
        logger.warning(f"获取本子信息失败: photo_id={photo_id}", exc_info=True)
        await matcher.finish("查询时发生错误")


Photo = Annotated[JmPhotoDetail, Depends(get_photo)]


async def get_album_with_selection(
    arg: ArgText, matcher: Matcher
) -> tuple[JmAlbumDetail, list[int] | None]:
    """从命令参数获取 Album 和可选的章节选择。

    参数格式：
    - "123456" → 全部章节
    - "123456 1-5" → 第1到第5话
    - "123456 1,3,5" → 第1、3、5话
    """
    parts = arg.split(maxsplit=1)
    if not parts:
        await matcher.finish("请输入有效的jm号")

    album_id = parts[0]
    if not album_id.isdigit():
        await matcher.finish("请输入有效的jm号")

    try:
        album = await get_jm_client().get_album(album_id)
    except MissingAlbumPhotoException:
        await matcher.finish("未查找到本子集")
    except Exception:
        logger.warning(f"获取本子集信息失败: album_id={album_id}", exc_info=True)
        await matcher.finish("查询时发生错误")

    episodes: list[int] | None = None
    if len(parts) > 1:
        try:
            episodes = parse_episode_selection(parts[1], len(album.episode_list))
        except ValueError as e:
            await matcher.finish(str(e))

    return album, episodes


AlbumWithSelection = Annotated[
    tuple[JmAlbumDetail, list[int] | None], Depends(get_album_with_selection)
]
