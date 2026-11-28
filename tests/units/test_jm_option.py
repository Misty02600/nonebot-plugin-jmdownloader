"""JMComic option 构造测试。"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any, cast

import pytest
from jmcomic.jm_config import JmModuleConfig
from jmcomic.jm_plugin import ZipPlugin

from nonebot_plugin_jmdownloader.core.enums import OutputFormat

jm_option = cast(Any, sys.modules["nonebot_plugin_jmdownloader.infra.jm_option"])
JMOptionContext = jm_option.JMOptionContext


def _plugin_entry(option, mode: str) -> dict[str, Any]:
    hook = "after_photo" if mode == "photo" else "after_album"
    return option.plugins.get(hook)[0]


def _plugin_kwargs(option, mode: str) -> dict[str, Any]:
    return _plugin_entry(option, mode)["kwargs"]


class TestOutputFormatValidation:
    def test_create_jm_option_rejects_unsupported_output_format(self):
        config = JMOptionContext(
            cache_dir="cache",
            output_format=cast(Any, "rar"),
        )

        with pytest.raises(ValueError, match="不支持的输出格式"):
            jm_option.create_jm_option(config)

    def test_create_jm_option_preserves_album_filename_rule_as_string(self):
        config = JMOptionContext(cache_dir="cache")

        option = jm_option.create_jm_option(config, mode="album")

        plugin = option.plugins.after_album[0]
        assert plugin.kwargs.filename_rule == "{Aoutput_name}"
        assert isinstance(plugin.kwargs.filename_rule, str)

    @pytest.mark.parametrize("mode", ["photo", "album"])
    def test_zip_option_preserves_source_images_suppresses_log_and_omits_level(
        self, mode: str
    ):
        config = JMOptionContext(
            cache_dir="cache",
            output_format=OutputFormat.ZIP,
        )

        option = jm_option.create_jm_option(config, mode=cast(Any, mode))

        entry = _plugin_entry(option, mode)
        assert entry["log"] is False
        assert entry["kwargs"]["delete_original_file"] is False
        assert "level" not in entry["kwargs"]
        other_hook = "after_album" if mode == "photo" else "after_photo"
        assert option.plugins.get(other_hook) is None


class TestSecurityAndNoImportLogin:
    def test_create_jm_option_omits_after_init_login_plugin(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        from jmcomic.jm_plugin import JmLoginPlugin

        def fail_login(*_args, **_kwargs):
            raise AssertionError("create_jm_option 不应同步执行登录插件")

        monkeypatch.setattr(JmLoginPlugin, "invoke", fail_login)
        config = JMOptionContext(
            cache_dir="cache",
            username="alice",
            password="TOP_SECRET_PW\n---\n\x00${UNSET_ENV}",
            proxies="http://127.0.0.1:7890",
        )

        option = jm_option.create_jm_option(config, mode="photo")

        assert option.plugins.get("after_init") is None
        request = jm_option.copy_option_with_password(
            option, "photo", OutputFormat.PDF, "pdf-pw"
        )
        assert request.plugins.get("after_init") is None
        assert "TOP_SECRET_PW" not in repr(request.plugins.src_dict)

    def test_create_jm_option_does_not_expand_env_vars_in_paths_or_kwargs(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setenv("JM_TEST_SECRET", "EXFILTRATED_VALUE")
        literal_dir = str(tmp_path / "${JM_TEST_SECRET}")
        config = JMOptionContext(
            cache_dir=literal_dir,
            output_format=OutputFormat.PDF,
        )

        option = jm_option.create_jm_option(config, mode="photo")

        assert "${JM_TEST_SECRET}" in option.dir_rule.base_dir
        assert "EXFILTRATED_VALUE" not in option.dir_rule.base_dir
        fixed = option.fix_kwargs(_plugin_kwargs(option, "photo"))
        assert fixed["pdf_dir"] == literal_dir
        assert "EXFILTRATED_VALUE" not in fixed["pdf_dir"]

    def test_zip_plugin_does_not_log_plaintext_password_when_jmcomic_log_enabled(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(JmModuleConfig, "FLAG_ENABLE_JM_LOG", True)
        config = JMOptionContext(
            cache_dir=str(tmp_path),
            output_format=OutputFormat.ZIP,
            log=True,
        )
        base = jm_option.create_jm_option(config, mode="photo")
        request = jm_option.copy_option_with_password(
            base, "photo", OutputFormat.ZIP, "MY_SUPER_SECRET_ZIP_PW"
        )

        records: list[str] = []

        class CaptureHandler(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                records.append(record.getMessage())

        jm_logger = logging.getLogger("jmcomic")
        handler = CaptureHandler()
        jm_logger.addHandler(handler)
        try:
            pinfo = _plugin_entry(request, "photo")
            plugin = ZipPlugin.build(request)
            if not pinfo.get("log", True):
                plugin.log_enable = False
            password, _ = plugin.decide_password(
                pinfo["kwargs"]["encrypt"], str(tmp_path / "out.zip")
            )
        finally:
            jm_logger.removeHandler(handler)

        assert password == "MY_SUPER_SECRET_ZIP_PW"
        assert all("MY_SUPER_SECRET_ZIP_PW" not in msg for msg in records)


class TestRequestOption:
    @pytest.mark.parametrize("mode", ["photo", "album"])
    @pytest.mark.parametrize("output_format", list(OutputFormat))
    def test_request_option_receives_password_without_mutating_base(
        self, mode: str, output_format: OutputFormat
    ):
        config = JMOptionContext(cache_dir="cache", output_format=output_format)
        base = jm_option.create_jm_option(config, mode=mode)

        request = jm_option.copy_option_with_password(
            base, mode, output_format, "resolved-123"
        )

        assert _plugin_kwargs(request, mode)["encrypt"] == {"password": "resolved-123"}
        assert "encrypt" not in _plugin_kwargs(base, mode)

    def test_request_option_removes_encrypt_when_password_is_disabled(self):
        config = JMOptionContext(cache_dir="cache", output_format=OutputFormat.ZIP)
        base = jm_option.create_jm_option(config)
        _plugin_kwargs(base, "photo")["encrypt"] = {"password": "base"}

        request = jm_option.copy_option_with_password(
            base, "photo", OutputFormat.ZIP, None
        )

        assert "encrypt" not in _plugin_kwargs(request, "photo")
        assert _plugin_kwargs(base, "photo")["encrypt"] == {"password": "base"}
