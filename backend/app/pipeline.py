"""What each background job does. Every step can be repeated safely after a crash."""
import logging
import time
from datetime import date
from decimal import Decimal
from functools import partial
from pathlib import Path

from PIL import Image
from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert

from . import checks, core, jobs, search
from .config import settings
from .db import AiCache, Document, Event, Invoice, Issue, Job, Page, now, session
from .errors import DocumentError
from .readers import count_pages
from .values import key, name_key

log = logging.getLogger("docintel")


def file_path(doc) -> Path:
    return settings().data_dir / "files" / doc.stored_name


def scan_path(document_id, number) -> Path:
    return settings().data_dir / "pages" / str(document_id) / f"{number}.jpg"


def event(s, document_id, stage, message, ms=None, user_id=None):
    s.add(Event(document_id=document_id, stage=stage, message=message, ms=ms, user_id=user_id))


# ---------------------------------------------------------------- steps
def prepare(job):
    with session() as s:
        doc = s.get(Document, job.document_id)
        if doc.status != "queued":
            return  # a crash after saving but before the job was closed
        n = count_pages(file_path(doc), doc.kind)
        s.execute(insert(Page).values([dict(document_id=doc.id, number=i) for i in range(1, n + 1)]).on_conflict_do_nothing())
        doc.page_count, doc.status = n, "reading"
        step = settings().pages_per_job
        for a in range(1, n + 1, step):
            jobs.add(s, doc.id, "pages", first=a, last=min(n, a + step - 1))
        event(s, doc.id, "opened", f"{n} {'sheet' if doc.kind in ('xlsx', 'xls', 'csv') else 'page'}{'s' if n > 1 else ''}")
        s.commit()


def pages(job):
    a, b = job.payload["first"], job.payload["last"]
    with session() as s:
        doc = s.get(Document, job.document_id)
        todo = list(s.scalars(select(Page.number).where(Page.document_id == doc.id, Page.number.between(a, b),
                                                        Page.status == "pending").order_by(Page.number)))
        path, kind = file_path(doc), doc.kind
        s.rollback()
        t = time.perf_counter()
        for n, r in core.read_pages(path, kind, todo) if todo else []:
            ms = round((time.perf_counter() - t) * 1000)
            page = s.scalar(select(Page).where(Page.document_id == job.document_id, Page.number == n))
            if isinstance(r, Exception):
                if not isinstance(r, DocumentError):
                    log.error("page %s failed: %r", n, r)
                page.status, page.error = "failed", r.message if isinstance(r, DocumentError) else "This page could not be read."
            else:
                if r.image is not None:
                    p = scan_path(job.document_id, n)
                    p.parent.mkdir(parents=True, exist_ok=True)
                    tmp = p.with_suffix(".tmp")
                    r.image.convert("L").save(tmp, "JPEG", quality=90)
                    tmp.replace(p)
                page.status, page.method, page.label = "done", r.method, r.label
                page.lines, page.text, page.confidence = r.lines, r.text.replace("\x00", ""), r.confidence
            page.ms = ms
            s.commit()  # page by page: a crash loses at most the page in progress
            t = time.perf_counter()
        after_pages(s, job.document_id)


def after_pages(s, document_id):
    """The worker that finishes the last page starts the next step. The row lock makes sure only one does."""
    doc = s.get(Document, document_id, with_for_update=True, populate_existing=True)
    left = s.scalar(select(func.count()).where(Page.document_id == doc.id, Page.status == "pending"))
    if doc.status == "reading" and not left:
        doc.status = "extracting"
        spent = s.scalar(select(func.sum(Page.ms)).where(Page.document_id == doc.id))
        failed = s.scalar(select(func.count()).where(Page.document_id == doc.id, Page.status == "failed"))
        event(s, doc.id, "read", f"{doc.page_count - failed} of {doc.page_count} read", spent)
        jobs.add(s, doc.id, "assemble")
    s.commit()


