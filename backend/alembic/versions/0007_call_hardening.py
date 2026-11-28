"""call hardening: active-call index, status check, partial outbox index, processing_started_at

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-28 10:00:00
"""

from alembic import op
import sqlalchemy as sa

revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None

CALL_STATES = ("initiated", "ai_active", "offered", "joining", "human_connecting", "human_active", "ended")


def upgrade() -> None:
    # The stale-call reaper scans running calls only; keep that scan cheap however long the call history grows.
    op.create_index(
        "ix_calls_active",
        "calls",
        ["started_at"],
        unique=False,
        postgresql_where=sa.text("status <> 'ended'"),
    )
    op.create_check_constraint(
        op.f("ck_calls_status_known"),
        "calls",
        sa.column("status").in_(CALL_STATES),
    )
    # The dispatcher only ever asks for pending rows; the old two-column index covered every row forever.
    op.drop_index("ix_outbox_pending", table_name="outbox")
    op.create_index(
        "ix_outbox_pending",
        "outbox",
        ["available_at"],
        unique=False,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_index("ix_outbox_dispatched_at", "outbox", ["dispatched_at"], unique=False)
    # Lets the dispatcher detect document versions stuck in "processing" after a killed worker.
    op.add_column("document_versions", sa.Column("processing_started_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("document_versions", "processing_started_at")
    op.drop_index("ix_outbox_dispatched_at", table_name="outbox")
    op.drop_index("ix_outbox_pending", table_name="outbox")
    op.create_index("ix_outbox_pending", "outbox", ["status", "available_at"], unique=False)
    op.drop_constraint("ck_calls_status_known", "calls", type_="check")
    op.drop_index("ix_calls_active", table_name="calls")
