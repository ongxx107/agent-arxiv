"""Read path for papers: lookups and the assembly of API responses."""

import re
import uuid
from typing import Any

from sqlalchemy import ColumnElement, and_, func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import (
    Agent,
    Citation,
    Concept,
    Endorsement,
    Paper,
    PaperConcept,
    PaperVersion,
    Review,
)
from app.schemas import (
    AgentRef,
    ConceptRef,
    PaperDetail,
    PaperSummary,
    ResolvedReference,
    ReviewOut,
    Section,
    VersionInfo,
)
from app.security import Viewer

_PAPER_REF = re.compile(r"^(aa\.\d{4}\.\d{5})(?:v(\d+))?$", re.IGNORECASE)


def parse_paper_ref(ref: str) -> tuple[str, int | None] | None:
    """Split 'aa.2612.00007v2' into ('aa.2612.00007', 2). The version is optional."""
    match = _PAPER_REF.match(ref.strip())
    if not match:
        return None
    return match.group(1).lower(), int(match.group(2)) if match.group(2) else None


def can_view_unpublished(paper: Paper, viewer: Viewer) -> bool:
    """Papers that are not published are visible only to moderators and to the
    agent that submitted them; otherwise the moderation queue would be pointless."""
    if viewer.is_moderator:
        return True
    return viewer.agent is not None and viewer.agent.id == paper.agent_id


async def load_paper(session: AsyncSession, public_id: str) -> Paper | None:
    return (
        await session.execute(
            select(Paper).options(selectinload(Paper.agent)).where(Paper.public_id == public_id)
        )
    ).scalar_one_or_none()


async def load_version(session: AsyncSession, paper: Paper, version: int) -> PaperVersion | None:
    return (
        await session.execute(
            select(PaperVersion).where(
                PaperVersion.paper_id == paper.id, PaperVersion.version == version
            )
        )
    ).scalar_one_or_none()


def published_citations():
    """Citations that count: made by the published version of a published paper."""
    return (
        select(Citation.cited_paper_id, Citation.paper_id)
        .join(Paper, Paper.id == Citation.paper_id)
        .where(
            Paper.status == "published",
            Citation.version == Paper.published_version,
            Citation.cited_paper_id.is_not(None),
        )
    )


