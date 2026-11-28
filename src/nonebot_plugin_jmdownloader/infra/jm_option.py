"""JMComic option 构造与请求级插件配置。"""

from __future__ import annotations

import os
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Literal

from jmcomic import DirRule, JmModuleConfig, JmOption

from ..core.enums import OutputFormat

DownloadMode = Literal["photo", "album"]


@dataclass
class JMOptionContext:
    """用于构造 jmcomic option 的配置。"""

    cache_dir: str
    output_format: OutputFormat = OutputFormat.PDF
    zip_password: str | None = None
    pdf_password: str | None = None
    log: bool = False
    proxies: str = "system"
    thread_count: int = 10
    username: str | None = None
    password: str | None = None
    modify_md5: bool = False


class _LiteralDirRule(DirRule):
    """不对 base_dir 执行 ${ENV} 环境变量替换的路径规则。"""

    def __init__(
        self,
        rule: str,
        base_dir: str | None = None,
        normalize_zh: str | None = None,
    ):
        self.base_dir = os.path.abspath(
            base_dir if base_dir is not None else os.getcwd()
        )
        self.rule_dsl = rule
        self.normalize_zh = normalize_zh
        self.parser_list = self.get_rule_parser_list(rule)


class _LiteralJmOption(JmOption):
    """禁用字符串字段 ${ENV} DSL 展开的 JmOption 子类。"""

    def __init__(
        self,
        dir_rule: dict[str, Any],
        download: dict[str, Any],
        client: dict[str, Any],
        plugins: dict[str, Any],
        filepath: str | None = None,
        call_after_init_plugin: bool = False,
    ):
        safe_dir_rule = {**dir_rule, "base_dir": "."}
        super().__init__(
            dir_rule=safe_dir_rule,
            download=download,
            client=client,
            plugins=plugins,
            filepath=filepath,
            call_after_init_plugin=False,
        )
        self.dir_rule = _LiteralDirRule(**dir_rule)
        if call_after_init_plugin:
            self.call_all_plugin("after_init", safe=True)

    def fix_kwargs(self, kwargs: dict[str, Any] | None) -> dict[str, Any]:
        """校验插件 kwargs 键类型，但不执行 ${ENV} 环境变量替换。"""
        if kwargs is None:
            return {}
        if not isinstance(kwargs, dict):
            raise TypeError(f"插件的 kwargs 参数必须为 dict，实际为 {type(kwargs)}")

        normalized: dict[str, Any] = {}
        for key, value in kwargs.items():
            if isinstance(key, str):
                normalized[key] = value
            elif isinstance(key, (int, float)):
                normalized[str(key)] = value
            else:
                raise TypeError(
                    f"插件 kwargs 字段 {key!r} 类型有误，预期为 str，实际为 {type(key)}"
                )
        return normalized


def _build_plugin_entry(
    config: JMOptionContext, mode: DownloadMode
) -> tuple[str, list[dict[str, Any]]]:
    """根据输出格式和模式构建结构化插件配置。

    mode="photo": after_photo 触发，用于单章节下载
    mode="album": after_album 触发，用于本子集下载
    """
    hook = "after_photo" if mode == "photo" else "after_album"
    filename_rule = "Pid" if mode == "photo" else "{Aoutput_name}"

    match config.output_format:
        case OutputFormat.PDF:
            entry: dict[str, Any] = {
                "plugin": "img2pdf",
                "kwargs": {
                    "pdf_dir": config.cache_dir,
                    "filename_rule": filename_rule,
                },
            }
        case OutputFormat.ZIP:
            entry = {
                "plugin": "zip",
                "log": False,
                "kwargs": {
                    "zip_dir": config.cache_dir,
                    "filename_rule": filename_rule,
                    "suffix": "zip",
                    "delete_original_file": False,
                },
            }
        case _:
            raise ValueError(f"不支持的输出格式: {config.output_format!r}")

    return hook, [entry]


def create_jm_option(config: JMOptionContext, mode: DownloadMode = "photo") -> JmOption:
    """根据配置构造一个新的 JmOption 实例。

    mode="photo": 单章节下载（after_photo 插件）
    mode="album": 本子集下载（after_album 插件）
    """
    hook, plugin_entries = _build_plugin_entry(config, mode)

    option_dict: dict[str, Any] = {
        "version": JmModuleConfig.JM_OPTION_VER,
        "log": config.log,
        "client": {
            "impl": "api",
            "retry_times": 1,
            "postman": {
                "meta_data": {
                    "proxies": config.proxies,
                },
            },
        },
        "download": {
            "image": {
                "suffix": ".jpg",
            },
            "threading": {
                "image": config.thread_count,
            },
        },
        "dir_rule": {
            "base_dir": config.cache_dir,
            "rule": "Bd_Pid",
        },
        "plugins": {
            hook: plugin_entries,
        },
    }

    return _LiteralJmOption.construct(option_dict)


def copy_option_with_password(
    base_option: JmOption,
    mode: DownloadMode,
    output_format: OutputFormat,
    password: str | None,
) -> JmOption:
    """复制基础 option，并只修改本次请求的输出密码。"""
    option = base_option.copy_option()
    option.plugins = type(option.plugins)(deepcopy(base_option.plugins.src_dict))
    hook = "after_photo" if mode == "photo" else "after_album"
    plugin_key = "img2pdf" if output_format == OutputFormat.PDF else "zip"

    for plugin_info in option.plugins.get(hook, []):
        if plugin_info.get("plugin") != plugin_key:
            continue
        kwargs = plugin_info.setdefault("kwargs", {})
        if password is None:
            kwargs.pop("encrypt", None)
        else:
            kwargs["encrypt"] = {"password": password}
        return option

    raise ValueError(f"未找到输出插件: hook={hook}, plugin={plugin_key}")
