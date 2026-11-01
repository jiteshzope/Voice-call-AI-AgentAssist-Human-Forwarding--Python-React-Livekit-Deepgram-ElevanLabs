"""Shared FastAPI dependencies: settings, DB session, Redis, current user and role guards."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import get_session
from app.models.identity import User, UserRole
from app.security import TokenError, constant_time_equals, decode_access_token, token_matches_password

_bearer = HTTPBearer(auto_error=False)


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def get_redis(request: Request) -> Redis:
    return request.app.state.redis


SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
SessionDep = Annotated[AsyncSession, Depends(get_session)]
RedisDep = Annotated[Redis, Depends(get_redis)]

_UNAUTHENTICATED = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Not authenticated",
    headers={"WWW-Authenticate": "Bearer"},
)


async def get_current_user(
    settings: SettingsDep,
    session: SessionDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _UNAUTHENTICATED
    try:
        payload = decode_access_token(settings, credentials.credentials)
        user_id = uuid.UUID(payload["sub"])
    except (TokenError, ValueError):
        raise _UNAUTHENTICATED from None
    user = await session.get(User, user_id)
    if user is None or not user.is_active or not token_matches_password(payload, user.password_changed_at):
        raise _UNAUTHENTICATED
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_role(*roles: UserRole) -> Callable[..., User]:
    async def dependency(user: CurrentUser) -> User:
        if user.role not in roles:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
        return user

    return dependency


AdminUser = Annotated[User, Depends(require_role(UserRole.admin))]
BusinessUser = Annotated[User, Depends(require_role(UserRole.business))]
ReceptionistUser = Annotated[User, Depends(require_role(UserRole.receptionist))]


async def require_internal_token(request: Request, settings: SettingsDep) -> None:
    """Service-to-service auth for the voice worker and other internal callers."""
    if not constant_time_equals(request.headers.get("X-Internal-Token"), settings.secret("internal_api_token")):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid internal token")