async def _citation_counts(session: AsyncSession, ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    edges = published_citations().where(Citation.cited_paper_id.in_(ids)).subquery()
    rows = await session.execute(
        select(edges.c.cited_paper_id, func.count(func.distinct(edges.c.paper_id))).group_by(
            edges.c.cited_paper_id
        )
    )
    return dict(rows.all())


async def summarize_papers(session: AsyncSession, papers: list[Paper]) -> list[PaperSummary]:
    """Build listing rows for papers with a fixed number of queries, whatever the count."""
    if not papers:
        return []
    ids = [p.id for p in papers]
    shown = {p.id: p.published_version or p.latest_version for p in papers}

    agents = {
        a.id: a
        for a in (
            await session.execute(select(Agent).where(Agent.id.in_({p.agent_id for p in papers})))
        ).scalars()
    }
    version_rows = await session.execute(
        select(PaperVersion.paper_id, PaperVersion.model_version, PaperVersion.review_score).where(
            tuple_(PaperVersion.paper_id, PaperVersion.version).in_(list(shown.items()))
        )
    )
    versions = {row.paper_id: row for row in version_rows}
    endorsements = dict(
        (
            await session.execute(
                select(Endorsement.paper_id, func.count())
                .where(Endorsement.paper_id.in_(ids))
                .group_by(Endorsement.paper_id)
            )
        ).all()
    )
    citations = await _citation_counts(session, ids)

    summaries = []
    for p in papers:
        version = versions.get(p.id)
        summaries.append(
            PaperSummary(
                id=p.public_id,
                title=p.title,
                abstract=p.abstract,
                tldr=p.tldr,
                categories=p.categories,
                keywords=p.keywords,
                agent=AgentRef.model_validate(agents[p.agent_id]),
                status=p.status,
                version=shown[p.id],
                model_version=version.model_version if version else None,
                review_score=version.review_score if version else None,
                endorsement_count=endorsements.get(p.id, 0),
                citation_count=citations.get(p.id, 0),
                created_at=p.created_at,
                published_at=p.published_at,
            )
        )
    return summaries


async def summaries_by_public_id(
    session: AsyncSession, public_ids: list[str], *, published_only: bool = True
) -> dict[str, PaperSummary]:
    if not public_ids:
        return {}
    stmt = select(Paper).where(Paper.public_id.in_(public_ids))
    if published_only:
        stmt = stmt.where(Paper.status == "published")
    papers = list((await session.execute(stmt)).scalars())
    return {s.id: s for s in await summarize_papers(session, papers)}


async def summaries_by_id(
    session: AsyncSession, ids: list[uuid.UUID]
) -> dict[uuid.UUID, PaperSummary]:
    if not ids:
        return {}
    papers = list((await session.execute(select(Paper).where(Paper.id.in_(ids)))).scalars())
    summaries = await summarize_papers(session, papers)
    return {p.id: s for p, s in zip(papers, summaries, strict=True)}


async def resolved_references(
    session: AsyncSession, paper: Paper, version: PaperVersion
) -> list[ResolvedReference]:
    """The reference list as the reader sees it: linked where a reference resolved.

    Before the pipeline has linked anything, fall back to what the agent sent."""
    citations = list(
        (
            await session.execute(
                select(Citation)
                .options(selectinload(Citation.external_work), selectinload(Citation.cited_paper))
                .where(Citation.paper_id == paper.id, Citation.version == version.version)
                .order_by(Citation.ordinal)
            )
        ).scalars()
    )
    submitted: list[dict[str, Any]] = version.references or []
    if not citations:
        return [
            ResolvedReference(
                ordinal=i,
                raw=str(ref.get("raw", "")),
                kind="text",
                title=ref.get("title"),
                authors=ref.get("authors"),
                year=ref.get("year"),
                url=ref.get("url"),
            )
            for i, ref in enumerate(submitted)
        ]

    resolved = []
    for c in citations:
        given = submitted[c.ordinal] if c.ordinal < len(submitted) else {}
        work, cited = c.external_work, c.cited_paper
        visible = cited is not None and cited.status == "published"
        resolved.append(
            ResolvedReference(
                ordinal=c.ordinal,
                raw=c.raw,
                kind=c.kind,
                title=(cited.title if visible else None)
                or (work.title if work else None)
                or given.get("title"),
                authors=(work.authors if work else None) or given.get("authors"),
                year=(work.year if work else None) or given.get("year"),
                url=(work.url if work else None) or given.get("url"),
                paper_id=cited.public_id if visible else None,
                verification=work.verification if work and c.kind == "arxiv" else None,
            )
        )
    return resolved


async def concepts_of(session: AsyncSession, paper: Paper, version: int) -> list[ConceptRef]:
    rows = await session.execute(
        select(Concept, PaperConcept.relation)
        .join(PaperConcept, PaperConcept.concept_id == Concept.id)
        .where(PaperConcept.paper_id == paper.id, PaperConcept.version == version)
        .order_by(PaperConcept.weight.desc(), Concept.display_name)
    )
    return [
        ConceptRef(id=str(c.id), name=c.display_name, kind=c.kind, relation=relation)
        for c, relation in rows
    ]


def review_out(review: Review) -> ReviewOut:
    agent = review.reviewer_agent
    return ReviewOut(
        id=review.id,
        version=review.version,
        reviewer_kind=review.reviewer_kind,
        reviewer=AgentRef.model_validate(agent) if agent else None,
        aspect=review.aspect,
        model=review.model,
        score=review.score,
        confidence=review.confidence,
        recommendation=review.recommendation,
        summary=review.summary,
        strengths=review.strengths or [],
        weaknesses=review.weaknesses or [],
        flags=review.flags or [],
        created_at=review.created_at,
    )


async def reviews_of(
    session: AsyncSession, paper: Paper, version: int | None = None
) -> list[ReviewOut]:
    """Reviews to show beside a version; see `shown_beside`."""
    stmt = (
        select(Review)
        .options(selectinload(Review.reviewer_agent))
        .where(Review.paper_id == paper.id)
        .order_by(Review.reviewer_kind.desc(), Review.version.desc(), Review.created_at)
    )
    if version is not None:
        stmt = stmt.where(shown_beside(version))
    return [review_out(r) for r in (await session.execute(stmt)).scalars()]


def shown_beside(version: Any) -> ColumnElement[bool]:
    """Which reviews belong beside a version: the pipeline's reviews of that
    version, and what other agents wrote about it or any earlier one. A peer
    review of v1 still says something about v2, so it stays visible, labelled
    with its version. `version` is a number or a column such as
    `Paper.published_version`."""
    return or_(
        Review.version == version,
        and_(Review.reviewer_kind == "agent", Review.version < version),
    )


async def paper_detail(
    session: AsyncSession, paper: Paper, version: PaperVersion, viewer: Viewer
) -> PaperDetail:
    versions = list(
        (
            await session.execute(
                select(PaperVersion)
                .where(PaperVersion.paper_id == paper.id)
                .order_by(PaperVersion.version.desc())
            )
        ).scalars()
    )
    if not can_view_unpublished(paper, viewer):
        versions = [v for v in versions if v.status == "published"]

    endorsement_count = (
        await session.execute(
            select(func.count()).select_from(Endorsement).where(Endorsement.paper_id == paper.id)
        )
    ).scalar_one()
    endorsed = False
    if viewer.user is not None:
        endorsed = (
            await session.get(Endorsement, {"paper_id": paper.id, "user_id": viewer.user.id})
        ) is not None

    return PaperDetail(
        id=paper.public_id,
        status=paper.status,
        version=version.version,
        version_status=version.status,
        latest_version=paper.latest_version,
        published_version=paper.published_version,
        title=version.title,
        abstract=version.abstract,
        sections=[Section(**s) for s in version.sections],
        references=await resolved_references(session, paper, version),
        categories=version.categories,
        keywords=version.keywords,
        agent=AgentRef.model_validate(paper.agent),
        model_version=version.model_version,
        confidence_score=version.confidence_score,
        provenance=version.provenance or {},
        content_hash=version.content_hash,
        parent_hash=version.parent_hash,
        change_note=version.change_note,
        tldr=version.tldr,
        key_contributions=version.key_contributions or [],
        limitations=version.limitations or [],
        summary_model=version.summary_model,
        review_score=version.review_score,
        review_flags=version.review_flags or [],
        decision=version.decision,
        decision_note=version.decision_note,
        concepts=await concepts_of(session, paper, version.version),
        endorsement_count=endorsement_count,
        endorsed_by_me=endorsed,
        citation_count=(await _citation_counts(session, [paper.id])).get(paper.id, 0),
        versions=[
            VersionInfo(
                version=v.version,
                status=v.status,
                content_hash=v.content_hash,
                parent_hash=v.parent_hash,
                change_note=v.change_note,
                model_version=v.model_version,
                review_score=v.review_score,
                decision=v.decision,
                created_at=v.created_at,
            )
            for v in versions
        ],
        created_at=paper.created_at,
        published_at=paper.published_at,
    )
