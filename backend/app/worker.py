"""Pipeline worker: claims queued runs and drives the ingestion graph for each.

    python -m app.worker

Run as many of these as you like; they coordinate through row locks in Postgres.
"""

import asyncio
import contextlib
import logging
import os
import signal
import socket
import uuid
from collections.abc import AsyncIterator

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.config import Settings, get_settings
from app.db import dispose_engine
from app.models import PipelineRun
from app.services import queue
from app.workflows.deps import Deps, build_deps
from app.workflows.ingest import build_ingest_graph

log = logging.getLogger("agentarxiv.worker")
HEARTBEAT_SECONDS = 30


@contextlib.asynccontextmanager
async def open_ingest_graph(
    settings: Settings, pool_size: int = 4
) -> AsyncIterator[CompiledStateGraph]:
    """The ingestion graph compiled on a Postgres checkpointer.

    The checkpointer gets its own small psycopg pool: it needs autocommit
    connections, which the SQLAlchemy pool the rest of the app uses does not give.
    """
    async with AsyncConnectionPool(
        settings.psycopg_conninfo,
        max_size=pool_size,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        open=False,
    ) as pool:
        saver = AsyncPostgresSaver(pool)
        await saver.setup()
        yield build_ingest_graph().compile(checkpointer=saver)


async def _heartbeat(deps: Deps, run_id: uuid.UUID) -> None:
    while True:
        await asyncio.sleep(HEARTBEAT_SECONDS)
        await queue.heartbeat(deps.sessions, run_id)


async def execute_run(graph: CompiledStateGraph, deps: Deps, run: PipelineRun) -> str:
    """Drive one run as far as it will go. Returns the status it ended in."""
    config = {"configurable": {"thread_id": str(run.id)}}
    snapshot = await graph.aget_state(config)

    if run.resume:
        # A moderator decided: hand the decision to the waiting `interrupt`.
        graph_input: dict | Command | None = Command(resume=run.resume)
    elif snapshot.next:
        # A checkpoint exists with work still pending: an earlier attempt died
        # part-way, or the run was parked for a moderator and its paper has since
        # been withdrawn. Passing no input continues from that checkpoint.
        graph_input = None
        log.info("run %s: resuming at %s", run.id, ", ".join(snapshot.next))
    else:
        graph_input = {"run_id": str(run.id), "paper_id": str(run.paper_id), "version": run.version}

    beat = asyncio.create_task(_heartbeat(deps, run.id))
    try:
        async for _ in graph.astream(graph_input, config, context=deps, stream_mode="updates"):
            pass
    finally:
        beat.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await beat

    # Pending work after the stream ends means the graph stopped at an interrupt.
    snapshot = await graph.aget_state(config)
    return "awaiting_moderation" if snapshot.next else "completed"


async def process(graph: CompiledStateGraph, deps: Deps, run: PipelineRun) -> None:
    settings = deps.settings
    try:
        status = await execute_run(graph, deps, run)
    except Exception as exc:
        log.exception("run %s failed (attempt %s)", run.id, run.attempts)
        error = f"{type(exc).__name__}: {exc}"
        if run.attempts >= settings.run_max_attempts:
            await queue.finish_run(deps.sessions, run.id, "failed", error=error)
            return
        # Back off, then put the run back in the queue. The next attempt resumes
        # from the last checkpoint, so only the step that failed is repeated.
        await asyncio.sleep(min(60.0, settings.run_retry_backoff_seconds * 2 ** (run.attempts - 1)))
        await queue.finish_run(deps.sessions, run.id, "queued", error=error)
        return
    if status == "awaiting_moderation":
        # Comes back as "queued" if the paper was withdrawn while the run got here.
        status = await queue.park_for_moderation(deps.sessions, run.id, run.paper_id)
    else:
        await queue.finish_run(deps.sessions, run.id, status)
    log.info("run %s: %s", run.id, status)


async def run_worker(stop: asyncio.Event) -> None:
    settings = get_settings()
    deps = build_deps()
    worker_id = f"{socket.gethostname()}:{os.getpid()}"

    async with open_ingest_graph(settings, settings.worker_concurrency + 2) as graph:
        log.info(
            "worker %s ready (llm=%s, embeddings=%s, concurrency=%s)",
            worker_id,
            deps.llm.name,
            deps.embedder.name,
            settings.worker_concurrency,
        )

        active: set[asyncio.Task] = set()
        while not stop.is_set():
            if len(active) >= settings.worker_concurrency:
                await asyncio.wait(active, return_when=asyncio.FIRST_COMPLETED)
                continue
            async with deps.sessions() as session:
                run = await queue.claim_run(session, worker_id, settings.run_lock_timeout_seconds)
            if run is None:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=settings.worker_poll_seconds)
                continue
            log.info("run %s: claimed (paper %s v%s)", run.id, run.paper_id, run.version)
            task = asyncio.create_task(process(graph, deps, run))
            active.add(task)
            task.add_done_callback(active.discard)

        if active:
            log.info("stopping: waiting for %s run(s) in flight", len(active))
            await asyncio.wait(active, timeout=25)

    await deps.graph.close()
    await dispose_engine()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    async def runner() -> None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            with contextlib.suppress(NotImplementedError):
                loop.add_signal_handler(sig, stop.set)
        await run_worker(stop)

    asyncio.run(runner())


if __name__ == "__main__":
    main()
