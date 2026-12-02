"""可控的 SDK 边界与 OneBot V11 事件构造。"""

import threading
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import pikepdf
import pyzipper
from jmcomic import JmAlbumDetail, JmPhotoDetail
from nonebot.adapters.onebot.v11 import (
    GroupMessageEvent,
    Message,
    PrivateMessageEvent,
)

BOT_ID = 90001
USER_ID = 20001
SUPERUSER_ID = 10001
GROUP_ID = 30001


@dataclass
class WarmupProbe:
    release: threading.Event = field(default_factory=threading.Event)
    finished: threading.Event = field(default_factory=threading.Event)
    driver_started_before_warmup_finished: bool = False

    def build_client(self):
        """模拟只在测试放行后才完成的 SDK 客户端创建。"""
        try:
            if not self.release.wait(timeout=5):
                raise TimeoutError("NoneBot did not start while the SDK was blocked")
            return object()
        finally:
            self.finished.set()


@dataclass(frozen=True)
class MessageContaining:
    text: str

    def __eq__(self, other: object) -> bool:
        return self.text in str(other)


def message_event(
    message: str | Message,
    *,
    group: bool = True,
    user_id: int = USER_ID,
    role: str = "member",
    message_id: int = 1,
) -> GroupMessageEvent | PrivateMessageEvent:
    """构造走真实命令和权限解析的 OneBot V11 消息事件。"""
    message = Message(message)
    payload = {
        "time": 1,
        "self_id": BOT_ID,
        "post_type": "message",
        "message_id": message_id,
        "user_id": user_id,
        "message": message,
        "original_message": message.copy(),
        "raw_message": str(message),
        "font": 0,
        "sender": {"user_id": user_id, "nickname": "reader"},
    }
    if group:
        payload["sender"]["role"] = role
        return GroupMessageEvent.model_validate(
            {
                **payload,
                "message_type": "group",
                "sub_type": "normal",
                "group_id": GROUP_ID,
            }
        )
    return PrivateMessageEvent.model_validate(
        {**payload, "message_type": "private", "sub_type": "friend"}
    )


def photo_detail(
    content_id: str, *, pages: int = 2, tags: str = "general"
) -> JmPhotoDetail:
    """构造用于详情、页数限制和输出命名的 SDK 对象。"""
    return JmPhotoDetail(
        photo_id=content_id,
        name=f"Sample {content_id}",
        series_id=0,
        sort=2,
        tags=tags,
        author="Test author",
        page_arr=[f"{index}.jpg" for index in range(pages)],
    )


def album_detail(content_id: str) -> JmAlbumDetail:
    """构造有三个不同章节的 SDK 本子集。"""
    return JmAlbumDetail(
        album_id=content_id,
        scramble_id="0",
        name="Sample album",
        episode_list=[
            ("41", "1", "First"),
            ("42", "2", "Second"),
            ("43", "3", "Third"),
        ],
        page_count=6,
        pub_date="",
        update_date="",
        likes="0",
        views="0",
        comment_count=0,
        works=[],
        actors=[],
        authors=["Test author"],
        tags=["general"],
    )


def write_pdf(path: Path, password: str | None = None) -> None:
    """生成能被实际打开的一页 PDF。"""
    with pikepdf.new() as pdf:
        pdf.add_blank_page()
        if password is None:
            pdf.save(path)
        else:
            pdf.save(path, encryption=pikepdf.Encryption(user=password, owner=password))


def write_zip(path: Path, password: str | None = None) -> None:
    """生成可往返验证的普通或 AES ZIP。"""
    if password is None:
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("content.txt", b"content")
    else:
        with pyzipper.AESZipFile(path, "w", pyzipper.ZIP_DEFLATED) as archive:
            archive.setencryption(pyzipper.WZ_AES, nbits=128)
            archive.setpassword(password.encode())
            archive.writestr("content.txt", b"content")
