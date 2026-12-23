"""Print the report's figures from a result file:  python -m eval.tables eval/results/heldout-first.json"""
import json
import statistics
import sys

from eval.run import ARMS, FIELDS, wilson

d = json.load(open(sys.argv[1]))
rows = d["rows"]
ai = [r for r in rows if r["form"] != "register"]
pct = lambda a, b: f"{a}/{b} ({a / b:.0%})" if b else "0/0"
print("| Version | Fields right | Wrong | Missing | Passed | Of those, wrong | Range (95%) | Faults missed | Rows right |")
for arm in ARMS:
    r = [x for x in ai if x["arm"] == arm]
    c = [v for x in r for v in x["fields"].values()]
    p = [x for x in r if not x["flagged"]]
    bad = [x for x in p if "wrong" in x["fields"].values()]
    lo, hi = wilson(len(bad), len(p))
    print(f"| {arm} | {pct(c.count('correct'), len(c))} | {c.count('wrong')} | {c.count('missed')} | {pct(len(p), len(r))} | {pct(len(bad), len(p))} | {lo:.0%}–{hi:.0%} | "
          f"{pct(sum(x['must_flag'] and not x['flagged'] for x in r), sum(x['must_flag'] for x in r))} | {pct(sum(x['items'][0] for x in r), sum(x['items'][1] for x in r))} |")
full, lab = ([x for x in ai if x["arm"] == a] for a in ("full", "labels"))
for f in FIELDS:
    print(f, "| labels", pct(sum(x["fields"][f] == "correct" for x in lab), len(lab)), "| full", pct(sum(x["fields"][f] == "correct" for x in full), len(full)))
for form in dict.fromkeys(x["form"] for x in full):
    r = [x for x in full if x["form"] == form]
    c = [v for x in r for v in x["fields"].values()]
    ds = [x for x in d["documents"] if x["form"] == form]
    t = sorted(x["total_s"] for x in ds)
    print(form, len(r), "right", pct(c.count("correct"), len(c)), "passed", sum(not x["flagged"] for x in r), "median s", round(statistics.median(t), 1), "max", round(t[-1], 1),
          "| read", round(statistics.median(x["read_s"] for x in ds), 3), "ai", round(statistics.median(x["ai_s"] for x in ds), 1), "plain ai", round(statistics.median(x.get("plain_ai_s", 0) for x in ds), 1), "check", round(statistics.median(x["check_s"] for x in ds), 3))
ok = [x for x in full if x["flagged"] and not x["must_flag"] and set(x["fields"].values()) == {"correct"}]
print("flagged though every field was right and no fault planted:", len(ok), "of", len(full))
print("passed with wrong value:", [(x["file"], x["fault"], {f: (x["got"][f], x["want"][f]) for f, v in x["fields"].items() if v == "wrong"}) for x in full if not x["flagged"] and "wrong" in x["fields"].values()])
print("register rows:", sum(x["form"] == "register" and x["arm"] == "full" for x in rows), "| documents", len(d["documents"]), "ok", sum(x["ok"] for x in d["documents"]), "| mean s", round(statistics.mean(x["total_s"] for x in d["documents"] if x["form"] != "register"), 1), "| seconds", d["summary"]["seconds"])
