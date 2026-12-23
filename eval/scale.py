"""Speed and crash recovery on real worker processes.

    python -m eval.scale                       1,000-page digital PDF, one worker killed on the way
    python -m eval.scale --scanned --pages 40  scanned pages through OCR

Uses its own temporary database. The label-based extractor stands in for the AI, because this measures
the pipeline; AI time per invoice is measured by eval.run.
"""
import argparse
import io
import json
import os
import random
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "backend" / "tests")]


def build(pages, scanned):
    from docs_for_tests import invoice_pdf, scan_of
    rng = random.Random(1)
    inv = []
    for i in range(pages):
        a = rng.randint(100, 90000)
        inv.append({"number": f"S-{i + 1:05}", "items": [("Paper", "1", f"{a / 100:.2f}", f"{a / 100:.2f}")],
                    "subtotal": f"{a / 100:.2f}", "tax": "0.00", "total": f"{a / 100:.2f}"})
    if not scanned:
        return invoice_pdf(*inv)
    from PIL import Image
    ims = [Image.open(io.BytesIO(scan_of(invoice_pdf(i), turn=1.0))) for i in inv]
    b = io.BytesIO()
    ims[0].save(b, "PDF", save_all=True, append_images=ims[1:], resolution=170)
    return b.getvalue()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", type=int, default=1000)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--scanned", action="store_true")
    ap.add_argument("--no-kill", action="store_true")
    a = ap.parse_args()
    import pgserver
    tmp = Path(tempfile.mkdtemp(prefix="ds"))
    server = pgserver.get_server(tmp / "pg")
    os.environ.update(DOCINTEL_DATABASE_URL=server.get_uri().replace("postgresql://", "postgresql+psycopg://", 1), DOCINTEL_DATA_DIR=str(tmp / "data"),
                      DOCINTEL_EXTRACTOR="rules", DOCINTEL_LEASE_SECONDS="6", DOCINTEL_SECRET_KEY="x" * 40, PYTHONPATH=str(ROOT / "backend"), OMP_THREAD_LIMIT="1")
    procs = []
    try:
        from sqlalchemy import func, select
        from app import jobs
        from app.db import Document, Invoice, Job, Page, init_db, session
        init_db()
        data = build(a.pages, a.scanned)
        (tmp / "data" / "files").mkdir(parents=True)
        (tmp / "data" / "files" / "f").write_bytes(data)
        start = lambda: procs.append(subprocess.Popen([sys.executable, "-m", "app.worker"], env=os.environ, cwd=ROOT, stderr=subprocess.DEVNULL))
        for _ in range(a.workers):
            start()
        time.sleep(4)  # let the workers load
        with session() as s:
            doc = Document(filename="big.pdf", stored_name="f", sha256="0" * 64, kind="pdf", size=len(data))
            s.add(doc)
            s.flush()
            jobs.add(s, doc.id, "prepare")
            s.commit()
            id, t0, read_at, killed = doc.id, time.perf_counter(), None, None
            count = lambda *w: s.scalar(select(func.count()).where(*w))
            while time.perf_counter() - t0 < 900:
                s.rollback()
                status = s.scalar(select(Document.status).where(Document.id == id))
                done = count(Page.document_id == id, Page.status == "done")
                if not killed and not a.no_kill and done > a.pages * 0.2 and status == "reading":
                    # Kill a worker while it holds a job; try again if it finished that job just before.
                    job = s.execute(select(Job.id, Job.worker).where(Job.status == "running", Job.kind == "pages")).first()
                    if job:
                        os.kill(int(job.worker.split("-")[0]), signal.SIGKILL)
                        time.sleep(0.1)
                        s.rollback()
                        if s.scalar(select(Job.status).where(Job.id == job.id)) == "running":
                            killed = done
                        start()  # what scripts/run.py does when a worker stops
                if read_at is None and done == a.pages:
                    read_at = time.perf_counter() - t0
                if status in ("done", "partial", "failed"):
                    break
                time.sleep(0.05)
            total = time.perf_counter() - t0
            s.rollback()
            numbers = list(s.scalars(select(Invoice.invoice_number).where(Invoice.document_id == id)))
            r = {"pages": a.pages, "scanned": a.scanned, "workers": a.workers, "file_mb": round(len(data) / 1e6, 1), "status": status,
                 "worker_killed_after_pages": killed, "job_was_running_when_killed": killed is not None, "jobs_taken_over": count(Job.attempts > 1), "pages_done": count(Page.status == "done"),
                 "invoices": len(numbers), "distinct_correct_numbers": len(set(numbers) & {f"S-{i + 1:05}" for i in range(a.pages)}),
                 "seconds_to_read": round(read_at, 1) if read_at else None, "pages_per_minute_reading": round(a.pages / read_at * 60) if read_at else None,
                 "seconds_total": round(total, 1)}
        print(json.dumps(r, indent=1))
        name = f"scale-{'scanned' if a.scanned else 'digital'}-{a.workers}w.json"
        (ROOT / "eval" / "out" / name).write_text(json.dumps(r, indent=1))
    finally:
        for p in procs:
            p.kill()
        from app.db import engine
        engine().dispose()
        server.cleanup()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
