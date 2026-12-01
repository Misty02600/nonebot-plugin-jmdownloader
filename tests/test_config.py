"""插件配置单元测试。"""

from __future__ import annotations

import pytest
from pydantic import ValidationError


@pytest.mark.parametrize("page_size", [0, -1])
def test_search_page_size_must_be_positive(page_size: int):
    from nonebot_plugin_jmdownloader.config import PluginConfig

    with pytest.raises(ValidationError, match="jmcomic_results_per_page"):
        PluginConfig(jmcomic_results_per_page=page_size)


class TestOutputPasswordConfig:
    def test_passwords_default_to_none(self):
        from nonebot_plugin_jmdownloader.config import PluginConfig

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
        self, field: str, value: object, expected: str | None
    ):
        from nonebot_plugin_jmdownloader.config import PluginConfig

        config = PluginConfig.model_validate({field: value})

        assert getattr(config, field) == expected
