"""SQLAlchemy Core table definitions shared by the Database repository and Alembic migrations."""

from __future__ import annotations

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Table,
    Text,
)

metadata = MetaData()

departments_table = Table(
    "departments",
    metadata,
    Column("code", Text, primary_key=True),
    Column("name", Text, nullable=False),
    Column("is_seeded", Integer, nullable=False, server_default="0"),
    Column("merged_into", Text, ForeignKey("departments.code"), nullable=True),
    Column("created_at", Text, nullable=False),
    Column("updated_at", Text, nullable=False),
)

students_table = Table(
    "students",
    metadata,
    Column("roll_number", Text, primary_key=True),
    Column("full_name", Text, nullable=True),
    Column("programme", Text, nullable=True),
    Column("batch", Text, nullable=True),
    Column("department_code", Text, nullable=True),
    Column("joining_year", Integer, nullable=True),
    Column("current_semester", Integer, nullable=True),
    Column("year_of_study", Integer, nullable=True),
    Column("photo_bytes", LargeBinary, nullable=True),
    Column("photo_content_type", Text, nullable=True),
    Column("last_synced_at", Text, nullable=True),
    Column("last_successful_sync_at", Text, nullable=True),
    Column("last_manual_sync_at", Text, nullable=True),
    Column("last_failed_sync_at", Text, nullable=True),
    Column("last_sync_status", Text, nullable=True),
    Column("last_sync_error", Text, nullable=True),
    Column("last_sync_attempted_at", Text, nullable=True),
    Column("privacy_consent_version", Text, nullable=True),
    Column("privacy_consented_at", Text, nullable=True),
    Column("created_at", Text, nullable=False),
    Column("updated_at", Text, nullable=False),
)

