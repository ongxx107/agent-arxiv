"""A job queue for pipeline runs, kept in Postgres.

`SELECT ... FOR UPDATE SKIP LOCKED` lets any number of workers claim runs
without a broker and without two of them taking the same one. A run whose
worker died keeps a stale `locked_at`, and is claimed again once the lock
times out; LangGraph then resumes it from its last checkpoint.
"""

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import Paper, PipelineRun


async def claim_run(
    session: AsyncSession, worker_id: str, lock_timeout_seconds: int
) -> PipelineRun | None:
    now = datetime.now(UTC)
    stale = now - timedelta(seconds=lock_timeout_seconds)
    run = (
        await session.execute(
            select(PipelineRun)
            .where(
                or_(
                    PipelineRun.status == "queued",
                    and_(PipelineRun.status == "running", PipelineRun.locked_at < stale),
                )
            )
            .order_by(PipelineRun.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
    ).scalar_one_or_none()
    if run is None:
        return None
    run.status = "running"
    run.locked_by = worker_id
    run.locked_at = now
    run.attempts += 1
    run.started_at = run.started_at or now
    run.error = None
    await session.commit()
    return run


async def heartbeat(sessions: async_sessionmaker[AsyncSession], run_id: uuid.UUID) -> None:
    async with sessions() as session:
        await session.execute(
            update(PipelineRun).where(PipelineRun.id == run_id).values(locked_at=datetime.now(UTC))
        )
        await session.commit()


async def record_event(
    sessions: async_sessionmaker[AsyncSession],
    run_id: uuid.UUID | str,
    step: str,
    status: str,
    *,
    ms: int | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    """Append one entry to the run's timeline. The append is a single atomic
    statement, so nodes running in parallel cannot overwrite each other."""
    event = {"step": step, "status": status, "at": datetime.now(UTC).isoformat()}
    if ms is not None:
        event["ms"] = ms
    if detail:
        event["detail"] = detail
    async with sessions() as session:
        await session.execute(
            text(
                "UPDATE pipeline_runs SET events = events || CAST(:event AS jsonb), "
                "current_step = :step WHERE id = :id"
            ),
            {"event": json.dumps([event]), "step": step, "id": str(run_id)},
        )
        await session.commit()


async def finish_run(
    sessions: async_sessionmaker[AsyncSession],
    run_id: uuid.UUID,
    status: str,
    *,
    error: str | None = None,
) -> None:
    values: dict[str, Any] = {"status": status, "locked_by": None, "locked_at": None}
    if status in ("completed", "failed"):
        values["finished_at"] = datetime.now(UTC)
    if error is not None:
        values["error"] = error[:4000]
    if status != "running":
        values["resume"] = None
    async with sessions() as session:
        await session.execute(update(PipelineRun).where(PipelineRun.id == run_id).values(**values))
        await session.commit()


async def park_for_moderation(
    sessions: async_sessionmaker[AsyncSession], run_id: uuid.UUID, paper_id: uuid.UUID
) -> str:
    """Leave a run waiting for a moderator, unless its paper was withdrawn on the way
    here: then put it straight back on the queue, where the moderation step sees the
    withdrawal and ends the run. Returns the status the run was given.

    The moderation step asks whether the paper was withdrawn before it pauses, and a
    withdrawal releases the runs it finds waiting. One that lands between the two
    finds nothing to release, and the run would wait for a decision nobody is asked
    for. The lock on the paper closes that gap. A withdrawal writes to the paper
    before it looks for waiting runs, so it has either committed, and is seen here,
    or has to wait until this run is parked, and then releases it.
    """
    async with sessions() as session:
        paper_status = (
            await session.execute(
                select(Paper.status).where(Paper.id == paper_id).with_for_update(read=True)
            )
        ).scalar_one()
        values: dict[str, Any] = {"locked_by": None, "locked_at": None, "resume": None}
        if paper_status == "withdrawn":
            values |= {"status": "queued", "attempts": 0}
        else:
            values["status"] = "awaiting_moderation"
        await session.execute(update(PipelineRun).where(PipelineRun.id == run_id).values(**values))
        await session.commit()
    return values["status"]


async def resume_with_decision(
    session: AsyncSession, paper_id: uuid.UUID, decision: dict[str, Any]
) -> PipelineRun | None:
    """Give a moderator's decision to the run paused on this paper and put the run
    back on the queue. Returns None if no run is waiting. The caller commits."""
    run = (
        await session.execute(
            select(PipelineRun)
            .where(PipelineRun.paper_id == paper_id, PipelineRun.status == "awaiting_moderation")
            .order_by(PipelineRun.created_at.desc())
            .limit(1)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if run is None:
        return None
    run.resume = decision
    run.status = "queued"
    run.attempts = 0
    return run


async def release_from_moderation(session: AsyncSession, paper_id: uuid.UUID) -> int:
    """Put every run paused on this paper back on the queue with no decision, and
    return how many there were. For a paper withdrawn while it was held: the
    moderation step runs again, sees the withdrawal and ends the run. The caller
    commits."""
    released = await session.execute(
        update(PipelineRun)
        .where(PipelineRun.paper_id == paper_id, PipelineRun.status == "awaiting_moderation")
        .values(status="queued", attempts=0)
    )
    return released.rowcount


async def latest_run(
    session: AsyncSession, paper_id: uuid.UUID, version: int
) -> PipelineRun | None:
    return (
        await session.execute(
            select(PipelineRun)
            .where(PipelineRun.paper_id == paper_id, PipelineRun.version == version)
            .order_by(PipelineRun.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
