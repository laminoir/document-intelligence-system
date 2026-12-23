"""Start everything on one machine:  python scripts/run.py

Uses DOCINTEL_DATABASE_URL if it is set; otherwise starts the PostgreSQL that ships in the pgserver
package, with its data in data/pg. Creates .env with random secrets on first run.
"""
import argparse
import os
import secrets
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


def ensure_env():
    env = ROOT / ".env"
    if not env.exists():
        env.write_text(f"DOCINTEL_SECRET_KEY={secrets.token_hex(32)}\n"
                       f"ADMIN_EMAIL=admin@example.com\nADMIN_PASSWORD={secrets.token_urlsafe(12)}\n"
                       "# local (default) | anthropic | rules\nDOCINTEL_EXTRACTOR=local\n")
        env.chmod(0o600)
        print("Created .env with a random admin password.")
    for line in env.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


def database():
    if os.environ.get("DOCINTEL_DATABASE_URL"):
        return None
    import pgserver
    (ROOT / "data").mkdir(exist_ok=True)
    server = pgserver.get_server(ROOT / "data" / "pg")
    os.environ["DOCINTEL_DATABASE_URL"] = server.get_uri().replace("postgresql://", "postgresql+psycopg://", 1)
    return server


def create_admin():
    from sqlalchemy import select
    from app.auth import hash_password
    from app.db import User, init_db, session
    init_db()
    email = os.environ.get("ADMIN_EMAIL", "").lower()
    with session() as s:
        if email and not s.scalar(select(User).where(User.email == email)):
            s.add(User(email=email, password_hash=hash_password(os.environ["ADMIN_PASSWORD"]), role="admin"))
            s.commit()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--readers", type=int, default=max(1, min(4, (os.cpu_count() or 2) // 2)), help="page-reading processes")
    ap.add_argument("--extractors", type=int, help="AI processes (default 1 for the local model, 4 for an API)")
    a = ap.parse_args()
    ensure_env()
    server = database()
    create_admin()
    env = {**os.environ, "PYTHONPATH": str(ROOT / "backend"), "OMP_THREAD_LIMIT": "2"}
    n_ai = a.extractors or (1 if os.environ.get("DOCINTEL_EXTRACTOR", "local") == "local" else 4)
    worker = [sys.executable, "-m", "app.worker"]
    commands = [worker + ["prepare,pages,assemble"]] * a.readers + [worker + ["extract"]] * n_ai
    commands.append([sys.executable, "-m", "uvicorn", "app.api:app", "--host", "127.0.0.1", "--port", str(a.port), "--log-level", "warning"])
    procs = [(c, subprocess.Popen(c, env=env, cwd=ROOT)) for c in commands]
    print(f"\n  Open http://localhost:{a.port}   (sign-in details are in .env)\n", flush=True)
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    try:
        while True:
            for i, (c, p) in enumerate(procs):
                if p.poll() is not None:
                    print(f"{' '.join(c[2:])} stopped with code {p.returncode}; starting it again", flush=True)
                    procs[i] = (c, subprocess.Popen(c, env=env, cwd=ROOT))
            time.sleep(1)
    except KeyboardInterrupt:
        for _, p in procs:
            p.terminate()
        for _, p in procs:
            try:
                p.wait(20)
            except subprocess.TimeoutExpired:
                p.kill()
        if server:
            server.cleanup()


if __name__ == "__main__":
    main()
