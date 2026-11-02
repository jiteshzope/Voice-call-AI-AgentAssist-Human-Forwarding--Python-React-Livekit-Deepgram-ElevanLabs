"""Prepare the hosted Neon database: extensions, migrations, optional demo data, and a pooled-connection check.

    uv run python -m app.scripts.neon_setup [--seed]

Reads NEON_DATABASE_URL (secrets.txt key POSTGRESS_DB_CONNECTION_STRING). Schema changes run over Neon's *direct*
endpoint (the `-pooler` host swapped for the direct one); the app itself should use the pooled URL with
DB_POOLER_MODE=transaction. Credentials are never printed.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import sqlalchemy as sa

from app.config import Settings, get_settings, to_sync_database_url
from app.db import create_engine_for, create_sync_engine_for

BACKEND_DIR = Path(__file__).resolve().parents[2]
REQUIRED_EXTENSIONS = ("vector", "btree_gist")


def direct_url(url: str) -> str:
    """Neon's pooled host is `ep-…-pooler.<region>…`; the direct endpoint is the same host without `-pooler`."""
    parts = urlsplit(url)
    return urlunsplit(parts._replace(netloc=parts.netloc.replace("-pooler.", ".", 1)))


def _host(url: str) -> str:
    return urlsplit(url).hostname or "?"


def _run(cmd: list[str], database_url: str) -> None:
    env = {**os.environ, "DATABASE_URL": database_url, "DB_POOLER_MODE": "session"}
    subprocess.run(cmd, cwd=BACKEND_DIR, env=env, check=True)


async def _check_async_pooled(pooled: str) -> int:
    engine = create_engine_for(Settings(database_url=pooled, db_pooler_mode="transaction"))
    try:
        async with engine.connect() as conn:
            return (await conn.execute(sa.text("select count(*) from users"))).scalar_one()
    finally:
        await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seed", action="store_true", help="also create the demo accounts, business and slots")
    args = parser.parse_args()

    pooled = get_settings().secret("neon_database_url")
    if not pooled:
        print("NEON_DATABASE_URL (or POSTGRESS_DB_CONNECTION_STRING in secrets.txt) is not set", file=sys.stderr)
        return 1
    direct = direct_url(pooled)
    print(f"pooled host: {_host(pooled)}\ndirect host: {_host(direct)}")

    engine = sa.create_engine(to_sync_database_url(direct), pool_pre_ping=True)
    with engine.connect() as conn:
        print("server:", conn.execute(sa.text("select version()")).scalar_one().split(",")[0])
        available = dict(
            conn.execute(
                sa.text("select name, default_version from pg_available_extensions where name = any(:names)"),
                {"names": list(REQUIRED_EXTENSIONS)},
            ).all()
        )
    missing = [e for e in REQUIRED_EXTENSIONS if e not in available]
    if missing:
        print(f"extensions not available on this server: {missing}", file=sys.stderr)
        return 1
    print("available extensions:", available)

    print("running migrations (alembic upgrade head) over the direct endpoint…", flush=True)
    _run([sys.executable, "-m", "alembic", "upgrade", "head"], direct)
    if args.seed:
        print("seeding demo data…", flush=True)
        _run([sys.executable, "-m", "app.scripts.seed", "--with-slots"], direct)

    with engine.connect() as conn:
        installed = dict(
            conn.execute(
                sa.text("select extname, extversion from pg_extension where extname = any(:names)"),
                {"names": list(REQUIRED_EXTENSIONS)},
            ).all()
        )
        revision = conn.execute(sa.text("select version_num from alembic_version")).scalar_one()
        tables = conn.execute(
            sa.text("select tablename from pg_tables where schemaname = 'public' order by tablename")
        ).scalars().all()
        indexes = conn.execute(
            sa.text("select indexname from pg_indexes where indexname in "
                    "('ix_document_chunks_embedding_hnsw', 'ix_document_chunks_tsv')")
        ).scalars().all()
    engine.dispose()
    print("installed extensions:", installed)
    print("schema revision:", revision)
    print(f"tables ({len(tables)}):", ", ".join(tables))
    print("vector/full-text indexes:", ", ".join(sorted(indexes)))

    # The app's runtime path: pooled URL in transaction mode, both drivers.
    sync_engine = create_sync_engine_for(Settings(database_url=pooled, db_pooler_mode="transaction"))
    with sync_engine.connect() as conn:
        for _ in range(8):  # more than psycopg's default prepare threshold
            sync_users = conn.execute(sa.text("select count(*) from users")).scalar_one()
    sync_engine.dispose()
    async_users = asyncio.run(_check_async_pooled(pooled))
    print(f"pooled checks: psycopg users={sync_users}, asyncpg users={async_users}")
    ok = set(REQUIRED_EXTENSIONS) <= set(installed) and len(indexes) == 2
    print("NEON READY" if ok else "NEON NOT READY")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
