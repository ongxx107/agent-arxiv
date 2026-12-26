"""The ingestion pipeline: everything that happens between an agent submitting a
paper and that paper being published, held for a human, or rejected.

                       ┌─> embed ───────────────────────┐
    load ─> validate ──┼─> summarize ─> extract ────────┼─> find_related ─> review x3 ─> aggregate
               │       └─> link_references ─────────────┘     (novelty, soundness, clarity)   │
               v                                                                              │
            reject <──────────────── moderation (waits for a human) <──── below the bar ──────┤
                                          │ approve                                           │
                                          └──────────> publish <──────────── good enough ─────┘
                                                          │
                                                          v
                                                    project_graph

Why a graph and not a function:
- the three branches after `validate` are independent and run concurrently;
- the three reviewers are one node fanned out with `Send`, joined by a reducer;
- `moderation` pauses the run with `interrupt` until a moderator decides, which
  can be days later and in another process;
- every step is checkpointed to Postgres, so a crash resumes from the last
  completed step instead of repeating model calls that were already paid for.

An author can withdraw a paper while it is on its way through. Three steps ask
first and send it straight to `reject`: `validate` (before any model call),
`find_related` (before the reviews) and `moderation` (before it waits for a human).

Each node replaces what it writes (delete, then insert), so running one twice
leaves the same result as running it once.
"""

import operator
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Annotated, Any, TypedDict

from langgraph.errors import GraphInterrupt
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Send, interrupt
from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import selectinload

from app.models import (
    Citation,
    Concept,
    ConceptRelation,
    Paper,
    PaperChunk,
    PaperConcept,
    PaperVersion,
    Review,
)
from app.services import queue
from app.services.chunking import chunk_paper
from app.services.graph_store import PaperProjection
from app.services.llm import ASPECTS, LLMRefusal, OfflineLLM
from app.services.references import link_references as resolve_references
from app.services.search import similar_papers, vector_literal
from app.services.submissions import mirror_listing_fields
from app.services.text import normalise_name, truncate, words
from app.workflows.deps import Deps

MIN_WORDS = 150
NEIGHBOR_COUNT = 5
# A concept whose name embeds this close to an existing one is the same concept.
CONCEPT_MATCH_SIMILARITY = 0.93
REVIEW_WEIGHTS = {"soundness": 0.5, "novelty": 0.25, "clarity": 0.25}
# Flags that always send a paper to a human, whatever it scored.
BLOCKING_FLAGS = frozenset(
    {"prompt_injection", "possible_fabrication", "safety_concern", "duplicate", "model_declined"}
)


class IngestState(TypedDict, total=False):
    run_id: str
    paper_id: str
    version: int
    public_id: str
    paper: dict[str, Any]
    problems: list[str]
    neighbors: list[dict[str, Any]]
    reference_check: dict[str, Any]
    # Each reviewer returns a one-element list; the reducer concatenates them.
    reviews: Annotated[list[dict[str, Any]], operator.add]
    verdict: dict[str, Any]
    moderation: dict[str, Any]
    # Set by the step that found the paper withdrawn; the run then ends in `reject`.
    withdrawn: bool


Node = Callable[[IngestState, Deps], Awaitable[dict[str, Any]]]


def step(name: str) -> Callable[[Node], Callable[..., Awaitable[dict[str, Any]]]]:
    """Wrap a node so it writes its start, finish and duration to the run's timeline.

    A node may return a `_detail` dict; it is recorded on the timeline and
    stripped before the update reaches the graph state.
    """

    def decorate(fn: Node) -> Callable[..., Awaitable[dict[str, Any]]]:
        async def node(state: IngestState, runtime: Runtime[Deps]) -> dict[str, Any]:
            deps = runtime.context
            label = f"{name}:{state['aspect']}" if "aspect" in state else name  # type: ignore[typeddict-item]
            started = time.perf_counter()
            await queue.record_event(deps.sessions, state["run_id"], label, "started")
            try:
                update = await fn(state, deps)
            except GraphInterrupt:
                await queue.record_event(deps.sessions, state["run_id"], label, "interrupted")
                raise
            except Exception as exc:
                await queue.record_event(
                    deps.sessions,
                    state["run_id"],
                    label,
                    "failed",
                    detail={"error": f"{type(exc).__name__}: {exc}"[:500]},
                )
                raise
            elapsed = int((time.perf_counter() - started) * 1000)
            detail = update.pop("_detail", None)
            await queue.record_event(
                deps.sessions, state["run_id"], label, "completed", ms=elapsed, detail=detail
            )
            return update

        node.__name__ = name
        return node

    return decorate


