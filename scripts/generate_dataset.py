"""Generate a labelled evaluation dataset of synthetic invoices.

Produces digital PDFs (4 layouts), scanned PDFs, phone-photo-like JPG/PNG, TIFF,
XLSX (form layout, multi-sheet), XLS, CSV (flat export), multi-page invoices,
planted validation errors, duplicates and corrupted files, plus labels.json with
the ground truth for every file.

    python scripts/generate_dataset.py --out eval/dataset --seed 7
"""
import argparse
import io
import json
import random
import shutil
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import openpyxl
import pymupdf
import xlwt
from PIL import Image, ImageFilter
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

SUPPLIERS = ["Acme Office Supplies Ltd", "Northwind Traders", "Globex Logistics", "Bengal Tech Solutions",
             "Riverside Medical Supply", "Contoso Cleaning Services", "Dhaka Print House", "Blue Harbor Foods",
             "Initech Software", "Summit Facility Care"]
CUSTOMERS = ["Cottage Home Care", "Care Guide Ltd", "Sunrise Clinic", "Hillview Elderly Care", "Green Valley School",
             "Metro Health Partners", "Lakeside Pharmacy"]
ITEMS = ["Printer paper A4 (box)", "Toner cartridge HP 26A", "Nitrile gloves (100 pcs)", "Hand sanitiser 5L",
         "Office chair ergonomic", "Monthly cleaning service", "Software licence (annual)", "Delivery charge",
         "Bandage roll 10cm", "Thermometer digital", "Face masks (50 pcs)", "Consulting hours", "USB-C cable 2m",
         "Wheelchair cushion", "Disinfectant wipes", "Staff training session"]
CURRENCIES = [("USD", "$"), ("EUR", "€"), ("GBP", "£"), ("BDT", "Tk")]
FONT = "Helvetica"


def money(v: float, sym: str) -> str:
    return f"{sym}{v:,.2f}" if sym in "$€£" else f"{v:,.2f}"


def make_invoice(rng: random.Random, idx: int, n_items: int | None = None) -> dict:
    cur, sym = rng.choice(CURRENCIES)
    n = n_items or rng.randint(2, 6)
    items = []
    for _ in range(n):
        q = rng.choice([1, 1, 2, 3, 5, 10, 12, 25])
        p = round(rng.uniform(2, 450), 2)
        items.append({"description": rng.choice(ITEMS), "quantity": float(q), "unit_price": p, "amount": round(q * p, 2)})
    subtotal = round(sum(i["amount"] for i in items), 2)
    rate = rng.choice([0.05, 0.075, 0.1, 0.15, 0.2])
    tax = round(subtotal * rate, 2)
    d = date(2026, 1, 1) + timedelta(days=rng.randint(0, 330))
    return {
        "invoice_number": rng.choice(["INV-{:05d}", "INV/2026/{:04d}", "{:06d}", "CG-{:04d}-A"]).format(1000 + idx * 7),
        "invoice_date": d.isoformat(), "supplier_name": rng.choice(SUPPLIERS), "customer_name": rng.choice(CUSTOMERS),
        "subtotal": subtotal, "tax": tax, "total": round(subtotal + tax, 2), "currency": cur, "line_items": items,
        "_sym": sym, "_rate": rate,
    }


def fmt_date(iso: str, style: int) -> str:
    d = date.fromisoformat(iso)
    return [d.strftime("%d/%m/%Y"), d.strftime("%B %d, %Y"), iso, d.strftime("%d %b %Y")][style % 4]


