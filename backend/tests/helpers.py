"""Shared test helpers for PostgreSQL test DB isolation, CSRF-aware TestClient, and privacy consent."""

from __future__ import annotations

import os

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.config import Settings
from app.db.database import Database

CURRENT_PRIVACY_VERSION = Settings().privacy_policy_version
TEST_POSTGRES_URL = os.environ.get(
    "TEST_POSTGRES_URL",
    "postgresql://localhost:5432/campusos_test",
)

_TRUNCATE_TABLES = (
    "sync_runs",
    "portal_runtime_state",
    "student_sync_locks",
    "auth_rate_limit_failures",
    "year_academic_settings",
    "portal_sessions",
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
)


def make_clean_pg_db(db_url: str = TEST_POSTGRES_URL) -> Database:
    """Returns a clean, seeded PostgreSQL Database instance for isolated unit/integration tests."""
    db = Database(db_url, pool_size=4, max_overflow=6, auto_create_schema=True)
    with db.engine.begin() as conn:
        conn.execute(
            text(f"TRUNCATE TABLE {', '.join(_TRUNCATE_TABLES)} RESTART IDENTITY CASCADE")
        )
    db.ensure_seeded()
    return db


class CsrfTestClient(TestClient):
    """TestClient that automatically forwards the issued campusos_csrf cookie as X-CSRF-Token."""

    def request(self, method: str, url, **kwargs):  # type: ignore[override]
        if method.upper() in ("POST", "PUT", "PATCH", "DELETE"):
            csrf_tok = self.cookies.get("campusos_csrf")
            if csrf_tok:
                headers = dict(kwargs.get("headers") or {})
                if not any(k.lower() == "x-csrf-token" for k in headers):
                    headers["X-CSRF-Token"] = csrf_tok
                kwargs["headers"] = headers
        return super().request(method, url, **kwargs)
