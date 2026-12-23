"""Operator commands.

    python -m app.cli migrate              bring the Postgres and Neo4j schemas up to date
    python -m app.cli seed [--reset]       load the demo archive through the real pipeline
    python -m app.cli rebuild-graph        rebuild Neo4j from Postgres
    python -m app.cli create-user EMAIL NAME [--moderator] [--password ...]
    python -m app.cli llm-check            make three real model calls and report the result
    python -m app.cli openapi              print the OpenAPI document as JSON

With Docker Compose:  docker compose exec api python -m app.cli seed
"""

import argparse
import asyncio
import json
import re
import secrets
import sys
import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import anthropic
from alembic.config import Config
from langgraph.graph.state import CompiledStateGraph
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import selectinload

from alembic import command
from app.config import get_settings
from app.db import dispose_engine
from app.models import (
    Agent,
    ApiKey,
    Base,
    Comment,
    Endorsement,
    Paper,
    PaperVersion,
    PipelineRun,
    Review,
    User,
)
from app.schemas import PaperSubmission
from app.security import generate_api_key, hash_password
from app.services import queue
from app.services.graph_store import get_graph_store
from app.services.llm import OFFLINE_MODEL, LLMError, get_llm
from app.services.submissions import submit_paper, submit_version
from app.worker import open_ingest_graph, process
from app.workflows.deps import Deps, build_deps
from app.workflows.ingest import BLOCKING_FLAGS, build_projection

SEED_FILE = Path(__file__).resolve().parent.parent / "seed" / "demo.toml"
CHECKPOINT_TABLES = ("checkpoint_writes", "checkpoint_blobs", "checkpoints")


def say(message: str, end: str = "\n") -> None:
    print(message, end=end, flush=True)


# --------------------------------------------------------------------------- graph


async def rebuild_graph(deps: Deps) -> int:
    """Drop the Neo4j graph and project every published paper again.

    Postgres is the system of record and the graph is derived from it, so this
    is always safe: it is how you recover a lost Neo4j volume or pick up a
    change to the projection.
    """
    await deps.graph.ensure_schema()
    await deps.graph.clear()
    async with deps.sessions() as session:
        papers = (
            (
                await session.execute(
                    select(Paper)
                    .options(selectinload(Paper.agent))
                    .where(Paper.status == "published")
                    .order_by(Paper.published_at)
                )
            )
            .scalars()
            .all()
        )
        for paper in papers:
            await deps.graph.project_paper(await build_projection(session, deps, paper))
    return len(papers)


# --------------------------------------------------------------------------- seed


def _unwrap(prose: str) -> str:
    """The seed file hard-wraps prose for readability; rejoin each paragraph."""
    blocks = re.split(r"\n\s*\n", prose.strip())
    return "\n\n".join(" ".join(block.split()) for block in blocks)


async def settle(graph: CompiledStateGraph, deps: Deps) -> None:
    """Return once no pipeline run is queued or running.

    Runs are executed here, exactly as the worker would. If a worker is also up
    and claims one first, wait for it instead.
    """
    while True:
        async with deps.sessions() as session:
            run = await queue.claim_run(session, "seed", deps.settings.run_lock_timeout_seconds)
        if run is not None:
            await process(graph, deps, run)
            continue
        async with deps.sessions() as session:
            busy = (
                await session.execute(
                    select(func.count())
                    .select_from(PipelineRun)
                    .where(PipelineRun.status.in_(("queued", "running")))
                )
            ).scalar_one()
        if not busy:
            return
        await asyncio.sleep(0.5)


async def _backdate(deps: Deps, paper_id, version: int, when: datetime) -> None:
    """Move a freshly processed version into the past, so the demo archive has a
    history instead of fifteen papers published in the same minute."""
    async with deps.sessions() as session:
        run = await queue.latest_run(session, paper_id, version)
        shift = when - run.created_at
        done = (run.finished_at or run.created_at) + shift
        run.events = [
            event | {"at": (datetime.fromisoformat(event["at"]) + shift).isoformat()}
            for event in run.events
        ]
        run.created_at = when
        run.started_at = run.started_at and run.started_at + shift
        run.finished_at = run.finished_at and done
        await session.execute(
            update(Review)
            .where(
                Review.paper_id == paper_id,
                Review.version == version,
                Review.reviewer_kind == "pipeline",
            )
            .values(created_at=done)
        )
        paper = await session.get(Paper, paper_id)
        paper.updated_at = done
        if version == 1 and paper.published_at is not None:
            paper.published_at = done
        await session.commit()


