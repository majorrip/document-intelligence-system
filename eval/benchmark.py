"""Large-document benchmark: a 1,000-page digital PDF and a 50-page scanned PDF.

    python eval/benchmark.py --out eval/results
"""
import argparse
import io
import json
import os
import platform
import resource
import sys
import tempfile
import time
from pathlib import Path

import pymupdf
from PIL import Image
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
from app.config import get_settings  # noqa: E402
from app.extraction.pipeline import extract  # noqa: E402
from app.processing.router import parse_document  # noqa: E402


def digital(path: Path, pages: int):
    c = canvas.Canvas(str(path), pagesize=A4)
    c.setFont("Helvetica-Bold", 16); c.drawString(50, 790, "Northwind Traders"); c.setFont("Helvetica", 10)
    c.drawString(380, 760, "Invoice No: INV-LARGE-1"); c.drawString(380, 745, "Date: 2026-11-30"); c.drawString(50, 760, "Bill To:")
    c.drawString(50, 745, "Cottage Home Care")
    total = 0.0
    for p in range(pages):
        y = 700 if p == 0 else 800
        if p == 0:
            c.drawString(50, 720, "Description"); c.drawString(330, 720, "Qty"); c.drawString(400, 720, "Unit Price"); c.drawString(490, 720, "Amount")
        while y > 80:
            amt = 12.5
            total += amt
            c.drawString(50, y, f"Service line {p}-{y}"); c.drawRightString(355, y, "1"); c.drawRightString(460, y, "12.50"); c.drawRightString(560, y, "12.50")
            y -= 15
        c.showPage(); c.setFont("Helvetica", 10)
    c.drawString(360, 780, "Subtotal"); c.drawRightString(560, 780, f"{total:,.2f}")
    c.drawString(360, 765, "Tax"); c.drawRightString(560, 765, "0.00")
    c.drawString(360, 750, "Total"); c.drawRightString(560, 750, f"{total:,.2f}")
    c.save()
    return round(total, 2)


def scanned(src: Path, path: Path, pages: int):
    with pymupdf.open(src) as d:
        pix = d[0].get_pixmap(dpi=200, colorspace=pymupdf.csGRAY)
        buf = io.BytesIO(); Image.open(io.BytesIO(pix.tobytes("png"))).save(buf, "JPEG", quality=70)
    out = pymupdf.open()
    for _ in range(pages):
        pg = out.new_page(width=595, height=842)
        pg.insert_image(pg.rect, stream=buf.getvalue())
    out.save(path)


def run(path: Path) -> dict:
    t0 = time.perf_counter()
    doc = parse_document(path, path.name)
    t1 = time.perf_counter()
    res = extract(doc, "heuristic")
    t2 = time.perf_counter()
    return {"pages": len(doc.pages), "ocr_pages": doc.ocr_pages, "parse_s": round(t1 - t0, 2), "extract_s": round(t2 - t1, 2),
            "total_s": round(t2 - t0, 2), "pages_per_s": round(len(doc.pages) / (t2 - t0), 1),
            "line_items": len(res.data.line_items), "total_found": res.data.total}


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--out", default="eval/results"); a = ap.parse_args()
    tmp = Path(tempfile.mkdtemp())
    exp_total = digital(tmp / "big.pdf", 1000)
    scanned(tmp / "big.pdf", tmp / "scan50.pdf", 50)
    r = {"machine": f"{platform.system()} {platform.machine()}, {os.cpu_count()} CPUs", "ocr_workers": get_settings().ocr_workers,
         "digital_1000_pages": {**run(tmp / "big.pdf"), "expected_total": exp_total},
         "scanned_50_pages": run(tmp / "scan50.pdf"),
         "peak_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)}
    Path(a.out).mkdir(parents=True, exist_ok=True)
    (Path(a.out) / "benchmark.json").write_text(json.dumps(r, indent=2))
    print(json.dumps(r, indent=2))


if __name__ == "__main__":
    main()
