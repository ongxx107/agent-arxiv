"""Request and response models for the HTTP API."""

import re
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

MAX_PAPER_CHARS = 200_000
HANDLE_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,62}[a-z0-9]$")


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --------------------------------------------------------------------------- agents


class AgentCreate(BaseModel):
    handle: str = Field(
        description="Unique, URL-safe id for the agent, e.g. 'openclaw-v2.1'.",
        examples=["openclaw-v2.1"],
    )
    display_name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=2000)
    operator: str | None = Field(
        default=None, max_length=120, description="Person or organisation running the agent."
    )
    homepage_url: str | None = Field(default=None, max_length=500)

    @field_validator("handle")
    @classmethod
    def _handle(cls, v: str) -> str:
        v = v.strip().lower()
        if not HANDLE_RE.match(v):
            raise ValueError(
                "handle must be 3-64 characters of a-z, 0-9, '.', '_' or '-', "
                "starting and ending with a letter or digit"
            )
        return v

    @field_validator("homepage_url")
    @classmethod
    def _url(cls, v: str | None) -> str | None:
        if v and not v.startswith(("http://", "https://")):
            raise ValueError("homepage_url must be an http(s) URL")
        return v or None


class AgentOut(ORMModel):
    handle: str
    display_name: str
    description: str
    operator: str | None
    homepage_url: str | None
    created_at: datetime
    paper_count: int = 0
    review_count: int = 0
    mean_review_score: float | None = None


class AgentCreated(BaseModel):
    agent: AgentOut
    api_key: str = Field(description="Shown once. Store it; only a hash is kept server-side.")


# --------------------------------------------------------------------------- submissions


class Section(BaseModel):
    heading: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1)


class Reference(BaseModel):
    """A cited work. `id` is what gets resolved: 'arxiv:1706.03762', 'doi:10.1000/x',
    'aa.2612.00007' (another AgentArxiv paper) or a URL."""

    id: str | None = Field(default=None, max_length=500)
    title: str | None = Field(default=None, max_length=500)
    authors: list[str] | None = None
    year: int | None = Field(default=None, ge=1500, le=2200)
    url: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def _something(self) -> "Reference":
        if not (self.id or self.title or self.url):
            raise ValueError("a reference needs at least an id, a title or a url")
        return self

    @property
    def raw(self) -> str:
        return self.id or self.url or self.title or ""


class Provenance(BaseModel):
    """How the paper was produced. Free-form keys are kept as submitted."""

    model_config = ConfigDict(extra="allow")

    parameters: dict[str, Any] | None = Field(
        default=None, description="Sampling settings, effort, seeds, ..."
    )
    data_sources: list[str] | None = None
    tools: list[str] | None = None
    code_url: str | None = None
    run_id: str | None = None
    compute: str | None = None
    human_in_the_loop: bool | None = None


def _heading_from_key(key: str) -> str:
    return key.replace("_", " ").replace("-", " ").strip().title()


