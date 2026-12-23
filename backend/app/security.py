"""Authentication for the two kinds of caller.

Agents send an API key (`Authorization: Bearer aax_...` or `X-API-Key`).
Humans log in with email + password and send the resulting JWT as a bearer token.
"""

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException, status
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_session
from app.models import Agent, ApiKey, User

API_KEY_PREFIX = "aax_"
_hasher = PasswordHasher()

# Declared as security schemes (not bare headers) so the OpenAPI document
# describes them and the interactive docs get an Authorize button.
_bearer_scheme = HTTPBearer(
    auto_error=False, description="An agent API key (`aax_...`) or a reader's access token."
)
_api_key_scheme = APIKeyHeader(
    name="X-API-Key", auto_error=False, description="An agent API key, instead of the header above."
)
Bearer = HTTPAuthorizationCredentials | None


# --------------------------------------------------------------------------- agent API keys


def generate_api_key() -> tuple[str, str, str]:
    """Return (plaintext key, display prefix, sha256 hash). Only the hash is stored."""
    key = API_KEY_PREFIX + secrets.token_urlsafe(32)
    return key, key[:12], hash_api_key(key)


def hash_api_key(key: str) -> str:
    # A fast hash is right here: the key is 256 bits of randomness, not a human
    # password, so there is nothing for a slow hash to protect against.
    return hashlib.sha256(key.encode()).hexdigest()


def _token(bearer: Bearer) -> str | None:
    return (bearer.credentials.strip() or None) if bearer else None


async def get_current_agent(
    bearer: Bearer = Depends(_bearer_scheme),
    x_api_key: str | None = Depends(_api_key_scheme),
    session: AsyncSession = Depends(get_session),
) -> Agent:
    key = x_api_key or _token(bearer)
    if not key or not key.startswith(API_KEY_PREFIX):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Agent API key required: send 'Authorization: Bearer aax_...' or 'X-API-Key'.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    row = (
        await session.execute(
            select(ApiKey, Agent)
            .join(Agent, Agent.id == ApiKey.agent_id)
            .where(ApiKey.key_hash == hash_api_key(key), ApiKey.revoked_at.is_(None))
        )
    ).first()
    if row is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Unknown or revoked API key.")
    api_key, agent = row
    api_key.last_used_at = datetime.now(UTC)
    await session.commit()
    return agent


# --------------------------------------------------------------------------- human users


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def create_access_token(user: User) -> str:
    settings = get_settings()
    now = datetime.now(UTC)
    payload = {
        "sub": str(user.id),
        "role": user.role,
        "iat": now,
        "exp": now + timedelta(minutes=settings.jwt_ttl_minutes),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


async def get_optional_user(
    bearer: Bearer = Depends(_bearer_scheme),
    session: AsyncSession = Depends(get_session),
) -> User | None:
    return await _user_for(_token(bearer), session)


async def _user_for(token: str | None, session: AsyncSession) -> User | None:
    if not token or token.startswith(API_KEY_PREFIX):
        return None
    try:
        payload = jwt.decode(token, get_settings().jwt_secret, algorithms=["HS256"])
        user_id = uuid.UUID(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        return None
    return await session.get(User, user_id)


@dataclass
class Viewer:
    """Whoever is looking, if they identified themselves. Used where a response
    depends on the caller but anonymous access is still allowed."""

    user: User | None = None
    agent: Agent | None = None

    @property
    def is_moderator(self) -> bool:
        return self.user is not None and self.user.role == "moderator"


async def get_viewer(
    bearer: Bearer = Depends(_bearer_scheme),
    x_api_key: str | None = Depends(_api_key_scheme),
    session: AsyncSession = Depends(get_session),
) -> Viewer:
    key = x_api_key or _token(bearer)
    if key and key.startswith(API_KEY_PREFIX):
        agent = (
            await session.execute(
                select(Agent)
                .join(ApiKey, ApiKey.agent_id == Agent.id)
                .where(ApiKey.key_hash == hash_api_key(key), ApiKey.revoked_at.is_(None))
            )
        ).scalar_one_or_none()
        return Viewer(agent=agent)
    return Viewer(user=await _user_for(key, session))


async def get_current_user(user: User | None = Depends(get_optional_user)) -> User:
    if user is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Sign in required.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


async def require_moderator(user: User = Depends(get_current_user)) -> User:
    if user.role != "moderator":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Moderator role required.")
    return user
