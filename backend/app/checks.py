"""Turn an answer into checked values.

build()    ties each value to its place in the document and tests it there.
validate() applies the business rules. It needs only the stored values, so it runs again after
           every manual correction.

Field record: {"value", "raw", "page", "box" | "cell", "status", "checks": [...], "problems": [...]}
Status: checked | doubtful | conflicting | missing | corrected
"""
import re
from datetime import date, timedelta
from decimal import Decimal

from . import rules
from .config import settings
from .extract import HEADER
from .values import amounts_in, date_order, key, name_key, parse_amount, parse_currency, parse_date

AMOUNTS = ("subtotal", "discount", "shipping", "tax", "total")
REQUIRED = ("invoice_number", "invoice_date", "supplier_name", "currency", "total")
OTHER_NUMBER = re.compile(r"\bP\.?O\b|purchase|order|customer|client|account|contract|delivery|\bvat\b|tax\s*id", re.I)
SECOND_OPINION = ("invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total")
EXPECTED = ("customer_name", "subtotal", "tax")  # reported when absent, but many receipts have none
NAMES = {"invoice_number": "invoice number", "invoice_date": "invoice date", "supplier_name": "supplier",
         "customer_name": "customer"}


def label(f):
    return NAMES.get(f, f)


def problem(code, message, status="doubtful"):
    return {"code": code, "message": message, "status": status}


def empty():
    return {"value": None, "raw": None, "status": "missing", "checks": [], "problems": []}


# ---------------------------------------------------------------- build
def build(answer: dict, lines: list[dict], places: list[dict], reread=None, evidence=True) -> tuple[dict, list]:
    """places[i] = {"page": n, "method": "text"|"ocr"|"sheet"} for lines[i].
    reread(i, box) returns the second engine's text for an area of a scanned page.
    evidence=False keeps the raw answers, for measuring what the evidence checks add."""
    order = date_order(l["t"] for l in lines)
    second = rules.extract(lines) if evidence and lines else None
    fields = {}
    for f in HEADER:
        a = answer.get(f) or {}
        fields[f] = _field(f, a, lines, places, order, reread, second, evidence)
    if evidence:
        _names(fields, lines)
    rows = [_on_its_line(i, lines) for i in answer.get("items", [])]
    items = [_item(i, lines, places, evidence) for i in rows if not _not_an_item(i, lines)]
    return fields, [i for i in items if i]


def _field(f, a, lines, places, order, reread, second, evidence):
    rec, raw = empty(), a.get("v")
    raw = str(raw).strip() if raw is not None else None
    opinion = (second or {}).get(f, {}).get("v")
    if not raw:
        if not opinion or f not in SECOND_OPINION:
            return rec
        # The AI found nothing but the label reader did: offer that value, and have a person confirm it.
        rec = _field(f, second[f], lines, places, order, reread, None, evidence)
        rec["problems"].append(problem("possibly_missed", f"The AI found no {label(f)}. “{opinion}” was read from its label or position only."))
        rec["status"] = "doubtful"
        return rec
    rec["raw"] = raw

    if evidence:
        at = locate(f, raw, a.get("l"), lines)
        if at is None:
            # The value is not in the document. Keep it out of the record; show what was refused.
            rec["problems"].append(problem("not_in_document", f"The AI answered “{raw}” for {label(f)}, but that text is not in the document. It was not used."))
            return rec
        i, seg = at
        rec.update(place(seg, places[i]), checks=["Found in the document"])

    # Interpret what was printed.
    if f in AMOUNTS:
        v = parse_amount(raw)
        if v is None:
            rec["problems"].append(problem("unreadable_amount", f"“{raw}” is not a readable amount."))
            return rec
        rec["value"] = str(v.quantize(Decimal("0.01")))
    elif f == "invoice_date":
        d, options = parse_date(raw, order)
        if d is None:
            msg = (f"“{raw}” could be {options[0]:%d %B %Y} or {options[1]:%d %B %Y}." if options
                   else f"“{raw}” is not a readable date.")
            rec["problems"].append(problem("ambiguous_date" if options else "unreadable_date", msg))
            return rec
        rec["value"] = d.isoformat()
    elif f == "currency":
        code, ambiguous = parse_currency(raw)
        if code is None:
            rec["problems"].append(problem("ambiguous_currency", f"“{raw}” is used by several currencies and no code is printed.")
                                   if ambiguous else problem("unreadable_currency", f"“{raw}” is not a known currency."))
            return rec
        rec["value"] = code
    elif f == "invoice_number" and not re.search(r"\d", raw):
        rec["problems"].append(problem("not_a_number", f"“{raw}” has no digits, so it is not an invoice number."))
        return rec
    else:
        rec["value"] = re.sub(r"^\W+|[\s:;,|]+$", "", raw) or None
    if rec["value"] is None:
        return rec
    rec["status"] = "checked"
    if not evidence:
        return rec

    # Scans: compare with a different OCR engine.
    if places[i]["method"] == "ocr" and f != "currency":
        if f in AMOUNTS + ("invoice_number", "invoice_date", "supplier_name"):
            other = reread(i, seg["b"]) if reread else ""
            if same_reading(f, rec["value"], raw, other, order):
                rec["checks"].append("A second OCR engine read the same")
            elif other or seg["c"] < 0.8:
                rec["problems"].append(problem("readings_differ", f"Two readings of the {label(f)} differ: “{raw}” and “{other or 'unreadable'}”.", "conflicting"))
        elif seg["c"] < 0.6:
            rec["problems"].append(problem("hard_to_read", f"The {label(f)} is hard to read."))

    # A second method: labels beside the value.
    if f == "invoice_date":
        near = context(lines, i, seg, raw)
        if rules.DATE_DECOY.search(near) and not re.search(rules.LABELS["invoice_date"], near, re.I):
            rec["problems"].append(problem("wrong_date_label", f"The date is next to “{near.strip()[:40]}”, so it may not be the invoice date."))
    if f == "invoice_number":
        near = context(lines, i, seg, raw)
        if OTHER_NUMBER.search(near) and not re.search(rules.LABELS["invoice_number"], near, re.I) or re.match(r"P\.?O\b", raw):
            rec["problems"].append(problem("wrong_number_label", f"“{raw}” looks like an order or customer number, not an invoice number."))
    if opinion and f in SECOND_OPINION:
        if agrees(f, rec["value"], opinion, order):
            rec["checks"].append("Matches the letterhead or label" if f in ("supplier_name", "customer_name") else "Matches the printed label")
        else:
            rec["problems"].append(problem("methods_differ", f"The AI chose “{raw}” for {label(f)}; its label or position suggests “{opinion}”.", "conflicting"))
    return rec


