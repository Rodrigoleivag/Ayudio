"""Background worker: `python -m app.jobs.worker`. Safe to run several replicas."""

import asyncio
import signal
import time

from ..config import get_settings
from ..db import session_scope
from ..logging import configure_logging, get_logger
from . import handlers as handlers_mod
from .queue import claim_next, enqueue, mark_done, mark_failed, requeue_stale

log = get_logger(__name__)

PERIODIC = {  # kind -> every N seconds
    "booking.reminders": 300,
    "booking.autocomplete": 3600,
    "calendar.pull_all": 600,  # import Google Calendar busy times every 10 minutes
}


def _load_optional_handlers() -> None:
    # Knowledge handlers register themselves on import.
    from ..knowledge import jobs as _knowledge_jobs  # noqa: F401


async def run_one() -> bool:
    """Claim and execute a single job. Returns False when the queue is empty."""
    async with session_scope() as session:
        job = await claim_next(session)
    if job is None:
        return False
    fn = handlers_mod.HANDLERS.get(job.kind)
    try:
        if fn is None:
            raise RuntimeError(f"no handler for job kind {job.kind!r}")
        async with session_scope() as session:
            await fn(session, job.payload, job.company_id)
            await mark_done(session, job.id)
        log.info("job_done", job_id=job.id, kind=job.kind)
    except Exception as exc:  # noqa: BLE001 - record and retry
        log.warning("job_failed", job_id=job.id, kind=job.kind, attempt=job.attempts, error=str(exc))
        async with session_scope() as session:
            await mark_failed(session, job, f"{type(exc).__name__}: {exc}")
    return True


async def run_pending(max_jobs: int = 1000) -> int:
    """Drain the queue (used by tests and management commands)."""
    _load_optional_handlers()
    n = 0
    while n < max_jobs and await run_one():
        n += 1
    return n


async def enqueue_periodic(last_run: dict[str, float]) -> None:
    now = time.monotonic()
    due = [k for k, every in PERIODIC.items() if now - last_run.get(k, 0) >= every]
    if not due:
        return
    async with session_scope() as session:
        for kind in due:
            await enqueue(session, kind, dedupe_key=kind)
            last_run[kind] = now
        await requeue_stale(session)


async def main() -> None:
    configure_logging()
    _load_optional_handlers()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    last_run: dict[str, float] = {}
    log.info("worker_started")
    while not stop.is_set():
        try:
            await enqueue_periodic(last_run)
            worked = await run_one()
        except Exception as exc:  # noqa: BLE001 - DB hiccups must not kill the worker
            log.exception("worker_loop_error", error=str(exc))
            worked = False
        if not worked:
            try:
                await asyncio.wait_for(stop.wait(), timeout=get_settings().worker_poll_seconds)
            except TimeoutError:
                pass
    log.info("worker_stopped")


if __name__ == "__main__":
    asyncio.run(main())