# ---------- PDF layouts ----------
def draw_pdf(inv: dict, layout: int, path: Path, printed: dict | None = None):
    """printed overrides what is printed (to plant errors) while labels keep the truth of the page."""
    p = {**inv, **(printed or {})}
    sym = inv["_sym"]
    c = canvas.Canvas(str(path), pagesize=A4)
    W, H = A4
    y = H - 60

    def items_table(y, cols=("Description", "Qty", "Unit Price", "Amount")):
        xs = [50, 330, 400, 490]
        c.setFont(FONT + "-Bold", 10)
        for x, t in zip(xs, cols):
            c.drawString(x, y, t)
        c.line(50, y - 4, 560, y - 4)
        c.setFont(FONT, 10)
        y -= 20
        for it in p["line_items"]:
            if y < 120:
                c.showPage(); y = H - 60; c.setFont(FONT, 10)
            c.drawString(xs[0], y, it["description"])
            c.drawRightString(xs[1] + 25, y, f"{it['quantity']:g}")
            c.drawRightString(xs[2] + 60, y, money(it["unit_price"], sym))
            c.drawRightString(560, y, money(it["amount"], sym))
            y -= 16
        return y

    def totals(y, labels=("Subtotal", "Tax ({rate})", "Total")):
        if y < 140:
            c.showPage(); y = H - 80
        c.line(330, y + 6, 560, y + 6)
        c.setFont(FONT, 10)
        rate = f"{inv['_rate'] * 100:g}%"
        rows = []
        if p.get("subtotal") is not None:
            rows.append((labels[0], p["subtotal"]))
        if p.get("tax") is not None:
            rows.append((labels[1].format(rate=rate), p["tax"]))
        rows.append((labels[2], p["total"]))
        for i, (lab, v) in enumerate(rows):
            if i == len(rows) - 1:
                c.setFont(FONT + "-Bold", 11)
            c.drawString(360, y - 10, lab)
            c.drawRightString(560, y - 10, money(v, sym))
            y -= 18
        return y

    inv_no = p.get("invoice_number")
    if layout == 0:  # classic
        c.setFont(FONT + "-Bold", 16); c.drawString(50, y, p["supplier_name"])
        c.setFont(FONT, 9); c.drawString(50, y - 14, "12 Banani Road, Dhaka 1213  |  accounts@example.com")
        c.setFont(FONT + "-Bold", 22); c.drawRightString(560, y, "INVOICE")
        c.setFont(FONT, 10); y -= 50
        if inv_no:
            c.drawString(380, y, f"Invoice No: {inv_no}")
        c.drawString(380, y - 15, f"Date: {fmt_date(p['invoice_date'], 0)}")
        c.drawString(380, y - 30, f"Currency: {inv['currency']}")
        c.setFont(FONT + "-Bold", 10); c.drawString(50, y, "Bill To:")
        c.setFont(FONT, 10); c.drawString(50, y - 15, p["customer_name"]); c.drawString(50, y - 30, "45 Gulshan Avenue")
        y = items_table(y - 70)
        totals(y - 10)
    elif layout == 1:  # two-column header, invoice #
        c.setFont(FONT + "-Bold", 20); c.drawString(50, y, "Tax Invoice")
        c.setFont(FONT, 10)
        if inv_no:
            c.drawRightString(560, y, f"Invoice # {inv_no}")
        c.drawRightString(560, y - 15, f"Invoice Date: {fmt_date(p['invoice_date'], 1)}")
        c.drawRightString(560, y - 30, f"Due Date: {fmt_date((date.fromisoformat(p['invoice_date']) + timedelta(days=30)).isoformat(), 1)}")
        y -= 70
        c.setFont(FONT + "-Bold", 10); c.drawString(50, y, "From:"); c.drawString(320, y, "Bill To:")
        c.setFont(FONT, 10); c.drawString(50, y - 15, p["supplier_name"]); c.drawString(320, y - 15, p["customer_name"])
        c.drawString(50, y - 30, "VAT No: 0012345678"); c.drawString(320, y - 30, "Attn: Accounts Payable")
        y = items_table(y - 70, ("Item", "Quantity", "Rate", "Line Total"))
        totals(y - 10, ("Sub Total", "VAT {rate}", f"Total Due ({inv['currency']})"))
    elif layout == 2:  # receipt style
        c.setFont(FONT + "-Bold", 14); c.drawCentredString(W / 2, y, p["supplier_name"].upper())
        c.setFont(FONT, 9); c.drawCentredString(W / 2, y - 14, "Tel: +880 1700-000000")
        y -= 45; c.setFont(FONT, 10)
        if inv_no:
            c.drawString(50, y, f"Receipt No. {inv_no}")
        c.drawRightString(560, y, f"Dated: {fmt_date(p['invoice_date'], 3)}")
        c.drawString(50, y - 15, f"Customer: {p['customer_name']}")
        y = items_table(y - 50, ("Product", "Qty", "Price", "Amount"))
        totals(y - 10, ("Net Amount", "GST ({rate})", "Grand Total"))
        c.setFont(FONT, 9); c.drawCentredString(W / 2, 80, f"All amounts in {inv['currency']}. Thank you for your business!")
    elif layout == 4:  # held-out: boxed "billed by / billed to", hours-based services
        c.setFont(FONT + "-Bold", 18); c.drawString(50, y, p["supplier_name"])
        c.setFont(FONT, 10); c.drawRightString(560, y, "SERVICE INVOICE")
        y -= 40
        c.rect(45, y - 50, 250, 62); c.rect(305, y - 50, 255, 62)
        c.setFont(FONT + "-Bold", 9); c.drawString(50, y, "BILLED TO"); c.drawString(310, y, "DETAILS")
        c.setFont(FONT, 10); c.drawString(50, y - 16, p["customer_name"]); c.drawString(50, y - 32, "Road 11, Mohakhali")
        if inv_no:
            c.drawString(310, y - 16, f"Inv. No.: {inv_no}")
        c.drawString(310, y - 32, f"Date of Issue: {fmt_date(p['invoice_date'], 3)}")
        y = items_table(y - 85, ("Particulars", "Hrs", "Rate", "Total"))
        totals(y - 10, ("Total before tax", "HST", f"Balance Due {inv['currency']}"))
    elif layout == 5:  # held-out: minimal, values right of labels, no 'Bill To'
        c.setFont(FONT, 9); c.drawString(50, y, f"{p['supplier_name']} - Registered office: 7 Kemal Ataturk Ave")
        c.setFont(FONT + "-Bold", 26); c.drawString(50, y - 40, "Invoice")
        c.setFont(FONT, 10); y -= 80
        for lab, val in [("Number", inv_no or ""), ("Issued", fmt_date(p["invoice_date"], 0)), ("Client", p["customer_name"]),
                         ("Vendor", p["supplier_name"])]:
            if val:
                c.drawString(50, y, lab); c.drawString(140, y, val); y -= 15
        y = items_table(y - 25, ("Service", "Qty", "Price", "Amount"))
        totals(y - 10, ("Net total", "VAT ({rate})", "Total payable"))
    else:  # labelled form
        c.setFont(FONT + "-Bold", 18); c.drawString(50, y, "INVOICE")
        y -= 35; c.setFont(FONT, 10)
        rows = [("Supplier:", p["supplier_name"]), ("Customer:", p["customer_name"]),
                ("Invoice Number:", inv_no or ""), ("Issue Date:", fmt_date(p["invoice_date"], 2)), ("Currency:", inv["currency"])]
        for lab, val in rows:
            if not val:
                continue
            c.setFont(FONT + "-Bold", 10); c.drawString(50, y, lab)
            c.setFont(FONT, 10); c.drawString(160, y, val); y -= 16
        y = items_table(y - 20, ("Description", "Units", "Unit Price", "Amount"))
        totals(y - 10, ("Subtotal", "Sales Tax", "Amount Due"))
    c.save()


