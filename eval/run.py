"""Measure the system on a labeled set and compare it with simpler versions of itself.

    python -m eval.run --split test

Four versions see the same documents:
  labels   label matching only, no AI
  ai       the AI's answers, used as given
  ai+rules plus validation rules (missing fields, arithmetic, dates)
  full     plus evidence checks: value must be in the document, second OCR engine, label agreement
"""
import argparse
import json
import math
import statistics
import sys
import time
from datetime import date
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app import checks, core, extract as ex, rules  # noqa: E402
from app.config import settings  # noqa: E402
from app.intake import identify  # noqa: E402
from app.values import key, name_key  # noqa: E402

OUT = Path(__file__).parent / "out"
FIELDS = ["invoice_number", "invoice_date", "supplier_name", "customer_name", "currency", "subtotal", "tax", "total"]
ARMS = ["labels", "ai", "ai+rules", "full"]
TODAY = date(2026, 12, 23)


def same(f, got, want):
    if f in ("subtotal", "tax", "total"):
        return Decimal(got) == Decimal(want)
    if f == "invoice_number":
        return key(got) == key(want)
    if f in ("supplier_name", "customer_name"):
        return name_key(got) == name_key(want)
    return got == want


def score_fields(fields, truth):
    out = {}
    for f in FIELDS:
        got, want = fields[f]["value"], truth[f]
        out[f] = ("correct" if want is None else "missed") if got is None else (
            "wrong" if want is None or not same(f, got, want) else "correct")
    return out


def score_items(items, truth):
    ok = 0
    left = list(items)
    for t in truth["items"]:
        for g in left:
            nums = [(g[k], t[k]) for k in ("quantity", "unit_price", "amount")]
            if all(a is not None and Decimal(a) == Decimal(b) for a, b in nums) and key(g["description"]) == key(t["description"]):
                ok += 1
                left.remove(g)
                break
    return ok, len(truth["items"]), len(items)


def wilson(k, n):
    if not n:
        return (0.0, 1.0)
    p, z = k / n, 1.96
    m, s = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (max(0, (m - s) / (1 + z * z / n)), min(1, (m + s) / (1 + z * z / n)))