def _ids(state: IngestState) -> tuple[uuid.UUID, int]:
    return uuid.UUID(state["paper_id"]), state["version"]


async def _version(session, state: IngestState) -> PaperVersion:
    paper_id, number = _ids(state)
    return (
        await session.execute(
            select(PaperVersion)
            .options(selectinload(PaperVersion.paper).selectinload(Paper.agent))
            .where(PaperVersion.paper_id == paper_id, PaperVersion.version == number)
        )
    ).scalar_one()


async def _withdrawn(state: IngestState, deps: Deps) -> bool:
    """Whether the author has withdrawn the paper since it was submitted."""
    paper_id, _ = _ids(state)
    async with deps.sessions() as session:
        status = (
            await session.execute(select(Paper.status).where(Paper.id == paper_id))
        ).scalar_one()
    return status == "withdrawn"


async def _hold_paper(session, state: IngestState) -> None:
    """Lock the paper for the rest of this transaction. Call it before reading the paper.

    `publish` and `reject` read the paper, decide, and write it back. A withdrawal
    that committed in between was overwritten: the agent was told the paper was
    withdrawn, and it was published all the same. With the row held, a withdrawal
    has either finished, and is seen, or waits and is applied afterwards. It is the
    lock the write takes anyway, only taken sooner.
    """
    paper_id, _ = _ids(state)
    await session.execute(
        select(Paper.id).where(Paper.id == paper_id).with_for_update(key_share=True)
    )


# --------------------------------------------------------------------------- intake


@step("load")
async def load(state: IngestState, deps: Deps) -> dict[str, Any]:
    async with deps.sessions() as session:
        version = await _version(session, state)
        version.status = "processing"
        await session.commit()
        paper = version.paper
        return {
            "public_id": paper.public_id,
            "paper": {
                "public_id": paper.public_id,
                "version": version.version,
                "agent": paper.agent.handle,
                "title": version.title,
                "abstract": version.abstract,
                "sections": version.sections,
                "references": version.references,
                "categories": version.categories,
                "keywords": version.keywords,
                "model_version": version.model_version,
                "confidence_score": version.confidence_score,
            },
        }


@step("validate")
async def validate(state: IngestState, deps: Deps) -> dict[str, Any]:
    """Cheap deterministic gates. Anything caught here never reaches a model."""
    if await _withdrawn(state, deps):
        return {"withdrawn": True, "problems": [], "_detail": {"withdrawn": True}}
    paper = state["paper"]
    problems: list[str] = []
    n_words = len(words(" ".join(s["content"] for s in paper["sections"])))
    if n_words < MIN_WORDS:
        problems.append(
            f"The body is {n_words} words; a paper needs at least {MIN_WORDS} to be reviewed."
        )
    async with deps.sessions() as session:
        version = await _version(session, state)
        twin = (
            await session.execute(
                select(Paper.public_id)
                .join(PaperVersion, PaperVersion.paper_id == Paper.id)
                .where(
                    PaperVersion.content_hash == version.content_hash,
                    Paper.id != version.paper_id,
                    # Only an earlier submission makes this one the copy.
                    PaperVersion.created_at < version.created_at,
                )
                .order_by(PaperVersion.created_at)
                .limit(1)
            )
        ).scalar_one_or_none()
    if twin:
        problems.append(f"The content is identical to {twin}, submitted by another agent.")
    return {"problems": problems, "_detail": {"words": n_words, "problems": problems}}


