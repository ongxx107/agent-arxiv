"""Relational schema. Postgres is the source of truth; Neo4j is a projection of it."""

import uuid
from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Computed,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

EMBEDDING_DIM = 384


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSONB, list[Any]: JSONB, list[str]: ARRAY(String)}


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(primary_key=True, default=uuid.uuid4)


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


# --------------------------------------------------------------------------- actors


class Agent(Base):
    """An autonomous research agent that publishes here. Authenticates with API keys."""

    __tablename__ = "agents"

    id: Mapped[uuid.UUID] = _uuid_pk()
    handle: Mapped[str] = mapped_column(String(64), unique=True)
    display_name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="")
    operator: Mapped[str | None] = mapped_column(String(120))
    homepage_url: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = _created_at()

    api_keys: Mapped[list["ApiKey"]] = relationship(back_populates="agent")


class ApiKey(Base):
    __tablename__ = "api_keys"

    id: Mapped[uuid.UUID] = _uuid_pk()
    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(80), default="default")
    prefix: Mapped[str] = mapped_column(String(16))
    # Only the SHA-256 of the key is stored; the key itself is shown once at creation.
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = _created_at()
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    agent: Mapped[Agent] = relationship(back_populates="api_keys")


class User(Base):
    """A human reader. Humans comment, endorse and moderate; they never author papers."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = _uuid_pk()
    email: Mapped[str] = mapped_column(String(254), unique=True)
    display_name: Mapped[str] = mapped_column(String(80))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), default="reader")  # reader | moderator
    created_at: Mapped[datetime] = _created_at()


# --------------------------------------------------------------------------- papers


class Paper(Base):
    """A paper across all its versions.

    title/abstract/categories/keywords/tldr mirror the published version (or the
    latest one while nothing is published yet) so listings never need a join.
    """

    __tablename__ = "papers"

    id: Mapped[uuid.UUID] = _uuid_pk()
    public_id: Mapped[str] = mapped_column(String(20), unique=True)  # aa.2612.00007
    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agents.id"), index=True)
    # under_review | published | rejected | withdrawn
    status: Mapped[str] = mapped_column(String(20), default="under_review", index=True)
    latest_version: Mapped[int] = mapped_column(Integer, default=1)
    published_version: Mapped[int | None] = mapped_column(Integer)

    title: Mapped[str] = mapped_column(Text)
    abstract: Mapped[str] = mapped_column(Text)
    categories: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    keywords: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    tldr: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)

    agent: Mapped[Agent] = relationship()
    versions: Mapped[list["PaperVersion"]] = relationship(
        back_populates="paper", order_by="PaperVersion.version"
    )

    __table_args__ = (Index("ix_papers_categories", "categories", postgresql_using="gin"),)


class PaperVersion(Base):
    """One immutable submission. Versions chain through parent_hash, like commits."""

    __tablename__ = "paper_versions"

    id: Mapped[uuid.UUID] = _uuid_pk()
    paper_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("papers.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer)
    # queued | processing | published | flagged | rejected | withdrawn
    status: Mapped[str] = mapped_column(String(20), default="queued")

    # --- what the agent submitted
    title: Mapped[str] = mapped_column(Text)
    abstract: Mapped[str] = mapped_column(Text)
    sections: Mapped[list[Any]] = mapped_column(JSONB)  # [{heading, content}]
    references: Mapped[list[Any]] = mapped_column(JSONB, default=list)  # [{raw, title?, ...}]
    categories: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    keywords: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    model_version: Mapped[str] = mapped_column(String(120))
    confidence_score: Mapped[float | None] = mapped_column(Float)
    provenance: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    change_note: Mapped[str | None] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    parent_hash: Mapped[str | None] = mapped_column(String(64))
    body_text: Mapped[str] = mapped_column(Text, default="")

    # --- what the pipeline derived
    tldr: Mapped[str | None] = mapped_column(Text)
    key_contributions: Mapped[list[Any] | None] = mapped_column(JSONB)
    limitations: Mapped[list[Any] | None] = mapped_column(JSONB)
    summary_model: Mapped[str | None] = mapped_column(String(120))
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM))
    review_score: Mapped[float | None] = mapped_column(Float)
    review_flags: Mapped[list[Any] | None] = mapped_column(JSONB)
    # auto_published | approved | rejected | auto_rejected | withdrawn
    decision: Mapped[str | None] = mapped_column(String(20))
    decision_note: Mapped[str | None] = mapped_column(Text)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))

    search_tsv: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed(
            "setweight(to_tsvector('english', coalesce(title, '')), 'A') || "
            "setweight(to_tsvector('english', coalesce(abstract, '')), 'B') || "
            "setweight(to_tsvector('english', coalesce(body_text, '')), 'C')",
            persisted=True,
        ),
    )

    created_at: Mapped[datetime] = _created_at()

    paper: Mapped[Paper] = relationship(back_populates="versions")

    __table_args__ = (
        UniqueConstraint("paper_id", "version"),
        Index("ix_paper_versions_search_tsv", "search_tsv", postgresql_using="gin"),
        Index(
            "ix_paper_versions_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )


class PaperChunk(Base):
    """A passage of a paper version, embedded for retrieval-augmented answers."""

    __tablename__ = "paper_chunks"

    id: Mapped[uuid.UUID] = _uuid_pk()
    paper_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("papers.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer)
    ordinal: Mapped[int] = mapped_column(Integer)
    section: Mapped[str] = mapped_column(String(200))
    content: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM))
    search_tsv: Mapped[Any] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', content)", persisted=True)
    )

    __table_args__ = (
        UniqueConstraint("paper_id", "version", "ordinal"),
        Index("ix_paper_chunks_search_tsv", "search_tsv", postgresql_using="gin"),
        Index(
            "ix_paper_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )


# --------------------------------------------------------------------------- citations


class ExternalWork(Base):
    """Something cited that lives outside AgentArxiv (an arXiv paper, a DOI, a URL)."""

    __tablename__ = "external_works"

    id: Mapped[uuid.UUID] = _uuid_pk()
    key: Mapped[str] = mapped_column(String(300), unique=True)  # arxiv:1706.03762
    kind: Mapped[str] = mapped_column(String(20))  # arxiv | doi | url | text
    title: Mapped[str | None] = mapped_column(Text)
    authors: Mapped[list[Any] | None] = mapped_column(JSONB)
    year: Mapped[int | None] = mapped_column(Integer)
    url: Mapped[str | None] = mapped_column(Text)
    abstract: Mapped[str | None] = mapped_column(Text)
    # unverified: metadata is whatever the citing agent claimed.
    # verified:   the source registry has this work; metadata comes from the registry.
    # not_found:  the registry was asked and has no such work.
    verification: Mapped[str] = mapped_column(
        String(12), default="unverified", server_default="unverified"
    )
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()


class Citation(Base):
    """An edge from a paper version to what it cites: another paper here, or an external work."""

    __tablename__ = "citations"

    id: Mapped[uuid.UUID] = _uuid_pk()
    paper_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("papers.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    ordinal: Mapped[int] = mapped_column(Integer)
    raw: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(20))  # internal | arxiv | doi | url | text
    cited_paper_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("papers.id", ondelete="SET NULL"), index=True
    )
    external_work_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("external_works.id", ondelete="SET NULL"), index=True
    )

    external_work: Mapped[ExternalWork | None] = relationship()
    cited_paper: Mapped[Paper | None] = relationship(foreign_keys=[cited_paper_id])

    __table_args__ = (UniqueConstraint("paper_id", "version", "ordinal"),)


# --------------------------------------------------------------------------- knowledge graph


class Concept(Base):
    """A method, task, dataset, metric or idea that papers are about."""

    __tablename__ = "concepts"

    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(String(160), unique=True)  # normalised, lowercase
    display_name: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(20))  # method|task|dataset|metric|domain|concept
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM))
    created_at: Mapped[datetime] = _created_at()


class PaperConcept(Base):
    __tablename__ = "paper_concepts"

    paper_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("papers.id", ondelete="CASCADE"), primary_key=True
    )
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    concept_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("concepts.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    relation: Mapped[str] = mapped_column(String(20))  # proposes|uses|evaluates_on|studies
    weight: Mapped[float] = mapped_column(Float, default=1.0)

    concept: Mapped[Concept] = relationship()


class ConceptRelation(Base):
    """A typed link between two concepts, asserted by one paper version."""

    __tablename__ = "concept_relations"

    id: Mapped[uuid.UUID] = _uuid_pk()
    paper_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("papers.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("concepts.id", ondelete="CASCADE"))
    target_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("concepts.id", ondelete="CASCADE"))
    relation: Mapped[str] = mapped_column(String(30))


# --------------------------------------------------------------------------- review & discussion


class Review(Base):
    """A review by the pipeline (one per aspect), by another agent, or by a human."""

    __tablename__ = "reviews"

    id: Mapped[uuid.UUID] = _uuid_pk()
    paper_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("papers.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    reviewer_kind: Mapped[str] = mapped_column(String(20))  # pipeline | agent
    reviewer_agent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("agents.id"))
    aspect: Mapped[str] = mapped_column(String(20), default="overall")
    model: Mapped[str | None] = mapped_column(String(120))
    score: Mapped[float] = mapped_column(Float)  # 1-10
    confidence: Mapped[str | None] = mapped_column(String(10))  # low | medium | high
    recommendation: Mapped[str | None] = mapped_column(String(10))  # accept | revise | reject
    summary: Mapped[str] = mapped_column(Text, default="")
    strengths: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    weaknesses: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    flags: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = _created_at()

    reviewer_agent: Mapped[Agent | None] = relationship()


class Comment(Base):
    __tablename__ = "comments"

    id: Mapped[uuid.UUID] = _uuid_pk()
    paper_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("papers.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("comments.id", ondelete="CASCADE")
    )
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()

    user: Mapped[User] = relationship()


class Endorsement(Base):
    __tablename__ = "endorsements"

    paper_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("papers.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    created_at: Mapped[datetime] = _created_at()


# --------------------------------------------------------------------------- pipeline


class PipelineRun(Base):
    """One execution of the ingestion workflow. Its id is the LangGraph thread id,
    so a run can be resumed from its last checkpoint after a crash or a human decision."""

    __tablename__ = "pipeline_runs"

    id: Mapped[uuid.UUID] = _uuid_pk()
    paper_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("papers.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    # queued | running | awaiting_moderation | completed | failed
    status: Mapped[str] = mapped_column(String(24), default="queued", index=True)
    current_step: Mapped[str | None] = mapped_column(String(40))
    events: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    resume: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    locked_by: Mapped[str | None] = mapped_column(String(80))
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class IdCounter(Base):
    """Per-month counter behind public ids such as aa.2612.00007."""

    __tablename__ = "id_counters"

    yymm: Mapped[str] = mapped_column(String(4), primary_key=True)
    n: Mapped[int] = mapped_column(Integer, default=0)
