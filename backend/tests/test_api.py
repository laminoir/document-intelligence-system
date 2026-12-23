"""The whole service: upload over HTTP, background jobs, PostgreSQL, results over HTTP."""
import csv
import io
import re

import pytest


def first_invoice(clients, doc):
    return clients["viewer"].get(f"/api/invoices/{doc['invoice_list'][0]['id']}").json()


def test_mixed_upload_from_start_to_result(clients, send, pdf, scan, xlsx, register):
    docs = send(("a.pdf", pdf()), ("b.png", scan(pdf({"number": "INV-2002"}))),
                ("c.xlsx", xlsx({"Jan": [["Invoice No", "Date", "Supplier", "Currency", "Total"], ["X-1", "2026-01-05", "East", "USD", 5]],
                                 "Feb": [["Invoice No", "Date", "Supplier", "Currency", "Total"], ["X-2", "2026-02-05", "East", "USD", 6]]})),
                ("d.csv", register("A-1,2026-03-12,North,Acme,EUR,10.00,2.00,12.00")), ("e.pdf", b"%PDF-1.4 broken"), ("f.txt", b"hi"))
    assert [d.get("status") for d in docs] == ["done", "done", "done", "done", "failed", None]
    assert docs[4]["error_code"] == "corrupted" and docs[5]["code"] == "unsupported_type"
    assert [i["invoice_number"] for i in docs[2]["invoice_list"]] == ["X-1", "X-2"]
    r = first_invoice(clients, docs[0])
    assert (r["status"], r["total"], r["invoice_date"], r["supplier_name"]) == ("passed", "72.00", "2026-03-12", "Northwind Paper Ltd")
    assert first_invoice(clients, docs[1])["invoice_number"] == "INV-2002"
    assert [h["stage"] for h in reversed(docs[0]["history"])] == ["uploaded", "opened", "read", "split", "extracted", "finished"]


def test_status_and_progress_while_waiting(clients, send, pdf):
    from app import pipeline
    d = send(("a.pdf", pdf(*({"number": f"N{i}"} for i in range(6)))), process=False)[0]
    assert (d["status"], d["progress"]) == ("queued", 0)
    pipeline.run_one(["prepare"])
    pipeline.run_one(["pages"])
    d = clients["viewer"].get(f"/api/documents/{d['id']}").json()
    assert d["status"] == "reading" and d["pages"] == {"done": 3, "pending": 3} and d["progress"] == 25


def test_page_image_text_and_original(clients, send, pdf, scan):
    data = pdf()
    a, b = send(("a.pdf", data), ("b.png", scan(data)))
    v = clients["viewer"]
    for d in (a, b):
        r = v.get(f"/api/documents/{d['id']}/pages/1/image")
        assert r.headers["content-type"] == "image/jpeg" and r.content[:2] == b"\xff\xd8"
        assert "INV-1001" in v.get(f"/api/documents/{d['id']}/pages/1").json()["text"]
    assert v.get(f"/api/documents/{a['id']}/file").content == data
    assert v.get(f"/api/documents/{a['id']}/pages/9/image").status_code == 404


def test_correction_reruns_the_rules_and_keeps_history(clients, send, pdf):
    d = send(("a.pdf", pdf({"total": "75.00"})))[0]
    r = first_invoice(clients, d)
    assert r["status"] == "needs_review" and "total_mismatch" in {i["code"] for i in r["issues"]}
    url, me = f"/api/invoices/{r['id']}", clients["reviewer"]
    assert me.patch(url, json={"version": r["version"], "fields": {"total": "abc"}}).status_code == 422
    fixed = me.patch(url, json={"version": r["version"], "fields": {"total": "72.00"}}).json()
    assert fixed["status"] == "passed" and fixed["fields"]["total"]["status"] == "corrected"
    assert [(c["field"], c["old"], c["new"], c["by"]) for c in fixed["corrections"]] == [("total", "75.00", "72.00", "reviewer@example.com")]
    # A second reviewer who still has the old version open must not overwrite this.
    assert me.patch(url, json={"version": r["version"], "fields": {"total": "1.00"}}).status_code == 409


def test_correcting_line_items(clients, send, pdf):
    r = first_invoice(clients, send(("a.pdf", pdf({"items": [("Paper", "10", "4.50", "46.00")], "subtotal": "45.00", "tax": "9.00", "total": "54.00"})))[0])
    assert "line_math" in {i["code"] for i in r["issues"]}
    item = {"description": "Paper", "quantity": "10", "unit_price": "4.50", "amount": "45.00"}
    r = clients["reviewer"].patch(f"/api/invoices/{r['id']}", json={"version": r["version"], "line_items": [item]}).json()
    assert r["status"] == "passed" and r["line_items"][0]["page"] == 1


