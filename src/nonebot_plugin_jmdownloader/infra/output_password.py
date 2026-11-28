"""输出文件密码解析与实际文件验证。"""

from __future__ import annotations

from pathlib import Path

import pikepdf
import pyzipper

from ..core.enums import OutputFormat

MAX_ZIP_VALIDATION_BYTES = 512 * 1024 * 1024
_ZIP_READ_CHUNK_SIZE = 64 * 1024


def resolve_output_password(template: str | None, content_id: str | int) -> str | None:
    if template is None or template == "":
        return None
    return template.replace("{id}", str(content_id))


def validate_output_file(
    output_path: str | Path,
    output_format: OutputFormat,
    password: str | None,
) -> bool:
    match output_format:
        case OutputFormat.PDF:
            return _validate_pdf(Path(output_path), password)
        case OutputFormat.ZIP:
            return _validate_zip(Path(output_path), password)
        case _:
            return False


def _validate_pdf(output_path: Path, password: str | None) -> bool:
    try:
        with pikepdf.open(output_path, password="") as pdf:
            if not pdf.is_encrypted:
                return password is None
            if password is None:
                return False
    except pikepdf.PasswordError:
        if password is None:
            return False
    except Exception:
        return False

    try:
        with pikepdf.open(output_path, password=password) as pdf:
            return pdf.is_encrypted
    except Exception:
        return False


def _validate_zip(output_path: Path, password: str | None) -> bool:
    expected_encrypted = password is not None
    try:
        with pyzipper.AESZipFile(output_path, "r") as archive:
            entries = [item for item in archive.infolist() if not item.is_dir()]
            if not entries:
                return False
            if password is not None:
                archive.setpassword(password.encode("utf-8"))

            total_read = 0
            for info in entries:
                is_encrypted = bool(info.flag_bits & 0x1)
                if is_encrypted is not expected_encrypted:
                    return False
                if info.file_size > MAX_ZIP_VALIDATION_BYTES - total_read:
                    return False
                with archive.open(info, "r") as entry:
                    while chunk := entry.read(_ZIP_READ_CHUNK_SIZE):
                        total_read += len(chunk)
                        if total_read > MAX_ZIP_VALIDATION_BYTES:
                            return False
    except Exception:
        return False
    return True
