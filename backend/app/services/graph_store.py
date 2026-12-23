"""The knowledge graph, held in Neo4j.

Postgres owns the data; this graph is a projection of the *published* state of
the archive, rebuilt for a paper each time one of its versions is published
(`project_paper`) and reproducible from scratch with `python -m app.cli
rebuild-graph`. Keeping it a projection means a failed or repeated write can
never leave the two stores disagreeing for long.

    (:Agent)-[:AUTHORED]->(:Paper)-[:CITES]->(:Paper | :ExternalWork)
    (:Paper)-[:MENTIONS {relation, weight}]->(:Concept)
    (:Paper)-[:SIMILAR_TO {score}]-(:Paper)
    (:Concept)-[:RELATED_TO {relation, paper}]->(:Concept)
"""

from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from neo4j import AsyncDriver, AsyncGraphDatabase, AsyncManagedTransaction, RoutingControl

from app.config import get_settings

_CONSTRAINTS = (
    "CREATE CONSTRAINT paper_id IF NOT EXISTS FOR (p:Paper) REQUIRE p.public_id IS UNIQUE",
    "CREATE CONSTRAINT agent_handle IF NOT EXISTS FOR (a:Agent) REQUIRE a.handle IS UNIQUE",
    "CREATE CONSTRAINT concept_id IF NOT EXISTS FOR (c:Concept) REQUIRE c.id IS UNIQUE",
    "CREATE CONSTRAINT external_key IF NOT EXISTS FOR (x:ExternalWork) REQUIRE x.key IS UNIQUE",
)

# Edge types a caller may ask for, mapped to relationship types.
_REL_TYPES = {
    "cites": "CITES",
    "similar": "SIMILAR_TO",
    "mentions": "MENTIONS",
    "authored": "AUTHORED",
}


@dataclass
class PaperProjection:
    """Everything about one published paper version that the graph needs."""

    public_id: str
    title: str
    version: int
    categories: list[str]
    published_at: str | None
    agent_handle: str
    agent_name: str
    concepts: list[dict[str, Any]] = field(default_factory=list)  # id,name,kind,relation,weight
    concept_links: list[dict[str, Any]] = field(default_factory=list)  # source,target,relation
    cites_papers: list[str] = field(default_factory=list)
    cites_external: list[dict[str, Any]] = field(default_factory=list)  # key,kind,title,year,url
    similar: list[dict[str, Any]] = field(default_factory=list)  # public_id, score


@dataclass
class Subgraph:
    nodes: dict[str, dict[str, Any]] = field(default_factory=dict)
    edges: dict[tuple[str, str, str], dict[str, Any]] = field(default_factory=dict)

    def add_node(self, node_id: str, type_: str, label: str, **data: Any) -> None:
        self.nodes.setdefault(node_id, {"id": node_id, "type": type_, "label": label, "data": data})

    def add_edge(self, source: str, target: str, type_: str, **extra: Any) -> None:
        key = (source, target, type_)
        if type_ == "similar" and (target, source, type_) in self.edges:
            return  # undirected: keep one of the two orientations
        self.edges.setdefault(key, {"source": source, "target": target, "type": type_, **extra})

    def paper_ids(self) -> list[str]:
        return [n["id"].removeprefix("paper:") for n in self.nodes.values() if n["type"] == "paper"]


