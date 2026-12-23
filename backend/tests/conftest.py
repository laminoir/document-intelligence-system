"""Tests run on a real PostgreSQL (the bundled one, in a temporary folder) and real files made here."""
import io
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]
TMP = Path(tempfile.mkdtemp(prefix="di"))
os.environ.update(DOCINTEL_DATA_DIR=str(TMP / "data"), DOCINTEL_SECRET_KEY="test-only-key-of-sufficient-length-0001", DOCINTEL_EXTRACTOR="rules",
                  DOCINTEL_PAGES_PER_JOB="3", DOCINTEL_LEASE_SECONDS="60")

from docs_for_tests import csv_register, invoice_pdf, invoice_xlsx, scan_of  # noqa: E402


def pytest_sessionfinish():
    shutil.rmtree(TMP, ignore_errors=True)


@pytest.fixture(scope="session")
def database():
    import pgserver
    server = pgserver.get_server(TMP / "pg")
    os.environ["DOCINTEL_DATABASE_URL"] = server.get_uri().replace("postgresql://", "postgresql+psycopg://", 1)
    from app.config import settings
    settings.cache_clear()
    from app.db import init_db
    (TMP / "data" / "files").mkdir(parents=True, exist_ok=True)
    init_db()
    yield
    from app.db import engine
    engine().dispose()
    server.cleanup()


@pytest.fixture
def clean(database):
    from sqlalchemy import text
    from app.db import session
    with session() as s:
        s.execute(text("truncate users, documents, events, ai_cache, jobs cascade"))
        s.commit()


@pytest.fixture
def clients(clean):
    """One signed-in browser per role."""
    from fastapi.testclient import TestClient
    from app import auth
    from app.api import app
    from app.db import User, session
    auth._attempts.clear()
    with session() as s:
        for role in auth.ROLES:
            s.add(User(email=f"{role}@example.com", password_hash=auth.hash_password("pw-" + role), role=role))
        s.commit()
    out = {}
    with TestClient(app):
        for role in auth.ROLES:
            c = TestClient(app, headers={"X-Requested-With": "docintel"})
            assert c.post("/api/login", json={"email": f"{role}@example.com", "password": "pw-" + role}).status_code == 200
            out[role] = c
        yield out


@pytest.fixture
def work():
    """Run background jobs in this process until none is left."""
    def run(limit=500):
        from app import pipeline
        n = 0
        while pipeline.run_one(["prepare", "pages", "assemble", "extract"]):
            n += 1
            assert n < limit
        return n
    return run


@pytest.fixture
def send(clients, work):
    """Upload files, process them, and return their documents."""
    def run(*files, process=True):
        r = clients["reviewer"].post("/api/documents", files=[("files", f) for f in files]).json()["files"]
        if process:
            work()
        return [clients["viewer"].get(f"/api/documents/{x['document_id']}").json() if x["accepted"] else x for x in r]
    return run


@pytest.fixture
def pdf():
    return invoice_pdf


@pytest.fixture
def scan():
    return scan_of


@pytest.fixture
def xlsx():
    return invoice_xlsx


@pytest.fixture
def register():
    return csv_register


@pytest.fixture
def tmp_file(tmp_path):
    def make(name, data):
        p = tmp_path / name
        p.write_bytes(data.getvalue() if isinstance(data, io.BytesIO) else data)
        return p
    return make