sessions_table = Table(
    "sessions",
    metadata,
    Column("token_hash", Text, primary_key=True),
    Column(
        "roll_number",
        Text,
        ForeignKey("students.roll_number", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("remember_me", Integer, nullable=False, server_default="1"),
    Column("encrypted_password", Text, nullable=True),
    Column("login_sync_pending", Integer, nullable=False, server_default="0"),
    Column("password_invalidated", Integer, nullable=False, server_default="0"),
    Column("last_seen_at", Text, nullable=True),
    Column("created_at", Text, nullable=False),
    Column("expires_at", Text, nullable=False),
)
Index("idx_sessions_roll", sessions_table.c.roll_number)
Index("idx_sessions_expires", sessions_table.c.expires_at)

dataset_snapshots_table = Table(
    "dataset_snapshots",
    metadata,
    Column(
        "roll_number",
        Text,
        ForeignKey("students.roll_number", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("dataset_key", Text, primary_key=True),
    Column("status", Text, nullable=False),
    Column("payload_json", Text, nullable=False),
    Column("message", Text, nullable=True),
    Column("fetched_at", Text, nullable=False),
)

attendance_history_table = Table(
    "attendance_history",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column(
        "roll_number",
        Text,
        ForeignKey("students.roll_number", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("recorded_at", Text, nullable=False),
    Column("updated_up_to", Text, nullable=True),
    Column("overall_percentage", Float, nullable=False),
    Column("overall_with_exemption_percentage", Float, nullable=False),
    Column("total_hours", Integer, nullable=False),
    Column("present_hours", Integer, nullable=False),
    Column("exemption_hours", Integer, nullable=False),
    Column("absent_hours", Integer, nullable=False),
    Column("courses_json", Text, nullable=False),
)
Index("idx_att_hist_roll", attendance_history_table.c.roll_number, attendance_history_table.c.recorded_at)

attendance_simulations_table = Table(
    "attendance_simulations",
    metadata,
    Column(
        "roll_number",
        Text,
        ForeignKey("students.roll_number", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("date_key", Text, primary_key=True),
    Column("period", Integer, primary_key=True),
    Column("course_code", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("updated_at", Text, nullable=False),
)

simulation_history_table = Table(
    "simulation_history",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column(
        "roll_number",
        Text,
        ForeignKey("students.roll_number", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("action", Text, nullable=False),
    Column("detail_json", Text, nullable=False),
    Column("created_at", Text, nullable=False),
)
Index("idx_sim_hist_roll", simulation_history_table.c.roll_number, simulation_history_table.c.created_at)

user_settings_table = Table(
    "user_settings",
    metadata,
    Column(
        "roll_number",
        Text,
        ForeignKey("students.roll_number", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("settings_json", Text, nullable=False),
    Column("updated_at", Text, nullable=False),
)

academic_term_settings_table = Table(
    "academic_term_settings",
    metadata,
    Column("term_key", Text, primary_key=True),
    Column("label", Text, nullable=False),
    Column("ca_pattern", Text, nullable=False),
    Column("updated_by", Text, nullable=True),
    Column("created_at", Text, nullable=False),
    Column("updated_at", Text, nullable=False),
    CheckConstraint("ca_pattern IN ('2ca', '3ca')", name="ck_academic_term_ca_pattern"),
)

admin_users_table = Table(
    "admin_users",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("username", Text, unique=True, nullable=False),
    Column("display_name", Text, nullable=False),
    Column("role", Text, nullable=False),
    Column("password_hash", Text, nullable=False),
    Column("is_active", Integer, nullable=False, server_default="1"),
    Column("created_by", Integer, ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True),
    Column("created_at", Text, nullable=False),
    Column("updated_at", Text, nullable=False),
    Column("last_login_at", Text, nullable=True),
    CheckConstraint("role IN ('admin', 'super_admin')", name="ck_admin_users_role"),
)

admin_sessions_table = Table(
    "admin_sessions",
    metadata,
    Column("token_hash", Text, primary_key=True),
    Column(
        "admin_id",
        Integer,
        ForeignKey("admin_users.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("created_at", Text, nullable=False),
    Column("expires_at", Text, nullable=False),
)
Index("idx_admin_sessions_admin", admin_sessions_table.c.admin_id)
Index("idx_admin_sessions_expires", admin_sessions_table.c.expires_at)

audit_logs_table = Table(
    "audit_logs",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("actor_id", Integer, ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True),
    Column("actor_username", Text, nullable=False),
    Column("actor_role", Text, nullable=False),
    Column("action", Text, nullable=False),
    Column("entity_type", Text, nullable=False),
    Column("entity_id", Text, nullable=True),
    Column("details_json", Text, nullable=False),
    Column("ip_address", Text, nullable=True),
    Column("created_at", Text, nullable=False),
)
Index("idx_audit_logs_created", audit_logs_table.c.created_at)

events_table = Table(
    "events",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("title", Text, nullable=False),
    Column("description", Text, nullable=False),
    Column("event_date", Text, nullable=False),
    Column("event_time", Text, nullable=False),
    Column("venue", Text, nullable=True),
    Column("registration_url", Text, nullable=True),
    Column("poster_filename", Text, nullable=True),
    Column("poster_bytes", LargeBinary, nullable=True),
    Column("poster_content_type", Text, nullable=True),
    Column("audience_open_to_all", Integer, nullable=False, server_default="1"),
    Column("audience_departments_json", Text, nullable=False, server_default="[]"),
    Column("audience_years_json", Text, nullable=False, server_default="[]"),
    Column("created_by", Integer, ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True),
    Column("updated_by", Integer, ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True),
    Column("created_at", Text, nullable=False),
    Column("updated_at", Text, nullable=False),
)
Index("idx_events_date", events_table.c.event_date, events_table.c.event_time)

holiday_overrides_table = Table(
    "holiday_overrides",
    metadata,
    Column("date", Text, primary_key=True),
    Column("name", Text, nullable=True),
    Column("effect_type", Text, nullable=True),
    Column("is_hidden", Integer, nullable=False, server_default="0"),
    Column("created_by", Integer, ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True),
    Column("updated_by", Integer, ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True),
    Column("created_at", Text, nullable=False),
    Column("updated_at", Text, nullable=False),
)

department_sync_content_table = Table(
    "department_sync_content",
    metadata,
    Column("department_key", Text, primary_key=True),
    Column("department_name", Text, nullable=False),
    Column("payload_json", Text, nullable=False),
    Column("source", Text, nullable=False),
    Column("model", Text, nullable=True),
    Column("generated_at", Text, nullable=False),
)

portal_sessions_table = Table(
    "portal_sessions",
    metadata,
    Column(
        "token_hash",
        Text,
        ForeignKey("sessions.token_hash", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "roll_number",
        Text,
        ForeignKey("students.roll_number", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("encrypted_cookies", Text, nullable=False),
    Column("expires_at", Text, nullable=False),
    Column("updated_at", Text, nullable=False),
)
Index("idx_portal_sessions_roll", portal_sessions_table.c.roll_number)
Index("idx_portal_sessions_expires", portal_sessions_table.c.expires_at)

year_academic_settings_table = Table(
    "year_academic_settings",
    metadata,
    Column("year_of_study", Integer, primary_key=True),
    Column("last_working_day", Text, nullable=True),
    Column(
        "updated_by",
        Integer,
        ForeignKey("admin_users.id", ondelete="SET NULL"),
        nullable=True,
    ),
    Column("created_at", Text, nullable=False),
    Column("updated_at", Text, nullable=False),
    CheckConstraint("year_of_study BETWEEN 0 AND 5", name="ck_year_academic_settings_year"),
)

auth_rate_limit_failures_table = Table(
    "auth_rate_limit_failures",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("scope", Text, nullable=False),
    Column("key_hash", Text, nullable=False),
    Column("created_at", Float, nullable=False),
)
Index(
    "idx_auth_rl_lookup",
    auth_rate_limit_failures_table.c.scope,
    auth_rate_limit_failures_table.c.key_hash,
    auth_rate_limit_failures_table.c.created_at,
)

student_sync_locks_table = Table(
    "student_sync_locks",
    metadata,
    Column("roll_number", Text, primary_key=True),
    Column("lock_id", Text, nullable=False),
    Column("expires_at", Float, nullable=False),
    Column("updated_at", Text, nullable=False),
)

portal_runtime_state_table = Table(
    "portal_runtime_state",
    metadata,
    Column("key", Text, primary_key=True),
    Column("value_json", Text, nullable=False),
    Column("updated_at", Text, nullable=False),
)

sync_runs_table = Table(
    "sync_runs",
    metadata,
    Column("run_id", Text, primary_key=True),
    Column(
        "roll_number",
        Text,
        ForeignKey("students.roll_number", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("mode", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("worker_id", Text, nullable=False),
    Column("target_steps_json", Text, nullable=False),
    Column("steps_json", Text, nullable=False),
    Column("failed_steps_json", Text, nullable=False),
    Column("error_code", Text, nullable=True),
    Column("error_message", Text, nullable=True),
    Column("pruned_simulations_count", Integer, nullable=False, server_default="0"),
    Column("started_at", Text, nullable=False),
    Column("heartbeat_at", Float, nullable=False),
    Column("finished_at", Text, nullable=True),
)
Index("idx_sync_runs_roll_started", sync_runs_table.c.roll_number, sync_runs_table.c.started_at)
Index("idx_sync_runs_status_hb", sync_runs_table.c.status, sync_runs_table.c.heartbeat_at)

# Re-export Boolean to keep ruff/linters happy if extended
_UNUSED = Boolean
