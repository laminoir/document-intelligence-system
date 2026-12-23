"""Cross-check two sources: PDF against PDF, or PDF against spreadsheet."""
from collections import defaultdict
from decimal import Decimal

from .values import key, name_key

FIELDS = ("invoice_date", "supplier_name", "customer_name", "currency", "subtotal", "tax", "total")


def brief(inv) -> dict:
    return {"id": str(inv.id), "document_id": str(inv.document_id), "page": inv.page_from,
            "invoice_number": inv.invoice_number, "supplier_name": inv.supplier_name,
            "currency": inv.currency, "total": str(inv.total) if inv.total is not None else None,
            "status": inv.status}


def suppliers_agree(a, b) -> bool:
    x, y = name_key(a.supplier_name), name_key(b.supplier_name)
    return not x or not y or x in y or y in x


def differences(a, b, tolerance: Decimal) -> list[dict]:
    out = []
    for f in FIELDS:
        x, y = getattr(a, f), getattr(b, f)
        if x is None and y is None:
            continue
        if x is None or y is None:
            same = False
        elif isinstance(x, Decimal):
            same = abs(x - y) <= tolerance
        elif f.endswith("_name"):
            same = name_key(x) == name_key(y)
        else:
            same = x == y
        if not same:
            out.append({"field": f, "a": None if x is None else str(x), "b": None if y is None else str(y),
                        # A value that one source simply does not state is not a contradiction.
                        "kind": "missing" if x is None or y is None else "different"})
    return out


def compare(left: list, right: list, tolerance=Decimal("0.01")) -> dict:
    """Pair by invoice number and supplier, then by total and date for the rest. A number that appears more
    than once on a side cannot be paired safely, so it is listed for a person."""
    out = {"matched": [], "different": [], "only_a": [], "only_b": [], "unclear": []}
    groups = (defaultdict(list), defaultdict(list))
    rest = ([], [])
    for side, invoices in enumerate((left, right)):
        for inv in invoices:
            k = key(inv.invoice_number)
            (groups[side][k] if k else rest[side]).append(inv)

    def record(a, b, by):
        d = differences(a, b, tolerance)
        real = any(x["kind"] == "different" for x in d)
        out["different" if real else "matched"].append({"a": brief(a), "b": brief(b), "paired_by": by, "differences": d})

    for k in groups[0].keys() | groups[1].keys():
        xs, ys = groups[0].get(k, []), groups[1].get(k, [])
        if len(xs) == len(ys) == 1 and suppliers_agree(xs[0], ys[0]):
            record(xs[0], ys[0], "number")
        elif xs and ys and not (len(xs) == len(ys) == 1):
            out["unclear"].append({"invoice_number": xs[0].invoice_number, "a": [brief(i) for i in xs], "b": [brief(i) for i in ys]})
        else:
            rest[0].extend(xs)
            rest[1].extend(ys)

    remaining = list(rest[1])
    for a in rest[0]:
        fits = [b for b in remaining if a.total is not None and b.total is not None and abs(a.total - b.total) <= tolerance
                and a.invoice_date and a.invoice_date == b.invoice_date and suppliers_agree(a, b)]
        if len(fits) == 1:
            record(a, fits[0], "total and date")
            remaining.remove(fits[0])
        else:
            out["only_a"].append(brief(a))
    out["only_b"] = [brief(b) for b in remaining]
    for k in ("matched", "different"):
        out[k].sort(key=lambda p: p["a"]["invoice_number"] or "")
    out["summary"] = {k: len(v) for k, v in out.items()}
    return out
