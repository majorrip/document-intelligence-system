"""Evaluate the pipeline on the labelled dataset and write measured metrics.

    python eval/evaluate.py --dataset eval/dataset --extractor heuristic --out eval/results

Runs the same parse -> extract -> validate code the worker runs (in-process, no API/DB),
so the numbers are what the pipeline itself achieves.
"""
import argparse
import json
import os
import platform
import re
import statistics
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
os.environ.setdefault("DATA_DIR", "/tmp/docintel-eval")

from app.extraction.pipeline import extract  # noqa: E402
from app.extraction.schema import FIELDS  # noqa: E402
from app.processing.router import parse_document  # noqa: E402
from app.processing.types import ProcessingError  # noqa: E402
from app.validation.rules import DuplicateCandidate, duplicate_key, needs_review, validate  # noqa: E402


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
    """(correct items, expected items). An item is correct if amount and quantity match in order."""
    ok = 0
    for g, e in zip(got, exp):
        if g.get("amount") is not None and abs(g["amount"] - e["amount"]) <= 0.01 and \
                g.get("quantity") is not None and abs(g["quantity"] - e["quantity"]) <= 0.001:
            ok += 1
    return ok, len(exp)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default="eval/dataset")
    ap.add_argument("--extractor", default="heuristic", choices=["heuristic", "llm", "auto"])
    ap.add_argument("--out", default="eval/results")
    a = ap.parse_args()
    ds = Path(a.dataset)
    labels = json.loads((ds / "labels.json").read_text())
    out_dir = Path(a.out); out_dir.mkdir(parents=True, exist_ok=True)

    seen_keys: dict[str, str] = {}
    rows = []
    for fname in sorted(labels):
        lab = labels[fname]
        t0 = time.perf_counter()
        row = {"file": fname, "category": lab.get("category"), "expect_failure": lab["expect_failure"]}
        try:
            parsed = parse_document(ds / fname, fname)
            t_parse = time.perf_counter() - t0
            res = extract(parsed, a.extractor)
            dups = []
            key = duplicate_key(res.data)
            if key and key in seen_keys:
                dups.append(DuplicateCandidate(seen_keys[key], seen_keys[key], res.data.invoice_number, res.data.supplier_name, res.data.total))
            if key:
                seen_keys.setdefault(key, fname)
            issues = validate(res.data, res.confidence, dups)
            row.update(status="ok", parse_s=round(t_parse, 3), pages=len(parsed.pages), ocr_pages=parsed.ocr_pages,
                       ocr_conf=parsed.ocr_confidence, method=res.method, data=res.data.model_dump(), confidence=res.confidence,
                       issues=[i.code for i in issues], error_issues=[i.code for i in issues if i.severity == "error"], needs_review=needs_review(issues))
        except ProcessingError as e:
            row.update(status="failed", error_code=e.code, error=e.message)
        except Exception as e:  # unexpected crash: counts as a failure of the system
            row.update(status="crashed", error=f"{type(e).__name__}: {e}")
        row["total_s"] = round(time.perf_counter() - t0, 3)
        rows.append(row)
        print(f"{fname:32s} {row['status']:8s} {row['total_s']:6.2f}s", file=sys.stderr)

    # ---- metrics ----
    docs = [r for r in rows if not r["expect_failure"]]
    bad = [r for r in rows if r["expect_failure"]]
    per_field = {f: [0, 0] for f in FIELDS}
    per_cat_fields = defaultdict(lambda: [0, 0])
    items_ok = items_total = 0
    exact_docs = 0
    for r in docs:
        exp = labels[r["file"]]["expected"]
        if r["status"] != "ok":
            for f in FIELDS:
                per_field[f][1] += 1
                per_cat_fields[r["category"]][1] += 1
            items_total += len(exp["line_items"])
            r["field_results"] = {}
            continue
        fr = {}
        for f in FIELDS:
            m = field_match(f, r["data"].get(f), exp.get(f))
            fr[f] = m
            per_field[f][0] += m; per_field[f][1] += 1
            per_cat_fields[r["category"]][0] += m; per_cat_fields[r["category"]][1] += 1
        r["field_results"] = fr
        ok, tot = items_match(r["data"]["line_items"], exp["line_items"])
        items_ok += ok; items_total += tot
        r["items"] = f"{ok}/{tot} (extracted {len(r['data']['line_items'])})"
        exact_docs += all(fr.values())

    planted = [r for r in docs if labels[r["file"]]["expected_issues"]]
    caught = [r for r in planted if r["status"] == "ok" and set(labels[r["file"]]["expected_issues"]) <= set(r["issues"])]
    clean = [r for r in docs if not labels[r["file"]]["expected_issues"] and r["status"] == "ok"]
    false_alarm = [r for r in clean if r["error_issues"]]
    wrong = [r for r in docs if r["status"] == "ok" and not all(r["field_results"].values())]
    wrong_flagged = [r for r in wrong if r["needs_review"]]
    clean_correct = [r for r in clean if all(r["field_results"].values())]
    times = [r["total_s"] for r in docs if r["status"] == "ok"]
    by_cat_time = defaultdict(list)
    for r in docs:
        if r["status"] == "ok":
            by_cat_time[r["category"]].append(r["total_s"])

    total_fields = sum(v[1] for v in per_field.values())
    metrics = {
        "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "extractor": a.extractor,
        "machine": f"{platform.system()} {platform.machine()}, {os.cpu_count()} CPUs, Python {platform.python_version()}",
        "documents": len(rows), "valid_documents": len(docs), "corrupted_documents": len(bad),
        "document_success_rate": round(sum(r["status"] == "ok" for r in docs) / len(docs), 4),
        "failure_rate": round(sum(r["status"] != "ok" for r in docs) / len(docs), 4),
        "corrupted_handled_gracefully": f"{sum(r['status'] == 'failed' for r in bad)}/{len(bad)}",
        "crashes": sum(r["status"] == "crashed" for r in rows),
        "field_accuracy_overall": round(sum(v[0] for v in per_field.values()) / total_fields, 4),
        "field_accuracy": {f: round(v[0] / v[1], 4) for f, v in per_field.items()},
        "field_accuracy_by_category": {c: round(v[0] / v[1], 4) for c, v in sorted(per_cat_fields.items())},
        "line_item_accuracy": round(items_ok / items_total, 4) if items_total else None,
        "documents_all_fields_correct": f"{exact_docs}/{len(docs)}",
        "validation_planted_errors_caught": f"{len(caught)}/{len(planted)}",
        "validation_false_error_rate_on_clean_docs": f"{len(false_alarm)}/{len(clean)}",
        "incorrect_extractions_routed_to_review": f"{len(wrong_flagged)}/{len(wrong)}",
        "correct_clean_docs_auto_approved": f"{sum(not r['needs_review'] for r in clean_correct)}/{len(clean_correct)}",
        "processing_time_s": {
            "mean": round(statistics.mean(times), 3), "median": round(statistics.median(times), 3),
            "p95": round(sorted(times)[max(0, int(len(times) * 0.95) - 1)], 3), "max": round(max(times), 3),
            "by_category_mean": {c: round(statistics.mean(v), 3) for c, v in sorted(by_cat_time.items())},
        },
    }
    (out_dir / f"metrics_{a.extractor}.json").write_text(json.dumps(metrics, indent=2))
    (out_dir / f"details_{a.extractor}.json").write_text(json.dumps(rows, indent=2, default=str))
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
