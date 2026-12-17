"""Document lifecycle: storage, processing (worker job), corrections, re-validation."""
import hashlib
import logging
import re
import time
import uuid
from datetime import date
from pathlib import Path

from fastapi import UploadFile
from sqlalchemy import delete, select, text, update
from sqlalchemy.orm import Session

from .config import get_settings
from .db import SessionLocal
from .embeddings import chunk_text, get_embedder
from .extraction.pipeline import extract
from .extraction.schema import FIELDS, InvoiceData
from .models import DocStatus, Document, DocumentChunk, DocumentPage, Extraction, ProcessingEvent, ValidationIssue
from .processing.detect import MIME, detect_kind, family
from .processing.router import parse_document
from .processing.types import ProcessingError
from .validation.rules import DuplicateCandidate, duplicate_key, needs_review, validate

log = logging.getLogger(__name__)
SAFE_NAME = re.compile(r"[^\w.\- ()]+")


class UploadRejected(Exception):
    def __init__(self, filename: str, reason: str, status: int = 400):
        super().__init__(reason)
        self.filename, self.reason, self.status = filename, reason, status


def safe_filename(name: str | None) -> str:
    name = Path(name or "upload").name  # strip any path component
    name = SAFE_NAME.sub("_", name).strip(" .") or "upload"
    return name[-200:]


def event(db: Session, doc_id, name: str, detail: dict | None = None, duration_ms: int | None = None):
    db.add(ProcessingEvent(document_id=doc_id, event=name, detail=detail, duration_ms=duration_ms))


async def store_upload(db: Session, up: UploadFile) -> Document:
    """Stream the upload to disk (bounded size), sniff its real type, create the DB row."""
    s = get_settings()
    filename = safe_filename(up.filename)
    doc_id = uuid.uuid4()
    tmp = s.uploads_dir / f"{doc_id}.part"
    sha, size, limit = hashlib.sha256(), 0, s.max_upload_mb * 1024 * 1024
    try:
        with open(tmp, "wb") as f:
            while chunk := await up.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise UploadRejected(filename, f"File exceeds the {s.max_upload_mb} MB limit.", 413)
                sha.update(chunk)
                f.write(chunk)
        try:
            kind = detect_kind(tmp, filename)
        except ProcessingError as e:
            if e.code == "unsupported_type":
                raise UploadRejected(filename, e.message, 415)
            kind = None  # corrupted/empty: accept, record, and fail visibly in processing
        ext = {"jpeg": ".jpg", "tiff": ".tif"}.get(kind, f".{kind}") if kind else Path(filename).suffix.lower()[:8]
        final = s.uploads_dir / f"{doc_id}{ext}"
        tmp.rename(final)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    doc = Document(id=doc_id, filename=filename, file_type=family(kind) if kind else "unknown",
                   mime_type=MIME.get(kind, up.content_type or "application/octet-stream")[:128],
                   size_bytes=size, sha256=sha.hexdigest(), storage_path=str(final), status=DocStatus.QUEUED)
    db.add(doc)
    event(db, doc_id, "uploaded", {"filename": filename, "size_bytes": size, "detected_type": kind})
    db.commit()
    return doc


# --------------------------------------------------------------------------- processing
def _find_duplicates(db: Session, doc: Document, data: InvoiceData) -> list[DuplicateCandidate]:
    out = []
    key = duplicate_key(data)
    if key:
        # Serialise duplicate checks for the same key across workers.
        db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": key})
        rows = db.execute(select(Document).where(Document.duplicate_key == key, Document.id != doc.id)
                          .order_by(Document.created_at).limit(5)).scalars()
        out += [DuplicateCandidate(str(d.id), d.filename, d.invoice_number, d.supplier_name, float(d.total) if d.total is not None else None)
                for d in rows]
    same = db.execute(select(Document).where(Document.sha256 == doc.sha256, Document.id != doc.id,
                                             Document.created_at < doc.created_at).limit(1)).scalars().first()
    if same:
        out.append(DuplicateCandidate(str(same.id), same.filename, same.invoice_number, same.supplier_name, None, same_file=True))
    return out


def _apply_result(db: Session, doc: Document, ext: Extraction, data: InvoiceData, confidence: dict) -> list:
    """Validate, store issues, refresh denormalised columns and status."""
    db.execute(update(Document).where(Document.id == doc.id).values(duplicate_key=None))
    dups = _find_duplicates(db, doc, data)
    issues = validate(data, confidence, dups)
    db.execute(delete(ValidationIssue).where(ValidationIssue.document_id == doc.id))
    for i in issues:
        db.add(ValidationIssue(document_id=doc.id, extraction_id=ext.id, code=i.code, severity=i.severity,
                               field=i.field, message=i.message, details=i.details or None))
    doc.invoice_number = data.invoice_number
    try:
        doc.invoice_date = date.fromisoformat(data.invoice_date) if data.invoice_date else None
    except ValueError:
        doc.invoice_date = None
    doc.supplier_name = (data.supplier_name or None) and data.supplier_name[:512]
    doc.customer_name = (data.customer_name or None) and data.customer_name[:512]
    doc.total = data.total
    doc.currency = data.currency
    doc.duplicate_key = duplicate_key(data)
    doc.needs_review = needs_review(issues)
    doc.status = DocStatus.NEEDS_REVIEW if doc.needs_review else DocStatus.COMPLETED
    return issues