# ---------- degradations ----------
def degrade(img: Image.Image, rng: random.Random, level: int) -> Image.Image:
    img = img.convert("L")
    if level >= 1:
        img = img.rotate(rng.uniform(-2.5, 2.5), expand=True, fillcolor=255)
        arr = np.array(img).astype(np.float32)
        arr += np.random.default_rng(rng.randint(0, 10_000)).normal(0, 12 * level, arr.shape)
        # uneven lighting
        grad = np.linspace(0, 35 * level, arr.shape[1])[None, :]
        arr = np.clip(arr - grad, 0, 255)
        img = Image.fromarray(arr.astype(np.uint8)).filter(ImageFilter.GaussianBlur(0.6 * level))
    if level >= 2:
        w, h = img.size
        img = img.resize((int(w * 0.6), int(h * 0.6)))
    return img


def pdf_to_images(pdf: Path, dpi: int) -> list[Image.Image]:
    out = []
    with pymupdf.open(pdf) as d:
        for page in d:
            pix = page.get_pixmap(dpi=dpi)
            out.append(Image.open(io.BytesIO(pix.tobytes("png"))))
    return out


def images_to_pdf(imgs: list[Image.Image], path: Path):
    doc = pymupdf.open()
    for im in imgs:
        buf = io.BytesIO(); im.convert("L").save(buf, "JPEG", quality=70)
        page = doc.new_page(width=595, height=842)
        page.insert_image(page.rect, stream=buf.getvalue())
    doc.save(path)


