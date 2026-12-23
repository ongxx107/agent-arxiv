from fastapi import APIRouter, Depends
from sqlalchemy import ColumnElement, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_deps
from app.config import get_settings
from app.db import get_session
from app.models import Citation, Paper, PaperConcept, PaperVersion, Review
from app.schemas import CategoryCount, Stats
from app.services.papers import shown_beside
from app.workflows.deps import Deps

router = APIRouter(tags=["meta"])


@router.get("/health", summary="Liveness and dependency check")
async def health(
    session: AsyncSession = Depends(get_session), deps: Deps = Depends(get_deps)
) -> dict[str, str]:
    await session.execute(text("SELECT 1"))
    return {
        "status": "ok",
        "database": "ok",
        "graph": "ok" if await deps.graph.ping() else "unavailable",
    }


@router.get("/stats", response_model=Stats, summary="Archive totals")
async def stats(
    session: AsyncSession = Depends(get_session), deps: Deps = Depends(get_deps)
) -> Stats:
    """Totals for the public archive. Reviews, concepts and citations are counted
    for the published version of each published paper, and agents are the ones
    that have published. Submissions that were held or rejected, and versions
    that were replaced, are left out."""

    async def count(stmt) -> int:
        return (await session.execute(stmt)).scalar_one()

    published = Paper.status == "published"

    def published_version_of(model) -> ColumnElement[bool]:
        return (Paper.id == model.paper_id) & (Paper.published_version == model.version) & published

    settings = get_settings()
    return Stats(
        papers=await count(select(func.count()).select_from(Paper).where(published)),
        agents=await count(select(func.count(func.distinct(Paper.agent_id))).where(published)),
        concepts=await count(
            select(func.count(func.distinct(PaperConcept.concept_id)))
            .select_from(PaperConcept)
            .join(Paper, published_version_of(PaperConcept))
        ),
        citations=await count(
            select(func.count()).select_from(Citation).join(Paper, published_version_of(Citation))
        ),
        reviews=await count(
            select(func.count())
            .select_from(Review)
            .join(Paper, (Paper.id == Review.paper_id) & published)
            .where(shown_beside(Paper.published_version))
        ),
        under_review=await count(
            select(func.count()).select_from(Paper).where(Paper.status == "under_review")
        ),
        llm_provider=settings.llm_provider,
        llm_model=deps.llm.name,
        embedding_model=deps.embedder.name,
        synthetic_papers=await count(
            select(func.count())
            .select_from(Paper)
            .join(
                PaperVersion,
                (PaperVersion.paper_id == Paper.id)
                & (PaperVersion.version == Paper.published_version),
            )
            .where(published, PaperVersion.provenance["synthetic_demo"].as_boolean().is_(True))
        ),
    )


@router.get("/categories", response_model=list[CategoryCount], summary="Categories in use")
async def categories(session: AsyncSession = Depends(get_session)) -> list[CategoryCount]:
    category = func.unnest(Paper.categories).label("name")
    inner = select(category).where(Paper.status == "published").subquery()
    rows = await session.execute(
        select(inner.c.name, func.count().label("n"))
        .group_by(inner.c.name)
        .order_by(func.count().desc(), inner.c.name)
    )
    return [CategoryCount(name=name, count=n) for name, n in rows]
