"""Add sync_runs table for disconnect-resilient sync tracking and server-restart recovery.

Revision ID: 0003_sync_runs
Revises: 0002_bunk_and_portal_sessions
Create Date: 2026-12-26 23:00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0003_sync_runs"
down_revision = "0002_bunk_and_portal_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sync_runs",
        sa.Column("run_id", sa.Text(), primary_key=True),
        sa.Column(
            "roll_number",
            sa.Text(),
            sa.ForeignKey("students.roll_number", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("worker_id", sa.Text(), nullable=False),
        sa.Column("target_steps_json", sa.Text(), nullable=False),
        sa.Column("steps_json", sa.Text(), nullable=False),
        sa.Column("failed_steps_json", sa.Text(), nullable=False),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("pruned_simulations_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("started_at", sa.Text(), nullable=False),
        sa.Column("heartbeat_at", sa.Float(), nullable=False),
        sa.Column("finished_at", sa.Text(), nullable=True),
    )
    op.create_index("idx_sync_runs_roll_started", "sync_runs", ["roll_number", "started_at"])
    op.create_index("idx_sync_runs_status_hb", "sync_runs", ["status", "heartbeat_at"])


def downgrade() -> None:
    op.drop_index("idx_sync_runs_status_hb", table_name="sync_runs")
    op.drop_index("idx_sync_runs_roll_started", table_name="sync_runs")
    op.drop_table("sync_runs")
