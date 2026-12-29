"""Add sync cooldown timestamps, rolling session flags, and PostgreSQL event poster storage.

Revision ID: 0004_sync_sessions_posters
Revises: 0003_sync_runs
Create Date: 2026-12-29 21:30:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0004_sync_sessions_posters"
down_revision = "0003_sync_runs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("students", sa.Column("last_successful_sync_at", sa.Text(), nullable=True))
    op.add_column("students", sa.Column("last_manual_sync_at", sa.Text(), nullable=True))
    op.add_column("students", sa.Column("last_failed_sync_at", sa.Text(), nullable=True))

    # Backfill last_successful_sync_at for existing students whose last sync succeeded cleanly
    op.execute(
        """
        UPDATE students
        SET last_successful_sync_at = last_synced_at
        WHERE last_synced_at IS NOT NULL
          AND last_successful_sync_at IS NULL
          AND COALESCE(last_sync_status, 'ok') = 'ok'
        """
    )

    op.add_column(
        "sessions",
        sa.Column("login_sync_pending", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "sessions",
        sa.Column("password_invalidated", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("sessions", sa.Column("last_seen_at", sa.Text(), nullable=True))
    op.execute(
        """
        UPDATE sessions
        SET last_seen_at = created_at
        WHERE last_seen_at IS NULL
        """
    )

    op.add_column("events", sa.Column("poster_bytes", sa.LargeBinary(), nullable=True))


def downgrade() -> None:
    op.drop_column("events", "poster_bytes")
    op.drop_column("sessions", "last_seen_at")
    op.drop_column("sessions", "password_invalidated")
    op.drop_column("sessions", "login_sync_pending")
    op.drop_column("students", "last_failed_sync_at")
    op.drop_column("students", "last_manual_sync_at")
    op.drop_column("students", "last_successful_sync_at")
