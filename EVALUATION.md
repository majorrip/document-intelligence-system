# Evaluation report

All numbers below were **measured** by running the scripts in `eval/` on 17 Dec 2026, on a
Linux x86_64 container with 4 CPUs and Python 3.12. The raw outputs are committed next to
this report (`eval/results*/`), so every figure can be checked or re-run.

```bash
python scripts/generate_dataset.py --out eval/dataset               # labelled set (30 files)
python scripts/generate_dataset.py --holdout --seed 99 --out eval/holdout   # held-out set (16 files)
python eval/evaluate.py --dataset eval/dataset --out eval/results --extractor heuristic
python eval/evaluate.py --dataset eval/holdout --out eval/results_holdout --extractor heuristic
python eval/benchmark.py --out eval/results                          # 1,000-page PDF + 50-page scan
cd backend && pytest -q                                              # 89 automated tests
```

`evaluate.py` calls the same `parse_document → extract → validate` code that the worker runs.

## Read this first: what was and was not measured

* **Two extractors were measured.** Sections 1 to 5 measure the deterministic (heuristic)
  extractor run in-process, because no Anthropic API key was available in the build environment.
  Claude (Haiku 5.5) was then measured separately through the live web demo, which holds the key
  (section 1b). The demo skips this repository's local OCR, image clean-up and duplicate check, so
  1b measures Claude's extraction on the same files, not the full pipeline.
* **The dataset is synthetic.** `scripts/generate_dataset.py` renders invoices with known ground
  truth: digital PDFs in 4 layouts, scanned PDFs, phone-photo style JPG/PNG/TIFF (rotation, noise,
  uneven light, blur, low resolution), XLSX (one- and two-sheet), legacy XLS and CSV exports, a
  40-line multi-page invoice, planted errors and corrupted files. It is a fair test of the pipeline
  mechanics, but real supplier invoices are more varied; numbers on real documents will be lower.
* **The heuristic extractor was tuned on the main set**, so its main-set accuracy is optimistic.
  The **held-out set** uses two PDF layouts, a CSV dialect and an XLSX layout the extractor never
  saw while it was written. The first held-out run (before any change) is kept unedited in
  `eval/results_holdout_firstlook/` and is the honest estimate of how the rules generalise.

## 1. Extraction accuracy (field level)

A field is correct when it matches the ground truth exactly (text: case/punctuation-insensitive;
amounts: within 0.01; dates: same ISO date; a missing field is correct only if it is truly absent).

| Field | Main set (26 docs) | Held-out, first look (16 docs) | Held-out, after fixes |
|---|---|---|---|
| invoice_number | 96.2% | 56.3% | 56.3% |
| invoice_date | 100% | 100% | 100% |
| supplier_name | 96.2% | 100% | 100% |
| customer_name | 96.2% | 62.5% | 62.5% |
| subtotal | 96.2% | 81.3% | 93.8% |
| tax | 96.2% | 100% | 100% |
| total | 100% | 93.8% | 93.8% |
| currency | 100% | 93.8% | 93.8% |
| **All fields** | **97.6%** | **85.9%** | **87.5%** |
| Line items (qty + amount, in order) | 99.3% | 100% | 100% |
| Documents with every field correct | 24 / 26 | 3 / 16 | 5 / 16 |

"After fixes" includes two generic changes made after the first held-out run: spreadsheet
columns named `Net`/`Issued`/`Vendor` are now recognised. They are disclosed because they were
prompted by the held-out failures.

**By document type (main set):** digital PDF 100%, CSV 100%, XLSX 100%, XLS 100%, planted-error
PDFs 100%, scanned PDF 91.7%, photos/images 92.5%. Held-out: CSV 100%, XLSX 93.8%,
scanned 87.5%, digital PDF 84.4%, photos 81.3%.

**Where it fails, and why:**
* Held-out layout 4 prints the invoice number as `Inv. No.:` and puts the customer under a
  boxed `BILLED TO` header next to a `DETAILS` box. The rules picked up the neighbouring box title
  as the customer. Layout 5 labels the number only as `Number`. This is the limit of label rules,
  and the reason the production path is an LLM.
