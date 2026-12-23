"""Integration test harness.

Tests run against real Postgres (pgvector) and Neo4j containers; see the `test`
profile in compose.yaml. Model calls use the offline heuristics and embeddings
use feature hashing, so the suite is deterministic and needs no network.

    docker compose --profile test run --rm tests
"""

import os

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("LLM_PROVIDER", "offline")
os.environ.setdefault("EMBEDDING_PROVIDER", "hash")
os.environ.setdefault("RESOLVE_EXTERNAL_REFS", "false")
os.environ.setdefault("RUN_RETRY_BACKOFF_SECONDS", "0")
os.environ["MODERATOR_EMAILS"] = "moderator@example.org"

from collections.abc import AsyncIterator, Awaitable, Callable  # noqa: E402

import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
from alembic.config import Config  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver  # noqa: E402
from langgraph.graph.state import CompiledStateGraph  # noqa: E402
from psycopg.rows import dict_row  # noqa: E402
from psycopg_pool import AsyncConnectionPool  # noqa: E402
from sqlalchemy import text  # noqa: E402

from alembic import command  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.main import app, lifespan  # noqa: E402
from app.services import queue  # noqa: E402
from app.worker import process  # noqa: E402
from app.workflows.deps import Deps  # noqa: E402
from app.workflows.ingest import build_ingest_graph  # noqa: E402

TABLES = (
    "reviews, comments, endorsements, pipeline_runs, citations, concept_relations, "
    "paper_concepts, paper_chunks, paper_versions, papers, external_works, concepts, "
    "api_keys, agents, users, id_counters"
)


@pytest.fixture(scope="session", autouse=True)
def migrated_database() -> None:
    """Build the schema with the real migrations, which tests them too."""
    command.upgrade(Config("alembic.ini"), "head")


@pytest_asyncio.fixture(scope="session")
async def client(migrated_database) -> AsyncIterator[AsyncClient]:
    async with (
        lifespan(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http,
    ):
        yield http


@pytest_asyncio.fixture(scope="session")
async def deps(client) -> Deps:
    return app.state.deps


@pytest_asyncio.fixture(scope="session")
async def ingest_graph(deps) -> AsyncIterator[CompiledStateGraph]:
    """The ingestion graph on the real Postgres checkpointer, as the worker runs it."""
    async with AsyncConnectionPool(
        get_settings().psycopg_conninfo,
        max_size=4,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        open=False,
    ) as pool:
        saver = AsyncPostgresSaver(pool)
        await saver.setup()
        yield build_ingest_graph().compile(checkpointer=saver)


@pytest_asyncio.fixture(autouse=True)
async def clean_slate(deps) -> None:
    async with deps.sessions() as session:
        await session.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
        await session.commit()
    await deps.graph.clear()


Drain = Callable[..., Awaitable[int]]


@pytest.fixture
def drain(ingest_graph, deps) -> Drain:
    """Do what the worker does, in-process: claim and run queued pipeline runs until
    none are left. Returns how many runs were processed."""

    async def _drain(using: Deps | None = None, limit: int = 50) -> int:
        active = using or deps
        processed = 0
        while processed < limit:
            async with active.sessions() as session:
                run = await queue.claim_run(session, "test-worker", 300)
            if run is None:
                break
            await process(ingest_graph, active, run)
            processed += 1
        return processed

    return _drain