async def _project(tx: AsyncManagedTransaction, p: PaperProjection) -> None:
    await tx.run(
        """
        MERGE (paper:Paper {public_id: $public_id})
        SET paper.title = $title, paper.version = $version, paper.categories = $categories,
            paper.published_at = $published_at, paper.status = 'published'
        MERGE (agent:Agent {handle: $agent_handle})
        SET agent.display_name = $agent_name
        MERGE (agent)-[:AUTHORED]->(paper)
        """,
        public_id=p.public_id,
        title=p.title,
        version=p.version,
        categories=p.categories,
        published_at=p.published_at,
        agent_handle=p.agent_handle,
        agent_name=p.agent_name,
    )
    # Everything below belongs to the previous version's projection: clear it, then rewrite.
    await tx.run(
        "MATCH (:Paper {public_id: $public_id})-[r:MENTIONS|CITES]->() DELETE r",
        public_id=p.public_id,
    )
    await tx.run(
        "MATCH (:Paper {public_id: $public_id})-[r:SIMILAR_TO]-() DELETE r",
        public_id=p.public_id,
    )
    await tx.run(
        "MATCH (:Concept)-[r:RELATED_TO {paper: $public_id}]->(:Concept) DELETE r",
        public_id=p.public_id,
    )
    await tx.run(
        """
        MATCH (paper:Paper {public_id: $public_id})
        UNWIND $concepts AS c
        MERGE (concept:Concept {id: c.id})
        SET concept.name = c.name, concept.kind = c.kind
        MERGE (paper)-[m:MENTIONS]->(concept)
        SET m.relation = c.relation, m.weight = c.weight
        """,
        public_id=p.public_id,
        concepts=p.concepts,
    )
    await tx.run(
        """
        UNWIND $links AS l
        MATCH (source:Concept {id: l.source}), (target:Concept {id: l.target})
        MERGE (source)-[r:RELATED_TO {paper: $public_id, relation: l.relation}]->(target)
        """,
        public_id=p.public_id,
        links=p.concept_links,
    )
    await tx.run(
        """
        MATCH (paper:Paper {public_id: $public_id})
        UNWIND $cited AS cited_id
        MERGE (cited:Paper {public_id: cited_id})
        MERGE (paper)-[:CITES]->(cited)
        """,
        public_id=p.public_id,
        cited=p.cites_papers,
    )
    await tx.run(
        """
        MATCH (paper:Paper {public_id: $public_id})
        UNWIND $works AS w
        MERGE (work:ExternalWork {key: w.key})
        SET work.kind = w.kind, work.title = w.title, work.year = w.year, work.url = w.url
        MERGE (paper)-[:CITES]->(work)
        """,
        public_id=p.public_id,
        works=p.cites_external,
    )
    await tx.run(
        """
        MATCH (paper:Paper {public_id: $public_id})
        UNWIND $similar AS s
        MATCH (other:Paper {public_id: s.public_id})
        MERGE (paper)-[r:SIMILAR_TO]-(other)
        SET r.score = s.score
        """,
        public_id=p.public_id,
        similar=p.similar,
    )


