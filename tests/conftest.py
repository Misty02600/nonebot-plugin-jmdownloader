"""初始化 OneBot V11 与 NoneBug，并隔离插件文件。"""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from nonebug import NONEBOT_INIT_KWARGS

from .fake import WarmupProbe

os.environ["ENVIRONMENT"] = "test"


def pytest_configure(config: pytest.Config) -> None:
    """在 NoneBot 初始化前用临时目录覆盖 localstore 的三类目录。"""
    home = TemporaryDirectory(prefix="jmdownloader-tests-")
    config.add_cleanup(home.cleanup)
    root = Path(home.name)
    config.stash[NONEBOT_INIT_KWARGS] = {
        "localstore_use_cwd": False,
        "localstore_cache_dir": root / "cache",
        "localstore_config_dir": root / "config",
        "localstore_data_dir": root / "data",
        "localstore_plugin_cache_dir": {},
        "localstore_plugin_config_dir": {},
        "localstore_plugin_data_dir": {},
        "command_start": {"", "/"},
        "superusers": {"10001"},
        "nickname": {"猫猫"},
        "jmcomic_username": None,
        "jmcomic_password": None,
        "jmcomic_output_format": "pdf",
        "jmcomic_pdf_password": None,
        "jmcomic_modify_real_md5": False,
        "jmcomic_group_list_mode": "blacklist",
        "jmcomic_allow_groups": None,
    }


@pytest.fixture(scope="session")
async def after_nonebot_init(_nonebot_init):
    import nonebot
    from jmcomic import JmOption
    from nonebot.adapters.onebot.v11 import Adapter

    probe = WarmupProbe()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(JmOption, "build_jm_client", probe.build_client)
        nonebot.get_driver().register_adapter(Adapter)
        assert nonebot.load_plugin("nonebot_plugin_jmdownloader") is not None
        yield probe


@pytest.fixture(scope="session", autouse=True)
def startup_probe(nonebug_init, after_nonebot_init):
    probe = after_nonebot_init
    probe.driver_started_before_warmup_finished = not probe.finished.is_set()
    probe.release.set()
    return probe


@pytest.fixture
def runtime_state(tmp_path, monkeypatch, startup_probe):
    """为命令和调度测试提供独立的真实存储、会话和输出路径。"""
    from nonebot_plugin_jmdownloader.bot import runtime

    data_dir = tmp_path / "data"
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    monkeypatch.setattr(runtime, "get_plugin_data_dir", lambda: data_dir)
    monkeypatch.setattr(runtime, "get_plugin_cache_dir", lambda: cache_dir)
    for field, value in {
        "jmcomic_allow_album_download": True,
        "jmcomic_allow_private": True,
        "jmcomic_max_page_count": 4,
        "jmcomic_punish_on_violation": True,
        "jmcomic_results_per_page": 2,
        "jmcomic_user_limits": 3,
    }.items():
        monkeypatch.setattr(runtime.plugin_config, field, value)

    getters = (
        runtime.get_download_service,
        runtime.get_output_cache,
        runtime.get_jm_client,
        runtime.get_storage,
        runtime.get_sessions,
    )
    for getter in getters:
        getter.cache_clear()
    yield data_dir
    for getter in getters:
        getter.cache_clear()