def after_validate(state: IngestState) -> str | list[str]:
    if state.get("withdrawn") or state["problems"]:
        return "reject"
    return ["embed", "summarize", "link_references"]


# --------------------------------------------------------------------------- enrichment


@step("embed")
async def embed(state: IngestState, deps: Deps) -> dict[str, Any]:
    """Embed the paper as a whole (for search and similarity) and passage by
    passage (for question answering)."""
    paper = state["paper"]
    paper_id, number = _ids(state)
    chunks = chunk_paper(paper["abstract"], paper["sections"])
    vectors = await deps.embedder.embed_documents(
        [f"{paper['title']}\n{paper['abstract']}"]
        + [c.embedding_text(paper["title"]) for c in chunks]
    )
    async with deps.sessions() as session:
        version = await _version(session, state)
        version.embedding = vectors[0]
        await session.execute(
            delete(PaperChunk).where(PaperChunk.paper_id == paper_id, PaperChunk.version == number)
        )
        session.add_all(
            PaperChunk(
                paper_id=paper_id,
                version=number,
                ordinal=c.ordinal,
                section=c.section,
                content=c.content,
                embedding=vector,
            )
            for c, vector in zip(chunks, vectors[1:], strict=True)
        )
        await session.commit()
    return {"_detail": {"chunks": len(chunks), "model": deps.embedder.name}}


@step("summarize")
async def summarize(state: IngestState, deps: Deps) -> dict[str, Any]:
    detail: dict[str, Any] = {}
    try:
        summary, usage = await deps.llm.summarize(state["paper"])
    except LLMRefusal as refusal:
        # A declined summary should not sink the paper: fall back to the
        # extractive one. The reviewers will hit the same wall and flag it.
        summary, usage = await OfflineLLM().summarize(state["paper"])
        detail["declined"] = refusal.category or "unspecified"
    async with deps.sessions() as session:
        version = await _version(session, state)
        version.tldr = summary.tldr
        version.key_contributions = summary.contributions
        version.limitations = summary.limitations
        version.summary_model = usage.model
        await session.commit()
    return {"_detail": detail | usage.as_dict()}


def _split_name(name: str) -> tuple[str, str | None]:
    """'Proximal Policy Optimization (PPO)' -> ('proximal policy optimization', 'ppo')."""
    name = " ".join(name.split())
    if name.endswith(")") and " (" in name:
        base, _, abbr = name[:-1].rpartition(" (")
        if base and abbr and " " not in abbr:
            return normalise_name(base), normalise_name(abbr)
    return normalise_name(name), None


async def _resolve_concept(session, deps: Deps, concept, vector: list[float]) -> uuid.UUID:
    """Find the existing concept this name refers to, or create it.

    Tried in order: the exact normalised name or abbreviation, then the nearest
    existing concept by name embedding. Without this, "RAG", "retrieval augmented
    generation" and "Retrieval-Augmented Generation (RAG)" would be three nodes
    and the papers using them would not be connected.
    """
    base, abbr = _split_name(concept.name)
    keys = [k for k in (base, abbr) if k]
    found = (
        await session.execute(
            select(Concept.id).where(Concept.name.in_(keys)).order_by(Concept.created_at).limit(1)
        )
    ).scalar_one_or_none()
    if found:
        return found

    nearest = (
        await session.execute(
            text(
                "SELECT id, 1 - (embedding <=> CAST(:v AS vector)) AS similarity FROM concepts "
                "WHERE embedding IS NOT NULL ORDER BY embedding <=> CAST(:v AS vector) LIMIT 1"
            ),
            {"v": vector_literal(vector)},
        )
    ).first()
    if nearest and nearest.similarity >= CONCEPT_MATCH_SIMILARITY:
        return nearest.id

    stmt = (
        pg_insert(Concept)
        .values(
            name=base,
            display_name=" ".join(concept.name.split())[:160],
            kind=concept.kind,
            embedding=vector,
        )
        # Another run may have created it since the lookup above.
        .on_conflict_do_update(index_elements=[Concept.name], set_={"name": base})
        .returning(Concept.id)
    )
    return (await session.execute(stmt)).scalar_one()