def test_review_queue_order_and_approval(clients, send, pdf):
    send(("a.pdf", pdf({"number": "S-1", "date": None})), ("b.pdf", pdf({"number": "B-1", "date": None, "items": [("X", "1", "900.00", "900.00")], "subtotal": "900.00", "tax": "0.00", "total": "900.00"})),
         ("c.pdf", pdf({"number": "NT-1", "total": None})), ("d.pdf", pdf({"number": "F-1"})))
    q = clients["viewer"].get("/api/review").json()
    assert [i["invoice_number"] for i in q["items"]] == ["NT-1", "B-1", "S-1"]
    i = clients["viewer"].get(f"/api/invoices/{q['items'][1]['id']}").json()
    assert clients["reviewer"].post(f"/api/invoices/{i['id']}/approve", json={"version": i["version"]}).json()["status"] == "approved"
    assert clients["viewer"].get("/api/review").json()["total"] == 2
    assert clients["viewer"].get("/api/review?category=duplicate").json()["total"] == 0


def test_duplicates(clients, send, pdf):
    same = pdf()
    a = send(("a.pdf", same))[0]
    again = send(("copy.pdf", same))[0]
    assert again["code"] == "already_uploaded" and again["document_id"] == a["id"]
    b, c, other = send(("b.pdf", pdf(notes=["Second copy"])), ("c.pdf", pdf({"number": "INV-1001-B"})), ("d.pdf", pdf({"supplier": "Unrelated Farm", "customer": "Someone"})))
    assert first_invoice(clients, a)["status"] == "passed"
    assert "duplicate" in {i["code"] for i in first_invoice(clients, b)["issues"]}
    assert "possible_duplicate" in {i["code"] for i in first_invoice(clients, c)["issues"]}
    assert first_invoice(clients, other)["status"] == "passed"


def test_ledger_row_is_not_a_duplicate_of_its_invoice(clients, send, pdf, register):
    row = "INV-1001,2026-03-12,Northwind Paper Ltd,Acme Schools,EUR,60.00,12.00,72.00"
    docs = send(("a.pdf", pdf()), ("ledger.csv", register(row)), ("ledger2.csv", register(row, "")))
    assert [d["invoice_list"][0]["status"] for d in docs] == ["passed", "passed", "needs_review"]


def test_search_filters_words_and_meaning(clients, send, pdf):
    send(("a.pdf", pdf({"number": "F-1", "supplier": "Hartwell", "items": [("Oak desk", "1", "60.00", "60.00")]})),
         ("b.pdf", pdf({"number": "F-2", "supplier": "Bitstream", "currency": "USD", "items": [("Cloud hosting", "1", "60.00", "60.00")]})))
    find = lambda **p: [i["invoice_number"] for i in clients["viewer"].get("/api/search", params=p).json()["items"]]
    assert find(q="hosting", mode="keyword") == ["F-2"]
    assert find(q="F-1") [0] == "F-1"
    assert find(q="office furniture", mode="keyword") == []
    assert find(q="office furniture", mode="meaning")[0] == "F-1"
    assert find(supplier="hart") == ["F-1"] and find(currency="usd") == ["F-2"] and find(min_total=73) == []
    assert find(supplier="%") == []
    assert sorted(find(date_from="2026-03-01", date_to="2026-03-31")) == ["F-1", "F-2"]


def test_pdf_against_spreadsheet(clients, send, pdf, register):
    a, b = send(("a.pdf", pdf({"number": "A-1"}, {"number": "A-2"}, {"number": "A-3"})),
                ("ledger.csv", register("A-1,2026-03-12,Northwind Paper Ltd,Acme Schools,EUR,60.00,12.00,72.00",
                                        "A-2,2026-03-12,Northwind Paper Ltd,Acme Schools,EUR,60.00,12.00,72.90", "A-7,2026-03-12,Northwind Paper Ltd,Acme Schools,EUR,1.00,0.00,1.00")))
    r = clients["viewer"].post("/api/compare", json={"a": [a["id"]], "b": [b["id"]]}).json()
    assert r["summary"] == {"matched": 1, "different": 1, "only_a": 1, "only_b": 1, "unclear": 0}
    assert clients["viewer"].post("/api/compare", json={"a": [a["id"]], "b": [a["id"]]}).status_code == 422


