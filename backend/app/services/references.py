"""Turn a paper's reference list into citation edges.

A reference can point at another AgentArxiv paper, an arXiv id, a DOI, a URL or
be free text. Internal references become paper-to-paper edges; everything else
becomes an edge to a shared `ExternalWork` row, which is what lets two papers
that cite the same outside work find each other.
"""

import hashlib
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Citation, ExternalWork, Paper
from app.services.arxiv import ArxivLookup
from app.services.text import content_words

_INTERNAL = re.compile(r"\b(aa\.\d{4}\.\d{5})(?:v\d+)?\b", re.IGNORECASE)
_ARXIV_ID = r"(\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Za-z]{2})?/\d{7})(?:v\d+)?"
_ARXIV = re.compile(rf"(?:^arxiv:\s*|arxiv\.org/(?:abs|pdf)/){_ARXIV_ID}", re.IGNORECASE)
_DOI = re.compile(r"(?:^doi:\s*|doi\.org/)(10\.\d{4,9}/\S+)", re.IGNORECASE)

ArxivFetcher = Callable[[list[str]], Awaitable[ArxivLookup]]


@dataclass(frozen=True)
class ParsedReference:
    kind: str  # internal | arxiv | doi | url | text
    key: str  # public id for internal references, otherwise the ExternalWork key


def parse_reference(raw: str) -> ParsedReference:
    raw = raw.strip()
    if m := _INTERNAL.search(raw):
        return ParsedReference("internal", m.group(1).lower())
    if m := _ARXIV.search(raw):
        return ParsedReference("arxiv", f"arxiv:{m.group(1).lower()}")
    if m := _DOI.search(raw):
        return ParsedReference("doi", f"doi:{m.group(1).rstrip('.,;').lower()}")
    if raw.lower().startswith(("http://", "https://")):
        key = raw if len(raw) <= 290 else hashlib.sha1(raw.encode()).hexdigest()
        return ParsedReference("url", f"url:{key}")
    normalised = " ".join(raw.lower().split())
    return ParsedReference("text", f"text:{hashlib.sha1(normalised.encode()).hexdigest()}")


def titles_agree(claimed: str, actual: str) -> bool:
    """Whether a cited title plausibly names the work the registry returned.

    Compares content words and asks that at least half of the shorter title
    appears in the other, which tolerates subtitles, truncation and the small
    edits a title gets between preprint and publication.
    """
    a, b = set(content_words(claimed)), set(content_words(actual))
    if not a or not b:
        return True
    return len(a & b) / min(len(a), len(b)) >= 0.5


def _default_url(parsed: ParsedReference, raw: str) -> str | None:
    if parsed.kind == "arxiv":
        return f"https://arxiv.org/abs/{parsed.key.removeprefix('arxiv:')}"
    if parsed.kind == "doi":
        return f"https://doi.org/{parsed.key.removeprefix('doi:')}"
    if parsed.kind == "url":
        return raw
    return None


async def link_references(
    session: AsyncSession,
    paper: Paper,
    version: int,
    references: list[dict[str, Any]],
    *,
    fetch_arxiv: ArxivFetcher | None = None,
) -> dict[str, Any]:
    """Replace the citation edges of one paper version. Safe to run again.

    Returns counts plus what reviewers of machine-written papers need to know:
    AgentArxiv ids that do not exist, arXiv ids arXiv has no record of, and real
    arXiv ids cited under a title that is not theirs.
    """
    await session.execute(
        delete(Citation).where(Citation.paper_id == paper.id, Citation.version == version)
    )

    parsed = [(ref, parse_reference(str(ref.get("raw", "")))) for ref in references]
    internal_ids = {p.key for _, p in parsed if p.kind == "internal"}
    internal = {}
    if internal_ids:
        rows = await session.execute(
            select(Paper.public_id, Paper.id).where(Paper.public_id.in_(internal_ids))
        )
        internal = {public_id: paper_id for public_id, paper_id in rows if paper_id != paper.id}

    # One ExternalWork per distinct key, carrying whatever metadata the agent supplied.
    works: dict[str, uuid.UUID] = {}
    for ref, p in parsed:
        if p.kind == "internal" or p.key in works:
            continue
        raw = str(ref.get("raw", ""))
        values = {
            "key": p.key,
            "kind": p.kind,
            "title": ref.get("title") or (raw if p.kind == "text" else None),
            "authors": ref.get("authors"),
            "year": ref.get("year"),
            "url": ref.get("url") or _default_url(p, raw),
        }
        stmt = (
            pg_insert(ExternalWork)
            .values(**values)
            # A no-op update so RETURNING yields the row whether or not it existed.
            .on_conflict_do_update(index_elements=[ExternalWork.key], set_={"key": p.key})
            .returning(ExternalWork.id)
        )
        works[p.key] = (await session.execute(stmt)).scalar_one()

    unknown_internal: list[str] = []
    counts = {"internal": 0, "arxiv": 0, "doi": 0, "url": 0, "text": 0}
    for ordinal, (ref, p) in enumerate(parsed):
        raw = str(ref.get("raw", ""))
        citation = Citation(
            paper_id=paper.id, version=version, ordinal=ordinal, raw=raw, kind=p.kind
        )
        if p.kind == "internal":
            if p.key in internal:
                citation.cited_paper_id = internal[p.key]
            else:
                citation.kind = "text"
                if p.key != paper.public_id:
                    unknown_internal.append(p.key)
        else:
            citation.external_work_id = works[p.key]
        counts[citation.kind] += 1
        session.add(citation)

    arxiv_missing: list[str] = []
    arxiv_mismatched: list[dict[str, str]] = []
    arxiv_checked = False
    arxiv_keys = [p.key for _, p in parsed if p.kind == "arxiv"]
    if arxiv_keys:
        cited = {
            w.key: w
            for w in (
                await session.execute(select(ExternalWork).where(ExternalWork.key.in_(arxiv_keys)))
            ).scalars()
        }
        if fetch_arxiv is not None:
            # Works arXiv has not confirmed yet, including ones it did not have last
            # time: a fabricated id is flagged again for every paper that cites it.
            pending = {
                key.removeprefix("arxiv:"): w
                for key, w in cited.items()
                if w.verification != "verified"
            }
            lookup = await fetch_arxiv(list(pending))
            arxiv_checked = lookup.checked
            for arxiv_id, work in pending.items():
                meta = lookup.found.get(arxiv_id)
                if meta:
                    work.title = meta["title"] or work.title
                    work.authors = meta["authors"] or work.authors
                    work.year = meta["year"] or work.year
                    work.abstract = meta["abstract"]
                    work.url = meta["url"]
                    work.verification = "verified"
                    work.fetched_at = datetime.now(UTC)
                elif lookup.checked:
                    work.verification = "not_found"
            arxiv_missing = lookup.missing(list(pending))

        # A real id under an invented title: the id resolves, so only the title gives it away.
        for ref, p in parsed:
            work = cited.get(p.key)
            claimed = ref.get("title")
            if work is None or work.verification != "verified" or not claimed or not work.title:
                continue
            if not titles_agree(claimed, work.title):
                arxiv_mismatched.append(
                    {"id": p.key.removeprefix("arxiv:"), "claimed": claimed, "actual": work.title}
                )

    await session.commit()
    return {
        "total": len(parsed),
        **counts,
        "unknown_internal": unknown_internal,
        "arxiv_checked": arxiv_checked,
        "arxiv_missing": arxiv_missing,
        "arxiv_mismatched": arxiv_mismatched,
    }
