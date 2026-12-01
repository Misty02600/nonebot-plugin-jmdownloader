from pathlib import Path
from tempfile import TemporaryDirectory

import nonebot
import pytest
from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter
from nonebug import NONEBOT_INIT_KWARGS, NONEBOT_START_LIFESPAN


def pytest_configure(config: pytest.Config) -> None:
    """在 NoneBug 初始化 NoneBot 之前设置测试环境与存储目录。"""
    env = pytest.MonkeyPatch()
    env.setenv("ENVIRONMENT", "test")
    config.add_cleanup(env.undo)
    storage = TemporaryDirectory()
    config.add_cleanup(storage.cleanup)
    root = Path(storage.name)
    # 只加载插件与命令，避免启动时联网预热或调度后台任务。
    config.stash[NONEBOT_START_LIFESPAN] = False
    config.stash[NONEBOT_INIT_KWARGS] = {
        "localstore_data_dir": root / "data",
        "localstore_cache_dir": root / "cache",
        "localstore_config_dir": root / "config",
    }


@pytest.fixture(scope="session", autouse=True)
async def after_nonebot_init(after_nonebot_init: None):
    nonebot.get_driver().register_adapter(OnebotV11Adapter)
    assert nonebot.load_plugin("nonebot_plugin_jmdownloader") is not None
