"""A job queue in PostgreSQL.

Workers claim jobs with FOR UPDATE SKIP LOCKED, so no two workers take the same one. A claim is a lease:
if a worker dies, the lease runs out and another worker takes the job. Creating a job and saving the work
that led to it happen in one transaction, which a separate queue such as Redis could not promise.
"""
import os
import threading
import uuid
from datetime import timedelta

from sqlalchemy import text

from .config import settings
from .db import Job, now, session

CLAIM = text("""
update jobs set status='running', attempts=attempts+1, worker=:w, lease_until=now() + make_interval(secs => :lease)
where id = (select id from jobs
            where kind = any(:kinds) and ((status='queued' and run_after <= now())
                                          or (status='running' and lease_until < now()))
            order by id for update skip locked limit 1)
returning id, document_id, kind, payload, attempts""")


def add(s, document_id, kind, **payload):
    s.add(Job(document_id=document_id, kind=kind, payload=payload))


def claim(kinds: list[str]):
    worker = f"{os.getpid()}-{uuid.uuid4().hex}"
    with session() as s:
        row = s.execute(CLAIM, dict(w=worker, lease=settings().lease_seconds, kinds=kinds)).first()
        s.commit()
        return (row, worker) if row else None


def finish(job, worker, status="done", error=None, retry_in: float | None = None):
    """Has no effect if this worker lost its lease meanwhile."""
    with session() as s:
        s.execute(text("""update jobs set status=:st, error=:e, lease_until=null, run_after=:ra
                          where id=:id and worker=:w"""),
                  dict(st="queued" if retry_in is not None else status, e=error, id=job.id, w=worker,
                       ra=now() + timedelta(seconds=retry_in or 0)))
        s.commit()


class Heartbeat:
    """Keep the lease alive while a slow job runs."""

    def __init__(self, job, worker):
        self.args, self.stop = dict(id=job.id, w=worker, lease=settings().lease_seconds), threading.Event()

    def _run(self):
        while not self.stop.wait(settings().lease_seconds / 3):
            with session() as s:
                s.execute(text("update jobs set lease_until=now() + make_interval(secs => :lease) "
                               "where id=:id and worker=:w and status='running'"), self.args)
                s.commit()

    def __enter__(self):
        threading.Thread(target=self._run, daemon=True).start()

    def __exit__(self, *_):
        self.stop.set()
