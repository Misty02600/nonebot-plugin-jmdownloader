"""装配命令、启动钩子与定时任务共用的进程级资源。"""

from functools import cache

from nonebot import get_plugin_config
from nonebot_plugin_localstore import get_plugin_cache_dir, get_plugin_data_dir

from ..config import PluginConfig
from ..infra.jm_client import JmClient
from ..infra.jm_option import JMOptionContext
from ..infra.output_cache import OutputCache
from ..infra.storage import JmStorage
from ..services.download import DownloadService
from ..services.search import SessionCache

plugin_config = get_plugin_config(PluginConfig)


@cache
def get_jm_client() -> JmClient:
    """按插件配置装配供预热、查询与下载共用的 SDK 客户端。"""
    return JmClient(
        JMOptionContext(
            cache_dir=get_plugin_cache_dir(),
            output_format=plugin_config.jmcomic_output_format,
            log=plugin_config.jmcomic_log,
            proxies=plugin_config.jmcomic_proxies,
            thread_count=plugin_config.jmcomic_thread_count,
            username=plugin_config.jmcomic_username,
            password=plugin_config.jmcomic_password,
        )
    )


@cache
def get_output_cache() -> OutputCache:
    """共用准备、上传与清理所使用的缓存锁。"""
    return OutputCache(get_jm_client().output_dir, plugin_config.jmcomic_output_format)


@cache
def get_download_service() -> DownloadService:
    """把共享客户端、缓存及下载配置传给服务。"""
    return DownloadService(
        get_jm_client(),
        get_output_cache(),
        plugin_config.jmcomic_output_format,
        pdf_password_template=plugin_config.jmcomic_pdf_password,
        zip_password_template=plugin_config.jmcomic_zip_password,
        modify_md5=plugin_config.jmcomic_modify_real_md5,
    )


@cache
def get_storage() -> JmStorage:
    """加载并复用本插件的群配置、限制与额度存储。"""
    return JmStorage(
        get_plugin_data_dir(),
        plugin_config.jmcomic_user_limits,
        plugin_config.jmcomic_group_list_mode,
    )


@cache
def get_sessions() -> SessionCache:
    """共用按用户区分的搜索分页会话。"""
    return SessionCache(default_page_size=plugin_config.jmcomic_results_per_page)