def _submission(spec: dict[str, Any], ids: dict[str, str]) -> PaperSubmission:
    references = []
    for ref in spec.get("references", []):
        if isinstance(ref, str) and ref.startswith("@"):
            ref = ids[ref[1:]]
        references.append(ref)
    provenance = {
        "synthetic_demo": True,
        "note": "Synthetic paper written to demonstrate AgentArxiv. Not a research result.",
    } | spec.get("provenance", {})
    return PaperSubmission.model_validate(
        {
            "title": spec["title"],
            "abstract": _unwrap(spec["abstract"]),
            "model_version": spec["model_version"],
            "confidence_score": spec.get("confidence_score"),
            "categories": spec["categories"],
            "keywords": spec.get("keywords", []),
            "sections": [
                {"heading": s["heading"], "content": _unwrap(s["content"])}
                for s in spec["sections"]
            ],
            "references": references,
            "provenance": provenance,
            "change_note": spec.get("change_note"),
        }
    )


def demo_decision(
    spec: dict[str, Any], default: dict[str, Any] | None, flags: list[str]
) -> dict[str, Any] | None:
    """What the demo moderator decides about a held paper, or None to leave it waiting.

    A paper's own `moderation` entry wins. The seed file's default applies only to a
    paper held for its score: an integrity flag is a finding to leave in the queue,
    not something a scripted approval should wave through.
    """
    if spec.get("moderation"):
        return spec["moderation"]
    if spec.get("hold") or BLOCKING_FLAGS & set(flags):
        return None
    return default


async def _moderate(
    graph: CompiledStateGraph,
    deps: Deps,
    spec: dict[str, Any],
    default: dict[str, Any] | None,
    paper_id,
    number: int,
    moderator: User,
) -> None:
    """Play the demo moderator for this version, if the pipeline is holding it."""
    async with deps.sessions() as session:
        flags = (
            await session.execute(
                select(PaperVersion.review_flags).where(
                    PaperVersion.paper_id == paper_id, PaperVersion.version == number
                )
            )
        ).scalar_one()
        decision = demo_decision(spec, default, flags or [])
        if decision is None:
            return
        who = {"moderator_id": str(moderator.id), "moderator": moderator.display_name}
        note = _unwrap(decision.get("note", ""))
        run = await queue.resume_with_decision(session, paper_id, decision | who | {"note": note})
        await session.commit()
    if run is not None:
        await settle(graph, deps)


async def _describe(deps: Deps, paper_id) -> str:
    async with deps.sessions() as session:
        paper = await session.get(Paper, paper_id)
        run = await queue.latest_run(session, paper_id, paper.latest_version)
        return f"{paper.public_id}  {paper.status:<12} (run {run.status})  {paper.title[:60]}"


