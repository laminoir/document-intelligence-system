"""Small real documents, made with ordinary libraries."""
import io

import openpyxl
import pypdfium2 as pdfium
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas


def invoice_pdf(*invoices, notes=()):
    """Each invoice is a dict; missing keys use the defaults. One page each."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    for given in invoices or ({},):
        d = dict(number="INV-1001", date="12 March 2026", supplier="Northwind Paper Ltd", customer="Acme Schools", currency="EUR",
                 items=[("Copy paper A4", "10", "4.50", "45.00"), ("Stapler", "2", "7.50", "15.00")],
                 subtotal="60.00", tax="12.00", total="72.00") | given
        y = 790
        c.setFont("Helvetica-Bold", 17)
        c.drawString(60, y, d["supplier"])
        c.setFont("Helvetica", 11)
        for label, v in (("Invoice No:", d["number"]), ("Invoice Date:", d["date"])):
            if v:
                y -= 26
                c.drawString(60, y, f"{label} {v}")
        y -= 34
        c.drawString(60, y, "Bill To:")
        c.drawString(60, y - 16, d["customer"])
        y -= 56
        for x, h in zip((60, 300, 370, 470), ("Description", "Qty", "Unit Price", "Amount")):
            c.drawString(x, y, h)
        for row in d["items"]:
            y -= 20
            for x, v in zip((60, 300, 370, 470), row):
                c.drawString(x, y, v)
        y -= 14
        for label, k in (("Subtotal", "subtotal"), ("Tax", "tax"), ("Total", "total")):
            if d[k]:
                y -= 20
                c.drawString(370, y, label)
                c.drawString(470, y, f"{d['currency']} {d[k]}" if k == "total" else d[k])
        for n in notes:
            y -= 22
            c.drawString(60, y, n)
        c.showPage()
    c.save()
    return buf.getvalue()


def scan_of(pdf_bytes, fmt="PNG", turn=0.0, dpi=170):
    image = pdfium.PdfDocument(pdf_bytes)[0].render(scale=dpi / 72).to_pil().convert("L")
    if turn:
        image = image.rotate(turn, expand=True, fillcolor=255)
    buf = io.BytesIO()
    image.save(buf, fmt)
    return buf.getvalue()


def invoice_xlsx(sheets):
    book = openpyxl.Workbook()
    book.remove(book.active)
    for name, rows in sheets.items():
        ws = book.create_sheet(name)
        for r in rows:
            ws.append(r)
    buf = io.BytesIO()
    book.save(buf)
    return buf.getvalue()


def csv_register(*rows, head="Invoice No,Invoice Date,Supplier,Customer,Currency,Subtotal,Tax,Total"):
    return "\n".join([head, *rows]).encode()