* Low-resolution photos: OCR turned `Supplier:` into `Suppiter:`, so the label was missed.
* One poor scan misread a digit (13,710.80 → 13,710.60) and dropped an invoice number.

## 1b. Claude extraction (Haiku 5.5, measured through the live demo)

```bash
python eval/evaluate_live.py --dataset eval/dataset --out eval/results_live
python eval/evaluate_live.py --dataset eval/holdout --out eval/results_live
```

`evaluate_live.py` uploads each labelled file to
[atifkarim.xyz/document-intelligence](https://atifkarim.xyz/document-intelligence/), the public demo
of this system, and scores the answer with the same rules as `evaluate.py`. The demo sends PDFs and
images straight to Claude (it reads scans and photos itself) and turns CSV/XLSX into text first,
with the same JSON schema and validation rules as the backend. It paces itself to the demo's limit
of 5 calls per 10 minutes. Run on 17 Dec 2026; raw answers are in `eval/results_live/`.

| | Main set | Held-out set |
|---|---|---|
| Documents scored | 24 | 16 |
| **All fields** | **100%** | **99.2%** |
| Line items (qty + amount, in order) | 100% | 100% |
| Documents with every field correct | 24 / 24 | 15 / 16 |
| Planted errors caught | 3 / 3 | n/a |
| False errors on clean documents | 0 / 20 | 0 / 16 |
| Wrong extractions sent to review | n/a (none wrong) | 1 / 1 |
| Time per document (mean, incl. upload) | 6.8 s | 6.3 s |

Compared with the heuristic extractor (section 1), Claude closes the gap on the held-out layouts
(87.5% to 99.2%) and on low-quality scans and photos. Its one miss: on a held-out PDF it returned no
currency, and validation flagged the document for review as designed.

Not comparable, and disclosed: the demo rejects TIFF and legacy XLS, so the main-set score covers 24
of the 26 valid documents (the full system handles both). The demo has no database, so the duplicate
planted error was not checked. The 4 corrupted files were all rejected cleanly. Claude Sonnet was not
measured.

## 2. Does validation catch the problems? (the safety net)

| Check | Main set | Held-out |
|---|---|---|
| Planted errors caught (wrong total, missing invoice number, line items ≠ subtotal, duplicate invoice) | **4 / 4** | n/a |
| **Incorrectly extracted documents routed to manual review** | **2 / 2** | **11 / 11** |
| Correctly extracted clean documents auto-approved (no review needed) | 19 / 20 | 3 / 5 |
| Documents without planted errors that got an error-level issue | 2 / 22, both real extraction mistakes | 8 / 16, all real extraction mistakes (none false) |

In every run, each document whose extraction was wrong ended up in `needs_review`: either a
required field was missing, the arithmetic did not reconcile, or a field had low confidence.
No wrong extraction was silently marked `completed`. The cost is that some correct documents are
also sent to review (for example when a day/month order such as `05/03/2026` cannot be settled
from the document itself).

## 3. Success and failure rates

| | Main set | Held-out |
|---|---|---|
| Valid documents processed successfully | 26 / 26 (100%) | 16 / 16 (100%) |
| Failure rate on valid documents | 0% | 0% |
| Corrupted files (truncated PDF, random bytes as PNG, text as XLSX, empty JPG) failed cleanly with a reason | 4 / 4 | n/a |
| Unhandled crashes | 0 | 0 |

A corrupted file becomes a `failed` document with an error code (`corrupted_file`, `empty_file`,
`encrypted_pdf`, `too_many_pages`), visible in the UI and API, and is not retried. Unsupported
types (e.g. `.docx`) are rejected at upload with HTTP 415.

## 4. Processing time

Per document, parse + extract + validate, single process (`eval/results/metrics_heuristic.json`):

| Type | Mean time |
|---|---|
| Digital PDF (1–3 pages) | 0.003 s |
| CSV | 0.003 s |
| XLS / XLSX | 0.008 s / 0.037 s |
| Image (OCR) | 0.39 s |
| Scanned PDF (OCR, 200 dpi) | 1.36 s |
| All documents | mean 0.24 s, median 0.004 s, p95 1.01 s, max 2.04 s |

Through the full stack (API → Redis → RQ worker → Postgres, including storing pages, issues and
embeddings), the UI showed an average of 0.33 s per document over 38 uploads.

**Large documents** (`eval/results/benchmark.json`):

| Document | Pages | Time | Throughput | Result |
|---|---|---|---|---|
| Digital PDF, 48,000 line items | 1,001 | 2.19 s | 458 pages/s | total found and correct (599,925.00) |
| Scanned PDF (OCR on every page) | 50 | 19.1 s | 2.6 pages/s | all pages OCR'd |

Peak memory for both runs together was 518 MB; pages are streamed, never all held in memory.

The benchmark found a real bug: Tesseract's own OpenMP threads multiplied by our per-page thread
pool made a 1-second page take more than 10 minutes. The fix (`OMP_THREAD_LIMIT=1` per Tesseract
process, plus a per-page OCR timeout) is in `backend/app/processing/ocr.py`.

Claude latency through the live demo: 6.3 to 6.8 s per document on average, including the upload (section 1b).

## 5. Automated tests

`cd backend && pytest -q` → **89 passed** (JUnit XML in `eval/results/pytest-junit.xml`).

| Area | Tests | What they cover |
|---|---|---|
| Document processing & OCR (`test_processing.py`) | 27 | type sniffing vs. misleading extensions, digital/multi-page/scanned PDF, JPG/PNG, multi-frame TIFF, multi-sheet XLSX, XLS, semicolon CSV, corrupted and empty files, deskew, low-resolution upscaling |
| Extraction (`test_extraction.py`) | 30 | amount/date/currency parsing, every field on 8 formats, missing values stay null, Claude output parsing, **hallucinated values flagged**, fallback when the API fails, long-document windowing |
| Validation (`test_validation.py`) | 12 | every rule, tolerances, duplicates |
| API (`test_api.py`) | 18 | upload → result, failure visibility, 415/413, partial batches, duplicates, filters, all search modes, SQL-injection-style input, corrections with versioning and re-validation, reprocess one / all failed, API key |
| Search embeddings (`test_embeddings.py`) | 2 | similarity ordering, chunking |

## Known limitations (detail)

* **Claude was measured through the live demo, not the full pipeline.** Section 1b ran every
  labelled file through the web demo, which sends files straight to Claude and skips local OCR,
  image clean-up and the duplicate check. TIFF and XLS files were not covered there. To measure the
  full pipeline with Claude:
  `ANTHROPIC_API_KEY=... python eval/evaluate.py --extractor llm --out eval/results_llm`.
* **Default model.** Claude Haiku 5.5 (`claude-haiku-5-5`, effort `low`) keeps API cost low. Set
  `ANTHROPIC_MODEL=claude-sonnet-5-5` if it is not accurate enough on hard scans.
* **Schema-limit bug, fixed.** The first structured-output schema had 20 nullable parameters, above
  the API limit of 16, so Claude calls were rejected and the app quietly fell back to the heuristic
  extractor. Fixed in PR #1 (12 parameters, guarded by a test); fallbacks are now logged as errors
  and recorded as an `llm_fallback` event.
* **Synthetic data.** `scripts/generate_dataset.py` builds 30 documents plus a 16-document held-out
  set with unseen layouts. A few hundred real, labelled invoices would be the next step.
* **Live demo scope.** atifkarim.xyz/document-intelligence sends a document straight to Claude Haiku
  through a rate-limited PHP endpoint. It does not run Tesseract, Redis workers, PostgreSQL,
  validation history or search; use the Docker setup for the full system.
* **One file = one invoice.** Multi-invoice PDFs would need boundary detection and splitting.
* **Long documents.** Only the first and last parts go to the LLM (header and totals); middle line
  items come from the deterministic parser.
* **Search fallback.** The hashed n-gram embedder matches fuzzy and partial text but not synonyms;
  the bge-small model (Docker default) does.
* **OCR language.** English only (`OCR_LANG`); Bangla would need `tesseract-ocr-ben`.
* **Frontend image.** Not built in the original environment; `next build` passes and CI builds it.
