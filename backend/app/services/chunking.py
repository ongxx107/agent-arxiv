"""Split a paper into retrieval passages."""

from dataclasses import dataclass
from typing import Any

from app.services.text import split_sentences

# bge-small truncates at 512 tokens; ~1200 characters stays well inside that
# while keeping a passage long enough to carry one complete idea.
TARGET_CHARS = 1200
OVERLAP_SENTENCES = 1


@dataclass(frozen=True)
class Chunk:
    ordinal: int
    section: str
    content: str

    def embedding_text(self, title: str) -> str:
        """What gets embedded: the passage with its title and section prepended, so a
        passage that says 'the method' still lands near queries naming the method."""
        return f"{title} — {self.section}\n{self.content}"


def _pack(sentences: list[str]) -> list[str]:
    """Greedily pack sentences into passages, repeating the last sentence of each
    passage at the start of the next so a fact split across the boundary survives."""
    passages: list[str] = []
    current: list[str] = []
    size = 0
    for sentence in sentences:
        if current and size + len(sentence) > TARGET_CHARS:
            passages.append(" ".join(current))
            current = current[-OVERLAP_SENTENCES:]
            size = sum(len(s) + 1 for s in current)
        current.append(sentence)
        size += len(sentence) + 1
    if current:
        passages.append(" ".join(current))
    return passages


def chunk_paper(abstract: str, sections: list[dict[str, Any]]) -> list[Chunk]:
    chunks: list[Chunk] = []
    parts = [("Abstract", abstract), *((s["heading"], s["content"]) for s in sections)]
    for heading, content in parts:
        for passage in _pack(split_sentences(content)):
            chunks.append(Chunk(ordinal=len(chunks), section=heading[:200], content=passage))
    return chunks
