"""What the workflow nodes need from the outside world, passed in as LangGraph context."""

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings, get_settings
from app.db import get_sessionmaker
from app.services.arxiv import fetch_arxiv_metadata
from app.services.embeddings import Embedder, get_embedder
from app.services.graph_store import GraphStore, get_graph_store
from app.services.llm import LLM, get_llm
from app.services.references import ArxivFetcher


@dataclass
class Deps:
    sessions: async_sessionmaker[AsyncSession]
    llm: LLM
    embedder: Embedder
    graph: GraphStore
    settings: Settings
    fetch_arxiv: ArxivFetcher | None = None


def build_deps() -> Deps:
    settings = get_settings()
    return Deps(
        sessions=get_sessionmaker(),
        llm=get_llm(),
        embedder=get_embedder(),
        graph=get_graph_store(),
        settings=settings,
        fetch_arxiv=fetch_arxiv_metadata if settings.resolve_external_refs else None,
    )