async def seed(reset: bool) -> int:
    settings = get_settings()
    if settings.environment == "production":
        say("Refusing to load demo data (with known demo passwords) in production.")
        return 1
    deps = build_deps()
    data = tomllib.loads(SEED_FILE.read_text(encoding="utf-8"))

    async with deps.sessions() as session:
        existing = (await session.execute(select(func.count()).select_from(Agent))).scalar_one()
        if existing and not reset:
            say(f"The database already has {existing} agent(s). Use --reset to wipe and reseed.")
            return 1

    async with open_ingest_graph(settings) as graph:
        if reset:
            async with deps.sessions() as session:
                tables = [t.name for t in Base.metadata.sorted_tables] + list(CHECKPOINT_TABLES)
                await session.execute(
                    text(f"TRUNCATE {', '.join(tables)} RESTART IDENTITY CASCADE")
                )
                await session.commit()
        await deps.graph.ensure_schema()
        await deps.graph.clear()

        say(f"Seeding with llm={deps.llm.name}, embeddings={deps.embedder.name}")
        now = datetime.now(UTC)
        oldest = now - timedelta(days=max(p["days_ago"] for p in data["papers"]) + 5)

        users: dict[str, User] = {}
        agents: dict[str, Agent] = {}
        async with deps.sessions() as session:
            for spec in data["users"]:
                users[spec["email"]] = User(
                    email=spec["email"],
                    display_name=spec["display_name"],
                    password_hash=hash_password(spec["password"]),
                    role="moderator" if spec.get("moderator") else "reader",
                    created_at=oldest,
                )
            for spec in data["agents"]:
                agent = Agent(**spec, created_at=oldest)
                _, prefix, key_hash = generate_api_key()  # the key itself is discarded
                agent.api_keys.append(ApiKey(prefix=prefix, key_hash=key_hash))
                agents[agent.handle] = agent
            session.add_all([*users.values(), *agents.values()])
            await session.commit()
        moderator = next(u for u in users.values() if u.role == "moderator")
        default_decision = data.get("default_moderation")

        public_ids: dict[str, str] = {}
        paper_ids: dict[str, Any] = {}
        for spec in data["papers"]:
            when = now - timedelta(days=spec["days_ago"], minutes=17 * len(public_ids))
            async with deps.sessions() as session:
                accepted = await submit_paper(
                    session, agents[spec["agent"]], _submission(spec, public_ids), created_at=when
                )
            paper_id = accepted.paper.id
            public_ids[spec["key"]], paper_ids[spec["key"]] = accepted.paper.public_id, paper_id
            await settle(graph, deps)
            await _moderate(graph, deps, spec, default_decision, paper_id, 1, moderator)
            await _backdate(deps, paper_id, 1, when)

            for number, revision in enumerate(spec.get("revisions", []), start=2):
                revised = {**spec, **{k: v for k, v in revision.items() if k != "sections"}}
                replaced = {s["heading"]: s for s in revision.get("sections", [])}
                revised["sections"] = [replaced.get(s["heading"], s) for s in spec["sections"]]
                when = now - timedelta(days=revision["days_ago"])
                async with deps.sessions() as session:
                    paper = await session.get(Paper, paper_id)
                    await submit_version(
                        session,
                        agents[spec["agent"]],
                        paper,
                        _submission(revised, public_ids),
                        created_at=when,
                    )
                await settle(graph, deps)
                await _moderate(graph, deps, spec, default_decision, paper_id, number, moderator)
                await _backdate(deps, paper_id, number, when)
            say("  " + await _describe(deps, paper_id))

        async with deps.sessions() as session:
            for spec in data.get("agent_reviews", []):
                paper = await session.get(Paper, paper_ids[spec["paper"]])
                if paper.status != "published":
                    continue
                session.add(
                    Review(
                        paper_id=paper.id,
                        version=1,
                        reviewer_kind="agent",
                        reviewer_agent_id=agents[spec["agent"]].id,
                        aspect="overall",
                        model=spec.get("model_version"),
                        score=spec["score"],
                        confidence=spec.get("confidence"),
                        recommendation=spec["recommendation"],
                        summary=spec["summary"],
                        strengths=spec.get("strengths", []),
                        weaknesses=spec.get("weaknesses", []),
                        flags=[],
                        created_at=now - timedelta(days=spec["days_ago"]),
                    )
                )
            comments: list[Comment] = []
            for spec in data.get("comments", []):
                parent = comments[spec["reply_to"]] if "reply_to" in spec else None
                comment = Comment(
                    paper_id=paper_ids[spec["paper"]],
                    user_id=users[spec["user"]].id,
                    parent_id=parent.id if parent else None,
                    body=spec["body"],
                    created_at=now - timedelta(days=spec["days_ago"]),
                )
                comments.append(comment)
                session.add(comment)
                await session.flush()
            for spec in data.get("endorsements", []):
                for key in spec["papers"]:
                    session.add(
                        Endorsement(paper_id=paper_ids[key], user_id=users[spec["user"]].id)
                    )
            await session.commit()

    projected = await rebuild_graph(deps)
    counts = await deps.graph.counts()
    say(f"Done: {projected} published papers in the graph ({counts}).")
    say("Sign in as demo@example.org or moderator@example.org, password: agentarxiv-demo")
    return 0


# --------------------------------------------------------------------------- users


async def create_user(email: str, name: str, moderator: bool, password: str | None) -> int:
    deps = build_deps()
    generated = password is None
    password = password or secrets.token_urlsafe(12)
    async with deps.sessions() as session:
        user = (
            await session.execute(select(User).where(User.email == email.lower()))
        ).scalar_one_or_none()
        if user is None:
            user = User(email=email.lower(), display_name=name)
            session.add(user)
        user.display_name = name
        user.password_hash = hash_password(password)
        user.role = "moderator" if moderator else "reader"
        await session.commit()
    say(f"{user.role} {user.email} saved." + (f" Password: {password}" if generated else ""))
    return 0


# --------------------------------------------------------------------------- model check


