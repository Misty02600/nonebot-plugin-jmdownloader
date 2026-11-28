"""插件配置单元测试。"""

from __future__ import annotations

import sys
from typing import Any, cast

import pytest
from nonebot import logger
from pydantic import ValidationError

config_module = cast(Any, sys.modules["nonebot_plugin_jmdownloader.config"])
enums_module = cast(Any, sys.modules["nonebot_plugin_jmdownloader.core.enums"])
PluginConfig = config_module.PluginConfig
GroupListMode = enums_module.GroupListMode
OutputFormat = enums_module.OutputFormat


@pytest.fixture
def captured_warnings() -> Any:
    """捕获 nonebot logger 的 WARNING 级别日志。"""
    records: list[str] = []
    sink_id = logger.add(
        lambda msg: records.append(str(msg)),
        level="WARNING",
        format="{message}",
    )
    try:
        yield records
    finally:
        logger.remove(sink_id)


@pytest.mark.parametrize("page_size", [0, -1])
def test_search_page_size_must_be_positive(page_size: int):
    with pytest.raises(ValidationError, match="jmcomic_results_per_page"):
        PluginConfig(jmcomic_results_per_page=page_size)


class TestNumericBoundsConfig:
    @pytest.mark.parametrize("thread_count", [0, -1, 65])
    def test_thread_count_out_of_bounds(self, thread_count: int):
        with pytest.raises(ValidationError, match="jmcomic_thread_count"):
            PluginConfig(jmcomic_thread_count=thread_count)

    @pytest.mark.parametrize("thread_count", [1, 10, 64])
    def test_thread_count_valid_bounds(self, thread_count: int):
        config = PluginConfig(jmcomic_thread_count=thread_count)
        assert config.jmcomic_thread_count == thread_count

    @pytest.mark.parametrize(
        ("field", "default_value"),
        [
            ("jmcomic_user_limits", 5),
            ("jmcomic_max_page_count", 150),
            ("jmcomic_max_file_size_mb", 100),
        ],
    )
    def test_non_negative_fields_defaults_and_bounds(
        self, field: str, default_value: int
    ):
        default_cfg = PluginConfig()
        assert getattr(default_cfg, field) == default_value

        zero_cfg = PluginConfig.model_validate({field: 0})
        assert getattr(zero_cfg, field) == 0

        with pytest.raises(ValidationError, match=field):
            PluginConfig.model_validate({field: -1})


class TestPasswordAndSecretConfig:
    def test_jmcomic_password_hidden_in_repr(self):
        config = PluginConfig(jmcomic_password="super_secret_password")

        assert config.jmcomic_password == "super_secret_password"
        assert "super_secret_password" not in repr(config)

    def test_passwords_default_to_none(self):
        config = PluginConfig()

        assert config.jmcomic_zip_password is None
        assert config.jmcomic_pdf_password is None

    @pytest.mark.parametrize("field", ["jmcomic_zip_password", "jmcomic_pdf_password"])
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (None, None),
            ("", None),
            (123, "123"),
            (" fixed password ", " fixed password "),
            ("prefix-{id}", "prefix-{id}"),
        ],
    )
    def test_password_input_normalization(
        self,
        field: str,
        value: object,
        expected: str | None,
        captured_warnings: list[str],
    ):
        config = PluginConfig.model_validate({field: value})

        assert getattr(config, field) == expected
        assert captured_warnings == []

    @pytest.mark.parametrize(
        "field",
        [
            "jmcomic_username",
            "jmcomic_password",
            "jmcomic_zip_password",
            "jmcomic_pdf_password",
        ],
    )
    @pytest.mark.parametrize(
        ("raw_value", "expected"),
        [
            (True, "True"),
            (False, "False"),
            (1e5, "100000.0"),
        ],
    )
    def test_bool_and_float_password_warns_and_coerces(
        self,
        field: str,
        raw_value: object,
        expected: str,
        captured_warnings: list[str],
    ):
        config = PluginConfig.model_validate({field: raw_value})

        assert getattr(config, field) == expected
        assert len(captured_warnings) == 1
        assert field in captured_warnings[0]
        assert ".env" in captured_warnings[0]

    def test_int_login_password_coerces_without_warning(
        self, captured_warnings: list[str]
    ):
        config = PluginConfig.model_validate(
            {"jmcomic_username": 12345, "jmcomic_password": 67890}
        )

        assert config.jmcomic_username == "12345"
        assert config.jmcomic_password == "67890"
        assert captured_warnings == []


