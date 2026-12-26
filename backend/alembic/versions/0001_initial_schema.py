"""Initial CampusOS PostgreSQL schema and seeded reference data.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-26 00:00:00
"""

from __future__ import annotations

from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "departments",
        sa.Column("code", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("is_seeded", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("merged_into", sa.Text(), sa.ForeignKey("departments.code"), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
    )

    op.create_table(
        "students",
        sa.Column("roll_number", sa.Text(), primary_key=True),
        sa.Column("full_name", sa.Text(), nullable=True),
        sa.Column("programme", sa.Text(), nullable=True),
        sa.Column("batch", sa.Text(), nullable=True),
        sa.Column("department_code", sa.Text(), nullable=True),
        sa.Column("joining_year", sa.Integer(), nullable=True),
        sa.Column("current_semester", sa.Integer(), nullable=True),
        sa.Column("year_of_study", sa.Integer(), nullable=True),
        sa.Column("photo_bytes", sa.LargeBinary(), nullable=True),
        sa.Column("photo_content_type", sa.Text(), nullable=True),
        sa.Column("last_synced_at", sa.Text(), nullable=True),
        sa.Column("last_sync_status", sa.Text(), nullable=True),
        sa.Column("last_sync_error", sa.Text(), nullable=True),
        sa.Column("last_sync_attempted_at", sa.Text(), nullable=True),
        sa.Column("privacy_consent_version", sa.Text(), nullable=True),
        sa.Column("privacy_consented_at", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
    )

    op.create_table(
        "sessions",
        sa.Column("token_hash", sa.Text(), primary_key=True),
        sa.Column(
            "roll_number",
            sa.Text(),
            sa.ForeignKey("students.roll_number", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("remember_me", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("encrypted_password", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.Text(), nullable=False),
    )
    op.create_index("idx_sessions_roll", "sessions", ["roll_number"])
    op.create_index("idx_sessions_expires", "sessions", ["expires_at"])

    op.create_table(
        "dataset_snapshots",
        sa.Column(
            "roll_number",
            sa.Text(),
            sa.ForeignKey("students.roll_number", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("dataset_key", sa.Text(), primary_key=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("fetched_at", sa.Text(), nullable=False),
    )

    op.create_table(
        "attendance_history",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "roll_number",
            sa.Text(),
            sa.ForeignKey("students.roll_number", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("recorded_at", sa.Text(), nullable=False),
        sa.Column("updated_up_to", sa.Text(), nullable=True),
        sa.Column("overall_percentage", sa.Float(), nullable=False),
        sa.Column("overall_with_exemption_percentage", sa.Float(), nullable=False),
        sa.Column("total_hours", sa.Integer(), nullable=False),
        sa.Column("present_hours", sa.Integer(), nullable=False),
        sa.Column("exemption_hours", sa.Integer(), nullable=False),
        sa.Column("absent_hours", sa.Integer(), nullable=False),
        sa.Column("courses_json", sa.Text(), nullable=False),
    )
    op.create_index("idx_att_hist_roll", "attendance_history", ["roll_number", "recorded_at"])

    op.create_table(
        "attendance_simulations",
        sa.Column(
            "roll_number",
            sa.Text(),
            sa.ForeignKey("students.roll_number", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("date_key", sa.Text(), primary_key=True),
        sa.Column("period", sa.Integer(), primary_key=True),
        sa.Column("course_code", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
    )

    op.create_table(
        "simulation_history",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "roll_number",
            sa.Text(),
            sa.ForeignKey("students.roll_number", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("detail_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
    )
    op.create_index("idx_sim_hist_roll", "simulation_history", ["roll_number", "created_at"])

    op.create_table(
        "user_settings",
        sa.Column(
            "roll_number",
            sa.Text(),
            sa.ForeignKey("students.roll_number", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("settings_json", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
    )

    op.create_table(
        "academic_term_settings",
        sa.Column("term_key", sa.Text(), primary_key=True),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("ca_pattern", sa.Text(), nullable=False),
        sa.Column("updated_by", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.CheckConstraint("ca_pattern IN ('2ca', '3ca')", name="ck_academic_term_ca_pattern"),
    )

    op.create_table(
        "admin_users",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("username", sa.Text(), unique=True, nullable=False),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.Column("last_login_at", sa.Text(), nullable=True),
        sa.CheckConstraint("role IN ('admin', 'super_admin')", name="ck_admin_users_role"),
    )

    op.create_table(
        "admin_sessions",
        sa.Column("token_hash", sa.Text(), primary_key=True),
        sa.Column(
            "admin_id",
            sa.Integer(),
            sa.ForeignKey("admin_users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.Text(), nullable=False),
    )
    op.create_index("idx_admin_sessions_admin", "admin_sessions", ["admin_id"])
    op.create_index("idx_admin_sessions_expires", "admin_sessions", ["expires_at"])

    op.create_table(
        "audit_logs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("actor_id", sa.Integer(), sa.ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("actor_username", sa.Text(), nullable=False),
        sa.Column("actor_role", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("entity_type", sa.Text(), nullable=False),
        sa.Column("entity_id", sa.Text(), nullable=True),
        sa.Column("details_json", sa.Text(), nullable=False),
        sa.Column("ip_address", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
    )
    op.create_index("idx_audit_logs_created", "audit_logs", ["created_at"])

    op.create_table(
        "events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("event_date", sa.Text(), nullable=False),
        sa.Column("event_time", sa.Text(), nullable=False),
        sa.Column("venue", sa.Text(), nullable=True),
        sa.Column("registration_url", sa.Text(), nullable=True),
        sa.Column("poster_filename", sa.Text(), nullable=True),
        sa.Column("poster_content_type", sa.Text(), nullable=True),
        sa.Column("audience_open_to_all", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("audience_departments_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("audience_years_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("updated_by", sa.Integer(), sa.ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
    )
    op.create_index("idx_events_date", "events", ["event_date", "event_time"])

    op.create_table(
        "holiday_overrides",
        sa.Column("date", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("effect_type", sa.Text(), nullable=True),
        sa.Column("is_hidden", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("updated_by", sa.Integer(), sa.ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
    )

    op.create_table(
        "department_sync_content",
        sa.Column("department_key", sa.Text(), primary_key=True),
        sa.Column("department_name", sa.Text(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=True),
        sa.Column("generated_at", sa.Text(), nullable=False),
    )

    # Seed canonical baseline departments and academic terms
    now = datetime.now(timezone.utc).isoformat()
    op.bulk_insert(
        sa.table(
            "departments",
            sa.column("code", sa.Text),
            sa.column("name", sa.Text),
            sa.column("is_seeded", sa.Integer),
            sa.column("merged_into", sa.Text),
            sa.column("created_at", sa.Text),
            sa.column("updated_at", sa.Text),
        ),
        [
            {
                "code": "Z",
                "name": "Computer Science and Engineering",
                "is_seeded": 1,
                "merged_into": None,
                "created_at": now,
                "updated_at": now,
            },
            {
                "code": "L",
                "name": "Electronics and Communication Engineering",
                "is_seeded": 1,
                "merged_into": None,
                "created_at": now,
                "updated_at": now,
            },
        ],
    )
    op.bulk_insert(
        sa.table(
            "academic_term_settings",
            sa.column("term_key", sa.Text),
            sa.column("label", sa.Text),
            sa.column("ca_pattern", sa.Text),
            sa.column("updated_by", sa.Text),
            sa.column("created_at", sa.Text),
            sa.column("updated_at", sa.Text),
        ),
        [
            {"term_key": "2025-odd", "label": "2025-26 Odd Semester", "ca_pattern": "2ca", "updated_by": "system", "created_at": now, "updated_at": now},
            {"term_key": "2025-even", "label": "2025-26 Even Semester", "ca_pattern": "2ca", "updated_by": "system", "created_at": now, "updated_at": now},
            {"term_key": "2026-odd", "label": "2026-27 Odd Semester", "ca_pattern": "2ca", "updated_by": "system", "created_at": now, "updated_at": now},
            {"term_key": "2026-even", "label": "2026-27 Even Semester", "ca_pattern": "3ca", "updated_by": "system", "created_at": now, "updated_at": now},
            {"term_key": "2027-odd", "label": "2027-28 Odd Semester", "ca_pattern": "3ca", "updated_by": "system", "created_at": now, "updated_at": now},
            {"term_key": "2027-even", "label": "2027-28 Even Semester", "ca_pattern": "3ca", "updated_by": "system", "created_at": now, "updated_at": now},
        ],
    )


def downgrade() -> None:
    for tbl in (
        "department_sync_content",
        "holiday_overrides",
        "events",
        "audit_logs",
        "admin_sessions",
        "admin_users",
        "academic_term_settings",
        "user_settings",
        "simulation_history",
        "attendance_simulations",
        "attendance_history",
        "dataset_snapshots",
        "sessions",
        "students",
        "departments",
    ):
        op.drop_table(tbl)
