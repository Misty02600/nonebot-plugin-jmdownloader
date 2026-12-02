"""NoneBot JMComic 插件

JMComic 搜索、下载插件，支持全局屏蔽 jm 号和 tag，仅支持 OnebotV11 协议。
"""

from nonebot import require
from nonebot.plugin import PluginMetadata

from .config import PluginConfig

__plugin_meta__ = PluginMetadata(
    name="JMComic插件",
    description="JMComic搜索、下载插件，支持全局屏蔽jm号和tag，仅支持OnebotV11协议。",
    usage="jm下载 [jm号]：下载指定jm号的本子\n"
    "jm查询 [jm号]：查询指定jm号的本子\n"
    "jm搜索 [关键词]：搜索包含关键词的本子\n"
    "jm设置文件夹 [文件夹名]：设置本群的本子储存文件夹\n",
    type="application",
    homepage="https://github.com/Misty02600/nonebot-plugin-jmdownloader",
    config=PluginConfig,
    supported_adapters={"~onebot.v11"},
    extra={"author": "Misty02600 <xiao02600@gmail.com>"},
)

require("nonebot_plugin_localstore")
require("nonebot_plugin_apscheduler")

from . import bot as bot
