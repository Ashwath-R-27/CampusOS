"""PII-free structured sync step diagnostics, row counting, and error classification.

Privacy invariant:
- Never logs passwords, cookies, roll numbers, student names, emails, or personal records.
- Logs only step name, sanitized page path(s), HTTP status, outcome status, elapsed_ms,
  rows_parsed, retry count, relogin flag, and error_type.
"""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy.exc import SQLAlchemyError

from app.logging_config import redact_pii

sync_logger = logging.getLogger("campusos.sync")

STEP_DEFAULT_PAGES: dict[str, str] = {
    "profile": "/studzone/Home/Profile,/studzone2/AttWfStudProfile.aspx",
    "grades": "/studzone2/AttWfStudCourseSelection.aspx,/studzone2/FrmEpsStudResult.aspx",
    "courses": "/studzone2/AttWfStudCourseSelection.aspx,/studzone/Attendance/courseplan",
    "timetable": "/studzone/Attendance/TimeTable",
    "internal_marks": "/studzone/ContinuousAssessment/CAMarksView,/studzone/ContinuousAssessment/CAMarksViewOE",
    "ca_timetable": "/studzone/ContinuousAssessment/CATestTimeTable",
    "exam_timetable": "/studzone2/FrmEpsTimetable.aspx",
    "seating": "/studzone2/EpsWfSeating.aspx",
    "attendance": "/studzone/Attendance/StudentPercentage",
    "holidays": "/api/calendar/",
}


def sanitize_page_path(url_or_path: str | None) -> str:
    """Extracts only the URL path (never host credentials, query params, or PII)."""
    raw = (url_or_path or "").strip()
    if not raw:
        return "<unknown>"
    if "," in raw:
        parts = [sanitize_page_path(p) for p in raw.split(",") if p.strip()]
        return ",".join(parts) or "<unknown>"
    parsed = urlsplit(raw)
    path = parsed.path or raw
    return redact_pii(path)


def count_parsed_rows(dataset_key: str, result: dict[str, Any] | None) -> int:
    """Counts the number of structured rows/records parsed for a dataset snapshot."""
    if not isinstance(result, dict):
        return 0
    if result.get("status") == "error":
        return 0
    data = result.get("data")
    if data is None:
        return 0

    if dataset_key == "profile":
        if not isinstance(data, dict):
            return 0
        groups = data.get("groups")
        if isinstance(groups, list) and groups:
            return sum(
                len(g.get("fields") or [])
                for g in groups
                if isinstance(g, dict)
            )
        return 1 if data.get("name") else 0

    if dataset_key == "grades":
        if not isinstance(data, dict):
            return 0
        semesters = data.get("semesters")
        if not isinstance(semesters, list):
            return 0
        course_rows = sum(
            len(s.get("courses") or []) + len(s.get("enrolledCourses") or [])
            for s in semesters
            if isinstance(s, dict)
        )
        return course_rows if course_rows > 0 else len(semesters)

    if dataset_key in ("courses", "internal_marks", "attendance"):
        if not isinstance(data, dict):
            return 0
        courses = data.get("courses")
        return len(courses) if isinstance(courses, list) else 0

    if dataset_key == "timetable":
        if not isinstance(data, dict):
            return 0
        schedule = data.get("schedule")
        return len(schedule) if isinstance(schedule, list) else 0

    if dataset_key in ("ca_timetable", "exam_timetable", "seating"):
        return len(data) if isinstance(data, list) else 0

    if dataset_key == "holidays":
        if not isinstance(data, dict):
            return 0
        holidays = data.get("holidays")
        return len(holidays) if isinstance(holidays, list) else 0

    return 0


