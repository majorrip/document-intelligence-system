import uuid
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ..config import get_settings
from ..db import get_db
from ..extraction.schema import LineItem
from ..jobs import enqueue_processing, queue_stats
from ..models import DocStatus, Document, ProcessingEvent
from ..search.service import Filters, apply_filters, hybrid_search, keyword_search, semantic_search
from ..services import UploadRejected, apply_correction, event, store_upload
from . import schemas as S
from .security import require_api_key, upload_limiter

router = APIRouter(prefix="/api", dependencies=[Depends(require_api_key)])


def _get(db: Session, doc_id: uuid.UUID) -> Document:
    doc = db.get(Document, doc_id, options=[selectinload(Document.extractions), selectinload(Document.issues)])
    if not doc:
        raise HTTPException(404, "Document not found")
    return doc


def _current(doc: Document):
    return next((e for e in doc.extractions if e.is_current), None)


def _detail(doc: Document) -> S.DocumentDetail:
    out = S.DocumentDetail.model_validate(doc)
    ext = _current(doc)
    out.extraction = S.ExtractionOut.model_validate(ext) if ext else None
    out.issues = [S.IssueOut.model_validate(i) for i in sorted(doc.issues, key=lambda i: (i.severity != "error", i.id))]
    return out


@router.post("/documents", response_model=S.UploadResponse, status_code=status.HTTP_202_ACCEPTED,
             dependencies=[Depends(upload_limiter)], summary="Upload one or more documents for processing")
async def upload(files: list[UploadFile] = File(...), db: Session = Depends(get_db)):
    s = get_settings()
    if len(files) > s.max_files_per_request:
        raise HTTPException(413, f"At most {s.max_files_per_request} files per request")
    accepted, rejected = [], []
    for up in files:
        try:
            doc = await store_upload(db, up)
        except UploadRejected as e:
            rejected.append(S.UploadRejectedOut(filename=e.filename, reason=e.reason))
            continue
        job_id = enqueue_processing(str(doc.id))
        db.refresh(doc)
        accepted.append(S.UploadAccepted(id=doc.id, filename=doc.filename, status=doc.status, job_id=job_id))
    if not accepted and rejected:
        raise HTTPException(415 if all("Unsupported" in r.reason for r in rejected) else 400,
                            detail=[r.model_dump() for r in rejected])
    return S.UploadResponse(accepted=accepted, rejected=rejected)


@router.get("/documents", response_model=S.Page, summary="List documents with filters")
def list_documents(
    status_: str | None = Query(None, alias="status"), supplier: str | None = None, customer: str | None = None,
    currency: str | None = None, file_type: str | None = None, needs_review: bool | None = None,
    invoice_number: str | None = None, date_from: date | None = None, date_to: date | None = None,
    min_total: float | None = None, max_total: float | None = None,
    sort: Literal["created_at", "invoice_date", "total", "supplier_name"] = "created_at", order: Literal["asc", "desc"] = "desc",
    limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), db: Session = Depends(get_db),
):
    if status_ and status_ not in DocStatus.ALL:
        raise HTTPException(422, f"status must be one of {DocStatus.ALL}")
    f = Filters(status_, supplier, customer, currency, file_type, needs_review, date_from, date_to, min_total, max_total, invoice_number)
    total = db.execute(apply_filters(select(func.count(Document.id)), f)).scalar_one()
    col = getattr(Document, sort)
    stmt = apply_filters(select(Document), f).order_by(col.desc().nulls_last() if order == "desc" else col.asc().nulls_last())
    items = db.execute(stmt.limit(limit).offset(offset)).scalars().all()
    return S.Page(total=total, limit=limit, offset=offset, items=[S.DocumentSummary.model_validate(d) for d in items])


@router.get("/documents/{doc_id}", response_model=S.DocumentDetail, summary="Document metadata, current extraction and issues")
def get_document(doc_id: uuid.UUID, db: Session = Depends(get_db)):
    return _detail(_get(db, doc_id))


@router.get("/documents/{doc_id}/status", response_model=S.StatusOut, summary="Processing status")
def get_status(doc_id: uuid.UUID, db: Session = Depends(get_db)):
    doc = db.get(Document, doc_id)
    if not doc:
        raise HTTPException(404, "Document not found")
    progress = None
    if doc.status == DocStatus.PROCESSING:
        last = db.execute(select(ProcessingEvent).where(ProcessingEvent.document_id == doc_id, ProcessingEvent.event == "progress")
                          .order_by(ProcessingEvent.id.desc()).limit(1)).scalars().first()
        progress = last.detail if last else None
    return S.StatusOut(id=doc.id, status=doc.status, error=doc.error, attempts=doc.attempts, progress=progress, processing_ms=doc.processing_ms)


@router.get("/documents/{doc_id}/result", response_model=S.ResultOut, summary="Structured JSON result")
def get_result(doc_id: uuid.UUID, db: Session = Depends(get_db)):
    doc = _get(db, doc_id)
    ext = _current(doc)
    out = S.ResultOut(document_id=doc.id, status=doc.status, needs_review=doc.needs_review,
                      extraction_version=ext.version if ext else None, method=ext.source if ext else None,
                      validation=[S.IssueOut.model_validate(i) for i in doc.issues])
    if ext:
        for k, v in ext.data.items():
            setattr(out, k, [LineItem(**li) for li in v] if k == "line_items" else v)
        out.confidence = ext.confidence
        thr = get_settings().review_confidence_threshold
        out.uncertain_fields = sorted(k for k, c in ext.confidence.items() if c < thr)
    return out


