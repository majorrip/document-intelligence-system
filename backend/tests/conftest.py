import importlib.util
import os
import random
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_tmp = Path(tempfile.mkdtemp(prefix="docintel-test-"))
os.environ.update({
    "DATABASE_URL": os.environ.get("TEST_DATABASE_URL", "postgresql+psycopg://postgres:postgres@localhost:5432/docintel_test"),
    "SYNC_PROCESSING": "true", "DATA_DIR": str(_tmp / "data"), "EXTRACTOR": "heuristic",
    "ANTHROPIC_API_KEY": "", "API_KEY": "", "EMBEDDING_PROVIDER": "local",
})
sys.path.insert(0, str(ROOT / "backend"))

_spec = importlib.util.spec_from_file_location("gen", ROOT / "scripts" / "generate_dataset.py")
gen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gen)


def _ensure_db():
    import psycopg
    from sqlalchemy.engine import make_url

    url = make_url(os.environ["DATABASE_URL"])
    admin = psycopg.connect(host=url.host, port=url.port or 5432, user=url.username, password=url.password,
                            dbname="postgres", autocommit=True)
    with admin:
        if not admin.execute("SELECT 1 FROM pg_database WHERE datname=%s", (url.database,)).fetchone():
            admin.execute(f'CREATE DATABASE "{url.database}"')


@pytest.fixture(scope="session")
def files() -> dict[str, Path]:
    """Generate one fixture per supported format (plus broken ones) with ground truth."""
    rng = random.Random(1234)
    d = _tmp / "fixtures"
    d.mkdir()
    out, truth = {}, {}

    def inv(n=None):
        return gen.make_invoice(rng, rng.randint(1, 999), n)

    i = inv(); gen.draw_pdf(i, 0, d / "digital.pdf"); out["digital_pdf"] = d / "digital.pdf"; truth["digital_pdf"] = i
    i = inv(45); gen.draw_pdf(i, 1, d / "multi.pdf"); out["multipage_pdf"] = d / "multi.pdf"; truth["multipage_pdf"] = i
    i = inv(); gen.draw_pdf(i, 3, d / "_t.pdf")
    pages = gen.pdf_to_images(d / "_t.pdf", 200)
    gen.images_to_pdf([gen.degrade(p, rng, 1) for p in pages], d / "scanned.pdf"); out["scanned_pdf"] = d / "scanned.pdf"; truth["scanned_pdf"] = i
    gen.degrade(pages[0], rng, 1).save(d / "photo.jpg", quality=75); out["jpg"] = d / "photo.jpg"; truth["jpg"] = i
    pages[0].save(d / "clean.png"); out["png"] = d / "clean.png"; truth["png"] = i
    im = gen.degrade(pages[0], rng, 1)
    im.save(d / "multi.tiff", save_all=True, append_images=[im.copy()]); out["tiff"] = d / "multi.tiff"; truth["tiff"] = i
    i = inv(); gen.write_xlsx_form(i, d / "form.xlsx", multi_sheet=True); out["xlsx"] = d / "form.xlsx"; truth["xlsx"] = i
    i = inv(); gen.write_xls(i, d / "legacy.xls"); out["xls"] = d / "legacy.xls"; truth["xls"] = i
    i = inv(); gen.write_csv(i, d / "flat.csv"); out["csv"] = d / "flat.csv"; truth["csv"] = i
    i = inv(); gen.write_csv_eu(i, d / "eu.csv"); out["csv_eu"] = d / "eu.csv"; truth["csv_eu"] = i
    i = inv(); gen.draw_pdf(i, 3, d / "no_number.pdf", printed={"invoice_number": None}); out["no_number_pdf"] = d / "no_number.pdf"; truth["no_number_pdf"] = i

    good = (d / "digital.pdf").read_bytes()
    (d / "truncated.pdf").write_bytes(good[: len(good) // 3]); out["truncated_pdf"] = d / "truncated.pdf"
    (d / "random.png").write_bytes(os.urandom(3000)); out["random_png"] = d / "random.png"
    (d / "fake.xlsx").write_bytes(b"not a spreadsheet" * 10); out["fake_xlsx"] = d / "fake.xlsx"
    (d / "empty.pdf").write_bytes(b""); out["empty_pdf"] = d / "empty.pdf"
    (d / "notes.docx").write_bytes(b"PK\x03\x04 not supported"); out["docx"] = d / "notes.docx"
    out["_truth"] = truth  # type: ignore[assignment]
    return out


@pytest.fixture(scope="session")
def truth(files):
    return files["_truth"]


@pytest.fixture(scope="session")
def app_client():
    _ensure_db()
    from fastapi.testclient import TestClient
    from sqlalchemy import text

    from app.db import engine, init_db

    with engine.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
    init_db()
    from app.main import app

    with TestClient(app) as client:
        yield client
