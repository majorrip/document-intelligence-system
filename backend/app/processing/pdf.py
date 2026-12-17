"""Digital PDF text extraction with per-page OCR fallback for scanned pages.

Pages are streamed (never all rendered at once) and OCR runs in a thread pool, so a
1,000-page PDF stays within bounded memory.
"""
import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pymupdf

from ..config import get_settings
from .layout import words_to_lines
from .ocr import ocr_bytes
from .types import Page, ParsedDocument, ProcessingError

log = logging.getLogger(__name__)


def parse_pdf(path: Path, progress=None) -> ParsedDocument:
    s = get_settings()
    try:
        doc = pymupdf.open(path)
    except Exception as e:  # pymupdf raises FileDataError / RuntimeError on corrupt files
        raise ProcessingError("corrupted_file", f"Could not open PDF: {e}") from e
    with doc:
        if doc.needs_pass:
            raise ProcessingError("encrypted_pdf", "PDF is password-protected.")
        n = doc.page_count
        if n == 0:
            raise ProcessingError("empty_file", "PDF has no pages.")
        if n > s.max_pdf_pages:
            raise ProcessingError("too_many_pages", f"PDF has {n} pages; limit is {s.max_pdf_pages}.")

        pages: dict[int, Page] = {}
        warnings: list[str] = []
        pending: list[tuple[int, object]] = []
        batch = max(2, s.ocr_workers * 2)

        def flush(pool):
            for page_no, fut in pending:
                try:
                    text, conf = fut.result()
                    pages[page_no] = Page(page_no, text, "ocr", ocr_confidence=conf)
                except Exception as e:  # one bad page must not fail the document
                    warnings.append(f"OCR failed on page {page_no}: {e}")
                    pages[page_no] = Page(page_no, "", "ocr", ocr_confidence=0.0)
            pending.clear()

        with ThreadPoolExecutor(max_workers=s.ocr_workers) as pool:
            for i in range(n):
                try:
                    page = doc.load_page(i)
                    text = words_to_lines([w[:5] for w in page.get_text("words")]).strip()
                except Exception as e:
                    warnings.append(f"Page {i + 1} unreadable: {e}")
                    pages[i + 1] = Page(i + 1, "", "text")
                    continue
                if len(text) >= s.min_text_chars_per_page:
                    pages[i + 1] = Page(i + 1, text, "text")
                else:
                    pix = page.get_pixmap(dpi=s.ocr_dpi, colorspace=pymupdf.csGRAY)
                    pending.append((i + 1, pool.submit(ocr_bytes, pix.tobytes("png"))))
                    if len(pending) >= batch:
                        flush(pool)
                if progress and (i + 1) % 25 == 0:
                    progress(i + 1, n)
            flush(pool)

    ordered = [pages[k] for k in sorted(pages)]
    if not any(p.text.strip() for p in ordered):
        warnings.append("No text could be extracted from any page.")
    return ParsedDocument("pdf", ordered, warnings=warnings)
