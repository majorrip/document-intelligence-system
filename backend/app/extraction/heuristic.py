"""Deterministic, layout-aware invoice extractor.

Used when no LLM is configured, as the LLM fallback when the API fails, and for
spreadsheets (where cells already carry structure). It never fabricates a value:
anything not found stays null with confidence 0.
"""
import re

from ..processing.spreadsheet import header_role
from ..processing.types import ParsedDocument, Table
from .normalize import amounts_in, detect_currency, find_dates, normalize_currency, parse_amount, parse_date
from .schema import FIELDS, ExtractionOutput, InvoiceData, LineItem

CELL_SPLIT = re.compile(r"\s{3,}|\s*\|\s*|\t")

L = {
    "invoice_number": r"(?:invoice|inv|bill|receipt)\s*(?:no\.?|number|num|nr|#|id|ref(?:erence)?)\s*[:.#-]?|invoice\s*:|invoice\s+#",
    "invoice_date": r"(?:invoice|bill|issue|issued|document)\s*date\s*[:.-]?|date\s+of\s+issue\s*[:.-]?|dated\s*[:.-]?|date\s*[:.-]?",
    "supplier_name": r"(?:from|supplier|vendor|seller|sold\s+by|billed\s+by|issued\s+by|provider|merchant)\s*(?:name)?\s*[:.-]?",
    "customer_name": r"(?:bill(?:ed)?\s+to|invoice\s+to|customer|client|sold\s+to|buyer|purchaser|to\s*:)\s*(?:name)?\s*[:.-]?",
    "subtotal": r"(?:sub[\s-]?total|net\s+(?:amount|total)|net(?=\s*$)|total\s+before\s+tax|amount\s+before\s+tax|total\s+excl\.?(?:uding)?\s+(?:tax|vat))\b",
    "tax": r"(?:tax|vat|gst|sales\s+tax|hst)\b(?!\s*(?:id|no\b|number|reg|registration|#|invoice|exempt))",
    "total": r"(?:grand\s+total|total\s+due|amount\s+due|balance\s+due|total\s+amount|invoice\s+total|total\s+payable|amount\s+payable|total)\b",
    "currency": r"currency\s*[:.-]?",
}
TOTAL_PRIORITY = ["grand total", "total due", "amount due", "balance due", "total amount", "invoice total", "total payable", "amount payable", "total"]
ANY_LABEL = re.compile("|".join(fr"\b(?:{v})" for k, v in L.items() if k not in ("tax", "subtotal", "total")), re.I)
INV_TOKEN = re.compile(r"[A-Z0-9][A-Z0-9/_.\-]*\d[A-Z0-9/_.\-]*", re.I)
SUMMARY_START = re.compile(r"^\s*(?:" + "|".join([L["subtotal"], L["tax"], L["total"], r"discount", r"shipping", r"notes?\b", r"payment", r"thank"]) + ")", re.I)
NOISE_NAME = re.compile(r"invoice|receipt|page \d|tax id|vat (?:no|reg)|phone|tel|email|www\.|http|@|\bdate\b|^#", re.I)


def _lines(text: str) -> list[str]:
    return [ln.rstrip() for ln in text.splitlines() if ln.strip() and not ln.startswith("--- page ")]


def _cells(line: str) -> list[str]:
    return [c.strip() for c in CELL_SPLIT.split(line.strip()) if c.strip()]


def _label_value(lines: list[str], pattern: str, validator=None, start_only=True):
    """Find 'Label: value' (same cell, next cell, or the line below). Returns (value, line_no)."""
    rx = re.compile(r"^\s*(?:" + pattern + r")\s*", re.I) if start_only else re.compile(pattern, re.I)
    for i, line in enumerate(lines):
        cells = _cells(line)
        for j, cell in enumerate(cells):
            m = rx.match(cell)
            if not m:
                continue
            candidates = []
            rest = cell[m.end():].strip(" :#.-")
            if rest:
                rest = ANY_LABEL.split(rest)[0].strip() if ANY_LABEL.search(rest[1:] if rest else "") else rest
                candidates.append(rest)
            if j + 1 < len(cells) and not ANY_LABEL.match(cells[j + 1]):
                candidates.append(cells[j + 1])
            if i + 1 < len(lines):
                below = _cells(lines[i + 1])
                if below:
                    idx = j if len(below) == len(cells) else (0 if j == 0 else len(below) - 1)
                    candidates.append(below[min(idx, len(below) - 1)])
            for c in candidates:
                c = c.strip(" :")
                if c and (validator is None or validator(c)):
                    return c, i
    return None, None


def _valid_inv(v: str) -> bool:
    m = INV_TOKEN.fullmatch(v.split()[0]) if v.split() else None
    return bool(m) and not re.fullmatch(r"\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}", v.split()[0])


