"""File intake, digital PDF text, OCR and spreadsheets."""
import io
import zipfile

import pytest

from app.config import settings
from app.core import process_file, read_pages
from app.errors import DocumentError
from app.intake import identify
from app.readers import count_pages, read_sheets


def text_of_page(path, kind, n=1):
    r = dict(read_pages(path, kind, [n]))[n]
    if isinstance(r, Exception):
        raise r
    return r


# ---- what is accepted
def code(name, data):
    with pytest.raises(DocumentError) as e:
        identify(name, data)
    return e.value.code


def test_type_is_decided_by_content(pdf, scan):
    assert identify("a.PDF", pdf()) == "pdf"
    assert identify("a.jpeg", scan(pdf(), "JPEG")) == "image"
    assert code("a.pdf", scan(pdf())) == "content_mismatch"
    assert code("a.csv", pdf()) == "content_mismatch"
    assert code("a.exe", b"MZ") == "unsupported_type"
    assert code("a.pdf", b"") == "empty_file"
    assert code("a.png", b"not an image") == "corrupted"


def test_archive_that_is_not_a_workbook_or_is_a_bomb(monkeypatch):
    def archive(name, size):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(name, b"0" * size)
        return b.getvalue()
    assert code("a.xlsx", archive("hello.txt", 5)) == "content_mismatch"
    monkeypatch.setattr(settings(), "max_unzipped_mb", 1)
    assert code("a.xlsx", archive("xl/workbook.xml", 2_000_000)) == "too_large"


# ---- PDF
def test_digital_pdf_keeps_columns_and_positions(pdf, tmp_file):
    r = text_of_page(tmp_file("a.pdf", pdf()), "pdf")
    assert r.method == "text"
    row = next(l for l in r.lines if "Copy paper" in l["t"])
    assert [s["t"] for s in row["s"]] == ["Copy paper A4", "10", "4.50", "45.00"]
    assert all(0 <= v <= 1 for s in row["s"] for v in s["b"])


def test_every_page_is_read(pdf, tmp_file):
    p = tmp_file("a.pdf", pdf(*({"number": f"N-{i}"} for i in range(5))))
    assert count_pages(p, "pdf") == 5
    assert [n for n, r in read_pages(p, "pdf", [1, 2, 3, 4, 5]) if f"N-{n - 1}" in r.text] == [1, 2, 3, 4, 5]


@pytest.mark.parametrize("cut", [0.2, 0.6])
def test_damaged_pdf_gives_a_clear_error_or_partial_text(pdf, tmp_file, cut):
    data = pdf({}, {})
    p = tmp_file("a.pdf", data[:int(len(data) * cut)])
    with pytest.raises(DocumentError) as e:
        for n in range(1, count_pages(p, "pdf") + 1):
            text_of_page(p, "pdf", n)
    assert e.value.code in ("corrupted", "page_damaged")


def test_password_protected_pdf(tmp_file):
    from reportlab.lib.pdfencrypt import StandardEncryption
    from reportlab.pdfgen import canvas
    b = io.BytesIO()
    c = canvas.Canvas(b, encrypt=StandardEncryption("secret", canPrint=0))
    c.drawString(50, 700, "x")
    c.save()
    with pytest.raises(DocumentError) as e:
        count_pages(tmp_file("a.pdf", b), "pdf")
    assert e.value.code == "encrypted"


# ---- OCR
@pytest.mark.parametrize("fmt, name", [("PNG", "a.png"), ("JPEG", "a.jpg"), ("TIFF", "a.tiff")])
def test_ocr_reads_images(pdf, scan, tmp_file, fmt, name):
    r = text_of_page(tmp_file(name, scan(pdf(), fmt)), "image")
    assert r.method == "ocr" and r.confidence > 0.8
    for wanted in ("INV-1001", "Northwind Paper Ltd", "45.00", "72.00"):
        assert wanted in r.text


@pytest.mark.parametrize("turn", [3, -4, 90, 180])
def test_ocr_straightens_tilted_and_turned_scans(pdf, scan, tmp_file, turn):
    r = text_of_page(tmp_file("a.png", scan(pdf(), turn=turn)), "image")
    assert "INV-1001" in r.text and "72.00" in r.text


