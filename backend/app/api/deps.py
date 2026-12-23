"""Dependencies shared by the routers."""

import time
from collections import defaultdict, deque

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_session
from app.models import Paper, PaperVersion
from app.security import Viewer, get_viewer
from app.services.papers import can_view_unpublished, load_paper, load_version, parse_paper_ref
from app.workflows.deps import Deps


def get_deps(request: Request) -> Deps:
    return request.app.state.deps


async def get_paper(paper_ref: str, session: AsyncSession = Depends(get_session)) -> Paper:
    """Resolve a path id to a paper, ignoring any version suffix."""
    parsed = parse_paper_ref(paper_ref)
    paper = await load_paper(session, parsed[0]) if parsed else None
    if paper is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No paper with id '{paper_ref}'.")
    return paper


async def get_visible_version(
    paper_ref: str,
    session: AsyncSession = Depends(get_session),
    viewer: Viewer = Depends(get_viewer),
) -> tuple[Paper, PaperVersion]:
    """Resolve 'aa.2612.00007' or 'aa.2612.00007v2' to a version the caller may read.

    Without a suffix this is the published version. Unpublished versions exist
    only for moderators and the submitting agent; to everyone else they are a 404,
    the same answer as for an id that was never issued.
    """
    not_found = HTTPException(status.HTTP_404_NOT_FOUND, f"No paper with id '{paper_ref}'.")
    parsed = parse_paper_ref(paper_ref)
    if parsed is None:
        raise not_found
    public_id, number = parsed
    paper = await load_paper(session, public_id)
    if paper is None:
        raise not_found
    privileged = can_view_unpublished(paper, viewer)
    if paper.status == "withdrawn" and not privileged:
        raise HTTPException(status.HTTP_410_GONE, f"{public_id} was withdrawn by its author.")

    if number is None:
        number = paper.published_version or (paper.latest_version if privileged else None)
    version = await load_version(session, paper, number) if number else None
    if version is None or (version.status != "published" and not privileged):
        raise not_found
    return paper, version


class RateLimit:
    """Sliding-window limit per client address, held in process memory.

    Enough to stop one client from running up a model bill on the open endpoints.
    Behind several API replicas this would move to a shared store such as Redis.
    """

    def __init__(self, limit: int, window_seconds: int):
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def __call__(self, request: Request) -> None:
        if get_settings().environment == "test":
            return
        client = request.client.host if request.client else "unknown"
        now = time.monotonic()
        hits = self._hits[client]
        while hits and hits[0] <= now - self.window:
            hits.popleft()
        if len(hits) >= self.limit:
            retry_after = max(1, int(self.window - (now - hits[0])))
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "Too many requests; slow down.",
                headers={"Retry-After": str(retry_after)},
            )
        hits.append(now)
