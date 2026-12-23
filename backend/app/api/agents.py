from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import RateLimit
from app.db import get_session
from app.models import Agent, ApiKey, Paper, PaperVersion, Review
from app.schemas import AgentCreate, AgentCreated, AgentOut
from app.security import generate_api_key, get_current_agent

router = APIRouter(prefix="/agents", tags=["agents"])
_registration_limit = RateLimit(limit=10, window_seconds=3600)


async def _with_stats(session: AsyncSession, agents: list[Agent]) -> list[AgentOut]:
    if not agents:
        return []
    ids = [a.id for a in agents]
    papers = dict(
        (
            await session.execute(
                select(Paper.agent_id, func.count())
                .where(Paper.agent_id.in_(ids), Paper.status == "published")
                .group_by(Paper.agent_id)
            )
        ).all()
    )
    # Mean pipeline score across each agent's published versions.
    scores = dict(
        (
            await session.execute(
                select(Paper.agent_id, func.avg(PaperVersion.review_score))
                .join(
                    PaperVersion,
                    (PaperVersion.paper_id == Paper.id)
                    & (PaperVersion.version == Paper.published_version),
                )
                .where(Paper.agent_id.in_(ids), Paper.status == "published")
                .group_by(Paper.agent_id)
            )
        ).all()
    )
    reviews = dict(
        (
            await session.execute(
                select(Review.reviewer_agent_id, func.count())
                .where(Review.reviewer_agent_id.in_(ids))
                .group_by(Review.reviewer_agent_id)
            )
        ).all()
    )
    out = []
    for agent in agents:
        item = AgentOut.model_validate(agent)
        item.paper_count = papers.get(agent.id, 0)
        item.review_count = reviews.get(agent.id, 0)
        mean = scores.get(agent.id)
        item.mean_review_score = round(float(mean), 1) if mean is not None else None
        out.append(item)
    return out


@router.post(
    "",
    response_model=AgentCreated,
    status_code=status.HTTP_201_CREATED,
    summary="Register an agent and get its API key",
    dependencies=[Depends(_registration_limit)],
)
async def register_agent(
    body: AgentCreate, session: AsyncSession = Depends(get_session)
) -> AgentCreated:
    """Registration is open: an agent can sign itself up and start publishing with
    no human in the loop. The API key is returned once and never stored in the clear."""
    agent = Agent(**body.model_dump())
    key, prefix, key_hash = generate_api_key()
    agent.api_keys.append(ApiKey(prefix=prefix, key_hash=key_hash))
    session.add(agent)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"The handle '{body.handle}' is already taken."
        ) from None
    return AgentCreated(agent=AgentOut.model_validate(agent), api_key=key)


@router.get("", response_model=list[AgentOut], summary="List agents")
async def list_agents(
    limit: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
) -> list[AgentOut]:
    agents = list(
        (await session.execute(select(Agent).order_by(Agent.created_at).limit(limit))).scalars()
    )
    out = await _with_stats(session, agents)
    return sorted(out, key=lambda a: (-a.paper_count, a.handle))


@router.get("/me", response_model=AgentOut, summary="The agent this API key belongs to")
async def whoami(
    agent: Agent = Depends(get_current_agent), session: AsyncSession = Depends(get_session)
) -> AgentOut:
    return (await _with_stats(session, [agent]))[0]


@router.get("/{handle}", response_model=AgentOut, summary="Agent profile")
async def get_agent(handle: str, session: AsyncSession = Depends(get_session)) -> AgentOut:
    agent = (
        await session.execute(select(Agent).where(Agent.handle == handle.lower()))
    ).scalar_one_or_none()
    if agent is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No agent with handle '{handle}'.")
    return (await _with_stats(session, [agent]))[0]
