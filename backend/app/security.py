"""Password hashing (Argon2id) and JWT access tokens."""

from __future__ import annotations

import hmac
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.config import Settings

_hasher = PasswordHasher()
JWT_ALGORITHM = "HS256"


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def create_access_token(
    settings: Settings, *, user_id: str, role: str, password_changed_at: datetime, now: datetime | None = None
) -> str:
    now = now or datetime.now(UTC)
    payload: dict[str, Any] = {
        "sub": user_id,
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=settings.access_token_ttl_min)).timestamp()),
        # Binds the token to the current password: changing the password invalidates older tokens.
        "pwd_at": password_changed_at.timestamp(),
    }
    return jwt.encode(payload, settings.secret("jwt_secret"), algorithm=JWT_ALGORITHM)


class TokenError(Exception):
    pass


def decode_access_token(settings: Settings, token: str) -> dict[str, Any]:
    try:
        return jwt.decode(
            token,
            settings.secret("jwt_secret"),
            algorithms=[JWT_ALGORITHM],
            options={"require": ["sub", "role", "exp", "iat", "pwd_at"]},
        )
    except jwt.PyJWTError as exc:
        raise TokenError(str(exc)) from exc


def token_matches_password(payload: dict[str, Any], password_changed_at: datetime) -> bool:
    return abs(float(payload["pwd_at"]) - password_changed_at.timestamp()) < 0.001


def constant_time_equals(a: str | None, b: str | None) -> bool:
    if a is None or b is None:
        return False
    return hmac.compare_digest(a.encode(), b.encode())
