"""Label-based extraction without AI.

Used in three ways: as the baseline the AI has to beat in the evaluation, as a second opinion on the
AI's answers, and as a way to run the system with no model at all.
"""
import re

from .values import AMOUNT, amounts_in, parse_amount, parse_date

LABELS = {
    "invoice_number": r"(?:tax\s+)?(?:invoice|inv|bill|receipt|rechnung|facture)\s*(?:no|nr|num|number|#|id|ref(?:erence)?)\b\.?|(?:invoice|receipt)\s*#",
    "invoice_date": r"(?:invoice|issue|bill(?:ing)?|receipt)\s*date|date\s*(?:of\s*issue|issued)|issued(?:\s*on)?|^date\b",
    "subtotal": r"sub\s*-?\s*total|net\s*(?:amount|total)|total\s*(?:net|before\s*tax|excl\w*\.?(?:\s*\w+)?)|taxable\s*amount|goods\s*total",
    "discount": r"(?:less\s*)?discount|rebate",
    "shipping": r"shipping(?:\s*(?:&|and)\s*handling)?|freight|delivery\s*(?:charge|fee)|carriage|postage",
    "tax": r"(?:sales\s*|total\s*)?(?:tax|vat|gst|mwst)\b(?!\s*(?:id|no|reg|number|invoice))",
    "total": r"(?:grand|invoice)\s*total|total\s*(?:due|payable|amount|incl\w*\.?(?:\s*\w+)?)|amount\s*(?:due|payable)|balance\s*due|^total\b",
}
CUSTOMER = re.compile(r"^(?:bill(?:ed)?\s*to|sold\s*to|invoice\s*to|invoiced\s*to|customer(?:\s*name)?|client|buyer|charge\s*to|recipient)\b\s*[:\-]?\s*", re.I)
SUPPLIER = re.compile(r"^(?:from|supplier|seller|vendor|issued\s*by|sold\s*by|remit\s*to|payable\s*to)\b\s*[:\-]?\s*", re.I)
NOT_NAME = re.compile(r"invoice|receipt|bill\b|date|page \d|^\W*$|^\d", re.I)
DATE_DECOY = re.compile(r"due|deliver|order|ship|paid|period|expir|valid|print", re.I)


def label_values(lines, pattern, want):
    """Yield (value, line index) for text beside or beneath a label."""
    rx = re.compile(pattern, re.I)
    for i, line in enumerate(lines):
        for j, seg in enumerate(line["s"]):
            m = rx.search(seg["t"])
            if not m or m.start() > 14:
                continue
            for cand in [seg["t"][m.end():]] + [s["t"] for s in line["s"][j + 1:]]:
                if want(cand):
                    yield cand.strip(" :#-\t"), i
                    break
            else:
                below = under(lines, i, seg)
                if below and want(below[0]):
                    yield below[0].strip(" :#-"), below[1]


def under(lines, i, seg):
    """The nearest text directly below a segment."""
    for k in range(i + 1, min(i + 3, len(lines))):
        for s in lines[k]["s"]:
            if "b" in seg and "b" in s:
                if min(s["b"][2], seg["b"][2]) - max(s["b"][0], seg["b"][0]) > 0 and abs(s["b"][0] - seg["b"][0]) < 0.12:
                    return s["t"], k
            elif "cell" in seg and re.sub(r"\d", "", s["cell"]) == re.sub(r"\d", "", seg["cell"]):
                return s["t"], k
    return None


def _identifier(t):
    t = t.strip(" :#-")
    return bool(re.search(r"\d", t)) and len(t) < 30 and not parse_date(t)[0] and not parse_date(t)[1]


def _date(t):
    d, maybe = parse_date(t)
    return bool(d or maybe)


def _amount(t):
    t = re.sub(r"\(?\s*\d+(?:[.,]\d+)?\s*%\s*\)?", "", t)
    return bool(amounts_in(t))


def extract(lines: list[dict]) -> dict:
    out = {}

    def put(field, found):
        out[field] = {"v": found[0], "l": found[1] + 1} if found else {"v": None, "l": None}

    ids = [x for x in label_values(lines, LABELS["invoice_number"], _identifier)]
    put("invoice_number", (re.split(r"\s{2,}|\s(?=date)", ids[0][0], flags=re.I)[0], ids[0][1]) if ids else None)
    dates = [x for x in label_values(lines, LABELS["invoice_date"], _date)]
    put("invoice_date", dates[0] if dates else None)
    for f in ("subtotal", "discount", "shipping", "tax", "total"):
        found = []
        for i, line in enumerate(lines):
            t = line["t"]
            m = re.search(LABELS[f], t, re.I)
            if not m or (f in ("tax", "total") and re.match(r"\s*(?:sub|net)", t, re.I)):
                continue
            if f == "tax" and re.search(LABELS["total"], t, re.I) or f == "total" and re.search(LABELS["subtotal"], t, re.I):
                continue
            rest = re.sub(r"\(?\s*\d+(?:[.,]\d+)?\s*%\s*\)?", " ", t[m.end():])
            vals = list(AMOUNT.finditer(rest))
            if vals:
                found.append((vals[-1].group().strip(), i))
        put(f, found[-1] if found else None)
    put("supplier_name", _party(lines, SUPPLIER) or _letterhead(lines))
    put("customer_name", _party(lines, CUSTOMER))
    put("currency", _currency(lines))
    out["items"] = _items(lines)
    return out


def _party(lines, rx):
    for i, line in enumerate(lines):
        for seg in line["s"]:
            m = rx.match(seg["t"])
            if not m:
                continue
            rest = seg["t"][m.end():].strip()
            if len(rest) > 2 and not NOT_NAME.match(rest):
                return rest, i
            if len(rest) <= 2:
                if below := under(lines, i, seg):
                    return below
                j = line["s"].index(seg)
                if j + 1 < len(line["s"]):
                    return line["s"][j + 1]["t"], i
    return None


def _letterhead(lines):
    for i, line in enumerate(lines[:6]):
        for seg in line["s"]:
            if not NOT_NAME.search(seg["t"]) and re.search(r"[A-Za-z]{3}", seg["t"]) and not CUSTOMER.match(seg["t"]):
                return seg["t"], i
    return None


def _currency(lines):
    from .values import CODES
    for i, line in enumerate(lines):
        for m in re.finditer(r"\b[A-Z]{3}\b", line["t"]):
            if m.group() in CODES:
                return m.group(), i
    for i, line in enumerate(lines):
        if m := re.search(r"US\$|[$€£₹৳¥]", line["t"]):
            return m.group(), i
    return None


def _items(lines):
    head = next((i for i, l in enumerate(lines) if len(l["s"]) >= 3
                 and re.search(r"desc|item|product|service|particular|article", l["t"], re.I)
                 and re.search(r"amount|total|price|rate", l["t"], re.I)), None)
    items = []
    if head is None:
        return items
    for i in range(head + 1, len(lines)):
        t = lines[i]["t"]
        if re.search(LABELS["subtotal"] + "|" + LABELS["total"], t, re.I):
            break
        segs = [s["t"] for s in lines[i]["s"]]
        nums = [s for s in segs if parse_amount(s) is not None and not re.search(r"[A-Za-z]{4}", s)]
        words = [s for s in segs if re.search(r"[A-Za-z]{2}", s)]
        if len(nums) >= 2 and words:
            q, u, a = (nums[-3], nums[-2], nums[-1]) if len(nums) >= 3 else (None, nums[-2], nums[-1])
            items.append({"l": i + 1, "d": max(words, key=len), "q": q, "u": u, "a": a})
    return items
