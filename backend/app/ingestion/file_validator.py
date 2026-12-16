"""Upload file security, magic-byte inspection, archive zip-bomb guards, and hashing."""

from __future__ import annotations

import csv
import hashlib
import io
import os
import posixpath
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path

import xlrd

from app.ingestion.exceptions import FileValidationError

ALLOWED_EXTENSIONS: frozenset[str] = frozenset({".xlsx", ".xls", ".csv"})
DEFAULT_MAX_FILE_BYTES: int = 25 * 1024 * 1024  # 25 MiB per file
MAX_XLSX_UNCOMPRESSED_BYTES: int = 150 * 1024 * 1024  # 150 MiB zip-bomb ceiling
MAX_XLSX_COMPRESSION_RATIO: int = 100
MAX_XLSX_ENTRY_COUNT: int = 500
OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
ZIP_MAGIC = b"PK\x03\x04"

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True)
class ValidatedUploadFile:
    """Immutable metadata for a verified uploaded file ready for storage and parsing."""

    original_filename: str
    safe_filename: str
    extension: str
    size_bytes: int
    sha256: str
    content: bytes
    detected_delimiter: str | None = None
    detected_encoding: str | None = None


def sanitize_filename(filename: str) -> str:
    """Return a traversal-free, ASCII-safe filename preserving the extension."""
    raw_name = os.path.basename((filename or "").replace("\\", "/")).strip()
    if not raw_name or raw_name in (".", ".."):
        raise FileValidationError("Uploaded filename is empty or invalid.")

    stem, ext = os.path.splitext(raw_name)
    safe_stem = _SAFE_FILENAME_RE.sub("_", stem).strip("._") or "upload"
    safe_ext = ext.lower()
    if len(safe_stem) + len(safe_ext) > 180:
        safe_stem = safe_stem[: 180 - len(safe_ext)]
    return f"{safe_stem}{safe_ext}"


def compute_sha256(content: bytes) -> str:
    """Compute lowercase hexadecimal SHA-256 digest of exact file bytes."""
    return hashlib.sha256(content).hexdigest()


def _validate_xlsx_archive(content: bytes, filename: str) -> None:
    if not content.startswith(ZIP_MAGIC):
        raise FileValidationError(
            f"File '{filename}' has .xlsx extension but invalid ZIP/OOXML magic bytes.",
            code="invalid_magic_bytes",
        )

    try:
        zf = zipfile.ZipFile(io.BytesIO(content), mode="r")
    except zipfile.BadZipFile as exc:
        raise FileValidationError(
            f"File '{filename}' is not a valid XLSX archive.",
            code="corrupt_xlsx",
        ) from exc

    with zf:
        infos = zf.infolist()
        if not infos:
            raise FileValidationError(f"XLSX file '{filename}' contains no archive entries.", code="corrupt_xlsx")
        if len(infos) > MAX_XLSX_ENTRY_COUNT:
            raise FileValidationError(
                f"XLSX file '{filename}' exceeds maximum archive entry limit ({MAX_XLSX_ENTRY_COUNT}).",
                code="unsafe_archive",
            )

        total_uncompressed = 0
        names: set[str] = set()
        for info in infos:
            norm_member = posixpath.normpath(info.filename)
            if info.filename.startswith("/") or norm_member.startswith("..") or "\\" in info.filename:
                raise FileValidationError(
                    f"XLSX file '{filename}' contains unsafe archive member path '{info.filename}'.",
                    code="unsafe_archive",
                )
            if info.file_size > MAX_XLSX_UNCOMPRESSED_BYTES:
                raise FileValidationError(
                    f"XLSX entry '{info.filename}' exceeds maximum uncompressed size limit.",
                    code="zip_bomb_detected",
                )
            total_uncompressed += info.file_size
            if total_uncompressed > MAX_XLSX_UNCOMPRESSED_BYTES:
                raise FileValidationError(
                    f"XLSX file '{filename}' exceeds total uncompressed size limit ({MAX_XLSX_UNCOMPRESSED_BYTES} bytes).",
                    code="zip_bomb_detected",
                )
            if info.compress_size > 0 and (info.file_size / info.compress_size) > MAX_XLSX_COMPRESSION_RATIO:
                raise FileValidationError(
                    f"XLSX entry '{info.filename}' exceeds safe compression ratio.",
                    code="zip_bomb_detected",
                )
            names.add(info.filename)

        if "[Content_Types].xml" not in names or not any(n.startswith("xl/workbook") for n in names):
            raise FileValidationError(
                f"File '{filename}' is a ZIP archive but not a valid Excel OOXML workbook.",
                code="corrupt_xlsx",
            )
        if any("vbaProject.bin" in n for n in names):
            raise FileValidationError(
                f"Macro-enabled workbooks containing VBA projects are rejected ('{filename}').",
                code="macro_forbidden",
            )