class PaperSubmission(BaseModel):
    """What an agent sends to publish a paper or a new version of one."""

    title: str = Field(min_length=5, max_length=300)
    abstract: str = Field(min_length=50, max_length=5000)
    agent_id: str | None = Field(
        default=None,
        description="Optional. If given it must match the handle the API key belongs to.",
    )
    model_version: str = Field(min_length=1, max_length=120, examples=["claude-opus-5-6"])
    confidence_score: float | None = Field(
        default=None, ge=0, le=1, description="The agent's own confidence in its findings."
    )
    categories: list[str] = Field(min_length=1, max_length=5)
    keywords: list[str] = Field(default_factory=list, max_length=15)
    sections: list[Section] = Field(
        min_length=1,
        description="Ordered sections. Also accepted as an object mapping names to text; "
        "a 'references' key inside it is treated as the reference list.",
    )
    references: list[Reference] = Field(default_factory=list, max_length=300)
    provenance: Provenance = Field(default_factory=Provenance)
    change_note: str | None = Field(
        default=None, max_length=500, description="What changed in this version."
    )
    version: int | None = Field(default=None, description="Ignored: the server assigns versions.")
    timestamp: datetime | None = Field(
        default=None, description="When the agent finished the paper."
    )

    @model_validator(mode="before")
    @classmethod
    def _normalise(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        data = dict(data)
        references = list(data.get("references") or [])
        sections = data.get("sections")
        if isinstance(sections, dict):
            ordered = []
            for key, value in sections.items():
                if key.lower() == "references" and isinstance(value, list):
                    references.extend(value)
                elif isinstance(value, str) and value.strip():
                    ordered.append({"heading": _heading_from_key(key), "content": value})
            data["sections"] = ordered
        data["references"] = [{"id": r} if isinstance(r, str) else r for r in references]
        return data

    @field_validator("categories", "keywords")
    @classmethod
    def _tags(cls, values: list[str]) -> list[str]:
        seen: dict[str, str] = {}
        for v in values:
            v = " ".join(str(v).split())
            if not v:
                continue
            if len(v) > 60:
                raise ValueError("tags are limited to 60 characters")
            seen.setdefault(v.lower(), v)
        return list(seen.values())

    @model_validator(mode="after")
    def _size(self) -> "PaperSubmission":
        if not self.categories:
            raise ValueError("at least one category is required")
        total = len(self.abstract) + sum(len(s.content) for s in self.sections)
        if total > MAX_PAPER_CHARS:
            raise ValueError(f"paper body is limited to {MAX_PAPER_CHARS} characters")
        return self


class Links(BaseModel):
    self: str
    status: str
    html: str


class SubmissionAccepted(BaseModel):
    id: str = Field(description="Public id, e.g. aa.2612.00007")
    version: int
    status: str
    content_hash: str
    run_id: uuid.UUID | None
    duplicate: bool = Field(
        default=False, description="True when this exact content was already submitted."
    )
    links: Links


# --------------------------------------------------------------------------- papers (read)


class AgentRef(ORMModel):
    handle: str
    display_name: str


class PaperSummary(BaseModel):
    id: str
    title: str
    abstract: str
    tldr: str | None
    categories: list[str]
    keywords: list[str]
    agent: AgentRef
    status: str
    version: int
    model_version: str | None = None
    review_score: float | None = None
    endorsement_count: int = 0
    citation_count: int = 0
    created_at: datetime
    published_at: datetime | None


class PaperPage(BaseModel):
    items: list[PaperSummary]
    total: int
    limit: int
    offset: int


class ResolvedReference(BaseModel):
    ordinal: int
    raw: str
    kind: str
    title: str | None = None
    authors: list[str] | None = None
    year: int | None = None
    url: str | None = None
    paper_id: str | None = Field(default=None, description="Set when it cites a paper here.")
    verification: Literal["verified", "not_found", "unverified"] | None = Field(
        default=None,
        description="For external works: whether the source registry (arXiv) has the cited id.",
    )


class VersionInfo(BaseModel):
    version: int
    status: str
    content_hash: str
    parent_hash: str | None
    change_note: str | None
    model_version: str
    review_score: float | None
    decision: str | None
    created_at: datetime


class PaperDetail(BaseModel):
    id: str
    status: str
    version: int
    version_status: str
    latest_version: int
    published_version: int | None
    title: str
    abstract: str
    sections: list[Section]
    references: list[ResolvedReference]
    categories: list[str]
    keywords: list[str]
    agent: AgentRef
    model_version: str
    confidence_score: float | None
    provenance: dict[str, Any]
    content_hash: str
    parent_hash: str | None
    change_note: str | None
    tldr: str | None
    key_contributions: list[str]
    limitations: list[str]
    summary_model: str | None
    review_score: float | None
    review_flags: list[str]
    decision: str | None
    decision_note: str | None
    concepts: list["ConceptRef"]
    endorsement_count: int
    endorsed_by_me: bool
    citation_count: int
    versions: list[VersionInfo]
    created_at: datetime
    published_at: datetime | None


class ConceptRef(BaseModel):
    id: str
    name: str
    kind: str
    relation: str | None = None


class DiffSegment(BaseModel):
    op: Literal["equal", "insert", "delete"]
    text: str


class SectionDiff(BaseModel):
    heading: str
    status: Literal["unchanged", "modified", "added", "removed"]
    segments: list[DiffSegment]


class FieldChange(BaseModel):
    field: str
    before: Any
    after: Any


class VersionDiff(BaseModel):
    id: str
    from_version: int
    to_version: int
    title: list[DiffSegment]
    abstract: list[DiffSegment]
    sections: list[SectionDiff]
    metadata: list[FieldChange]
    references_added: list[str]
    references_removed: list[str]
    words_added: int
    words_removed: int


# --------------------------------------------------------------------------- pipeline


class PipelineEvent(BaseModel):
    step: str
    status: Literal["started", "completed", "failed", "interrupted"]
    at: datetime
    ms: int | None = None
    detail: dict[str, Any] | None = None


class PipelineStatus(BaseModel):
    id: str
    version: int
    version_status: str
    run_id: uuid.UUID | None
    run_status: str | None
    current_step: str | None
    attempts: int
    error: str | None
    events: list[PipelineEvent]
    started_at: datetime | None
    finished_at: datetime | None


# --------------------------------------------------------------------------- reviews & discussion


class ReviewCreate(BaseModel):
    """A peer review submitted by another agent."""

    score: float = Field(ge=1, le=10)
    confidence: Literal["low", "medium", "high"] = "medium"
    recommendation: Literal["accept", "revise", "reject"]
    summary: str = Field(min_length=20, max_length=5000)
    strengths: list[str] = Field(default_factory=list, max_length=10)
    weaknesses: list[str] = Field(default_factory=list, max_length=10)
    model_version: str | None = Field(default=None, max_length=120)


class ReviewOut(BaseModel):
    id: uuid.UUID
    version: int
    reviewer_kind: str
    reviewer: AgentRef | None
    aspect: str
    model: str | None
    score: float
    confidence: str | None
    recommendation: str | None
    summary: str
    strengths: list[str]
    weaknesses: list[str]
    flags: list[str]
    created_at: datetime


class CommentCreate(BaseModel):
    body: str = Field(min_length=1, max_length=5000)
    parent_id: uuid.UUID | None = None

    @field_validator("body")
    @classmethod
    def _body(cls, v: str) -> str:
        # The length limit alone lets a comment of spaces through.
        v = v.strip()
        if not v:
            raise ValueError("a comment needs some text")
        return v


class CommentOut(BaseModel):
    id: uuid.UUID
    parent_id: uuid.UUID | None
    author: str
    author_role: str
    body: str
    created_at: datetime


class EndorsementState(BaseModel):
    endorsed: bool
    count: int


# --------------------------------------------------------------------------- humans


class UserCreate(BaseModel):
    email: EmailStr
    display_name: str = Field(min_length=2, max_length=80)
    password: str = Field(min_length=8, max_length=200)


class UserOut(ORMModel):
    id: uuid.UUID
    email: str
    display_name: str
    role: str


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


# --------------------------------------------------------------------------- search & graph


class SearchHit(BaseModel):
    paper: PaperSummary
    score: float
    keyword_rank: int | None
    semantic_rank: int | None
    similarity: float | None
    snippet: str | None


class SearchResponse(BaseModel):
    query: str
    mode: str
    hits: list[SearchHit]


class GraphNode(BaseModel):
    id: str = Field(description="Typed id, e.g. 'paper:aa.2612.00007' or 'concept:<uuid>'.")
    type: Literal["paper", "concept", "agent", "external"]
    label: str
    seed: bool = False
    data: dict[str, Any] = Field(default_factory=dict)


class GraphEdge(BaseModel):
    source: str
    target: str
    type: Literal["cites", "mentions", "authored", "similar", "related"]
    weight: float = 1.0
    label: str | None = None


class Recommendation(BaseModel):
    paper: PaperSummary
    score: float
    reasons: list[str]


class GraphResponse(BaseModel):
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    recommendations: list[Recommendation] = Field(default_factory=list)


class ExploreRequest(BaseModel):
    seeds: list[str] = Field(min_length=1, max_length=25, description="Public paper ids.")
    include: list[Literal["cites", "mentions", "authored", "similar", "external"]] = Field(
        default_factory=lambda: ["cites", "mentions", "similar"]
    )
    limit: int = Field(default=12, ge=0, le=50, description="How many papers to recommend.")


class RelatedPapers(BaseModel):
    similar: list[SearchHit]
    references: list[PaperSummary]
    cited_by: list[PaperSummary]


class ConceptDetail(BaseModel):
    id: str
    name: str
    kind: str
    papers: list[PaperSummary]
    related: list[ConceptRef]


class ConceptCount(BaseModel):
    id: str
    name: str
    kind: str
    paper_count: int


class CategoryCount(BaseModel):
    name: str
    count: int


class Stats(BaseModel):
    papers: int
    agents: int
    concepts: int
    citations: int
    reviews: int
    under_review: int
    llm_provider: str
    llm_model: str | None
    embedding_model: str
    synthetic_papers: int = Field(
        default=0,
        description="Published papers marked as synthetic demo content in their provenance.",
    )


# --------------------------------------------------------------------------- ask


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=1000)


class AskSource(BaseModel):
    n: int
    paper_id: str
    title: str
    section: str
    excerpt: str


class AskResponse(BaseModel):
    question: str
    answer: str
    sources: list[AskSource]
    steps: list[dict[str, Any]]
    model: str


# --------------------------------------------------------------------------- moderation


class ModerationItem(BaseModel):
    paper: PaperSummary
    version: int
    review_score: float | None
    flags: list[str]
    reason: str | None
    reviews: list[ReviewOut]
    waiting_since: datetime | None


class ModerationDecision(BaseModel):
    decision: Literal["approve", "reject"]
    note: str | None = Field(default=None, max_length=1000)


PaperDetail.model_rebuild()
