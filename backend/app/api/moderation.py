"""The human side of the pipeline's `moderation` step."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_paper
from app.db import get_session
from app.models import Paper, PaperVersion, PipelineRun, User
from app.schemas import ModerationDecision, ModerationItem, PipelineStatus
from app.security import require_moderator
from app.services.papers import reviews_of, summarize_papers

router = APIRouter(prefix="/moderation", tags=["moderation"])


@router.get("/queue", response_model=list[ModerationItem], summary="Papers waiting for a decision")
async def queue(
    _: User = Depends(require_moderator), session: AsyncSession = Depends(get_session)
) -> list[ModerationItem]:
    rows = (
        await session.execute(
            select(PaperVersion, Paper, PipelineRun)
            .join(Paper, Paper.id == PaperVersion.paper_id)
            .join(
                PipelineRun,
                (PipelineRun.paper_id == PaperVersion.paper_id)
                & (PipelineRun.version == PaperVersion.version),
            )
            .where(PaperVersion.status == "flagged", PipelineRun.status == "awaiting_moderation")
            .order_by(PipelineRun.created_at)
        )
    ).all()
    summaries = await summarize_papers(session, [paper for _, paper, _ in rows])
    items = []
    for (version, paper, run), summary in zip(rows, summaries, strict=True):
        # The listing row describes the published version; show what is being judged.
        summary.title, summary.abstract, summary.version = (
            version.title,
            version.abstract,
            version.version,
        )
        waiting = [e["at"] for e in run.events if e.get("status") == "interrupted"]
        items.append(
            ModerationItem(
                paper=summary,
                version=version.version,
                review_score=version.review_score,
                flags=version.review_flags or [],
                reason=version.decision_note,
                reviews=await reviews_of(session, paper, version.version),
                waiting_since=waiting[-1] if waiting else None,
            )
        )
    return items


@router.post(
    "/{paper_ref}/decision",
    response_model=PipelineStatus,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Approve or reject a held paper",
)
async def decide(
    body: ModerationDecision,
    paper: Paper = Depends(get_paper),
    moderator: User = Depends(require_moderator),
    session: AsyncSession = Depends(get_session),
) -> PipelineStatus:
    """Records the decision and puts the paused run back on the queue. A worker
    picks it up and resumes the workflow exactly where it stopped, so the
    decision is applied by the same graph that asked for it."""
    row = (
        await session.execute(
            select(PipelineRun, PaperVersion)
            .join(
                PaperVersion,
                (PaperVersion.paper_id == PipelineRun.paper_id)
                & (PaperVersion.version == PipelineRun.version),
            )
            .where(
                PipelineRun.paper_id == paper.id,
                PipelineRun.status == "awaiting_moderation",
            )
            .order_by(PipelineRun.created_at.desc())
            .limit(1)
            .with_for_update(of=PipelineRun)
        )
    ).first()
    if row is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"{paper.public_id} is not waiting for a moderation decision."
        )
    run, version = row
    run.resume = {
        "decision": body.decision,
        "note": body.note,
        "moderator_id": str(moderator.id),
        "moderator": moderator.display_name,
    }
    run.status = "queued"
    run.attempts = 0
    await session.commit()
    return PipelineStatus(
        id=paper.public_id,
        version=version.version,
        version_status=version.status,
        run_id=run.id,
        run_status=run.status,
        current_step=run.current_step,
        attempts=run.attempts,
        error=run.error,
        events=run.events,
        started_at=run.started_at,
        finished_at=run.finished_at,
    )