def assemble(job):
    with session() as s:
        doc = s.get(Document, job.document_id)
        if doc.status != "extracting" or s.get(Job, job.id).status == "done":
            return
        found = [{"number": p.number, "lines": p.lines, "method": p.method, "confidence": p.confidence}
                 for p in s.scalars(select(Page).where(Page.document_id == doc.id, Page.status == "done").order_by(Page.number))]
        if not found:
            raise DocumentError("unreadable", "None of the pages could be read.")
        by_number = {p["number"]: p for p in found}
        segments = core.plan_segments(file_path(doc), doc.kind, found, doc.options)
        s.execute(delete(Invoice).where(Invoice.document_id == doc.id))
        for i, seg in enumerate(segments):
            inv = Invoice(document_id=doc.id, segment=i, page_from=seg["pages"][0], page_to=seg["pages"][-1])
            s.add(inv)
            s.flush()
            if seg["answer"] is not None:  # spreadsheet rows need no AI, so finish them here
                fields, items, extra, name = core.process_segment([by_number[seg["pages"][0]]], seg["answer"])
                save(s, inv, fields, items, extra, name)
            else:
                if seg["unsure"]:
                    inv.fields = {"_unsure": True}
                jobs.add(s, doc.id, "extract", invoice_id=str(inv.id))
        s.get(Job, job.id).status = "done"  # saved together with the split, so it can never happen twice
        event(s, doc.id, "split", f"{len(segments)} invoice{'s' if len(segments) != 1 else ''} found")
        s.commit()
        close(s, doc.id)


def extract(job):
    with session() as s:
        inv = s.get(Invoice, job.payload["invoice_id"])
        if inv is None or inv.status not in ("pending", "failed"):
            return  # already done, or replaced by a newer run
        unsure = inv.fields.get("_unsure")
        rows = s.scalars(select(Page).where(Page.document_id == inv.document_id, Page.status == "done",
                                            Page.number.between(inv.page_from, inv.page_to)).order_by(Page.number))
        mine = [{"number": p.number, "lines": p.lines, "method": p.method, "confidence": p.confidence} for p in rows]
        document_id, invoice_id = inv.document_id, inv.id
        s.rollback()  # hold no transaction while the model works

        places = [{"page": p["number"]} for p in mine for _ in p["lines"]]
        images = Scans(document_id)
        t = time.perf_counter()
        fields, items, extra, name = core.process_segment(mine, None, core.Rereader(images, places), cache_get, partial(cache_put, document_id))
        if unsure:
            extra.append(dict(code="unclear_pages", category="reading", severity="review", field=None,
                              message="It is not clear whether these pages belong to one invoice. Check the page range."))
        inv = s.get(Invoice, invoice_id, with_for_update=True)
        if inv is None:
            return
        save(s, inv, fields, items, extra, name)
        event(s, document_id, "extracted", f"Pages {inv.page_from}–{inv.page_to}: {inv.status.replace('_', ' ')}",
              round((time.perf_counter() - t) * 1000))
        s.commit()
        close(s, document_id)


class Scans(dict):
    """Loads page scans only when a check asks for them."""

    def __init__(self, document_id):
        super().__init__()
        self.document_id = document_id

    def get(self, n, default=None):
        if n not in self:
            p = scan_path(self.document_id, n)
            self[n] = Image.open(p) if p.exists() else None
        return self[n]


def cache_get(k):
    with session() as s:
        row = s.get(AiCache, k)
        return row.answer if row else None


def cache_put(document_id, k, answer):
    with session() as s:
        s.execute(insert(AiCache).values(key=k, document_id=document_id, answer=answer).on_conflict_do_nothing())
        s.commit()


# ---------------------------------------------------------------- saving and validating
def save(s, inv, fields, items, extra, extractor=None):
    inv.fields, inv.line_items = fields, items
    if extractor:
        inv.extractor = extractor
    revalidate(s, inv, extra)


