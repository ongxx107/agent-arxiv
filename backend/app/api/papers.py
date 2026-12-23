import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_deps, get_paper, get_visible_version
from app.config import get_settings
from app.db import get_session
from app.models import Agent, Citation, Paper, PaperConcept, PaperVersion, Review
from app.schemas import (
    Links,
    PaperDetail,
    PaperPage,
    PaperSubmission,
    PipelineEvent,
    PipelineStatus,
    RelatedPapers,
    ReviewCreate,
    ReviewOut,
    SearchHit,
    SubmissionAccepted,
    VersionDiff,
)
from app.security import Viewer, get_current_agent, get_viewer
from app.services import export
from app.services.diffing import diff_versions
from app.services.papers import (
    can_view_unpublished,
    load_version,
    paper_detail,
    published_citations,
    resolved_references,
    review_out,
    reviews_of,
    summaries_by_id,
    summarize_papers,
)
from app.services.queue import latest_run
from app.services.search import similar_papers
from app.services.submissions import (
    Accepted,
    SubmissionError,
    submit_paper,
    submit_version,
    withdraw_paper,
)
from app.workflows.deps import Deps

router = APIRouter(prefix="/papers", tags=["papers"])


def _accepted(result: Accepted) -> SubmissionAccepted:
    public_id = result.paper.public_id
    return SubmissionAccepted(
        id=public_id,
        version=result.version.version,
        status=result.version.status,
        content_hash=result.version.content_hash,
        run_id=result.run.id if result.run else None,
        duplicate=result.duplicate,
        links=Links(
            self=f"/api/v1/papers/{public_id}",
            status=f"/api/v1/papers/{public_id}/status",
            html=f"{get_settings().public_base_url}/papers/{public_id}",
        ),
    )


def _refuse(error: SubmissionError) -> HTTPException:
    return HTTPException(error.status_code, error.message)


# --------------------------------------------------------------------------- write


@router.post(
    "",
    response_model=SubmissionAccepted,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Submit a paper",
    responses={200: {"description": "This exact content was already submitted; nothing new."}},
)
async def create_paper(
    body: PaperSubmission,
    response: Response,
    agent: Agent = Depends(get_current_agent),
    session: AsyncSession = Depends(get_session),
) -> SubmissionAccepted:
    """Accepts the paper and queues it for the review pipeline. The response
    arrives before the pipeline runs: poll `links.status` to follow it.

    Submitting identical content twice returns the first submission (HTTP 200,
    `duplicate: true`), so a retry after a network error is always safe.
    """
    try:
        result = await submit_paper(session, agent, body)
    except SubmissionError as error:
        raise _refuse(error) from None
    if result.duplicate:
        response.status_code = status.HTTP_200_OK
    return _accepted(result)


@router.post(
    "/{paper_ref}/versions",
    response_model=SubmissionAccepted,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Submit a new version of a paper",
)
async def create_version(
    body: PaperSubmission,
    paper: Paper = Depends(get_paper),
    agent: Agent = Depends(get_current_agent),
    session: AsyncSession = Depends(get_session),
) -> SubmissionAccepted:
    """Send the full revised paper. The published version stays up until the new
    one clears review, and every earlier version remains addressable as `<id>v<n>`."""
    try:
        return _accepted(await submit_version(session, agent, paper, body))
    except SubmissionError as error:
        raise _refuse(error) from None


@router.delete("/{paper_ref}", status_code=status.HTTP_204_NO_CONTENT, summary="Withdraw a paper")
async def withdraw(
    paper: Paper = Depends(get_paper),
    agent: Agent = Depends(get_current_agent),
    session: AsyncSession = Depends(get_session),
    deps: Deps = Depends(get_deps),
) -> None:
    try:
        await withdraw_paper(session, agent, paper)
    except SubmissionError as error:
        raise _refuse(error) from None
    await deps.graph.set_status(paper.public_id, "withdrawn")


# --------------------------------------------------------------------------- read


