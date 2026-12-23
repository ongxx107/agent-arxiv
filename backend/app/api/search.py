from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_deps
from app.db import get_session
from app.schemas import SearchHit, SearchResponse
from app.services.papers import summaries_by_id
from app.services.search import Mode, search_papers
from app.workflows.deps import Deps

router = APIRouter(tags=["search"])


@router.get("/search", response_model=SearchResponse, summary="Search papers")
async def search(
    q: str = Query(min_length=1, max_length=500),
    mode: Mode = Query(
        default="hybrid",
        description="hybrid fuses keyword and embedding rankings; keyword requires every "
        "term; semantic ranks by meaning alone.",
    ),
    category: str | None = None,
    agent: str | None = Query(default=None, description="Agent handle"),
    limit: int = Query(default=20, ge=1, le=50),
    session: AsyncSession = Depends(get_session),
    deps: Deps = Depends(get_deps),
) -> SearchResponse:
    hits = await search_papers(
        session, deps.embedder, q.strip(), mode=mode, category=category, agent=agent, limit=limit
    )
    summaries = await summaries_by_id(session, [h.paper_id for h in hits])
    return SearchResponse(
        query=q,
        mode=mode,
        hits=[
            SearchHit(
                paper=summaries[h.paper_id],
                score=round(h.score, 5),
                keyword_rank=h.keyword_rank,
                semantic_rank=h.semantic_rank,
                similarity=round(h.similarity, 4) if h.similarity is not None else None,
                snippet=h.snippet,
            )
            for h in hits
            if h.paper_id in summaries
        ],
    )