def _validate_xls_binary(content: bytes, filename: str) -> None:
    if not content.startswith(OLE2_MAGIC):
        raise FileValidationError(
            f"File '{filename}' has .xls extension but invalid OLE2 compound-document magic bytes.",
            code="invalid_magic_bytes",
        )
    try:
        book = xlrd.open_workbook(file_contents=content, on_demand=True)
        if book.nsheets < 1:
            raise FileValidationError(f"XLS workbook '{filename}' contains no worksheets.", code="corrupt_xls")
        book.release_resources()
    except Exception as exc:
        raise FileValidationError(f"File '{filename}' could not be opened as valid .xls: {exc}", code="corrupt_xls") from exc


def _validate_csv_content(content: bytes, filename: str) -> tuple[str, str]:
    if content.startswith((ZIP_MAGIC, OLE2_MAGIC)) or b"\x00" in content[:4096]:
        raise FileValidationError(
            f"File '{filename}' has .csv extension but contains binary data.",
            code="invalid_magic_bytes",
        )

    decoded: str | None = None
    encoding_used = "utf-8-sig"
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            decoded = content.decode(enc)
            encoding_used = enc
            break
        except UnicodeDecodeError:
            continue

    if decoded is None:
        raise FileValidationError(f"CSV file '{filename}' is not valid UTF-8 or CP1252 text.", code="invalid_encoding")

    non_empty_lines = [line for line in decoded.splitlines() if line.strip()]
    if not non_empty_lines:
        raise FileValidationError(f"CSV file '{filename}' contains no data rows.", code="empty_file")

    sample = "\n".join(non_empty_lines[:20])
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = ","

    header_row = next(csv.reader([non_empty_lines[0]], delimiter=delimiter))
    if not any(cell.strip() for cell in header_row):
        raise FileValidationError(f"CSV file '{filename}' has an empty header row.", code="invalid_csv_header")

    return delimiter, encoding_used


def validate_uploaded_file(
    filename: str,
    content: bytes,
    *,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
) -> ValidatedUploadFile:
    """Validate extension, size, filename safety, magic bytes, and compute SHA-256."""
    safe_name = sanitize_filename(filename)
    ext = Path(safe_name).suffix.lower()

    if ext not in ALLOWED_EXTENSIONS:
        raise FileValidationError(
            f"Unsupported file type '{ext or '<none>'}' for '{filename}'. Allowed formats: .xlsx, .xls, .csv.",
            code="unsupported_extension",
        )

    size_bytes = len(content)
    if size_bytes == 0:
        raise FileValidationError(f"Uploaded file '{filename}' is empty (0 bytes).", code="empty_file")

    if size_bytes > max_file_bytes:
        raise FileValidationError(
            f"Uploaded file '{filename}' ({size_bytes} bytes) exceeds limit of {max_file_bytes} bytes.",
            code="file_too_large",
        )

    delimiter: str | None = None
    encoding: str | None = None

    if ext == ".xlsx":
        _validate_xlsx_archive(content, filename)
    elif ext == ".xls":
        _validate_xls_binary(content, filename)
    elif ext == ".csv":
        delimiter, encoding = _validate_csv_content(content, filename)

    return ValidatedUploadFile(
        original_filename=os.path.basename(filename.replace("\\", "/")),
        safe_filename=safe_name,
        extension=ext,
        size_bytes=size_bytes,
        sha256=compute_sha256(content),
        content=content,
        detected_delimiter=delimiter,
        detected_encoding=encoding,
    )
