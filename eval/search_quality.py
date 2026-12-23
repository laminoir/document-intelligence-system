"""Does semantic search find invoices that keyword search misses?   python -m eval.search_quality

40 invoices and 20 queries with answers fixed by hand before the first run. The similarity limit was
chosen with the five CALIBRATION queries only.
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

INVOICES = [  # supplier, goods
    ("Hartwell Interiors", "Oak desk; Swivel chair"), ("Morrow & Finch", "Bookcase, walnut; Filing cabinet"), ("Bitstream Ltd", "Virtual server, monthly; Object storage 2 TB"),
    ("Cobalt Systems", "Domain renewal; SSL certificate"), ("Green Fork", "Lunch buffet, 40 guests; Coffee and pastries"), ("Bellini Trattoria", "Dinner for 6; Mineral water"),
    ("SwiftHaul", "Pallet transport Hamburg–Lyon; Fuel surcharge"), ("Parcelwise", "Express courier, 12 parcels"), ("Inkwell Print", "Business cards 500 pcs; Letterhead"),
    ("Pagecraft", "Brochure printing A5, 2,000 copies"), ("ClearView Windows", "Window washing, 3 floors"), ("Sparkle Team", "Office deep cleaning; Carpet shampoo"),
    ("Voltline", "Rewiring of meeting room; Circuit breaker"), ("Pipewright & Co", "Leaking tap repair; New boiler valve"), ("Norse Legal LLP", "Contract drafting, 6 hours"),
    ("Ledger & Lane", "Annual audit; VAT return preparation"), ("MediSupply", "Nitrile gloves; Surgical masks"), ("LabCore", "Microscope slides; Pipette tips"),
    ("Aqua Vending", "Water cooler rental; Paper cups"), ("ToolBarn", "Cordless drill; Hammer; Screws 4×40"), ("Pixel Foundry", "Logo redesign; Website banners"),
    ("AdReach", "Social media campaign, March"), ("SkyJet Travel", "Return flight Dhaka–Singapore"), ("Hotel Marlin", "3 nights, double room; Breakfast"),
    ("Metro Cabs", "Airport transfer"), ("SafeGuard", "Night watchman, 30 days; CCTV camera"), ("Lingua Plus", "Translation of manual, English to German"),
    ("BrightMinds", "First-aid course, 10 staff"), ("Evergreen", "Lawn mowing; Hedge trimming"), ("FleetFix", "Oil change; Brake pads"),
    ("TyreHouse", "Winter tyres, set of 4"), ("PowerGrid", "Electricity, February, 4,210 kWh"), ("NorthGas", "Natural gas, Q1"), ("FibreNet", "Internet line 1 Gbit, monthly"),
    ("TelcoOne", "Mobile phone plans, 25 lines"), ("Compute Depot", "Laptop 14 inch; Docking station"), ("ScreenWorld", "Monitor 27 inch; HDMI cable"),
    ("PaperTrail", "A4 copy paper; Ballpoint pens; Staples"), ("InsureWell", "Property insurance, annual premium"), ("TalentBridge", "Recruitment fee, junior accountant"),
]
CALIBRATION = [("umbrella stands", []), ("roof repair", []), ("printed leaflets", ["Pagecraft"]), ("keeping the garden tidy", ["Evergreen"]), ("company cars maintenance", ["FleetFix", "TyreHouse"])]
QUERIES = [
    ("office furniture", ["Hartwell Interiors", "Morrow & Finch"]), ("cloud hosting", ["Bitstream Ltd"]), ("catering for an event", ["Green Fork"]), ("restaurant meal", ["Bellini Trattoria"]),
    ("freight and logistics", ["SwiftHaul", "Parcelwise"]), ("stationery", ["PaperTrail"]), ("plumbing work", ["Pipewright & Co"]), ("electrician", ["Voltline"]), ("lawyer fees", ["Norse Legal LLP"]),
    ("accounting services", ["Ledger & Lane"]), ("protective equipment for hospital staff", ["MediSupply"]), ("laboratory consumables", ["LabCore"]), ("graphic design", ["Pixel Foundry"]),
    ("advertising", ["AdReach"]), ("business trip accommodation", ["Hotel Marlin"]), ("plane tickets", ["SkyJet Travel"]), ("security services", ["SafeGuard"]), ("staff training", ["BrightMinds"]),
    ("utility bills for energy", ["PowerGrid", "NorthGas"]), ("computer hardware", ["Compute Depot", "ScreenWorld"])]


def main():
    import pgserver
    tmp = Path(tempfile.mkdtemp(prefix="dq"))
    server = pgserver.get_server(tmp / "pg")
    os.environ["DOCINTEL_DATABASE_URL"] = server.get_uri().replace("postgresql://", "postgresql+psycopg://", 1)
    try:
        from app import search
        from app.db import Document, Invoice, engine, init_db, session
        init_db()
        with session() as s:
            d = Document(filename="f", stored_name="f", sha256="0" * 64, kind="pdf", size=1)
            s.add(d)
            s.flush()
            for n, (sup, goods) in enumerate(INVOICES):
                i = Invoice(document_id=d.id, segment=n, page_from=1, page_to=1, fields={}, supplier_name=sup, status="passed",
                            line_items=[{"description": g.strip()} for g in goods.split(";")])
                s.add(i)
                search.index(i)
            s.commit()
            run = lambda q, mode: [i.supplier_name for i, _ in search.find(s, q, mode, 5, 0)]
            for q, want in CALIBRATION:
                print("calibration:", q, "->", run(q, "meaning"), "| want", want)
            out = {"invoices": len(INVOICES), "queries": len(QUERIES), "modes": {}, "misses": []}
            for mode in ("keyword", "meaning", "both"):
                first = found = total = 0
                for q, want in QUERIES:
                    got = run(q, mode)
                    first += bool(got) and got[0] in want
                    found += len(set(got) & set(want))
                    total += len(want)
                    if mode == "both" and set(want) - set(got):
                        out["misses"].append({"query": q, "missing": sorted(set(want) - set(got)), "got": got})
                out["modes"][mode] = {"first_result_right": f"{first}/{len(QUERIES)}", "wanted_invoices_in_top_5": f"{found}/{total}"}
        print(json.dumps(out, indent=1))
        (ROOT / "eval" / "out" / "search.json").write_text(json.dumps(out, indent=1))
        engine().dispose()
    finally:
        server.cleanup()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
