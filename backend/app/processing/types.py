from dataclasses import dataclass, field


class ProcessingError(Exception):
    """A document could not be processed (corrupted, unsupported, empty...). Not retried."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class Page:
    page_no: int
    text: str
    method: str  # text | ocr | table
    label: str | None = None
    ocr_confidence: float | None = None


@dataclass
class Table:
    """A tabular block (spreadsheet sheet or detected table)."""

    name: str
    header: list[str]
    rows: list[list[str]]
    # key/value cells found above/around the table, e.g. {"invoice number": "INV-1"}
    fields: dict[str, str] = field(default_factory=dict)


@dataclass
class ParsedDocument:
    file_type: str
    pages: list[Page]
    tables: list[Table] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n\n".join(f"--- page {p.page_no}{' (' + p.label + ')' if p.label else ''} ---\n{p.text}" for p in self.pages)

    @property
    def ocr_pages(self) -> int:
        return sum(1 for p in self.pages if p.method == "ocr")

    @property
    def ocr_confidence(self) -> float | None:
        confs = [p.ocr_confidence for p in self.pages if p.ocr_confidence is not None]
        return round(sum(confs) / len(confs), 2) if confs else None
