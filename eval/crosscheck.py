"""Measure cross-verification: PDF against PDF and PDF against Excel, with planted differences.

    python -m eval.crosscheck --seed 202

Every pair is the same invoice in two files with different layouts. In half of the pairs the second file
is changed in one known way. Both files go through the whole reading pipeline, so reading mistakes count.
"""
import argparse
import io
import json
import random
import time
from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace

from eval.generate import DATE_STYLES, GOODS, OUT, cents, layout, make_truth, rasterise, scan, write_form_sheet
from eval.run import TODAY

from app import checks, compare, core  # noqa: E402  (eval.run sets the path)
from app.extract import model_name  # noqa: E402

KINDS = ["same_total", "row_removed", "total", "date", "item_swapped"]
FIELD = {"total": "total", "date": "invoice_date"}  # the rest must show up in the item rows


def change(t: dict, kind: str, rng):
    items = t["items"]
    if kind == "same_total":  # twice as many at half the price: every total stays the same
        i = rng.choice(items)
        price = cents(D(i["unit_price"]) / 2)
        i.update(quantity=str(int(i["quantity"]) * 2), unit_price=str(price), amount=str(price * int(i["quantity"]) * 2))
    elif kind == "row_removed":
        items.pop(rng.randrange(len(items)))
    elif kind == "item_swapped":
        i = rng.choice(items)
        i["description"] = rng.choice([g[0] for g in GOODS if g[0] not in {x["description"] for x in items}])
    elif kind == "total":  # a typing mistake
        t["total"] = str(D(t["total"]) + 90)
    elif kind == "date":
        t["invoice_date"] = (date.fromisoformat(t["invoice_date"]) + timedelta(days=1)).isoformat()


def make_pair(rng, n, kind):
    while True:
        t = make_truth(rng, "test", n)
        # Two rows or more, so one can be removed; even prices, so halving one is exact.
        if len(t["items"]) > 1 and all(int(D(i["unit_price"]) * 100) % 2 == 0 for i in t["items"]):
            break
    other = json.loads(json.dumps(t))
    if kind:
        change(other, kind, rng)
    return t, other


def write(t, path: Path, style, rng, scanned=False):
    t = {**t, "_date_style": rng.choice(DATE_STYLES), "_euro": False}
    if path.suffix == ".xlsx":
        return write_form_sheet(t, path)
    buf = io.BytesIO()
    layout(style, t, buf)
    if scanned:
        first, *rest = [scan(i, rng, "light") for i in rasterise(buf.getvalue())]
        first.save(path, save_all=True, append_images=rest)
    else:
        path.write_bytes(buf.getvalue())


def read(path: Path):
    (r, *more) = core.process_file(path, "xlsx" if path.suffix == ".xlsx" else "pdf", today=TODAY)["invoices"]
    v = {f: r["fields"][f]["value"] for f in checks.HEADER}
    num = lambda f: D(v[f]) if v[f] is not None else None
    return SimpleNamespace(
        id=path.name, document_id=path.name, page_from=1, invoice_number=v["invoice_number"], supplier_name=v["supplier_name"],
        customer_name=v["customer_name"], currency=v["currency"], subtotal=num("subtotal"), tax=num("tax"), total=num("total"),
        invoice_date=date.fromisoformat(v["invoice_date"]) if v["invoice_date"] else None, line_items=r["items"],
        status="needs_review" if more or checks.needs_review(r["issues"]) else "passed")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", type=int, default=30)
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    rng, out, results = random.Random(f"cross-{a.seed}"), OUT / f"cross-{a.seed}", []
    out.mkdir(parents=True, exist_ok=True)
    start = time.time()
    for n in range(a.pairs):
        kind = KINDS[n // 2 % len(KINDS)] if n % 2 else None
        form, scanned = [("xlsx", False), ("pdf", False), ("xlsx", True), ("pdf", True)][n // 2 % 4]
        t, other = make_pair(rng, n, kind)
        x, y = out / f"{n:02d}-a.pdf", out / f"{n:02d}-b.{form}"
        write(t, x, "letter", rng, scanned)
        write(other, y, "boxed", rng)
        left, right = read(x), read(y)
        r = compare.compare([left], [right])
        pairs = r["matched"] + r["different"]
        found = [d for p in pairs for d in p["differences"] if d["kind"] == "different"]
        want = FIELD.get(kind, "line_items")
        results.append({
            "pair": n, "against": form, "scan": scanned, "planted": kind, "paired": bool(pairs),
            "rows_compared": any(p["rows_compared"] for p in pairs),
            "found": bool(kind) and any(d["field"] == want for d in found),
            "found_without_rows": bool(kind) and any(d["field"] != "line_items" and d["field"] == want for d in found),
            "reported": [[d["field"], d.get("part"), d["a"], d["b"]] for d in found],
            "not_compared": [d["field"] for p in pairs for d in p["differences"] if d["kind"] == "missing"],
            "to_review": "needs_review" in (left.status, right.status)})
        print(json.dumps(results[-1]), flush=True)
    planted, clean = ([r for r in results if bool(r["planted"]) is b] for b in (True, False))
    summary = {"model": model_name(), "seed": a.seed, "pairs": len(results), "paired": sum(r["paired"] for r in results),
               "rows_compared": sum(r["rows_compared"] for r in results),
               "planted": len(planted), "found": sum(r["found"] for r in planted),
               "found_comparing_header_values_only": sum(r["found_without_rows"] for r in planted),
               "unchanged": len(clean), "unchanged_reported_different": sum(bool(r["reported"]) for r in clean),
               "of_those_already_in_review": sum(bool(r["reported"]) and r["to_review"] for r in clean),
               "seconds": round(time.time() - start)}
    print(json.dumps(summary, indent=1))
    (OUT / f"crosscheck-{a.seed}.json").write_text(json.dumps({"summary": summary, "pairs": results}, indent=1))


if __name__ == "__main__":
    main()