# ---------- spreadsheets ----------
def write_xlsx_form(inv: dict, path: Path, multi_sheet: bool):
    wb = openpyxl.Workbook()
    ws = wb.active; ws.title = "Invoice"
    rows = [["Invoice"], [], ["Supplier", inv["supplier_name"]], ["Customer", inv["customer_name"]],
            ["Invoice No", inv["invoice_number"]], ["Invoice Date", date.fromisoformat(inv["invoice_date"])],
            ["Currency", inv["currency"]], []]
    for r in rows:
        ws.append(r)
    target = wb.create_sheet("Line Items") if multi_sheet else ws
    target.append(["Description", "Quantity", "Unit Price", "Amount"])
    for it in inv["line_items"]:
        target.append([it["description"], it["quantity"], it["unit_price"], it["amount"]])
    target.append([])
    target.append(["", "", "Subtotal", inv["subtotal"]])
    target.append(["", "", "Tax", inv["tax"]])
    target.append(["", "", "Total", inv["total"]])
    wb.save(path)


def write_xls(inv: dict, path: Path):
    wb = xlwt.Workbook(); ws = wb.add_sheet("Invoice")
    rows = [["Supplier:", inv["supplier_name"]], ["Bill To:", inv["customer_name"]], ["Invoice Number:", inv["invoice_number"]],
            ["Date:", fmt_date(inv["invoice_date"], 2)], ["Currency:", inv["currency"]], [],
            ["Item", "Qty", "Rate", "Line Total"]]
    rows += [[i["description"], i["quantity"], i["unit_price"], i["amount"]] for i in inv["line_items"]]
    rows += [[], ["", "", "Sub Total", inv["subtotal"]], ["", "", "VAT", inv["tax"]], ["", "", "Grand Total", inv["total"]]]
    for r, row in enumerate(rows):
        for cidx, v in enumerate(row):
            ws.write(r, cidx, v)
    wb.save(str(path))


def write_csv(inv: dict, path: Path):
    head = "invoice_number,invoice_date,supplier,customer,currency,description,quantity,unit_price,amount,subtotal,tax,total"
    lines = [head]
    for it in inv["line_items"]:
        desc = it["description"].replace(",", " ")
        lines.append(f"{inv['invoice_number']},{inv['invoice_date']},{inv['supplier_name']},{inv['customer_name']},{inv['currency']},"
                     f"{desc},{it['quantity']:g},{it['unit_price']:.2f},{it['amount']:.2f},{inv['subtotal']:.2f},{inv['tax']:.2f},{inv['total']:.2f}")
    path.write_text("\n".join(lines) + "\n")


