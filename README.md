# Document Intelligence System

Upload invoices, receipts, scanned PDFs, photos and spreadsheets; get validated, structured,
searchable invoice data back through a REST API and a review UI.

Built for the Care Guide AI Engineer assessment. Measured results are in
[EVALUATION.md](EVALUATION.md); AI use is disclosed in [docs/AI_DISCLOSURE.md](docs/AI_DISCLOSURE.md).

| Dashboard | Review and correct | Search |
|---|---|---|
| ![](docs/screenshots/dashboard.png) | ![](docs/screenshots/review.png) | ![](docs/screenshots/search.png) |

## What it does

| Requirement | Implementation |
|---|---|
| **1. Document processing** | PDF (text layer via PyMuPDF, **per-page OCR fallback** for scanned pages, streamed page by page, parallel OCR), JPG/PNG/TIFF incl. multi-page TIFF (OpenCV clean-up: EXIF rotation, upscaling of low-res photos, denoise, lighting normalisation, binarisation, projection-profile deskew → Tesseract), XLSX/XLS/CSV (every sheet; CSV encoding and delimiter sniffing; form-style and flat-export layouts). File type is detected from **content (magic bytes)**, not the extension. Corrupted, empty, encrypted or oversized files fail with a clear reason. |
| **2. AI extraction** | Claude (`claude-haiku-5-5`) with a **JSON-schema-constrained structured output**: every field is nullable, carries a confidence and the verbatim evidence snippet. A **grounding check** marks any value that does not appear in the document text as uncertain (confidence ≤ 0.3) instead of trusting it. Without an API key, or if the API fails, a deterministic layout-aware extractor runs instead. Missing values stay `null`; nothing is computed or guessed. |
| **3. Validation** | Required fields, numeric sanity, `qty × unit price = amount`, `Σ line items = subtotal`, `subtotal + tax = total` (with rounding tolerance), implausible tax rate, future/ancient dates, unknown currency, low-confidence fields, **duplicate invoices** (same normalised supplier + invoice number, serialised with a Postgres advisory lock) and duplicate files (sha256). Any error or uncertainty → `needs_review`. |
| **4. Backend API** | FastAPI: upload (multi-file, streamed, size-limited), status with page progress, structured result, pages, history, original file, manual corrections, reprocess one, reprocess all failed, search, stats. OCR and AI run in **Redis + RQ background workers** with retries and back-off. OpenAPI docs at `/docs`. |
| **5. Database & search** | PostgreSQL 16 + pgvector: documents, per-page text, **versioned extractions** (model output and every manual correction, with a field-level diff), validation issues, append-only processing events, text chunks with embeddings. **Keyword** search (weighted `tsvector`, GIN), **semantic** search (HNSW cosine), **hybrid** (reciprocal-rank fusion), plus filters on status, supplier, customer, currency, type, date range and amount range. |
| **6. Frontend** | Next.js 16: drag-and-drop multi-upload, live progress, documents table with filters, review page (validation issues, editable fields with confidence, editable line items, extracted text per page, history, JSON), search page. |
| **7. Tests & evaluation** | 89 pytest tests across processing, OCR, spreadsheets, extraction, validation, API and failure cases. Labelled dataset generator, held-out set with unseen layouts, evaluation and large-document benchmark scripts with committed results. |

## Architecture

![Architecture](docs/architecture.png)

Source: [docs/architecture.mmd](docs/architecture.mmd). Database schema (ER diagram):
[docs/schema.png](docs/schema.png) / [docs/schema.mmd](docs/schema.mmd); tables are defined in
[backend/app/models.py](backend/app/models.py).

**Request flow.** The API streams the upload to disk (rejecting it past the size limit), sniffs the
real type, stores a `documents` row and enqueues a job, then answers `202` at once. A worker
parses the file, extracts, validates, indexes and writes everything in one transaction, appending
`processing_events` at each step. The UI polls `GET /api/documents` while anything is in flight.
Reprocessing and corrections create a new `extractions` version, so nothing is overwritten.

**Why these choices**

* **FastAPI + RQ** instead of NestJS + BullMQ (both suggested): the OCR, PDF and spreadsheet tooling
  is Python, so one language end to end avoids a cross-language job boundary. RQ is a small,
  well-understood Redis queue; workers scale horizontally (`docker compose up --scale worker=N`).
* **PostgreSQL + pgvector** as the single store, instead of Postgres plus a separate vector DB:
  metadata, JSON results, full-text and vectors live in one transactional database, so search
  can join vectors with filters and there is one system to back up and secure.
* **Tesseract** over PaddleOCR: CPU-only, small image, fast, good on printed invoices once the
  image is cleaned; per-page parallelism gives throughput.
