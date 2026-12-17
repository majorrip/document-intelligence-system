# Walkthrough recording script (about 6–8 minutes)

Record with OBS / Loom / QuickTime at 1080p. Before recording: `docker compose up --build`,
open http://localhost:3000 and http://localhost:8000/docs, and have `eval/dataset/` open in a
file browser. Optionally set `ANTHROPIC_API_KEY` in `.env` to show the Claude extraction path.

1. **Intro (30 s).** Problem: staff key in invoices, check sums and cross-check PDFs against
   Excel by hand. Show the architecture diagram in the README: API, queue, workers, Postgres +
   pgvector, Next.js.
2. **Upload (1 min).** Drag the whole `eval/dataset` folder (PDFs, scans, photos, XLSX, XLS,
   CSV, corrupted files) onto the upload area. Point out: files are accepted immediately and the
   table updates live while workers process them; the stats row shows in-progress, completed,
   needs-review, failed and average time.
3. **A clean digital invoice (45 s).** Open `digital_l3_0.pdf`: all checks passed, fields with
   confidence, line items, the extracted text layer, the JSON tab.
4. **A scanned / photographed invoice (45 s).** Open `scanned_q1_1.pdf` or `image_q1_4.tiff`:
   "OCR on 1 page, confidence 94%", the cleaned OCR text, same structured output.
5. **Spreadsheets (30 s).** Open `sheet_form_1.xlsx` (two sheets, items on the second) and
   `export_0.csv` (flat export, one row per line item).
6. **Validation catching problems (1.5 min).**
   * `error_wrong_total.pdf`: "Subtotal + tax = 19,740.12 but total is 19,790.12".
   * `error_items_mismatch.pdf`: line items do not add up to the subtotal.
   * `error_missing_number.pdf`: required field missing, shown as empty, not invented.
   * `error_duplicate.pdf`: duplicate of an earlier invoice from the same supplier.
7. **Manual correction (1 min).** On `error_missing_number.pdf`, type an invoice number and save.
   The issue disappears, status changes, History shows version 2 (manual) with the old → new diff.
8. **Failures and reprocessing (45 s).** Filter "Failed": the four corrupted files with their
   reasons (truncated PDF, random bytes, fake XLSX, empty file). Click "Retry all failed" to show
   the reprocess endpoint; they fail again with the same clear reason.
9. **Search (45 s).** Search `nitrile gloves` in hybrid mode, then keyword search an invoice
   number, then add a filter (currency GBP or a date range).
10. **API (30 s).** In http://localhost:8000/docs show the endpoints and run
    `GET /api/documents/{id}/result`.
11. **Tests and evaluation (45 s).** Run `cd backend && pytest -q` (89 passed). Open
    EVALUATION.md: main-set and held-out accuracy, every incorrect extraction routed to review,
    the 1,000-page benchmark, and what was not measured.
