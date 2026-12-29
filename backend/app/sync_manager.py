"""Reliable full-dataset sync orchestrator:
- Independent per-dataset execution (one failure never stops other datasets).
- Strict pre-save validation (never overwrites good data with empty, partial, or error pages).
- Single-transaction atomic persistence for every dataset (including profile & attendance side effects).
- Single consented auto re-login on mid-sync session expiry (never re-logs in without consent).
- Structured PII-free diagnostic logging for every step (page, status, time, rows parsed, error type).
- Selective retry of failed items only, plus persisted sync run tracking for disconnect/reconnect.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import math
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Iterator, Literal

from sqlalchemy.exc import SQLAlchemyError

from app.db.database import Database, derive_academic_term_key, utc_now_iso
from app.parsers.common import round_half_up
from app.portal.client import (
    AsyncPortalSessions,
    CaptchaRequiredError,
    InvalidCredentialsError,
    PortalIdentityMismatchError,
    PortalSessionExpiredError,
    PortalSessions,
    PortalThrottledError,
    async_fetch_attendance,
    async_fetch_ca_timetable,
    async_fetch_courses,
    async_fetch_exam_timetable,
    async_fetch_grades,
    async_fetch_holidays,
    async_fetch_internal_marks,
    async_fetch_profile_and_photo,
    async_fetch_seating,
    async_fetch_timetable,
    fetch_attendance,
    fetch_ca_timetable,
    fetch_courses,
    fetch_exam_timetable,
    fetch_grades,
    fetch_holidays,
    fetch_internal_marks,
    fetch_profile_and_photo,
    fetch_seating,
    fetch_timetable,
)
from app.security import crosscheck_year_of_study, decode_roll_number
from app.sync_diagnostics import (
    STEP_DEFAULT_PAGES,
    classify_error_type,
    count_parsed_rows,
    log_sync_run_summary,
    log_sync_step,
)

SYNC_STEPS: list[dict[str, str]] = [
    {"key": "profile", "label": "Profile & Photo"},
    {"key": "grades", "label": "Semester Grades & CGPA"},
    {"key": "courses", "label": "Courses & Credits"},
    {"key": "timetable", "label": "Weekly Timetable"},
    {"key": "internal_marks", "label": "Internal / CA Marks"},
    {"key": "ca_timetable", "label": "CA Test Timetable"},
    {"key": "exam_timetable", "label": "Semester Exam Timetable"},
    {"key": "seating", "label": "Exam Hall Seating"},
    {"key": "attendance", "label": "Attendance Standing"},
    {"key": "holidays", "label": "Academic Schedule & Holidays"},
]

STEP_LABEL_MAP = {s["key"]: s["label"] for s in SYNC_STEPS}
ALL_STEP_KEYS = [s["key"] for s in SYNC_STEPS]
_LIST_DATASETS = frozenset({"ca_timetable", "exam_timetable", "seating"})
_DICT_DATASETS = frozenset(
    {"profile", "grades", "courses", "timetable", "internal_marks", "attendance", "holidays"}
)


class LivePortalSessionStore:
    """In-memory map of hashed session token -> authenticated PortalSessions with TTL (legacy/test helper)."""

    def __init__(self, ttl_seconds: int = 1800) -> None:
        self._ttl = ttl_seconds
        self._lock = threading.Lock()
        self._store: dict[str, tuple[PortalSessions, float]] = {}

    def put(self, token_hash: str, sessions: PortalSessions) -> None:
        with self._lock:
            self._store[token_hash] = (sessions, time.monotonic() + self._ttl)

    def get(self, token_hash: str) -> PortalSessions | None:
        now = time.monotonic()
        with self._lock:
            item = self._store.get(token_hash)
            if not item:
                return None
            sessions, expires = item
            if now >= expires:
                self._store.pop(token_hash, None)
                return None
            self._store[token_hash] = (sessions, now + self._ttl)
            return sessions

    def remove(self, token_hash: str) -> None:
        with self._lock:
            self._store.pop(token_hash, None)

    def remove_for_roll(self, roll_number: str) -> None:
        norm = roll_number.strip().upper()
        with self._lock:
            to_del = [k for k, (s, _) in self._store.items() if s.roll_number == norm]
            for k in to_del:
                self._store.pop(k, None)


# ---------------------------------------------------------------------------
# Validation & Anti-Overwrite Guards
# ---------------------------------------------------------------------------


def is_valid_attendance_snapshot(result: dict[str, Any] | None) -> bool:
    """Returns True only when attendance contains real non-zero course data with sane bounds."""
    if not result or result.get("status") != "ready":
        return False
    data = result.get("data")
    if not isinstance(data, dict):
        return False
    courses = data.get("courses")
    if not isinstance(courses, list) or len(courses) == 0:
        return False
    has_nonzero = False
    for c in courses:
        if not isinstance(c, dict):
            return False
        code = str(c.get("courseCode") or "").strip()
        if not code:
            return False
        try:
            total = int(c.get("total") or 0)
            present = int(c.get("present") or 0)
            absent = int(c.get("absent") or 0)
            exempted = int(c.get("exempted") or 0)
        except (TypeError, ValueError):
            return False
        if total < 0 or present < 0 or absent < 0 or exempted < 0:
            return False
        if total > 0 and (present > total or absent > total):
            return False
        if total > 0:
            has_nonzero = True
    return has_nonzero


def has_meaningful_data(dataset_key: str, result: dict[str, Any] | None) -> bool:
    """Returns True when a dataset snapshot contains real, non-empty parsed records."""
    if not isinstance(result, dict):
        return False
    if result.get("status") != "ready":
        return False
    data = result.get("data")
    if data is None:
        return False

    if dataset_key == "attendance":
        return is_valid_attendance_snapshot(result)
    if dataset_key == "profile":
        if not isinstance(data, dict):
            return False
        name = str(data.get("name") or "").strip()
        roll = str(data.get("rollNumber") or "").strip()
        groups = data.get("groups")
        return bool((name and name.upper() != roll.upper()) or (isinstance(groups, list) and len(groups) > 0))
    if dataset_key == "grades":
        return isinstance(data, dict) and isinstance(data.get("semesters"), list) and len(data["semesters"]) > 0
    if dataset_key == "courses":
        return isinstance(data, dict) and isinstance(data.get("courses"), list) and len(data["courses"]) > 0
    if dataset_key == "timetable":
        return isinstance(data, dict) and isinstance(data.get("schedule"), list) and len(data["schedule"]) > 0
    if dataset_key == "internal_marks":
        return isinstance(data, dict) and isinstance(data.get("courses"), list) and len(data["courses"]) > 0
    if dataset_key in _LIST_DATASETS:
        return isinstance(data, list) and len(data) > 0
    if dataset_key == "holidays":
        if not isinstance(data, dict):
            return False
        hols = data.get("holidays")
        return bool(
            (isinstance(hols, list) and len(hols) > 0)
            or data.get("portalLastWorkingDay")
            or data.get("lastWorkingDay")
        )
    return True


def validate_dataset_for_save(
    dataset_key: str,
    result: dict[str, Any] | None,
    expected_roll: str,
) -> tuple[bool, str | None, str | None]:
    """
    Validates a parsed dataset result before writing to PostgreSQL.
    Returns `(is_valid, error_type, error_message)`.
    """
    if not isinstance(result, dict):
        return False, "invalid_payload", f"{dataset_key} returned an invalid payload."

    status_in = result.get("status")
    if status_in == "error":
        err_type = classify_error_type(result=result)
        return False, err_type if err_type != "none" else "unknown", result.get("message")

    if status_in not in ("ready", "not_published"):
        return False, "invalid_payload", f"{dataset_key} returned an unsupported status."

    data = result.get("data")
    if status_in == "ready":
        if data is None:
            return False, "empty_page", f"{dataset_key} returned empty data."
        if dataset_key in _LIST_DATASETS and not isinstance(data, list):
            return False, "invalid_payload", f"{dataset_key} payload was not a list."
        if dataset_key in _DICT_DATASETS and not isinstance(data, dict):
            return False, "invalid_payload", f"{dataset_key} payload was not an object."

    # Cross-student identity check on payloads carrying rollNumber
    norm_expected = (expected_roll or "").strip().upper()
    if isinstance(data, dict) and norm_expected:
        payload_roll = str(data.get("rollNumber") or "").strip().upper()
        if payload_roll and payload_roll != norm_expected:
            return (
                False,
                "identity_mismatch",
                "Portal response roll number did not match the signed-in student.",
            )

    if status_in == "ready" and isinstance(data, dict):
        if dataset_key == "profile":
            if not str(data.get("name") or "").strip():
                return False, "partial_html", "Profile response was missing the student name."
        elif dataset_key == "courses":
            courses = data.get("courses")
            if not isinstance(courses, list) or any(
                not isinstance(c, dict) or not str(c.get("code") or "").strip() for c in courses
            ):
                return False, "invalid_payload", "Courses payload contained malformed entries."
        elif dataset_key == "timetable":
            schedule = data.get("schedule")
            if not isinstance(schedule, list) or any(
                not isinstance(d, dict) or not isinstance(d.get("slots"), list) for d in schedule
            ):
                return False, "invalid_payload", "Timetable payload contained malformed schedule rows."
        elif dataset_key == "internal_marks":
            courses = data.get("courses")
            if not isinstance(courses, list) or any(
                not isinstance(c, dict) or not str(c.get("courseCode") or "").strip() for c in courses
            ):
                return False, "invalid_payload", "Internal marks payload contained malformed entries."
        elif dataset_key == "grades":
            sems = data.get("semesters")
            if not isinstance(sems, list) or any(
                not isinstance(s, dict) or s.get("semesterNumber") is None for s in sems
            ):
                return False, "invalid_payload", "Grades payload contained malformed semester entries."
        elif dataset_key == "holidays":
            hols = data.get("holidays")
            if hols is not None and (
                not isinstance(hols, list)
                or any(
                    not isinstance(h, dict) or not h.get("date") or not h.get("name")
                    for h in hols
                )
            ):
                return False, "invalid_payload", "Academic schedule contained malformed holiday entries."

    if status_in == "ready" and dataset_key in _LIST_DATASETS and isinstance(data, list):
        for item in data:
            if not isinstance(item, dict):
                return False, "invalid_payload", f"{dataset_key} contained malformed rows."
            if dataset_key in ("ca_timetable", "exam_timetable"):
                if not item.get("courseCode") or not item.get("date"):
                    return False, "invalid_payload", f"{dataset_key} entry missing courseCode or date."
            elif dataset_key == "seating":
                if not item.get("courseCode") and not item.get("hall"):
                    return False, "invalid_payload", "Seating entry missing courseCode and hall."

    return True, None, None


def compute_sync_outcome(failed_count: int, total_count: int) -> str:
    """Maps failed/total counts to canonical UI outcome: success | partly_synced | failed."""
    if total_count <= 0:
        return "failed"
    if failed_count <= 0:
        return "success"
    if failed_count >= total_count:
        return "failed"
    return "partly_synced"


# ---------------------------------------------------------------------------
# Atomic Single-Transaction Persistence Helpers
# ---------------------------------------------------------------------------


def _prepare_profile_fields(
    roll_number: str,
    pdata: dict[str, Any],
) -> dict[str, Any]:
    """Computes canonical profile metadata before saving atomically in one transaction."""
    out = dict(pdata)
    decoded = decode_roll_number(roll_number)
    sem_no = out.get("semesterNumber")
    if isinstance(sem_no, str) and sem_no.isdigit():
        sem_no = int(sem_no)
    elif not isinstance(sem_no, int):
        sem_no = None

    year_check = crosscheck_year_of_study(
        roll_number=roll_number,
        semester_number=sem_no,
        joining_year=decoded.joining_year,
    )
    out["joiningYear"] = decoded.joining_year
    out["yearOfStudy"] = year_check["yearOfStudy"]
    return {
        "payload": out,
        "dept_code": decoded.dept_code,
        "portal_programme": out.get("portalProgramme") or out.get("programme") or "",
        "full_name": out.get("name"),
        "batch": out.get("batch") or decoded.batch,
        "joining_year": decoded.joining_year,
        "current_semester": sem_no,
        "year_of_study": year_check["yearOfStudy"],
    }


def _build_attendance_side_effects(
    att_data: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, str], str | None]:
    courses = att_data.get("courses") or []
    updated_up_to = (att_data.get("lastSyncedDate") or "").strip()

    total_h = sum(int(c.get("total") or 0) for c in courses)
    pres_h = sum(int(c.get("present") or 0) for c in courses)
    exemp_h = sum(int(c.get("exempted") or 0) for c in courses)
    abs_h = sum(int(c.get("absent") or 0) for c in courses)

    overall_pct = round_half_up((pres_h / total_h) * 100, 2) if total_h > 0 else 0.0
    overall_ex_pct = (
        round_half_up(((pres_h + exemp_h) / total_h) * 100, 2) if total_h > 0 else 0.0
    )

    compact_courses = [
        {
            "courseCode": c["courseCode"],
            "percentage": c.get("percentage", 0),
            "medicalExemptionPercentage": c.get("medicalExemptionPercentage", 0),
            "total": c.get("total", 0),
            "present": c.get("present", 0),
            "exempted": c.get("exempted", 0),
        }
        for c in courses
    ]

    history_entry = {
        "updated_up_to": updated_up_to or None,
        "overall_pct": overall_pct,
        "overall_with_exemp_pct": overall_ex_pct,
        "total_hours": total_h,
        "present_hours": pres_h,
        "exemption_hours": exemp_h,
        "absent_hours": abs_h,
        "courses_summary": compact_courses,
    }

    course_lock_dates: dict[str, str] = {}
    for c in courses:
        code = str(c.get("courseCode") or "").strip().upper()
        lock_date = (
            c.get("attendanceTo") or c.get("attendanceFrom") or updated_up_to or ""
        ).strip()
        if code and lock_date:
            course_lock_dates[code] = lock_date

    return history_entry, course_lock_dates, (updated_up_to or None)


def _extract_internal_marks_term_update(
    term_key: str | None,
    marks_result: dict[str, Any],
) -> dict[str, Any]:
    if not term_key:
        return {}
    data = marks_result.get("data")
    if not isinstance(data, dict):
        return {}
    pattern = data.get("caPattern")
    if pattern not in ("2ca", "3ca"):
        return {}
    courses = data.get("courses") or []
    portal_has_t3 = any(
        any(comp.get("key") == "T3" for comp in (c.get("components") or []))
        for c in courses
        if isinstance(c, dict)
    )
    parts = term_key.split("-")
    label = term_key
    if len(parts) == 2 and parts[0].isdigit():
        year_part, parity = parts
        next_yy = str(int(year_part) + 1)[-2:]
        label = f"{year_part}-{next_yy} {'Odd' if parity == 'odd' else 'Even'} Semester"
    return {
        "term_key": term_key,
        "term_label": label,
        "term_ca_pattern": pattern,
        "term_has_t3": portal_has_t3,
    }


def save_dataset_safely(
    db: Database,
    roll_number: str,
    dataset_key: str,
    result: dict[str, Any],
    *,
    photo: tuple[bytes, str] | None = None,
    term_key: str | None = None,
) -> dict[str, Any]:
    """
    Validates and saves a dataset snapshot atomically in ONE transaction.
    NEVER overwrites previously cached good (`ready`) data with empty, partial,
    `not_published`, invalid, or `error` pages.
    """
    is_valid, val_err_type, val_err_msg = validate_dataset_for_save(
        dataset_key, result, roll_number
    )
    existing = db.get_dataset(roll_number, dataset_key)
    existing_has_good = bool(
        existing
        and existing.get("status") == "ready"
        and (
            has_meaningful_data(dataset_key, existing)
            or (existing.get("data") is not None and not is_valid)
        )
    )

    if not is_valid:
        err_type = val_err_type or "unknown"
        err_msg = val_err_msg or (result.get("message") if isinstance(result, dict) else None) or "Portal unavailable"
        if existing_has_good and existing is not None:
            return {
                "status": "error",
                "data": existing["data"],
                "message": f"{err_msg} (showing cached data)",
                "errorType": err_type,
                "preservedCached": True,
                "lastSyncedAt": existing.get("updatedAt"),
            }
        # Only write error snapshot when no good cached snapshot exists
        if existing is None:
            db.save_dataset(roll_number, dataset_key, "error", None, err_msg)
        return {
            "status": "error",
            "data": None,
            "message": err_msg,
            "errorType": err_type,
            "preservedCached": False,
            "lastSyncedAt": existing.get("updatedAt") if existing and existing.get("status") == "ready" else None,
        }

    status_in = result.get("status") or "error"
    incoming_has_good = has_meaningful_data(dataset_key, result)

    # Never overwrite existing good cached data with an empty / not_published page!
    if (
        existing is not None
        and existing.get("status") == "ready"
        and has_meaningful_data(dataset_key, existing)
        and not incoming_has_good
    ):
        return {
            "status": "ready",
            "data": existing["data"],
            "message": "Portal returned no new entries (showing cached data)",
            "errorType": "none",
            "preservedCached": True,
            "lastSyncedAt": existing.get("updatedAt"),
        }

    # Never overwrite cached courses credits with 0 when Studzone2 course selection failed
    if (
        dataset_key == "courses"
        and existing is not None
        and existing.get("status") == "ready"
        and isinstance(existing.get("data"), dict)
        and int(existing["data"].get("totalCredits") or 0) > 0
        and isinstance(result.get("data"), dict)
        and int(result["data"].get("totalCredits") or 0) == 0
    ):
        return {
            "status": "error",
            "data": existing["data"],
            "message": "Studzone2 course credit details unavailable (showing cached data)",
            "errorType": "partial_html",
            "preservedCached": True,
            "lastSyncedAt": existing.get("updatedAt"),
        }

    # Atomic single-transaction persistence per dataset
    if dataset_key == "profile" and status_in == "ready" and isinstance(result.get("data"), dict):
        pdata_in = dict(result["data"])
        photo_fetch_failed = bool(pdata_in.pop("photoFetchFailed", False))
        prof_fields = _prepare_profile_fields(roll_number, pdata_in)
        clear_photo = photo is None and not photo_fetch_failed
        fetched_at, saved_payload = db.save_profile_dataset_atomic(
            roll_number,
            status="ready",
            payload=prof_fields["payload"],
            message=result.get("message"),
            dept_code=prof_fields["dept_code"],
            portal_programme=prof_fields["portal_programme"],
            full_name=prof_fields["full_name"],
            batch=prof_fields["batch"],
            joining_year=prof_fields["joining_year"],
            current_semester=prof_fields["current_semester"],
            year_of_study=prof_fields["year_of_study"],
            photo=photo,
            clear_photo=clear_photo,
        )
        return {
            **result,
            "data": saved_payload,
            "lastSyncedAt": fetched_at,
            "preservedCached": False,
        }

    saved_message = "Yet to be Published" if status_in == "not_published" else result.get("message")

    if dataset_key == "internal_marks":
        term_upd = _extract_internal_marks_term_update(term_key, result)
        fetched_at = db.save_internal_marks_dataset_atomic(
            roll_number,
            status=status_in,
            payload=result.get("data"),
            message=saved_message,
            **term_upd,
        )
        return {
            **result,
            "message": saved_message,
            "lastSyncedAt": fetched_at,
            "preservedCached": False,
        }

    fetched_at = db.save_dataset(
        roll_number,
        dataset_key,
        status_in,
        result.get("data"),
        saved_message,
    )
    return {
        **result,
        "message": saved_message,
        "lastSyncedAt": fetched_at,
        "preservedCached": False,
    }


def save_attendance_safely(
    db: Database,
    roll_number: str,
    att_result: dict[str, Any],
) -> tuple[dict[str, Any], int]:
    """
    Validates and saves a good attendance snapshot, history, and simulation pruning
    atomically in ONE transaction. Never overwrites a previously saved good snapshot
    with blanks, zeros, partial, not_published, or error responses.
    """
    is_valid, val_err_type, val_err_msg = validate_dataset_for_save(
        "attendance", att_result, roll_number
    )
    if is_valid and is_valid_attendance_snapshot(att_result):
        data = dict(att_result["data"])
        data["portalUpdating"] = False
        data["portalStatusMessage"] = None
        data["lastCheckedAt"] = utc_now_iso()
        history_entry, course_lock_dates, fallback_up_to = _build_attendance_side_effects(data)
        fetched_at, pruned = db.save_attendance_dataset_atomic(
            roll_number,
            status="ready",
            payload=data,
            message=None,
            history_entry=history_entry,
            course_lock_dates=course_lock_dates,
            fallback_up_to=fallback_up_to,
            preserve_fetched_at=False,
        )
        return {
            "status": "ready",
            "data": data,
            "lastSyncedAt": fetched_at,
            "preservedCached": False,
        }, pruned

    existing = db.get_dataset(roll_number, "attendance")
    if is_valid_attendance_snapshot(existing):
        assert existing is not None
        preserved = dict(existing["data"])
        preserved["portalUpdating"] = True
        preserved["portalStatusMessage"] = (
            val_err_msg
            or (att_result.get("message") if isinstance(att_result, dict) else None)
            or "Portal attendance is updating."
        )
        preserved["lastCheckedAt"] = utc_now_iso()
        updated_up_to = (preserved.get("lastSyncedDate") or "").strip()
        if not updated_up_to:
            to_dates = [
                str(c.get("attendanceTo") or "").strip()
                for c in (preserved.get("courses") or [])
                if isinstance(c, dict) and str(c.get("attendanceTo") or "").strip()
            ]
            if to_dates:
                updated_up_to = max(to_dates)
                preserved["lastSyncedDate"] = updated_up_to
        note = (
            f"Attendance up to {updated_up_to}"
            if updated_up_to
            else "Showing last saved attendance snapshot"
        )
        # Preserve original fetched_at so last sync time stays accurate!
        fetched_at, _ = db.save_attendance_dataset_atomic(
            roll_number,
            status="ready",
            payload=preserved,
            message=note,
            preserve_fetched_at=True,
        )
        out: dict[str, Any] = {
            "status": "ready",
            "data": preserved,
            "message": note,
            "lastSyncedAt": fetched_at,
            "preservedCached": True,
        }
        if val_err_type:
            out["errorType"] = val_err_type
        return out, 0

    raw_data = att_result.get("data") if isinstance(att_result, dict) else None
    empty_payload = {
        "studentName": raw_data.get("studentName", "") if isinstance(raw_data, dict) else "",
        "rollNumber": roll_number,
        "semesterLabel": (
            raw_data.get("semesterLabel", "Current Semester")
            if isinstance(raw_data, dict)
            else "Current Semester"
        ),
        "lastSyncedDate": "",
        "attendanceFrom": None,
        "hasPerDayRecords": False,
        "portalUpdating": False,
        "portalStatusMessage": (
            val_err_msg or (att_result.get("message") if isinstance(att_result, dict) else None)
        ),
        "courses": [],
    }
    status_out = "error" if (not is_valid or (isinstance(att_result, dict) and att_result.get("status") == "error")) else "not_published"
    msg_out = (
        (val_err_msg or (att_result.get("message") if isinstance(att_result, dict) else None) or "Attendance sync failed.")
        if status_out == "error"
        else "Yet to be Published"
    )
    fetched_at, _ = db.save_attendance_dataset_atomic(
        roll_number,
        status=status_out,
        payload=empty_payload,
        message=msg_out,
        preserve_fetched_at=False,
    )
    out_empty: dict[str, Any] = {
        "status": status_out,
        "data": empty_payload,
        "message": msg_out,
        "lastSyncedAt": fetched_at if status_out != "error" else None,
        "preservedCached": False,
    }
    if status_out == "error":
        out_empty["errorType"] = val_err_type or classify_error_type(result=att_result)
    return out_empty, 0


def format_sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload)}\n\n"


def _normalize_target_steps(target_steps: list[str] | None) -> list[str]:
    if not target_steps:
        return list(ALL_STEP_KEYS)
    seen: set[str] = set()
    ordered: list[str] = []
    for k in ALL_STEP_KEYS:
        if k in target_steps and k not in seen:
            ordered.append(k)
            seen.add(k)
    return ordered or list(ALL_STEP_KEYS)


def _seed_shared_from_db(db: Database, roll_number: str) -> dict[str, Any]:
    """Pre-seeds cross-dataset enrichment context from cached DB snapshots so every dataset is independent."""
    shared: dict[str, Any] = {
        "raw_cs_html": None,
        "course_names": {},
        "credits_map": {},
        "semester_number": None,
        "semester_label": "Current Semester",
        "programme": "",
        "configured_lwd": None,
    }
    try:
        courses_snap = db.get_dataset(roll_number, "courses")
        if courses_snap and isinstance(courses_snap.get("data"), dict):
            for c in courses_snap["data"].get("courses") or []:
                if isinstance(c, dict) and c.get("code"):
                    shared["course_names"][c["code"]] = c.get("name") or c["code"]
                    shared["credits_map"][c["code"]] = c.get("credits", 0)
    except Exception:
        pass
    try:
        profile_snap = db.get_dataset(roll_number, "profile")
        if profile_snap and isinstance(profile_snap.get("data"), dict):
            pd = profile_snap["data"]
            shared["semester_number"] = pd.get("semesterNumber")
            shared["semester_label"] = pd.get("semesterLabel") or "Current Semester"
            shared["programme"] = pd.get("programme") or ""
    except Exception:
        pass
    try:
        user_settings = db.get_user_settings(roll_number)
        shared["configured_lwd"] = user_settings.get("lastWorkingDayOverride") or None
    except Exception:
        pass
    return shared


def _build_initial_steps_state(
    db: Database,
    roll_number: str,
    target_steps: list[str],
) -> dict[str, dict[str, Any]]:
    """Builds per-dataset status map for all 10 steps (non-targeted steps inherit cached DB state)."""
    existing_all: dict[str, dict[str, Any]] = {}
    try:
        existing_all = db.get_all_datasets(roll_number)
    except Exception:
        existing_all = {}

    target_set = set(target_steps)
    out: dict[str, dict[str, Any]] = {}
    for step in SYNC_STEPS:
        k = step["key"]
        snap = existing_all.get(k)
        cached_at = snap.get("updatedAt") if snap and snap.get("status") != "error" else None
        if k in target_set:
            out[k] = {
                "key": k,
                "label": step["label"],
                "state": "pending",
                "status": None,
                "message": None,
                "errorType": None,
                "lastSyncedAt": cached_at,
                "preservedCached": False,
                "refreshedInRun": False,
            }
        else:
            st = (snap or {}).get("status")
            if st == "ready":
                state = "done"
            elif st == "not_published":
                state = "not_published"
            elif st == "error":
                state = "error"
            else:
                state = "pending"
            out[k] = {
                "key": k,
                "label": step["label"],
                "state": state,
                "status": st,
                "message": (snap or {}).get("message"),
                "errorType": None,
                "lastSyncedAt": cached_at,
                "preservedCached": False,
                "refreshedInRun": False,
            }
    return out


def _parse_iso_utc(raw: str | None) -> datetime | None:
    if not raw:
        return None
    s = str(raw).strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def compute_student_sync_policy(
    student: dict[str, Any] | None,
    *,
    manual_cooldown_seconds: int = 600,
    failed_retry_cooldown_seconds: int = 60,
    stale_threshold_hours: float = 6.0,
    now: datetime | None = None,
) -> dict[str, Any]:
    """
    Computes server-authoritative sync cooldowns and stale-data state from PostgreSQL timestamps:
    - 10-minute manual sync cooldown after a successful manual sync (`last_manual_sync_at`).
    - 1-minute failed-item retry cooldown after a sync/retry leaves failed items (`last_failed_sync_at`).
    - Configurable stale-data threshold (default 6h) from `last_successful_sync_at`.
    """
    stu = student or {}
    now_dt = now or datetime.now(timezone.utc)

    manual_rem = 0
    manual_until_iso: str | None = None
    last_manual_dt = _parse_iso_utc(stu.get("last_manual_sync_at"))
    if last_manual_dt is not None and manual_cooldown_seconds > 0:
        manual_until = last_manual_dt + timedelta(seconds=int(manual_cooldown_seconds))
        diff = (manual_until - now_dt).total_seconds()
        if diff > 0:
            manual_rem = max(1, math.ceil(diff))
            manual_until_iso = manual_until.isoformat()

    failed_rem = 0
    failed_until_iso: str | None = None
    last_failed_dt = _parse_iso_utc(stu.get("last_failed_sync_at"))
    if last_failed_dt is not None and failed_retry_cooldown_seconds > 0:
        failed_until = last_failed_dt + timedelta(seconds=int(failed_retry_cooldown_seconds))
        diff_f = (failed_until - now_dt).total_seconds()
        if diff_f > 0:
            failed_rem = max(1, math.ceil(diff_f))
            failed_until_iso = failed_until.isoformat()

    last_success_raw = stu.get("last_successful_sync_at")
    if (
        not last_success_raw
        and stu.get("last_synced_at")
        and (stu.get("last_sync_status") or "ok") == "ok"
    ):
        last_success_raw = stu.get("last_synced_at")
    last_success_dt = _parse_iso_utc(last_success_raw)
    stale_seconds = max(1, int(round(float(stale_threshold_hours) * 3600.0)))
    if last_success_dt is None:
        is_stale = True
        stale_after_iso: str | None = None
    else:
        stale_after_dt = last_success_dt + timedelta(seconds=stale_seconds)
        is_stale = now_dt >= stale_after_dt
        stale_after_iso = stale_after_dt.isoformat()

    return {
        "lastSuccessfulSyncAt": last_success_raw,
        "manualSyncCooldownSeconds": manual_rem,
        "manualSyncCooldownUntil": manual_until_iso,
        "failedRetryCooldownSeconds": failed_rem,
        "failedRetryCooldownUntil": failed_until_iso,
        "staleSyncThresholdHours": float(stale_threshold_hours),
        "staleAfterAt": stale_after_iso,
        "isDataStale": is_stale,
    }


def build_student_sync_status(
    db: Database,
    roll_number: str,
    *,
    is_running: bool = False,
    active_run_id: str | None = None,
    throttle_rem: int = 0,
    throttle_reason: str | None = None,
    manual_cooldown_seconds: int = 600,
    failed_retry_cooldown_seconds: int = 60,
    stale_threshold_hours: float = 6.0,
    password_changed_required: bool = False,
) -> dict[str, Any]:
    """Builds the authoritative sync status snapshot for `/api/sync/status` & reconnect flows."""
    norm_roll = roll_number.strip().upper()
    student = db.get_student(norm_roll) or {}
    datasets_db = db.get_all_datasets(norm_roll)
    latest_run = db.get_latest_sync_run(norm_roll)
    run_steps = (latest_run or {}).get("steps") or {}

    datasets_out: list[dict[str, Any]] = []
    failed_steps: list[str] = []
    completed_count = 0

    for step in SYNC_STEPS:
        k = step["key"]
        db_snap = datasets_db.get(k)
        run_step = run_steps.get(k) if isinstance(run_steps, dict) else None
        db_last_synced = (
            db_snap.get("updatedAt")
            if db_snap and db_snap.get("status") != "error"
            else None
        )

        if isinstance(run_step, dict):
            state = run_step.get("state") or "pending"
            st = run_step.get("status")
            msg = run_step.get("message")
            err_type = run_step.get("errorType")
            last_synced = run_step.get("lastSyncedAt") or db_last_synced
            preserved = bool(run_step.get("preservedCached"))
            refreshed = bool(run_step.get("refreshedInRun", state == "done" and not preserved))
        elif db_snap:
            st = db_snap.get("status")
            state = "done" if st == "ready" else ("not_published" if st == "not_published" else "error")
            msg = db_snap.get("message")
            err_type = "unknown" if state == "error" else None
            last_synced = db_last_synced
            preserved = False
            refreshed = state == "done"
        else:
            state = "pending"
            st = None
            msg = None
            err_type = None
            last_synced = None
            preserved = False
            refreshed = False

        if state in ("done", "not_published", "error"):
            completed_count += 1
        if state == "error":
            failed_steps.append(k)

        datasets_out.append(
            {
                "key": k,
                "label": step["label"],
                "state": state,
                "status": st,
                "message": msg,
                "errorType": err_type,
                "lastSyncedAt": last_synced,
                "preservedCached": preserved,
                "refreshedInRun": refreshed,
            }
        )

    running_now = bool(is_running or (latest_run and latest_run.get("status") == "running"))
    if running_now:
        overall_status = "running"
    elif latest_run and latest_run.get("status") in ("success", "partly_synced", "failed"):
        overall_status = latest_run["status"]
    elif datasets_db:
        overall_status = compute_sync_outcome(len(failed_steps), len(SYNC_STEPS))
    else:
        overall_status = "idle"

    error_code = (latest_run or {}).get("errorCode")
    pw_changed = bool(password_changed_required or error_code == "password_changed")
    reauth_required = bool(
        pw_changed
        or error_code == "reauth_required"
        or student.get("last_sync_status") == "session_expired"
        or any(
            d.get("state") == "error" and d.get("errorType") == "session_expired"
            for d in datasets_out
        )
    )
    policy = compute_student_sync_policy(
        student,
        manual_cooldown_seconds=manual_cooldown_seconds,
        failed_retry_cooldown_seconds=failed_retry_cooldown_seconds,
        stale_threshold_hours=stale_threshold_hours,
    )

    return {
        "isRunning": running_now,
        "runId": active_run_id or (latest_run or {}).get("runId"),
        "mode": (latest_run or {}).get("mode") or "full",
        "overallStatus": overall_status,
        "startedAt": (latest_run or {}).get("startedAt"),
        "finishedAt": (latest_run or {}).get("finishedAt"),
        "lastSyncedAt": student.get("last_synced_at"),
        "lastSyncStatus": student.get("last_sync_status"),
        "errorCode": error_code,
        "errorMessage": (latest_run or {}).get("errorMessage") or student.get("last_sync_error"),
        "reauthRequired": reauth_required,
        "passwordChangedRequired": pw_changed,
        "portalThrottledForSeconds": throttle_rem,
        "portalThrottleReason": throttle_reason,
        "completedCount": completed_count,
        "totalCount": len(SYNC_STEPS),
        "failedSteps": failed_steps,
        "prunedSimulationsCount": int((latest_run or {}).get("prunedSimulationsCount") or 0),
        "datasets": datasets_out,
        **policy,
    }


# ---------------------------------------------------------------------------
# Sync Orchestration (Thread-based Legacy/Unit-Test Mode)
# ---------------------------------------------------------------------------


def execute_full_sync(
    db: Database,
    sessions: PortalSessions,
    roll_number: str,
    *,
    emit: Callable[[str, dict[str, Any]], None],
    on_profile_ready: Callable[[str | None, str | None], None] | None = None,
    on_progress_heartbeat: Callable[[], None] | None = None,
    target_steps: list[str] | None = None,
    relogin_fn: Callable[[], PortalSessions] | None = None,
    portal_relogin_fn: Callable[[Literal["sz1", "sz2"]], Any] | None = None,
    on_invalid_credentials: Callable[[], None] | None = None,
    on_sessions_rotated: Callable[[PortalSessions], None] | None = None,
    run_id: str | None = None,
    mode: str = "full",
    trigger: Literal["manual", "login", "auto", "retry"] = "manual",
    manual_cooldown_seconds: int = 600,
    failed_retry_cooldown_seconds: int = 60,
    stale_threshold_hours: float = 6.0,
) -> dict[str, Any]:
    """
    Executes requested dataset fetches independently across Studzone 1, Studzone 2,
    and Academic Schedule with strict per-portal serialization, validation, single-transaction
    saves, single per-portal auto re-login, and PII-free step logging.
    """
    run_t0 = time.monotonic()
    norm_roll = roll_number.strip().upper()
    active_targets = _normalize_target_steps(target_steps)
    target_set = set(active_targets)
    total_steps = len(SYNC_STEPS)

    state_lock = threading.Lock()
    sz2_step_lock = threading.Lock()
    relogin_locks: dict[str, threading.Lock] = {"sz1": threading.Lock(), "sz2": threading.Lock()}
    session_holder: dict[str, PortalSessions] = {"current": sessions}
    portal_gen: dict[str, int] = {"sz1": 0, "sz2": 0}
    relogin_state: dict[str, dict[str, Any]] = {
        "sz1": {"attempted": False, "succeeded": False, "failed_reason": None},
        "sz2": {"attempted": False, "succeeded": False, "failed_reason": None},
    }
    expired_portals: set[str] = set()
    throttled_exc_box: list[PortalThrottledError] = []
    reauth_required_box = [False]
    password_changed_box = [False]
    pruned_count_box = [0]
    error_types_seen: list[str] = []

    steps_map = _build_initial_steps_state(db, norm_roll, active_targets)
    shared = _seed_shared_from_db(db, norm_roll)
    grades_done = threading.Event()
    profile_done = threading.Event()
    if "grades" not in target_set:
        grades_done.set()
    if "profile" not in target_set:
        profile_done.set()

    def _completed_and_failed() -> tuple[int, list[str]]:
        comp = 0
        failed: list[str] = []
        for k in ALL_STEP_KEYS:
            st = steps_map[k]["state"]
            if st in ("done", "not_published", "error"):
                comp += 1
            if st == "error":
                failed.append(k)
        return comp, failed

    emit(
        "sync_init",
        {
            "runId": run_id,
            "mode": mode,
            "targetSteps": active_targets,
            "steps": [
                {
                    "key": k,
                    "label": steps_map[k]["label"],
                    "state": steps_map[k]["state"],
                    "status": steps_map[k]["status"],
                    "lastSyncedAt": steps_map[k]["lastSyncedAt"],
                    "message": steps_map[k]["message"],
                    "errorType": steps_map[k]["errorType"],
                }
                for k in ALL_STEP_KEYS
            ],
            "startedAt": utc_now_iso(),
        },
    )

    def _persist_run_progress() -> None:
        if not run_id:
            return
        with state_lock:
            snap_steps = {k: dict(v) for k, v in steps_map.items()}
            _, failed = _completed_and_failed()
        try:
            db.update_sync_run_progress(run_id, steps=snap_steps, failed_steps=failed)
        except Exception:
            pass

    def emit_step_start(key: str) -> None:
        if on_progress_heartbeat:
            try:
                on_progress_heartbeat()
            except Exception:
                pass
        with state_lock:
            steps_map[key]["state"] = "running"
            steps_map[key]["message"] = None
            steps_map[key]["errorType"] = None
            cc, _ = _completed_and_failed()
            last_synced = steps_map[key].get("lastSyncedAt")
        emit(
            "step_update",
            {
                "runId": run_id,
                "key": key,
                "label": STEP_LABEL_MAP[key],
                "state": "running",
                "status": None,
                "message": None,
                "errorType": None,
                "lastSyncedAt": last_synced,
                "completedCount": cc,
                "totalCount": total_steps,
            },
        )
        _persist_run_progress()

    def emit_step_finish(
        key: str,
        result: dict[str, Any],
        *,
        elapsed_ms: float,
        http_status: int = 0,
        error_type: str = "none",
        relogin_used: bool = False,
        extra: dict[str, Any] | None = None,
    ) -> None:
        status_val = result.get("status", "error")
        msg = result.get("message")
        state = (
            "error"
            if status_val == "error"
            else ("not_published" if status_val == "not_published" else "done")
        )
        err_out = error_type if state == "error" else "none"
        rows_parsed = count_parsed_rows(key, result)
        preserved = bool(result.get("preservedCached"))

        log_sync_step(
            step=key,
            page=result.get("page") or STEP_DEFAULT_PAGES.get(key),
            http_status=http_status or int(result.get("httpStatus") or 0),
            status=status_val,
            elapsed_ms=elapsed_ms,
            rows_parsed=rows_parsed,
            error_type=err_out,
            retries=int(result.get("retries") or 0),
            relogin=relogin_used,
            preserved_cached=preserved,
        )

        with state_lock:
            last_synced = result.get("lastSyncedAt") or steps_map[key].get("lastSyncedAt")
            refreshed_in_run = bool(state == "done" and not preserved)
            steps_map[key].update(
                {
                    "state": state,
                    "status": status_val,
                    "message": msg,
                    "errorType": None if err_out == "none" else err_out,
                    "lastSyncedAt": last_synced,
                    "preservedCached": preserved,
                    "refreshedInRun": refreshed_in_run,
                    "elapsedMs": round(elapsed_ms, 1),
                    "rowsParsed": rows_parsed,
                }
            )
            if err_out != "none":
                error_types_seen.append(err_out)
            cc, _ = _completed_and_failed()

        payload: dict[str, Any] = {
            "runId": run_id,
            "key": key,
            "label": STEP_LABEL_MAP[key],
            "state": state,
            "status": status_val,
            "message": msg,
            "errorType": None if err_out == "none" else err_out,
            "lastSyncedAt": last_synced,
            "preservedCached": preserved,
            "refreshedInRun": refreshed_in_run,
            "elapsedMs": round(elapsed_ms, 1),
            "rowsParsed": rows_parsed,
            "completedCount": cc,
            "totalCount": total_steps,
        }
        if extra:
            payload.update(extra)
        emit("step_update", payload)
        _persist_run_progress()

    def _try_single_relogin(portal_tag: str, used_gen: dict[str, int]) -> bool:
        p: Literal["sz1", "sz2"] = "sz2" if portal_tag == "sz2" else "sz1"
        if portal_relogin_fn is None and relogin_fn is None:
            reauth_required_box[0] = True
            expired_portals.add(p)
            return False
        with relogin_locks[p]:
            if relogin_state[p]["attempted"]:
                if relogin_state[p]["succeeded"] and portal_gen[p] > used_gen[p]:
                    return True
                reauth_required_box[0] = True
                expired_portals.add(p)
                return False
            relogin_state[p]["attempted"] = True
            try:
                if portal_relogin_fn is not None:
                    res_login = portal_relogin_fn(p)
                    if isinstance(res_login, PortalSessions):
                        new_client = res_login.sz1 if p == "sz1" else res_login.sz2
                        session_holder["current"].replace_portal_client(p, new_client)
                    else:
                        session_holder["current"].replace_portal_client(p, res_login)
                    portal_gen[p] += 1
                    relogin_state[p]["succeeded"] = True
                else:
                    assert relogin_fn is not None
                    fresh = relogin_fn()
                    session_holder["current"] = fresh
                    portal_gen["sz1"] += 1
                    portal_gen["sz2"] += 1
                    relogin_state["sz1"]["attempted"] = True
                    relogin_state["sz2"]["attempted"] = True
                    relogin_state["sz1"]["succeeded"] = True
                    relogin_state["sz2"]["succeeded"] = True
                if on_sessions_rotated:
                    try:
                        on_sessions_rotated(session_holder["current"])
                    except Exception:
                        pass
                return True
            except InvalidCredentialsError as exc:
                relogin_state[p]["succeeded"] = False
                relogin_state[p]["failed_reason"] = str(exc)
                reauth_required_box[0] = True
                password_changed_box[0] = True
                expired_portals.add("sz1")
                expired_portals.add("sz2")
                if on_invalid_credentials:
                    try:
                        on_invalid_credentials()
                    except Exception:
                        pass
                return False
            except Exception as exc:
                relogin_state[p]["succeeded"] = False
                relogin_state[p]["failed_reason"] = str(exc)
                reauth_required_box[0] = True
                expired_portals.add(p)
                return False

    def _safe_error_preserve(key: str, err_msg: str, err_type: str) -> dict[str, Any]:
        """Never re-crashes on DB error; returns cached-safe error result."""
        if key == "attendance":
            try:
                saved_att, _ = save_attendance_safely(
                    db,
                    norm_roll,
                    {"status": "error", "data": None, "message": err_msg, "errorType": err_type},
                )
                return {
                    "status": "error",
                    "data": saved_att.get("data"),
                    "message": (
                        f"{err_msg} ({saved_att.get('message')})"
                        if saved_att.get("preservedCached") and saved_att.get("message")
                        else err_msg
                    ),
                    "errorType": err_type,
                    "preservedCached": bool(saved_att.get("preservedCached")),
                    "lastSyncedAt": saved_att.get("lastSyncedAt"),
                }
            except Exception:
                return {
                    "status": "error",
                    "data": None,
                    "message": err_msg,
                    "errorType": err_type,
                    "preservedCached": False,
                }
        try:
            return save_dataset_safely(
                db,
                norm_roll,
                key,
                {"status": "error", "data": None, "message": err_msg, "errorType": err_type},
            )
        except Exception:
            return {
                "status": "error",
                "data": None,
                "message": err_msg,
                "errorType": err_type,
                "preservedCached": False,
            }

    def _run_with_relogin(
        key: str,
        portal_tag: str,
        fn: Callable[[PortalSessions], Any],
    ) -> tuple[Any, bool]:
        if portal_tag in expired_portals:
            raise PortalSessionExpiredError(
                "Portal session expired. Please sign in again.", portal=portal_tag  # type: ignore[arg-type]
            )
        recovered_portals: set[str] = set()
        relogin_used = False
        while True:
            used_gen = dict(portal_gen)
            try:
                return fn(session_holder["current"]), relogin_used
            except PortalSessionExpiredError as exc:
                p = exc.portal if exc.portal in ("sz1", "sz2") else portal_tag
                if p in recovered_portals:
                    reauth_required_box[0] = True
                    expired_portals.add(p)
                    raise
                if _try_single_relogin(p, used_gen):
                    recovered_portals.add(p)
                    relogin_used = True
                    continue
                raise

    def run_profile() -> None:
        if "profile" not in target_set:
            return
        t0 = time.monotonic()
        emit_step_start("profile")
        dept_extra: dict[str, Any] = {}
        relogin_used = False
        try:
            (res, photo), relogin_used = _run_with_relogin(
                "profile", "sz1", lambda s: fetch_profile_and_photo(s)
            )
            saved = save_dataset_safely(db, norm_roll, "profile", res, photo=photo)
            if saved.get("status") == "ready" and isinstance(saved.get("data"), dict):
                pdata = saved["data"]
                shared["semester_number"] = pdata.get("semesterNumber")
                shared["semester_label"] = pdata.get("semesterLabel") or "Current Semester"
                shared["programme"] = pdata.get("programme") or ""
                shared["department_code"] = pdata.get("departmentCode")
                shared["department_name"] = pdata.get("departmentName") or pdata.get("programme") or ""
                dept_extra = {
                    "departmentCode": shared["department_code"],
                    "departmentName": shared["department_name"] or None,
                }
                if on_profile_ready:
                    try:
                        on_profile_ready(shared["department_code"], shared["department_name"])
                    except Exception:
                        pass
            emit_step_finish(
                "profile",
                saved,
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                http_status=int(res.get("httpStatus") or 0),
                error_type=classify_error_type(result=saved),
                relogin_used=relogin_used,
                extra=dept_extra or None,
            )
        except PortalThrottledError as exc:
            if not throttled_exc_box:
                throttled_exc_box.append(exc)
            saved = _safe_error_preserve("profile", str(exc), "throttled")
            emit_step_finish("profile", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, http_status=429, error_type="throttled")
        except PortalSessionExpiredError as exc:
            reauth_required_box[0] = True
            saved = _safe_error_preserve("profile", str(exc), "session_expired")
            emit_step_finish("profile", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, http_status=401, error_type="session_expired")
        except Exception as exc:
            err_t = classify_error_type(exc)
            saved = _safe_error_preserve("profile", f"Profile error: {type(exc).__name__}", err_t)
            emit_step_finish("profile", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, error_type=err_t)
        finally:
            profile_done.set()

    def run_grades() -> None:
        if "grades" not in target_set:
            return
        t0 = time.monotonic()
        emit_step_start("grades")
        try:
            (res, raw_cs), relogin_used = _run_with_relogin(
                "grades", "sz2", lambda s: fetch_grades(s)
            )
            shared["raw_cs_html"] = raw_cs
            saved = save_dataset_safely(db, norm_roll, "grades", res)
            emit_step_finish(
                "grades",
                saved,
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                http_status=int(res.get("httpStatus") or 0),
                error_type=classify_error_type(result=saved),
                relogin_used=relogin_used,
            )
        except PortalThrottledError as exc:
            if not throttled_exc_box:
                throttled_exc_box.append(exc)
            saved = _safe_error_preserve("grades", str(exc), "throttled")
            emit_step_finish("grades", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, http_status=429, error_type="throttled")
        except PortalSessionExpiredError as exc:
            reauth_required_box[0] = True
            saved = _safe_error_preserve("grades", str(exc), "session_expired")
            emit_step_finish("grades", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, http_status=401, error_type="session_expired")
        except Exception as exc:
            err_t = classify_error_type(exc)
            saved = _safe_error_preserve("grades", f"Grades error: {type(exc).__name__}", err_t)
            emit_step_finish("grades", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, error_type=err_t)
        finally:
            grades_done.set()

    def run_courses() -> None:
        if "courses" not in target_set:
            return
        grades_done.wait(timeout=3.0)
        t0 = time.monotonic()
        emit_step_start("courses")
        try:
            res, relogin_used = _run_with_relogin(
                "courses",
                "sz1",
                lambda s: fetch_courses(s, course_selection_html=shared.get("raw_cs_html")),
            )
            if res.get("status") == "ready" and isinstance(res.get("data"), dict):
                for c in res["data"].get("courses", []):
                    shared["course_names"][c["code"]] = c["name"]
                    shared["credits_map"][c["code"]] = c.get("credits", 0)
            saved = save_dataset_safely(db, norm_roll, "courses", res)
            emit_step_finish(
                "courses",
                saved,
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                http_status=int(res.get("httpStatus") or 0),
                error_type=classify_error_type(result=saved),
                relogin_used=relogin_used,
            )
        except PortalThrottledError as exc:
            if not throttled_exc_box:
                throttled_exc_box.append(exc)
            saved = _safe_error_preserve("courses", str(exc), "throttled")
            emit_step_finish("courses", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, http_status=429, error_type="throttled")
        except PortalSessionExpiredError as exc:
            reauth_required_box[0] = True
            saved = _safe_error_preserve("courses", str(exc), "session_expired")
            emit_step_finish("courses", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, http_status=401, error_type="session_expired")
        except Exception as exc:
            err_t = classify_error_type(exc)
            saved = _safe_error_preserve("courses", f"Courses error: {type(exc).__name__}", err_t)
            emit_step_finish("courses", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, error_type=err_t)

    def run_sz1_track() -> None:
        if throttled_exc_box:
            for rem_key in ("internal_marks", "ca_timetable", "courses", "timetable", "attendance"):
                if rem_key in target_set and steps_map[rem_key]["state"] == "pending":
                    saved = _safe_error_preserve(rem_key, str(throttled_exc_box[0]), "throttled")
                    emit_step_finish(rem_key, saved, elapsed_ms=0.0, http_status=429, error_type="throttled")
            return

        for step_key, fn_factory in (
            (
                "internal_marks",
                lambda s: _run_internal_marks_step(
                    db,
                    s,
                    norm_roll,
                    shared.get("semester_number"),
                    shared["semester_label"],
                ),
            ),
            ("ca_timetable", lambda s: fetch_ca_timetable(s)),
        ):
            if step_key not in target_set:
                continue
            t0 = time.monotonic()
            if throttled_exc_box:
                saved = _safe_error_preserve(step_key, str(throttled_exc_box[0]), "throttled")
                emit_step_finish(step_key, saved, elapsed_ms=0.0, http_status=429, error_type="throttled")
                continue
            emit_step_start(step_key)
            try:
                res, relogin_used = _run_with_relogin(step_key, "sz1", fn_factory)
                t_key = None
                if step_key == "internal_marks" and isinstance(res.get("data"), dict):
                    t_key = res["data"].get("termKey")
                saved = save_dataset_safely(db, norm_roll, step_key, res, term_key=t_key)
                emit_step_finish(
                    step_key,
                    saved,
                    elapsed_ms=(time.monotonic() - t0) * 1000.0,
                    http_status=int(res.get("httpStatus") or 0),
                    error_type=classify_error_type(result=saved),
                    relogin_used=relogin_used,
                )
            except PortalThrottledError as exc:
                if not throttled_exc_box:
                    throttled_exc_box.append(exc)
                saved = _safe_error_preserve(step_key, str(exc), "throttled")
                emit_step_finish(step_key, saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, http_status=429, error_type="throttled")
            except PortalSessionExpiredError as exc:
                reauth_required_box[0] = True
                saved = _safe_error_preserve(step_key, str(exc), "session_expired")
                emit_step_finish(step_key, saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, http_status=401, error_type="session_expired")
            except Exception as exc:
                err_t = classify_error_type(exc)
                saved = _safe_error_preserve(step_key, f"{step_key} error: {type(exc).__name__}", err_t)
                emit_step_finish(step_key, saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, error_type=err_t)

        # Wait for grades so courses reuses raw_cs_html without overlapping sz2
        if "courses" in target_set:
            if shared.get("raw_cs_html") is None:
                with sz2_step_lock:
                    run_courses()
            else:
                run_courses()

        if "timetable" in target_set:
            t0 = time.monotonic()
            if throttled_exc_box:
                saved = _safe_error_preserve("timetable", str(throttled_exc_box[0]), "throttled")
                emit_step_finish("timetable", saved, elapsed_ms=0.0, http_status=429, error_type="throttled")
            else:
                emit_step_start("timetable")
                try:
                    res, relogin_used = _run_with_relogin(
                        "timetable",
                        "sz1",
                        lambda s: fetch_timetable(s, credits_by_code=shared["credits_map"]),
                    )
                    saved = save_dataset_safely(db, norm_roll, "timetable", res)
                    emit_step_finish(
                        "timetable",
                        saved,
                        elapsed_ms=(time.monotonic() - t0) * 1000.0,
                        http_status=int(res.get("httpStatus") or 0),
                        error_type=classify_error_type(result=saved),
                        relogin_used=relogin_used,
                    )
                except PortalThrottledError as exc:
                    if not throttled_exc_box:
                        throttled_exc_box.append(exc)
                    saved = _safe_error_preserve("timetable", str(exc), "throttled")
                    emit_step_finish("timetable", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, http_status=429, error_type="throttled")
                except PortalSessionExpiredError as exc:
                    reauth_required_box[0] = True
                    saved = _safe_error_preserve("timetable", str(exc), "session_expired")
                    emit_step_finish("timetable", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, http_status=401, error_type="session_expired")
                except Exception as exc:
                    err_t = classify_error_type(exc)
                    saved = _safe_error_preserve("timetable", f"timetable error: {type(exc).__name__}", err_t)
                    emit_step_finish("timetable", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, error_type=err_t)

        if "attendance" in target_set:
            t0 = time.monotonic()
            if throttled_exc_box:
                saved = _safe_error_preserve("attendance", str(throttled_exc_box[0]), "throttled")
                emit_step_finish("attendance", saved, elapsed_ms=0.0, http_status=429, error_type="throttled")
                return
            emit_step_start("attendance")
            try:
                att, relogin_used = _run_with_relogin(
                    "attendance",
                    "sz1",
                    lambda s: fetch_attendance(s, course_name_map=shared["course_names"]),
                )
                saved_att, pruned = save_attendance_safely(db, norm_roll, att)
                pruned_count_box[0] = pruned
                if att.get("status") == "error":
                    err_t = classify_error_type(result=att)
                    emit_step_finish(
                        "attendance",
                        {
                            "status": "error",
                            "data": saved_att.get("data"),
                            "message": f"{att.get('message') or 'Portal unavailable'} (showing cached data)",
                            "preservedCached": bool(saved_att.get("preservedCached")),
                            "lastSyncedAt": saved_att.get("lastSyncedAt"),
                            "errorType": err_t,
                        },
                        elapsed_ms=(time.monotonic() - t0) * 1000.0,
                        http_status=int(att.get("httpStatus") or 0),
                        error_type=err_t,
                        relogin_used=relogin_used,
                    )
                else:
                    emit_step_finish(
                        "attendance",
                        saved_att,
                        elapsed_ms=(time.monotonic() - t0) * 1000.0,
                        http_status=int(att.get("httpStatus") or 0),
                        error_type=classify_error_type(result=saved_att),
                        relogin_used=relogin_used,
                    )
            except PortalThrottledError as exc:
                if not throttled_exc_box:
                    throttled_exc_box.append(exc)
                saved_att = _safe_error_preserve("attendance", str(exc), "throttled")
                emit_step_finish("attendance", saved_att, elapsed_ms=(time.monotonic() - t0) * 1000.0, http_status=429, error_type="throttled")
            except PortalSessionExpiredError as exc:
                reauth_required_box[0] = True
                saved_att = _safe_error_preserve("attendance", str(exc), "session_expired")
                emit_step_finish("attendance", saved_att, elapsed_ms=(time.monotonic() - t0) * 1000.0, http_status=401, error_type="session_expired")
            except Exception as exc:
                err_t = classify_error_type(exc)
                saved_att = _safe_error_preserve("attendance", f"Attendance error: {type(exc).__name__}", err_t)
                emit_step_finish("attendance", saved_att, elapsed_ms=(time.monotonic() - t0) * 1000.0, error_type=err_t)

    def run_sz2_track() -> None:
        with sz2_step_lock:
            run_grades()

        for step_key, fn_factory in (
            ("exam_timetable", lambda s: fetch_exam_timetable(s)),
            ("seating", lambda s: fetch_seating(s)),
        ):
            if step_key not in target_set:
                continue
            with sz2_step_lock:
                t0 = time.monotonic()
                if throttled_exc_box:
                    saved = _safe_error_preserve(step_key, str(throttled_exc_box[0]), "throttled")
                    emit_step_finish(step_key, saved, elapsed_ms=0.0, http_status=429, error_type="throttled")
                    continue
                emit_step_start(step_key)
                try:
                    res, relogin_used = _run_with_relogin(step_key, "sz2", fn_factory)
                    saved = save_dataset_safely(db, norm_roll, step_key, res)
                    emit_step_finish(
                        step_key,
                        saved,
                        elapsed_ms=(time.monotonic() - t0) * 1000.0,
                        http_status=int(res.get("httpStatus") or 0),
                        error_type=classify_error_type(result=saved),
                        relogin_used=relogin_used,
                    )
                except PortalThrottledError as exc:
                    if not throttled_exc_box:
                        throttled_exc_box.append(exc)
                    saved = _safe_error_preserve(step_key, str(exc), "throttled")
                    emit_step_finish(step_key, saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, http_status=429, error_type="throttled")
                except PortalSessionExpiredError as exc:
                    reauth_required_box[0] = True
                    saved = _safe_error_preserve(step_key, str(exc), "session_expired")
                    emit_step_finish(step_key, saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, http_status=401, error_type="session_expired")
                except Exception as exc:
                    err_t = classify_error_type(exc)
                    saved = _safe_error_preserve(step_key, f"{step_key} error: {type(exc).__name__}", err_t)
                    emit_step_finish(step_key, saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, error_type=err_t)

    def run_schedule_track() -> None:
        if "holidays" not in target_set:
            return
        profile_done.wait(timeout=3.0)
        t0 = time.monotonic()
        emit_step_start("holidays")
        try:
            hol = fetch_holidays(
                semester_number=shared.get("semester_number"),
                programme=shared.get("programme") or "",
                configured_last_working_day=shared.get("configured_lwd"),
                portal_config=session_holder["current"].config,
            )
            saved = save_dataset_safely(db, norm_roll, "holidays", hol)
            emit_step_finish(
                "holidays",
                saved,
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                http_status=int(hol.get("httpStatus") or 0),
                error_type=classify_error_type(result=saved),
            )
        except Exception as exc:
            err_t = classify_error_type(exc)
            saved = _safe_error_preserve("holidays", f"Holidays error: {type(exc).__name__}", err_t)
            emit_step_finish("holidays", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, error_type=err_t)

    # Run profile first (touches both portals without any concurrent traffic),
    # then run sz1, sz2, and public schedule strictly serialized per portal.
    run_profile()
    with ThreadPoolExecutor(max_workers=3) as pool:
        f1 = pool.submit(run_sz1_track)
        f2 = pool.submit(run_sz2_track)
        f3 = pool.submit(run_schedule_track)
        for f in (f1, f2, f3):
            f.result()

    completed_count, failed_steps = _completed_and_failed()
    target_failed = [k for k in active_targets if steps_map[k]["state"] == "error"]
    overall_outcome = compute_sync_outcome(len(failed_steps), total_steps)
    target_all_failed = len(target_failed) == len(active_targets)

    # Update student sync status in DB (safely catching DB errors so summary still emits)
    synced_at = utc_now_iso()
    is_auth_only_failure = bool(
        reauth_required_box[0]
        and not throttled_exc_box
        and error_types_seen
        and all(e == "session_expired" for e in error_types_seen)
    )
    should_mark_failed = bool(failed_steps) and not is_auth_only_failure
    try:
        if throttled_exc_box and target_all_failed:
            db.set_sync_attempt_status(
                norm_roll, "portal_throttled", str(throttled_exc_box[0]), mark_failed=True
            )
            student = db.get_student(norm_roll) or {}
            synced_at = student.get("last_synced_at") or synced_at
        elif password_changed_box[0] and target_all_failed:
            db.set_sync_attempt_status(
                norm_roll,
                "session_expired",
                "Your PSG Tech portal password appears to have changed. Enter your new password to sync.",
                mark_failed=False,
            )
            student = db.get_student(norm_roll) or {}
            synced_at = student.get("last_synced_at") or synced_at
        elif reauth_required_box[0] and target_all_failed:
            db.set_sync_attempt_status(
                norm_roll,
                "session_expired",
                "Your portal session expired. Sign in again to refresh live data.",
                mark_failed=False,
            )
            student = db.get_student(norm_roll) or {}
            synced_at = student.get("last_synced_at") or synced_at
        elif len(failed_steps) == total_steps:
            db.set_sync_attempt_status(
                norm_roll,
                "portal_unavailable",
                "The college portal could not be reached. Showing cached data.",
                mark_failed=True,
            )
            student = db.get_student(norm_roll) or {}
            synced_at = student.get("last_synced_at") or synced_at
        else:
            sync_status = "partial" if failed_steps else "ok"
            sync_err = (
                f"{len(failed_steps)} dataset(s) could not refresh from the portal."
                if failed_steps
                else None
            )
            synced_at = db.set_last_synced(
                norm_roll,
                sync_status=sync_status,
                sync_error=sync_err,
                mark_successful=(not failed_steps),
                mark_manual_success=(not failed_steps and trigger == "manual"),
                mark_failed=should_mark_failed,
                clear_failed=(not failed_steps),
            )
    except Exception:
        pass

    err_code: str | None = None
    err_msg: str | None = None
    if throttled_exc_box:
        err_code = "portal_throttled"
        err_msg = str(throttled_exc_box[0])
    elif password_changed_box[0]:
        err_code = "password_changed"
        err_msg = (
            "Your PSG Tech portal password appears to have changed. "
            "Enter your new password to sync — CampusOS did not retry the old password."
        )
    elif reauth_required_box[0]:
        err_code = "reauth_required"
        err_msg = "Your portal session expired. Sign in again to refresh failed items."
    elif overall_outcome == "failed":
        err_code = "portal_unavailable"
        err_msg = "Sync failed across all datasets. Your cached data remains safe."

    if run_id:
        try:
            db.finish_sync_run(
                run_id,
                status=overall_outcome,
                steps=steps_map,
                failed_steps=failed_steps,
                error_code=err_code,
                error_message=err_msg,
                pruned_simulations_count=pruned_count_box[0],
            )
        except Exception:
            pass

    log_sync_run_summary(
        mode=mode,
        outcome=overall_outcome,
        succeeded=total_steps - len(failed_steps),
        failed=len(failed_steps),
        total=total_steps,
        elapsed_ms=(time.monotonic() - run_t0) * 1000.0,
        error_types=error_types_seen,
        relogin_used=any(bool(st["succeeded"]) for st in relogin_state.values()),
    )

    try:
        student_after = db.get_student(norm_roll) or {}
    except Exception:
        student_after = {}
    policy = compute_student_sync_policy(
        student_after,
        manual_cooldown_seconds=manual_cooldown_seconds,
        failed_retry_cooldown_seconds=failed_retry_cooldown_seconds,
        stale_threshold_hours=stale_threshold_hours,
    )

    summary = {
        "runId": run_id,
        "mode": mode,
        "trigger": trigger,
        "syncOutcome": overall_outcome,
        "lastSyncedAt": synced_at,
        "completedCount": completed_count,
        "totalCount": total_steps,
        "failedSteps": failed_steps,
        "reauthRequired": reauth_required_box[0],
        "passwordChangedRequired": password_changed_box[0],
        "errorCode": err_code,
        "errorMessage": err_msg,
        "prunedSimulationsCount": pruned_count_box[0],
        "datasets": [steps_map[k] for k in ALL_STEP_KEYS],
        **policy,
    }
    emit("sync_complete", summary)
    return summary


def _run_internal_marks_step(
    db: Database,
    sessions: PortalSessions,
    roll_number: str,
    semester_number: int | None,
    semester_label: str,
) -> dict[str, Any]:
    decoded_roll = decode_roll_number(roll_number)
    term_key = derive_academic_term_key(
        joining_year=decoded_roll.joining_year,
        semester_number=semester_number,
    )
    ca_pattern = db.resolve_ca_pattern_for_term(term_key)
    marks = fetch_internal_marks(
        sessions,
        semester_label=semester_label,
        ca_pattern=ca_pattern,
        term_key=term_key,
    )
    if isinstance(marks.get("data"), dict):
        marks["data"].setdefault("termKey", term_key)
    return marks


def stream_full_sync(
    db: Database,
    sessions: PortalSessions,
    roll_number: str,
    on_profile_ready: Callable[[str | None, str | None], None] | None = None,
) -> Iterator[str]:
    """Inline SSE generator wrapper around execute_full_sync (used for unit-test inline mode)."""
    ev_queue: queue.Queue[tuple[str, dict[str, Any]] | None] = queue.Queue()

    def orchestrate() -> None:
        try:
            execute_full_sync(
                db,
                sessions,
                roll_number,
                emit=lambda ev, data: ev_queue.put((ev, data)),
                on_profile_ready=on_profile_ready,
            )
        finally:
            ev_queue.put(None)

    worker = threading.Thread(target=orchestrate, daemon=True)
    worker.start()

    while True:
        item = ev_queue.get()
        if item is None:
            break
        ev_name, payload = item
        yield format_sse(ev_name, payload)


def retry_single_step(
    db: Database,
    sessions: PortalSessions,
    roll_number: str,
    step_key: str,
    *,
    relogin_fn: Callable[[], PortalSessions] | None = None,
    on_invalid_credentials: Callable[[], None] | None = None,
    on_sessions_rotated: Callable[[PortalSessions], None] | None = None,
) -> dict[str, Any]:
    """Retries a single failed dataset step with validation, atomic save, optional single consented re-login, and logging."""
    if step_key not in STEP_LABEL_MAP:
        raise ValueError(f"Unknown sync step: {step_key}")

    t0 = time.monotonic()
    norm_roll = roll_number.strip().upper()
    shared = _seed_shared_from_db(db, norm_roll)
    active_sessions = sessions
    relogin_used = False

    def _run_fetch(s: PortalSessions) -> tuple[dict[str, Any], tuple[bytes, str] | None]:
        if step_key == "profile":
            return fetch_profile_and_photo(s)
        if step_key == "grades":
            res, _ = fetch_grades(s)
            return res, None
        if step_key == "courses":
            return fetch_courses(s), None
        if step_key == "timetable":
            return fetch_timetable(s, credits_by_code=shared["credits_map"]), None
        if step_key == "internal_marks":
            return (
                _run_internal_marks_step(
                    db, s, norm_roll, shared.get("semester_number"), shared["semester_label"]
                ),
                None,
            )
        if step_key == "ca_timetable":
            return fetch_ca_timetable(s), None
        if step_key == "exam_timetable":
            return fetch_exam_timetable(s), None
        if step_key == "seating":
            return fetch_seating(s), None
        if step_key == "attendance":
            return fetch_attendance(s, course_name_map=shared["course_names"]), None
        if step_key == "holidays":
            return (
                fetch_holidays(
                    semester_number=shared.get("semester_number"),
                    programme=shared.get("programme") or "",
                    configured_last_working_day=shared.get("configured_lwd"),
                    portal_config=s.config,
                ),
                None,
            )
        raise ValueError(f"Unsupported step: {step_key}")

    try:
        res, photo = _run_fetch(active_sessions)
    except PortalSessionExpiredError as exc:
        if relogin_fn is None:
            if step_key == "attendance":
                try:
                    save_attendance_safely(
                        db,
                        norm_roll,
                        {"status": "error", "data": None, "message": str(exc), "errorType": "session_expired"},
                    )
                except Exception:
                    pass
            log_sync_step(
                step=step_key,
                http_status=401,
                status="error",
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                rows_parsed=0,
                error_type="session_expired",
                relogin=False,
            )
            raise
        try:
            active_sessions = relogin_fn()
        except InvalidCredentialsError:
            if on_invalid_credentials:
                try:
                    on_invalid_credentials()
                except Exception:
                    pass
            raise
        relogin_used = True
        if on_sessions_rotated:
            try:
                on_sessions_rotated(active_sessions)
            except Exception:
                pass
        res, photo = _run_fetch(active_sessions)

    if step_key == "attendance":
        saved_att, _ = save_attendance_safely(db, norm_roll, res)
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        if res.get("status") == "error":
            err_t = classify_error_type(result=res)
            log_sync_step(
                step=step_key,
                http_status=int(res.get("httpStatus") or 0),
                status="error",
                elapsed_ms=elapsed_ms,
                rows_parsed=0,
                error_type=err_t,
                relogin=relogin_used,
                preserved_cached=bool(saved_att.get("preservedCached")),
            )
            db.set_sync_attempt_status(
                norm_roll,
                "partial",
                res.get("message") or "Attendance sync failed.",
                mark_failed=True,
            )
            student = db.get_student(norm_roll) or {}
            last_synced = saved_att.get("lastSyncedAt") or student.get("last_synced_at") or utc_now_iso()
            return {
                "key": step_key,
                "label": STEP_LABEL_MAP[step_key],
                "status": "error",
                "state": "error",
                "errorType": err_t,
                "message": res.get("message") or "Attendance sync failed.",
                "lastSyncedAt": last_synced,
                "preservedCached": bool(saved_att.get("preservedCached")),
            }
        last_synced = db.set_last_synced(
            norm_roll,
            mark_successful=False,
            mark_manual_success=False,
            clear_failed=False,
        )
        log_sync_step(
            step=step_key,
            http_status=int(res.get("httpStatus") or 200),
            status=saved_att["status"],
            elapsed_ms=elapsed_ms,
            rows_parsed=count_parsed_rows(step_key, saved_att),
            error_type="none",
            relogin=relogin_used,
            preserved_cached=bool(saved_att.get("preservedCached")),
        )
        return {
            "key": step_key,
            "label": STEP_LABEL_MAP[step_key],
            "status": saved_att["status"],
            "state": "not_published" if saved_att["status"] == "not_published" else "done",
            "errorType": None,
            "message": saved_att.get("message"),
            "lastSyncedAt": saved_att.get("lastSyncedAt") or last_synced,
            "preservedCached": bool(saved_att.get("preservedCached")),
        }

    t_key = None
    if step_key == "internal_marks" and isinstance(res.get("data"), dict):
        t_key = res["data"].get("termKey")
    saved = save_dataset_safely(db, norm_roll, step_key, res, photo=photo, term_key=t_key)
    elapsed_ms = (time.monotonic() - t0) * 1000.0
    err_t = classify_error_type(result=saved)
    log_sync_step(
        step=step_key,
        http_status=int(res.get("httpStatus") or (200 if saved.get("status") != "error" else 0)),
        status=saved["status"],
        elapsed_ms=elapsed_ms,
        rows_parsed=count_parsed_rows(step_key, saved),
        error_type=err_t,
        relogin=relogin_used,
        preserved_cached=bool(saved.get("preservedCached")),
    )
    if saved.get("status") != "error":
        last_synced = db.set_last_synced(
            norm_roll,
            mark_successful=False,
            mark_manual_success=False,
            clear_failed=False,
        )
    else:
        db.set_sync_attempt_status(
            norm_roll,
            "partial",
            saved.get("message") or f"{STEP_LABEL_MAP[step_key]} sync failed.",
            mark_failed=True,
        )
        student = db.get_student(norm_roll) or {}
        last_synced = saved.get("lastSyncedAt") or student.get("last_synced_at") or utc_now_iso()
    return {
        "key": step_key,
        "label": STEP_LABEL_MAP[step_key],
        "status": saved["status"],
        "state": (
            "error"
            if saved["status"] == "error"
            else ("not_published" if saved["status"] == "not_published" else "done")
        ),
        "errorType": None if err_t == "none" else err_t,
        "message": saved.get("message"),
        "lastSyncedAt": saved.get("lastSyncedAt") or last_synced,
        "preservedCached": bool(saved.get("preservedCached")),
        "refreshedInRun": bool(saved["status"] == "ready" and not saved.get("preservedCached")),
    }


# ---------------------------------------------------------------------------
# Async Full Sync Orchestrator (Production Path)
# ---------------------------------------------------------------------------


async def _async_run_internal_marks_step(
    db: Database,
    sessions: AsyncPortalSessions,
    roll_number: str,
    semester_number: int | None,
    semester_label: str,
) -> dict[str, Any]:
    decoded_roll = decode_roll_number(roll_number)
    term_key = derive_academic_term_key(
        joining_year=decoded_roll.joining_year,
        semester_number=semester_number,
    )
    ca_pattern = await asyncio.to_thread(db.resolve_ca_pattern_for_term, term_key)
    marks = await async_fetch_internal_marks(
        sessions,
        semester_label=semester_label,
        ca_pattern=ca_pattern,
        term_key=term_key,
    )
    if isinstance(marks.get("data"), dict):
        marks["data"].setdefault("termKey", term_key)
    return marks


async def async_execute_full_sync(
    db: Database,
    sessions: AsyncPortalSessions,
    roll_number: str,
    *,
    emit: Callable[[str, dict[str, Any]], None],
    on_profile_ready: Callable[[str | None, str | None], None] | None = None,
    on_progress_heartbeat: Callable[[], None] | None = None,
    target_steps: list[str] | None = None,
    relogin_fn: Callable[[], Awaitable[AsyncPortalSessions | PortalSessions]] | None = None,
    portal_relogin_fn: Callable[[Literal["sz1", "sz2"]], Awaitable[Any]] | None = None,
    on_invalid_credentials: Callable[[], None] | None = None,
    on_sessions_rotated: Callable[[AsyncPortalSessions | PortalSessions], Any] | None = None,
    run_id: str | None = None,
    mode: str = "full",
    trigger: Literal["manual", "login", "auto", "retry"] = "manual",
    step_timeout_seconds: float = 45.0,
    manual_cooldown_seconds: int = 600,
    failed_retry_cooldown_seconds: int = 60,
    stale_threshold_hours: float = 6.0,
) -> dict[str, Any]:
    """
    Async full-or-partial dataset sync across Studzone 1, Studzone 2, and Academic Schedule:
    - Each portal's requests execute strictly sequentially within its own isolated session
      (zero overlapping/interleaved requests on Studzone1 or Studzone2).
    - Every dataset is validated before saving and persisted in ONE atomic transaction.
    - Mid-sync expired sessions trigger at most ONE auto re-login per expired portal
      (using the short-lived in-memory password for this sync, or consented encrypted password),
      resuming only the failed pages; wrong passwords are NEVER retried.
    - Emits PII-free structured step logs and updates persisted `sync_runs` progress.
    """
    run_t0 = time.monotonic()
    norm_roll = roll_number.strip().upper()
    active_targets = _normalize_target_steps(target_steps)
    target_set = set(active_targets)
    total_steps = len(SYNC_STEPS)

    sz2_step_lock = asyncio.Lock()
    relogin_locks: dict[str, asyncio.Lock] = {"sz1": asyncio.Lock(), "sz2": asyncio.Lock()}
    session_holder: dict[str, AsyncPortalSessions] = {"current": sessions}
    sessions_to_close: list[AsyncPortalSessions] = []
    clients_to_close: list[Any] = []
    portal_gen: dict[str, int] = {"sz1": 0, "sz2": 0}
    relogin_state: dict[str, dict[str, Any]] = {
        "sz1": {"attempted": False, "succeeded": False, "failed_reason": None},
        "sz2": {"attempted": False, "succeeded": False, "failed_reason": None},
    }
    expired_portals: set[str] = set()
    throttled_exc_box: list[PortalThrottledError] = []
    reauth_required_box = [False]
    password_changed_box = [False]
    pruned_count_box = [0]
    error_types_seen: list[str] = []

    steps_map = await asyncio.to_thread(_build_initial_steps_state, db, norm_roll, active_targets)
    shared = await asyncio.to_thread(_seed_shared_from_db, db, norm_roll)
    grades_done = asyncio.Event()
    profile_done = asyncio.Event()
    if "grades" not in target_set:
        grades_done.set()
    if "profile" not in target_set:
        profile_done.set()

    def _completed_and_failed() -> tuple[int, list[str]]:
        comp = 0
        failed: list[str] = []
        for k in ALL_STEP_KEYS:
            st = steps_map[k]["state"]
            if st in ("done", "not_published", "error"):
                comp += 1
            if st == "error":
                failed.append(k)
        return comp, failed

    emit(
        "sync_init",
        {
            "runId": run_id,
            "mode": mode,
            "targetSteps": active_targets,
            "steps": [
                {
                    "key": k,
                    "label": steps_map[k]["label"],
                    "state": steps_map[k]["state"],
                    "status": steps_map[k]["status"],
                    "lastSyncedAt": steps_map[k]["lastSyncedAt"],
                    "message": steps_map[k]["message"],
                    "errorType": steps_map[k]["errorType"],
                }
                for k in ALL_STEP_KEYS
            ],
            "startedAt": utc_now_iso(),
        },
    )

    async def _persist_run_progress() -> None:
        if not run_id:
            return
        snap_steps = {k: dict(v) for k, v in steps_map.items()}
        _, failed = _completed_and_failed()
        try:
            await asyncio.to_thread(
                db.update_sync_run_progress, run_id, steps=snap_steps, failed_steps=failed
            )
        except Exception:
            pass

    async def emit_step_start(key: str) -> None:
        if on_progress_heartbeat:
            try:
                on_progress_heartbeat()
            except Exception:
                pass
        steps_map[key]["state"] = "running"
        steps_map[key]["message"] = None
        steps_map[key]["errorType"] = None
        cc, _ = _completed_and_failed()
        emit(
            "step_update",
            {
                "runId": run_id,
                "key": key,
                "label": STEP_LABEL_MAP[key],
                "state": "running",
                "status": None,
                "message": None,
                "errorType": None,
                "lastSyncedAt": steps_map[key].get("lastSyncedAt"),
                "completedCount": cc,
                "totalCount": total_steps,
            },
        )
        await _persist_run_progress()

    async def emit_step_finish(
        key: str,
        result: dict[str, Any],
        *,
        elapsed_ms: float,
        http_status: int = 0,
        error_type: str = "none",
        relogin_used: bool = False,
        extra: dict[str, Any] | None = None,
    ) -> None:
        status_val = result.get("status", "error")
        msg = result.get("message")
        state = (
            "error"
            if status_val == "error"
            else ("not_published" if status_val == "not_published" else "done")
        )
        err_out = error_type if state == "error" else "none"
        rows_parsed = count_parsed_rows(key, result)
        preserved = bool(result.get("preservedCached"))

        log_sync_step(
            step=key,
            page=result.get("page") or STEP_DEFAULT_PAGES.get(key),
            http_status=http_status or int(result.get("httpStatus") or 0),
            status=status_val,
            elapsed_ms=elapsed_ms,
            rows_parsed=rows_parsed,
            error_type=err_out,
            retries=int(result.get("retries") or 0),
            relogin=relogin_used,
            preserved_cached=preserved,
        )

        last_synced = result.get("lastSyncedAt") or steps_map[key].get("lastSyncedAt")
        refreshed_in_run = bool(state == "done" and not preserved)
        steps_map[key].update(
            {
                "state": state,
                "status": status_val,
                "message": msg,
                "errorType": None if err_out == "none" else err_out,
                "lastSyncedAt": last_synced,
                "preservedCached": preserved,
                "refreshedInRun": refreshed_in_run,
                "elapsedMs": round(elapsed_ms, 1),
                "rowsParsed": rows_parsed,
            }
        )
        if err_out != "none":
            error_types_seen.append(err_out)
        cc, _ = _completed_and_failed()

        payload: dict[str, Any] = {
            "runId": run_id,
            "key": key,
            "label": STEP_LABEL_MAP[key],
            "state": state,
            "status": status_val,
            "message": msg,
            "errorType": None if err_out == "none" else err_out,
            "lastSyncedAt": last_synced,
            "preservedCached": preserved,
            "refreshedInRun": refreshed_in_run,
            "elapsedMs": round(elapsed_ms, 1),
            "rowsParsed": rows_parsed,
            "completedCount": cc,
            "totalCount": total_steps,
        }
        if extra:
            payload.update(extra)
        emit("step_update", payload)
        await _persist_run_progress()

    async def _try_single_relogin(
        portal_tag: str,
        failed_session: AsyncPortalSessions,
        used_gen: dict[str, int],
    ) -> bool:
        p: Literal["sz1", "sz2"] = "sz2" if portal_tag == "sz2" else "sz1"
        if portal_relogin_fn is None and relogin_fn is None:
            reauth_required_box[0] = True
            expired_portals.add(p)
            return False
        async with relogin_locks[p]:
            # If another step already recovered portal `p` AFTER we started, reuse it!
            if relogin_state[p]["attempted"]:
                if relogin_state[p]["succeeded"] and (
                    portal_gen[p] > used_gen[p] or session_holder["current"] is not failed_session
                ):
                    return True
                reauth_required_box[0] = True
                expired_portals.add(p)
                return False
            relogin_state[p]["attempted"] = True
            try:
                if portal_relogin_fn is not None:
                    res_login = await portal_relogin_fn(p)
                    if isinstance(res_login, AsyncPortalSessions):
                        new_client = res_login.sz1 if p == "sz1" else res_login.sz2
                        other_client = res_login.sz2 if p == "sz1" else res_login.sz1
                        old_client = session_holder["current"].replace_portal_client(p, new_client)
                        clients_to_close.append(old_client)
                        clients_to_close.append(other_client)
                    else:
                        old_client = session_holder["current"].replace_portal_client(p, res_login)
                        clients_to_close.append(old_client)
                    portal_gen[p] += 1
                    relogin_state[p]["succeeded"] = True
                else:
                    assert relogin_fn is not None
                    fresh = await relogin_fn()
                    if not isinstance(fresh, AsyncPortalSessions):
                        raise RuntimeError("Relogin returned incompatible session type")
                    session_holder["current"] = fresh
                    portal_gen["sz1"] += 1
                    portal_gen["sz2"] += 1
                    relogin_state["sz1"]["attempted"] = True
                    relogin_state["sz2"]["attempted"] = True
                    relogin_state["sz1"]["succeeded"] = True
                    relogin_state["sz2"]["succeeded"] = True
                    if fresh is not sessions:
                        sessions_to_close.append(fresh)
                if on_sessions_rotated:
                    try:
                        maybe_coro = on_sessions_rotated(session_holder["current"])
                        if inspect.isawaitable(maybe_coro):
                            await maybe_coro
                    except Exception:
                        pass
                return True
            except InvalidCredentialsError as exc:
                relogin_state[p]["succeeded"] = False
                relogin_state[p]["failed_reason"] = str(exc)
                reauth_required_box[0] = True
                password_changed_box[0] = True
                expired_portals.add("sz1")
                expired_portals.add("sz2")
                if on_invalid_credentials:
                    try:
                        on_invalid_credentials()
                    except Exception:
                        pass
                return False
            except (CaptchaRequiredError, PortalThrottledError) as exc:
                relogin_state[p]["succeeded"] = False
                relogin_state[p]["failed_reason"] = str(exc)
                reauth_required_box[0] = True
                expired_portals.add(p)
                if isinstance(exc, PortalThrottledError) and not throttled_exc_box:
                    throttled_exc_box.append(exc)
                return False
            except Exception as exc:
                relogin_state[p]["succeeded"] = False
                relogin_state[p]["failed_reason"] = str(exc)
                reauth_required_box[0] = True
                expired_portals.add(p)
                return False

    async def _safe_error_preserve(key: str, err_msg: str, err_type: str) -> dict[str, Any]:
        """Never re-crashes on DB error; returns cached-safe error result."""
        if key == "attendance":
            try:
                saved_att, _ = await asyncio.to_thread(
                    save_attendance_safely,
                    db,
                    norm_roll,
                    {"status": "error", "data": None, "message": err_msg, "errorType": err_type},
                )
                return {
                    "status": "error",
                    "data": saved_att.get("data"),
                    "message": (
                        f"{err_msg} ({saved_att.get('message')})"
                        if saved_att.get("preservedCached") and saved_att.get("message")
                        else err_msg
                    ),
                    "errorType": err_type,
                    "preservedCached": bool(saved_att.get("preservedCached")),
                    "lastSyncedAt": saved_att.get("lastSyncedAt"),
                }
            except Exception:
                return {
                    "status": "error",
                    "data": None,
                    "message": err_msg,
                    "errorType": err_type,
                    "preservedCached": False,
                    "lastSyncedAt": steps_map[key].get("lastSyncedAt"),
                }
        try:
            return await asyncio.to_thread(
                save_dataset_safely,
                db,
                norm_roll,
                key,
                {"status": "error", "data": None, "message": err_msg, "errorType": err_type},
            )
        except Exception:
            return {
                "status": "error",
                "data": None,
                "message": err_msg,
                "errorType": err_type,
                "preservedCached": False,
                "lastSyncedAt": steps_map[key].get("lastSyncedAt"),
            }

    async def _run_with_relogin(
        key: str,
        portal_tag: str,
        coro_factory: Callable[[AsyncPortalSessions], Awaitable[Any]],
    ) -> tuple[Any, bool]:
        if portal_tag in expired_portals:
            raise PortalSessionExpiredError(
                "Portal session expired. Please sign in again.", portal=portal_tag  # type: ignore[arg-type]
            )
        recovered_portals: set[str] = set()
        relogin_used = False
        while True:
            used_session = session_holder["current"]
            used_gen = dict(portal_gen)
            try:
                res = await asyncio.wait_for(
                    coro_factory(used_session),
                    timeout=step_timeout_seconds,
                )
                return res, relogin_used
            except PortalSessionExpiredError as exc:
                p = exc.portal if exc.portal in ("sz1", "sz2") else portal_tag
                if p in recovered_portals:
                    reauth_required_box[0] = True
                    expired_portals.add(p)
                    raise
                if await _try_single_relogin(p, used_session, used_gen):
                    recovered_portals.add(p)
                    relogin_used = True
                    continue
                raise

    async def run_profile() -> None:
        if "profile" not in target_set:
            return
        t0 = time.monotonic()
        await emit_step_start("profile")
        dept_extra: dict[str, Any] = {}
        try:
            (res, photo), relogin_used = await _run_with_relogin(
                "profile", "sz1", lambda s: async_fetch_profile_and_photo(s)
            )
            saved = await asyncio.to_thread(
                save_dataset_safely, db, norm_roll, "profile", res, photo=photo
            )
            if saved.get("status") == "ready" and isinstance(saved.get("data"), dict):
                pdata = saved["data"]
                shared["semester_number"] = pdata.get("semesterNumber")
                shared["semester_label"] = pdata.get("semesterLabel") or "Current Semester"
                shared["programme"] = pdata.get("programme") or ""
                shared["department_code"] = pdata.get("departmentCode")
                shared["department_name"] = pdata.get("departmentName") or pdata.get("programme") or ""
                dept_extra = {
                    "departmentCode": shared["department_code"],
                    "departmentName": shared["department_name"] or None,
                }
                if on_profile_ready:
                    try:
                        on_profile_ready(shared["department_code"], shared["department_name"])
                    except Exception:
                        pass
            await emit_step_finish(
                "profile",
                saved,
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                http_status=int(res.get("httpStatus") or 0),
                error_type=classify_error_type(result=saved),
                relogin_used=relogin_used,
                extra=dept_extra or None,
            )
        except PortalThrottledError as exc:
            if not throttled_exc_box:
                throttled_exc_box.append(exc)
            saved = await _safe_error_preserve("profile", str(exc), "throttled")
            await emit_step_finish("profile", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, http_status=429, error_type="throttled")
        except PortalSessionExpiredError as exc:
            reauth_required_box[0] = True
            saved = await _safe_error_preserve("profile", str(exc), "session_expired")
            await emit_step_finish("profile", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, http_status=401, error_type="session_expired")
        except asyncio.TimeoutError:
            saved = await _safe_error_preserve("profile", "Profile sync timed out.", "timeout")
            await emit_step_finish("profile", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, error_type="timeout")
        except Exception as exc:
            err_t = classify_error_type(exc)
            msg = "Database error while saving profile." if err_t == "database_error" else f"Profile error: {type(exc).__name__}"
            saved = await _safe_error_preserve("profile", msg, err_t)
            await emit_step_finish("profile", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, error_type=err_t)
        finally:
            profile_done.set()

    async def run_grades() -> None:
        if "grades" not in target_set:
            return
        t0 = time.monotonic()
        await emit_step_start("grades")
        try:
            (res, raw_cs), relogin_used = await _run_with_relogin(
                "grades", "sz2", lambda s: async_fetch_grades(s)
            )
            shared["raw_cs_html"] = raw_cs
            saved = await asyncio.to_thread(save_dataset_safely, db, norm_roll, "grades", res)
            await emit_step_finish(
                "grades",
                saved,
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                http_status=int(res.get("httpStatus") or 0),
                error_type=classify_error_type(result=saved),
                relogin_used=relogin_used,
            )
        except PortalThrottledError as exc:
            if not throttled_exc_box:
                throttled_exc_box.append(exc)
            saved = await _safe_error_preserve("grades", str(exc), "throttled")
            await emit_step_finish("grades", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, http_status=429, error_type="throttled")
        except PortalSessionExpiredError as exc:
            reauth_required_box[0] = True
            saved = await _safe_error_preserve("grades", str(exc), "session_expired")
            await emit_step_finish("grades", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, http_status=401, error_type="session_expired")
        except asyncio.TimeoutError:
            saved = await _safe_error_preserve("grades", "Grades sync timed out.", "timeout")
            await emit_step_finish("grades", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, error_type="timeout")
        except Exception as exc:
            err_t = classify_error_type(exc)
            msg = "Database error while saving grades." if err_t == "database_error" else f"Grades error: {type(exc).__name__}"
            saved = await _safe_error_preserve("grades", msg, err_t)
            await emit_step_finish("grades", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, error_type=err_t)
        finally:
            grades_done.set()

    async def run_courses() -> None:
        if "courses" not in target_set:
            return
        try:
            await asyncio.wait_for(grades_done.wait(), timeout=20.0)
        except asyncio.TimeoutError:
            pass
        t0 = time.monotonic()
        await emit_step_start("courses")
        try:
            if shared.get("raw_cs_html") is None:
                async with sz2_step_lock:
                    if "sz2" in expired_portals:
                        raise PortalSessionExpiredError(
                            "Portal session expired. Please sign in again.", portal="sz2"
                        )
                    res, relogin_used = await _run_with_relogin(
                        "courses",
                        "sz1",
                        lambda s: async_fetch_courses(s, course_selection_html=shared.get("raw_cs_html")),
                    )
            else:
                res, relogin_used = await _run_with_relogin(
                    "courses",
                    "sz1",
                    lambda s: async_fetch_courses(s, course_selection_html=shared.get("raw_cs_html")),
                )
            if res.get("status") == "ready" and isinstance(res.get("data"), dict):
                for c in res["data"].get("courses", []):
                    shared["course_names"][c["code"]] = c["name"]
                    shared["credits_map"][c["code"]] = c.get("credits", 0)
            saved = await asyncio.to_thread(save_dataset_safely, db, norm_roll, "courses", res)
            await emit_step_finish(
                "courses",
                saved,
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                http_status=int(res.get("httpStatus") or 0),
                error_type=classify_error_type(result=saved),
                relogin_used=relogin_used,
            )
        except PortalThrottledError as exc:
            if not throttled_exc_box:
                throttled_exc_box.append(exc)
            saved = await _safe_error_preserve("courses", str(exc), "throttled")
            await emit_step_finish("courses", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, http_status=429, error_type="throttled")
        except PortalSessionExpiredError as exc:
            reauth_required_box[0] = True
            saved = await _safe_error_preserve("courses", str(exc), "session_expired")
            await emit_step_finish("courses", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, http_status=401, error_type="session_expired")
        except asyncio.TimeoutError:
            saved = await _safe_error_preserve("courses", "Courses sync timed out.", "timeout")
            await emit_step_finish("courses", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, error_type="timeout")
        except Exception as exc:
            err_t = classify_error_type(exc)
            msg = "Database error while saving courses." if err_t == "database_error" else f"Courses error: {type(exc).__name__}"
            saved = await _safe_error_preserve("courses", msg, err_t)
            await emit_step_finish("courses", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, error_type=err_t)

    async def run_sz1_track() -> None:
        if throttled_exc_box:
            for rem_key in ("internal_marks", "ca_timetable", "courses", "timetable", "attendance"):
                if rem_key in target_set and steps_map[rem_key]["state"] == "pending":
                    saved = await _safe_error_preserve(rem_key, str(throttled_exc_box[0]), "throttled")
                    await emit_step_finish(rem_key, saved, elapsed_ms=0.0, http_status=429, error_type="throttled")
            return

        for step_key, coro_factory in (
            (
                "internal_marks",
                lambda s: _async_run_internal_marks_step(
                    db,
                    s,
                    norm_roll,
                    shared.get("semester_number"),
                    shared["semester_label"],
                ),
            ),
            ("ca_timetable", lambda s: async_fetch_ca_timetable(s)),
        ):
            if step_key not in target_set:
                continue
            t0 = time.monotonic()
            if throttled_exc_box:
                saved = await _safe_error_preserve(step_key, str(throttled_exc_box[0]), "throttled")
                await emit_step_finish(step_key, saved, elapsed_ms=0.0, http_status=429, error_type="throttled")
                continue
            await emit_step_start(step_key)
            try:
                res, relogin_used = await _run_with_relogin(step_key, "sz1", coro_factory)
                t_key = None
                if step_key == "internal_marks" and isinstance(res.get("data"), dict):
                    t_key = res["data"].get("termKey")
                saved = await asyncio.to_thread(
                    save_dataset_safely, db, norm_roll, step_key, res, term_key=t_key
                )
                await emit_step_finish(
                    step_key,
                    saved,
                    elapsed_ms=(time.monotonic() - t0) * 1000.0,
                    http_status=int(res.get("httpStatus") or 0),
                    error_type=classify_error_type(result=saved),
                    relogin_used=relogin_used,
                )
            except PortalThrottledError as exc:
                if not throttled_exc_box:
                    throttled_exc_box.append(exc)
                saved = await _safe_error_preserve(step_key, str(exc), "throttled")
                await emit_step_finish(step_key, saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, http_status=429, error_type="throttled")
            except PortalSessionExpiredError as exc:
                reauth_required_box[0] = True
                saved = await _safe_error_preserve(step_key, str(exc), "session_expired")
                await emit_step_finish(step_key, saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, http_status=401, error_type="session_expired")
            except asyncio.TimeoutError:
                saved = await _safe_error_preserve(step_key, f"{STEP_LABEL_MAP[step_key]} timed out.", "timeout")
                await emit_step_finish(step_key, saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, error_type="timeout")
            except Exception as exc:
                err_t = classify_error_type(exc)
                msg = (
                    f"Database error while saving {step_key}."
                    if err_t == "database_error"
                    else f"{step_key} error: {type(exc).__name__}"
                )
                saved = await _safe_error_preserve(step_key, msg, err_t)
                await emit_step_finish(step_key, saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, error_type=err_t)

        await run_courses()

        if "timetable" in target_set:
            t0 = time.monotonic()
            if throttled_exc_box:
                saved = await _safe_error_preserve("timetable", str(throttled_exc_box[0]), "throttled")
                await emit_step_finish("timetable", saved, elapsed_ms=0.0, http_status=429, error_type="throttled")
            else:
                await emit_step_start("timetable")
                try:
                    res, relogin_used = await _run_with_relogin(
                        "timetable",
                        "sz1",
                        lambda s: async_fetch_timetable(s, credits_by_code=shared["credits_map"]),
                    )
                    saved = await asyncio.to_thread(save_dataset_safely, db, norm_roll, "timetable", res)
                    await emit_step_finish(
                        "timetable",
                        saved,
                        elapsed_ms=(time.monotonic() - t0) * 1000.0,
                        http_status=int(res.get("httpStatus") or 0),
                        error_type=classify_error_type(result=saved),
                        relogin_used=relogin_used,
                    )
                except PortalThrottledError as exc:
                    if not throttled_exc_box:
                        throttled_exc_box.append(exc)
                    saved = await _safe_error_preserve("timetable", str(exc), "throttled")
                    await emit_step_finish("timetable", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, http_status=429, error_type="throttled")
                except PortalSessionExpiredError as exc:
                    reauth_required_box[0] = True
                    saved = await _safe_error_preserve("timetable", str(exc), "session_expired")
                    await emit_step_finish("timetable", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, http_status=401, error_type="session_expired")
                except asyncio.TimeoutError:
                    saved = await _safe_error_preserve("timetable", f"{STEP_LABEL_MAP['timetable']} timed out.", "timeout")
                    await emit_step_finish("timetable", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, error_type="timeout")
                except Exception as exc:
                    err_t = classify_error_type(exc)
                    msg = (
                        "Database error while saving timetable."
                        if err_t == "database_error"
                        else f"timetable error: {type(exc).__name__}"
                    )
                    saved = await _safe_error_preserve("timetable", msg, err_t)
                    await emit_step_finish("timetable", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, error_type=err_t)

        if "attendance" in target_set:
            t0 = time.monotonic()
            if throttled_exc_box:
                saved = await _safe_error_preserve("attendance", str(throttled_exc_box[0]), "throttled")
                await emit_step_finish("attendance", saved, elapsed_ms=0.0, http_status=429, error_type="throttled")
                return
            await emit_step_start("attendance")
            try:
                att, relogin_used = await _run_with_relogin(
                    "attendance",
                    "sz1",
                    lambda s: async_fetch_attendance(s, course_name_map=shared["course_names"]),
                )
                saved_att, pruned = await asyncio.to_thread(
                    save_attendance_safely, db, norm_roll, att
                )
                pruned_count_box[0] = pruned
                if att.get("status") == "error":
                    err_t = classify_error_type(result=att)
                    await emit_step_finish(
                        "attendance",
                        {
                            "status": "error",
                            "data": saved_att.get("data"),
                            "message": f"{att.get('message') or 'Portal unavailable'} (showing cached data)",
                            "preservedCached": bool(saved_att.get("preservedCached")),
                            "lastSyncedAt": saved_att.get("lastSyncedAt"),
                            "errorType": err_t,
                        },
                        elapsed_ms=(time.monotonic() - t0) * 1000.0,
                        http_status=int(att.get("httpStatus") or 0),
                        error_type=err_t,
                        relogin_used=relogin_used,
                    )
                else:
                    await emit_step_finish(
                        "attendance",
                        saved_att,
                        elapsed_ms=(time.monotonic() - t0) * 1000.0,
                        http_status=int(att.get("httpStatus") or 0),
                        error_type=classify_error_type(result=saved_att),
                        relogin_used=relogin_used,
                    )
            except PortalThrottledError as exc:
                if not throttled_exc_box:
                    throttled_exc_box.append(exc)
                saved_att = await _safe_error_preserve("attendance", str(exc), "throttled")
                await emit_step_finish("attendance", saved_att, elapsed_ms=(time.monotonic() - t0) * 1000.0, http_status=429, error_type="throttled")
            except PortalSessionExpiredError as exc:
                reauth_required_box[0] = True
                saved_att = await _safe_error_preserve("attendance", str(exc), "session_expired")
                await emit_step_finish("attendance", saved_att, elapsed_ms=(time.monotonic() - t0) * 1000.0, http_status=401, error_type="session_expired")
            except asyncio.TimeoutError:
                saved_att = await _safe_error_preserve("attendance", "Attendance sync timed out.", "timeout")
                await emit_step_finish("attendance", saved_att, elapsed_ms=(time.monotonic() - t0) * 1000.0, error_type="timeout")
            except Exception as exc:
                err_t = classify_error_type(exc)
                msg = (
                    "Database error while saving attendance."
                    if err_t == "database_error"
                    else f"Attendance error: {type(exc).__name__}"
                )
                saved_att = await _safe_error_preserve("attendance", msg, err_t)
                await emit_step_finish("attendance", saved_att, elapsed_ms=(time.monotonic() - t0) * 1000.0, error_type=err_t)

    async def run_sz2_track() -> None:
        async with sz2_step_lock:
            await run_grades()

        for step_key, coro_factory in (
            ("exam_timetable", lambda s: async_fetch_exam_timetable(s)),
            ("seating", lambda s: async_fetch_seating(s)),
        ):
            if step_key not in target_set:
                continue
            async with sz2_step_lock:
                t0 = time.monotonic()
                if throttled_exc_box:
                    saved = await _safe_error_preserve(step_key, str(throttled_exc_box[0]), "throttled")
                    await emit_step_finish(step_key, saved, elapsed_ms=0.0, http_status=429, error_type="throttled")
                    continue
                await emit_step_start(step_key)
                try:
                    res, relogin_used = await _run_with_relogin(step_key, "sz2", coro_factory)
                    saved = await asyncio.to_thread(save_dataset_safely, db, norm_roll, step_key, res)
                    await emit_step_finish(
                        step_key,
                        saved,
                        elapsed_ms=(time.monotonic() - t0) * 1000.0,
                        http_status=int(res.get("httpStatus") or 0),
                        error_type=classify_error_type(result=saved),
                        relogin_used=relogin_used,
                    )
                except PortalThrottledError as exc:
                    if not throttled_exc_box:
                        throttled_exc_box.append(exc)
                    saved = await _safe_error_preserve(step_key, str(exc), "throttled")
                    await emit_step_finish(step_key, saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, http_status=429, error_type="throttled")
                except PortalSessionExpiredError as exc:
                    reauth_required_box[0] = True
                    saved = await _safe_error_preserve(step_key, str(exc), "session_expired")
                    await emit_step_finish(step_key, saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, http_status=401, error_type="session_expired")
                except asyncio.TimeoutError:
                    saved = await _safe_error_preserve(step_key, f"{STEP_LABEL_MAP[step_key]} timed out.", "timeout")
                    await emit_step_finish(step_key, saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, error_type="timeout")
                except Exception as exc:
                    err_t = classify_error_type(exc)
                    msg = (
                        f"Database error while saving {step_key}."
                        if err_t == "database_error"
                        else f"{step_key} error: {type(exc).__name__}"
                    )
                    saved = await _safe_error_preserve(step_key, msg, err_t)
                    await emit_step_finish(step_key, saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, error_type=err_t)

    async def run_schedule_track() -> None:
        if "holidays" not in target_set:
            return
        try:
            await asyncio.wait_for(profile_done.wait(), timeout=3.0)
        except asyncio.TimeoutError:
            pass
        t0 = time.monotonic()
        await emit_step_start("holidays")
        try:
            hol = await asyncio.wait_for(
                async_fetch_holidays(
                    semester_number=shared.get("semester_number"),
                    programme=shared.get("programme") or "",
                    configured_last_working_day=shared.get("configured_lwd"),
                    portal_config=session_holder["current"].config,
                    connection_cap=session_holder["current"].connection_cap,
                ),
                timeout=step_timeout_seconds,
            )
            saved = await asyncio.to_thread(save_dataset_safely, db, norm_roll, "holidays", hol)
            await emit_step_finish(
                "holidays",
                saved,
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                http_status=int(hol.get("httpStatus") or 0),
                error_type=classify_error_type(result=saved),
            )
        except PortalThrottledError as exc:
            if not throttled_exc_box:
                throttled_exc_box.append(exc)
            saved = await _safe_error_preserve("holidays", str(exc), "throttled")
            await emit_step_finish("holidays", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, http_status=429, error_type="throttled")
        except asyncio.TimeoutError:
            saved = await _safe_error_preserve("holidays", "Academic schedule timed out.", "timeout")
            await emit_step_finish("holidays", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, error_type="timeout")
        except Exception as exc:
            err_t = classify_error_type(exc)
            msg = (
                "Database error while saving holidays."
                if err_t == "database_error"
                else f"Holidays error: {type(exc).__name__}"
            )
            saved = await _safe_error_preserve("holidays", msg, err_t)
            await emit_step_finish("holidays", saved, elapsed_ms=(time.monotonic() - t0) * 1000.0, error_type=err_t)

    try:
        # Run profile first (alone, zero concurrent portal traffic), then run
        # sz1, sz2, and public schedule strictly serialized per portal.
        await run_profile()
        await asyncio.gather(
            run_sz1_track(),
            run_sz2_track(),
            run_schedule_track(),
        )
    finally:
        # Persist any rotated cookies BEFORE closing newly created re-login clients
        if on_sessions_rotated and not reauth_required_box[0]:
            try:
                maybe_coro = on_sessions_rotated(session_holder["current"])
                if inspect.isawaitable(maybe_coro):
                    await maybe_coro
            except Exception:
                pass
        for s_close in sessions_to_close:
            if s_close is not sessions and isinstance(s_close, AsyncPortalSessions):
                try:
                    await s_close.aclose()
                except Exception:
                    pass
        for c_close in clients_to_close:
            close_fn = getattr(c_close, "aclose", None)
            if callable(close_fn):
                try:
                    await close_fn()
                except Exception:
                    pass

    completed_count, failed_steps = _completed_and_failed()
    target_failed = [k for k in active_targets if steps_map[k]["state"] == "error"]
    overall_outcome = compute_sync_outcome(len(failed_steps), total_steps)
    target_all_failed = len(target_failed) == len(active_targets)

    synced_at = utc_now_iso()
    is_auth_only_failure = bool(
        reauth_required_box[0]
        and not throttled_exc_box
        and error_types_seen
        and all(e == "session_expired" for e in error_types_seen)
    )
    should_mark_failed = bool(failed_steps) and not is_auth_only_failure
    try:
        if throttled_exc_box and target_all_failed:
            await asyncio.to_thread(
                db.set_sync_attempt_status,
                norm_roll,
                "portal_throttled",
                str(throttled_exc_box[0]),
                mark_failed=True,
            )
            student = await asyncio.to_thread(db.get_student, norm_roll) or {}
            synced_at = student.get("last_synced_at") or synced_at
        elif password_changed_box[0] and target_all_failed:
            await asyncio.to_thread(
                db.set_sync_attempt_status,
                norm_roll,
                "session_expired",
                "Your PSG Tech portal password appears to have changed. Enter your new password to sync.",
                mark_failed=False,
            )
            student = await asyncio.to_thread(db.get_student, norm_roll) or {}
            synced_at = student.get("last_synced_at") or synced_at
        elif reauth_required_box[0] and target_all_failed:
            await asyncio.to_thread(
                db.set_sync_attempt_status,
                norm_roll,
                "session_expired",
                "Your portal session expired. Sign in again to refresh live data.",
                mark_failed=False,
            )
            student = await asyncio.to_thread(db.get_student, norm_roll) or {}
            synced_at = student.get("last_synced_at") or synced_at
        elif len(failed_steps) == total_steps:
            await asyncio.to_thread(
                db.set_sync_attempt_status,
                norm_roll,
                "portal_unavailable",
                "The college portal could not be reached. Showing cached data.",
                mark_failed=True,
            )
            student = await asyncio.to_thread(db.get_student, norm_roll) or {}
            synced_at = student.get("last_synced_at") or synced_at
        else:
            sync_status = "partial" if failed_steps else "ok"
            sync_err = (
                f"{len(failed_steps)} dataset(s) could not refresh from the portal."
                if failed_steps
                else None
            )
            synced_at = await asyncio.to_thread(
                db.set_last_synced,
                norm_roll,
                sync_status=sync_status,
                sync_error=sync_err,
                mark_successful=(not failed_steps),
                mark_manual_success=(not failed_steps and trigger == "manual"),
                mark_failed=should_mark_failed,
                clear_failed=(not failed_steps),
            )
    except Exception:
        pass

    err_code: str | None = None
    err_msg: str | None = None
    retry_after: int | None = None
    if throttled_exc_box:
        err_code = "portal_throttled"
        err_msg = str(throttled_exc_box[0])
        retry_after = throttled_exc_box[0].retry_after
    elif password_changed_box[0]:
        err_code = "password_changed"
        err_msg = (
            "Your PSG Tech portal password appears to have changed. "
            "Enter your new password to sync — CampusOS did not retry the old password."
        )
    elif reauth_required_box[0]:
        err_code = "reauth_required"
        err_msg = "Your portal session expired. Sign in again to refresh failed items."
    elif overall_outcome == "failed":
        err_code = "portal_unavailable"
        err_msg = "Sync failed across all datasets. Your cached data remains safe."

    if run_id:
        try:
            await asyncio.to_thread(
                db.finish_sync_run,
                run_id,
                status=overall_outcome,
                steps=steps_map,
                failed_steps=failed_steps,
                error_code=err_code,
                error_message=err_msg,
                pruned_simulations_count=pruned_count_box[0],
            )
        except Exception:
            pass

    log_sync_run_summary(
        mode=mode,
        outcome=overall_outcome,
        succeeded=total_steps - len(failed_steps),
        failed=len(failed_steps),
        total=total_steps,
        elapsed_ms=(time.monotonic() - run_t0) * 1000.0,
        error_types=error_types_seen,
        relogin_used=any(bool(st["succeeded"]) for st in relogin_state.values()),
    )

    try:
        student_after = await asyncio.to_thread(db.get_student, norm_roll) or {}
    except Exception:
        student_after = {}
    policy = compute_student_sync_policy(
        student_after,
        manual_cooldown_seconds=manual_cooldown_seconds,
        failed_retry_cooldown_seconds=failed_retry_cooldown_seconds,
        stale_threshold_hours=stale_threshold_hours,
    )

    summary: dict[str, Any] = {
        "runId": run_id,
        "mode": mode,
        "trigger": trigger,
        "syncOutcome": overall_outcome,
        "lastSyncedAt": synced_at,
        "completedCount": completed_count,
        "totalCount": total_steps,
        "failedSteps": failed_steps,
        "reauthRequired": reauth_required_box[0],
        "passwordChangedRequired": password_changed_box[0],
        "errorCode": err_code,
        "errorMessage": err_msg,
        "retryAfter": retry_after,
        "prunedSimulationsCount": pruned_count_box[0],
        "datasets": [steps_map[k] for k in ALL_STEP_KEYS],
        **policy,
    }
    emit("sync_complete", summary)
    return summary


async def async_retry_single_step(
    db: Database,
    sessions: AsyncPortalSessions,
    roll_number: str,
    step_key: str,
    *,
    relogin_fn: Callable[[], Awaitable[AsyncPortalSessions | PortalSessions]] | None = None,
    on_invalid_credentials: Callable[[], None] | None = None,
    on_sessions_rotated: Callable[[AsyncPortalSessions | PortalSessions], Any] | None = None,
) -> dict[str, Any]:
    """Async retry of a single dataset step with validation, atomic save, optional single consented re-login, and logging."""
    if step_key not in STEP_LABEL_MAP:
        raise ValueError(f"Unknown sync step: {step_key}")

    t0 = time.monotonic()
    norm_roll = roll_number.strip().upper()
    shared = await asyncio.to_thread(_seed_shared_from_db, db, norm_roll)
    active_sessions = sessions
    relogin_used = False

    async def _run_fetch(s: AsyncPortalSessions) -> tuple[dict[str, Any], tuple[bytes, str] | None]:
        if step_key == "profile":
            return await async_fetch_profile_and_photo(s)
        if step_key == "grades":
            res, _ = await async_fetch_grades(s)
            return res, None
        if step_key == "courses":
            return await async_fetch_courses(s), None
        if step_key == "timetable":
            return await async_fetch_timetable(s, credits_by_code=shared["credits_map"]), None
        if step_key == "internal_marks":
            return (
                await _async_run_internal_marks_step(
                    db, s, norm_roll, shared.get("semester_number"), shared["semester_label"]
                ),
                None,
            )
        if step_key == "ca_timetable":
            return await async_fetch_ca_timetable(s), None
        if step_key == "exam_timetable":
            return await async_fetch_exam_timetable(s), None
        if step_key == "seating":
            return await async_fetch_seating(s), None
        if step_key == "attendance":
            return await async_fetch_attendance(s, course_name_map=shared["course_names"]), None
        if step_key == "holidays":
            return (
                await async_fetch_holidays(
                    semester_number=shared.get("semester_number"),
                    programme=shared.get("programme") or "",
                    configured_last_working_day=shared.get("configured_lwd"),
                    portal_config=s.config,
                    connection_cap=s.connection_cap,
                ),
                None,
            )
        raise ValueError(f"Unsupported step: {step_key}")

    try:
        res, photo = await _run_fetch(active_sessions)
    except PortalSessionExpiredError as exc:
        if relogin_fn is None:
            if step_key == "attendance":
                try:
                    await asyncio.to_thread(
                        save_attendance_safely,
                        db,
                        norm_roll,
                        {"status": "error", "data": None, "message": str(exc), "errorType": "session_expired"},
                    )
                except Exception:
                    pass
            log_sync_step(
                step=step_key,
                http_status=401,
                status="error",
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                rows_parsed=0,
                error_type="session_expired",
                relogin=False,
            )
            raise
        try:
            fresh = await relogin_fn()
        except InvalidCredentialsError:
            if on_invalid_credentials:
                try:
                    on_invalid_credentials()
                except Exception:
                    pass
            raise
        if not isinstance(fresh, AsyncPortalSessions):
            raise
        relogin_used = True
        old = active_sessions
        active_sessions = fresh
        if on_sessions_rotated:
            try:
                maybe_coro = on_sessions_rotated(active_sessions)
                if inspect.isawaitable(maybe_coro):
                    await maybe_coro
            except Exception:
                pass
        if old is not active_sessions:
            try:
                await old.aclose()
            except Exception:
                pass
        res, photo = await _run_fetch(active_sessions)

    if on_sessions_rotated:
        try:
            maybe_coro = on_sessions_rotated(active_sessions)
            if inspect.isawaitable(maybe_coro):
                await maybe_coro
        except Exception:
            pass

    if active_sessions is not sessions and isinstance(active_sessions, AsyncPortalSessions):
        try:
            await active_sessions.aclose()
        except Exception:
            pass

    if step_key == "attendance":
        saved_att, _ = await asyncio.to_thread(save_attendance_safely, db, norm_roll, res)
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        if res.get("status") == "error":
            err_t = classify_error_type(result=res)
            log_sync_step(
                step=step_key,
                http_status=int(res.get("httpStatus") or 0),
                status="error",
                elapsed_ms=elapsed_ms,
                rows_parsed=0,
                error_type=err_t,
                relogin=relogin_used,
                preserved_cached=bool(saved_att.get("preservedCached")),
            )
            await asyncio.to_thread(
                db.set_sync_attempt_status,
                norm_roll,
                "partial",
                res.get("message") or "Attendance sync failed.",
                mark_failed=True,
            )
            student = await asyncio.to_thread(db.get_student, norm_roll) or {}
            last_synced = saved_att.get("lastSyncedAt") or student.get("last_synced_at") or utc_now_iso()
            return {
                "key": step_key,
                "label": STEP_LABEL_MAP[step_key],
                "status": "error",
                "state": "error",
                "errorType": err_t,
                "message": res.get("message") or "Attendance sync failed.",
                "lastSyncedAt": last_synced,
                "preservedCached": bool(saved_att.get("preservedCached")),
            }
        last_synced = await asyncio.to_thread(
            db.set_last_synced,
            norm_roll,
            mark_successful=False,
            mark_manual_success=False,
            clear_failed=False,
        )
        log_sync_step(
            step=step_key,
            http_status=int(res.get("httpStatus") or 200),
            status=saved_att["status"],
            elapsed_ms=elapsed_ms,
            rows_parsed=count_parsed_rows(step_key, saved_att),
            error_type="none",
            relogin=relogin_used,
            preserved_cached=bool(saved_att.get("preservedCached")),
        )
        return {
            "key": step_key,
            "label": STEP_LABEL_MAP[step_key],
            "status": saved_att["status"],
            "state": "not_published" if saved_att["status"] == "not_published" else "done",
            "errorType": None,
            "message": saved_att.get("message"),
            "lastSyncedAt": saved_att.get("lastSyncedAt") or last_synced,
            "preservedCached": bool(saved_att.get("preservedCached")),
        }

    t_key = None
    if step_key == "internal_marks" and isinstance(res.get("data"), dict):
        t_key = res["data"].get("termKey")
    saved = await asyncio.to_thread(
        save_dataset_safely, db, norm_roll, step_key, res, photo=photo, term_key=t_key
    )
    elapsed_ms = (time.monotonic() - t0) * 1000.0
    err_t = classify_error_type(result=saved)
    log_sync_step(
        step=step_key,
        http_status=int(res.get("httpStatus") or (200 if saved.get("status") != "error" else 0)),
        status=saved["status"],
        elapsed_ms=elapsed_ms,
        rows_parsed=count_parsed_rows(step_key, saved),
        error_type=err_t,
        relogin=relogin_used,
        preserved_cached=bool(saved.get("preservedCached")),
    )
    if saved.get("status") != "error":
        last_synced = await asyncio.to_thread(
            db.set_last_synced,
            norm_roll,
            mark_successful=False,
            mark_manual_success=False,
            clear_failed=False,
        )
    else:
        await asyncio.to_thread(
            db.set_sync_attempt_status,
            norm_roll,
            "partial",
            saved.get("message") or f"{STEP_LABEL_MAP[step_key]} sync failed.",
            mark_failed=True,
        )
        student = await asyncio.to_thread(db.get_student, norm_roll) or {}
        last_synced = saved.get("lastSyncedAt") or student.get("last_synced_at") or utc_now_iso()
    return {
        "key": step_key,
        "label": STEP_LABEL_MAP[step_key],
        "status": saved["status"],
        "state": (
            "error"
            if saved["status"] == "error"
            else ("not_published" if saved["status"] == "not_published" else "done")
        ),
        "errorType": None if err_t == "none" else err_t,
        "message": saved.get("message"),
        "lastSyncedAt": saved.get("lastSyncedAt") or last_synced,
        "preservedCached": bool(saved.get("preservedCached")),
        "refreshedInRun": bool(saved["status"] == "ready" and not saved.get("preservedCached")),
    }
