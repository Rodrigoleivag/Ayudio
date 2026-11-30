"""Enqueue / claim / finish jobs. Jobs are written in the same transaction as the business change
(transactional outbox), so an email or calendar sync is never lost or sent for a rolled-back booking."""

import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Job, JobStatus
from ..services.timeutil import utcnow


async def enqueue(
    session: AsyncSession,
    kind: str,
    payload: dict[str, Any] | None = None,
    *,
    company_id: uuid.UUID | None = None,
    run_after: datetime | None = None,
    dedupe_key: str | None = None,
    max_attempts: int = 5,
) -> None:
    values = dict(
        kind=kind,
        payload=payload or {},
        company_id=company_id,
        status=JobStatus.QUEUED.value,
        attempts=0,
        max_attempts=max_attempts,
        run_after=run_after or utcnow(),
        dedupe_key=dedupe_key,
    )
    stmt = insert(Job).values(**values)
    if dedupe_key:
        stmt = stmt.on_conflict_do_nothing(index_elements=["dedupe_key"], index_where=text("status = 'queued'"))
    await session.execute(stmt)


async def claim_next(session: AsyncSession) -> Job | None:
    sub = (
        select(Job.id)
        .where(Job.status == JobStatus.QUEUED, Job.run_after <= utcnow())
        .order_by(Job.run_after, Job.id)
        .limit(1)
        .with_for_update(skip_locked=True)
        .scalar_subquery()
    )
    res = await session.execute(
        update(Job)
        .where(Job.id == sub)
        .values(status=JobStatus.RUNNING, attempts=Job.attempts + 1, updated_at=utcnow())
        .returning(Job)
    )
    return res.scalar_one_or_none()


async def mark_done(session: AsyncSession, job_id: int) -> None:
    await session.execute(update(Job).where(Job.id == job_id).values(status=JobStatus.DONE, last_error=None))


async def mark_failed(session: AsyncSession, job: Job, error: str) -> None:
    if job.attempts >= job.max_attempts:
        values = dict(status=JobStatus.FAILED, last_error=error[:4000])
    else:
        backoff = timedelta(seconds=min(3600, 15 * 2 ** (job.attempts - 1)))
        values = dict(status=JobStatus.QUEUED, last_error=error[:4000], run_after=utcnow() + backoff)
    await session.execute(update(Job).where(Job.id == job.id).values(**values))


async def requeue_stale(session: AsyncSession, older_than: timedelta = timedelta(minutes=15)) -> int:
    """Recover jobs left RUNNING by a crashed worker."""
    res = await session.execute(
        update(Job)
        .where(Job.status == JobStatus.RUNNING, Job.updated_at < utcnow() - older_than)
        .values(status=JobStatus.QUEUED, last_error="requeued after worker timeout")
    )
    return res.rowcount or 0
