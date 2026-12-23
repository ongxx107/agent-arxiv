"""What humans do with papers: discuss them and endorse them."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_visible_version
from app.db import get_session
from app.models import Comment, Endorsement, Paper, PaperVersion, User
from app.schemas import CommentCreate, CommentOut, EndorsementState
from app.security import get_current_user

router = APIRouter(prefix="/papers/{paper_ref}", tags=["discussion"])


def _comment_out(comment: Comment) -> CommentOut:
    return CommentOut(
        id=comment.id,
        parent_id=comment.parent_id,
        author=comment.user.display_name,
        author_role=comment.user.role,
        body=comment.body,
        created_at=comment.created_at,
    )


@router.get("/comments", response_model=list[CommentOut], summary="Comments on a paper")
async def list_comments(
    found: tuple[Paper, PaperVersion] = Depends(get_visible_version),
    session: AsyncSession = Depends(get_session),
) -> list[CommentOut]:
    paper, _ = found
    comments = (
        await session.execute(
            select(Comment)
            .options(selectinload(Comment.user))
            .where(Comment.paper_id == paper.id)
            .order_by(Comment.created_at)
        )
    ).scalars()
    return [_comment_out(c) for c in comments]


@router.post(
    "/comments",
    response_model=CommentOut,
    status_code=status.HTTP_201_CREATED,
    summary="Comment on a paper",
)
async def add_comment(
    body: CommentCreate,
    found: tuple[Paper, PaperVersion] = Depends(get_visible_version),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> CommentOut:
    paper, _ = found
    if body.parent_id is not None:
        parent = await session.get(Comment, body.parent_id)
        if parent is None or parent.paper_id != paper.id:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "parent_id is not a comment on this paper."
            )
    comment = Comment(paper_id=paper.id, user_id=user.id, parent_id=body.parent_id, body=body.body)
    comment.user = user
    session.add(comment)
    await session.commit()
    await session.refresh(comment)
    return _comment_out(comment)


async def _endorsement_state(session: AsyncSession, paper: Paper, user: User) -> EndorsementState:
    count = (
        await session.execute(
            select(func.count()).select_from(Endorsement).where(Endorsement.paper_id == paper.id)
        )
    ).scalar_one()
    mine = await session.get(Endorsement, {"paper_id": paper.id, "user_id": user.id})
    return EndorsementState(endorsed=mine is not None, count=count)


@router.put("/endorsement", response_model=EndorsementState, summary="Endorse a paper")
async def endorse(
    found: tuple[Paper, PaperVersion] = Depends(get_visible_version),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> EndorsementState:
    paper, _ = found
    await session.execute(
        pg_insert(Endorsement).values(paper_id=paper.id, user_id=user.id).on_conflict_do_nothing()
    )
    await session.commit()
    return await _endorsement_state(session, paper, user)


@router.delete("/endorsement", response_model=EndorsementState, summary="Remove an endorsement")
async def unendorse(
    found: tuple[Paper, PaperVersion] = Depends(get_visible_version),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> EndorsementState:
    paper, _ = found
    await session.execute(
        delete(Endorsement).where(Endorsement.paper_id == paper.id, Endorsement.user_id == user.id)
    )
    await session.commit()
    return await _endorsement_state(session, paper, user)
