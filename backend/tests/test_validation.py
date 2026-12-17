from datetime import date

from app.extraction.schema import InvoiceData, LineItem
from app.validation.rules import DuplicateCandidate, duplicate_key, needs_review, validate

TODAY = date(2026, 12, 17)


def good(**kw) -> InvoiceData:
    base = dict(invoice_number="INV-1", invoice_date="2026-11-01", supplier_name="Acme", customer_name="Care Guide",
                subtotal=150.0, tax=15.0, total=165.0, currency="USD",
                line_items=[LineItem(description="A", quantity=2, unit_price=50, amount=100),
                            LineItem(description="B", quantity=1, unit_price=50, amount=50)])
    base.update(kw)
    return InvoiceData(**base)


def codes(data, **kw):
    return [i.code for i in validate(data, today=TODAY, **kw)]


def test_clean_invoice_has_no_issues():
    issues = validate(good(), {f: 0.9 for f in ["invoice_number", "total"]}, today=TODAY)
    assert issues == [] and not needs_review(issues)


def test_missing_required_is_error_optional_is_warning():
    issues = validate(good(invoice_number=None, customer_name=None), today=TODAY)
    sev = {(i.code, i.field): i.severity for i in issues}
    assert sev[("missing_field", "invoice_number")] == "error"
    assert sev[("missing_field", "customer_name")] == "warning"
    assert needs_review(issues)


def test_total_mismatch():
    assert "total_mismatch" in codes(good(total=170.0))


def test_rounding_is_tolerated():
    assert "total_mismatch" not in codes(good(total=165.01))


def test_line_items_vs_subtotal():
    assert "line_items_sum_mismatch" in codes(good(subtotal=140.0, total=155.0))


def test_line_items_vs_total_when_no_subtotal():
    assert "line_items_sum_mismatch" in codes(good(subtotal=None, total=200.0))


def test_line_item_arithmetic():
    data = good(line_items=[LineItem(description="A", quantity=2, unit_price=50, amount=90),
                            LineItem(description="B", quantity=1, unit_price=60, amount=60)])
    assert "line_item_math" in codes(data)


def test_negative_and_zero_amounts():
    assert "negative_amount" in codes(good(tax=-5.0, total=145.0))
    assert "zero_total" in codes(good(subtotal=0.0, tax=0.0, total=0.0, line_items=[]))


def test_implausible_tax_rate_and_future_date_and_currency():
    c = codes(good(tax=100.0, total=250.0, invoice_date="2027-06-01", currency="XYZ"))
    assert {"tax_rate_implausible", "future_date", "unknown_currency"} <= set(c)


def test_low_confidence_flags_review():
    issues = validate(good(), {"total": 0.3}, today=TODAY)
    assert [i.code for i in issues] == ["low_confidence"] and needs_review(issues)


def test_duplicates():
    dup = DuplicateCandidate("x", "a.pdf", "INV-1", "Acme", 165.0)
    assert "duplicate_invoice" in codes(good(), duplicates=[dup])
    same = DuplicateCandidate("y", "a.pdf", "INV-1", "Acme", None, same_file=True)
    assert "duplicate_file" in codes(good(), duplicates=[same])


def test_duplicate_key_normalises_formatting():
    assert duplicate_key(good(invoice_number="inv 1", supplier_name="ACME.")) == duplicate_key(good())
    assert duplicate_key(good(invoice_number=None)) is None
