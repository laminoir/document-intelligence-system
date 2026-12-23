"""Keyword filters and semantic search over invoices, both inside PostgreSQL."""
import threading
from functools import lru_cache

from sqlalchemy import func, or_, select

from .config import settings
from .db import Document, Invoice
from .values import key

_lock = threading.Lock()


@lru_cache
def _model():
    from fastembed import TextEmbedding
    return TextEmbedding("BAAI/bge-small-en-v1.5", cache_dir=str(settings().models_dir / "embed"), threads=2)


def embed(text: str) -> list[float]:
    with _lock:
        return next(iter(_model().embed([text]))).tolist()


def describe(inv) -> str:
    """What the invoice is about, in words. Numbers are left out: they are for filters, not for meaning."""
    goods = "; ".join(i["description"] for i in inv.line_items[:40] if i.get("description"))
    return f"{inv.supplier_name or ''}. {goods}".strip()


def index(inv):
    goods = " ".join(i["description"] or "" for i in inv.line_items)
    inv.search_text = " ".join(filter(None, [inv.invoice_number, inv.supplier_name, inv.customer_name, inv.currency, goods]))
    inv.embedding = embed(describe(inv)) if describe(inv).strip(". ") else None


def filters(q, supplier=None, customer=None, number=None, currency=None, status=None, date_from=None, date_to=None,
            min_total=None, max_total=None):
    like = lambda col, v: col.ilike("%" + v.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_") + "%")
    if supplier:
        q = q.where(like(Invoice.supplier_name, supplier))
    if customer:
        q = q.where(like(Invoice.customer_name, customer))
    if number:
        q = q.where(Invoice.invoice_key.contains(key(number), autoescape=True))
    if currency:
        q = q.where(Invoice.currency == currency.upper())
    if status:
        q = q.where(Invoice.status == status)
    if date_from:
        q = q.where(Invoice.invoice_date >= date_from)
    if date_to:
        q = q.where(Invoice.invoice_date <= date_to)
    if min_total is not None:
        q = q.where(Invoice.total >= min_total)
    if max_total is not None:
        q = q.where(Invoice.total <= max_total)
    return q


def find(s, text: str | None, mode: str, limit: int, offset: int, **f) -> list[tuple[Invoice, str]]:
    """mode: keyword | meaning | both. 'both' merges the two rankings by reciprocal rank."""
    base = filters(select(Invoice.id), **f)
    if not text:
        q = filters(select(Invoice, Document.filename).join(Document), **f)
        return list(s.execute(q.order_by(Invoice.created_at.desc(), Invoice.id).limit(limit).offset(offset)))
    ranks: dict = {}
    depth = limit + offset + 50
    if mode in ("keyword", "both"):
        tsq = func.websearch_to_tsquery("simple", text)
        q = base.where(or_(Invoice.tsv.op("@@")(tsq), Invoice.invoice_key == key(text) if key(text) else False))
        for r, (i,) in enumerate(s.execute(q.order_by(func.ts_rank(Invoice.tsv, tsq).desc(), Invoice.id).limit(depth))):
            ranks[i] = ranks.get(i, 0) + 1 / (60 + r)
    if mode in ("meaning", "both"):
        # bge models expect this prefix on short queries.
        v = embed("Represent this sentence for searching relevant passages: " + text)
        dist = Invoice.embedding.cosine_distance(v)
        q = base.where(Invoice.embedding.is_not(None), dist < 0.48)
        for r, (i,) in enumerate(s.execute(q.order_by(dist).limit(depth))):
            ranks[i] = ranks.get(i, 0) + 1 / (60 + r)
    ids = sorted(ranks, key=lambda i: (-ranks[i], str(i)))[offset:offset + limit]
    rows = {inv.id: (inv, name) for inv, name in s.execute(select(Invoice, Document.filename).join(Document).where(Invoice.id.in_(ids)))}
    return [rows[i] for i in ids if i in rows]