# Problems with the document as a whole. Correcting one field does not solve them; approval does.
WHOLE_INVOICE = ("poor_scan", "unclear_pages", "extraction_failed")


def revalidate(s, inv, extra=()):
    """Run the business rules on what is stored now. Used after extraction and after every correction."""
    fields, items = {**inv.fields}, [*inv.line_items]
    found = checks.validate(fields, items) + list(extra)
    val = lambda f: fields[f]["value"]
    inv.invoice_number, inv.supplier_name, inv.customer_name = val("invoice_number"), val("supplier_name"), val("customer_name")
    inv.invoice_key, inv.currency = key(inv.invoice_number) or None, val("currency")
    inv.invoice_date = date.fromisoformat(val("invoice_date")) if val("invoice_date") else None
    for f in ("subtotal", "tax", "total"):
        setattr(inv, f, Decimal(val(f)) if val(f) is not None else None)
    s.flush()
    found += duplicates(s, inv)
    inv.fields, inv.line_items = fields, items
    s.execute(delete(Issue).where(Issue.invoice_id == inv.id))
    s.add_all(Issue(invoice_id=inv.id, **i) for i in found)
    inv.status = "needs_review" if checks.needs_review(found) else "passed"
    search.index(inv)
    s.flush()


def duplicates(s, inv) -> list[dict]:
    """Same supplier and number is a duplicate. Same supplier, date and total under another number is a maybe.
    Nothing is deleted: a corrected invoice can look exactly like a duplicate."""
    out = []
    if inv.invoice_key:
        # Two copies finishing at the same moment would otherwise miss each other.
        s.execute(text("select pg_advisory_xact_lock(hashtext(:k))"), {"k": inv.invoice_key})
    others = select(Invoice, Document.filename).join(Document, Document.id == Invoice.document_id).where(Invoice.id != inv.id)
    # A ledger row that mentions an invoice is not a second copy of it. Compare rows with rows and documents with documents.
    others = others.where((Invoice.extractor == "columns") == (inv.extractor == "columns"))
    mine = name_key(inv.supplier_name)
    if inv.invoice_key:
        for o, filename in s.execute(others.where(Invoice.invoice_key == inv.invoice_key, Invoice.created_at <= inv.created_at)):
            theirs = name_key(o.supplier_name)
            if not mine or not theirs or mine in theirs or theirs in mine:
                diff = "" if o.total == inv.total else f" The totals differ: {o.total} there, {inv.total} here."
                out.append(dict(code="duplicate", category="duplicate", severity="review", field="invoice_number",
                                message=f"Invoice {inv.invoice_number} is already in “{filename}”.{diff}"))
                return out
    if mine and inv.total is not None and inv.invoice_date:
        for o, filename in s.execute(others.where(Invoice.total == inv.total, Invoice.invoice_date == inv.invoice_date,
                                                  Invoice.created_at <= inv.created_at)):
            if name_key(o.supplier_name) == mine:
                out.append(dict(code="possible_duplicate", category="duplicate", severity="review", field="total",
                                message=f"Same supplier, date and total as invoice {o.invoice_number or 'without a number'} in “{filename}”."))
                return out
    return out


def close(s, document_id):
    """Mark the document finished once no invoice is waiting."""
    doc = s.get(Document, document_id, with_for_update=True, populate_existing=True)
    waiting = s.scalar(select(func.count()).where(Invoice.document_id == doc.id, Invoice.status == "pending"))
    if doc.status == "extracting" and not waiting:
        bad_pages = s.scalar(select(func.count()).where(Page.document_id == doc.id, Page.status == "failed"))
        bad_invoices = s.scalar(select(func.count()).where(Invoice.document_id == doc.id, Invoice.status == "failed"))
        total = s.scalar(select(func.count()).where(Invoice.document_id == doc.id))
        doc.status, doc.finished_at = "partial" if bad_pages or bad_invoices else "done", now()
        doc.error_code = doc.error_message = None
        if not total:
            doc.error_code, doc.error_message = "no_invoice", "No invoice or receipt was found in this file."
        elif bad_pages or bad_invoices:
            doc.error_code = "incomplete"
            doc.error_message = f"{bad_pages} page(s) and {bad_invoices} invoice(s) could not be processed."
        event(s, doc.id, "finished", doc.error_message or f"{total} invoice{'s' if total != 1 else ''} processed")
    s.commit()