def run(split, limit=None, quick=False):
    labels = json.loads((OUT / split / "labels.json").read_text())[:limit]
    cache_file = OUT / f"cache-{split}.json"
    cache = json.loads(cache_file.read_text()) if cache_file.exists() else {}
    if settings().extractor != "rules":
        ex.call_local("Document lines:\n[1] warm up") if settings().extractor == "local" else None
    rows, docs = [], []
    for lab in labels:
        path = OUT / split / lab["file"]
        t0 = time.perf_counter()
        doc = {"file": lab["file"], "form": lab["form"], "ok": False}
        docs.append(doc)
        try:
            kind = identify(path.name, path.read_bytes())
            from app.readers import count_pages
            pages, images = [], {}
            for num, r in core.read_pages(path, kind, list(range(1, count_pages(path, kind) + 1))):
                if isinstance(r, Exception):
                    raise r
                pages.append({"number": num, "lines": r.lines, "method": r.method, "confidence": r.confidence})
                if r.image is not None:
                    images[num] = r.image
            doc["read_s"] = time.perf_counter() - t0
            segs = core.plan_segments(path, kind, pages)
            doc["found"], doc["expected"] = len(segs), len(lab["invoices"])
            doc["ai_s"] = doc["check_s"] = 0.0
            for seg, truth in zip(segs, lab["invoices"]):
                mine = [p for p in pages if p["number"] in seg["pages"]]
                lines = [l for p in mine for l in p["lines"]]
                places = [{"page": p["number"], "method": p["method"]} for p in mine for _ in p["lines"]]
                results = {}
                if seg["answer"] is not None:
                    f, i = core._from_cells(seg["answer"], mine[0]["number"])
                    issues = checks.validate(f, i, TODAY)
                    results = {a: (f, i, issues if a in ("ai+rules", "full") else []) for a in ARMS}
                    raw = None
                else:

                    def put(k, v):
                        cache[k] = {"answer": v}

                    t1 = time.perf_counter()
                    try:
                        hit = lambda k: cache.get(k, {}).get("answer")
                        raw, _ = ex.extract(lines, hit, put)
                        failed = None
                    except ex.ExtractionFailed as e:
                        raw, failed = {"items": []}, str(e)
                    k = f"time:{path.name}:{ex.PROMPT_VERSION}"
                    spent = time.perf_counter() - t1
                    if spent > 0.2 or k not in cache:
                        cache[k] = spent
                    doc["ai_s"] += cache[k]
                    lf, li = checks.build(rules.extract(lines), lines, places, None, False)
                    results["labels"] = (lf, li, [])
                    # The plain AI arm also reads the table with the model. Its answer is cached and timed apart.
                    t1 = time.perf_counter()
                    try:
                        plain = raw if quick else ex.extract(lines, hit, put, read_table=False)[0]
                    except ex.ExtractionFailed:
                        plain = {"items": []}
                    k, spent = f"plain:{path.name}:{ex.PROMPT_VERSION}", time.perf_counter() - t1
                    if spent > 0.2 or k not in cache:
                        cache[k] = spent
                    doc["plain_ai_s"] = doc.get("plain_ai_s", 0) + (cache[k] if cache[k] > 0.2 else doc["ai_s"])
                    af, ai = checks.build(plain, lines, places, None, False)
                    results["ai"] = (af, ai, [])
                    bf, bi = checks.build(plain, lines, places, None, False)
                    results["ai+rules"] = (bf, bi, checks.validate(bf, bi, TODAY))
                    t2 = time.perf_counter()
                    ff, fi = checks.build(raw, lines, places, core.Rereader(images, places), True)
                    issues = checks.validate(ff, fi, TODAY)
                    worst = min(p["confidence"] for p in mine)
                    if worst < 0.6:
                        issues.append(dict(code="poor_scan", category="reading", severity="review", field=None, message=""))
                    doc["check_s"] += time.perf_counter() - t2
                    results["full"] = (ff, fi, issues)
                    if failed:
                        for a in ("ai+rules", "full"):
                            results[a][2].append(dict(code="extraction_failed", category="reading", severity="review", field=None, message=failed))
                for arm, (f, i, issues) in results.items():
                    rows.append({"file": lab["file"], "form": lab["form"], "style": lab["style"], "fault": lab["fault"],
                                 "must_flag": lab["must_flag"], "arm": arm, "fields": score_fields(f, truth),
                                 "got": {k: v["value"] for k, v in f.items()}, "want": {k: truth[k] for k in FIELDS},
                                 "items": score_items(i, truth), "flagged": checks.needs_review(issues),
                                 "issues": [(x["code"], x["category"], x["field"]) for x in issues if x["severity"] == "review"]})
            doc["ok"] = doc["found"] == doc["expected"]
        except Exception as e:
            doc["error"] = f"{type(e).__name__}: {e}"
        doc["total_s"] = doc.get("read_s", 0) + doc.get("ai_s", 0) + doc.get("check_s", 0)
        cache_file.write_text(json.dumps(cache))
        print(".", end="", flush=True)
    print()
    return rows, docs