def _new_version(db: Session, doc: Document, **kw) -> Extraction:
    db.execute(update(Extraction).where(Extraction.document_id == doc.id).values(is_current=False))
    last = db.execute(select(Extraction.version).where(Extraction.document_id == doc.id)
                      .order_by(Extraction.version.desc()).limit(1)).scalar()
    ext = Extraction(document_id=doc.id, version=(last or 0) + 1, is_current=True, **kw)
    db.add(ext)
    db.flush()
    return ext


def process_document(doc_id: str, extractor: str | None = None) -> str:
    """The background job. Idempotent: safe to re-run for reprocessing."""
    s = get_settings()
    db = SessionLocal()
    try:
        doc = db.get(Document, uuid.UUID(str(doc_id)))
        if doc is None:
            return "missing"
        doc.status, doc.error = DocStatus.PROCESSING, None
        doc.attempts += 1
        event(db, doc.id, "processing_started", {"attempt": doc.attempts})
        db.commit()
        t0 = time.perf_counter()
        try:
            def progress(done, total):
                event(db, doc.id, "progress", {"pages_done": done, "pages_total": total})
                db.commit()

            parsed = parse_document(Path(doc.storage_path), doc.filename, progress)
            t_parse = int((time.perf_counter() - t0) * 1000)
            db.execute(delete(DocumentPage).where(DocumentPage.document_id == doc.id))
            for p in parsed.pages:
                db.add(DocumentPage(document_id=doc.id, page_no=p.page_no, label=p.label, method=p.method,
                                    text=p.text.replace("\x00", ""), ocr_confidence=p.ocr_confidence))
            doc.page_count, doc.ocr_pages, doc.ocr_confidence = len(parsed.pages), parsed.ocr_pages, parsed.ocr_confidence
            doc.full_text = parsed.text.replace("\x00", "")
            doc.file_type = parsed.file_type
            event(db, doc.id, "parsed", {"pages": len(parsed.pages), "ocr_pages": parsed.ocr_pages,
                                         "ocr_confidence": parsed.ocr_confidence, "warnings": parsed.warnings}, t_parse)

            t1 = time.perf_counter()
            result = extract(parsed, extractor)
            t_ext = int((time.perf_counter() - t1) * 1000)
            ext = _new_version(db, doc, source=result.method, model=result.model, data=result.data.model_dump(),
                               confidence=result.confidence)
            doc.extraction_method = result.method
            if result.llm_error:
                event(db, doc.id, "llm_fallback", {"error": result.llm_error})
            event(db, doc.id, "extracted", {"method": result.method, "model": result.model, "notes": result.notes}, t_ext)

            issues = _apply_result(db, doc, ext, result.data, result.confidence)
            event(db, doc.id, "validated", {"errors": sum(i.severity == "error" for i in issues),
                                            "warnings": sum(i.severity == "warning" for i in issues)})

            t2 = time.perf_counter()
            db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == doc.id))
            emb = get_embedder()
            for p in parsed.pages:
                chunks = chunk_text(p.text, s.chunk_chars)
                for i, (c, v) in enumerate(zip(chunks, emb.embed(chunks))):
                    db.add(DocumentChunk(document_id=doc.id, page_no=p.page_no, chunk_no=i, text=c, embedder=emb.name, embedding=v))
            event(db, doc.id, "indexed", None, int((time.perf_counter() - t2) * 1000))
            doc.processing_ms = int((time.perf_counter() - t0) * 1000)
            event(db, doc.id, "completed", {"status": doc.status}, doc.processing_ms)
            db.commit()
            return doc.status
        except ProcessingError as e:  # bad input: final, not retried
            db.rollback()
            doc = db.get(Document, doc.id)
            doc.status, doc.error = DocStatus.FAILED, f"{e.code}: {e.message}"
            doc.processing_ms = int((time.perf_counter() - t0) * 1000)
            event(db, doc.id, "failed", {"code": e.code, "message": e.message, "retryable": False})
            db.commit()
            return DocStatus.FAILED
        except Exception as e:  # infrastructure / bug: mark failed and let the queue retry
            log.exception("processing failed for %s", doc_id)
            db.rollback()
            doc = db.get(Document, doc.id)
            doc.status, doc.error = DocStatus.FAILED, f"internal_error: {type(e).__name__}: {e}"[:2000]
            event(db, doc.id, "failed", {"code": "internal_error", "message": str(e)[:500], "retryable": True})
            db.commit()
            raise
    finally:
        db.close()


# --------------------------------------------------------------------------- corrections
def apply_correction(db: Session, doc: Document, changes: dict, corrected_by: str | None) -> Extraction:
    current = next((e for e in doc.extractions if e.is_current), None)
    base = dict(current.data) if current else InvoiceData().model_dump()
    conf = dict(current.confidence) if current else {f: 0.0 for f in FIELDS}
    diff = {}
    for k, v in changes.items():
        if base.get(k) != v:
            diff[k] = {"old": base.get(k), "new": v}
            base[k] = v
            if k in conf:
                conf[k] = 1.0  # human-verified
    data = InvoiceData(**base)  # validates types
    ext = _new_version(db, doc, source="manual", model=None, data=data.model_dump(), confidence=conf,
                       corrected_by=corrected_by, changes=diff)
    issues = _apply_result(db, doc, ext, data, conf)
    event(db, doc.id, "corrected", {"fields": sorted(diff), "by": corrected_by, "errors_after": sum(i.severity == "error" for i in issues)})
    db.commit()
    db.refresh(doc)
    return ext
