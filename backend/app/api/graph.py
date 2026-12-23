"""Knowledge-graph endpoints: the explorer, and the concept pages."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_deps, get_paper
from app.db import get_session
from app.models import Concept, Paper, PaperConcept
from app.schemas import (
    ConceptCount,
    ConceptDetail,
    ConceptRef,
    ExploreRequest,
    GraphEdge,
    GraphNode,
    GraphResponse,
    Recommendation,
)
from app.services.papers import summaries_by_public_id, summarize_papers
from app.workflows.deps import Deps

router = APIRouter(tags=["graph"])

_REASONS = {
    "cited_by_seed": "cited by your selection",
    "cites_seed": "cites your selection",
    "similar": "semantically similar",
}


def _explain(reasons: list[dict]) -> list[str]:
    """Turn the graph's raw reasons into the short phrases shown next to a recommendation."""
    out: list[str] = []
    concepts = [r["via"] for r in reasons if r["reason"] == "concept" and r["via"]]
    references = [r["via"] for r in reasons if r["reason"] == "reference" and r["via"]]
    for reason in ("cites_seed", "cited_by_seed", "similar"):
        if any(r["reason"] == reason for r in reasons):
            out.append(_REASONS[reason])
    if concepts:
        shown = ", ".join(concepts[:3]) + ("…" if len(concepts) > 3 else "")
        out.append(f"shares concepts: {shown}")
    if references:
        out.append(f"cites {len(references)} of the same work{'s' if len(references) != 1 else ''}")
    return out


async def _explore(body: ExploreRequest, session: AsyncSession, deps: Deps) -> GraphResponse:
    seeds = list(dict.fromkeys(s.strip().lower() for s in body.seeds))
    include = set(body.include)
    graph = await deps.graph.neighbourhood(seeds, include=include, external="external" in include)
    recommended = await deps.graph.recommend(seeds, body.limit)

    # The graph knows ids and edges; Postgres knows what a paper is. Papers the
    # relational side does not consider published are dropped from the picture.
    wanted = set(graph.paper_ids()) | {r["public_id"] for r in recommended}
    summaries = await summaries_by_public_id(session, list(wanted))

    nodes: list[GraphNode] = []
    for node in graph.nodes.values():
        if node["type"] == "paper":
            public_id = node["id"].removeprefix("paper:")
            summary = summaries.get(public_id)
            if summary is None:
                continue
            nodes.append(
                GraphNode(
                    id=node["id"],
                    type="paper",
                    label=summary.title,
                    seed=public_id in seeds,
                    data=summary.model_dump(mode="json"),
                )
            )
        else:
            nodes.append(GraphNode(**node))
    kept = {n.id for n in nodes}
    edges = [
        GraphEdge(**e) for e in graph.edges.values() if e["source"] in kept and e["target"] in kept
    ]
    recommendations = [
        Recommendation(
            paper=summaries[r["public_id"]],
            score=round(r["score"], 3),
            reasons=_explain(r["reasons"]),
        )
        for r in recommended
        if r["public_id"] in summaries
    ]
    return GraphResponse(nodes=nodes, edges=edges, recommendations=recommendations)


@router.post("/graph/explore", response_model=GraphResponse, summary="Explore from seed papers")
async def explore(
    body: ExploreRequest,
    session: AsyncSession = Depends(get_session),
    deps: Deps = Depends(get_deps),
) -> GraphResponse:
    """Give it a few papers you care about. It returns the graph around them
    (citations in both directions, shared concepts, similar work) and the papers
    most strongly connected to the set as a whole, each with the reason it was picked."""
    return await _explore(body, session, deps)


@router.get(
    "/papers/{paper_ref}/graph", response_model=GraphResponse, summary="Graph around one paper"
)
async def paper_graph(
    paper: Paper = Depends(get_paper),
    session: AsyncSession = Depends(get_session),
    deps: Deps = Depends(get_deps),
) -> GraphResponse:
    return await _explore(
        ExploreRequest(seeds=[paper.public_id], include=["cites", "mentions", "similar"], limit=6),
        session,
        deps,
    )


@router.get("/concepts", response_model=list[ConceptCount], summary="Most used concepts")
async def list_concepts(
    q: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=40, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
) -> list[ConceptCount]:
    papers = func.count(func.distinct(Paper.id)).label("papers")
    stmt = (
        select(Concept, papers)
        .join(PaperConcept, PaperConcept.concept_id == Concept.id)
        .join(
            Paper,
            (Paper.id == PaperConcept.paper_id)
            & (Paper.published_version == PaperConcept.version)
            & (Paper.status == "published"),
        )
        .group_by(Concept.id)
        .order_by(papers.desc(), Concept.display_name)
        .limit(limit)
    )
    if q:
        stmt = stmt.where(Concept.name.contains(q.strip().lower(), autoescape=True))
    return [
        ConceptCount(id=str(c.id), name=c.display_name, kind=c.kind, paper_count=n)
        for c, n in await session.execute(stmt)
    ]


@router.get("/concepts/{concept_id}", response_model=ConceptDetail, summary="A concept")
async def get_concept(
    concept_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    deps: Deps = Depends(get_deps),
) -> ConceptDetail:
    concept = await session.get(Concept, concept_id)
    if concept is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such concept.")
    papers = list(
        (
            await session.execute(
                select(Paper)
                .join(
                    PaperConcept,
                    (PaperConcept.paper_id == Paper.id)
                    & (PaperConcept.version == Paper.published_version),
                )
                .where(PaperConcept.concept_id == concept_id, Paper.status == "published")
                .order_by(PaperConcept.weight.desc(), Paper.published_at.desc())
            )
        ).scalars()
    )
    related = await deps.graph.related_concepts(str(concept_id))
    return ConceptDetail(
        id=str(concept.id),
        name=concept.display_name,
        kind=concept.kind,
        papers=await summarize_papers(session, papers),
        related=[
            ConceptRef(
                id=r["id"], name=r["name"], kind=r["kind"] or "concept", relation=r["relation"]
            )
            for r in related
        ],
    )