STEPS = {"prepare": prepare, "pages": pages, "assemble": assemble, "extract": extract}


def run_one(kinds: list[str]) -> bool:
    """Claim and run one job. Returns False when there is nothing to do."""
    got = jobs.claim(kinds)
    if not got:
        return False
    job, worker = got
    limit = settings().max_attempts
    try:
        if job.attempts > limit:
            raise DocumentError("worker_lost", "Processing stopped unexpectedly several times.")
        with jobs.Heartbeat(job, worker):
            STEPS[job.kind](job)
        jobs.finish(job, worker)
    except DocumentError as e:
        jobs.finish(job, worker, "failed", e.code)
        give_up(job, e.code, e.message)
    except Exception as e:
        log.exception("job %s (%s) attempt %s failed", job.id, job.kind, job.attempts)
        if job.attempts >= limit:
            jobs.finish(job, worker, "failed", repr(e)[:500])
            give_up(job, "processing_error", "Processing failed after several attempts.")
        else:
            jobs.finish(job, worker, error=repr(e)[:500], retry_in=2 ** job.attempts)
    return True


def give_up(job, code, message):
    with session() as s:
        if job.kind == "extract":
            inv = s.get(Invoice, job.payload["invoice_id"])
            if inv:
                inv.status = "failed"
                event(s, job.document_id, "failed", f"Pages {inv.page_from}–{inv.page_to}: {message}")
                s.commit()
                close(s, job.document_id)
            return
        if job.kind == "pages":
            for p in s.scalars(select(Page).where(Page.document_id == job.document_id, Page.status == "pending",
                                                  Page.number.between(job.payload["first"], job.payload["last"]))):
                p.status, p.error = "failed", message
            s.commit()
            after_pages(s, job.document_id)
            return
        doc = s.get(Document, job.document_id)
        doc.status, doc.error_code, doc.error_message, doc.finished_at = "failed", code, message, now()
        event(s, doc.id, "failed", message)
        s.commit()


def reprocess(s, doc, everything: bool, user_id=None):
    """Run failed parts again, or the whole file. Finished pages and saved AI answers are reused."""
    s.execute(delete(Job).where(Job.document_id == doc.id))
    if everything or not doc.page_count:
        s.execute(delete(Page).where(Page.document_id == doc.id))
        s.execute(delete(Invoice).where(Invoice.document_id == doc.id))
        doc.status = "queued"
        jobs.add(s, doc.id, "prepare")
    else:
        failed_pages = list(s.scalars(select(Page).where(Page.document_id == doc.id, Page.status == "failed").order_by(Page.number)))
        failed_invoices = list(s.scalars(select(Invoice).where(Invoice.document_id == doc.id, Invoice.status == "failed")))
        if failed_pages:
            for p in failed_pages:
                p.status, p.error = "pending", None
                jobs.add(s, doc.id, "pages", first=p.number, last=p.number)
            doc.status = "reading"
        elif failed_invoices:
            for i in failed_invoices:
                i.status = "pending"
                jobs.add(s, doc.id, "extract", invoice_id=str(i.id))
            doc.status = "extracting"
        else:
            doc.status = "extracting"
            jobs.add(s, doc.id, "assemble")
    doc.error_code = doc.error_message = doc.finished_at = None
    event(s, doc.id, "restarted", "Whole file" if everything else "Failed parts", user_id=user_id)