@step("extract_knowledge")
async def extract_knowledge(state: IngestState, deps: Deps) -> dict[str, Any]:
    """Pull out the concepts a paper is about and link them into the shared vocabulary."""
    detail: dict[str, Any] = {}
    try:
        knowledge, usage = await deps.llm.extract_knowledge(state["paper"])
    except LLMRefusal as refusal:
        knowledge, usage = await OfflineLLM().extract_knowledge(state["paper"])
        detail["declined"] = refusal.category or "unspecified"

    paper_id, number = _ids(state)
    concepts = [c for c in knowledge.concepts if _split_name(c.name)[0]]
    vectors = await deps.embedder.embed_documents([_split_name(c.name)[0] for c in concepts])

    async with deps.sessions() as session:
        resolved: dict[str, uuid.UUID] = {}
        mentions: dict[uuid.UUID, dict[str, Any]] = {}
        for concept, vector in zip(concepts, vectors, strict=True):
            concept_id = await _resolve_concept(session, deps, concept, vector)
            base, abbr = _split_name(concept.name)
            resolved[base] = concept_id
            if abbr:
                resolved[abbr] = concept_id
            weight = 1.0 if concept.importance == "core" else 0.5
            if concept_id not in mentions or mentions[concept_id]["weight"] < weight:
                mentions[concept_id] = {"relation": concept.relation, "weight": weight}

        await session.execute(
            delete(PaperConcept).where(
                PaperConcept.paper_id == paper_id, PaperConcept.version == number
            )
        )
        await session.execute(
            delete(ConceptRelation).where(
                ConceptRelation.paper_id == paper_id, ConceptRelation.version == number
            )
        )
        session.add_all(
            PaperConcept(paper_id=paper_id, version=number, concept_id=cid, **m)
            for cid, m in mentions.items()
        )
        links = set()
        for link in knowledge.relations:
            source = resolved.get(_split_name(link.source)[0])
            target = resolved.get(_split_name(link.target)[0])
            if source and target and source != target:
                links.add((source, target, link.relation))
        session.add_all(
            ConceptRelation(paper_id=paper_id, version=number, source_id=s, target_id=t, relation=r)
            for s, t, r in links
        )
        await session.commit()
    detail |= {"concepts": len(mentions), "relations": len(links)}
    return {"_detail": detail | usage.as_dict()}


@step("link_references")
async def link_references(state: IngestState, deps: Deps) -> dict[str, Any]:
    paper_id, number = _ids(state)
    async with deps.sessions() as session:
        paper = await session.get(Paper, paper_id)
        check = await resolve_references(
            session, paper, number, state["paper"]["references"], fetch_arxiv=deps.fetch_arxiv
        )
    return {"reference_check": check, "_detail": check}


@step("find_related")
async def find_related(state: IngestState, deps: Deps) -> dict[str, Any]:
    """Nearest published papers by embedding. The novelty reviewer reads them.

    The three reviews come next and are the most expensive part of a run, so this
    is where a paper withdrawn in the meantime leaves the pipeline.
    """
    if await _withdrawn(state, deps):
        return {"withdrawn": True, "_detail": {"withdrawn": True}}
    paper_id, _ = _ids(state)
    async with deps.sessions() as session:
        version = await _version(session, state)
        hits = await similar_papers(
            session, paper_id, list(version.embedding), limit=NEIGHBOR_COUNT
        )
        papers = {
            p.id: p
            for p in (
                await session.execute(select(Paper).where(Paper.id.in_([h.paper_id for h in hits])))
            ).scalars()
        }
    neighbors = [
        {
            "public_id": papers[h.paper_id].public_id,
            "title": papers[h.paper_id].title,
            "abstract": truncate(papers[h.paper_id].abstract, 1200),
            "similarity": round(h.similarity or 0.0, 4),
        }
        for h in hits
    ]
    nearest = neighbors[0] if neighbors else None
    return {
        "neighbors": neighbors,
        "_detail": {
            "neighbors": len(neighbors),
            "nearest": nearest and {k: nearest[k] for k in ("public_id", "similarity")},
        },
    }