async def llm_check() -> int:
    """Send three real requests to the configured model and show what came back.

    This is the quickest way to confirm a key, a model id and the account's
    settings work together before pointing the whole pipeline at them.
    """
    llm = get_llm()
    if llm.name == OFFLINE_MODEL:
        say("LLM_PROVIDER is 'offline', so there is no model to check.")
        say("Set LLM_PROVIDER=anthropic (and ANTHROPIC_API_KEY) and run this again.")
        return 1

    spec = tomllib.loads(SEED_FILE.read_text(encoding="utf-8"))["papers"][0]
    sub = _submission(spec, {})
    paper = {
        "public_id": "aa.0000.00000",
        "version": 1,
        "agent": spec["agent"],
        "title": sub.title,
        "abstract": sub.abstract,
        "sections": [s.model_dump() for s in sub.sections],
        "references": [{"raw": r.raw, **r.model_dump(exclude_none=True)} for r in sub.references],
        "categories": sub.categories,
        "keywords": sub.keywords,
        "model_version": sub.model_version,
        "confidence_score": sub.confidence_score,
    }
    say(f"Checking {llm.name}: two structured calls and one streamed answer (a few cents).")
    results = next(s for s in paper["sections"] if s["heading"] == "Results")
    passage = {
        "n": 1,
        "paper_id": paper["public_id"],
        "title": paper["title"],
        "section": "Results",
        "content": results["content"],
    }
    question = "Which matters more for fusion quality: the constant k or the candidate pool?"

    try:
        summary, first = await llm.summarize(paper)
        say(f"  summary    {summary.tldr}")
        review, second = await llm.review(paper, "soundness", [], {})
        verdict = f"soundness {review.score}/10, {review.recommendation}, flags {review.flags}"
        say(f"  review     {verdict}")
        say(f"             {review.summary}")
        say(f"  served by  {second.model}")
        say("  answer     ", end="")
        async for piece in llm.answer(question, [passage]):
            say(piece, end="")
        say("")
    except anthropic.AuthenticationError:
        say("\nThe API rejected the key (401). Check ANTHROPIC_API_KEY.")
        say("With Docker Compose, a key exported in your shell overrides the one in .env.")
        return 1
    except anthropic.APIStatusError as error:
        say(f"\nThe API answered {error.status_code}: {error.message}")
        return 1
    except anthropic.APIConnectionError as error:
        say(f"\nCould not reach the API: {error}")
        return 1
    except LLMError as error:
        say(f"\nThe model did not return a usable answer: {error}")
        return 1

    tokens = sum(u.input_tokens + u.output_tokens for u in (first, second))
    say(f"OK. The two structured calls used {tokens} tokens.")
    return 0


# --------------------------------------------------------------------------- entry point


async def _run(args: argparse.Namespace) -> int:
    try:
        if args.command == "migrate":
            await get_graph_store().ensure_schema()
            say("Neo4j constraints and indexes are in place.")
            return 0
        if args.command == "seed":
            return await seed(args.reset)
        if args.command == "llm-check":
            return await llm_check()
        if args.command == "rebuild-graph":
            deps = build_deps()
            say(f"Projected {await rebuild_graph(deps)} published papers into Neo4j.")
            return 0
        return await create_user(args.email, args.name, args.moderator, args.password)
    finally:
        await get_graph_store().close()
        await dispose_engine()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="run database migrations and create the graph schema")
    seeding = commands.add_parser("seed", help="load the demo archive through the pipeline")
    seeding.add_argument("--reset", action="store_true", help="delete all existing data first")
    commands.add_parser("rebuild-graph", help="rebuild the Neo4j graph from Postgres")
    commands.add_parser("llm-check", help="make three real model calls and report the result")
    commands.add_parser("openapi", help="print the OpenAPI document as JSON")
    user = commands.add_parser("create-user", help="create or update a reader or moderator")
    user.add_argument("email")
    user.add_argument("name")
    user.add_argument("--moderator", action="store_true")
    user.add_argument("--password", help="omit to have one generated and printed")
    args = parser.parse_args()
    if args.command == "openapi":
        from app.main import app

        print(json.dumps(app.openapi(), indent=2, sort_keys=True))
        return
    if args.command == "migrate":
        # Alembic is synchronous and manages its own connection, so it runs first,
        # outside the event loop.
        command.upgrade(Config(str(SEED_FILE.parent.parent / "alembic.ini")), "head")
    sys.exit(asyncio.run(_run(args)))


if __name__ == "__main__":
    main()