def test_page_groups_and_columns(clients, send, work, pdf, register):
    a, b = send(("a.pdf", pdf({"number": "A-1"}, {"number": "A-2"})), ("b.csv", register("Z-1,2026-03-12,N,EUR,99,12.00", head="Invoice No,Date,Supplier,Currency,Total,Payable now")))
    me = clients["reviewer"]
    assert me.put(f"/api/documents/{a['id']}/page-groups", json={"groups": [[1, 5]]}).status_code == 422
    assert me.put(f"/api/documents/{a['id']}/page-groups", json={"groups": [[1, 2]]}).status_code == 202
    assert me.get(f"/api/documents/{b['id']}/columns").json()["sheets"][0]["mapping"]["total"] == "Total"
    assert me.put(f"/api/documents/{b['id']}/columns", json={"mapping": {"total": "Payable now"}}).status_code == 202
    work()
    assert me.get(f"/api/documents/{a['id']}").json()["invoice_list"][0]["pages"] == [1, 2]
    assert me.get(f"/api/documents/{b['id']}").json()["invoice_list"][0]["total"] == "12.00"


def test_export_disarms_formulas(clients, send, register):
    send(("a.csv", register('A-1,2026-03-12,"=HYPERLINK(""http://x"")",Acme,EUR,10.00,2.00,12.00', "A-2,2026-03-12,South,Acme,EUR,10.00,2.00,12.00")))
    rows = list(csv.DictReader(io.StringIO(clients["viewer"].get("/api/export.csv?status=all").text)))
    assert {r["invoice_number"]: r["supplier_name"][:2] for r in rows}["A-2"] == "So"
    assert not any(v.startswith("=") for r in rows for v in r.values())


# ---- access
def test_roles(clients, send, pdf):
    d = send(("a.pdf", pdf()))[0]
    i = d["invoice_list"][0]["id"]
    v = clients["viewer"]
    assert v.post("/api/documents", files=[("files", ("x.pdf", pdf()))]).status_code == 403
    assert v.patch(f"/api/invoices/{i}", json={"version": 1}).status_code == 403
    assert clients["reviewer"].delete(f"/api/documents/{d['id']}").status_code == 403
    assert clients["admin"].delete(f"/api/documents/{d['id']}").status_code == 200
    assert v.get(f"/api/documents/{d['id']}").status_code == 404 and v.get(f"/api/invoices/{i}").status_code == 404


def test_delete_leaves_no_content_behind(clients, send, work, pdf, scan, monkeypatch):
    from sqlalchemy import text
    from app import extract
    from app.config import settings
    from app.db import session
    monkeypatch.setattr(settings(), "extractor", "local")
    monkeypatch.setitem(extract.PROVIDERS, "local", lambda user, items=True: {"supplier_name": {"v": "Northwind Paper Ltd", "l": 1}, "items": []})
    d = send(("a.png", scan(pdf())))[0]
    tables = ("ai_cache", "pages", "invoices", "issues", "jobs")
    count = lambda: [s.scalar(text(f"select count(*) from {t}")) for t in tables]
    with session() as s:
        assert all(count())
        clients["admin"].delete(f"/api/documents/{d['id']}")
        s.rollback()
        assert not any(count())
    assert not list((settings().data_dir / "files").glob("*")) or not (settings().data_dir / "pages" / d["id"]).exists()


def test_every_data_route_needs_sign_in(clients):
    from fastapi.testclient import TestClient
    from app.api import app
    anonymous = TestClient(app, headers={"X-Requested-With": "docintel"})
    open_routes = {"/api/login", "/api/logout", "/api/health"}
    checked = 0
    for path, methods in app.openapi()["paths"].items():
        if path.startswith("/api") and path not in open_routes:
            for m in methods:
                url = re.sub(r"\{number\}", "1", re.sub(r"\{id\}", "00000000-0000-0000-0000-000000000000", path))
                assert anonymous.request(m.upper(), url).status_code == 401, (m, path)
                checked += 1
    assert checked >= 18


def test_cross_site_request_and_password_guessing(clients):
    c = clients["reviewer"]
    r = c.post("/api/compare", json={"a": [], "b": []}, headers={"X-Requested-With": ""})
    assert r.status_code == 403
    codes = [c.post("/api/login", json={"email": "admin@example.com", "password": "no"}).status_code for _ in range(12)]
    assert codes[0] == 401 and codes[-1] == 429


@pytest.mark.parametrize("name", ["../../evil.pdf", "C:\\x\\evil.pdf"])
def test_file_name_cannot_choose_a_path(send, pdf, name):
    from app.config import settings
    assert send((name, pdf()))[0]["filename"] == "evil.pdf"
    assert all(re.fullmatch("[0-9a-f]{32}", p.name) for p in (settings().data_dir / "files").iterdir())
