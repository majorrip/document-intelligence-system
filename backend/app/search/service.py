"""Keyword (Postgres full-text), semantic (pgvector) and hybrid (RRF) search."""
from dataclasses import dataclass
from datetime import date

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.orm import Session

from ..embeddings import get_embedder
from ..models import Document, DocumentChunk


@dataclass
class Filters:
    status: str | None = None
    supplier: str | None = None
    customer: str | None = None
    currency: str | None = None
    file_type: str | None = None
    needs_review: bool | None = None
    date_from: date | None = None
    date_to: date | None = None
    min_total: float | None = None
    max_total: float | None = None
    invoice_number: str | None = None


def apply_filters(stmt, f: Filters):
    conds = []
    if f.status:
        conds.append(Document.status == f.status)
    if f.supplier:
        conds.append(Document.supplier_name.ilike(f"%{_esc(f.supplier)}%", escape="\\"))
    if f.customer:
        conds.append(Document.customer_name.ilike(f"%{_esc(f.customer)}%", escape="\\"))
    if f.invoice_number:
        conds.append(Document.invoice_number.ilike(f"%{_esc(f.invoice_number)}%", escape="\\"))
    if f.currency:
        conds.append(Document.currency == f.currency.upper())
    if f.file_type:
        conds.append(Document.file_type == f.file_type)
    if f.needs_review is not None:
        conds.append(Document.needs_review.is_(f.needs_review))
    if f.date_from:
        conds.append(Document.invoice_date >= f.date_from)
    if f.date_to:
        conds.append(Document.invoice_date <= f.date_to)
    if f.min_total is not None:
        conds.append(Document.total >= f.min_total)
    if f.max_total is not None:
        conds.append(Document.total <= f.max_total)
    return stmt.where(and_(*conds)) if conds else stmt


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def keyword_search(db: Session, q: str, f: Filters, limit: int) -> list[tuple[Document, float, str]]:
    tsq_en = func.websearch_to_tsquery("english", q)
    tsq_simple = func.websearch_to_tsquery("simple", q)
    rank = func.ts_rank_cd(Document.search_tsv, tsq_en) + func.ts_rank_cd(Document.search_tsv, tsq_simple)
    snippet = func.ts_headline("english", func.coalesce(func.left(Document.full_text, 20000), ""), tsq_en,
                               "MaxFragments=2, MaxWords=18, MinWords=6, StartSel=<<, StopSel=>>")
    like = f"%{_esc(q)}%"
    stmt = select(Document, rank.label("rank"), snippet.label("snippet")).where(
        or_(Document.search_tsv.op("@@")(tsq_en), Document.search_tsv.op("@@")(tsq_simple),
            Document.invoice_number.ilike(like, escape="\\"), Document.supplier_name.ilike(like, escape="\\"),
            Document.filename.ilike(like, escape="\\")))
    stmt = apply_filters(stmt, f).order_by(text("rank DESC"), Document.created_at.desc()).limit(limit)
    return [(d, float(r or 0), s or "") for d, r, s in db.execute(stmt).all()]


MIN_SIMILARITY = 0.15  # below this a chunk is unrelated noise (tuned for the hashed embedder)


def semantic_search(db: Session, q: str, f: Filters, limit: int, min_similarity: float = MIN_SIMILARITY) -> list[tuple[Document, float, str]]:
    emb = get_embedder()
    vec = emb.embed([q])[0]
    dist = DocumentChunk.embedding.cosine_distance(vec)
    # 1) nearest chunks via the HNSW index, 2) best chunk per document, 3) filters + ranking.
    nearest = (select(DocumentChunk.document_id, DocumentChunk.text, dist.label("dist"))
               .where(DocumentChunk.embedder == emb.name).order_by(dist).limit(max(200, limit * 20)).subquery())
    per_doc = (select(nearest.c.document_id, nearest.c.text, nearest.c.dist)
               .distinct(nearest.c.document_id).order_by(nearest.c.document_id, nearest.c.dist).subquery())
    stmt = (select(Document, per_doc.c.dist, per_doc.c.text).join(per_doc, per_doc.c.document_id == Document.id)
            .where(per_doc.c.dist <= 1 - min_similarity))
    stmt = apply_filters(stmt, f).order_by(per_doc.c.dist).limit(limit)
    return [(d, round(1 - float(dd), 4), t[:300]) for d, dd, t in db.execute(stmt).all()]


def hybrid_search(db: Session, q: str, f: Filters, limit: int) -> list[tuple[Document, float, str]]:
    """Reciprocal-rank fusion of keyword and semantic results."""
    kw = keyword_search(db, q, f, limit * 2)
    sem = semantic_search(db, q, f, limit * 2)
    scores: dict = {}
    docs: dict = {}
    snippets: dict = {}
    for results in (kw, sem):
        for rank, (d, _, snip) in enumerate(results):
            scores[d.id] = scores.get(d.id, 0.0) + 1.0 / (60 + rank)
            docs[d.id] = d
            snippets.setdefault(d.id, snip)
    order = sorted(scores, key=scores.get, reverse=True)[:limit]
    return [(docs[i], round(scores[i], 5), snippets[i]) for i in order]
