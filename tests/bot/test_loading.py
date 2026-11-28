import os
import subprocess
import sys
from pathlib import Path


def test_plugin_loads_without_onebot(tmp_path):
    """禁止导入 OneBot，验证 Telegram 宿主仍能完整注册插件且无导入期磁盘副作用。"""
    source = Path(__file__).resolve().parents[2] / "src"
    data_dir = tmp_path / "data"
    cache_dir = tmp_path / "cache"
    config_dir = tmp_path / "config"
    script = f"""
import importlib.abc
import sys
from pathlib import Path

class BlockOneBot(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.startswith("nonebot.adapters.onebot"):
            raise ModuleNotFoundError(fullname, name=fullname)

sys.meta_path.insert(0, BlockOneBot())
import nonebot
from nonebot.adapters.telegram import Adapter

nonebot.init(
    driver="~fastapi+~httpx",
    localstore_data_dir=Path({str(data_dir)!r}),
    localstore_cache_dir=Path({str(cache_dir)!r}),
    localstore_config_dir=Path({str(config_dir)!r}),
)
nonebot.get_driver().register_adapter(Adapter)
plugin = nonebot.load_plugin("nonebot_plugin_jmdownloader")
from nonebot_plugin_alconna.matcher import AlconnaMatcher

assert plugin is not None
assert "nonebot.adapters.telegram" in plugin.metadata.supported_adapters
assert "nonebot.adapters.onebot.v11" not in sys.modules
assert len(plugin.matcher) == 15
assert all(issubclass(m, AlconnaMatcher) for m in plugin.matcher)
assert not Path({str(data_dir)!r}).exists()
assert not Path({str(cache_dir)!r}).exists()
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(source)},
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
