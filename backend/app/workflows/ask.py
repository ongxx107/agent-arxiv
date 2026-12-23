"""Ask the archive: a retrieval-augmented answer with a self-correcting loop.

    plan ─> retrieve ─> expand ─> grade ─┬─> answer
               ^                         │
               └──── not enough yet ─────┘   (one extra round at most)

- plan     turns the question into search queries and names the concepts in it
- retrieve runs hybrid passage search (full-text + pgvector) for each query
- expand   walks the knowledge graph from the papers found so far, and from the
           concepts named, to pull in connected papers plain search missed
- grade    keeps the passages that actually help and decides whether they are
           enough; if not, it proposes a different query and the loop runs again
- answer   writes the reply from the surviving passages, citing each by number

Progress is pushed to the caller as it happens through LangGraph's custom
stream, which is what the UI shows as the "how this was answered" trace.
"""

import hashlib
import re
import uuid
from typing import Any, TypedDict

from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from sqlalchemy import and_, func, literal, or_, select

from app.models import Concept, Paper
from app.services.search import ChunkHit, search_chunks
from app.services.text import normalise_name, truncate
from app.workflows.deps import Deps

PASSAGES_PER_QUERY = 8
MAX_GRADED = 12
MAX_ANSWER_PASSAGES = 8
MAX_ROUNDS = 2
_CITATION = re.compile(r"\[(\d+)\]")


class AskState(TypedDict, total=False):
    question: str
    queries: list[str]  # every query tried so far
    pending: list[str]  # queries not yet run
    concept_hints: list[str]
    candidates: dict[str, dict[str, Any]]  # passage key -> passage
    passages: list[dict[str, Any]]  # graded, numbered from 1
    sufficient: bool
    rounds: int
    answer: str
    sources: list[dict[str, Any]]


def _key(hit: ChunkHit) -> str:
    return hashlib.sha1(f"{hit.public_id}|{hit.section}|{hit.content}".encode()).hexdigest()[:16]


def _passage(hit: ChunkHit, via: str) -> dict[str, Any]:
    return {
        "paper_uuid": str(hit.paper_id),
        "paper_id": hit.public_id,
        "title": hit.title,
        "section": hit.section,
        "content": hit.content,
        "score": hit.score,
        "via": via,
    }


async def plan(state: AskState, runtime: Runtime[Deps]) -> dict[str, Any]:
    result = await runtime.context.llm.plan_queries(state["question"])
    queries = list(dict.fromkeys(result.queries)) or [state["question"]]
    get_stream_writer()({"event": "step", "step": "plan", "queries": queries})
    return {
        "queries": [],
        "pending": queries,
        "concept_hints": result.concepts,
        "candidates": {},
        "rounds": 0,
    }


async def retrieve(state: AskState, runtime: Runtime[Deps]) -> dict[str, Any]:
    deps = runtime.context
    candidates = dict(state["candidates"])
    async with deps.sessions() as session:
        for query in state["pending"]:
            for hit in await search_chunks(session, deps.embedder, query, limit=PASSAGES_PER_QUERY):
                key = _key(hit)
                if key not in candidates or candidates[key]["score"] < hit.score:
                    candidates[key] = _passage(hit, "search")
    get_stream_writer()(
        {
            "event": "step",
            "step": "retrieve",
            "queries": state["pending"],
            "passages": len(candidates),
            "papers": len({c["paper_id"] for c in candidates.values()}),
        }
    )
    return {
        "candidates": candidates,
        "queries": state["queries"] + state["pending"],
        "pending": [],
    }


def after_retrieve(state: AskState) -> str:
    # The graph only needs walking once; a follow-up round goes straight to grading.
    return "expand" if state["rounds"] == 0 else "grade"


