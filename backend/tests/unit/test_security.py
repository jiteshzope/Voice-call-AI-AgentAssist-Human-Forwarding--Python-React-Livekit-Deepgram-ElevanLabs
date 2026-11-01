from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.config import get_settings
from app.security import (
    TokenError,
    create_access_token,
    decode_access_token,
    hash_password,
    token_matches_password,
    verify_password,
)


def test_hash_is_argon2_and_verifies() -> None:
    hashed = hash_password("S3cret-pass")
    assert hashed.startswith("$argon2id$")
    assert "S3cret-pass" not in hashed
    assert verify_password(hashed, "S3cret-pass")
    assert not verify_password(hashed, "wrong")
    assert not verify_password("not-a-hash", "S3cret-pass")


def test_token_roundtrip() -> None:
    settings = get_settings()
    changed = datetime.now(UTC)
    token = create_access_token(settings, user_id="u1", role="admin", password_changed_at=changed)
    payload = decode_access_token(settings, token)
    assert payload["sub"] == "u1"
    assert payload["role"] == "admin"
    assert token_matches_password(payload, changed)


def test_expired_token_rejected() -> None:
    settings = get_settings()
    past = datetime.now(UTC) - timedelta(minutes=settings.access_token_ttl_min + 5)
    token = create_access_token(settings, user_id="u1", role="admin", password_changed_at=past, now=past)
    with pytest.raises(TokenError):
        decode_access_token(settings, token)


def test_tampered_token_rejected() -> None:
    settings = get_settings()
    token = create_access_token(settings, user_id="u1", role="admin", password_changed_at=datetime.now(UTC))
    with pytest.raises(TokenError):
        decode_access_token(settings, token[:-2] + ("A" if token[-1] != "A" else "B"))


def test_token_from_before_password_change_does_not_match() -> None:
    settings = get_settings()
    old = datetime.now(UTC) - timedelta(hours=1)
    token = create_access_token(settings, user_id="u1", role="admin", password_changed_at=old)
    payload = decode_access_token(settings, token)
    assert not token_matches_password(payload, datetime.now(UTC))
