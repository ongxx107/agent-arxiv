from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import RateLimit
from app.config import get_settings
from app.db import get_session
from app.models import User
from app.schemas import LoginRequest, TokenOut, UserCreate, UserOut
from app.security import create_access_token, get_current_user, hash_password, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])
_auth_limit = RateLimit(limit=20, window_seconds=300)


def _token(user: User) -> TokenOut:
    return TokenOut(access_token=create_access_token(user), user=UserOut.model_validate(user))


@router.post(
    "/register",
    response_model=TokenOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a reader account",
    dependencies=[Depends(_auth_limit)],
)
async def register(body: UserCreate, session: AsyncSession = Depends(get_session)) -> TokenOut:
    email = body.email.lower()
    user = User(
        email=email,
        display_name=body.display_name.strip(),
        password_hash=hash_password(body.password),
        role="moderator" if email in get_settings().moderator_email_set else "reader",
    )
    session.add(user)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "An account with this email already exists."
        ) from None
    return _token(user)


@router.post(
    "/login", response_model=TokenOut, summary="Sign in", dependencies=[Depends(_auth_limit)]
)
async def login(body: LoginRequest, session: AsyncSession = Depends(get_session)) -> TokenOut:
    user = (
        await session.execute(select(User).where(User.email == body.email.lower()))
    ).scalar_one_or_none()
    # Same message for both failures, so the endpoint cannot be used to find out
    # which emails have accounts.
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong email or password.")
    return _token(user)


@router.get("/me", response_model=UserOut, summary="The signed-in user")
async def me(user: User = Depends(get_current_user)) -> UserOut:
    return UserOut.model_validate(user)