class TestEnumAndGroupModeConfig:
    @pytest.mark.parametrize(
        ("raw_format", "expected"),
        [
            ("PDF", OutputFormat.PDF),
            (" pdf ", OutputFormat.PDF),
            ("ZIP", OutputFormat.ZIP),
            (" Zip ", OutputFormat.ZIP),
        ],
    )
    def test_output_format_case_insensitive(self, raw_format: str, expected: Any):
        config = PluginConfig.model_validate({"jmcomic_output_format": raw_format})
        assert config.jmcomic_output_format is expected

    @pytest.mark.parametrize(
        ("raw_mode", "expected"),
        [
            ("WHITELIST", GroupListMode.WHITELIST),
            (" whitelist ", GroupListMode.WHITELIST),
            ("BLACKLIST", GroupListMode.BLACKLIST),
            (" Blacklist ", GroupListMode.BLACKLIST),
        ],
    )
    def test_group_list_mode_case_insensitive(self, raw_mode: str, expected: Any):
        config = PluginConfig.model_validate({"jmcomic_group_list_mode": raw_mode})
        assert config.jmcomic_group_list_mode is expected

    @pytest.mark.parametrize("blank_value", ["", "   "])
    def test_blank_allow_groups_coerced_to_none(
        self, blank_value: str, captured_warnings: list[str]
    ):
        config = PluginConfig.model_validate({"jmcomic_allow_groups": blank_value})

        assert config.jmcomic_allow_groups is None
        assert config.jmcomic_group_list_mode is GroupListMode.BLACKLIST
        assert captured_warnings == []

    def test_deprecated_allow_groups_maps_and_warns(self, captured_warnings: list[str]):
        config = PluginConfig(jmcomic_allow_groups=True)

        assert config.jmcomic_group_list_mode is GroupListMode.WHITELIST
        assert len(captured_warnings) == 1
        assert "jmcomic_allow_groups" in captured_warnings[0]

    def test_explicit_group_list_mode_takes_precedence_over_deprecated(
        self, captured_warnings: list[str]
    ):
        config = PluginConfig(
            jmcomic_group_list_mode=GroupListMode.WHITELIST,
            jmcomic_allow_groups=False,
        )

        assert config.jmcomic_group_list_mode is GroupListMode.WHITELIST
        assert len(captured_warnings) == 1
        assert "jmcomic_group_list_mode" in captured_warnings[0]


class TestProxiesConfig:
    @pytest.mark.parametrize(
        ("raw_proxy", "expected"),
        [
            ("system", "system"),
            (" http://127.0.0.1:7890 ", "http://127.0.0.1:7890"),
            ("socks5://127.0.0.1:1080", "socks5://127.0.0.1:1080"),
        ],
    )
    def test_valid_proxies(self, raw_proxy: str, expected: str):
        config = PluginConfig(jmcomic_proxies=raw_proxy)
        assert config.jmcomic_proxies == expected

    @pytest.mark.parametrize(
        "invalid_proxy",
        [
            "",
            "   ",
            "system\nevil: 1",
            "system\n",
            "http://127.0.0.1:7890\r",
            "http://127.0.0.1:7890\x00",
            "http://127.0.0.1:7890\t",
            "http://127.0.0.1:7890\x7f",
        ],
    )
    def test_invalid_proxies_rejected(self, invalid_proxy: str):
        with pytest.raises(ValidationError, match="jmcomic_proxies"):
            PluginConfig(jmcomic_proxies=invalid_proxy)
