"""Business-rule validation of an extracted invoice. Pure functions; no I/O."""
import hashlib
from dataclasses import asdict, dataclass
from dataclasses import field as dc_field
from datetime import date, timedelta

from ..config import get_settings
from ..extraction.normalize import ISO_CODES, norm_key
from ..extraction.schema import REQUIRED_FIELDS, InvoiceData

OPTIONAL_EXPECTED = ["customer_name", "subtotal", "tax", "currency"]


@dataclass
class Issue:
    code: str
    severity: str  # error | warning
    message: str
    field: str | None = None
    details: dict = dc_field(default_factory=dict)

    def dict(self) -> dict:
        return asdict(self)


@dataclass
class DuplicateCandidate:
    document_id: str
    filename: str
    invoice_number: str | None
    supplier_name: str | None
    total: float | None
    same_file: bool = False


def duplicate_key(data: InvoiceData) -> str | None:
    """Same supplier + same invoice number = same invoice."""
    if not data.invoice_number:
        return None
    raw = f"{norm_key(data.supplier_name)}|{norm_key(data.invoice_number)}"
    return hashlib.sha256(raw.encode()).hexdigest()


def _close(a: float, b: float) -> bool:
    s = get_settings()
    return abs(a - b) <= max(s.amount_tolerance, s.amount_tolerance_pct * max(abs(a), abs(b)))


def validate(data: InvoiceData, confidence: dict[str, float] | None = None,
             duplicates: list[DuplicateCandidate] | None = None, today: date | None = None) -> list[Issue]:
    s = get_settings()
    today = today or date.today()
    confidence = confidence or {}
    issues: list[Issue] = []

    # 1. Missing fields
    for f in REQUIRED_FIELDS:
        if getattr(data, f) in (None, ""):
            issues.append(Issue("missing_field", "error", f"Required field '{f}' is missing.", f))
    for f in OPTIONAL_EXPECTED:
        if getattr(data, f) in (None, ""):
            issues.append(Issue("missing_field", "warning", f"Field '{f}' was not found.", f))
    if not data.line_items:
        issues.append(Issue("missing_line_items", "warning", "No line items were extracted.", "line_items"))

    # 2. Numeric sanity
    for f in ("subtotal", "tax", "total"):
        v = getattr(data, f)
        if v is None:
            continue
        if v < 0:
            issues.append(Issue("negative_amount", "error", f"{f} is negative ({v}); credit notes need manual review.", f, {"value": v}))
        if f == "total" and v == 0:
            issues.append(Issue("zero_total", "error", "Total is zero.", f))
        if abs(v) > 1e9:
            issues.append(Issue("implausible_amount", "warning", f"{f} is implausibly large ({v}).", f, {"value": v}))
    for i, li in enumerate(data.line_items):
        for f in ("quantity", "unit_price", "amount"):
            v = getattr(li, f)
            if v is not None and v < 0:
                issues.append(Issue("negative_amount", "warning", f"Line {i + 1}: {f} is negative.", f"line_items[{i}].{f}"))
        if li.quantity is not None and li.unit_price is not None and li.amount is not None:
            expected = round(li.quantity * li.unit_price, 2)
            if not _close(expected, li.amount):
                issues.append(Issue("line_item_math", "warning",
                                    f"Line {i + 1}: quantity x unit price = {expected}, but amount is {li.amount}.",
                                    f"line_items[{i}].amount", {"expected": expected, "actual": li.amount}))

    # 3. Cross-field consistency
    line_sum = round(sum(li.amount for li in data.line_items if li.amount is not None), 2) if data.line_items else None
    if line_sum is not None and all(li.amount is not None for li in data.line_items):
        target, label = (data.subtotal, "subtotal") if data.subtotal is not None else (
            (round(data.total - (data.tax or 0), 2), "total - tax") if data.total is not None else (None, None))
        if target is not None and not _close(line_sum, target):
            issues.append(Issue("line_items_sum_mismatch", "error",
                                f"Line items add up to {line_sum}, but {label} is {target}.",
                                "subtotal", {"line_items_sum": line_sum, "expected": target}))
    if data.subtotal is not None and data.total is not None:
        expected = round(data.subtotal + (data.tax or 0), 2)
        if not _close(expected, data.total):
            issues.append(Issue("total_mismatch", "error",
                                f"Subtotal {data.subtotal} + tax {data.tax or 0} = {expected}, but total is {data.total}.",
                                "total", {"expected": expected, "actual": data.total}))
    if data.tax is not None and data.subtotal:
        rate = data.tax / data.subtotal
        if rate > 0.5:
            issues.append(Issue("tax_rate_implausible", "warning", f"Tax is {rate:.0%} of subtotal.", "tax", {"rate": round(rate, 4)}))

    # 4. Dates and currency
    if data.invoice_date:
        try:
            d = date.fromisoformat(data.invoice_date)
            if d > today + timedelta(days=1):
                issues.append(Issue("future_date", "warning", f"Invoice date {d} is in the future.", "invoice_date"))
            elif d < today - timedelta(days=365 * 10):
                issues.append(Issue("old_date", "warning", f"Invoice date {d} is more than 10 years old.", "invoice_date"))
        except ValueError:
            issues.append(Issue("invalid_date", "error", f"Invoice date '{data.invoice_date}' is not a valid date.", "invoice_date"))
    if data.currency and data.currency not in ISO_CODES:
        issues.append(Issue("unknown_currency", "warning", f"Currency '{data.currency}' is not a recognised ISO code.", "currency"))

    # 5. Low-confidence fields
    for f, c in confidence.items():
        if getattr(data, f, None) not in (None, "") and c < s.review_confidence_threshold:
            issues.append(Issue("low_confidence", "warning", f"'{f}' was extracted with low confidence ({c:.2f}).", f, {"confidence": c}))

    # 6. Duplicates
    for dup in duplicates or []:
        if dup.same_file:
            issues.append(Issue("duplicate_file", "warning", f"The same file was already uploaded as '{dup.filename}'.", None,
                                {"document_id": dup.document_id}))
        else:
            issues.append(Issue("duplicate_invoice", "error",
                                f"Invoice {dup.invoice_number} from {dup.supplier_name or 'the same supplier'} already exists ('{dup.filename}').",
                                "invoice_number", {"document_id": dup.document_id, "total": dup.total}))
    return issues


def needs_review(issues: list[Issue]) -> bool:
    return any(i.severity == "error" or i.code in ("low_confidence", "duplicate_file") for i in issues)