async def expand(state: AskState, runtime: Runtime[Deps]) -> dict[str, Any]:
    """Add passages from papers the knowledge graph connects to what was found."""
    deps = runtime.context
    question = state["question"]
    candidates = dict(state["candidates"])
    found = list(dict.fromkeys(c["paper_id"] for c in _ranked(candidates)))

    async with deps.sessions() as session:
        # Concepts named by the planner, plus any concept whose name appears
        # verbatim in the question (which is all the offline planner has to go on).
        hints = [normalise_name(h) for h in state["concept_hints"] if h.strip()]
        padded = f" {normalise_name(question)} "
        named_in_question = and_(
            func.length(Concept.name) > 3,
            func.strpos(literal(padded), func.concat(" ", Concept.name, " ")) > 0,
        )
        concepts = list(
            (
                await session.execute(
                    select(Concept).where(or_(Concept.name.in_(hints), named_in_question))
                )
            ).scalars()
        )
        connected: list[str] = []
        try:
            connected += await deps.graph.papers_for_concepts([str(c.id) for c in concepts], 6)
            connected += [r["public_id"] for r in await deps.graph.recommend(found[:4], limit=4)]
        except Exception:
            # The graph is an enhancement here; plain retrieval still answers.
            connected = []
        fresh = [p for p in dict.fromkeys(connected) if p not in found]

        added = 0
        if fresh:
            ids = [
                row.id
                for row in await session.execute(select(Paper.id).where(Paper.public_id.in_(fresh)))
            ]
            for hit in await search_chunks(
                session, deps.embedder, question, limit=4, per_paper=1, paper_ids=ids
            ):
                key = _key(hit)
                if key not in candidates:
                    candidates[key] = _passage(hit, "graph")
                    added += 1
    get_stream_writer()(
        {
            "event": "step",
            "step": "expand",
            "concepts": [c.display_name for c in concepts][:8],
            "papers": fresh[:8],
            "passages_added": added,
        }
    )
    return {"candidates": candidates}


def _ranked(candidates: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(candidates.values(), key=lambda c: c["score"], reverse=True)


async def grade(state: AskState, runtime: Runtime[Deps]) -> dict[str, Any]:
    deps = runtime.context
    # Search hits first, then whatever the graph added: graph passages were scored
    # against a narrower pool, so their scores are not comparable with the rest.
    ordered = sorted(_ranked(state["candidates"]), key=lambda c: c["via"] != "search")
    shortlist = [{**c, "n": i} for i, c in enumerate(ordered[:MAX_GRADED], 1)]
    rounds = state["rounds"] + 1

    if not shortlist:
        get_stream_writer()({"event": "step", "step": "grade", "kept": 0, "sufficient": False})
        return {"passages": [], "sufficient": False, "rounds": rounds, "pending": []}

    grades = await deps.llm.grade_passages(state["question"], shortlist, state["queries"])
    keep = set(grades.relevant)
    kept = [p for p in shortlist if p["n"] in keep][:MAX_ANSWER_PASSAGES]
    passages = [{**p, "n": i} for i, p in enumerate(kept, 1)]

    follow_up = (grades.follow_up_query or "").strip()
    again = (
        not grades.sufficient
        and bool(follow_up)
        and follow_up.lower() not in {q.lower() for q in state["queries"]}
        and rounds < MAX_ROUNDS
    )
    get_stream_writer()(
        {
            "event": "step",
            "step": "grade",
            "graded": len(shortlist),
            "kept": len(passages),
            "sufficient": grades.sufficient,
            "follow_up": follow_up if again else None,
        }
    )
    return {
        "passages": passages,
        "sufficient": grades.sufficient,
        "rounds": rounds,
        "pending": [follow_up] if again else [],
    }


def after_grade(state: AskState) -> str:
    return "retrieve" if state["pending"] else "answer"


async def answer(state: AskState, runtime: Runtime[Deps]) -> dict[str, Any]:
    deps = runtime.context
    write = get_stream_writer()
    passages = state["passages"]
    sources = [
        {
            "n": p["n"],
            "paper_id": p["paper_id"],
            "title": p["title"],
            "section": p["section"],
            "excerpt": truncate(p["content"], 360),
            "via": p["via"],
        }
        for p in passages
    ]
    write({"event": "sources", "sources": sources})

    if not passages:
        text = (
            "The archive does not appear to cover this yet: no passage in the published "
            "papers matched the question."
        )
        write({"event": "token", "text": text})
        return {"answer": text, "sources": []}

    parts: list[str] = []
    async for delta in deps.llm.answer(state["question"], passages):
        parts.append(delta)
        write({"event": "token", "text": delta})
    text = "".join(parts)
    cited = {int(n) for n in _CITATION.findall(text)}
    return {"answer": text, "sources": [{**s, "cited": s["n"] in cited} for s in sources]}


def build_ask_graph() -> StateGraph:
    graph = StateGraph(AskState, context_schema=Deps)
    graph.add_node("plan", plan)
    graph.add_node("retrieve", retrieve)
    graph.add_node("expand", expand)
    graph.add_node("grade", grade)
    graph.add_node("answer", answer)
    graph.add_edge(START, "plan")
    graph.add_edge("plan", "retrieve")
    graph.add_conditional_edges("retrieve", after_retrieve, ["expand", "grade"])
    graph.add_edge("expand", "grade")
    graph.add_conditional_edges("grade", after_grade, ["retrieve", "answer"])
    graph.add_edge("answer", END)
    return graph


def new_thread_id() -> str:
    return str(uuid.uuid4())
