"""AI / heuristic extraction, normalisation and anti-hallucination checks."""
import json
from types import SimpleNamespace

import pytest

from app.extraction import llm as llm_mod
from app.extraction.heuristic import extract_heuristic
from app.extraction.normalize import detect_currency, parse_amount, parse_date
from app.extraction.pipeline import extract
from app.processing.router import parse_document
from app.processing.types import Page, ParsedDocument

FIELDS = ["invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency"]


@pytest.mark.parametrize("raw,val", [("1,234.56", 1234.56), ("1.234,56", 1234.56), ("$ 99", 99.0), ("(12.50)", -12.5),
                                     ("€1 234,50", 1234.5), ("abc", None), ("", None), ("12,5", 12.5)])
def test_parse_amount(raw, val):
    assert parse_amount(raw) == val


@pytest.mark.parametrize("raw,iso,amb", [("2026-03-05", "2026-03-05", False), ("25/03/2026", "2026-03-25", False),
                                         ("05/03/2026", "2026-03-05", True), ("March 5, 2026", "2026-03-05", False),
                                         ("5th Mar 2026", "2026-03-05", False), ("31/02/2026", None, False)])
def test_parse_date(raw, iso, amb):
    assert parse_date(raw) == (iso, amb)


def test_currency_detection():
    assert detect_currency("Total EUR 100")[0] == "EUR"
    assert detect_currency("Total £100")[0] == "GBP"
    code, conf = detect_currency("Total $100")
    assert code == "USD" and conf < 0.8  # '$' is ambiguous
    assert detect_currency("Total 100") == (None, 0.0)


def _check(out, exp):
    for f in FIELDS:
        got, want = getattr(out.data, f), exp[f]
        if isinstance(want, float):
            assert got == pytest.approx(want, abs=0.01), f
        else:
            assert str(got).lower() == str(want).lower(), f


@pytest.mark.parametrize("key", ["digital_pdf", "multipage_pdf", "scanned_pdf", "png", "xlsx", "xls", "csv", "csv_eu"])
def test_heuristic_extracts_all_fields(files, truth, key):
    out = extract_heuristic(parse_document(files[key], files[key].name))
    _check(out, truth[key])
    assert len(out.data.line_items) == len(truth[key]["line_items"])


def test_missing_values_stay_null(files):
    out = extract_heuristic(parse_document(files["no_number_pdf"], "no_number.pdf"))
    assert out.data.invoice_number is None and out.confidence["invoice_number"] == 0


def test_nothing_invented_from_empty_text():
    out = extract_heuristic(ParsedDocument("image", [Page(1, "", "ocr", ocr_confidence=0.0)]))
    assert all(getattr(out.data, f) is None for f in FIELDS) and out.data.line_items == []


SENT: dict = {}


def _fake_client(payload: dict):
    msg = SimpleNamespace(stop_reason="end_turn", model="claude-test",
                          content=[SimpleNamespace(type="text", text=json.dumps(payload))])

    def create(**kw):
        SENT.clear(); SENT.update(kw)
        return msg
    return SimpleNamespace(messages=SimpleNamespace(create=create))


def _payload(**fields):
    base = {f: {"value": None, "confidence": "none", "evidence": ""} for f in FIELDS}
    base.update(fields)
    return {"fields": base, "line_items": [], "notes": []}


DOC = ParsedDocument("pdf", [Page(1, "ACME LTD\nInvoice No: A-77\nDate: 2026-02-01\nTotal: 1,250.00 USD", "text")])


def test_llm_output_is_parsed_and_normalised(monkeypatch):
    payload = _payload(invoice_number={"value": "A-77", "confidence": "high", "evidence": "Invoice No: A-77"},
                       invoice_date={"value": "2026-02-01", "confidence": "high", "evidence": "Date: 2026-02-01"},
                       total={"value": 1250.0, "confidence": "high", "evidence": "Total: 1,250.00 USD"},
                       currency={"value": "usd", "confidence": "medium", "evidence": "USD"})
    monkeypatch.setattr(llm_mod, "_client", lambda: _fake_client(payload))
    out = llm_mod.extract_llm(DOC)
    assert out.method == "llm" and out.data.invoice_number == "A-77" and out.data.total == 1250.0
    assert out.data.currency == "USD" and out.confidence["invoice_number"] == 0.95
    assert out.data.supplier_name is None and out.confidence["supplier_name"] == 0.0
    # default model is Haiku (lowest cost), at low effort, with the schema-constrained output
    assert SENT["model"] == "claude-haiku-5-5"
    assert SENT["output_config"]["effort"] == "low" and SENT["output_config"]["format"]["type"] == "json_schema"


def test_llm_hallucinated_value_is_flagged(monkeypatch):
    payload = _payload(invoice_number={"value": "ZZ-999", "confidence": "high", "evidence": "Invoice ZZ-999"},
                       total={"value": 9999.0, "confidence": "high", "evidence": ""})
    monkeypatch.setattr(llm_mod, "_client", lambda: _fake_client(payload))
    out = llm_mod.extract_llm(DOC)
    assert out.confidence["invoice_number"] <= 0.3 and out.confidence["total"] <= 0.3
    assert any("not found in document" in n for n in out.notes)


def test_falls_back_to_heuristic_when_llm_unavailable(monkeypatch, files):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "anthropic_api_key", "test-key")
    monkeypatch.setattr(get_settings(), "extractor", "auto")
    def boom():
        raise llm_mod.LLMUnavailable("connection error")
    monkeypatch.setattr(llm_mod, "_client", boom)
    out = extract(parse_document(files["digital_pdf"], "digital.pdf"), "auto")
    assert out.method == "heuristic" and any("LLM unavailable" in n for n in out.notes)
    assert out.llm_error == "connection error"


def _union_params(node) -> int:
    """Count schema nodes whose type is a list (e.g. ["string", "null"]), as the API does."""
    if isinstance(node, dict):
        own = 1 if isinstance(node.get("type"), list) else 0
        return own + sum(_union_params(v) for v in node.values())
    if isinstance(node, list):
        return sum(_union_params(v) for v in node)
    return 0


def test_llm_schema_within_api_union_limit():
    from app.extraction.schema import LLM_JSON_SCHEMA, MAX_UNION_PARAMS

    assert _union_params(LLM_JSON_SCHEMA) == 12 <= MAX_UNION_PARAMS


def test_long_documents_are_windowed():
    text, cut = llm_mod._window("A" * 1000 + "Z" * 1000, 500)
    assert cut and text.startswith("A") and text.endswith("Z") and len(text) < 600
