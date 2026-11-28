"""PDF 处理工具单元测试。"""

from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path
from typing import Any, cast

import pikepdf
import pytest

from nonebot_plugin_jmdownloader.core.enums import OutputFormat

pdf_utils = cast(Any, sys.modules["nonebot_plugin_jmdownloader.infra.pdf_utils"])
output_password = cast(
    Any, sys.modules["nonebot_plugin_jmdownloader.infra.output_password"]
)


def _write_pdf(path: Path, password: str | None = None, pages: int = 1) -> None:
    with pikepdf.new() as pdf:
        for _ in range(pages):
            pdf.add_blank_page()
        if password is None:
            pdf.save(path)
        else:
            pdf.save(
                path,
                encryption=pikepdf.Encryption(user=password, owner=password),
            )


class TestModifyPdfMd5:
    @pytest.mark.parametrize("password", [None, "secret-123"])
    def test_modify_pdf_md5_changes_hash_without_duplicate_eof_or_binary_newlines(
        self, tmp_path: Path, password: str | None
    ):
        src = tmp_path / "origin.pdf"
        dst = tmp_path / "modified.pdf"
        _write_pdf(src, password=password)
        orig_md5 = hashlib.md5(src.read_bytes(), usedforsecurity=False).hexdigest()

        assert pdf_utils.modify_pdf_md5(str(src), str(dst)) is True

        modified_bytes = dst.read_bytes()
        new_md5 = hashlib.md5(modified_bytes, usedforsecurity=False).hexdigest()
        assert new_md5 != orig_md5
        assert output_password.validate_output_file(dst, OutputFormat.PDF, password)
        assert modified_bytes.count(b"%%EOF") == src.read_bytes().count(b"%%EOF")
        match = re.search(rb"% Random: ([0-9a-f]{16})\n%%EOF\n$", modified_bytes)
        assert match is not None

    def test_modify_pdf_md5_handles_crlf_and_no_trailing_eof(self, tmp_path: Path):
        src_crlf = tmp_path / "crlf.pdf"
        dst_crlf = tmp_path / "crlf_out.pdf"
        src_crlf.write_bytes(b"%PDF-1.4\nbody\r\n%%EOF\r\n")

        assert pdf_utils.modify_pdf_md5(str(src_crlf), str(dst_crlf)) is True
        out_crlf = dst_crlf.read_bytes()
        assert out_crlf.count(b"%%EOF") == 1
        assert re.search(rb"% Random: [0-9a-f]{16}\n%%EOF\n$", out_crlf)

        src_no_eof = tmp_path / "no_eof.pdf"
        dst_no_eof = tmp_path / "no_eof_out.pdf"
        src_no_eof.write_bytes(b"%PDF-1.4\nraw-data")

        assert pdf_utils.modify_pdf_md5(str(src_no_eof), str(dst_no_eof)) is True
        out_no_eof = dst_no_eof.read_bytes()
        assert out_no_eof.startswith(b"%PDF-1.4\nraw-data\n% Random: ")
        assert out_no_eof.endswith(b"\n%%EOF\n")

    def test_modify_pdf_md5_rejects_same_source_and_destination(self, tmp_path: Path):
        src = tmp_path / "same.pdf"
        _write_pdf(src)
        original = src.read_bytes()

        assert pdf_utils.modify_pdf_md5(str(src), str(src)) is False
        assert src.read_bytes() == original

    def test_modify_pdf_md5_exclusive_raises_without_deleting_existing_target(
        self, tmp_path: Path
    ):
        src = tmp_path / "origin.pdf"
        dst = tmp_path / "existing.pdf"
        _write_pdf(src)
        dst.write_bytes(b"do-not-delete")

        with pytest.raises(FileExistsError):
            pdf_utils.modify_pdf_md5(str(src), str(dst), exclusive=True)

        assert dst.read_bytes() == b"do-not-delete"

    def test_modify_pdf_md5_unlinks_partial_output_on_write_failure(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        src = tmp_path / "origin.pdf"
        dst = tmp_path / "partial.pdf"
        _write_pdf(src)

        def fail_copy(*_args, **_kwargs):
            raise OSError("disk full")

        monkeypatch.setattr(pdf_utils, "_copy_exact_bytes", fail_copy)

        assert pdf_utils.modify_pdf_md5(str(src), str(dst), exclusive=True) is False
        assert not dst.exists()


class TestPrepareUniqueMd5Pdf:
    @pytest.mark.asyncio
    async def test_prepare_pdf_with_unique_md5_retries_on_name_collision(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        src = tmp_path / "123.pdf"
        _write_pdf(src)
        existing = tmp_path / "123_md5_aaaaaaaa.pdf"
        existing.write_bytes(b"occupied")
        original_token_hex = pdf_utils.secrets.token_hex
        suffixes = iter(["aaaaaaaa", "bbbbbbbb"])
        monkeypatch.setattr(
            pdf_utils.secrets,
            "token_hex",
            lambda n: next(suffixes) if n == 4 else original_token_hex(n),
        )

        created = await pdf_utils.prepare_pdf_with_unique_md5(
            str(src), str(tmp_path), "123"
        )

        assert created == str(tmp_path / "123_md5_bbbbbbbb.pdf")
        assert existing.read_bytes() == b"occupied"
        assert output_password.validate_output_file(created, OutputFormat.PDF, None)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("bad_id", ["../escape", "sub/123", "sub\\123", ""])
    async def test_prepare_pdf_with_unique_md5_rejects_traversal_id(
        self, tmp_path: Path, bad_id: str
    ):
        src = tmp_path / "123.pdf"
        _write_pdf(src)

        with pytest.raises(ValueError, match="非法"):
            await pdf_utils.prepare_pdf_with_unique_md5(str(src), str(tmp_path), bad_id)

    @pytest.mark.parametrize(
        ("filename", "expected"),
        [
            ("123_md5_a1b2c3d4.pdf", True),
            ("album_123_sel_deadbeef_md5_01234567.pdf", True),
            ("123.pdf", False),
            ("album_123.pdf", False),
            ("album_123_ep_1-3.pdf", False),
            ("album_123_sel_deadbeef.pdf", False),
            ("123_md5_a1b2c3d4.zip", False),
        ],
    )
    def test_is_ephemeral_md5_pdf_path(self, filename: str, expected: bool):
        assert pdf_utils.is_ephemeral_md5_pdf_path(filename) is expected
