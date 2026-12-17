"""File type detection from content (magic bytes), never trusting the extension alone."""
import zipfile
from pathlib import Path

from .types import ProcessingError

MIME = {
    "pdf": "application/pdf",
    "png": "image/png",
    "jpeg": "image/jpeg",
    "tiff": "image/tiff",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "xls": "application/vnd.ms-excel",
    "csv": "text/csv",
}
EXT_ALIASES = {
    ".pdf": "pdf", ".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".tif": "tiff", ".tiff": "tiff",
    ".xlsx": "xlsx", ".xls": "xls", ".csv": "csv",
}
IMAGE_KINDS = {"png", "jpeg", "tiff"}


def sniff(head: bytes, path: Path | None = None) -> str | None:
    if head[:1024].find(b"%PDF-") != -1:
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return "tiff"
    if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "xls"
    if head.startswith(b"PK\x03\x04"):
        if path is not None:
            try:
                with zipfile.ZipFile(path) as z:
                    if "xl/workbook.xml" in z.namelist():
                        return "xlsx"
            except zipfile.BadZipFile:
                return None
            return None
        return "xlsx"
    return None


def detect_kind(path: Path, filename: str) -> str:
    """Return one of pdf/png/jpeg/tiff/xlsx/xls/csv or raise ProcessingError."""
    ext = Path(filename).suffix.lower()
    with open(path, "rb") as f:
        head = f.read(8192)
    if not head:
        raise ProcessingError("empty_file", "The file is empty.")
    kind = sniff(head, path)
    if kind is None:
        if EXT_ALIASES.get(ext) == "csv" or ext == ".txt":
            if b"\x00" in head:
                raise ProcessingError("corrupted_file", "CSV file contains binary data.")
            return "csv"
        if ext in EXT_ALIASES:
            raise ProcessingError("corrupted_file", f"File content does not match a valid {ext} file (corrupted or mislabelled).")
        raise ProcessingError("unsupported_type", f"Unsupported file type '{ext or 'unknown'}'. Supported: PDF, JPG, PNG, TIFF, XLSX, XLS, CSV.")
    return kind


def family(kind: str) -> str:
    """Coarse type stored on the document: pdf | image | xlsx | xls | csv."""
    return "image" if kind in IMAGE_KINDS else kind
