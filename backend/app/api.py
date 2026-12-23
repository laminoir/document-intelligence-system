"""REST API. Interactive documentation is at /docs."""
import csv
import hashlib
import io
import shutil
import threading
import uuid
from contextlib import asynccontextmanager
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import case, func, select, text
from sqlalchemy.exc import IntegrityError

from . import checks, compare, jobs, pipeline, readers, search, tables
from .auth import COOKIE, check_password, current_user, make_token, require, throttle
from .config import ROOT, settings
from .db import Correction, Document, Event, Invoice, Issue, Job, Page, User, init_db, session
from .errors import DocumentError
from .intake import identify
from .values import parse_amount, parse_currency, parse_date


@asynccontextmanager
async def lifespan(_):
    if not settings().secret_key:
        raise RuntimeError("DOCINTEL_SECRET_KEY is not set. scripts/run.py creates one for you.")
    (settings().data_dir / "files").mkdir(parents=True, exist_ok=True)
    init_db()
    yield


app = FastAPI(title="Document Intelligence", version="1.0", lifespan=lifespan)
_pdf_lock = threading.Lock()  # PDFium is not thread-safe


@app.middleware("http")
async def security_headers(request: Request, call_next):
    r = await call_next(request)
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["X-Frame-Options"] = "DENY"
    r.headers["Referrer-Policy"] = "same-origin"
    if not request.url.path.startswith(("/docs", "/openapi")):
        r.headers["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                                                "object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
    if request.url.path.startswith("/api"):
        r.headers.setdefault("Cache-Control", "no-store")
    return r


def db():
    s = session()
    try:
        yield s
    finally:
        s.close()


def get_or_404(s, model, id, **kw):
    row = s.get(model, id, **kw)
    if row is None:
        raise HTTPException(404, f"{model.__name__} not found.")
    return row


# ---------------------------------------------------------------- session
class Login(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


@app.post("/api/login", tags=["session"])
def login(body: Login, request: Request, response: Response, s=Depends(db)):
    throttle(request.client.host if request.client else "?")
    user = s.scalar(select(User).where(User.email == body.email.strip().lower()))
    if not check_password(body.password, user.password_hash if user else None):
        raise HTTPException(401, "Email or password is wrong.")
    response.set_cookie(COOKIE, make_token(user), httponly=True, samesite="strict", secure=settings().cookie_secure,
                        max_age=settings().session_hours * 3600)
    return {"email": user.email, "role": user.role}


@app.post("/api/logout", tags=["session"])
def logout(response: Response):
    response.delete_cookie(COOKIE)
    return {"ok": True}


@app.get("/api/me", tags=["session"])
def me(user: User = Depends(current_user)):
    return {"email": user.email, "role": user.role}


@app.get("/api/health", tags=["system"])
def health(s=Depends(db)):
    s.execute(text("select 1"))
    return {"ok": True}


# ---------------------------------------------------------------- documents
def document_json(s, doc, detail=False):
    pages = dict(s.execute(select(Page.status, func.count()).where(Page.document_id == doc.id).group_by(Page.status)).all())
    inv = dict(s.execute(select(Invoice.status, func.count()).where(Invoice.document_id == doc.id).group_by(Invoice.status)).all())
    done, total = pages.get("done", 0) + pages.get("failed", 0), sum(inv.values())
    extracted = total - inv.get("pending", 0)
    # Reading fills the first half of the bar and extraction the second.
    progress = 100 if doc.status in ("done", "partial", "failed") else round(
        50 * done / doc.page_count + (50 * extracted / total if total else 0)) if doc.page_count else 0
    out = {"id": str(doc.id), "filename": doc.filename, "kind": doc.kind, "size": doc.size, "status": doc.status,
           "progress": progress, "page_count": doc.page_count, "pages": pages, "invoices": inv,
           "error_code": doc.error_code, "error_message": doc.error_message,
           "created_at": doc.created_at, "finished_at": doc.finished_at}
    if detail:
        out["options"] = doc.options
        out["page_list"] = [{"number": p.number, "label": p.label, "method": p.method, "status": p.status, "error": p.error,
                             "confidence": p.confidence} for p in
                            s.scalars(select(Page).where(Page.document_id == doc.id).order_by(Page.number))]
        out["history"] = [{"stage": e.stage, "message": e.message, "ms": e.ms, "at": e.created_at} for e in
                          s.scalars(select(Event).where(Event.document_id == doc.id).order_by(Event.id.desc()).limit(200))]
        out["invoice_list"] = [invoice_row(i) for i in
                               s.scalars(select(Invoice).where(Invoice.document_id == doc.id).order_by(Invoice.segment))]
    return out


@app.post("/api/documents", status_code=202, tags=["documents"])
def upload(files: list[UploadFile] = File(...), user: User = Depends(require("reviewer")), s=Depends(db)):
    """Accept several files. Each is judged on its own: one bad file does not reject the others."""
    if len(files) > settings().max_files_per_upload:
        raise HTTPException(413, f"Upload at most {settings().max_files_per_upload} files at a time.")
    results, limit = [], settings().max_upload_mb * 1024 * 1024
    for f in files:
        name = Path((f.filename or "file").replace("\\", "/")).name[:200] or "file"
        try:
            data = f.file.read(limit + 1)
            if len(data) > limit:
                raise DocumentError("too_large", f"The file is larger than {settings().max_upload_mb} MB.")
            kind = identify(name, data)
            digest = hashlib.sha256(data).hexdigest()
            existing = s.scalar(select(Document).where(Document.sha256 == digest))
            if existing:
                results.append({"filename": name, "accepted": False, "code": "already_uploaded", "document_id": str(existing.id),
                                "message": f"This exact file was already uploaded as “{existing.filename}”."})
                continue
            stored = uuid.uuid4().hex  # never use a name chosen by the sender
            path = settings().data_dir / "files" / stored
            path.write_bytes(data)
            doc = Document(filename=name, stored_name=stored, sha256=digest, kind=kind, size=len(data), uploaded_by=user.id)
            s.add(doc)
            try:
                s.flush()
            except IntegrityError:  # the same file arrived twice at the same moment
                s.rollback()
                path.unlink(missing_ok=True)
                results.append({"filename": name, "accepted": False, "code": "already_uploaded", "message": "This exact file was already uploaded."})
                continue
            pipeline.event(s, doc.id, "uploaded", f"{len(data):,} bytes", user_id=user.id)
            jobs.add(s, doc.id, "prepare")
            s.commit()
            results.append({"filename": name, "accepted": True, "document_id": str(doc.id)})
        except DocumentError as e:
            results.append({"filename": name, "accepted": False, "code": e.code, "message": e.message})
    return {"files": results}


@app.get("/api/documents", tags=["documents"])
def list_documents(status: str | None = None, q: str | None = None, limit: int = Query(50, le=200), offset: int = Query(0, ge=0),
                   user: User = Depends(current_user), s=Depends(db)):
    sel = select(Document)
    if status:
        sel = sel.where(Document.status == status)
    if q:
        sel = sel.where(Document.filename.icontains(q, autoescape=True))
    total = s.scalar(select(func.count()).select_from(sel.subquery()))
    return {"total": total, "items": [document_json(s, d) for d in s.scalars(sel.order_by(Document.created_at.desc()).limit(limit).offset(offset))]}


@app.get("/api/documents/{id}", tags=["documents"])
def get_document(id: uuid.UUID, user: User = Depends(current_user), s=Depends(db)):
    """Status, progress, pages, invoices and processing history."""
    return document_json(s, get_or_404(s, Document, id), detail=True)


@app.get("/api/documents/{id}/pages/{number}", tags=["documents"])
def get_page(id: uuid.UUID, number: int, user: User = Depends(current_user), s=Depends(db)):
    p = s.scalar(select(Page).where(Page.document_id == id, Page.number == number))
    if not p:
        raise HTTPException(404, "Page not found.")
    return {"number": p.number, "label": p.label, "method": p.method, "text": p.text, "lines": p.lines,
            "confidence": p.confidence, "status": p.status, "error": p.error}


@app.get("/api/documents/{id}/pages/{number}/image", tags=["documents"])
def page_image(id: uuid.UUID, number: int, user: User = Depends(current_user), s=Depends(db)):
    doc = get_or_404(s, Document, id)
    cached = {"Cache-Control": "private, max-age=3600"}
    scan = pipeline.scan_path(doc.id, number)
    if scan.exists():
        return FileResponse(scan, media_type="image/jpeg", headers=cached)
    if doc.kind != "pdf" or not 1 <= number <= doc.page_count:
        raise HTTPException(404, "This page has no image.")
    with _pdf_lock:
        pdf = readers.open_pdf(pipeline.file_path(doc))
        try:
            image = readers.render(pdf[number - 1], 110).convert("RGB")
        finally:
            pdf.close()
    buf = io.BytesIO()
    image.save(buf, "JPEG", quality=85)
    return Response(buf.getvalue(), media_type="image/jpeg", headers=cached)


@app.get("/api/documents/{id}/file", tags=["documents"])
def original_file(id: uuid.UUID, user: User = Depends(current_user), s=Depends(db)):
    doc = get_or_404(s, Document, id)
    return FileResponse(pipeline.file_path(doc), filename=doc.filename, media_type="application/octet-stream")


class Reprocess(BaseModel):
    scope: Literal["failed", "all"] = "failed"


@app.post("/api/documents/{id}/reprocess", status_code=202, tags=["documents"])
def reprocess(id: uuid.UUID, body: Reprocess, user: User = Depends(require("reviewer")), s=Depends(db)):
    """Retry what failed, or start over. Starting over discards manual corrections."""
    doc = get_or_404(s, Document, id, with_for_update=True)
    if doc.status in ("queued", "reading", "extracting"):
        raise HTTPException(409, "This document is still being processed.")
    pipeline.reprocess(s, doc, body.scope == "all" or doc.status == "failed", user.id)
    s.commit()
    return {"ok": True}


class PageGroups(BaseModel):
    groups: list[tuple[int, int]] = Field(min_length=1, max_length=2000)


@app.put("/api/documents/{id}/page-groups", status_code=202, tags=["documents"])
def set_page_groups(id: uuid.UUID, body: PageGroups, user: User = Depends(require("reviewer")), s=Depends(db)):
    """Correct where one invoice ends and the next begins, for example [[1,2],[3,3]]."""
    doc = get_or_404(s, Document, id, with_for_update=True)
    if doc.kind not in ("pdf", "image"):
        raise HTTPException(422, "Only PDF and image files have page groups.")
    if doc.status in ("queued", "reading", "extracting"):
        raise HTTPException(409, "This document is still being processed.")
    last = 0
    for a, b in body.groups:
        if not last < a <= b <= doc.page_count:
            raise HTTPException(422, "Page ranges must be in order, must not overlap and must exist in the file.")
        last = b
    doc.options = {**doc.options, "page_groups": body.groups}
    _again(s, doc, "Page ranges changed", user)
    return {"ok": True}


@app.get("/api/documents/{id}/columns", tags=["documents"])
def get_columns(id: uuid.UUID, user: User = Depends(current_user), s=Depends(db)):
    """How spreadsheet columns were understood."""
    doc = get_or_404(s, Document, id)
    if doc.kind not in ("xlsx", "xls", "csv"):
        raise HTTPException(422, "Only spreadsheets have columns.")
    out = []
    for name, rows in readers.read_sheets(pipeline.file_path(doc), doc.kind):
        found = tables.find_register(rows, doc.options.get("column_map"))
        if found:
            out.append({"sheet": name, "headers": [h for h in rows[found[0]] if h],
                        "mapping": {f: rows[found[0]][i] for f, i in found[1].items()}})
    return {"sheets": out, "fields": list(tables.COLUMNS)}


class ColumnMap(BaseModel):
    mapping: dict[str, str] = Field(max_length=20)


@app.put("/api/documents/{id}/columns", status_code=202, tags=["documents"])
def set_columns(id: uuid.UUID, body: ColumnMap, user: User = Depends(require("reviewer")), s=Depends(db)):
    doc = get_or_404(s, Document, id, with_for_update=True)
    if doc.kind not in ("xlsx", "xls", "csv"):
        raise HTTPException(422, "Only spreadsheets have columns.")
    if set(body.mapping) - tables.COLUMNS.keys():
        raise HTTPException(422, "Unknown field name.")
    if doc.status in ("queued", "reading", "extracting"):
        raise HTTPException(409, "This document is still being processed.")
    doc.options = {**doc.options, "column_map": body.mapping}
    _again(s, doc, "Column mapping changed", user)
    return {"ok": True}


def _again(s, doc, why, user):
    for j in s.scalars(select(Job).where(Job.document_id == doc.id)):
        s.delete(j)
    doc.status, doc.finished_at, doc.error_code, doc.error_message = "extracting", None, None, None
    jobs.add(s, doc.id, "assemble")
    pipeline.event(s, doc.id, "restarted", why, user_id=user.id)
    s.commit()


@app.delete("/api/documents/{id}", tags=["documents"])
def delete_document(id: uuid.UUID, user: User = Depends(require("admin")), s=Depends(db)):
    """Delete the file, its pages, invoices and history. The deletion itself is recorded."""
    doc = get_or_404(s, Document, id)
    path, name = pipeline.file_path(doc), doc.filename
    s.delete(doc)
    pipeline.event(s, None, "deleted", f"{name} ({id})", user_id=user.id)
    s.commit()
    path.unlink(missing_ok=True)
    shutil.rmtree(pipeline.scan_path(id, 1).parent, ignore_errors=True)
    return {"ok": True}


# ---------------------------------------------------------------- invoices
def exact(v):
    """Money leaves the API as text. A JSON number would become a float and could change the amount."""
    return None if v is None else f"{v:.2f}"


def invoice_row(i: Invoice, filename=None):
    return {"id": str(i.id), "document_id": str(i.document_id), "filename": filename, "pages": [i.page_from, i.page_to],
            "status": i.status, "invoice_number": i.invoice_number, "invoice_date": i.invoice_date,
            "supplier_name": i.supplier_name, "customer_name": i.customer_name, "currency": i.currency,
            "subtotal": exact(i.subtotal), "tax": exact(i.tax), "total": exact(i.total)}


def invoice_json(s, i: Invoice):
    doc = s.get(Document, i.document_id)
    issues = s.scalars(select(Issue).where(Issue.invoice_id == i.id))
    fixes = s.execute(select(Correction, User.email).outerjoin(User, User.id == Correction.user_id)
                      .where(Correction.invoice_id == i.id).order_by(Correction.created_at.desc()))
    return {**invoice_row(i, doc.filename), "kind": doc.kind, "version": i.version, "extractor": i.extractor,
            "fields": {k: v for k, v in i.fields.items() if not k.startswith("_")}, "line_items": i.line_items,
            "issues": sorted(({"code": x.code, "category": x.category, "severity": x.severity, "field": x.field,
                               "message": x.message} for x in issues), key=lambda x: (x["severity"] != "review", x["code"])),
            "corrections": [{"field": c.field, "old": c.old_value, "new": c.new_value, "by": who, "at": c.created_at} for c, who in fixes]}


@app.get("/api/invoices/{id}", tags=["invoices"])
def get_invoice(id: uuid.UUID, user: User = Depends(current_user), s=Depends(db)):
    """The structured result: every value with its source, the checks it passed, and open issues."""
    return invoice_json(s, get_or_404(s, Invoice, id))


class LineItem(BaseModel):
    description: str | None = Field(None, max_length=500)
    quantity: str | None = Field(None, max_length=40)
    unit_price: str | None = Field(None, max_length=40)
    amount: str | None = Field(None, max_length=40)


class Fix(BaseModel):
    version: int
    fields: dict[str, str | None] = Field(default={}, max_length=20)
    line_items: list[LineItem] | None = Field(None, max_length=2000)


def clean(field, value):
    """Check a typed-in value with the same rules used for printed ones."""
    if value is None or not value.strip():
        return None
    value = value.strip()
    if field in checks.AMOUNTS or field in ("quantity", "unit_price", "amount"):
        v = parse_amount(value)
        if v is None or abs(v) >= Decimal(10) ** 15:
            raise HTTPException(422, f"“{value}” is not a valid amount for {field}.")
        return str(v.quantize(Decimal("0.01")) if field in checks.AMOUNTS else v)
    if field == "invoice_date":
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError:
            d, _ = parse_date(value)
            if not d:
                raise HTTPException(422, f"Write the date as YYYY-MM-DD; “{value}” is unclear.")
            return d.isoformat()
    if field == "currency":
        code, _ = parse_currency(value)
        if not code:
            raise HTTPException(422, "Use a three-letter currency code such as USD.")
        return code
    if len(value) > 300:
        raise HTTPException(422, f"{field} is too long.")
    return value


@app.patch("/api/invoices/{id}", tags=["invoices"])
def correct(id: uuid.UUID, body: Fix, user: User = Depends(require("reviewer")), s=Depends(db)):
    """Correct values. The original stays in the history and all rules run again."""
    i = get_or_404(s, Invoice, id, with_for_update=True)
    if i.status == "pending":
        raise HTTPException(409, "This invoice is still being processed.")
    if i.version != body.version:
        raise HTTPException(409, "Someone else changed this invoice. Reload it and try again.")
    fields = {f: dict(i.fields.get(f) or checks.empty()) for f in checks.HEADER}
    for f, raw in body.fields.items():
        if f not in fields:
            raise HTTPException(422, f"Unknown field {f}.")
        new, old = clean(f, raw), fields[f].get("value")
        if new != old or fields[f]["status"] not in ("checked", "corrected"):
            s.add(Correction(invoice_id=i.id, field=f, old_value=old, new_value=new, user_id=user.id))
            fields[f].update(value=new, status="corrected", problems=[], checks=["Confirmed by a person" if new == old else "Entered by a person"])
    items = i.line_items
    if body.line_items is not None:
        items = [{"problems": [], **x.model_dump(include={"description"}),
                  **{k: clean(k, getattr(x, k)) for k in ("quantity", "unit_price", "amount")}} for x in body.line_items]
        short = lambda rows: "; ".join(f"{r['description']} {r['quantity']}×{r['unit_price']}={r['amount']}" for r in rows)
        if short(items) != short(i.line_items):
            s.add(Correction(invoice_id=i.id, field="line_items", old_value=short(i.line_items), new_value=short(items), user_id=user.id))
        for new, old in zip(items, i.line_items):  # keep the link to the source row
            new.update({k: old[k] for k in ("page", "box", "cell") if k in old})
    for rec in fields.values():
        rec["checks"] = [c for c in rec["checks"] if c != "The amounts add up"]
    i.version += 1
    keep = [dict(code=x.code, category=x.category, severity=x.severity, field=x.field, message=x.message)
            for x in s.scalars(select(Issue).where(Issue.invoice_id == i.id, Issue.code.in_(pipeline.WHOLE_INVOICE)))]
    pipeline.save(s, i, fields, items, keep)
    pipeline.event(s, i.document_id, "corrected", ", ".join(body.fields) or "line items", user_id=user.id)
    s.commit()
    return invoice_json(s, i)


class Approve(BaseModel):
    version: int


@app.post("/api/invoices/{id}/approve", tags=["invoices"])
def approve(id: uuid.UUID, body: Approve, user: User = Depends(require("reviewer")), s=Depends(db)):
    """A person accepts the invoice as it stands, open issues included."""
    i = get_or_404(s, Invoice, id, with_for_update=True)
    if i.version != body.version:
        raise HTTPException(409, "Someone else changed this invoice. Reload it and try again.")
    if i.status not in ("needs_review", "passed"):
        raise HTTPException(409, "This invoice cannot be approved now.")
    n = s.scalar(select(func.count()).where(Issue.invoice_id == i.id, Issue.severity == "review"))
    i.status, i.version = "approved", i.version + 1
    pipeline.event(s, i.document_id, "approved", f"Invoice {i.invoice_number or 'without number'}, {n} open issue(s)", user_id=user.id)
    s.commit()
    return invoice_json(s, i)


@app.get("/api/review", tags=["invoices"])
def review_queue(category: str | None = None, currency: str | None = None, limit: int = Query(50, le=200), offset: int = Query(0, ge=0),
                 user: User = Depends(current_user), s=Depends(db)):
    """Invoices that need a person. Unknown or doubtful totals first, since their size is unknown. Then
    the largest amounts within each currency: sums in different currencies are not comparable. Anything
    waiting more than two days moves ahead of these, so small invoices are not left forever."""
    issues = (select(Issue.invoice_id, func.count().label("n"),
                     func.array_agg(Issue.category.distinct()).label("cats"),
                     func.bool_or(Issue.field == "total").label("total_doubt"), func.min(Issue.message).label("first"))
              .where(Issue.severity == "review").group_by(Issue.invoice_id).subquery())
    q = select(Invoice, Document.filename, issues.c.n, issues.c.cats, issues.c.first).join(Document).join(issues, issues.c.invoice_id == Invoice.id) \
        .where(Invoice.status == "needs_review")
    if category:
        q = q.where(issues.c.cats.any(category))
    if currency:
        q = q.where(Invoice.currency == currency.upper())
    total = s.scalar(select(func.count()).select_from(q.subquery()))
    old = Invoice.created_at < func.now() - text("interval '2 days'")
    rank = func.rank().over(partition_by=Invoice.currency, order_by=Invoice.total.desc())
    q = q.order_by(case((old, 0), else_=1), case((Invoice.total.is_(None) | issues.c.total_doubt, 0), else_=1), rank, Invoice.created_at)
    return {"total": total, "items": [{**invoice_row(i, name), "issue_count": n, "categories": cats, "first_issue": first}
                                      for i, name, n, cats, first in s.execute(q.limit(limit).offset(offset))]}


@app.get("/api/search", tags=["search"])
def search_invoices(q: str | None = Query(None, max_length=300), mode: Literal["both", "keyword", "meaning"] = "both",
                    supplier: str | None = None, customer: str | None = None, number: str | None = None, currency: str | None = None,
                    status: str | None = None, date_from: date | None = None, date_to: date | None = None,
                    min_total: Decimal | None = None, max_total: Decimal | None = None,
                    limit: int = Query(25, ge=1, le=100), offset: int = Query(0, ge=0, le=10000),
                    user: User = Depends(current_user), s=Depends(db)):
    rows = search.find(s, q, mode, limit, offset, supplier=supplier, customer=customer, number=number, currency=currency, status=status,
                       date_from=date_from, date_to=date_to, min_total=min_total, max_total=max_total)
    return {"items": [invoice_row(i, name) | {"items_preview": ", ".join(x["description"] or "" for x in i.line_items[:3])} for i, name in rows]}


def safe_cell(v):
    """Spreadsheet programs run text that starts with these characters as a formula."""
    v = "" if v is None else str(v)
    return "'" + v if v[:1] in "=+-@\t\r" and not v[1:].replace(".", "", 1).isdigit() else v


@app.get("/api/export.csv", tags=["search"])
def export(status: Literal["passed", "approved", "ready", "all"] = "ready", user: User = Depends(current_user), s=Depends(db)):
    """For import into other systems. 'ready' means passed or approved."""
    q = select(Invoice, Document.filename).join(Document).order_by(Invoice.created_at)
    if status != "all":
        q = q.where(Invoice.status.in_(["passed", "approved"] if status == "ready" else [status]))
    cols = ["invoice_number", "invoice_date", "supplier_name", "customer_name", "currency", "subtotal", "tax", "total", "status"]

    def lines():
        with session() as own:
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow([*cols, "file", "page"])
            for i, name in own.execute(q.execution_options(yield_per=500)):
                w.writerow([safe_cell(getattr(i, c)) for c in cols] + [safe_cell(name), i.page_from])
                yield buf.getvalue()
                buf.seek(0)
                buf.truncate()
            yield buf.getvalue()

    return StreamingResponse(lines(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="invoices.csv"'})


class Compare(BaseModel):
    a: list[uuid.UUID] = Field(min_length=1, max_length=50)
    b: list[uuid.UUID] = Field(min_length=1, max_length=50)
    tolerance: Decimal = Field(Decimal("0.01"), ge=0, le=1000)


@app.post("/api/compare", tags=["compare"])
def compare_documents(body: Compare, user: User = Depends(current_user), s=Depends(db)):
    """Cross-check invoices in two sets of documents."""
    if set(body.a) & set(body.b):
        raise HTTPException(422, "Choose different documents for each side.")
    side = lambda ids: list(s.scalars(select(Invoice).where(Invoice.document_id.in_(ids), Invoice.status != "pending")
                                      .order_by(Invoice.document_id, Invoice.segment)))
    return compare.compare(side(body.a), side(body.b), body.tolerance)


@app.get("/api/stats", tags=["system"])
def stats(user: User = Depends(current_user), s=Depends(db)):
    count = lambda col: dict(s.execute(select(col, func.count()).group_by(col)).all())
    return {"documents": count(Document.status), "invoices": count(Invoice.status),
            "jobs_waiting": s.scalar(select(func.count()).where(Job.status.in_(["queued", "running"]))),
            "issues": dict(s.execute(select(Issue.code, func.count()).where(Issue.severity == "review").group_by(Issue.code)).all())}


DIST = ROOT / "frontend" / "dist"
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def page(path: str):
        if path.startswith("api/"):
            raise HTTPException(404, "Not found.")
        return FileResponse(DIST / "index.html")
