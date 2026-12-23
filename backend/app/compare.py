"""Cross-check two sources: PDF against PDF, or PDF against spreadsheet."""
from collections import defaultdict
from decimal import Decimal
from difflib import SequenceMatcher

from .values import key, name_key

FIELDS = ("invoice_date", "supplier_name", "customer_name", "currency", "subtotal", "tax", "total")
ROW_NUMBERS = ("quantity", "unit_price", "amount")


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


def rows(inv) -> list[dict]:
    num = lambda v: Decimal(v) if v is not None else None
    return [{"d": i.get("description") or "", **{k: num(i.get(k)) for k in ROW_NUMBERS}} for i in inv.line_items or []]


def row_text(r) -> str:
    q, u, a = (f"{r[k].normalize():f}" if k == "quantity" and r[k] is not None else str(r[k] if r[k] is not None else "?") for k in ROW_NUMBERS)
    return f"{q} × {u} = {a}"


def row_differences(a, b, tolerance: Decimal) -> list[dict] | None:
    """Compare item rows. None means that one side lists no rows, as in a ledger, so nothing was compared.

    Rows may be in another order and a scan may misspell a word, so each row is paired with the free row that
    is most like it: same words first, then nearly the same words, then the same three numbers."""
    xs, ys = rows(a), rows(b)
    if not xs or not ys:
        return None

    def same(x, y, k):
        return x[k] is None or y[k] is None or abs(x[k] - y[k]) <= (0 if k == "quantity" else tolerance)

    def likeness(x, y):
        words = 1.0 if key(x["d"]) == key(y["d"]) else SequenceMatcher(None, key(x["d"]), key(y["d"])).ratio()
        numbers = sum(x[k] is not None and x[k] == y[k] for k in ROW_NUMBERS)
        return (words, numbers) if words >= 0.85 else (0.5, numbers) if numbers == 3 else None

    options = sorted(((l, -i, -j) for i, x in enumerate(xs) for j, y in enumerate(ys) if (l := likeness(x, y))), reverse=True)
    pairs = {}
    for _, i, j in options:
        if -i not in pairs and -j not in pairs.values():
            pairs[-i] = -j
    out = []
    add = lambda row, part, x, y: out.append({"field": "line_items", "row": row, "part": part, "a": x, "b": y, "kind": "different"})
    for i, x in enumerate(xs):
        if i not in pairs:
            add(x["d"], "row", row_text(x), None)
            continue
        y = ys[pairs[i]]
        if likeness(x, y)[0] == 0.5:
            add(x["d"], "description", x["d"], y["d"])
        for k in ROW_NUMBERS:
            if not same(x, y, k):
                add(x["d"], k, *(f"{v.normalize():f}" if k == "quantity" else str(v.quantize(Decimal("0.01")) if v == v.quantize(Decimal("0.01")) else v) for v in (x[k], y[k])))
    for j, y in enumerate(ys):
        if j not in pairs.values():
            add(y["d"], "row", None, row_text(y))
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
        d, by_row = differences(a, b, tolerance), row_differences(a, b, tolerance)
        d += by_row or []
        real = any(x["kind"] == "different" for x in d)
        out["different" if real else "matched"].append({"a": brief(a), "b": brief(b), "paired_by": by, "differences": d,
                                                        "rows_compared": by_row is not None})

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