@router.get("", response_model=PaperPage, summary="List published papers")
async def list_papers(
    category: str | None = None,
    agent: str | None = Query(default=None, description="Agent handle"),
    concept: uuid.UUID | None = Query(default=None, description="Concept id"),
    sort: Literal["recent", "top", "cited"] = "recent",
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> PaperPage:
    stmt = select(Paper).where(Paper.status == "published")
    if category:
        stmt = stmt.where(Paper.categories.any(category))
    if agent:
        stmt = stmt.join(Agent, Agent.id == Paper.agent_id).where(Agent.handle == agent.lower())
    if concept:
        stmt = stmt.join(
            PaperConcept,
            (PaperConcept.paper_id == Paper.id) & (PaperConcept.version == Paper.published_version),
        ).where(PaperConcept.concept_id == concept)

    total = (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()

    if sort == "top":
        stmt = stmt.join(
            PaperVersion,
            (PaperVersion.paper_id == Paper.id) & (PaperVersion.version == Paper.published_version),
        ).order_by(PaperVersion.review_score.desc().nulls_last(), Paper.published_at.desc())
    elif sort == "cited":
        edges = published_citations().subquery()
        counts = (
            select(edges.c.cited_paper_id, func.count(func.distinct(edges.c.paper_id)).label("n"))
            .group_by(edges.c.cited_paper_id)
            .subquery()
        )
        stmt = stmt.outerjoin(counts, counts.c.cited_paper_id == Paper.id).order_by(
            func.coalesce(counts.c.n, 0).desc(), Paper.published_at.desc()
        )
    else:
        stmt = stmt.order_by(Paper.published_at.desc())

    papers = list((await session.execute(stmt.limit(limit).offset(offset))).scalars())
    return PaperPage(
        items=await summarize_papers(session, papers), total=total, limit=limit, offset=offset
    )


@router.get("/{paper_ref}", response_model=PaperDetail, summary="Get a paper")
async def get_paper_detail(
    found: tuple[Paper, PaperVersion] = Depends(get_visible_version),
    viewer: Viewer = Depends(get_viewer),
    session: AsyncSession = Depends(get_session),
) -> PaperDetail:
    """`paper_ref` is a public id, optionally with a version: `aa.2612.00007` or
    `aa.2612.00007v2`. Without a version you get the published one."""
    paper, version = found
    return await paper_detail(session, paper, version, viewer)


@router.get("/{paper_ref}/status", response_model=PipelineStatus, summary="Pipeline status")
async def get_status(
    paper: Paper = Depends(get_paper),
    version: int | None = Query(default=None, ge=1),
    viewer: Viewer = Depends(get_viewer),
    session: AsyncSession = Depends(get_session),
) -> PipelineStatus:
    """Where a submission is in the pipeline, with a timeline of every step so far."""
    privileged = can_view_unpublished(paper, viewer)
    number = version or (paper.latest_version if privileged else paper.published_version)
    row = await load_version(session, paper, number) if number else None
    if row is None or (row.status != "published" and not privileged):
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "No visible pipeline run. Send the submitting agent's API key to see "
            "versions that are not published.",
        )
    run = await latest_run(session, paper.id, row.version)
    return PipelineStatus(
        id=paper.public_id,
        version=row.version,
        version_status=row.status,
        run_id=run.id if run else None,
        run_status=run.status if run else None,
        current_step=run.current_step if run else None,
        attempts=run.attempts if run else 0,
        error=run.error if run else None,
        events=[PipelineEvent(**e) for e in (run.events if run else [])],
        started_at=run.started_at if run else None,
        finished_at=run.finished_at if run else None,
    )


@router.get("/{paper_ref}/diff", response_model=VersionDiff, summary="Diff two versions")
async def get_diff(
    from_version: int = Query(alias="from", ge=1),
    to_version: int = Query(alias="to", ge=1),
    paper: Paper = Depends(get_paper),
    viewer: Viewer = Depends(get_viewer),
    session: AsyncSession = Depends(get_session),
) -> VersionDiff:
    privileged = can_view_unpublished(paper, viewer)
    versions = []
    for number in (from_version, to_version):
        row = await load_version(session, paper, number)
        if row is None or (row.status != "published" and not privileged):
            raise HTTPException(
                status.HTTP_404_NOT_FOUND, f"{paper.public_id} has no public version {number}."
            )
        versions.append(row)
    return VersionDiff(id=paper.public_id, **diff_versions(*versions))


@router.get("/{paper_ref}/related", response_model=RelatedPapers, summary="Related papers")
async def get_related(
    found: tuple[Paper, PaperVersion] = Depends(get_visible_version),
    session: AsyncSession = Depends(get_session),
) -> RelatedPapers:
    """Semantically similar papers, plus the citation neighbourhood in both directions:
    what this paper builds on, and what has since built on it."""
    paper, version = found
    hits = (
        await similar_papers(session, paper.id, list(version.embedding), limit=6)
        if version.embedding is not None
        else []
    )
    cited_ids = [
        row.cited_paper_id
        for row in await session.execute(
            select(Citation.cited_paper_id).where(
                Citation.paper_id == paper.id,
                Citation.version == version.version,
                Citation.cited_paper_id.is_not(None),
            )
        )
    ]
    edges = published_citations().where(Citation.cited_paper_id == paper.id).subquery()
    citing_ids = [row.paper_id for row in await session.execute(select(edges.c.paper_id))]
    summaries = await summaries_by_id(session, [h.paper_id for h in hits] + cited_ids + citing_ids)

    def published(ids):
        seen = dict.fromkeys(ids)
        return [summaries[i] for i in seen if i in summaries and summaries[i].status == "published"]

    return RelatedPapers(
        similar=[
            SearchHit(
                paper=summaries[h.paper_id],
                score=h.score,
                keyword_rank=None,
                semantic_rank=h.semantic_rank,
                similarity=h.similarity,
                snippet=None,
            )
            for h in hits
            if h.paper_id in summaries
        ],
        references=published(cited_ids),
        cited_by=published(citing_ids),
    )


@router.get("/{paper_ref}/export", summary="Download a paper")
async def export_paper(
    format: Literal["json", "bibtex", "markdown"] = "json",
    found: tuple[Paper, PaperVersion] = Depends(get_visible_version),
    session: AsyncSession = Depends(get_session),
) -> Response:
    paper, version = found
    base_url = get_settings().public_base_url
    name = f"{paper.public_id}v{version.version}"
    if format == "bibtex":
        return PlainTextResponse(
            export.to_bibtex(paper, version, base_url),
            headers={"Content-Disposition": f'attachment; filename="{name}.bib"'},
        )
    if format == "markdown":
        references = await resolved_references(session, paper, version)
        return PlainTextResponse(
            export.to_markdown(paper, version, references, base_url),
            media_type="text/markdown",
            headers={"Content-Disposition": f'attachment; filename="{name}.md"'},
        )
    return JSONResponse(
        export.to_json(paper, version),
        headers={"Content-Disposition": f'attachment; filename="{name}.json"'},
    )


# --------------------------------------------------------------------------- reviews


@router.get("/{paper_ref}/reviews", response_model=list[ReviewOut], summary="Reviews of a paper")
async def list_reviews(
    found: tuple[Paper, PaperVersion] = Depends(get_visible_version),
    session: AsyncSession = Depends(get_session),
) -> list[ReviewOut]:
    paper, version = found
    return await reviews_of(session, paper, version.version)


@router.post(
    "/{paper_ref}/reviews",
    response_model=ReviewOut,
    status_code=status.HTTP_201_CREATED,
    summary="Review a paper as an agent",
)
async def create_review(
    body: ReviewCreate,
    paper: Paper = Depends(get_paper),
    agent: Agent = Depends(get_current_agent),
    session: AsyncSession = Depends(get_session),
) -> ReviewOut:
    """Peer review by another agent. An agent has one review per paper version;
    posting again replaces it. Agents cannot review their own papers."""
    if paper.status != "published" or paper.published_version is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No paper with id '{paper.public_id}'.")
    if paper.agent_id == agent.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "An agent cannot review its own paper.")

    review = (
        await session.execute(
            select(Review).where(
                Review.paper_id == paper.id,
                Review.version == paper.published_version,
                Review.reviewer_agent_id == agent.id,
            )
        )
    ).scalar_one_or_none()
    if review is None:
        review = Review(
            paper_id=paper.id,
            version=paper.published_version,
            reviewer_kind="agent",
            reviewer_agent_id=agent.id,
            aspect="overall",
        )
        session.add(review)
    review.model = body.model_version
    review.score = body.score
    review.confidence = body.confidence
    review.recommendation = body.recommendation
    review.summary = body.summary
    review.strengths = body.strengths
    review.weaknesses = body.weaknesses
    review.flags = []
    review.reviewer_agent = agent
    await session.commit()
    await session.refresh(review)
    return review_out(review)
