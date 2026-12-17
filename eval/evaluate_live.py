"""Measure Claude extraction through the live web demo (atifkarim.xyz/document-intelligence).

    python eval/evaluate_live.py --dataset eval/dataset --out eval/results_live [--max-calls 5]

The demo is a lightweight port of this system: PDFs and images go to Claude (Haiku) as they are, and
CSV/XLSX are turned into text first. It does not run this repository's Tesseract OCR, OpenCV clean-up,
duplicate detection or database. So these numbers measure Claude's extraction on the same labelled
files, not the full pipeline.

The demo allows each visitor 5 live calls per 10 minutes and 20 a day, so the script paces itself,
saves every answer to <out>/raw_<dataset>.json and resumes from there on the next run. Files the demo
rejects before calling Claude (corrupted files, TIFF, legacy XLS) do not use up the limit.
Scoring is the same as evaluate.py.
"""
import argparse
import json
import os
import re
import statistics
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import requests



# Same scoring as evaluate.py (copied so this script needs no backend dependencies).
def norm_text(v) -> str:
    return re.sub(r"[^a-z0-9]", "", str(v or "").lower())


def field_match(field: str, got, exp) -> bool:
    if exp is None:
        return got in (None, "")
    if got is None:
        return False
    if field in ("subtotal", "tax", "total"):
        return abs(float(got) - float(exp)) <= 0.01
    return norm_text(got) == norm_text(exp)


def items_match(got: list[dict], exp: list[dict]) -> tuple[int, int]:
    ok = 0
    for g, e in zip(got, exp):
        if g.get("amount") is not None and abs(g["amount"] - e["amount"]) <= 0.01 and \
                g.get("quantity") is not None and abs(g["quantity"] - e["quantity"]) <= 0.001:
            ok += 1
    return ok, len(exp)

FIELDS = ["invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency"]
URL = "https://atifkarim.xyz/document-intelligence/api.php"
GAP_S = 125  # 5 calls per 10 minutes


def call(path: Path) -> dict:
    ca = os.environ.get("REQUESTS_CA_BUNDLE") or os.environ.get("SSL_CERT_FILE") or True
    with path.open("rb") as fh:
        r = requests.post(URL, files={"file": (path.name, fh)}, timeout=180, verify=ca)
    try:
        body = r.json()
    except ValueError:
        body = {"error": r.text[:300]}
    return {"http": r.status_code, "body": body}


def run(ds: Path, out: Path, max_calls: int) -> None:
    labels = json.loads((ds / "labels.json").read_text())
    raw_path = out / f"raw_{ds.name}.json"
    raw = json.loads(raw_path.read_text()) if raw_path.exists() else {}
    calls = 0
    for fname in sorted(labels):
        if fname in raw:
            continue
        if calls >= max_calls:
            break
        t0 = time.perf_counter()
        res = call(ds / fname)
        res["s"] = round(time.perf_counter() - t0, 2)
        b = res["body"]
        if b.get("code") == "live_unavailable" or b.get("source") == "offline":
            print(f"{fname}: demo limit or AI unavailable ({b.get('error') or b.get('notes')}); stopping", file=sys.stderr)
            break
        raw[fname] = res
        raw_path.write_text(json.dumps(raw, indent=1, ensure_ascii=False))
        live = b.get("source") == "live"
        print(f"{fname:32s} http {res['http']} {'live' if live else b.get('code', '')} {res['s']}s", file=sys.stderr)
        if live:
            calls += 1
            if calls < max_calls:
                time.sleep(GAP_S)
    left = [f for f in labels if f not in raw]
    print(f"{len(raw)}/{len(labels)} done, {len(left)} left", file=sys.stderr)