* **LLM + deterministic fallback:** the LLM handles layout variety; the fallback keeps the
  system working offline and makes CI deterministic. Spreadsheets with clear structure skip the
  LLM entirely (exact and free).

## Run it

### Docker (recommended)

```bash
cp .env.example .env          # optionally set ANTHROPIC_API_KEY and API_KEY
docker compose up --build
```

* UI: http://localhost:3000
* API + interactive docs: http://localhost:8000/docs
* Services: `postgres` (pgvector), `redis`, `api`, `worker` ×2, `frontend`.

Try it with the labelled samples: `python scripts/generate_dataset.py` (needs the dev
requirements), then drag files from `eval/dataset/` onto the UI. A copy is already committed.

### Local development

Requirements: Python 3.12, Node 22, PostgreSQL 16 with pgvector, Redis, Tesseract 5.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements-dev.txt
createdb docintel                                  # pgvector extension is created on start-up
cd backend
uvicorn app.main:app --reload --port 8000          # API
python -m app.worker                               # worker (another terminal)
cd ../frontend && npm install && npm run dev       # UI on :3000 (API_URL=http://localhost:8000)
```

Set `SYNC_PROCESSING=true` to run jobs inline without Redis.

### Tests and evaluation

```bash
cd backend && pytest -q                            # needs a reachable Postgres (TEST_DATABASE_URL)
python eval/evaluate.py --extractor heuristic      # or --extractor llm with ANTHROPIC_API_KEY
python eval/benchmark.py
```

## API

All routes are under `/api` and require `X-API-Key` when `API_KEY` is set.

| Method | Path | Purpose |
|---|---|---|
| POST | `/documents` | Upload 1–50 files (multipart field `files`). `202` with accepted ids and per-file rejections |
| GET | `/documents` | List, filter (`status`, `supplier`, `customer`, `currency`, `file_type`, `needs_review`, `invoice_number`, `date_from/to`, `min/max_total`), sort, paginate |
| GET | `/documents/{id}` | Metadata, current extraction, validation issues |
| GET | `/documents/{id}/status` | Status, attempts, page progress for long PDFs |
| GET | `/documents/{id}/result` | The structured JSON result (below) |
| GET | `/documents/{id}/pages` | Extracted text per page or sheet, with method and OCR confidence |
| GET | `/documents/{id}/history` | Processing events and all extraction versions |
| GET | `/documents/{id}/file` | Original file (sandboxed CSP, `nosniff`) |
| PATCH | `/documents/{id}/extraction` | Manual correction of any fields / line items → new version, re-validated |
| POST | `/documents/{id}/reprocess` | Re-run processing (optionally `?extractor=llm|heuristic`) |
| POST | `/jobs/reprocess-failed` | Re-queue every failed document |
| GET | `/search?q=&mode=keyword|semantic|hybrid` | Search with the same filters as the list |
| GET | `/stats` | Counts by status, review queue size, average processing time, queue health |

Example result (`GET /api/documents/{id}/result`):

```json
{
  "document_id": "6f0c…", "status": "needs_review", "needs_review": true,
  "extraction_version": 1, "method": "heuristic",
  "invoice_number": "CG-1161-A", "invoice_date": "2026-03-14",
  "supplier_name": "Contoso Cleaning Services", "customer_name": "Hillview Elderly Care",
  "subtotal": 17945.56, "tax": 1794.56, "total": 19790.12, "currency": "GBP",
  "line_items": [{"description": "Staff training session", "quantity": 25, "unit_price": 404.17, "amount": 10104.25}, "…"],
  "confidence": {"invoice_number": 0.9, "total": 0.9, "supplier_name": 0.6, "…": "…"},
  "uncertain_fields": [],
  "validation": [{"code": "total_mismatch", "severity": "error", "field": "total",
                  "message": "Subtotal 17945.56 + tax 1794.56 = 19740.12, but total is 19790.12.", "details": {"expected": 19740.12, "actual": 19790.12}}]
}
```

## Security

* Optional API key (`X-API-Key`, constant-time compare). The browser never sees it: the Next.js
  server proxies `/api/*` and adds the key server-side.
* Uploads: streamed with a hard size cap, max files per request, type detected from content,
  filenames sanitised and never used as storage paths (stored as `<uuid>.<ext>` outside any web
  root), decompression-bomb guard for images, page cap for PDFs, row cap for sheets.
* Downloads served with `Content-Security-Policy: sandbox` and `nosniff`, so an uploaded file
  cannot run script in the app's origin.
* All SQL through SQLAlchemy with bound parameters; `LIKE` input escaped.
* Prompt-injection hardening: document text is wrapped as data, the system prompt tells the
  model to ignore instructions inside it, output is schema-constrained, and values are
  cross-checked against the source text.
* Upload rate limit per IP; strict CORS; security headers on API and UI; generic 500 responses
  (no stack traces); containers run as a non-root user.
* Embeddings run locally, so document text is sent nowhere except the Anthropic API, and only
  when an API key is configured.

For production I would add: auth with users/roles (OIDC) instead of one shared key, TLS at the
edge, object storage (S3) with encryption at rest and signed URLs, antivirus scanning of
uploads, a gateway- or Redis-backed rate limiter, Alembic migrations, and per-tenant isolation.

## Scalability and reliability

* The API does no heavy work; throughput scales with the number of workers.
* Long PDFs are streamed page by page and OCR'd in a bounded thread pool (single-threaded
  Tesseract per page, per-page timeout); a 1,000-page digital PDF processes in about 2 seconds.
* Jobs are idempotent (re-running replaces pages, issues and chunks and adds a new extraction
  version). Infrastructure errors are retried with back-off (15 s, 60 s); bad input fails once with
  a clear reason. Failed documents can be re-queued one by one or in bulk.
* Every step is logged as a `processing_events` row with its duration, for auditing and debugging.

## Limitations (honest list)

* **Measured accuracy is for the deterministic extractor, not Claude.** All numbers in
  [EVALUATION.md](EVALUATION.md) come from `--extractor heuristic`, because no API key was available
  where the evaluation was run. The Claude path is covered by unit tests with a mocked API. To
  measure it: `ANTHROPIC_API_KEY=... python eval/evaluate.py --extractor llm --out eval/results_llm`.
* **Default model is Claude Haiku 5.5 (`claude-haiku-5-5`, effort `low`), chosen for lowest API
  cost.** Its accuracy on hard scans and unusual layouts is not yet measured against larger models;
  set `ANTHROPIC_MODEL=claude-sonnet-5-5` if Haiku is not accurate enough.
* **Schema-limit bug, now fixed.** The first version's structured-output schema had 20 nullable
  parameters, above the API's limit of 16, so every Claude call was rejected and the app fell back
  to the heuristic extractor without visible notice. Fixed in PR #1 (12 nullable parameters, guarded
  by a test). Fallbacks are now logged as errors and recorded as an `llm_fallback` event in the
  document history.
* **The labelled dataset is synthetic** (`scripts/generate_dataset.py`): 30 documents plus a 16-document
  held-out set with unseen layouts. Real supplier invoices are more varied, so expect lower accuracy
  on them; a few hundred real, labelled invoices would be the next step.
* **The live demo at [atifkarim.xyz/document-intelligence](https://atifkarim.xyz/document-intelligence/)
  is a lightweight version.** It sends a document straight to Claude (Haiku) through a small,
  rate-limited PHP endpoint so reviewers can try extraction in the browser. It does not run this
  repository's full pipeline (Tesseract OCR, Redis workers, PostgreSQL, validation history, search).
  Run the Docker setup above for the complete system.
* One document is treated as one invoice. A PDF containing many invoices would need splitting
  (detect invoice boundaries per page, then extract per segment).
* For very long documents only the first and last parts are sent to the LLM (header and
  totals); line items in the middle of a 1,000-page invoice come from the deterministic parser.
* The hashed n-gram embedding fallback finds fuzzy and partial matches but not synonyms; the
  neural model (bge-small via fastembed, the Docker default) does.
* OCR is English (`OCR_LANG`); Bangla invoices would need `tesseract-ocr-ben`.
* The frontend Docker image was not built in the original build environment (its `next build`
  passes, and CI builds it); the API image was built and smoke-tested.

## Repository layout

```
backend/app/
  processing/   detect.py (magic bytes) · pdf.py · images.py · ocr.py · spreadsheet.py · layout.py
  extraction/   llm.py (Claude) · heuristic.py · normalize.py · schema.py · pipeline.py
  validation/   rules.py
  search/       service.py (keyword / semantic / hybrid)
  api/          routes.py · schemas.py · security.py
  services.py   upload storage, worker job, corrections        jobs.py / worker.py   RQ
  models.py     database schema                                embeddings.py
backend/prompts/extraction_system.md     the system prompt used for extraction
backend/tests/                           pytest suite
frontend/                                Next.js app (app/, components/, lib/api.ts)
scripts/generate_dataset.py              labelled dataset generator
eval/                                    evaluate.py, benchmark.py, datasets, results
docs/                                    architecture & schema diagrams, screenshots, AI disclosure, walkthrough script
```
