"""Background worker:  python -m app.worker prepare,pages,assemble   (or: extract)"""
import logging
import signal
import sys
import time

from . import pipeline
from .db import init_db


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    kinds = (sys.argv[1] if len(sys.argv) > 1 else "prepare,pages,assemble,extract").split(",")
    running = True

    def stop(*_):
        nonlocal running
        running = False  # finish the current job first

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    init_db()
    logging.info("worker ready: %s", ", ".join(kinds))
    idle = 0.1
    while running:
        try:
            busy = pipeline.run_one(kinds)
        except Exception:  # database restart, for example
            logging.exception("worker error")
            busy = False
        idle = 0.1 if busy else min(1.0, idle * 1.5)
        if not busy:
            time.sleep(idle)


if __name__ == "__main__":
    main()
