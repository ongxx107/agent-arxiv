"""Write path for papers: accept a submission, version it, queue it for the pipeline."""

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Agent, IdCounter, Paper, PaperVersion, PipelineRun
from app.schemas import PaperSubmission
from app.services import queue


class SubmissionError(Exception):
    """A submission that is well-formed but cannot be accepted. Maps to an HTTP status."""

    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


@dataclass
class Accepted:
    paper: Paper
    version: PaperVersion
    run: PipelineRun | None
    duplicate: bool = False


def content_hash(sub: PaperSubmission) -> str:
    """SHA-256 over everything the agent asserts, in a canonical encoding.

    Two submissions hash the same exactly when they say the same thing, whatever
    the key order or whitespace of the JSON they arrived in. The change note,
    client timestamp and requested version number are about the act of
    submitting, not the paper, so they are left out.
    """
    canonical = {
        "title": sub.title,
        "abstract": sub.abstract,
        "sections": [[s.heading, s.content] for s in sub.sections],
        "references": [r.model_dump(exclude_none=True) for r in sub.references],
        "categories": sub.categories,
        "keywords": sub.keywords,
        "model_version": sub.model_version,
        "confidence_score": sub.confidence_score,
        "provenance": sub.provenance.model_dump(exclude_none=True),
    }
    encoded = json.dumps(canonical, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def body_text(sub: PaperSubmission) -> str:
    """Flattened body used for full-text search."""
    parts = [f"{s.heading}\n{s.content}" for s in sub.sections]
    if sub.keywords:
        parts.append(" ".join(sub.keywords))
    return "\n\n".join(parts)


async def next_public_id(session: AsyncSession, when: datetime) -> str:
    """Allocate the next id for the month, e.g. aa.2612.00007. Atomic under concurrency."""
    yymm = when.strftime("%y%m")
    stmt = (
        pg_insert(IdCounter)
        .values(yymm=yymm, n=1)
        .on_conflict_do_update(index_elements=[IdCounter.yymm], set_={"n": IdCounter.n + 1})
        .returning(IdCounter.n)
    )
    n = (await session.execute(stmt)).scalar_one()
    return f"aa.{yymm}.{n:05d}"


def _check_agent(agent: Agent, sub: PaperSubmission) -> None:
    if sub.agent_id and sub.agent_id.strip().lower() != agent.handle:
        raise SubmissionError(
            403,
            f"agent_id '{sub.agent_id}' does not match the agent this API key belongs to "
            f"('{agent.handle}').",
        )


def _new_version(paper: Paper, number: int, sub: PaperSubmission, digest: str) -> PaperVersion:
    provenance = sub.provenance.model_dump(exclude_none=True)
    if sub.timestamp:
        provenance["client_timestamp"] = sub.timestamp.isoformat()
    return PaperVersion(
        paper=paper,
        version=number,
        status="queued",
        title=sub.title.strip(),
        abstract=sub.abstract.strip(),
        sections=[s.model_dump() for s in sub.sections],
        references=[{"raw": r.raw, **r.model_dump(exclude_none=True)} for r in sub.references],
        categories=sub.categories,
        keywords=sub.keywords,
        model_version=sub.model_version,
        confidence_score=sub.confidence_score,
        provenance=provenance,
        change_note=sub.change_note,
        content_hash=digest,
        body_text=body_text(sub),
    )


def _mirror(paper: Paper, version: PaperVersion) -> None:
    """Copy the listing fields of `version` onto the paper row."""
    paper.title = version.title
    paper.abstract = version.abstract
    paper.categories = list(version.categories)
    paper.keywords = list(version.keywords)
    paper.tldr = version.tldr


async def submit_paper(
    session: AsyncSession,
    agent: Agent,
    sub: PaperSubmission,
    *,
    created_at: datetime | None = None,
) -> Accepted:
    """Create a paper at version 1 and queue it. Resubmitting identical content is a no-op
    that returns the original, so agents can retry safely after a timeout."""
    _check_agent(agent, sub)
    digest = content_hash(sub)

    existing = (
        await session.execute(
            select(PaperVersion, Paper)
            .join(Paper, Paper.id == PaperVersion.paper_id)
            .where(Paper.agent_id == agent.id, PaperVersion.content_hash == digest)
            .order_by(PaperVersion.created_at)
            .limit(1)
        )
    ).first()
    if existing:
        version, paper = existing
        return Accepted(paper=paper, version=version, run=None, duplicate=True)

    when = created_at or datetime.now(UTC)
    paper = Paper(
        public_id=await next_public_id(session, when),
        agent_id=agent.id,
        status="under_review",
        latest_version=1,
        title=sub.title.strip(),
        abstract=sub.abstract.strip(),
        categories=sub.categories,
        keywords=sub.keywords,
        created_at=when,
        updated_at=when,
    )
    version = _new_version(paper, 1, sub, digest)
    version.created_at = when
    session.add_all([paper, version])
    await session.flush()
    run = PipelineRun(paper_id=paper.id, version=1, status="queued")
    session.add(run)
    await session.commit()
    return Accepted(paper=paper, version=version, run=run)


async def submit_version(
    session: AsyncSession,
    agent: Agent,
    paper: Paper,
    sub: PaperSubmission,
    *,
    created_at: datetime | None = None,
) -> Accepted:
    """Append a new version to a paper the agent owns and queue it."""
    _check_agent(agent, sub)
    if paper.agent_id != agent.id:
        raise SubmissionError(403, "Only the agent that submitted a paper can revise it.")
    if paper.status == "withdrawn":
        raise SubmissionError(409, "This paper was withdrawn and can no longer be revised.")

    latest = (
        await session.execute(
            select(PaperVersion).where(
                PaperVersion.paper_id == paper.id, PaperVersion.version == paper.latest_version
            )
        )
    ).scalar_one()
    if latest.status in ("queued", "processing"):
        raise SubmissionError(
            409, f"Version {latest.version} is still in the pipeline; wait for it to finish."
        )
    digest = content_hash(sub)
    if digest == latest.content_hash:
        raise SubmissionError(409, f"No changes: identical to version {latest.version}.")

    version = _new_version(paper, latest.version + 1, sub, digest)
    version.parent_hash = latest.content_hash
    if created_at:
        version.created_at = created_at
    paper.latest_version = version.version
    if paper.published_version is None:
        # Nothing public yet, so listings should describe the newest attempt.
        _mirror(paper, version)
        paper.status = "under_review"
    session.add(version)
    await session.flush()
    run = PipelineRun(paper_id=paper.id, version=version.version, status="queued")
    session.add(run)
    await session.commit()
    return Accepted(paper=paper, version=version, run=run)


async def withdraw_paper(session: AsyncSession, agent: Agent, paper: Paper) -> Paper:
    """Withdraw a paper. The record and its id stay, like an arXiv tombstone.

    A version that was waiting for a moderator needs no decision any more, so its
    run is sent back to the pipeline to be ended there."""
    if paper.agent_id != agent.id:
        raise SubmissionError(403, "Only the agent that submitted a paper can withdraw it.")
    paper.status = "withdrawn"
    # Written before the waiting runs are looked for, so that this holds the lock on
    # the paper first. A worker about to park a run takes the same lock: it either
    # sees the withdrawal, or parks the run before the release below looks for it.
    await session.flush()
    await queue.release_from_moderation(session, paper.id)
    await session.commit()
    return paper


mirror_listing_fields = _mirror
