"""XLSX / XLS / CSV parsing: every sheet becomes a page; invoice-like tables are detected."""
import csv
import io
import re
from pathlib import Path

import pandas as pd

from .types import Page, ParsedDocument, ProcessingError, Table

HEADER_HINTS = {
    "description": ("description", "item", "product", "service", "details", "particulars"),
    "quantity": ("qty", "quantity", "units", "hours"),
    "unit_price": ("unit price", "price", "rate", "unit cost", "unit_price"),
    "amount": ("amount", "line total", "total", "line amount", "value", "net"),
}
MAX_ROWS = 200_000


def _clean(v) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
        return str(int(v))
    if hasattr(v, "isoformat") and not isinstance(v, str):
        try:
            return v.date().isoformat() if hasattr(v, "date") else v.isoformat()
        except Exception:
            return str(v)
    return str(v).strip()


def header_role(cell: str) -> str | None:
    c = cell.lower().strip().rstrip(":")
    for role, hints in HEADER_HINTS.items():
        if any(c == h or c.startswith(h) for h in hints):
            return role
    return None


FIELD_HEADER_HINTS = ("invoice", "inv", "date", "issued", "supplier", "vendor", "seller", "customer", "client", "bill to",
                      "subtotal", "sub total", "net", "tax", "vat", "gst", "total", "currency")
SUMMARY_WORDS = ("subtotal", "sub total", "sub-total", "tax", "vat", "gst", "total", "grand total", "amount due", "balance")


def _is_field_header(c: str) -> bool:
    c = c.lower().replace("_", " ").strip().rstrip(":")
    return any(c == h or c.startswith(h) for h in FIELD_HEADER_HINTS)


def _sheet_to_table(name: str, grid: list[list[str]]) -> Table:
    """Find key/value cells and a line-item table in a sheet.

    Two layouts are supported:
      * form layout: 'Invoice No: | INV-1' cells above a line-item table and totals below;
      * flat/columnar export: one header row (invoice_number, date, supplier, ..., description, qty...)
        with one row per line item, invoice-level columns repeated.
    """
    grid = [r for r in grid if any(c for c in r)]
    header_idx = None
    for i, row in enumerate(grid[:60]):
        roles = {header_role(c) for c in row if c}
        roles.discard(None)
        if "description" in roles and len(roles) >= 2:
            header_idx = i
            break
    fields: dict[str, str] = {}

    # Columnar export: header row carries invoice-level columns too.
    if header_idx is not None:
        header = grid[header_idx]
        field_cols = [j for j, c in enumerate(header) if c and _is_field_header(c) and header_role(c) not in ("description", "quantity", "unit_price")
                      and c.lower().strip() not in ("amount", "line total", "line amount")]
        if len(field_cols) >= 2 and header_idx + 1 < len(grid):
            first = grid[header_idx + 1]
            for j in field_cols:
                if j < len(first) and first[j]:
                    fields[header[j].lower().replace("_", " ").strip().rstrip(":")] = first[j]

    # Form layout: label/value cell pairs (outside the item rows).
    item_rows: list[list[str]] = []
    after_items: list[list[str]] = []
    if header_idx is not None:
        in_items = True
        for r in grid[header_idx + 1:]:
            non_empty = [c for c in r if c]
            first = non_empty[0].lower() if non_empty else ""
            if in_items and any(first.startswith(k) for k in SUMMARY_WORDS):
                in_items = False
            (item_rows if in_items else after_items).append(r)
    scan = (grid[:header_idx] + after_items) if header_idx is not None else grid
    for row in scan:
        cells = [c for c in row if c]
        if len(cells) == 1 and ":" in cells[0]:  # "Invoice No: 123" in one cell
            k, _, v = cells[0].partition(":")
            if v.strip():
                fields.setdefault(k.strip().lower(), v.strip())
            continue
        for j in range(len(cells) - 1):
            c = cells[j]
            if re.search(r"[a-z]", c, re.I) and len(c) < 40 and not re.fullmatch(r"[\d.,\s$€£%-]+", c):
                key = c.rstrip(":").strip().lower()
                val = cells[j + 1]
                if key and key not in fields and not val.endswith(":"):
                    fields[key] = val
    if header_idx is None:
        return Table(name, [], [], fields)
    header = grid[header_idx]
    rows = [r + [""] * (len(header) - len(r)) for r in item_rows]
    return Table(name, header, rows, fields)


def _render(grid: list[list[str]]) -> str:
    return "\n".join(" | ".join(c for c in r if c) for r in grid if any(r))


def parse_spreadsheet(path: Path, kind: str) -> ParsedDocument:
    try:
        if kind == "csv":
            sheets = {"csv": _read_csv(path)}
        else:
            engine = "openpyxl" if kind == "xlsx" else "xlrd"
            sheets = pd.read_excel(path, sheet_name=None, header=None, dtype=object, engine=engine)
    except ProcessingError:
        raise
    except Exception as e:
        raise ProcessingError("corrupted_file", f"Could not read spreadsheet: {e}") from e

    pages, tables, warnings = [], [], []
    for i, (name, df) in enumerate(sheets.items()):
        if len(df) > MAX_ROWS:
            warnings.append(f"Sheet '{name}' truncated to {MAX_ROWS} rows.")
            df = df.head(MAX_ROWS)
        grid = [[_clean(v) for v in row] for row in df.itertuples(index=False, name=None)]
        text = _render(grid)
        if not text.strip():
            continue
        pages.append(Page(i + 1, text, "table", label=str(name)))
        tables.append(_sheet_to_table(str(name), grid))
    if not pages:
        raise ProcessingError("empty_file", "Spreadsheet contains no data.")
    return ParsedDocument(kind, pages, tables, warnings)


def _read_csv(path: Path) -> pd.DataFrame:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    try:
        dialect = csv.Sniffer().sniff(text[:5000], delimiters=",;\t|")
        delim = dialect.delimiter
    except csv.Error:
        delim = ","
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    if not rows:
        raise ProcessingError("empty_file", "CSV file is empty.")
    width = max(len(r) for r in rows)
    return pd.DataFrame([r + [""] * (width - len(r)) for r in rows], dtype=object)