def score(ds: Path, out: Path) -> dict | None:
    labels = json.loads((ds / "labels.json").read_text())
    raw = json.loads((out / f"raw_{ds.name}.json").read_text())
    if set(labels) - set(raw):
        return None
    rows = []
    for fname in sorted(labels):
        lab, res = labels[fname], raw[fname]
        b = res["body"]
        row = {"file": fname, "category": lab.get("category"), "expect_failure": lab["expect_failure"], "s": res["s"]}
        if b.get("source") == "live":
            row.update(status="ok", data=b["data"], issues=[i["code"] for i in b["issues"]],
                       error_issues=[i["code"] for i in b["issues"] if i["sev"] == "error"],
                       needs_review=b["status"] == "needs_review", model=b.get("model"))
        else:
            row.update(status="rejected", http=res["http"], error_code=b.get("code"), error=b.get("error"))
        rows.append(row)

    docs = [r for r in rows if not r["expect_failure"]]
    bad = [r for r in rows if r["expect_failure"]]
    scored = [r for r in docs if r["status"] == "ok"]
    unsupported = [r for r in docs if r["status"] != "ok"]
    per_field = {f: [0, 0] for f in FIELDS}
    per_cat = defaultdict(lambda: [0, 0])
    items_ok = items_total = exact = 0
    for r in scored:
        exp = labels[r["file"]]["expected"]
        fr = {f: field_match(f, r["data"].get(f), exp.get(f)) for f in FIELDS}
        for f, m in fr.items():
            per_field[f][0] += m; per_field[f][1] += 1
            per_cat[r["category"]][0] += m; per_cat[r["category"]][1] += 1
        r["field_results"] = fr
        ok, tot = items_match(r["data"].get("line_items") or [], exp["line_items"])
        items_ok += ok; items_total += tot
        exact += all(fr.values())
    planted = [r for r in scored if labels[r["file"]]["expected_issues"]]
    # The demo has no database, so it cannot detect duplicates; leave those out of "planted errors caught".
    planted_checkable = [r for r in planted if labels[r["file"]]["expected_issues"] != ["duplicate_invoice"]]
    caught = [r for r in planted_checkable if set(labels[r["file"]]["expected_issues"]) <= set(r["issues"])]
    clean = [r for r in scored if not labels[r["file"]]["expected_issues"]]
    wrong = [r for r in scored if not all(r["field_results"].values())]
    times = [r["s"] for r in scored]
    total = sum(v[1] for v in per_field.values())
    m = {
        "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "via": URL, "model": sorted({r.get("model") for r in scored}),
        "documents": len(rows), "scored_documents": len(scored),
        "valid_documents_rejected_by_demo": [f"{r['file']} ({r['error_code']})" for r in unsupported],
        "corrupted_rejected": f"{sum(r['status'] == 'rejected' for r in bad)}/{len(bad)}",
        "field_accuracy_overall": round(sum(v[0] for v in per_field.values()) / total, 4) if total else None,
        "field_accuracy": {f: round(v[0] / v[1], 4) for f, v in per_field.items() if v[1]},
        "field_accuracy_by_category": {c: round(v[0] / v[1], 4) for c, v in sorted(per_cat.items())},
        "line_item_accuracy": round(items_ok / items_total, 4) if items_total else None,
        "documents_all_fields_correct": f"{exact}/{len(scored)}",
        "validation_planted_errors_caught": f"{len(caught)}/{len(planted_checkable)} (duplicate check not in demo)",
        "validation_false_error_rate_on_clean_docs": f"{sum(bool(r['error_issues']) for r in clean)}/{len(clean)}",
        "incorrect_extractions_routed_to_review": f"{sum(r['needs_review'] for r in wrong)}/{len(wrong)}",
        "request_time_s": {"mean": round(statistics.mean(times), 2), "median": round(statistics.median(times), 2),
                           "max": round(max(times), 2)} if times else None,
    }
    (out / f"metrics_live_{ds.name}.json").write_text(json.dumps(m, indent=2))
    (out / f"details_live_{ds.name}.json").write_text(json.dumps(rows, indent=2, ensure_ascii=False))
    return m


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default="eval/dataset")
    ap.add_argument("--out", default="eval/results_live")
    ap.add_argument("--max-calls", type=int, default=5, help="live Claude calls this run (the demo allows 5 per 10 min)")
    a = ap.parse_args()
    ds, out = Path(a.dataset), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    run(ds, out, a.max_calls)
    m = score(ds, out)
    if m:
        print(json.dumps(m, indent=2))


if __name__ == "__main__":
    main()