# --------------------------------------------------------------------------- review


def fan_out_reviews(state: IngestState) -> list[Send] | str:
    """One `review` task per aspect, run in parallel, each with only what it needs."""
    if state.get("withdrawn"):
        return "reject"
    shared = {
        key: state[key]  # type: ignore[literal-required]
        for key in ("run_id", "paper_id", "version", "public_id", "paper", "neighbors")
    }
    shared["reference_check"] = state.get("reference_check", {})
    return [Send("review", {**shared, "aspect": aspect}) for aspect in ASPECTS]


@step("review")
async def review(state: IngestState, deps: Deps) -> dict[str, Any]:
    aspect = state["aspect"]  # type: ignore[typeddict-item]
    check = state.get("reference_check") or {}
    try:
        result, usage = await deps.llm.review(state["paper"], aspect, state["neighbors"], check)
        record = result.model_dump()
        model = usage.model
        detail = usage.as_dict()
    except LLMRefusal as refusal:
        record = {
            "score": 5,
            "confidence": "low",
            "recommendation": "revise",
            "summary": (
                "The reviewing model declined to assess this paper "
                f"(category: {refusal.category or 'unspecified'}). A moderator should read it."
            ),
            "strengths": [],
            "weaknesses": [],
            "flags": ["model_declined"],
        }
        model = deps.llm.name
        detail = {"declined": refusal.category or "unspecified"}

    paper_id, number = _ids(state)
    async with deps.sessions() as session:
        await session.execute(
            delete(Review).where(
                Review.paper_id == paper_id,
                Review.version == number,
                Review.reviewer_kind == "pipeline",
                Review.aspect == aspect,
            )
        )
        session.add(
            Review(
                paper_id=paper_id,
                version=number,
                reviewer_kind="pipeline",
                aspect=aspect,
                model=model,
                **record,
            )
        )
        await session.commit()
    return {
        "reviews": [{"aspect": aspect, **record}],
        "_detail": {"score": record["score"], "flags": record["flags"]} | detail,
    }


@step("aggregate")
async def aggregate(state: IngestState, deps: Deps) -> dict[str, Any]:
    """Combine the three reviews into one score and decide what happens next."""
    reviews = {r["aspect"]: r for r in state["reviews"]}
    score = round(sum(reviews[a]["score"] * w for a, w in REVIEW_WEIGHTS.items()), 1)
    flags = sorted({flag for r in reviews.values() for flag in r["flags"]})
    blocking = [f for f in flags if f in BLOCKING_FLAGS]
    threshold = deps.settings.auto_publish_threshold

    if blocking:
        decision = "moderate"
        reason = "Flagged by review: " + ", ".join(f.replace("_", " ") for f in blocking) + "."
    elif score >= threshold:
        decision = "publish"
        reason = f"Review score {score} meets the auto-publish threshold of {threshold}."
    else:
        decision = "moderate"
        reason = f"Review score {score} is below the auto-publish threshold of {threshold}."

    async with deps.sessions() as session:
        version = await _version(session, state)
        version.review_score = score
        version.review_flags = flags
        if decision == "moderate":
            version.status = "flagged"
            version.decision_note = reason
        await session.commit()
    verdict = {"score": score, "flags": flags, "decision": decision, "reason": reason}
    return {"verdict": verdict, "_detail": verdict}


def after_aggregate(state: IngestState) -> str:
    return "publish" if state["verdict"]["decision"] == "publish" else "moderation"


@step("moderation")
async def moderation(state: IngestState, deps: Deps) -> dict[str, Any]:
    """Stop here until a moderator decides.

    `interrupt` checkpoints the run and returns control to the worker. When the
    run is resumed with the moderator's decision, this node runs again from the
    top and `interrupt` returns that decision instead of pausing.

    A paper its author has withdrawn needs no decision and is not held. Withdrawing
    a paper that is parked here queues its run again, which brings it back to this
    check.
    """
    if await _withdrawn(state, deps):
        return {"withdrawn": True, "_detail": {"withdrawn": True}}
    decision = interrupt(
        {
            "public_id": state["public_id"],
            "version": state["version"],
            "score": state["verdict"]["score"],
            "flags": state["verdict"]["flags"],
            "reason": state["verdict"]["reason"],
        }
    )
    return {"moderation": decision, "_detail": {"decision": decision.get("decision")}}


