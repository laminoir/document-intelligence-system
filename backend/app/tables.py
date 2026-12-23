"""Spreadsheets that list invoices as rows. The columns already say what each value is, so no AI is
used: it would only add cost and a chance of error."""
import re

from .readers import col_name

COLUMNS = {
    "invoice_number": r"(?:invoice|inv|bill|document|doc)\s*(?:no|nr|num|number|#|id|ref(?:erence)?)?\.?|reference|invoice",
    "invoice_date": r"(?:invoice|issue|bill|document|doc|posting)?\s*date",
    "supplier_name": r"(?:supplier|vendor|seller|payee|creditor)(?:\s*name)?",
    "customer_name": r"(?:customer|client|buyer|bill(?:ed)?\s*to)(?:\s*name)?",
    "currency": r"currency|curr|ccy",
    "subtotal": r"sub\s*-?\s*total|net(?:\s*(?:amount|total|value))?|amount\s*(?:before|excl\w*)\s*tax",
    "tax": r"(?:tax|vat|gst)(?:\s*(?:amount|total|value))?",
    "total": r"(?:grand\s*|invoice\s*|gross\s*)?(?:total|amount|gross)(?:\s*(?:due|amount|payable|incl\w*\s*\w*))?",
    "discount": r"discount(?:\s*amount)?",
    "shipping": r"shipping|freight|delivery",
    "item_description": r"(?:item|product|service|line)?\s*description|item|product|service|particulars",
    "item_quantity": r"(?:qty|quantity|units|hours)\.?",
    "item_unit_price": r"(?:unit\s*)?(?:price|rate|cost)|unit\s*price",
    "item_amount": r"line\s*(?:total|amount|value)|item\s*(?:total|amount)|extended\s*(?:price|amount)",
}


def map_columns(row: list[str], override: dict | None = None) -> dict[str, int]:
    """field -> column index. A person's choice (override) wins over the guess."""
    out: dict[str, int] = {}
    for f, rx in COLUMNS.items():
        for i, cell in enumerate(row):
            if i not in out.values() and re.fullmatch(rx, re.sub(r"[_\s]+", " ", cell).strip(" :"), re.I):
                out[f] = i
                break
    for f, header in (override or {}).items():
        out.pop(f, None)
        if header in row:
            idx = row.index(header)
            out = {k: v for k, v in out.items() if v != idx}
            out[f] = idx
    return out


def find_register(rows: list[list[str]], override: dict | None = None) -> tuple[int, dict[str, int]] | None:
    """Locate a header row that has an invoice number, a total or line amount, and data beneath it."""
    for r, row in enumerate(rows[:15]):
        if sum(bool(c) for c in row) < 3:
            continue
        cols = map_columns(row, override)
        if "invoice_number" in cols and ({"total", "item_amount"} & cols.keys()) and r + 1 < len(rows):
            n = cols["invoice_number"]
            if any(len(x) > n and x[n] for x in rows[r + 1:r + 6]):
                return r, cols
    return None


def read_register(rows, head: int, cols: dict[str, int]) -> list[dict]:
    """One answer per invoice, in the same shape the AI returns, with cells as evidence.
    Rows that repeat an invoice number are treated as its line items when the sheet has item columns."""
    header_fields = [f for f in cols if not f.startswith("item_")]
    has_items = "item_description" in cols and ({"item_amount", "item_unit_price"} & cols.keys())
    out, current, last = [], None, None
    for r in range(head + 1, len(rows)):
        row = rows[r]

        def cell(f):
            i = cols.get(f)
            v = row[i] if i is not None and i < len(row) else ""
            return ({"v": v, "cell": f"{col_name(i)}{r + 1}"} if v else {"v": None, "cell": None})

        number = cell("invoice_number")["v"]
        if not number:
            if not has_items or current is None or not cell("item_description")["v"]:
                continue
        elif re.fullmatch(r"(?:grand\s*)?totals?|sum", number, re.I):
            continue
        if number and (not has_items or number != last):
            current = {f: cell(f) for f in header_fields}
            current.update(items=[], row=r + 1)
            out.append(current)
            last = number
        if has_items:
            get = lambda f: cell(f)["v"]
            current["items"].append({"cell": f"row {r + 1}", "d": get("item_description"), "q": get("item_quantity"),
                                     "u": get("item_unit_price"), "a": get("item_amount")})
            for f in header_fields:  # totals are sometimes written on the last row only
                if current[f]["v"] is None:
                    current[f] = cell(f)
    return out
