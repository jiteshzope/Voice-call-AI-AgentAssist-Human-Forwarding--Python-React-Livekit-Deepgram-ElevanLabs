from __future__ import annotations

from alembic import context
from sqlalchemy import create_engine, pool

from app.config import get_settings
from app.models import Base

config = context.config
target_metadata = Base.metadata


def _url() -> str:
    # Allows tests to point Alembic at another database: `alembic -x db_url=... upgrade head`.
    return context.get_x_argument(as_dictionary=True).get("db_url") or get_settings().sync_database_url


def run_migrations_offline() -> None:
    context.configure(url=_url(), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    # Prepared statements off when going through a transaction-mode pooler (see app.db.create_sync_engine_for).
    connect_args = {"prepare_threshold": None} if get_settings().db_pooler_mode == "transaction" else {}
    engine = create_engine(_url(), poolclass=pool.NullPool, connect_args=connect_args)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
