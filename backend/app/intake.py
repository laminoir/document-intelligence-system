"""Decide what an uploaded file really is, from its bytes and not from its name."""
import io
import zipfile
from pathlib import Path

from .config import settings
from .errors import DocumentError

ALLOWED = {".pdf": "pdf", ".jpg": "image", ".jpeg": "image", ".png": "image", ".tif": "image", ".tiff": "image",
           ".xlsx": "xlsx", ".xls": "xls", ".csv": "csv"}


def sniff(data: bytes) -> str | None:
    if b"%PDF-" in data[:1024]:
        return "pdf"
    if data.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"II*\x00", b"MM\x00*")):
        return "image"
    if data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "xls"
    if data.startswith(b"PK\x03\x04"):
        return "xlsx"
    return None


def identify(filename: str, data: bytes) -> str:
    """Return the kind of file, or raise DocumentError with a message a user can act on."""
    kind = ALLOWED.get(Path(filename).suffix.lower())
    if kind is None:
        raise DocumentError("unsupported_type", "Only PDF, JPG, PNG, TIFF, XLSX, XLS and CSV files are accepted.")
    if not data:
        raise DocumentError("empty_file", "The file is empty.")
    actual = sniff(data)
    if kind == "csv":
        if actual or b"\x00" in data[:4096].replace(b"\xff\xfe", b"") and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
            raise DocumentError("content_mismatch", "The file is named .csv but does not contain text.")
        return kind
    if actual is None:
        raise DocumentError("corrupted", "The file is damaged or is not the type its name says.")
    if actual != kind:
        raise DocumentError("content_mismatch", f"The file name says {kind} but the content is {actual}.")
    if kind == "xlsx":
        check_zip(data)
    return kind


def check_zip(data: bytes):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            size = sum(i.file_size for i in z.infolist())
            names = z.namelist()
    except zipfile.BadZipFile:
        raise DocumentError("corrupted", "The spreadsheet is damaged and cannot be opened.")
    if size > settings().max_unzipped_mb * 1024 * 1024:
        raise DocumentError("too_large", "The spreadsheet expands to an unsafe size.")
    if "xl/workbook.xml" not in names:
        raise DocumentError("content_mismatch", "The file is a ZIP archive, not an Excel workbook.")