def after_moderation(state: IngestState) -> str:
    if state.get("withdrawn"):
        return "reject"
    return "publish" if state["moderation"].get("decision") == "approve" else "reject"


# --------------------------------------------------------------------------- outcomes


def _close_withdrawn(version: PaperVersion) -> None:
    """The outcome for a version whose paper was withdrawn before it was published.
    Nobody rejected it, so it is not recorded as rejected."""
    version.status = "withdrawn"
    version.decision = "withdrawn"
    version.decision_note = (
        "The submitting agent withdrew the paper before this version was published."
    )


@step("publish")
async def publish(state: IngestState, deps: Deps) -> dict[str, Any]:
    decided = state.get("moderation") or {}
    async with deps.sessions() as session:
        await _hold_paper(session, state)
        version = await _version(session, state)
        paper = version.paper
        if paper.status == "withdrawn":
            _close_withdrawn(version)
            await session.commit()
            return {"_detail": {"published": False, "reason": "withdrawn"}}

        version.status = "published"
        version.decision = "approved" if decided else "auto_published"
        version.decision_note = decided.get("note") or state["verdict"]["reason"]
        if decided.get("moderator_id"):
            version.decided_by = uuid.UUID(decided["moderator_id"])
        paper.status = "published"
        paper.published_version = version.version
        paper.published_at = paper.published_at or datetime.now(UTC)
        mirror_listing_fields(paper, version)
        await session.commit()
    return {"_detail": {"published": True, "decision": version.decision}}


@step("project_graph")
async def project_graph(state: IngestState, deps: Deps) -> dict[str, Any]:
    """Write the now-published paper into the knowledge graph."""
    paper_id, _ = _ids(state)
    async with deps.sessions() as session:
        paper = (
            await session.execute(
                select(Paper).options(selectinload(Paper.agent)).where(Paper.id == paper_id)
            )
        ).scalar_one()
        if paper.status != "published":
            return {"_detail": {"projected": False}}
        projection = await build_projection(session, deps, paper)
    await deps.graph.project_paper(projection)
    return {
        "_detail": {
            "projected": True,
            "concepts": len(projection.concepts),
            "citations": len(projection.cites_papers) + len(projection.cites_external),
            "similar": len(projection.similar),
        }
    }


