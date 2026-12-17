"""End-to-end API tests: upload -> background processing (inline) -> results/search/corrections."""
import pytest


def upload(client, *paths, **kw):
    files = [("files", (p.name, p.read_bytes())) for p in paths]
    return client.post("/api/documents", files=files, **kw)


@pytest.fixture(scope="module")
def docs(app_client, files):
    r = upload(app_client, files["digital_pdf"], files["xlsx"], files["csv"], files["truncated_pdf"], files["no_number_pdf"])
    assert r.status_code == 202, r.text
    return {a["filename"]: a["id"] for a in r.json()["accepted"]}


def test_health(app_client):
    assert app_client.get("/health").json() == {"status": "ok"}


def test_upload_processes_documents(app_client, docs, truth):
    st = app_client.get(f"/api/documents/{docs['digital.pdf']}/status").json()
    assert st["status"] in ("completed", "needs_review") and st["attempts"] == 1
    res = app_client.get(f"/api/documents/{docs['digital.pdf']}/result").json()
    exp = truth["digital_pdf"]
    assert res["invoice_number"] == exp["invoice_number"] and res["total"] == pytest.approx(exp["total"])
    assert len(res["line_items"]) == len(exp["line_items"])
    # a clean invoice may only carry a "day/month order is ambiguous" warning, never an error
    assert all(i["severity"] == "warning" and i["field"] == "invoice_date" for i in res["validation"])


def test_corrupted_upload_fails_visibly(app_client, docs):
    d = app_client.get(f"/api/documents/{docs['truncated.pdf']}").json()
    assert d["status"] == "failed" and d["error"].startswith("corrupted_file")


def test_missing_field_flags_review(app_client, docs):
    d = app_client.get(f"/api/documents/{docs['no_number.pdf']}").json()
    assert d["status"] == "needs_review" and d["needs_review"]
    assert any(i["code"] == "missing_field" and i["field"] == "invoice_number" for i in d["issues"])
    res = app_client.get(f"/api/documents/{docs['no_number.pdf']}/result").json()
    assert res["invoice_number"] is None and "invoice_number" in res["uncertain_fields"]


def test_unsupported_type_rejected(app_client, files):
    r = upload(app_client, files["docx"])
    assert r.status_code == 415


def test_partial_batch_reports_rejections(app_client, files):
    r = upload(app_client, files["png"], files["docx"])
    assert r.status_code == 202
    body = r.json()
    assert len(body["accepted"]) == 1 and body["rejected"][0]["filename"] == "notes.docx"


def test_size_limit(app_client, files, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "max_upload_mb", 0)
    r = upload(app_client, files["csv"])
    assert r.status_code == 400 and "limit" in r.text


def test_duplicate_invoice_detected(app_client, files, docs):
    r = upload(app_client, files["digital_pdf"])
    new_id = r.json()["accepted"][0]["id"]
    d = app_client.get(f"/api/documents/{new_id}").json()
    found = {i["code"] for i in d["issues"]}
    assert {"duplicate_invoice", "duplicate_file"} <= found and d["status"] == "needs_review"


def test_list_and_filters(app_client, docs, truth):
    all_ = app_client.get("/api/documents", params={"limit": 200}).json()
    assert all_["total"] >= 5
    failed = app_client.get("/api/documents", params={"status": "failed"}).json()
    assert all(d["status"] == "failed" for d in failed["items"]) and failed["total"] >= 1
    sup = truth["xlsx"]["supplier_name"]
    by_sup = app_client.get("/api/documents", params={"supplier": sup[:6]}).json()
    assert any(d["supplier_name"] == sup for d in by_sup["items"])
    assert app_client.get("/api/documents", params={"status": "bogus"}).status_code == 422
    big = app_client.get("/api/documents", params={"min_total": 10**9}).json()
    assert big["total"] == 0


@pytest.mark.parametrize("mode", ["keyword", "semantic", "hybrid"])
def test_search_modes(app_client, docs, truth, mode):
    exp = truth["csv"]
    r = app_client.get("/api/search", params={"q": exp["invoice_number"] if mode == "keyword" else exp["line_items"][0]["description"], "mode": mode})
    assert r.status_code == 200
    ids = [h["document"]["id"] for h in r.json()["results"]]
    assert docs["flat.csv"] in ids


def test_search_with_filter_and_injection_safe(app_client, docs):
    r = app_client.get("/api/search", params={"q": "'; DROP TABLE documents; --", "mode": "hybrid"})
    assert r.status_code == 200
    r = app_client.get("/api/search", params={"q": "invoice", "status": "failed", "mode": "keyword"})
    assert all(h["document"]["status"] == "failed" for h in r.json()["results"])


def test_manual_correction_versions_and_revalidates(app_client, docs):
    doc_id = docs["no_number.pdf"]
    r = app_client.patch(f"/api/documents/{doc_id}/extraction", json={"invoice_number": "INV-FIXED-1", "corrected_by": "reviewer@test"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["invoice_number"] == "INV-FIXED-1" and d["extraction"]["source"] == "manual" and d["extraction"]["version"] == 2
    assert d["extraction"]["changes"]["invoice_number"]["old"] is None
    assert not any(i["code"] == "missing_field" and i["field"] == "invoice_number" for i in d["issues"])
    hist = app_client.get(f"/api/documents/{doc_id}/history").json()
    assert [e["version"] for e in hist["extractions"]] == [1, 2]
    assert any(e["event"] == "corrected" for e in hist["events"])


def test_correction_validation(app_client, docs):
    doc_id = docs["digital.pdf"]
    assert app_client.patch(f"/api/documents/{doc_id}/extraction", json={}).status_code == 422
    assert app_client.patch(f"/api/documents/{doc_id}/extraction", json={"total": "lots"}).status_code == 422
    assert app_client.patch(f"/api/documents/{doc_id}/extraction", json={"hacker": 1}).status_code == 422
    r = app_client.patch(f"/api/documents/{doc_id}/extraction", json={"total": 1.0})
    assert any(i["code"] == "total_mismatch" for i in r.json()["issues"])


def test_reprocess_single_and_failed(app_client, docs):
    r = app_client.post(f"/api/documents/{docs['digital.pdf']}/reprocess")
    assert r.status_code == 202
    d = app_client.get(f"/api/documents/{docs['digital.pdf']}").json()
    assert d["attempts"] == 2 and d["status"] in ("completed", "needs_review")
    r = app_client.post("/api/jobs/reprocess-failed")
    assert docs["truncated.pdf"] in r.json()["requeued"]
    assert app_client.get(f"/api/documents/{docs['truncated.pdf']}").json()["status"] == "failed"


def test_pages_file_stats_and_404(app_client, docs):
    pages = app_client.get(f"/api/documents/{docs['form.xlsx']}/pages").json()
    assert [p["label"] for p in pages] == ["Invoice", "Line Items"]
    f = app_client.get(f"/api/documents/{docs['flat.csv']}/file")
    assert f.status_code == 200 and f.headers["x-content-type-options"] == "nosniff"
    s = app_client.get("/api/stats").json()
    assert s["documents"] >= 5 and "failed" in s["by_status"]
    assert app_client.get("/api/documents/00000000-0000-0000-0000-000000000000").status_code == 404
    assert app_client.get("/api/documents/not-a-uuid").status_code == 422


def test_api_key_enforced(app_client, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "api_key", "s3cret")
    assert app_client.get("/api/stats").status_code == 401
    assert app_client.get("/api/stats", headers={"X-API-Key": "wrong"}).status_code == 401
    assert app_client.get("/api/stats", headers={"X-API-Key": "s3cret"}).status_code == 200