def place(seg, where):
    return {"page": where["page"], **({"box": seg["b"]} if "b" in seg else {"cell": seg.get("cell")})}


def locate(f, raw, line_no, lines):
    """Find the segment that holds the value: first at the line the AI named, then anywhere."""
    wanted = parse_amount(raw) if f in AMOUNTS else None
    k = re.sub(r"\W", "", raw.lower())

    def match(seg):
        if f in AMOUNTS:
            return wanted is not None and any(abs(x) == abs(wanted) for x in amounts_in(seg["t"]))
        if f == "currency" and not k:
            return raw in seg["t"]
        return bool(k) and k in re.sub(r"\W", "", seg["t"].lower())

    n = (line_no or 0) - 1
    near = [j for j in (n, n + 1, n - 1) if 0 <= j < len(lines)]
    for j in near + [j for j in range(len(lines)) if j not in near]:
        hits = [s for s in lines[j]["s"] if match(s)]
        if hits:
            return j, hits[-1] if f in AMOUNTS else hits[0]
        if f not in AMOUNTS and k and k in re.sub(r"\W", "", lines[j]["t"].lower()):  # spans two columns
            return j, max(lines[j]["s"], key=lambda s: len(s["t"]))
    return None


def same_reading(f, value, raw, other, order):
    if f in AMOUNTS:
        return any(abs(x) == abs(Decimal(value)) for x in amounts_in(other)) or digits(raw) == digits(other) != ""
    if f == "invoice_date":
        return parse_date(other, order)[0] == date.fromisoformat(value) or bool(digits(raw)) and digits(raw) in digits(other)
    # No tolerance for O/0 and I/1: "S1/2026" read for "SI/2026" was the most common wrong number in tuning.
    return key(value) in key(other)


def digits(s):
    return re.sub(r"\D", "", s or "")


def agrees(f, value, opinion, order):
    if f in AMOUNTS:
        v = parse_amount(opinion)
        return v is not None and abs(v) == abs(Decimal(value))
    if f == "invoice_date":
        d, options = parse_date(opinion, order)
        return d == date.fromisoformat(value) or date.fromisoformat(value) in options
    a, b = (name_key(value), name_key(opinion)) if f.endswith("_name") else (key(value), key(opinion))
    return bool(a and b) and (a in b or b in a)


def context(lines, i, seg, raw):
    """The words that label a value: before it in its own column, to its left, or just above it."""
    own = seg["t"].lower().split(raw.lower())[0] if raw.lower() in seg["t"].lower() else ""
    if re.search(r"[a-z]{3}", own):
        return own
    segs = lines[i]["s"]
    j = segs.index(seg) if seg in segs else 0
    if j and not re.search(r"\d{3}", segs[j - 1]["t"]):
        return segs[j - 1]["t"]
    if i and "b" in seg:
        for s in lines[i - 1]["s"]:
            if "b" in s and abs(s["b"][0] - seg["b"][0]) < 0.06:
                return s["t"]
    return ""