@router.get("/documents/{doc_id}/pages", response_model=list[S.PageOut], summary="Extracted text per page/sheet")
def get_pages(doc_id: uuid.UUID, db: Session = Depends(get_db),
              offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=500)):
    doc = db.get(Document, doc_id, options=[selectinload(Document.pages)])
    if not doc:
        raise HTTPException(404, "Document not found")
    return [S.PageOut.model_validate(p) for p in doc.pages[offset:offset + limit]]


@router.get("/documents/{doc_id}/history", summary="Processing events and extraction versions")
def get_history(doc_id: uuid.UUID, db: Session = Depends(get_db)):
    doc = db.get(Document, doc_id, options=[selectinload(Document.events), selectinload(Document.extractions)])
    if not doc:
        raise HTTPException(404, "Document not found")
    return {"events": [S.EventOut.model_validate(e) for e in doc.events],
            "extractions": [S.ExtractionOut.model_validate(e) for e in doc.extractions]}


@router.get("/documents/{doc_id}/file", summary="Download the original file")
def get_file(doc_id: uuid.UUID, db: Session = Depends(get_db)):
    doc = db.get(Document, doc_id)
    if not doc:
        raise HTTPException(404, "Document not found")
    return FileResponse(doc.storage_path, media_type=doc.mime_type, filename=doc.filename,
                        headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"})


@router.patch("/documents/{doc_id}/extraction", response_model=S.DocumentDetail, summary="Manually correct extracted values")
def correct(doc_id: uuid.UUID, body: S.CorrectionIn, db: Session = Depends(get_db)):
    doc = _get(db, doc_id)
    if doc.status in (DocStatus.QUEUED, DocStatus.PROCESSING):
        raise HTTPException(409, "Document is still being processed")
    changes = body.model_dump(exclude_unset=True)
    by = changes.pop("corrected_by", None)
    if not changes:
        raise HTTPException(422, "No fields to change")
    if "invoice_date" in changes and changes["invoice_date"] is not None:
        changes["invoice_date"] = changes["invoice_date"].isoformat()
    if "currency" in changes and changes["currency"]:
        changes["currency"] = changes["currency"].upper()
    apply_correction(db, doc, changes, by)
    return _detail(_get(db, doc_id))


@router.post("/documents/{doc_id}/reprocess", response_model=S.ReprocessOut, status_code=202, summary="Re-run processing")
def reprocess(doc_id: uuid.UUID, extractor: Literal["auto", "llm", "heuristic"] | None = None, db: Session = Depends(get_db)):
    doc = db.get(Document, doc_id)
    if not doc:
        raise HTTPException(404, "Document not found")
    if doc.status == DocStatus.PROCESSING:
        raise HTTPException(409, "Document is already processing")
    doc.status, doc.error = DocStatus.QUEUED, None
    event(db, doc.id, "reprocess_requested", {"extractor": extractor})
    db.commit()
    enqueue_processing(str(doc.id), extractor)
    return S.ReprocessOut(requeued=[doc.id])


@router.post("/jobs/reprocess-failed", response_model=S.ReprocessOut, status_code=202, summary="Re-queue every failed document")
def reprocess_failed(limit: int = Query(500, ge=1, le=5000), db: Session = Depends(get_db)):
    docs = db.execute(select(Document).where(Document.status == DocStatus.FAILED).limit(limit)).scalars().all()
    for d in docs:
        d.status, d.error = DocStatus.QUEUED, None
        event(db, d.id, "reprocess_requested", {"bulk": True})
    db.commit()
    for d in docs:
        enqueue_processing(str(d.id))
    return S.ReprocessOut(requeued=[d.id for d in docs])


@router.get("/search", response_model=S.SearchResponse, summary="Keyword, semantic or hybrid search with filters")
def search(
    q: str = Query(..., min_length=1, max_length=500), mode: Literal["keyword", "semantic", "hybrid"] = "hybrid",
    status_: str | None = Query(None, alias="status"), supplier: str | None = None, customer: str | None = None,
    currency: str | None = None, file_type: str | None = None, needs_review: bool | None = None,
    date_from: date | None = None, date_to: date | None = None, min_total: float | None = None, max_total: float | None = None,
    limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db),
):
    f = Filters(status_, supplier, customer, currency, file_type, needs_review, date_from, date_to, min_total, max_total)
    fn = {"keyword": keyword_search, "semantic": semantic_search, "hybrid": hybrid_search}[mode]
    hits = fn(db, q, f, limit)
    return S.SearchResponse(query=q, mode=mode, count=len(hits),
                            results=[S.SearchHit(document=S.DocumentSummary.model_validate(d), score=sc, snippet=sn) for d, sc, sn in hits])


@router.get("/stats", response_model=S.Stats, summary="Dashboard counters")
def stats(db: Session = Depends(get_db)):
    by = dict(db.execute(select(Document.status, func.count()).group_by(Document.status)).all())
    avg = db.execute(select(func.avg(Document.processing_ms)).where(Document.processing_ms.isnot(None))).scalar()
    review = db.execute(select(func.count()).where(Document.needs_review.is_(True))).scalar()
    return S.Stats(documents=sum(by.values()), by_status=by, needs_review=review or 0,
                   avg_processing_ms=round(float(avg), 1) if avg else None, queue=queue_stats())