def _valid_name(v: str) -> bool:
    return bool(re.search(r"[A-Za-z]{2}", v)) and not v.endswith(":") and not ANY_LABEL.fullmatch(v) and len(v) <= 120 and not re.match(r"^(date|invoice|due)\b", v, re.I)


def _summary_amount(lines: list[str], field: str) -> tuple[float | None, float]:
    rx = re.compile(r"^\s*(?:" + L[field] + ")", re.I)
    best = None  # (priority, line_no, value)
    for i, line in enumerate(lines):
        for j, cell in enumerate(_cells(line)):
            m = rx.match(cell)
            if not m:
                continue
            if field == "total" and re.match(r"^\s*sub", cell, re.I):
                continue
            label = m.group(0).lower().strip()
            tail = " ".join(_cells(line)[j:])[m.end():]
            tail = re.sub(r"\d+(?:\.\d+)?\s*%", " ", tail)  # drop rates like 'VAT (15%)'
            vals = amounts_in(tail)
            if not vals and i + 1 < len(lines):
                vals = amounts_in(re.sub(r"\d+(?:\.\d+)?\s*%", " ", lines[i + 1]))[:1]
            if not vals:
                continue
            prio = next((k for k, p in enumerate(TOTAL_PRIORITY) if label.startswith(p)), len(TOTAL_PRIORITY)) if field == "total" else 0
            cand = (prio, -i, vals[-1])
            if field == "total":
                # most specific label wins; among equals, the last one on the page (usually the final total)
                if best is None or (cand[0], cand[1]) < (best[0], best[1]):
                    best = cand
            else:
                best = cand  # last occurrence: summary blocks sit at the end
    if best is None:
        return None, 0.0
    return round(best[2], 2), 0.9


def _line_items(lines: list[str]) -> list[LineItem]:
    items: list[LineItem] = []
    start = None
    for i, line in enumerate(lines):
        roles = {header_role(c) for c in _cells(line)}
        roles.discard(None)
        if "description" in roles and len(roles) >= 3:
            start = i + 1
            break
    body = lines[start:] if start is not None else lines
    for line in body:
        if SUMMARY_START.match(line):
            if start is not None:
                break
            continue
        cells = _cells(line)
        nums, desc = [], []
        for c in cells:
            v = parse_amount(c) if re.fullmatch(r"[$€£৳₹¥]?\s?-?[\d,.\s]+", c) and re.search(r"\d", c) else None
            (nums.append(v) if v is not None else desc.append(c))
        if start is None:
            # no table header found: only accept rows that look like 'desc qty price amount'
            m = re.match(r"^(.*[A-Za-z].*?)\s+(\d+(?:\.\d+)?)\s+[$€£]?([\d,]+\.\d{2})\s+[$€£]?([\d,]+\.\d{2})$", line.strip())
            if not m:
                continue
            items.append(LineItem(description=m.group(1).strip(), quantity=float(m.group(2)), unit_price=parse_amount(m.group(3)), amount=parse_amount(m.group(4))))
            continue
        if not nums and desc and items:  # wrapped description line
            items[-1].description = f"{items[-1].description} {' '.join(desc)}".strip()
            continue
        if not nums or not desc:
            continue
        item = LineItem(description=" ".join(desc))
        if len(nums) >= 3:
            item.quantity, item.unit_price, item.amount = nums[-3], nums[-2], nums[-1]
        elif len(nums) == 2:
            item.quantity, item.amount = nums[0], nums[1]
            if item.quantity:
                item.unit_price = round(item.amount / item.quantity, 4)
        else:
            item.amount = nums[0]
        items.append(item)
    return items


EXACT_KEYS = {"issued": "invoice_date", "date": "invoice_date", "net": "subtotal", "gross": "total", "vendor": "supplier_name",
              "supplier": "supplier_name", "customer": "customer_name", "client": "customer_name"}


def _table_overrides(tables: list[Table]) -> tuple[dict, list[LineItem]]:
    """Map spreadsheet key/value cells and item tables onto schema fields."""
    out: dict = {}
    items: list[LineItem] = []
    for t in tables:
        for key, val in t.fields.items():
            k = key.strip().rstrip(":").lower()
            if k in EXACT_KEYS:
                out.setdefault(EXACT_KEYS[k], val)
                continue
            for field in FIELDS:
                rx = re.compile(r"^(?:" + L[field] + r")\s*$", re.I)
                if rx.match(k) or k.replace(" ", "_") == field or k.replace("_", " ") == field.replace("_", " "):
                    if field == "total" and k.startswith("sub"):
                        continue
                    out.setdefault(field, val)
                    break
        if t.header and t.rows:
            roles = [header_role(h) if h else None for h in t.header]
            # prefer the right-most 'amount'-like column and the left-most description column
            for row in t.rows:
                item = LineItem()
                seen: set[str] = set()
                for role, cell in zip(roles, row):
                    if not role or not cell or role in seen:
                        continue
                    seen.add(role)
                    if role == "description":
                        item.description = item.description or cell
                    else:
                        v = parse_amount(cell)
                        if v is not None:
                            setattr(item, role, v)
                if item.description and (item.amount is not None or item.unit_price is not None):
                    items.append(item)
    return out, items


