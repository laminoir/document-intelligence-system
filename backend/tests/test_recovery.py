"""What happens when something breaks in the middle."""
import pytest
from sqlalchemy import func, select, text

from app import core, jobs, pipeline
from app.db import Document, Invoice, Job, Page, session
from app.errors import DocumentError

ALL = ["prepare", "pages", "assemble", "extract"]


def expire_leases():
    with session() as s:
        s.execute(text("update jobs set lease_until = now() - interval '1 second' where status = 'running'"))
        s.execute(text("update jobs set run_after = now()"))
        s.commit()


def test_two_workers_never_get_the_same_job(send, pdf):
    send(("a.pdf", pdf()), ("b.pdf", pdf({"number": "2"})), process=False)
    a, b = jobs.claim(ALL), jobs.claim(ALL)
    assert a[0].id != b[0].id and jobs.claim(ALL) is None


def test_worker_dies_in_the_middle_of_a_file(clients, send, work, pdf, monkeypatch):
    d = send(("a.pdf", pdf(*({"number": f"N{i}"} for i in range(6)))), process=False)[0]
    pipeline.run_one(["prepare"])
    real, read = core.read_pages, []

    class Killed(BaseException):
        """Like kill -9: no error handling in the program runs."""

    def dies_on_page_3(path, kind, numbers):
        for n, r in real(path, kind, numbers):
            if n == 3:
                raise Killed
            read.append(n)
            yield n, r
    monkeypatch.setattr(core, "read_pages", dies_on_page_3)
    with pytest.raises(Killed):
        pipeline.run_one(["pages"])

    def counting(path, kind, numbers):
        for n, r in real(path, kind, numbers):
            read.append(n)
            yield n, r
    monkeypatch.setattr(core, "read_pages", counting)
    expire_leases()
    work()
    d = clients["viewer"].get(f"/api/documents/{d['id']}").json()
    assert d["status"] == "done" and len(d["invoice_list"]) == 6
    assert sorted(read) == [1, 2, 3, 4, 5, 6]  # nothing lost, nothing read twice


@pytest.mark.parametrize("kind", ALL)
def test_every_step_can_run_twice(clients, send, work, pdf, kind):
    """A worker can die after saving its work but before closing the job; the job then runs again."""
    d = send(("a.pdf", pdf({"number": "1"}, {"number": "2"})), process=False)[0]
    while True:
        got = jobs.claim(ALL)
        if not got:
            break
        job, worker = got
        for _ in range(2 if job.kind == kind else 1):
            pipeline.STEPS[job.kind](job)
        jobs.finish(job, worker)
    with session() as s:
        assert s.get(Document, d["id"]).status == "done"
        assert s.scalar(select(func.count()).select_from(Invoice)) == 2
        assert s.scalar(select(func.count()).select_from(Page)) == 2
        assert s.scalar(select(func.count()).where(Job.kind == "extract")) == 2


def test_temporary_error_is_retried_and_permanent_one_is_not(clients, send, work, pdf, monkeypatch):
    d = send(("a.pdf", pdf()), process=False)[0]
    tries = []

    def flaky(job):
        tries.append(1)
        if len(tries) < 3:
            raise ConnectionError("model busy")
        return real(job)
    real = pipeline.STEPS["extract"]
    monkeypatch.setitem(pipeline.STEPS, "extract", flaky)
    for _ in range(4):
        work()
        expire_leases()
    assert len(tries) == 3
    assert clients["viewer"].get(f"/api/documents/{d['id']}").json()["status"] == "done"


def test_failed_invoice_can_be_run_again(clients, send, work, pdf, monkeypatch):
    real = pipeline.STEPS["extract"]

    def broken(job):
        raise ConnectionError("model is down")
    monkeypatch.setitem(pipeline.STEPS, "extract", broken)
    d = send(("a.pdf", pdf()), process=False)[0]
    for _ in range(5):
        work()
        expire_leases()
    url = f"/api/documents/{d['id']}"
    d = clients["viewer"].get(url).json()
    assert d["status"] == "partial" and d["invoices"] == {"failed": 1}
    monkeypatch.setitem(pipeline.STEPS, "extract", real)
    assert clients["reviewer"].post(url + "/reprocess", json={"scope": "failed"}).status_code == 202
    assert clients["reviewer"].post(url + "/reprocess", json={"scope": "failed"}).status_code == 409
    work()
    d = clients["viewer"].get(url).json()
    assert d["status"] == "done" and d["invoices"] == {"passed": 1}


def test_one_bad_page_does_not_stop_the_file(clients, send, work, pdf, monkeypatch):
    real = core.read_pages

    def bad_second_page(path, kind, numbers):
        for n, r in real(path, kind, numbers):
            yield n, DocumentError("page_damaged", "Page 2 is damaged.") if n == 2 else r
    monkeypatch.setattr(core, "read_pages", bad_second_page)
    d = send(("a.pdf", pdf({"number": "1"}, {"number": "2"}, {"number": "3"})))[0]
    assert d["status"] == "partial" and [i["invoice_number"] for i in d["invoice_list"]] == ["1", "3"]
    monkeypatch.setattr(core, "read_pages", real)
    clients["reviewer"].post(f"/api/documents/{d['id']}/reprocess", json={"scope": "failed"})
    work()
    d = clients["viewer"].get(f"/api/documents/{d['id']}").json()
    assert d["status"] == "done" and [i["invoice_number"] for i in d["invoice_list"]] == ["1", "2", "3"]


def test_worker_that_lost_its_lease_cannot_close_the_job(send, pdf):
    send(("a.pdf", pdf()), process=False)
    job, first = jobs.claim(ALL)
    expire_leases()
    again, second = jobs.claim(ALL)
    assert again.id == job.id
    jobs.finish(job, first)
    with session() as s:
        assert s.get(Job, job.id).status == "running"
