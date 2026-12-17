from pathlib import Path

from .detect import IMAGE_KINDS, detect_kind
from .images import parse_image
from .pdf import parse_pdf
from .spreadsheet import parse_spreadsheet
from .types import ParsedDocument


def parse_document(path: Path, filename: str, progress=None) -> ParsedDocument:
    kind = detect_kind(path, filename)
    if kind == "pdf":
        return parse_pdf(path, progress)
    if kind in IMAGE_KINDS:
        return parse_image(path)
    return parse_spreadsheet(path, kind)