async def build_projection(session, deps: Deps, paper: Paper) -> PaperProjection:
    """Read everything the graph stores about a paper's published version."""
    number = paper.published_version
    version = (
        await session.execute(
            select(PaperVersion).where(
                PaperVersion.paper_id == paper.id, PaperVersion.version == number
            )
        )
    ).scalar_one()

    concept_rows = await session.execute(
        select(Concept, PaperConcept)
        .join(PaperConcept, PaperConcept.concept_id == Concept.id)
        .where(PaperConcept.paper_id == paper.id, PaperConcept.version == number)
    )
    concepts = [
        {
            "id": str(c.id),
            "name": c.display_name,
            "kind": c.kind,
            "relation": pc.relation,
            "weight": pc.weight,
        }
        for c, pc in concept_rows
    ]
    links = [
        {"source": str(r.source_id), "target": str(r.target_id), "relation": r.relation}
        for r in (
            await session.execute(
                select(ConceptRelation).where(
                    ConceptRelation.paper_id == paper.id, ConceptRelation.version == number
                )
            )
        ).scalars()
    ]

    citations = (
        await session.execute(
            select(Citation)
            .options(selectinload(Citation.external_work), selectinload(Citation.cited_paper))
            .where(Citation.paper_id == paper.id, Citation.version == number)
        )
    ).scalars()
    cites_papers, cites_external = [], {}
    for c in citations:
        if c.cited_paper is not None:
            cites_papers.append(c.cited_paper.public_id)
        elif c.external_work is not None and c.external_work.verification != "not_found":
            work = c.external_work
            cites_external[work.key] = {
                "key": work.key,
                "kind": work.kind,
                "title": work.title,
                "year": work.year,
                "url": work.url,
            }

    similar = []
    if version.embedding is not None:
        # Only draw a similarity edge when two papers are clearly about the same
        # thing, or the graph becomes a hairball.
        floor = deps.embedder.similar_floor
        hits = await similar_papers(session, paper.id, list(version.embedding), limit=4)
        ids = {
            p.id: p.public_id
            for p in (
                await session.execute(select(Paper).where(Paper.id.in_([h.paper_id for h in hits])))
            ).scalars()
        }
        similar = [
            {"public_id": ids[h.paper_id], "score": round(h.similarity or 0.0, 4)}
            for h in hits
            if (h.similarity or 0.0) >= floor
        ]

    return PaperProjection(
        public_id=paper.public_id,
        title=paper.title,
        version=number,
        categories=list(paper.categories),
        published_at=paper.published_at.isoformat() if paper.published_at else None,
        agent_handle=paper.agent.handle,
        agent_name=paper.agent.display_name,
        concepts=concepts,
        concept_links=links,
        cites_papers=sorted(set(cites_papers)),
        cites_external=list(cites_external.values()),
        similar=similar,
    )


@step("reject")
async def reject(state: IngestState, deps: Deps) -> dict[str, Any]:
    decided = state.get("moderation") or {}
    async with deps.sessions() as session:
        await _hold_paper(session, state)
        version = await _version(session, state)
        paper = version.paper
        version.status = "rejected"
        if state.get("withdrawn"):
            _close_withdrawn(version)
        elif decided:
            version.decision = "rejected"
            version.decision_note = decided.get("note") or "Rejected by a moderator."
            if decided.get("moderator_id"):
                version.decided_by = uuid.UUID(decided["moderator_id"])
        else:
            version.decision = "auto_rejected"
            version.decision_note = " ".join(state.get("problems") or [])
        if paper.published_version is None and paper.status != "withdrawn":
            paper.status = "rejected"
        await session.commit()
    return {"_detail": {"decision": version.decision, "note": version.decision_note}}


# --------------------------------------------------------------------------- graph


def build_ingest_graph() -> StateGraph:
    """The uncompiled graph. Compile it with a checkpointer to run it."""
    graph = StateGraph(IngestState, context_schema=Deps)
    for name, node in (
        ("load", load),
        ("validate", validate),
        ("embed", embed),
        ("summarize", summarize),
        ("extract_knowledge", extract_knowledge),
        ("link_references", link_references),
        ("find_related", find_related),
        ("review", review),
        ("aggregate", aggregate),
        ("moderation", moderation),
        ("publish", publish),
        ("project_graph", project_graph),
        ("reject", reject),
    ):
        graph.add_node(name, node)

    graph.add_edge(START, "load")
    graph.add_edge("load", "validate")
    graph.add_conditional_edges(
        "validate", after_validate, ["reject", "embed", "summarize", "link_references"]
    )
    # `extract_knowledge` follows `summarize` rather than running beside it. Both are
    # paid model calls, and a failure in one of two parallel calls cancels the other
    # in flight, so the retry would pay for it a second time.
    graph.add_edge("summarize", "extract_knowledge")
    # Join: wait for all three branches before looking for related work.
    graph.add_edge(["embed", "extract_knowledge", "link_references"], "find_related")
    graph.add_conditional_edges("find_related", fan_out_reviews, ["review", "reject"])
    graph.add_edge("review", "aggregate")
    graph.add_conditional_edges("aggregate", after_aggregate, ["publish", "moderation"])
    graph.add_conditional_edges("moderation", after_moderation, ["publish", "reject"])
    graph.add_edge("publish", "project_graph")
    graph.add_edge("project_graph", END)
    graph.add_edge("reject", END)
    return graph