def summarise(rows, docs):
    s = {"documents": len(docs), "documents_ok": sum(d["ok"] for d in docs), "arms": {}}
    for arm in ARMS:
        rs = [r for r in rows if r["arm"] == arm]
        cells = [(f, v, r) for r in rs for f, v in r["fields"].items()]
        n = len(cells)
        passed = [r for r in rs if not r["flagged"]]
        bad = [r for r in passed if "wrong" in r["fields"].values()]
        it = [r["items"] for r in rs if r["form"] != "register"]
        s["arms"][arm] = {
            "invoices": len(rs), "fields": n,
            "field_accuracy": sum(v == "correct" for _, v, _ in cells) / n,
            "wrong_values": sum(v == "wrong" for _, v, _ in cells), "missed_values": sum(v == "missed" for _, v, _ in cells),
            "passed": len(passed), "passed_with_error": len(bad), "passed_error_ci": wilson(len(bad), len(passed)),
            "wrong_values_unflagged": sum(v == "wrong" for _, v, r in cells if not r["flagged"]),
            "faults_missed": sum(1 for r in rs if r["must_flag"] and not r["flagged"]),
            "faults": sum(1 for r in rs if r["must_flag"]),
            "clean_flagged": sum(1 for r in rs if r["flagged"] and not r["must_flag"] and "wrong" not in r["fields"].values() and "missed" not in r["fields"].values()),
            "items_correct": sum(a for a, _, _ in it), "items_expected": sum(b for _, b, _ in it), "items_returned": sum(c for *_, c in it),
        }
    full = [r for r in rows if r["arm"] == "full"]
    s["by_field"] = {f: {a: sum(r["fields"][f] == "correct" for r in rows if r["arm"] == a) / max(1, len(full)) for a in ARMS} for f in FIELDS}
    s["by_form"] = {}
    for form in dict.fromkeys(r["form"] for r in full):
        rs = [r for r in full if r["form"] == form]
        ds = [d for d in docs if d["form"] == form and "read_s" in d]
        c = [v for r in rs for v in r["fields"].values()]
        s["by_form"][form] = {"invoices": len(rs), "field_accuracy": c.count("correct") / len(c), "wrong": c.count("wrong"),
                              "passed": sum(not r["flagged"] for r in rs),
                              "passed_with_error": sum(not r["flagged"] and "wrong" in r["fields"].values() for r in rs),
                              "median_read_s": statistics.median(d["read_s"] for d in ds),
                              "median_ai_s": statistics.median(d["ai_s"] for d in ds),
                              "median_check_s": statistics.median(d["check_s"] for d in ds)}
    s["by_fault"] = {}
    for fault in dict.fromkeys(r["fault"] for r in full if r["fault"]):
        rs = [r for r in full if r["fault"] == fault]
        s["by_fault"][fault] = {"planted": len(rs), "flagged": sum(r["flagged"] for r in rs),
                                "invoices_with_wrong_value": sum("wrong" in r["fields"].values() for r in rs)}
    ts = sorted(d["total_s"] for d in docs if d["form"] != "register")
    s["seconds"] = {"median": statistics.median(ts), "p95": ts[min(len(ts) - 1, math.ceil(0.95 * len(ts)) - 1)], "max": ts[-1]} if ts else {}
    s["failures"] = [d for d in docs if not d["ok"]]
    return s


def show(s, rows):
    print(f"documents ok {s['documents_ok']}/{s['documents']}  seconds {s['seconds']}")
    for a, v in s["arms"].items():
        print(f"{a:9} acc {v['field_accuracy']:.3f} wrong {v['wrong_values']:3} missed {v['missed_values']:3} | passed {v['passed']}/{v['invoices']} "
              f"with error {v['passed_with_error']} | faults missed {v['faults_missed']}/{v['faults']} | clean flagged {v['clean_flagged']} | "
              f"items {v['items_correct']}/{v['items_expected']} ({v['items_returned']} returned)")
    print({f: {a: round(x, 2) for a, x in v.items()} for f, v in s["by_field"].items()})
    print(json.dumps(s["by_form"], default=lambda x: x)); print(s["by_fault"]); print(s["failures"])


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="dev")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--quick", action="store_true", help="do not ask the AI again without the table reader; the two AI-only versions are then not meaningful")
    ap.add_argument("--errors", action="store_true")
    a = ap.parse_args()
    rows, docs = run(a.split, a.limit, a.quick)
    s = summarise(rows, docs)
    s["model"], s["prompt_version"] = ex.model_name(), ex.PROMPT_VERSION
    (OUT / f"results-{a.split}.json").write_text(json.dumps({"summary": s, "rows": rows, "documents": docs}, indent=1))
    show(s, rows)
    if a.errors:
        for r in rows:
            if r["arm"] == "full" and (set(r["fields"].values()) - {"correct"} or r["flagged"] or r["items"][0] != r["items"][1] and r["form"] != "register"):
                print(r["file"], r["form"], r["style"], r["fault"], "FLAG" if r["flagged"] else "PASS", r["issues"], "items", r["items"],
                      {f: (v, r["got"][f], r["want"][f]) for f, v in r["fields"].items() if v != "correct"})