def write_csv_eu(inv: dict, path: Path):
    """Held-out: semicolon-delimited, European decimal commas, different column names."""
    def eu(v):
        return f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    lines = ["Inv #;Issued;Vendor;Bill To;Currency;Item;Qty;Price;Amount;Net;VAT;Gross Total".replace("Gross Total", "Total")]
    for it in inv["line_items"]:
        lines.append(";".join([inv["invoice_number"], inv["invoice_date"], inv["supplier_name"], inv["customer_name"], inv["currency"],
                               it["description"], f"{it['quantity']:g}", eu(it["unit_price"]), eu(it["amount"]),
                               eu(inv["subtotal"]), eu(inv["tax"]), eu(inv["total"])]))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_xlsx_alt(inv: dict, path: Path):
    """Held-out: labels in column B, values in D, items start at row 10 with other headers."""
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Bill"
    ws["B2"] = "Vendor"; ws["D2"] = inv["supplier_name"]
    ws["B3"] = "Client"; ws["D3"] = inv["customer_name"]
    ws["B4"] = "Invoice #"; ws["D4"] = inv["invoice_number"]
    ws["B5"] = "Invoice Date"; ws["D5"] = fmt_date(inv["invoice_date"], 3)
    ws["B6"] = "Currency"; ws["D6"] = inv["currency"]
    ws.append([]); ws.append([])
    ws.append(["", "Product", "Units", "Unit Cost", "Line Amount"])
    for it in inv["line_items"]:
        ws.append(["", it["description"], it["quantity"], it["unit_price"], it["amount"]])
    ws.append(["", "", "", "Net Amount", inv["subtotal"]])
    ws.append(["", "", "", "VAT", inv["tax"]])
    ws.append(["", "", "", "Amount Due", inv["total"]])
    wb.save(path)


