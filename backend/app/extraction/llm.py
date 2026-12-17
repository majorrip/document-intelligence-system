"""LLM extraction with Claude structured outputs (JSON schema-constrained response)."""
import json
import logging
import re
from pathlib import Path

import anthropic

from ..config import get_settings
from ..processing.types import ParsedDocument
from .normalize import normalize_currency, parse_date
from .schema import FIELDS, LLM_JSON_SCHEMA, ExtractionOutput, InvoiceData, LineItem

log = logging.getLogger(__name__)
SYSTEM_PROMPT = (Path(__file__).resolve().parents[2] / "prompts" / "extraction_system.md").read_text()
CONF = {"high": 0.95, "medium": 0.75, "low": 0.4, "none": 0.0}


class LLMUnavailable(Exception):
    pass


def _window(text: str, limit: int) -> tuple[str, bool]:
    """Long documents: keep the head (header, items) and the tail (totals)."""
    if len(text) <= limit:
        return text, False
    head = int(limit * 0.7)
    return text[:head] + "\n\n[... middle of document omitted ...]\n\n" + text[-(limit - head):], True


def _squash(s: str) -> str:
    return re.sub(r"[\s,]", "", s or "").lower()


def _grounded(value, evidence: str | None, source: str) -> bool:
    """Is the value (or its evidence) really present in the document text?"""
    src = _squash(source)
    if evidence and evidence.strip() and _squash(evidence) and _squash(evidence)[:60] in src:
        return True
    if value is None:
        return True
    if isinstance(value, (int, float)):
        v = float(value)
        forms = {f"{v:.2f}", f"{v:,.2f}", f"{v:g}", str(int(v)) if v.is_integer() else f"{v}"}
        return any(_squash(f) in src for f in forms)
    return _squash(str(value))[:40] in src


def _client() -> anthropic.Anthropic:
    s = get_settings()
    if not s.anthropic_api_key:
        raise LLMUnavailable("ANTHROPIC_API_KEY not set")
    return anthropic.Anthropic(api_key=s.anthropic_api_key, timeout=120.0, max_retries=3)


def extract_llm(doc: ParsedDocument) -> ExtractionOutput:
    s = get_settings()
    text, truncated = _window(doc.text, s.llm_max_input_chars)
    client = _client()
    try:
        resp = client.messages.create(
            model=s.anthropic_model,
            max_tokens=16000,
            system=[{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
            output_config={"effort": s.anthropic_effort, "format": {"type": "json_schema", "schema": LLM_JSON_SCHEMA}},
            messages=[{"role": "user", "content": f"<document file_type=\"{doc.file_type}\">\n{text}\n</document>"}],
        )
    except anthropic.APIConnectionError as e:
        raise LLMUnavailable(f"connection error: {e}") from e
    except anthropic.RateLimitError as e:
        raise LLMUnavailable("rate limited") from e
    except anthropic.APIStatusError as e:
        raise LLMUnavailable(f"API error {e.status_code}: {e.message}") from e

    if resp.stop_reason in ("refusal", "max_tokens"):
        raise LLMUnavailable(f"LLM stopped: {resp.stop_reason}")
    raw = next((b.text for b in resp.content if b.type == "text"), "")
    try:
        out = json.loads(raw)
    except json.JSONDecodeError as e:
        raise LLMUnavailable(f"invalid JSON from model: {e}") from e

    notes = list(out.get("notes") or [])
    if truncated:
        notes.append("Document was long; only its beginning and end were sent to the model.")
    data, conf = {}, {}
    for f in FIELDS:
        item = out["fields"].get(f) or {}
        val, c = item.get("value"), CONF.get(item.get("confidence", "none"), 0.0)
        if f == "invoice_date" and val:
            val = parse_date(val)[0]
        if f == "currency" and val:
            val = normalize_currency(val)
        if val is not None and f != "currency" and not _grounded(val, item.get("evidence"), doc.text):
            notes.append(f"{f}: value not found in document text, marked uncertain")
            c = min(c, 0.3)
        if val is None:
            c = 0.0
        data[f], conf[f] = val, c
    items = [LineItem(**li) for li in out.get("line_items") or []]
    if doc.ocr_confidence is not None and doc.ocr_confidence < 60:
        conf = {k: round(v * 0.8, 2) for k, v in conf.items()}
    return ExtractionOutput(data=InvoiceData(**data, line_items=items), confidence=conf, method="llm", model=resp.model, notes=notes)
