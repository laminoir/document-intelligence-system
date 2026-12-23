"""Read amounts, dates and currencies as printed. When a value has two possible meanings, say so
and return no value: the caller sends it to a person."""
import re
from datetime import date
from decimal import Decimal, InvalidOperation

AMOUNT = re.compile(r"\(?-?\s*(?:\d{1,3}(?:[ ,.'\u00a0\u202f]\d{2,3})+|\d+)(?:[.,]\d{1,4})?\s*-?\)?")

MONTHS = {m: i + 1 for i, m in enumerate(
    "jan feb mar apr may jun jul aug sep oct nov dec".split())}

SYMBOLS = {"€": "EUR", "£": "GBP", "₹": "INR", "৳": "BDT", "₩": "KRW", "US$": "USD", "A$": "AUD", "C$": "CAD",
           "S$": "SGD", "HK$": "HKD", "NZ$": "NZD"}
CODES = set("USD EUR GBP INR BDT JPY CNY AUD CAD CHF SGD HKD NZD SEK NOK DKK PLN CZK HUF AED SAR ZAR BRL MXN "
            "TRY KRW THB MYR IDR PHP PKR LKR NPR VND ILS EGP NGN KES QAR KWD".split())


def parse_amount(raw) -> Decimal | None:
    if raw is None:
        return None
    s = str(raw).strip()
    if not re.search(r"\d", s):
        return None
    negative = bool(re.search(r"\(\s*[^)]*\d[^)]*\)|-\s*[^\d\s]{0,3}\s*\d|\d\s*-\s*$", s))
    s = re.sub(r"[^\d.,]", "", s).strip(".,")
    if not s:
        return None
    dot, comma = s.rfind("."), s.rfind(",")
    if dot >= 0 and comma >= 0:
        dec = "." if dot > comma else ","
        s = s.replace("," if dec == "." else ".", "").replace(dec, ".")
    elif dot >= 0 or comma >= 0:
        sep = "." if dot >= 0 else ","
        head, _, tail = s.rpartition(sep)
        # 1,234 or 1.234.567 are thousands; 12,50 and 12.5 are decimals; "1.250" (dot, 3 digits) is a decimal
        # only when the group before it cannot be a thousands group.
        thousands = s.count(sep) > 1 or (len(tail) == 3 and 1 <= len(head) <= 3 and head != "0")
        s = s.replace(sep, "") if thousands else s.replace(sep, ".")
    if s.count(".") > 1:
        return None
    try:
        v = Decimal(s)
    except InvalidOperation:
        return None
    return -v if negative else v


def amounts_in(text: str) -> list[Decimal]:
    out = []
    for m in AMOUNT.finditer(text):
        v = parse_amount(m.group())
        if v is not None:
            out.append(v)
    return out


def date_order(texts) -> str | None:
    """'dmy' or 'mdy' if some date in the document can only be read one way."""
    seen = set()
    for t in texts:
        for a, b in re.findall(r"\b(\d{1,2})[./-](\d{1,2})[./-]\d{2,4}\b", t):
            if int(a) > 12 >= int(b):
                seen.add("dmy")
            elif int(b) > 12 >= int(a):
                seen.add("mdy")
    return seen.pop() if len(seen) == 1 else None


def parse_date(raw, order: str | None = None) -> tuple[date | None, list[date]]:
    """Return (date, []) or (None, [the possible dates]) when day and month cannot be told apart."""
    if not raw:
        return None, []
    s = str(raw).strip().lower()

    def make(y, m, d):
        y = int(y)
        y += 2000 if y < 100 else 0
        try:
            return date(y, int(m), int(d)) if 1990 <= y <= 2100 else None
        except ValueError:
            return None

    if m := re.search(r"\b(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\b", s):
        return make(*m.groups()), []
    if m := re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?[\s.\-/]*([a-z]{3})[a-z]*[\s.,\-/]*(\d{4}|\d{2})\b", s):
        if m[2] in MONTHS:
            return make(m[3], MONTHS[m[2]], m[1]), []
    if m := re.search(r"\b([a-z]{3})[a-z]*\.?\s*(\d{1,2})(?:st|nd|rd|th)?[\s,]+(\d{4})\b", s):
        if m[1] in MONTHS:
            return make(m[3], MONTHS[m[1]], m[2]), []
    if m := re.search(r"\b(\d{1,2})([./-])(\d{1,2})[./-](\d{4}|\d{2})\b", s):
        a, sep, b, y = m.groups()
        dmy, mdy = make(y, b, a), make(y, a, b)
        if dmy == mdy or not mdy:
            return dmy, []
        if not dmy:
            return mdy, []
        if order or sep == ".":  # dotted dates are day first by convention
            return (mdy if order == "mdy" else dmy), []
        return None, [dmy, mdy]
    return None, []


def parse_currency(raw) -> tuple[str | None, bool]:
    """Return (ISO code, ambiguous). A bare $ or ¥ names several currencies."""
    if not raw:
        return None, False
    s = str(raw).strip()
    for code in re.findall(r"(?<![A-Za-z])[A-Za-z]{3}(?![A-Za-z])", s):
        if code.upper() in CODES:
            return code.upper(), False
    for sym in sorted(SYMBOLS, key=len, reverse=True):
        if sym in s:
            return SYMBOLS[sym], False
    if re.search(r"\bTk\b", s, re.I):
        return "BDT", False
    return None, bool(re.search(r"[$¥]", s))


def key(s: str | None) -> str:
    """Compare identifiers without punctuation, case or leading zeros in numbers."""
    return re.sub(r"[^a-z0-9]", "", (s or "").lower()).lstrip("0")


def name_key(s: str | None) -> str:
    s = re.sub(r"\b(ltd|limited|inc|llc|gmbh|co|corp|corporation|company|plc|pvt|bv|sa|ag|pte)\b\.?", "", (s or "").lower())
    return re.sub(r"[^a-z0-9]", "", s)