def _date_order(text: str) -> bool | None:
    """True = day-first, False = month-first, None = unknown, judged from all numeric dates."""
    first = second = False
    for a, b in re.findall(r"\b(\d{1,2})[/.-](\d{1,2})[/.-]\d{2,4}\b", text):
        first |= int(a) > 12
        second |= int(b) > 12
    if first != second:
        return first
    return None


def extract_heuristic(doc: ParsedDocument) -> ExtractionOutput:
    text = doc.text
    lines = _lines(text)
    data = InvoiceData()
    conf = {f: 0.0 for f in FIELDS}
    notes: list[str] = []

    v, _ = _label_value(lines, L["invoice_number"], _valid_inv)
    if v:
        data.invoice_number, conf["invoice_number"] = v.split()[0].strip(".,;"), 0.9
    else:
        m = re.search(r"\b(INV[-/]?\d[\w\-/]*)\b", text, re.I)
        if m:
            data.invoice_number, conf["invoice_number"] = m.group(1), 0.5

    v, _ = _label_value(lines, L["invoice_date"].replace("|date\\s*[:.-]?", ""), lambda c: bool(find_dates(c)))
    generic = False
    if not v:
        v, _ = _label_value(lines, r"date\s*[:.-]?", lambda c: bool(find_dates(c)))
        generic = True
    if v:
        dayfirst = _date_order(text)
        iso, ambiguous = parse_date(find_dates(v)[0], dayfirst=dayfirst if dayfirst is not None else True)
        if ambiguous and dayfirst is not None:
            ambiguous = False  # another date in the document settles day/month order
        if iso:
            data.invoice_date = iso
            conf["invoice_date"] = 0.55 if ambiguous else (0.8 if generic else 0.9)
            if ambiguous:
                notes.append("invoice_date: day/month order is ambiguous; assumed day-first")
    if not data.invoice_date:
        ds = [d for d in find_dates(text)]
        if ds:
            iso, _ = parse_date(ds[0])
            if iso:
                data.invoice_date, conf["invoice_date"] = iso, 0.4

    v, _ = _label_value(lines, L["supplier_name"], _valid_name)
    if v:
        data.supplier_name, conf["supplier_name"] = v, 0.85
    else:
        for line in lines[:8]:
            c = _cells(line)[0] if _cells(line) else ""
            if _valid_name(c) and not NOISE_NAME.search(c) and not find_dates(c) and not ANY_LABEL.match(c) and not header_role(c):
                data.supplier_name, conf["supplier_name"] = c, 0.6  # unlabelled letterhead: the usual layout
                break

    v, _ = _label_value(lines, L["customer_name"], _valid_name)
    if v and v != data.supplier_name:
        data.customer_name, conf["customer_name"] = v, 0.85

    for f in ("subtotal", "tax", "total"):
        val, c = _summary_amount(lines, f)
        setattr(data, f, val)
        conf[f] = c

    v, _ = _label_value(lines, L["currency"])
    cur = normalize_currency(v.split()[0]) if v else None
    if cur:
        data.currency, conf["currency"] = cur, 0.9
    else:
        data.currency, conf["currency"] = detect_currency(text)

    data.line_items = _line_items(lines)

    method = "heuristic"
    if doc.tables:
        method = "spreadsheet"
        overrides, items = _table_overrides(doc.tables)
        for f, raw in overrides.items():
            if f in ("subtotal", "tax", "total"):
                val = parse_amount(raw)
            elif f == "invoice_date":
                val = parse_date(raw)[0]
            elif f == "currency":
                val = normalize_currency(raw)
            else:
                val = str(raw).strip() or None
            if val is not None:
                setattr(data, f, val)
                conf[f] = 0.95
        if items:
            data.line_items = items

    # Low-quality OCR lowers trust in everything read from it.
    if doc.ocr_confidence is not None and doc.ocr_confidence < 70:
        factor = max(0.4, doc.ocr_confidence / 100)
        conf = {k: round(v * factor, 2) for k, v in conf.items()}
        notes.append(f"Low OCR confidence ({doc.ocr_confidence}); field confidence reduced.")
    # Arithmetic agreement is strong evidence the amounts were read correctly.
    if data.subtotal is not None and data.total is not None:
        if abs(data.subtotal + (data.tax or 0) - data.total) <= 0.02:
            for f in ("subtotal", "tax", "total"):
                if getattr(data, f) is not None:
                    conf[f] = max(conf[f], 0.95)
    return ExtractionOutput(data=data, confidence=conf, method=method, notes=notes)