def classify_error_type(
    exc: BaseException | None = None,
    *,
    result: dict[str, Any] | None = None,
    http_status: int = 0,
) -> str:
    """Classifies a failure into a stable, PII-free diagnostic error_type taxonomy."""
    if isinstance(result, dict):
        explicit = result.get("errorType")
        if isinstance(explicit, str) and explicit.strip():
            return explicit.strip()

    if exc is not None:
        explicit_attr = getattr(exc, "error_type", None)
        if isinstance(explicit_attr, str) and explicit_attr.strip():
            return explicit_attr.strip()

        cls_name = type(exc).__name__.lower()
        mod_name = type(exc).__module__.lower()

        if isinstance(exc, SQLAlchemyError) or "psycopg" in mod_name or "sqlalchemy" in mod_name:
            return "database_error"
        if "timeout" in cls_name:
            return "timeout"
        if any(
            k in cls_name
            for k in (
                "connecterror",
                "connectionerror",
                "networkerror",
                "readerror",
                "writeerror",
                "closeerror",
                "remoteprotocolerror",
                "chunkedencodingerror",
                "sslerror",
                "proxyerror",
            )
        ):
            return "connection_error"
        if "httpstatuserror" in cls_name or "httperror" in cls_name:
            resp = getattr(exc, "response", None)
            code = int(getattr(resp, "status_code", 0) or http_status or 0)
            if code == 429:
                return "throttled"
            if code in (401, 403):
                return "session_expired"
            if code >= 500:
                return "server_error"
            if code in (404, 410):
                return "changed_html"
            return "http_error"

    if http_status == 429:
        return "throttled"
    if http_status in (401, 403):
        return "session_expired"
    if http_status >= 500:
        return "server_error"
    if http_status in (404, 410):
        return "changed_html"

    if isinstance(result, dict):
        status = result.get("status")
        if status in ("ready", "not_published"):
            return "none"
        msg = str(result.get("message") or "").lower()
        if "timeout" in msg or "timed out" in msg:
            return "timeout"
        if "session expired" in msg or "reauth" in msg:
            return "session_expired"
        if "viewstate" in msg or "antiforgery" in msg or "hidden field" in msg:
            return "stale_aspnet_fields"
        if "mismatch" in msg and "roll" in msg:
            return "identity_mismatch"
        if "partial" in msg or "truncated" in msg or "count mismatch" in msg:
            return "partial_html"
        if "empty" in msg:
            return "empty_page"
        if "changed" in msg:
            return "changed_html"
        if "error page" in msg or "maintenance" in msg:
            return "error_page"
        if "database" in msg or "db" in msg:
            return "database_error"
        if "connect" in msg or "network" in msg or "protocol" in msg:
            return "connection_error"
        if status == "error":
            return "unknown"

    return "none" if exc is None else "unknown"


def log_sync_step(
    *,
    step: str,
    page: str | None = None,
    http_status: int = 0,
    status: str,
    elapsed_ms: float,
    rows_parsed: int = 0,
    error_type: str = "none",
    retries: int = 0,
    relogin: bool = False,
    preserved_cached: bool = False,
) -> None:
    """Emits a single structured PII-free diagnostic log line for one sync step."""
    safe_page = sanitize_page_path(page or STEP_DEFAULT_PAGES.get(step, "<unknown>"))
    safe_step = redact_pii(str(step))
    safe_status = redact_pii(str(status))
    safe_err = redact_pii(str(error_type or "none"))
    level = logging.WARNING if safe_status == "error" or safe_err != "none" else logging.INFO
    sync_logger.log(
        level,
        "sync_step step=%s page=%s http_status=%d status=%s elapsed_ms=%.1f rows_parsed=%d error_type=%s retries=%d relogin=%s preserved_cached=%s",
        safe_step,
        safe_page,
        int(http_status or 0),
        safe_status,
        float(max(0.0, elapsed_ms)),
        int(max(0, rows_parsed)),
        safe_err,
        int(max(0, retries)),
        str(bool(relogin)).lower(),
        str(bool(preserved_cached)).lower(),
    )


def log_sync_run_summary(
    *,
    mode: str,
    outcome: str,
    succeeded: int,
    failed: int,
    total: int,
    elapsed_ms: float,
    error_types: list[str],
    relogin_used: bool = False,
) -> None:
    """Emits a single PII-free summary log line for a completed/failed sync run."""
    level = logging.INFO if outcome == "success" else logging.WARNING
    sync_logger.log(
        level,
        "sync_run mode=%s outcome=%s succeeded=%d failed=%d total=%d elapsed_ms=%.1f relogin_used=%s error_types=%s",
        redact_pii(mode),
        redact_pii(outcome),
        int(succeeded),
        int(failed),
        int(total),
        float(max(0.0, elapsed_ms)),
        str(bool(relogin_used)).lower(),
        ",".join(sorted(set(redact_pii(e) for e in error_types if e and e != "none"))) or "none",
    )
