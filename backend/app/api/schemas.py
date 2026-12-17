from datetime import date, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from ..extraction.schema import LineItem


class DocumentSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    filename: str
    file_type: str
    size_bytes: int
    status: str
    needs_review: bool
    error: str | None
    attempts: int
    page_count: int | None
    ocr_pages: int | None
    ocr_confidence: float | None
    extraction_method: str | None
    processing_ms: int | None
    invoice_number: str | None
    invoice_date: date | None
    supplier_name: str | None
    customer_name: str | None
    total: float | None
    currency: str | None
    created_at: datetime
    updated_at: datetime


class IssueOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    code: str
    severity: str
    field: str | None
    message: str
    details: dict | None


class ExtractionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    version: int
    source: str
    model: str | None
    data: dict
    confidence: dict
    is_current: bool
    corrected_by: str | None
    changes: dict | None
    created_at: datetime


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    event: str
    detail: dict | None
    duration_ms: int | None
    created_at: datetime


class DocumentDetail(DocumentSummary):
    extraction: ExtractionOut | None = None
    issues: list[IssueOut] = []


class UploadAccepted(BaseModel):
    id: UUID
    filename: str
    status: str
    job_id: str | None = None


class UploadRejectedOut(BaseModel):
    filename: str
    reason: str


class UploadResponse(BaseModel):
    accepted: list[UploadAccepted]
    rejected: list[UploadRejectedOut]


class StatusOut(BaseModel):
    id: UUID
    status: str
    error: str | None
    attempts: int
    progress: dict | None = None
    processing_ms: int | None


class ResultOut(BaseModel):
    """The structured JSON output for one document."""
    document_id: UUID
    status: str
    needs_review: bool
    extraction_version: int | None
    method: str | None
    invoice_number: str | None = None
    invoice_date: str | None = None
    supplier_name: str | None = None
    customer_name: str | None = None
    subtotal: float | None = None
    tax: float | None = None
    total: float | None = None
    currency: str | None = None
    line_items: list[LineItem] = []
    confidence: dict[str, float] = {}
    uncertain_fields: list[str] = []
    validation: list[IssueOut] = []


class CorrectionIn(BaseModel):
    """Only the fields to change. Send null to clear a field."""
    model_config = ConfigDict(extra="forbid")
    invoice_number: str | None = Field(None, max_length=128)
    invoice_date: date | None = None
    supplier_name: str | None = Field(None, max_length=512)
    customer_name: str | None = Field(None, max_length=512)
    subtotal: float | None = None
    tax: float | None = None
    total: float | None = None
    currency: str | None = Field(None, max_length=8)
    line_items: list[LineItem] | None = None
    corrected_by: str | None = Field(None, max_length=128)


class PageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    page_no: int
    label: str | None
    method: str
    ocr_confidence: float | None
    text: str


class SearchHit(BaseModel):
    document: DocumentSummary
    score: float
    snippet: str


class SearchResponse(BaseModel):
    query: str
    mode: str
    count: int
    results: list[SearchHit]


class Page(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[DocumentSummary]


class ReprocessOut(BaseModel):
    requeued: list[UUID]


class Stats(BaseModel):
    documents: int
    by_status: dict[str, int]
    needs_review: int
    avg_processing_ms: float | None
    queue: dict[str, Any]
