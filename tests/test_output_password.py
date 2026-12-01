"""输出密码基础设施测试。"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pikepdf
import pytest
import pyzipper


@pytest.mark.parametrize(
    ("template", "content_id", "expected"),
    [
        (None, 123, None),
        ("", 123, None),
        ("{id}", 123, "123"),
        ("jm-{id}", "456", "jm-456"),
        ("{id}-{id}", 7, "7-7"),
        ("fixed-{other}", 123, "fixed-{other}"),
        (" leading and trailing ", 123, " leading and trailing "),
    ],
)
def test_resolve_output_password(template, content_id, expected):
    from nonebot_plugin_jmdownloader.infra import output_password

    assert output_password.resolve_output_password(template, content_id) == expected


def _write_pdf(path: Path, password: str | None) -> None:
    with pikepdf.new() as pdf:
        pdf.add_blank_page()
        if password is None:
            pdf.save(path)
        else:
            pdf.save(
                path,
                encryption=pikepdf.Encryption(user=password, owner=password),
            )


def _write_zip(path: Path, password: str | None) -> None:
    if password is None:
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("content.txt", b"content")
        return

    with pyzipper.AESZipFile(path, "w", pyzipper.ZIP_DEFLATED) as archive:
        archive.setencryption(pyzipper.WZ_AES, nbits=128)
        archive.setpassword(password.encode())
        archive.writestr("content.txt", b"content")


@pytest.mark.parametrize("password", [None, "123", "含空格 password"])
def test_validate_pdf_matches_expected_password(tmp_path: Path, password: str | None):
    from nonebot_plugin_jmdownloader.core.enums import OutputFormat
    from nonebot_plugin_jmdownloader.infra import output_password

    output = tmp_path / "test.pdf"
    _write_pdf(output, password)

    assert output_password.validate_output_file(output, OutputFormat.PDF, password)
    if password is None:
        assert not output_password.validate_output_file(
            output, OutputFormat.PDF, "unexpected"
        )
    else:
        assert not output_password.validate_output_file(output, OutputFormat.PDF, None)
        assert not output_password.validate_output_file(
            output, OutputFormat.PDF, "wrong"
        )


@pytest.mark.parametrize("password", [None, "123", "含空格 password"])
def test_validate_zip_matches_expected_password(tmp_path: Path, password: str | None):
    from nonebot_plugin_jmdownloader.core.enums import OutputFormat
    from nonebot_plugin_jmdownloader.infra import output_password

    output = tmp_path / "test.zip"
    _write_zip(output, password)

    assert output_password.validate_output_file(output, OutputFormat.ZIP, password)
    if password is None:
        assert not output_password.validate_output_file(
            output, OutputFormat.ZIP, "unexpected"
        )
    else:
        assert not output_password.validate_output_file(output, OutputFormat.ZIP, None)
        assert not output_password.validate_output_file(
            output, OutputFormat.ZIP, "wrong"
        )


@pytest.mark.parametrize(
    ("output_format", "suffix"),
    [("pdf", ".pdf"), ("zip", ".zip")],
)
def test_validate_output_rejects_corrupt_file(
    tmp_path: Path, output_format: str, suffix: str
):
    from nonebot_plugin_jmdownloader.core.enums import OutputFormat
    from nonebot_plugin_jmdownloader.infra import output_password

    output = tmp_path / f"corrupt{suffix}"
    output.write_bytes(b"not a valid output")

    assert not output_password.validate_output_file(
        output, OutputFormat(output_format), None
    )


def test_validate_zip_rejects_empty_archive(tmp_path: Path):
    from nonebot_plugin_jmdownloader.core.enums import OutputFormat
    from nonebot_plugin_jmdownloader.infra import output_password

    output = tmp_path / "empty.zip"
    with zipfile.ZipFile(output, "w"):
        pass

    assert not output_password.validate_output_file(output, OutputFormat.ZIP, None)
