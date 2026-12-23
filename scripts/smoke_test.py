"""Check a running system from outside: sign in, upload two files, wait, read the results, compare them.

    python scripts/smoke_test.py            (uses only the standard library, and ADMIN_* from .env)
"""
import http.cookiejar
import json
import sys
import time
import urllib.request
import uuid
from pathlib import Path

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
env = dict(l.split("=", 1) for l in (Path(__file__).resolve().parents[1] / ".env").read_text().splitlines() if "=" in l and l[0] != "#")
browser = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
HEAD = "Invoice No,Invoice Date,Supplier,Customer,Currency,Subtotal,Tax,Total\n"


def call(path, body=None, kind="application/json"):
    data = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
    r = urllib.request.Request(BASE + path, data, {"Content-Type": kind, "X-Requested-With": "docintel"})
    with browser.open(r, timeout=30) as f:
        return json.load(f)


def wait(what, ready, seconds=180):
    end = time.time() + seconds
    while time.time() < end:
        try:
            if (x := ready()):
                return x
        except OSError:
            pass
        time.sleep(1)
    sys.exit(f"Gave up waiting for {what}.")


wait("the API", lambda: call("/api/health"))
call("/api/login", {"email": env["ADMIN_EMAIL"].strip(), "password": env["ADMIN_PASSWORD"].strip()})
files = {"a.csv": HEAD + "S-1,2026-03-12,North Ltd,Acme,EUR,60.00,12.00,72.00\nS-2,2026-03-12,North Ltd,Acme,EUR,60.00,12.00,99.00\n",
         "b.csv": HEAD + "S-1,2026-03-12,North Ltd,Acme,EUR,60.00,12.00,72.00\nS-2,2026-03-12,North Ltd,Acme,EUR,60.00,12.00,72.00\n"}
edge = uuid.uuid4().hex
parts = "".join(f'--{edge}\r\nContent-Disposition: form-data; name="files"; filename="{n}"\r\n\r\n{t}\r\n' for n, t in files.items())
sent = call("/api/documents", (parts + f"--{edge}--\r\n").encode(), f"multipart/form-data; boundary={edge}")["files"]
assert all(f["accepted"] for f in sent), sent
ids = [f["document_id"] for f in sent]
docs = [wait("processing", lambda: (d := call(f"/api/documents/{i}"))["status"] in ("done", "partial", "failed") and d) for i in ids]
assert [d["status"] for d in docs] == ["done", "done"], docs
r = call("/api/compare", {"a": ids[:1], "b": ids[1:]})
assert r["summary"]["matched"] == r["summary"]["different"] == 1, r["summary"]
print("The system is up: signed in, processed two files and found the one planted difference.")
