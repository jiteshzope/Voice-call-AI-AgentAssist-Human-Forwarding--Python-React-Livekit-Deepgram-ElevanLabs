"""Set a user's password directly in the database, e.g. to replace the seeded demo passwords before going public.

    uv run python -m app.scripts.set_password owner@mueller-haustechnik.demo --neon

Prompts for the new password (never echoed or printed); when stdin is not a terminal the first line of stdin is used.
`--neon` targets NEON_DATABASE_URL (secrets.txt key POSTGRESS_DB_CONNECTION_STRING) instead of DATABASE_URL.
Tokens issued to that user before the change stop working.
"""

from __future__ import annotations

import argparse
import getpass
import sys

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import create_sync_engine_for
from app.models.identity import User
from app.security import hash_password
from app.validation import validate_password_strength


def set_password(session: Session, email: str, password: str) -> bool:
    """Returns False when no user has that email. Raises ValueError for a weak password."""
    validate_password_strength(password)
    user = session.scalar(sa.select(User).where(User.email == email.strip().lower()))
    if user is None:
        return False
    user.password_hash = hash_password(password)
    user.password_changed_at = sa.func.now()
    session.commit()
    return True


def _read_password() -> str:
    if not sys.stdin.isatty():
        return sys.stdin.readline().rstrip("\r\n")
    first = getpass.getpass("New password: ")
    if getpass.getpass("Repeat it: ") != first:
        raise SystemExit("Passwords do not match")
    return first


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("email")
    parser.add_argument("--neon", action="store_true", help="use NEON_DATABASE_URL instead of DATABASE_URL")
    args = parser.parse_args()

    settings = get_settings()
    if args.neon:
        url = settings.secret("neon_database_url")
        if not url:
            print("NEON_DATABASE_URL (or POSTGRESS_DB_CONNECTION_STRING in secrets.txt) is not set", file=sys.stderr)
            return 1
        settings = Settings(database_url=url, db_pooler_mode="transaction")

    password = _read_password()
    engine = create_sync_engine_for(settings)
    try:
        with Session(engine) as session:
            if not set_password(session, args.email, password):
                print(f"No user with email {args.email}", file=sys.stderr)
                return 1
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    print(f"Password updated for {args.email}; their existing sessions are signed out.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