def holdout(out: Path, rng: random.Random):
    """Documents in layouts and formats that the extractor was NOT tuned on."""
    labels = {}
    for i in range(8):
        inv = make_invoice(rng, 500 + i); layout = 4 + i % 2
        f = f"holdout_digital_l{layout}_{i}.pdf"; draw_pdf(inv, layout, out / f); labels[f] = label(inv, category="digital_pdf")
    for i in range(4):
        inv = make_invoice(rng, 600 + i); tmp = out / "_tmp.pdf"; draw_pdf(inv, 4 + i % 2, tmp)
        img = degrade(pdf_to_images(tmp, 200)[0], rng, 1 + i // 3)
        if i % 2:
            f = f"holdout_scan_{i}.pdf"; images_to_pdf([img], out / f); cat = "scanned_pdf"
        else:
            f = f"holdout_photo_{i}.jpg"; img.save(out / f, quality=70); cat = "image"
        labels[f] = label(inv, category=cat)
    (out / "_tmp.pdf").unlink(missing_ok=True)
    for i in range(2):
        inv = make_invoice(rng, 700 + i); f = f"holdout_eu_{i}.csv"; write_csv_eu(inv, out / f); labels[f] = label(inv, category="csv")
        inv = make_invoice(rng, 710 + i); f = f"holdout_alt_{i}.xlsx"; write_xlsx_alt(inv, out / f); labels[f] = label(inv, category="xlsx")
    return labels


def label(inv: dict, **extra) -> dict:
    d = {k: v for k, v in inv.items() if not k.startswith("_")}
    return {"expected": d, "expect_failure": False, "expected_issues": [], **extra}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="eval/dataset")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--holdout", action="store_true", help="generate the held-out set (unseen layouts)")
    a = ap.parse_args()
    rng = random.Random(a.seed)
    out = Path(a.out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    labels: dict[str, dict] = {}
    k = 0
    if a.holdout:
        labels = holdout(out, rng)
        (out / "labels.json").write_text(json.dumps(labels, indent=2, default=str))
        print(f"wrote {len(labels)} held-out files to {out}")
        return

    def nxt(n_items=None):
        nonlocal k
        k += 1
        return make_invoice(rng, k, n_items)

    # 1. Digital PDFs, each layout twice
    for layout in range(4):
        for rep in range(2):
            inv = nxt(); f = f"digital_l{layout}_{rep}.pdf"
            draw_pdf(inv, layout, out / f); labels[f] = label(inv, category="digital_pdf")
    # 2. Multi-page digital invoice (40 items)
    inv = nxt(40); f = "digital_multipage.pdf"; draw_pdf(inv, 0, out / f); labels[f] = label(inv, category="digital_pdf")
    # 3. Scanned PDFs (clean scan and poor scan)
    for i, lvl in enumerate([1, 1, 2]):
        inv = nxt(); tmp = out / "_tmp.pdf"; draw_pdf(inv, i % 4, tmp)
        f = f"scanned_q{lvl}_{i}.pdf"
        images_to_pdf([degrade(im, rng, lvl) for im in pdf_to_images(tmp, 200)], out / f)
        labels[f] = label(inv, category="scanned_pdf")
    # 4. Images: PNG clean, JPG noisy photo, JPG low-res, TIFF
    for i, (ext, lvl) in enumerate([("png", 0), ("jpg", 1), ("jpg", 2), ("png", 1), ("tiff", 1)]):
        inv = nxt(); tmp = out / "_tmp.pdf"; draw_pdf(inv, (i + 1) % 4, tmp)
        img = degrade(pdf_to_images(tmp, 170)[0], rng, lvl)
        f = f"image_q{lvl}_{i}.{ext}"
        img.save(out / f, quality=75) if ext == "jpg" else img.save(out / f)
        labels[f] = label(inv, category="image")
    (out / "_tmp.pdf").unlink(missing_ok=True)
    # 5. Spreadsheets
    for i in range(2):
        inv = nxt(); f = f"sheet_form_{i}.xlsx"; write_xlsx_form(inv, out / f, multi_sheet=bool(i)); labels[f] = label(inv, category="xlsx")
    inv = nxt(); f = "sheet_legacy.xls"; write_xls(inv, out / f); labels[f] = label(inv, category="xls")
    for i in range(2):
        inv = nxt(); f = f"export_{i}.csv"; write_csv(inv, out / f); labels[f] = label(inv, category="csv")

    # 6. Planted validation problems (ground truth = what is printed on the page)
    inv = nxt(); wrong = round(inv["total"] + 50, 2); f = "error_wrong_total.pdf"
    draw_pdf(inv, 0, out / f, printed={"total": wrong})
    labels[f] = label({**inv, "total": wrong}, category="planted_error", expected_issues=["total_mismatch"])
    inv = nxt(); f = "error_missing_number.pdf"; draw_pdf(inv, 3, out / f, printed={"invoice_number": None})
    labels[f] = label({**inv, "invoice_number": None}, category="planted_error", expected_issues=["missing_field"])
    inv = nxt(); bad_sub = round(inv["subtotal"] - 10, 2); f = "error_items_mismatch.pdf"
    draw_pdf(inv, 1, out / f, printed={"subtotal": bad_sub, "total": round(bad_sub + inv["tax"], 2)})
    labels[f] = label({**inv, "subtotal": bad_sub, "total": round(bad_sub + inv["tax"], 2)}, category="planted_error",
                      expected_issues=["line_items_sum_mismatch"])
    # duplicate of digital_l0_0 (same supplier + number), different layout
    orig = labels["digital_l0_0.pdf"]["expected"]
    dup = {**orig, "_sym": dict(CURRENCIES)[orig["currency"]], "_rate": 0.1}
    f = "error_duplicate.pdf"; draw_pdf(dup, 3, out / f)
    labels[f] = label(dup, category="planted_error", expected_issues=["duplicate_invoice"], duplicate_of="digital_l0_0.pdf")

    # 7. Corrupted / unsupported
    good = (out / "digital_l1_0.pdf").read_bytes()
    (out / "corrupt_truncated.pdf").write_bytes(good[: len(good) // 3])
    (out / "corrupt_random.png").write_bytes(bytes(rng.getrandbits(8) for _ in range(4096)))
    (out / "corrupt_fake.xlsx").write_bytes(b"this is not a spreadsheet\n" * 20)
    (out / "corrupt_empty.jpg").write_bytes(b"")
    for f in ["corrupt_truncated.pdf", "corrupt_random.png", "corrupt_fake.xlsx", "corrupt_empty.jpg"]:
        labels[f] = {"expected": None, "expect_failure": True, "expected_issues": [], "category": "corrupted"}

    (out / "labels.json").write_text(json.dumps(labels, indent=2, default=str))
    print(f"wrote {len(labels)} files to {out}")


if __name__ == "__main__":
    main()
