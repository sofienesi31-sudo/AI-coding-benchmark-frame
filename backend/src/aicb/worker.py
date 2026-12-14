"""Benchmark worker: polls the database queue and executes runs.

The worker is a separate process from the API. It is the only component that talks to
the sandbox executor. Several workers may run at once; claiming is atomic.
"""

from __future__ import annotations

import logging
import os
import signal
import socket
import threading

from aicb.config import get_settings
from aicb.db.bootstrap import create_schema
from aicb.db.session import new_session
from aicb.runs import claim_next_run, execute_run

log = logging.getLogger("aicb.worker")


def run_forever(once: bool = False, stop: threading.Event | None = None) -> None:
    settings = get_settings()
    create_schema()
    stop = stop or threading.Event()
    worker_id = f"{socket.gethostname()}:{os.getpid()}"
    if threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: stop.set())
    log.info("worker %s started (executor=%s)", worker_id, settings.execution_mode)
    while not stop.is_set():
        with new_session() as session:
            run = claim_next_run(session, worker_id)
            if run is not None:
                run_id = run.id
                log.info("executing run %s", run_id)

                def report(message: str, rid: object = run_id) -> None:
                    log.info("run %s: %s", rid, message)

                execute_run(session, run, progress=report)
                log.info("run %s finished with status %s", run.id, run.status)
                continue
        if once:
            return
        stop.wait(settings.worker_poll_interval_s)


def start_embedded_worker() -> threading.Event:
    """Development convenience: a worker thread inside the API process.

    Candidate code still runs in the sandbox container, never in this process; the
    thread only orchestrates. Disabled by default (AICB_EMBEDDED_WORKER).
    """
    stop = threading.Event()
    thread = threading.Thread(target=run_forever, kwargs={"stop": stop}, name="aicb-worker", daemon=True)
    thread.start()
    return stop


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run_forever()
