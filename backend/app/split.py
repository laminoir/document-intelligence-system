"""Find where one invoice ends and the next begins inside a file."""
import re

from . import rules
from .values import key

PAGE_OF = re.compile(r"\bpage\s*:?\s*(\d{1,3})\s*(?:of|/)\s*(\d{1,3})\b", re.I)


def signals(lines: list[dict]) -> dict:
    ids = list(rules.label_values(lines, rules.LABELS["invoice_number"], rules._identifier))
    m = PAGE_OF.search("\n".join(l["t"] for l in lines))
    return {"id": key(ids[0][0].split()[0]) if ids and ids[0][0].split() else None,
            "page": (int(m[1]), int(m[2])) if m else None,
            "total": bool(re.search(rules.LABELS["total"], "\n".join(l["t"] for l in lines), re.I | re.M)),
            "blank": not lines}


def group(pages: list[tuple[int, list[dict]]]) -> list[dict]:
    """pages: (number, lines) in order. Returns [{"pages": [...], "unsure": bool}]."""
    out, prev = [], None
    for number, lines in pages:
        s = signals(lines)
        if s["blank"]:  # separator sheet or empty back side
            continue
        unsure = False
        if prev is None:
            new = True
        elif s["id"] and prev["id"]:
            new = s["id"] != prev["id"]
            if not new and s["page"] and s["page"][0] == 1:
                new = True  # a second copy of the same invoice; the duplicate check will flag it
        elif s["page"]:
            new = s["page"][0] == 1
        elif s["id"]:
            new = True
        else:
            new = False
            unsure = prev["total"]  # previous page already closed with a total, yet nothing says "new"
        if new:
            out.append({"pages": [number], "unsure": False})
            prev = s
        else:
            out[-1]["pages"].append(number)
            out[-1]["unsure"] |= unsure
            prev = {**s, "id": prev["id"] or s["id"], "total": prev["total"] or s["total"]}
    return out
