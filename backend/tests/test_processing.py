"""Format detection, PDF / OCR / spreadsheet parsing and failure cases."""
import numpy as np
import pytest
from PIL import Image

from app.processing.detect import detect_kind
from app.processing.ocr import preprocess, skew_angle
from app.processing.router import parse_document
from app.processing.types import ProcessingError


@pytest.mark.parametrize("key,kind", [("digital_pdf", "pdf"), ("jpg", "jpeg"), ("png", "png"), ("tiff", "tiff"),
                                      ("xlsx", "xlsx"), ("xls", "xls"), ("csv", "csv")])
def test_detects_type_from_content(files, key, kind):
    assert detect_kind(files[key], files[key].name) == kind


def test_detection_ignores_misleading_extension(files, tmp_path):
    p = tmp_path / "invoice.png"
    p.write_bytes(files["digital_pdf"].read_bytes())
    assert detect_kind(p, p.name) == "pdf"


@pytest.mark.parametrize("key,code", [("empty_pdf", "empty_file"), ("fake_xlsx", "corrupted_file"),
                                      ("random_png", "corrupted_file"), ("docx", "unsupported_type")])
def test_detection_rejects_bad_files(files, key, code):
    with pytest.raises(ProcessingError) as e:
        detect_kind(files[key], files[key].name)
    assert e.value.code == code


def test_digital_pdf_uses_text_layer(files, truth):
    doc = parse_document(files["digital_pdf"], "digital.pdf")
    assert doc.ocr_pages == 0 and doc.pages[0].method == "text"
    assert truth["digital_pdf"]["supplier_name"] in doc.text


def test_multipage_pdf_keeps_every_page(files, truth):
    doc = parse_document(files["multipage_pdf"], "multi.pdf")
    assert len(doc.pages) >= 2
    assert [p.page_no for p in doc.pages] == list(range(1, len(doc.pages) + 1))
    for item in truth["multipage_pdf"]["line_items"][-3:]:
        assert item["description"] in doc.text


def test_scanned_pdf_falls_back_to_ocr(files, truth):
    doc = parse_document(files["scanned_pdf"], "scanned.pdf")
    assert doc.ocr_pages == len(doc.pages) == 1
    assert doc.ocr_confidence and doc.ocr_confidence > 70
    assert truth["scanned_pdf"]["invoice_number"] in doc.text


@pytest.mark.parametrize("key", ["jpg", "png"])
def test_image_ocr(files, truth, key):
    doc = parse_document(files[key], files[key].name)
    assert doc.pages[0].method == "ocr"
    assert truth[key]["invoice_number"] in doc.text


def test_multi_frame_tiff(files):
    doc = parse_document(files["tiff"], "multi.tiff")
    assert len(doc.pages) == 2 and all(p.text for p in doc.pages)


def test_xlsx_reads_all_sheets(files, truth):
    doc = parse_document(files["xlsx"], "form.xlsx")
    assert [p.label for p in doc.pages] == ["Invoice", "Line Items"]
    assert any(t.rows for t in doc.tables)
    assert truth["xlsx"]["line_items"][0]["description"] in doc.text


def test_xls_legacy(files, truth):
    doc = parse_document(files["xls"], "legacy.xls")
    assert truth["xls"]["invoice_number"] in doc.text


def test_csv_semicolon_european(files):
    doc = parse_document(files["csv_eu"], "eu.csv")
    assert doc.tables[0].header[0] == "Inv #" and doc.tables[0].rows


@pytest.mark.parametrize("key", ["truncated_pdf", "random_png", "fake_xlsx", "empty_pdf"])
def test_corrupted_files_raise_processing_error(files, key):
    with pytest.raises(ProcessingError):
        parse_document(files[key], files[key].name)


def test_skew_estimate_recovers_rotation(files):
    img = Image.open(files["png"]).convert("L")
    rotated = img.rotate(3, expand=True, fillcolor=255)
    arr = np.array(rotated)
    angle = skew_angle(arr)
    assert abs(abs(angle) - 3) <= 0.5


def test_preprocess_upscales_low_resolution(files):
    img = Image.open(files["png"]).convert("L")
    small = img.resize((img.width // 3, img.height // 3))
    out = preprocess(small)
    assert max(out.shape) >= 1500 and set(np.unique(out)) <= {0, 255}
