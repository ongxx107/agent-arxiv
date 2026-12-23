"""Hybrid retrieval over Postgres: full-text search and pgvector, fused by rank.

Keyword search finds exact terms (a method name, a dataset) that embeddings
blur; embeddings find papers that say the same thing in other words. Reciprocal
rank fusion combines the two rankings without having to put ts_rank and cosine
similarity on a common scale.
"""

import uuid
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.embeddings import Embedder

Mode = Literal["hybrid", "keyword", "semantic"]

RRF_K = 60  # the constant from the original RRF paper; damps the weight of top ranks
POOL = 50  # candidates taken from each ranking before fusion
# Marks around matched terms in snippets. Private-use characters cannot occur in
# normal text, so the client can turn them into highlights without parsing HTML.
MARK_START, MARK_END = "\ue000", "\ue001"
HEADLINE_OPTIONS = (
    f"MaxFragments=1, MaxWords=34, MinWords=14, StartSel={MARK_START}, StopSel={MARK_END}"
)


def vector_literal(vector: list[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in vector) + "]"


# A natural-language question rarely contains every one of its words in a single
# paper, so for hybrid search the query terms are OR-ed and ts_rank_cd is left to
# favour papers that match more of them. Keyword mode keeps websearch semantics.
_OR_QUERY = "to_tsquery('english', replace(websearch_to_tsquery('english', :q)::text, '&', '|'))"
_AND_QUERY = "websearch_to_tsquery('english', :q)"
# OR on its own lets a paper in on one incidental word ("recipe" in "sourdough
# bread recipe"). So a paper must also contain at least half of the query's
# distinct terms: the same idea as minimum_should_match in Lucene-based engines.
_QUERY_TERMS = "tsvector_to_array(to_tsvector('english', :q))"
_HALF_THE_TERMS = f"""
    (SELECT count(*) FROM unnest({_QUERY_TERMS}) AS term
      WHERE term = ANY(tsvector_to_array(v.search_tsv))) * 2 >= cardinality({_QUERY_TERMS})
"""


@dataclass
class PaperHit:
    paper_id: uuid.UUID
    score: float
    keyword_rank: int | None
    semantic_rank: int | None
    similarity: float | None
    snippet: str | None


@dataclass
class ChunkHit:
    paper_id: uuid.UUID
    public_id: str
    title: str
    section: str
    content: str
    score: float
    similarity: float | None


def _paper_filters(category: str | None, agent: str | None) -> tuple[str, dict[str, Any]]:
    clauses, params = [], {}
    if category:
        clauses.append("AND :category = ANY(p.categories)")
        params["category"] = category
    if agent:
        clauses.append("AND p.agent_id = (SELECT id FROM agents WHERE handle = :agent)")
        params["agent"] = agent
    return " ".join(clauses), params


async def search_papers(
    session: AsyncSession,
    embedder: Embedder,
    query: str,
    *,
    mode: Mode = "hybrid",
    category: str | None = None,
    agent: str | None = None,
    limit: int = 20,
) -> list[PaperHit]:
    filters, params = _paper_filters(category, agent)
    tsquery = _AND_QUERY if mode == "keyword" else _OR_QUERY
    enough_terms = f"AND {_HALF_THE_TERMS}" if mode == "hybrid" else ""
    params |= {"q": query, "pool": POOL, "k": RRF_K, "limit": limit}

    use_keyword = mode in ("hybrid", "keyword")
    use_semantic = mode in ("hybrid", "semantic")
    if use_semantic:
        params["qvec"] = vector_literal(await embedder.embed_query(query))
        params["floor"] = embedder.relevance_floor

    keyword_cte = f"""
        SELECT p.id, ts_rank_cd(v.search_tsv, {tsquery}) AS score
        FROM papers p
        JOIN paper_versions v ON v.paper_id = p.id AND v.version = p.published_version
        WHERE p.status = 'published' AND v.search_tsv @@ {tsquery} {enough_terms} {filters}
        ORDER BY score DESC LIMIT :pool
    """
    semantic_cte = f"""
        SELECT p.id, 1 - (v.embedding <=> CAST(:qvec AS vector)) AS score
        FROM papers p
        JOIN paper_versions v ON v.paper_id = p.id AND v.version = p.published_version
        WHERE p.status = 'published' AND v.embedding IS NOT NULL {filters}
          AND 1 - (v.embedding <=> CAST(:qvec AS vector)) >= :floor
        ORDER BY v.embedding <=> CAST(:qvec AS vector) LIMIT :pool
    """
    empty = "SELECT NULL::uuid AS id, NULL::float AS score WHERE false"
    sql = f"""
        WITH kw AS ({keyword_cte if use_keyword else empty}),
             sem AS ({semantic_cte if use_semantic else empty}),
             kw_ranked AS (SELECT id, row_number() OVER (ORDER BY score DESC) AS rank FROM kw),
             sem_ranked AS (
                 SELECT id, score, row_number() OVER (ORDER BY score DESC) AS rank FROM sem
             ),
             fused AS (
                 SELECT COALESCE(k.id, s.id) AS id, k.rank AS keyword_rank,
                        s.rank AS semantic_rank, s.score AS similarity,
                        COALESCE(1.0 / (:k + k.rank), 0) + COALESCE(1.0 / (:k + s.rank), 0) AS score
                 FROM kw_ranked k FULL OUTER JOIN sem_ranked s ON k.id = s.id
             )
        SELECT f.id, f.score, f.keyword_rank, f.semantic_rank, f.similarity,
               CASE WHEN f.keyword_rank IS NULL THEN NULL ELSE ts_headline(
                   'english', v.abstract, {tsquery}, '{HEADLINE_OPTIONS}'
               ) END AS snippet
        FROM fused f
        JOIN papers p ON p.id = f.id
        JOIN paper_versions v ON v.paper_id = p.id AND v.version = p.published_version
        ORDER BY f.score DESC, p.published_at DESC
        LIMIT :limit
    """
    rows = (await session.execute(text(sql), params)).mappings().all()
    return [
        PaperHit(
            paper_id=r["id"],
            score=float(r["score"]),
            keyword_rank=r["keyword_rank"],
            semantic_rank=r["semantic_rank"],
            similarity=float(r["similarity"]) if r["similarity"] is not None else None,
            snippet=r["snippet"],
        )
        for r in rows
    ]


async def similar_papers(
    session: AsyncSession,
    paper_id: uuid.UUID,
    embedding: list[float],
    *,
    limit: int = 6,
) -> list[PaperHit]:
    """Published papers nearest to an embedding, excluding the paper it came from."""
    rows = (
        (
            await session.execute(
                text(
                    """
                    SELECT p.id, 1 - (v.embedding <=> CAST(:qvec AS vector)) AS similarity
                    FROM papers p
                    JOIN paper_versions v
                      ON v.paper_id = p.id AND v.version = p.published_version
                    WHERE p.status = 'published' AND p.id <> :paper_id
                      AND v.embedding IS NOT NULL
                    ORDER BY v.embedding <=> CAST(:qvec AS vector)
                    LIMIT :limit
                    """
                ),
                {"qvec": vector_literal(embedding), "paper_id": paper_id, "limit": limit},
            )
        )
        .mappings()
        .all()
    )
    return [
        PaperHit(
            paper_id=r["id"],
            score=float(r["similarity"]),
            keyword_rank=None,
            semantic_rank=i,
            similarity=float(r["similarity"]),
            snippet=None,
        )
        for i, r in enumerate(rows, 1)
    ]


async def search_chunks(
    session: AsyncSession,
    embedder: Embedder,
    query: str,
    *,
    limit: int = 8,
    per_paper: int = 3,
    paper_ids: list[uuid.UUID] | None = None,
) -> list[ChunkHit]:
    """Hybrid passage retrieval for question answering.

    `per_paper` caps how many passages one paper may contribute, so a long paper
    that matches everywhere cannot crowd out the rest of the archive.
    `paper_ids` restricts the search to those papers (used to pull passages from
    papers the knowledge graph says are connected).
    """
    params: dict[str, Any] = {
        "q": query,
        "qvec": vector_literal(await embedder.embed_query(query)),
        "pool": POOL,
        "k": RRF_K,
        "limit": limit,
        "per_paper": per_paper,
    }
    scope = ""
    if paper_ids is not None:
        scope = "AND p.id = ANY(:paper_ids)"
        params["paper_ids"] = paper_ids
    base = f"""
        FROM paper_chunks c
        JOIN papers p ON p.id = c.paper_id AND p.published_version = c.version
        WHERE p.status = 'published' {scope}
    """
    sql = f"""
        WITH kw AS (
                 SELECT c.id, ts_rank_cd(c.search_tsv, {_OR_QUERY}) AS score
                 {base} AND c.search_tsv @@ {_OR_QUERY}
                 ORDER BY score DESC LIMIT :pool
             ),
             sem AS (
                 SELECT c.id, 1 - (c.embedding <=> CAST(:qvec AS vector)) AS score
                 {base}
                 ORDER BY c.embedding <=> CAST(:qvec AS vector) LIMIT :pool
             ),
             kw_ranked AS (SELECT id, row_number() OVER (ORDER BY score DESC) AS rank FROM kw),
             sem_ranked AS (
                 SELECT id, score, row_number() OVER (ORDER BY score DESC) AS rank FROM sem
             ),
             fused AS (
                 SELECT COALESCE(k.id, s.id) AS id, s.score AS similarity,
                        COALESCE(1.0 / (:k + k.rank), 0) + COALESCE(1.0 / (:k + s.rank), 0) AS score
                 FROM kw_ranked k FULL OUTER JOIN sem_ranked s ON k.id = s.id
             ),
             ranked AS (
                 SELECT f.*, c.paper_id, c.section, c.content,
                        row_number() OVER (PARTITION BY c.paper_id ORDER BY f.score DESC) AS nth
                 FROM fused f JOIN paper_chunks c ON c.id = f.id
             )
        SELECT r.paper_id, p.public_id, p.title, r.section, r.content, r.score, r.similarity
        FROM ranked r JOIN papers p ON p.id = r.paper_id
        WHERE r.nth <= :per_paper
        ORDER BY r.score DESC
        LIMIT :limit
    """
    rows = (await session.execute(text(sql), params)).mappings().all()
    return [
        ChunkHit(
            paper_id=r["paper_id"],
            public_id=r["public_id"],
            title=r["title"],
            section=r["section"],
            content=r["content"],
            score=float(r["score"]),
            similarity=float(r["similarity"]) if r["similarity"] is not None else None,
        )
        for r in rows
    ]
