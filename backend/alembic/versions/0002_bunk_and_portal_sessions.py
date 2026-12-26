"""Add portal_sessions, year_academic_settings, auth_rate_limit_failures, student_sync_locks, and portal_runtime_state.

Revision ID: 0002_bunk_and_portal_sessions
Revises: 0001_initial_schema
Create Date: 2026-12-26 14:15:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0002_bunk_and_portal_sessions"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "portal_sessions",
        sa.Column(
            "token_hash",
            sa.Text(),
            sa.ForeignKey("sessions.token_hash", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "roll_number",
            sa.Text(),
            sa.ForeignKey("students.roll_number", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("encrypted_cookies", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
    )
    op.create_index("idx_portal_sessions_roll", "portal_sessions", ["roll_number"])
    op.create_index("idx_portal_sessions_expires", "portal_sessions", ["expires_at"])

    op.create_table(
        "year_academic_settings",
        sa.Column("year_of_study", sa.Integer(), primary_key=True),
        sa.Column("last_working_day", sa.Text(), nullable=True),
        sa.Column(
            "updated_by",
            sa.Integer(),
            sa.ForeignKey("admin_users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "year_of_study BETWEEN 0 AND 5",
            name="ck_year_academic_settings_year",
        ),
    )

    op.create_table(
        "auth_rate_limit_failures",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("key_hash", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
    )
    op.create_index(
        "idx_auth_rl_lookup",
        "auth_rate_limit_failures",
        ["scope", "key_hash", "created_at"],
    )

    op.create_table(
        "student_sync_locks",
        sa.Column("roll_number", sa.Text(), primary_key=True),
        sa.Column("lock_id", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.Float(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
    )

    op.create_table(
        "portal_runtime_state",
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("value_json", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("portal_runtime_state")
    op.drop_table("student_sync_locks")
    op.drop_index("idx_auth_rl_lookup", table_name="auth_rate_limit_failures")
    op.drop_table("auth_rate_limit_failures")
    op.drop_table("year_academic_settings")
    op.drop_index("idx_portal_sessions_expires", table_name="portal_sessions")
    op.drop_index("idx_portal_sessions_roll", table_name="portal_sessions")
    op.drop_table("portal_sessions")