def _names(fields, lines):
    """Supplier and customer are both real text on the page, so finding them proves little.
    What separates them is the label above or beside each one."""
    sup, cus = fields["supplier_name"], fields["customer_name"]
    if sup["value"] and cus["value"] and name_key(sup["value"]) == name_key(cus["value"]):
        for r in (sup, cus):
            r["problems"].append(problem("same_party", "Supplier and customer are the same.", "conflicting"))
        return
    labelled = rules._party(lines, rules.CUSTOMER)
    kl = name_key(labelled[0]) if labelled else ""
    for rec, is_customer in ((sup, False), (cus, True)):
        if not rec["value"] or not kl:
            continue
        k = name_key(rec["value"])
        under_bill_to = bool(k) and (k in kl or kl in k)
        if is_customer and under_bill_to:
            rec["checks"].append("Next to a customer label")
        elif is_customer:
            rec["problems"].append(problem("party_unclear", f"The label for the customer points to “{labelled[0]}”, not “{rec['value']}”.", "conflicting"))
        elif under_bill_to:
            rec["problems"].append(problem("party_unclear", f"“{rec['value']}” appears under a customer label, so it may not be the supplier.", "conflicting"))
    if cus["value"] and not kl:
        cus["problems"].append(problem("party_unclear", "No customer label was found next to this name."))


TOTALS_ROW = re.compile("^(?:" + "|".join(rules.LABELS[f] for f in AMOUNTS) + ")", re.I)


def _on_its_line(a, lines):
    """Correct a line number that is off by one or two, using the description."""
    k, n = key(a.get("d")), (a.get("l") or 0) - 1
    if "cell" in a or not k:
        return a
    for j in (n, n + 1, n - 1, n + 2, n - 2):
        if 0 <= j < len(lines) and k in key(lines[j]["t"]):
            return {**a, "l": j + 1}
    return a


def _not_an_item(a, lines):
    """Models sometimes list the table heading or a totals row as a product."""
    n = (a.get("l") or 0) - 1
    if "cell" in a or not 0 <= n < len(lines):
        return False
    if not re.search(r"\d", lines[n]["t"]):
        return True
    first = lines[n]["s"][0]["t"]
    return len(lines[n]["s"]) == 2 and bool(TOTALS_ROW.match(first)) and len(amounts_in(lines[n]["t"])) <= 2


def _item(a, lines, places, evidence):
    d = (a.get("d") or "").strip()
    vals = {k: parse_amount(a.get(s)) for k, s in (("quantity", "q"), ("unit_price", "u"), ("amount", "a"))}
    if not d and vals["amount"] is None:
        return None
    rec = {"description": d or None, **{k: str(v) if v is not None else None for k, v in vals.items()}, "problems": []}
    if "cell" in a:
        return {**rec, "cell": a["cell"]}
    n = (a.get("l") or 0) - 1
    if evidence:
        near = [j for j in (n, n - 1, n + 1, n + 2) if 0 <= j < len(lines)]
        printed = [x for j in near for x in amounts_in(lines[j]["t"])]
        for k, v in vals.items():
            if v is not None and not any(abs(x) == abs(v) for x in printed):
                rec[k] = None
                rec["problems"].append(problem("not_in_document", f"The AI gave {k.replace('_', ' ')} {v} for “{d[:40]}”, which is not on that row. It was not used."))
        # A row left empty must not slip through: with nothing to calculate, no other check would notice.
        if rec["amount"] is None and not rec["problems"] and 0 <= n < len(lines) and amounts_in(lines[n]["t"]):
            rec["problems"].append(problem("row_incomplete", f"The amount of “{(d or 'this row')[:40]}” was not extracted."))
    if 0 <= n < len(lines):
        s = lines[n]["s"]
        rec.update(page=places[n]["page"])
        if places[n]["method"] == "ocr":
            rec["scanned"] = True
        if "b" in s[0]:
            rec["box"] = [s[0]["b"][0], min(x["b"][1] for x in s), s[-1]["b"][2], max(x["b"][3] for x in s)]
    return rec


