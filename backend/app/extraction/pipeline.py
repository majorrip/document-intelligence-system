import logging

from ..config import get_settings
from ..processing.types import ParsedDocument
from .heuristic import extract_heuristic
from .llm import LLMUnavailable, extract_llm
from .schema import ExtractionOutput

log = logging.getLogger(__name__)


def extract(doc: ParsedDocument, mode: str | None = None) -> ExtractionOutput:
    """mode: auto (LLM if configured, heuristic otherwise) | llm | heuristic."""
    s = get_settings()
    mode = mode or s.extractor
    if mode == "heuristic" or (mode == "auto" and not s.llm_enabled):
        return extract_heuristic(doc)
    if mode == "auto" and doc.tables:
        # Spreadsheets already carry structure; the deterministic parser is exact there.
        out = extract_heuristic(doc)
        if out.data.invoice_number and out.data.total is not None:
            return out
    try:
        return extract_llm(doc)
    except LLMUnavailable as e:
        if mode == "llm":
            raise
        log.error("LLM extraction failed, falling back to heuristic extractor: %s", e)
        out = extract_heuristic(doc)
        out.llm_error = str(e)[:1000]
        out.notes.append(f"LLM unavailable ({e}); used heuristic extractor.")
        return out
