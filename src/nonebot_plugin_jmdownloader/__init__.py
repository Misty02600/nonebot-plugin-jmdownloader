"""NoneBot JMComic 插件

JMComic 搜索、下载插件，使用 Alconna 与通用消息支持多个平台。
"""

from nonebot import require
from nonebot.plugin import PluginMetadata, inherit_supported_adapters

require("nonebot_plugin_alconna")
require("nonebot_plugin_uninfo")
require("nonebot_plugin_waiter")
require("nonebot_plugin_localstore")
require("nonebot_plugin_apscheduler")

from .config import PluginConfig

__plugin_meta__ = PluginMetadata(
    name="JMComic插件",
    description="跨平台 JMComic 搜索、下载插件，支持全局屏蔽 jm 号和 tag。",
    usage=(
        "下载与查询（文件发送需要支持文件上传的适配器）：\n"
        "  jm下载 <jm号>：下载指定 jm 号的本子\n"
        "  jm下载集 <jm号> [章节范围]：下载本子集（如 1-5 或 1,3,5）\n"
        "  jm查询 <jm号>：查询指定 jm 号的本子信息\n"
        "搜索：\n"
        "  jm搜索 <关键词>：搜索包含关键词的本子\n"
        "  jm下一页：查看下一页搜索结果\n"
        "群聊与黑名单管理（群管理/超管）：\n"
        "  jm拉黑 <@用户|用户ID>：拉黑指定用户\n"
        "  jm解除拉黑 <@用户|用户ID>：解除用户拉黑\n"
        "  jm黑名单：查看当前群黑名单\n"
        "  jm设置文件夹 <文件夹名>：设置本群储存文件夹（仅 OneBot V11 群文件）\n"
        "  关闭jm：关闭当前群的 jm 功能（需二次确认）\n"
        "全局控制（仅超管）：\n"
        "  开启jm：启用当前群的 jm 功能\n"
        "  jm启用群 <群标识...>：批量启用指定群\n"
        "  jm禁用群 <群标识...>：批量禁用指定群\n"
        "  jm禁用id <jm号...>：添加全局禁止下载/查询的 jm 号\n"
        "  jm禁用tag <tag...>：添加全局禁止下载/查询的标签"
    ),
    type="application",
    homepage="https://github.com/Misty02600/nonebot-plugin-jmdownloader",
    config=PluginConfig,
    supported_adapters=inherit_supported_adapters(
        "nonebot_plugin_alconna", "nonebot_plugin_uninfo"
    ),
    extra={"author": "Misty02600 <xiao02600@gmail.com>"},
)

# 注册生命周期钩子（延迟到启动阶段执行迁移与服务初始化，无导入期磁盘/网络副作用）
from .bot import dependencies as _dependencies  # noqa: F401

# 导入命令模块以注册所有命令处理器
from .bot.handlers import (  # noqa: F401
    ban_id_tag,
    blacklist,
    download,
    group_control,
    query,
    scheduled,
    search,
)