# ---------------------------------------------------------------- validate
def validate(fields: dict, items: list, today: date | None = None) -> list[dict]:
    """Return issues: {"code", "category", "severity", "field", "message"}. Also sets field status."""
    issues = []

    def add(code, category, field, message, severity="review"):
        issues.append(dict(code=code, category=category, severity=severity, field=field, message=message))

    for f, rec in fields.items():
        if rec["status"] == "corrected":
            rec["problems"] = []
            if rec["value"] is None and f in REQUIRED:
                add("missing", "reading", f, f"No {label(f)} is recorded.", "note")  # a person confirmed it
            continue
        for p in rec["problems"]:
            add(p["code"], "reading", f, p["message"])
        if rec["problems"]:
            rec["status"] = "conflicting" if any(p["status"] == "conflicting" for p in rec["problems"]) else "doubtful"
        elif rec["value"] is None:
            rec["status"] = "missing"
            if f in REQUIRED:
                add("missing", "reading", f, f"No {label(f)} was found.")
            elif f in EXPECTED:
                add("missing", "reading", f, f"No {label(f)} was found.", "note")
        else:
            rec["status"] = "checked"
    for n, it in enumerate(items, 1):
        for p in it["problems"]:
            add(p["code"], "reading", f"line {n}", p["message"])
    if not items:
        add("missing", "reading", "line_items", "No line items were found.", "note")

    _arithmetic(fields, items, add)

    val = lambda f: fields.get(f, {}).get("value")
    if val("invoice_date"):
        d, today = date.fromisoformat(val("invoice_date")), today or date.today()
        if d > today + timedelta(days=1):
            add("future_date", "invoice", "invoice_date", f"The invoice date, {d:%d %B %Y}, is in the future.")
        elif d < today - timedelta(days=3650):
            add("old_date", "invoice", "invoice_date", f"The invoice date, {d:%d %B %Y}, is more than ten years ago.")
    if val("total") is not None and Decimal(val("total")) <= 0:
        add("total_not_positive", "invoice", "total", "The total is zero or negative. This may be a credit note.")
    return issues


def _arithmetic(fields, items, add):
    tol = Decimal(str(settings().amount_tolerance))
    num = lambda f: Decimal(fields[f]["value"]) if fields.get(f, {}).get("value") is not None else None
    sub, disc, ship, tax, total = (num(f) for f in AMOUNTS)

    def certain(*names):
        """Blame the invoice only if every number involved was read without doubt."""
        used = [fields[n] for n in names if fields[n]["value"] is not None]
        return all(r["status"] == "corrected" or (not r["problems"] and len(r["checks"]) != 1) for r in used)

    def passed(*names):
        for n in names:
            if fields[n]["value"] is not None and "The amounts add up" not in fields[n]["checks"]:
                fields[n]["checks"].append("The amounts add up")

    lines_ok = True
    for n, it in enumerate(items, 1):
        q, u, a = (Decimal(it[k]) if it[k] is not None else None for k in ("quantity", "unit_price", "amount"))
        if None not in (q, u, a):
            # Unit prices are often printed rounded, so the allowance grows with quantity.
            if abs(abs(q * u) - abs(a)) > max(tol, abs(q) * Decimal("0.005")):
                lines_ok = False
                # Row amounts get no second reading, so on a scan a misread digit is the likelier cause.
                add("line_math", "reading" if it["problems"] or it.get("scanned") else "invoice", f"line {n}",
                    f"Line {n}: {q.normalize():f} × {u} = {q * u:.2f}, but the line says {a}.")

    amounts = [Decimal(i["amount"]) for i in items if i["amount"] is not None]
    summed = sum(amounts) if amounts and len(amounts) == len(items) else None
    allow = max(tol, tol * len(items))
    extra = (ship or 0) - abs(disc or 0)
    if summed is not None and sub is not None:
        if abs(summed - sub) <= allow or abs(summed + extra - sub) <= allow:
            passed("subtotal")
        elif tax is not None and abs(summed - (sub + tax)) <= allow or total is not None and abs(summed - total) <= allow:
            passed("total")  # line prices include tax
        else:
            add("lines_vs_subtotal", "invoice" if lines_ok and certain("subtotal") else "reading", "subtotal",
                f"The line items add up to {summed:.2f}, but the subtotal is {sub}.")
    if total is None:
        return
    base = sub if sub is not None else summed
    if base is None:
        return
    # Some documents print a subtotal that already has the discount or shipping in it.
    ways = [base + extra + (tax or 0), base + (tax or 0), base - abs(disc or 0) + (tax or 0), base + (ship or 0) + (tax or 0)]
    if sub is None:
        ways.append(base + extra)  # tax included in line prices
    used = [f for f in AMOUNTS if num(f) is not None]
    if any(abs(w - total) <= tol for w in ways[:1]) or (sub is None or summed is not None) and any(abs(w - total) <= allow for w in ways):
        passed(*used)
    else:
        parts = f"{'Subtotal' if sub is not None else 'Lines'} {base}"
        parts += f" − discount {abs(disc)}" if disc else ""
        parts += f" + shipping {ship}" if ship else ""
        parts += f" + tax {tax}" if tax is not None else ""
        add("total_mismatch", "invoice" if certain(*used) else "reading", "total",
            f"{parts} = {ways[0]:.2f}, but the total is {total}.")


def needs_review(issues) -> bool:
    return any(i["severity"] == "review" for i in issues)