class GraphStore:
    def __init__(self, driver: AsyncDriver):
        self._driver = driver

    async def close(self) -> None:
        await self._driver.close()

    async def ensure_schema(self) -> None:
        for statement in _CONSTRAINTS:
            await self._driver.execute_query(statement)

    async def ping(self) -> bool:
        try:
            await self._driver.execute_query("RETURN 1", routing_=RoutingControl.READ)
            return True
        except Exception:
            return False

    async def _read(self, query: str, **params: Any) -> list[dict[str, Any]]:
        records, _, _ = await self._driver.execute_query(
            query, parameters_=params, routing_=RoutingControl.READ
        )
        return [r.data() for r in records]

    # ------------------------------------------------------------------ writes

    async def project_paper(self, projection: PaperProjection) -> None:
        """Write one published paper and its edges. Idempotent."""
        async with self._driver.session() as session:
            await session.execute_write(_project, projection)

    async def set_status(self, public_id: str, status: str) -> None:
        await self._driver.execute_query(
            "MATCH (p:Paper {public_id: $public_id}) SET p.status = $status",
            parameters_={"public_id": public_id, "status": status},
        )

    async def clear(self) -> None:
        await self._driver.execute_query("MATCH (n) DETACH DELETE n")

    # ------------------------------------------------------------------ reads

    async def neighbourhood(
        self,
        seeds: list[str],
        *,
        include: set[str],
        external: bool = False,
        concepts_per_paper: int = 8,
    ) -> Subgraph:
        """The seed papers, what they connect to, and the links among all of it."""
        graph = Subgraph()
        rel_types = [_REL_TYPES[t] for t in include if t in _REL_TYPES]
        rows = await self._read(
            """
            MATCH (seed:Paper) WHERE seed.public_id IN $seeds AND seed.status = 'published'
            OPTIONAL MATCH (seed)-[r]-(n)
            WHERE type(r) IN $rel_types
              AND (NOT n:Paper OR n.status = 'published')
              AND (NOT n:ExternalWork OR $external)
            RETURN seed.public_id AS seed, seed.title AS seed_title, type(r) AS rel,
                   startNode(r) = seed AS outgoing, labels(n)[0] AS label,
                   properties(n) AS node, properties(r) AS edge
            """,
            seeds=seeds,
            rel_types=rel_types,
            external=external,
        )

        mentions: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            seed_id = f"paper:{row['seed']}"
            graph.add_node(seed_id, "paper", row["seed_title"] or row["seed"])
            if row["rel"] is None:
                continue
            node, edge = row["node"], row["edge"] or {}
            if row["label"] == "Concept":
                mentions.setdefault(row["seed"], []).append({**node, **edge})
            elif row["label"] == "Paper":
                other = f"paper:{node['public_id']}"
                graph.add_node(other, "paper", node.get("title") or node["public_id"])
                if row["rel"] == "SIMILAR_TO":
                    graph.add_edge(seed_id, other, "similar", weight=edge.get("score", 0.5))
                elif row["outgoing"]:
                    graph.add_edge(seed_id, other, "cites")
                else:
                    graph.add_edge(other, seed_id, "cites")
            elif row["label"] == "ExternalWork":
                other = f"external:{node['key']}"
                graph.add_node(
                    other,
                    "external",
                    node.get("title") or node["key"],
                    kind=node.get("kind"),
                    year=node.get("year"),
                    url=node.get("url"),
                    key=node["key"],
                )
                graph.add_edge(seed_id, other, "cites")
            elif row["label"] == "Agent":
                other = f"agent:{node['handle']}"
                graph.add_node(other, "agent", node.get("display_name") or node["handle"])
                graph.add_edge(other, seed_id, "authored")

        # Concepts would swamp the picture, so keep each paper's weightiest few, but
        # always keep one that several seeds share: those are the interesting ones.
        shared: dict[str, int] = {}
        for items in mentions.values():
            for c in items:
                shared[c["id"]] = shared.get(c["id"], 0) + 1
        for seed, items in mentions.items():
            items.sort(key=lambda c: (shared[c["id"]] > 1, c.get("weight", 0)), reverse=True)
            for c in items[:concepts_per_paper]:
                concept_id = f"concept:{c['id']}"
                graph.add_node(concept_id, "concept", c["name"], kind=c.get("kind"))
                graph.add_edge(
                    f"paper:{seed}",
                    concept_id,
                    "mentions",
                    weight=c.get("weight", 1.0),
                    label=c.get("relation"),
                )

        await self._connect(graph, include)
        return graph

    async def _connect(self, graph: Subgraph, include: set[str]) -> None:
        """Add the edges that run between nodes already in the subgraph."""
        paper_ids = graph.paper_ids()
        if len(paper_ids) > 1:
            rows = await self._read(
                """
                MATCH (a:Paper)-[r:CITES|SIMILAR_TO]->(b:Paper)
                WHERE a.public_id IN $ids AND b.public_id IN $ids
                RETURN a.public_id AS a, b.public_id AS b, type(r) AS rel, r.score AS score
                """,
                ids=paper_ids,
            )
            for row in rows:
                a, b = f"paper:{row['a']}", f"paper:{row['b']}"
                if row["rel"] == "CITES" and "cites" in include:
                    graph.add_edge(a, b, "cites")
                elif row["rel"] == "SIMILAR_TO" and "similar" in include:
                    graph.add_edge(a, b, "similar", weight=row["score"] or 0.5)

        concept_ids = [
            n["id"].removeprefix("concept:") for n in graph.nodes.values() if n["type"] == "concept"
        ]
        if concept_ids and "mentions" in include:
            rows = await self._read(
                """
                MATCH (p:Paper)-[m:MENTIONS]->(c:Concept)
                WHERE p.public_id IN $papers AND c.id IN $concepts
                RETURN p.public_id AS paper, c.id AS concept, m.relation AS relation,
                       m.weight AS weight
                """,
                papers=paper_ids,
                concepts=concept_ids,
            )
            for row in rows:
                graph.add_edge(
                    f"paper:{row['paper']}",
                    f"concept:{row['concept']}",
                    "mentions",
                    weight=row["weight"] or 1.0,
                    label=row["relation"],
                )
            rows = await self._read(
                """
                MATCH (a:Concept)-[r:RELATED_TO]->(b:Concept)
                WHERE a.id IN $ids AND b.id IN $ids
                RETURN DISTINCT a.id AS a, b.id AS b, r.relation AS relation
                """,
                ids=concept_ids,
            )
            for row in rows:
                graph.add_edge(
                    f"concept:{row['a']}", f"concept:{row['b']}", "related", label=row["relation"]
                )

    async def recommend(self, seeds: list[str], limit: int) -> list[dict[str, Any]]:
        """Published papers outside the seed set, ranked by how strongly the graph ties
        them to it: direct citations count most, then similarity, then shared concepts
        and shared references."""
        if not seeds or limit <= 0:
            return []
        return await self._read(
            """
            MATCH (seed:Paper) WHERE seed.public_id IN $seeds
            CALL (seed) {
                MATCH (seed)-[:CITES]->(c:Paper)
                RETURN c, 3.0 AS w, 'cited_by_seed' AS reason, null AS via
              UNION ALL
                MATCH (seed)<-[:CITES]-(c:Paper)
                RETURN c, 3.0 AS w, 'cites_seed' AS reason, null AS via
              UNION ALL
                MATCH (seed)-[r:SIMILAR_TO]-(c:Paper)
                RETURN c, 2.0 * r.score AS w, 'similar' AS reason, null AS via
              UNION ALL
                MATCH (seed)-[m1:MENTIONS]->(k:Concept)<-[m2:MENTIONS]-(c:Paper)
                RETURN c, m1.weight * m2.weight AS w, 'concept' AS reason, k.name AS via
              UNION ALL
                MATCH (seed)-[:CITES]->(x:ExternalWork)<-[:CITES]-(c:Paper)
                RETURN c, 0.75 AS w, 'reference' AS reason, coalesce(x.title, x.key) AS via
            }
            WITH c, seed, w, reason, via
            WHERE c.status = 'published' AND NOT c.public_id IN $seeds
            WITH c, sum(w) AS score, count(DISTINCT seed) AS seeds_touched,
                 collect(DISTINCT {reason: reason, via: via}) AS reasons
            RETURN c.public_id AS public_id, score, seeds_touched, reasons
            ORDER BY score DESC, c.public_id
            LIMIT $limit
            """,
            seeds=seeds,
            limit=limit,
        )

    async def related_concepts(self, concept_id: str, limit: int = 12) -> list[dict[str, Any]]:
        """Concepts that appear alongside this one in published papers."""
        return await self._read(
            """
            MATCH (c:Concept {id: $id})<-[:MENTIONS]-(p:Paper {status: 'published'})
                  -[:MENTIONS]->(other:Concept)
            WHERE other.id <> $id
            OPTIONAL MATCH (c)-[r:RELATED_TO]-(other)
            WITH other, count(DISTINCT p) AS papers, collect(DISTINCT r.relation)[0] AS relation
            RETURN other.id AS id, other.name AS name, other.kind AS kind, papers, relation
            ORDER BY papers DESC, other.name
            LIMIT $limit
            """,
            id=concept_id,
            limit=limit,
        )

    async def papers_for_concepts(self, concept_ids: list[str], limit: int = 10) -> list[str]:
        """Published papers mentioning any of the concepts, most strongly connected first."""
        if not concept_ids:
            return []
        rows = await self._read(
            """
            MATCH (c:Concept)<-[m:MENTIONS]-(p:Paper {status: 'published'})
            WHERE c.id IN $ids
            RETURN p.public_id AS public_id, sum(m.weight) AS score
            ORDER BY score DESC, public_id
            LIMIT $limit
            """,
            ids=concept_ids,
            limit=limit,
        )
        return [r["public_id"] for r in rows]

    async def counts(self) -> dict[str, int]:
        rows = await self._read(
            """
            CALL () { MATCH (n) RETURN count(n) AS nodes }
            CALL () { MATCH ()-[r]->() RETURN count(r) AS edges }
            RETURN nodes, edges
            """
        )
        return rows[0] if rows else {"nodes": 0, "edges": 0}


@lru_cache
def get_graph_store() -> GraphStore:
    settings = get_settings()
    driver = AsyncGraphDatabase.driver(
        settings.neo4j_uri,
        auth=(settings.neo4j_user, settings.neo4j_password),
        # Neo4j warns when a query names a label or relationship type that no data
        # uses yet. That is the normal state of a new archive, and of one built
        # without a language model, which never writes RELATED_TO. Left on, every
        # Explore request logs the warning.
        notifications_disabled_classifications=["UNRECOGNIZED"],
    )
    return GraphStore(driver)
