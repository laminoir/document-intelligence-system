"""The document steps without any database, so the workers, the tests and the evaluation run the same code."""
from pathlib import Path

from . import checks, ocr, tables
from .extract import ExtractionFailed, extract
from .readers import PageResult, open_image, open_pdf, read_image_frame, read_pdf_page, read_sheets, sheet_lines
from .split import group


def read_pages(path: Path, kind: str, numbers: list[int]):
    """Yield (number, PageResult or Exception). One bad page does not stop the others."""
    pdf = open_pdf(path) if kind == "pdf" else None
    sheets = read_sheets(path, kind) if kind in ("xlsx", "xls", "csv") else None
    for n in numbers:
        try:
            if pdf:
                yield n, read_pdf_page(pdf, n)
            elif sheets:
                name, rows = sheets[n - 1]
                yield n, PageResult("sheet", sheet_lines(rows), 1.0, None, name)
            else:
                yield n, read_image_frame(path, n)
        except Exception as e:
            yield n, e


def plan_segments(path: Path, kind: str, pages: list[dict], options: dict | None = None) -> list[dict]:
    """pages: [{"number", "lines"}]. Returns the invoices to extract:
    {"pages": [...], "unsure": bool, "answer": ready-made answer for register rows or None}."""
    options = options or {}
    if kind in ("xlsx", "xls", "csv"):
        out, sheets = [], read_sheets(path, kind)
        for p in pages:
            rows = sheets[p["number"] - 1][1]
            found = tables.find_register(rows, options.get("column_map"))
            if found:
                out += [{"pages": [p["number"]], "unsure": False, "answer": a} for a in tables.read_register(rows, *found)]
            elif len(p["lines"]) >= 3 and _looks_like_invoice(p["lines"]):
                out.append({"pages": [p["number"]], "unsure": False, "answer": None})
        return out
    if options.get("page_groups"):  # a person set the boundaries
        return [{"pages": list(range(a, b + 1)), "unsure": False, "answer": None} for a, b in options["page_groups"]]
    return [{**g, "answer": None} for g in group([(p["number"], p["lines"]) for p in pages])]


def _looks_like_invoice(lines) -> bool:
    import re
    text = "\n".join(l["t"] for l in lines)
    return bool(re.search(r"invoice|receipt|bill|total|amount", text, re.I) and re.search(r"\d", text))


def process_segment(pages: list[dict], answer: dict | None, reread=None, cache_get=None, cache_put=None, evidence=True):
    """pages: [{"number", "lines", "method", "confidence"}]. Returns (fields, items, extra issues, extractor)."""
    lines = [l for p in pages for l in p["lines"]]
    places = [{"page": p["number"], "method": p["method"]} for p in pages for _ in p["lines"]]
    if answer is not None:
        return (*_from_cells(answer, pages[0]["number"]), [], "columns")
    extra = []
    try:
        answer, name = extract(lines, cache_get, cache_put)
    except ExtractionFailed as e:
        extra.append(dict(code="extraction_failed", category="reading", severity="review", field=None, message=str(e)))
        answer, name = {"items": []}, "none"
    fields, items = checks.build(answer, lines, places, reread, evidence)
    worst = min((p["confidence"] for p in pages if p["confidence"] is not None), default=1.0)
    if evidence and worst < 0.6:
        extra.append(dict(code="poor_scan", category="reading", severity="review", field=None,
                          message=f"The scan is hard to read (average confidence {worst:.0%}). A better copy may help."))
    return fields, items, extra, name


def _from_cells(answer: dict, page: int):
    """Register rows: the cell is the evidence, the column heading is the label."""
    lines, wrapped = [], {"items": answer["items"]}
    for f in checks.HEADER:
        a = answer.get(f) or {"v": None}
        if a["v"]:
            lines.append({"t": a["v"], "s": [{"t": a["v"], "cell": a["cell"], "c": 1.0}]})
            wrapped[f] = {"v": a["v"], "l": len(lines)}
    fields = {}
    order = checks.date_order([l["t"] for l in lines])
    for f in checks.HEADER:
        fields[f] = checks._field(f, wrapped.get(f, {}), lines, [{"page": page, "method": "sheet"}] * len(lines),
                                  order, None, None, True)
        if fields[f]["value"]:
            fields[f]["checks"] = ["Read from its column"] + ["Column heading matches"]
    items = [i for i in (checks._item(a, [], [], True) for a in answer["items"]) if i]
    return fields, items


class Rereader:
    """Second OCR engine over saved page images."""

    def __init__(self, images: dict, places: list[dict]):
        self.images, self.places = images, places

    def __call__(self, i, box):
        img = self.images.get(self.places[i]["page"])
        return ocr.second_reading(img, box) if img is not None else ""


def process_file(path: Path, kind: str, evidence=True, options=None, today=None) -> dict:
    """Whole document in one process: used by the evaluation and tests."""
    from .readers import count_pages
    pages, images, failed = [], {}, []
    for n, r in read_pages(path, kind, list(range(1, count_pages(path, kind) + 1))):
        if isinstance(r, Exception):
            failed.append((n, str(r)))
            continue
        pages.append({"number": n, "lines": r.lines, "method": r.method, "confidence": r.confidence})
        if r.image is not None:
            images[n] = r.image
    invoices = []
    for seg in plan_segments(path, kind, pages, options):
        mine = [p for p in pages if p["number"] in seg["pages"]]
        places = [{"page": p["number"]} for p in mine for _ in p["lines"]]
        fields, items, extra, name = process_segment(mine, seg["answer"], Rereader(images, places), evidence=evidence)
        invoices.append({"fields": fields, "items": items, "issues": checks.validate(fields, items, today) + extra,
                         "pages": seg["pages"], "extractor": name})
    return {"pages": pages, "failed": failed, "invoices": invoices}