def test_scanned_pdf_goes_to_ocr(pdf, scan, tmp_file):
    from PIL import Image
    b = io.BytesIO()
    Image.open(io.BytesIO(scan(pdf()))).save(b, "PDF", resolution=170)
    r = text_of_page(tmp_file("a.pdf", b), "pdf")
    assert r.method == "ocr" and "INV-1001" in r.text


def test_multi_page_tiff(pdf, scan, tmp_file):
    from PIL import Image
    a, b = (Image.open(io.BytesIO(scan(pdf({"number": n})))) for n in ("AA-1", "BB-2"))
    out = io.BytesIO()
    a.save(out, "TIFF", save_all=True, append_images=[b])
    p = tmp_file("a.tiff", out)
    assert count_pages(p, "image") == 2
    assert "BB-2" in text_of_page(p, "image", 2).text


def test_cut_off_image(pdf, scan, tmp_file):
    data = scan(pdf())
    with pytest.raises(DocumentError) as e:
        text_of_page(tmp_file("a.png", data[: len(data) // 3]), "image")
    assert e.value.code == "page_damaged"


def test_blank_image_gives_no_invented_text(tmp_file):
    from PIL import Image
    b = io.BytesIO()
    Image.new("L", (900, 1200), 255).save(b, "PNG")
    p = tmp_file("a.png", b)
    assert text_of_page(p, "image").lines == []
    assert process_file(p, "image")["invoices"] == []


# ---- spreadsheets
def test_all_sheets_with_cell_references(xlsx, tmp_file):
    from datetime import datetime
    p = tmp_file("a.xlsx", xlsx({"One": [["Total", 12.5]], "Two": [[None, datetime(2026, 3, 12)]]}))
    assert read_sheets(p, "xlsx") == [("One", [["Total", "12.5"]]), ("Two", [["", "2026-03-12"]])]
    assert text_of_page(p, "xlsx", 2).lines[0]["s"][0]["cell"] == "B1"


def test_old_excel_format(tmp_file):
    import xlwt
    book = xlwt.Workbook()
    book.add_sheet("S").write(0, 0, "Invoice")
    b = io.BytesIO()
    book.save(b)
    assert read_sheets(tmp_file("a.xls", b), "xls") == [("S", [["Invoice"]])]


@pytest.mark.parametrize("data", ["Nom;Prix\nCafé;1,50".encode("cp1252"), "Nom;Prix\nCafé;1,50".encode("utf-8-sig"), "Nom;Prix\nCafé;1,50".encode("utf-16")])
def test_csv_encodings_and_separators(tmp_file, data):
    assert read_sheets(tmp_file("a.csv", data), "csv")[0][1] == [["Nom", "Prix"], ["Café", "1,50"]]


def test_register_becomes_one_invoice_per_row(register, tmp_file):
    p = tmp_file("a.csv", register("A-1,2026-03-12,North,Acme,EUR,10.00,2.00,12.00", "A-2,2026-03-13,South,Acme,EUR,20.00,4.00,24.00", ",,,,,30.00,6.00,36.00"))
    inv = process_file(p, "csv")["invoices"]
    assert [i["fields"]["invoice_number"]["value"] for i in inv] == ["A-1", "A-2"]
    assert inv[1]["fields"]["total"]["cell"] == "H3"


def test_rows_that_share_a_number_are_line_items(register, tmp_file):
    p = tmp_file("a.csv", register("A-1,2026-03-12,North,EUR,Pens,2,1.00,2.00,5.00", "A-1,2026-03-12,North,EUR,Ink,1,3.00,3.00,5.00",
                                   head="Invoice No,Date,Supplier,Currency,Item,Qty,Unit Price,Line Total,Total"))
    inv = process_file(p, "csv")["invoices"]
    assert len(inv) == 1 and [i["description"] for i in inv[0]["items"]] == ["Pens", "Ink"]


def test_person_can_correct_the_column_mapping(register, tmp_file):
    p = tmp_file("a.csv", register("A-1,2026-03-12,North,EUR,99,12.00", head="Invoice No,Date,Supplier,Currency,Total,Payable now"))
    get = lambda **o: process_file(p, "csv", options=o)["invoices"][0]["fields"]["total"]["value"]
    assert get() == "99.00"
    assert get(column_map={"total": "Payable now"}) == "12.00"
