"""Full-dataset sync orchestrator with per-page error isolation, cached-data preservation across
ALL 10 datasets, and direct async SSE streaming (no login/sync queue).
"""

from __future__ import annotations

import asyncio
import json
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Iterator

from app.db.database import Database, derive_academic_term_key, utc_now_iso
from app.parsers.common import round_half_up
from app.portal.client import (
    AsyncPortalSessions,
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


def is_valid_attendance_snapshot(result: dict[str, Any] | None) -> bool:
    """Returns True only when attendance contains real non-zero course data."""
    if not result or result.get("status") != "ready":
        return False
    data = result.get("data")
    if not isinstance(data, dict):
        return False
    courses = data.get("courses")
    if not isinstance(courses, list) or len(courses) == 0:
        return False
    return any(int(c.get("total") or 0) > 0 for c in courses if isinstance(c, dict))


def save_dataset_safely(
    db: Database,
    roll_number: str,
    dataset_key: str,
    result: dict[str, Any],
) -> dict[str, Any]:
    """
    Saves a fresh dataset snapshot, but NEVER overwrites a previously cached `ready`
    snapshot with an `error` response when the college portal is down or unreachable.
    Returns the result dict to report for the sync step.
    """
    status_in = result.get("status") or "error"
    if status_in == "error":
        existing = db.get_dataset(roll_number, dataset_key)
        if existing and existing.get("status") == "ready" and existing.get("data") is not None:
            # Preserve the last good cached snapshot in PostgreSQL untouched!
            return {
                "status": "error",
                "data": existing["data"],
                "message": f"{result.get('message') or 'Portal unavailable'} (showing cached data)",
                "preservedCached": True,
            }

    db.save_dataset(
        roll_number,
        dataset_key,
        status_in,
        result.get("data"),
        result.get("message"),
    )
    return result


def save_attendance_safely(
    db: Database,
    roll_number: str,
    att_result: dict[str, Any],
) -> tuple[dict[str, Any], int]:
    """
    Saves a good attendance snapshot with its 'updated up to' date.
    Never overwrites a previously saved good snapshot with blanks, zeros,
    not_published, or error responses while the portal is updating or down.
    """
    if is_valid_attendance_snapshot(att_result):
        data = dict(att_result["data"])
        data["portalUpdating"] = False
        data["portalStatusMessage"] = None
        data["lastCheckedAt"] = utc_now_iso()
        db.save_dataset(roll_number, "attendance", "ready", data, None)
        pruned = _record_attendance_side_effects(db, roll_number, {"status": "ready", "data": data})
        return {"status": "ready", "data": data}, pruned

    existing = db.get_dataset(roll_number, "attendance")
    if is_valid_attendance_snapshot(existing):
        preserved = dict(existing["data"])
        preserved["portalUpdating"] = True
        preserved["portalStatusMessage"] = (
            att_result.get("message") or "Portal attendance is updating."
        )
        preserved["lastCheckedAt"] = utc_now_iso()
        updated_up_to = (preserved.get("lastSyncedDate") or "").strip()
        note = (
            f"Attendance up to {updated_up_to}"
            if updated_up_to
            else "Showing last saved attendance snapshot"
        )
        db.save_dataset(roll_number, "attendance", "ready", preserved, note)
        return {"status": "ready", "data": preserved, "message": note}, 0

    empty_payload = {
        "studentName": (att_result.get("data") or {}).get("studentName", "")
        if isinstance(att_result.get("data"), dict)
        else "",
        "rollNumber": roll_number,
        "semesterLabel": (att_result.get("data") or {}).get("semesterLabel", "Current Semester")
        if isinstance(att_result.get("data"), dict)
        else "Current Semester",
        "lastSyncedDate": "",
        "attendanceFrom": None,
        "hasPerDayRecords": False,
        "portalUpdating": False,
        "portalStatusMessage": att_result.get("message"),
        "courses": [],
    }
    status_out = "error" if att_result.get("status") == "error" else "not_published"
    msg_out = att_result.get("message") if status_out == "error" else "Yet to be Published"
    db.save_dataset(roll_number, "attendance", status_out, empty_payload, msg_out)
    return {"status": status_out, "data": empty_payload, "message": msg_out}, 0


def _persist_auto_term_pattern(
    db: Database,
    term_key: str,
    marks_result: dict[str, Any],
) -> None:
    data = marks_result.get("data")
    if not isinstance(data, dict):
        return
    pattern = data.get("caPattern")
    if pattern not in ("2ca", "3ca"):
        return
    courses = data.get("courses") or []
    portal_has_t3 = any(
        any(comp.get("key") == "T3" for comp in (c.get("components") or []))
        for c in courses
        if isinstance(c, dict)
    )
    existing = db.get_academic_term(term_key)
    if existing is None or (portal_has_t3 and existing["caPattern"] != "3ca"):
        year_part, parity = term_key.split("-")
        next_yy = str(int(year_part) + 1)[-2:]
        label = f"{year_part}-{next_yy} {'Odd' if parity == 'odd' else 'Even'} Semester"
        db.upsert_academic_term(
            term_key,
            label,
            "3ca" if portal_has_t3 else pattern,
            updated_by="portal_auto",
        )


def _sync_student_department_and_year(
    db: Database,
    roll_number: str,
    pdata: dict[str, Any],
) -> dict[str, Any]:
    decoded = decode_roll_number(roll_number)
    portal_prog = pdata.get("portalProgramme") or pdata.get("programme") or ""
    dept = db.register_department_if_new(decoded.dept_code, portal_prog)
    canonical_code = dept["code"] if dept else decoded.dept_code
    canonical_name = dept["name"] if dept else (
        pdata.get("programme") if pdata.get("programme") != "Not yet published" else None
    )

    sem_no = pdata.get("semesterNumber")
    if isinstance(sem_no, str) and sem_no.isdigit():
        sem_no = int(sem_no)
    elif not isinstance(sem_no, int):
        sem_no = None

    year_check = crosscheck_year_of_study(
        roll_number=roll_number,
        semester_number=sem_no,
        joining_year=decoded.joining_year,
    )
    year_of_study = year_check["yearOfStudy"]

    pdata["departmentCode"] = canonical_code
    pdata["departmentName"] = canonical_name
    if canonical_name:
        pdata["programme"] = canonical_name
    pdata["joiningYear"] = decoded.joining_year
    pdata["yearOfStudy"] = year_of_study

    for grp in pdata.get("groups") or []:
        if grp.get("id") == "academic":
            for fld in grp.get("fields") or []:
                if fld.get("label") == "Programme" and canonical_name:
                    fld["value"] = canonical_name

    db.upsert_student(
        roll_number,
        full_name=pdata.get("name"),
        programme=canonical_name,
        batch=pdata.get("batch") or decoded.batch,
        department_code=canonical_code,
        joining_year=decoded.joining_year,
        current_semester=sem_no,
        year_of_study=year_of_study,
    )
    return pdata


def _record_attendance_side_effects(
    db: Database,
    roll_number: str,
    att_result: dict[str, Any],
) -> int:
    if att_result.get("status") != "ready":
        return 0
    data = att_result.get("data") or {}
    courses = data.get("courses") or []
    updated_up_to = data.get("lastSyncedDate") or ""

    total_h = sum(int(c.get("total") or 0) for c in courses)
    pres_h = sum(int(c.get("present") or 0) for c in courses)
    exemp_h = sum(int(c.get("exempted") or 0) for c in courses)
    abs_h = sum(int(c.get("absent") or 0) for c in courses)

    overall_pct = round_half_up((pres_h / total_h) * 100, 2) if total_h > 0 else 0.0
    overall_ex_pct = round_half_up(((pres_h + exemp_h) / total_h) * 100, 2) if total_h > 0 else 0.0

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

    db.record_attendance_history(
        roll_number=roll_number,
        updated_up_to=updated_up_to or None,
        overall_pct=overall_pct,
        overall_with_exemp_pct=overall_ex_pct,
        total_hours=total_h,
        present_hours=pres_h,
        exemption_hours=exemp_h,
        absent_hours=abs_h,
        courses_summary=compact_courses,
    )

    course_lock_dates: dict[str, str] = {}
    for c in courses:
        code = str(c.get("courseCode") or "").strip().upper()
        lock_date = (c.get("attendanceTo") or c.get("attendanceFrom") or updated_up_to or "").strip()
        if code and lock_date:
            course_lock_dates[code] = lock_date

    if course_lock_dates or updated_up_to:
        return db.prune_simulations_by_course(
            roll_number,
            course_lock_dates,
            fallback_up_to=updated_up_to or None,
        )
    return 0


def format_sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload)}\n\n"


def execute_full_sync(
    db: Database,
    sessions: PortalSessions,
    roll_number: str,
    *,
    emit: Callable[[str, dict[str, Any]], None],
    on_profile_ready: Callable[[str | None, str | None], None] | None = None,
    on_progress_heartbeat: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """
    Executes all 10 dataset fetches across Studzone 1, Studzone 2, and Academic Schedule,
    preserving previously cached datasets whenever individual steps fail, and emitting
    real-time step events via `emit(event_name, payload)`.
    Propagates PortalThrottledError / PortalSessionExpiredError if detected.
    """
    total_steps = len(SYNC_STEPS)
    completed_lock = threading.Lock()
    completed_count = 0
    failed_steps: list[str] = []
    pruned_count_box = [0]
    fatal_error_box: list[BaseException] = []

    shared: dict[str, Any] = {
        "raw_cs_html": None,
        "course_names": {},
        "credits_map": {},
        "semester_number": None,
        "semester_label": "Current Semester",
        "programme": "",
    }
    grades_done = threading.Event()
    profile_done = threading.Event()
    courses_done = threading.Event()

    user_settings = db.get_user_settings(roll_number)
    configured_lwd = user_settings.get("lastWorkingDayOverride") or None

    emit("sync_init", {"steps": SYNC_STEPS, "startedAt": utc_now_iso()})

    def emit_step_start(key: str) -> None:
        if on_progress_heartbeat:
            on_progress_heartbeat()
        emit(
            "step_update",
            {
                "key": key,
                "label": STEP_LABEL_MAP[key],
                "state": "running",
                "status": None,
                "message": None,
                "completedCount": completed_count,
                "totalCount": total_steps,
            },
        )

    def emit_step_finish(
        key: str,
        result: dict[str, Any],
        extra: dict[str, Any] | None = None,
    ) -> None:
        nonlocal completed_count
        status = result.get("status", "error")
        msg = result.get("message")
        state = "error" if status == "error" else ("not_published" if status == "not_published" else "done")
        with completed_lock:
            completed_count += 1
            if state == "error":
                failed_steps.append(key)
            cc = completed_count
        payload: dict[str, Any] = {
            "key": key,
            "label": STEP_LABEL_MAP[key],
            "state": state,
            "status": status,
            "message": msg,
            "completedCount": cc,
            "totalCount": total_steps,
        }
        if extra:
            payload.update(extra)
        emit("step_update", payload)

    def _record_fatal(exc: BaseException) -> None:
        with completed_lock:
            if not fatal_error_box:
                fatal_error_box.append(exc)

    def run_profile() -> None:
        emit_step_start("profile")
        dept_extra: dict[str, Any] = {}
        try:
            res, photo = fetch_profile_and_photo(sessions)
            if res["status"] == "ready" and res.get("data"):
                pdata = _sync_student_department_and_year(db, roll_number, dict(res["data"]))
                res = {**res, "data": pdata}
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
            if photo:
                db.set_student_photo(roll_number, photo[0], photo[1])
            elif res["status"] == "ready":
                db.clear_student_photo(roll_number)
            saved = save_dataset_safely(db, roll_number, "profile", res)
            emit_step_finish("profile", saved, extra=dept_extra or None)
        except (PortalThrottledError, PortalSessionExpiredError) as exc:
            _record_fatal(exc)
            err = {"status": "error", "data": None, "message": str(exc)}
            saved = save_dataset_safely(db, roll_number, "profile", err)
            emit_step_finish("profile", saved)
        except Exception as exc:
            err = {"status": "error", "data": None, "message": f"Profile error: {type(exc).__name__}"}
            saved = save_dataset_safely(db, roll_number, "profile", err)
            emit_step_finish("profile", saved)
        finally:
            profile_done.set()

    def run_grades() -> None:
        emit_step_start("grades")
        try:
            res, raw_cs = fetch_grades(sessions)
            shared["raw_cs_html"] = raw_cs
            saved = save_dataset_safely(db, roll_number, "grades", res)
            emit_step_finish("grades", saved)
        except (PortalThrottledError, PortalSessionExpiredError) as exc:
            _record_fatal(exc)
            err = {"status": "error", "data": None, "message": str(exc)}
            saved = save_dataset_safely(db, roll_number, "grades", err)
            emit_step_finish("grades", saved)
        except Exception as exc:
            err = {"status": "error", "data": None, "message": f"Grades error: {type(exc).__name__}"}
            saved = save_dataset_safely(db, roll_number, "grades", err)
            emit_step_finish("grades", saved)
        finally:
            grades_done.set()

    def run_courses() -> None:
        grades_done.wait(timeout=35)
        emit_step_start("courses")
        try:
            res = fetch_courses(sessions, course_selection_html=shared.get("raw_cs_html"))
            if res["status"] == "ready" and res.get("data"):
                for c in res["data"].get("courses", []):
                    shared["course_names"][c["code"]] = c["name"]
                    shared["credits_map"][c["code"]] = c.get("credits", 0)
            saved = save_dataset_safely(db, roll_number, "courses", res)
            emit_step_finish("courses", saved)
        except (PortalThrottledError, PortalSessionExpiredError) as exc:
            _record_fatal(exc)
            err = {"status": "error", "data": None, "message": str(exc)}
            saved = save_dataset_safely(db, roll_number, "courses", err)
            emit_step_finish("courses", saved)
        except Exception as exc:
            err = {"status": "error", "data": None, "message": f"Courses error: {type(exc).__name__}"}
            saved = save_dataset_safely(db, roll_number, "courses", err)
            emit_step_finish("courses", saved)
        finally:
            courses_done.set()

    def run_sz1_track() -> None:
        run_profile()
        if fatal_error_box:
            return
        run_courses()
        if fatal_error_box:
            return

        for step_key, fn in (
            ("timetable", lambda: fetch_timetable(sessions, credits_by_code=shared["credits_map"])),
            (
                "internal_marks",
                lambda: _run_internal_marks_step(
                    db,
                    sessions,
                    roll_number,
                    shared.get("semester_number"),
                    shared["semester_label"],
                ),
            ),
            ("ca_timetable", lambda: fetch_ca_timetable(sessions)),
        ):
            if fatal_error_box:
                return
            emit_step_start(step_key)
            try:
                res = fn()
                saved = save_dataset_safely(db, roll_number, step_key, res)
                emit_step_finish(step_key, saved)
            except (PortalThrottledError, PortalSessionExpiredError) as exc:
                _record_fatal(exc)
                saved = save_dataset_safely(
                    db, roll_number, step_key, {"status": "error", "data": None, "message": str(exc)}
                )
                emit_step_finish(step_key, saved)
                return
            except Exception as exc:
                saved = save_dataset_safely(
                    db,
                    roll_number,
                    step_key,
                    {"status": "error", "data": None, "message": f"{step_key} error: {type(exc).__name__}"},
                )
                emit_step_finish(step_key, saved)

        if fatal_error_box:
            return
        emit_step_start("attendance")
        try:
            att = fetch_attendance(sessions, course_name_map=shared["course_names"])
            saved_att, pruned = save_attendance_safely(db, roll_number, att)
            pruned_count_box[0] = pruned
            if att.get("status") == "error":
                emit_step_finish(
                    "attendance",
                    {
                        "status": "error",
                        "data": saved_att.get("data"),
                        "message": f"{att.get('message') or 'Portal unavailable'} (showing cached data)",
                    },
                )
            else:
                emit_step_finish("attendance", saved_att)
        except (PortalThrottledError, PortalSessionExpiredError) as exc:
            _record_fatal(exc)
            saved_att, _ = save_attendance_safely(
                db, roll_number, {"status": "error", "data": None, "message": str(exc)}
            )
            emit_step_finish("attendance", saved_att)

    def run_sz2_track() -> None:
        run_grades()
        if fatal_error_box:
            return

        for step_key, fn in (
            ("exam_timetable", lambda: fetch_exam_timetable(sessions)),
            ("seating", lambda: fetch_seating(sessions)),
        ):
            if fatal_error_box:
                return
            emit_step_start(step_key)
            try:
                res = fn()
                saved = save_dataset_safely(db, roll_number, step_key, res)
                emit_step_finish(step_key, saved)
            except (PortalThrottledError, PortalSessionExpiredError) as exc:
                _record_fatal(exc)
                saved = save_dataset_safely(
                    db, roll_number, step_key, {"status": "error", "data": None, "message": str(exc)}
                )
                emit_step_finish(step_key, saved)
                return
            except Exception as exc:
                saved = save_dataset_safely(
                    db,
                    roll_number,
                    step_key,
                    {"status": "error", "data": None, "message": f"{step_key} error: {type(exc).__name__}"},
                )
                emit_step_finish(step_key, saved)

    def run_schedule_track() -> None:
        profile_done.wait(timeout=20)
        if fatal_error_box:
            return
        emit_step_start("holidays")
        try:
            hol = fetch_holidays(
                semester_number=shared.get("semester_number"),
                programme=shared.get("programme") or "",
                configured_last_working_day=configured_lwd,
                portal_config=sessions.config,
            )
            saved = save_dataset_safely(db, roll_number, "holidays", hol)
            emit_step_finish("holidays", saved)
        except Exception as exc:
            saved = save_dataset_safely(
                db,
                roll_number,
                "holidays",
                {"status": "error", "data": None, "message": f"Holidays error: {type(exc).__name__}"},
            )
            emit_step_finish("holidays", saved)

    with ThreadPoolExecutor(max_workers=3) as pool:
        f1 = pool.submit(run_sz1_track)
        f2 = pool.submit(run_sz2_track)
        f3 = pool.submit(run_schedule_track)
        for f in (f1, f2, f3):
            f.result()

    if fatal_error_box:
        exc = fatal_error_box[0]
        if isinstance(exc, PortalThrottledError):
            db.set_sync_attempt_status(roll_number, "portal_throttled", str(exc))
        else:
            db.set_sync_attempt_status(roll_number, "session_expired", str(exc))
        raise exc

    if len(failed_steps) == total_steps:
        db.set_sync_attempt_status(
            roll_number,
            "portal_unavailable",
            "The college portal could not be reached. Showing cached data.",
        )
        student = db.get_student(roll_number) or {}
        synced_at = student.get("last_synced_at") or utc_now_iso()
    else:
        sync_status = "partial" if failed_steps else "ok"
        sync_err = (
            f"{len(failed_steps)} dataset(s) could not refresh from the portal."
            if failed_steps
            else None
        )
        synced_at = db.set_last_synced(
            roll_number,
            sync_status=sync_status,
            sync_error=sync_err,
        )

    summary = {
        "lastSyncedAt": synced_at,
        "completedCount": completed_count,
        "totalCount": total_steps,
        "failedSteps": failed_steps,
        "prunedSimulationsCount": pruned_count_box[0],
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
    _persist_auto_term_pattern(db, term_key, marks)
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
        except PortalThrottledError as exc:
            ev_queue.put(
                (
                    "job_failed",
                    {
                        "status": "throttled",
                        "error": {
                            "code": "portal_throttled",
                            "message": str(exc),
                            "retryAfter": exc.retry_after,
                        },
                    },
                )
            )
        except PortalSessionExpiredError as exc:
            ev_queue.put(
                (
                    "job_failed",
                    {
                        "status": "failed",
                        "error": {"code": "reauth_required", "message": str(exc)},
                    },
                )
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
) -> dict[str, Any]:
    """Retries a single failed dataset step without overwriting cached good data on failure."""
    if step_key not in STEP_LABEL_MAP:
        raise ValueError(f"Unknown sync step: {step_key}")

    courses_snap = db.get_dataset(roll_number, "courses")
    course_names: dict[str, str] = {}
    credits_map: dict[str, int] = {}
    if courses_snap and courses_snap.get("data"):
        for c in courses_snap["data"].get("courses", []):
            course_names[c["code"]] = c["name"]
            credits_map[c["code"]] = c.get("credits", 0)

    profile_snap = db.get_dataset(roll_number, "profile")
    sem_num = (profile_snap or {}).get("data", {}).get("semesterNumber") if profile_snap else None
    sem_label = (
        (profile_snap or {}).get("data", {}).get("semesterLabel", "Current Semester")
        if profile_snap
        else "Current Semester"
    )
    programme = (profile_snap or {}).get("data", {}).get("programme", "") if profile_snap else ""
    user_settings = db.get_user_settings(roll_number)
    configured_lwd = user_settings.get("lastWorkingDayOverride") or None

    if step_key == "profile":
        res, photo = fetch_profile_and_photo(sessions)
        if res["status"] == "ready" and res.get("data"):
            pdata = _sync_student_department_and_year(db, roll_number, dict(res["data"]))
            res = {**res, "data": pdata}
        if photo:
            db.set_student_photo(roll_number, photo[0], photo[1])
        elif res["status"] == "ready":
            db.clear_student_photo(roll_number)
    elif step_key == "grades":
        res, _ = fetch_grades(sessions)
    elif step_key == "courses":
        res = fetch_courses(sessions)
    elif step_key == "timetable":
        res = fetch_timetable(sessions, credits_by_code=credits_map)
    elif step_key == "internal_marks":
        res = _run_internal_marks_step(db, sessions, roll_number, sem_num, sem_label)
    elif step_key == "ca_timetable":
        res = fetch_ca_timetable(sessions)
    elif step_key == "exam_timetable":
        res = fetch_exam_timetable(sessions)
    elif step_key == "seating":
        res = fetch_seating(sessions)
    elif step_key == "attendance":
        raw_att = fetch_attendance(sessions, course_name_map=course_names)
        res, _ = save_attendance_safely(db, roll_number, raw_att)
        if raw_att.get("status") == "error":
            student = db.get_student(roll_number) or {}
            last_synced = student.get("last_synced_at") or utc_now_iso()
            return {
                "key": step_key,
                "label": STEP_LABEL_MAP[step_key],
                "status": "error",
                "state": "error",
                "message": raw_att.get("message") or "Attendance sync failed.",
                "lastSyncedAt": last_synced,
            }
        last_synced = db.set_last_synced(roll_number)
        return {
            "key": step_key,
            "label": STEP_LABEL_MAP[step_key],
            "status": res["status"],
            "state": "not_published" if res["status"] == "not_published" else "done",
            "message": res.get("message"),
            "lastSyncedAt": last_synced,
        }
    elif step_key == "holidays":
        res = fetch_holidays(
            semester_number=sem_num,
            programme=programme,
            configured_last_working_day=configured_lwd,
            portal_config=sessions.config,
        )
    else:
        raise ValueError(f"Unsupported step: {step_key}")

    saved = save_dataset_safely(db, roll_number, step_key, res)
    last_synced = (
        db.set_last_synced(roll_number)
        if saved.get("status") != "error"
        else ((db.get_student(roll_number) or {}).get("last_synced_at") or utc_now_iso())
    )
    return {
        "key": step_key,
        "label": STEP_LABEL_MAP[step_key],
        "status": saved["status"],
        "state": "error" if saved["status"] == "error" else ("not_published" if saved["status"] == "not_published" else "done"),
        "message": saved.get("message"),
        "lastSyncedAt": last_synced,
    }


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
    await asyncio.to_thread(_persist_auto_term_pattern, db, term_key, marks)
    return marks


async def async_execute_full_sync(
    db: Database,
    sessions: AsyncPortalSessions,
    roll_number: str,
    *,
    emit: Callable[[str, dict[str, Any]], None],
    on_profile_ready: Callable[[str | None, str | None], None] | None = None,
    on_progress_heartbeat: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """
    Async full-dataset sync across Studzone 1, Studzone 2, and Academic Schedule.
    Runs the 3 independent tracks concurrently on the event loop using per-student
    isolated httpx.AsyncClient sessions, preserving all previously cached datasets on error.
    """
    total_steps = len(SYNC_STEPS)
    completed_count = 0
    failed_steps: list[str] = []
    pruned_count_box = [0]
    fatal_error_box: list[BaseException] = []

    shared: dict[str, Any] = {
        "raw_cs_html": None,
        "course_names": {},
        "credits_map": {},
        "semester_number": None,
        "semester_label": "Current Semester",
        "programme": "",
    }
    grades_done = asyncio.Event()
    profile_done = asyncio.Event()

    emit("sync_init", {"steps": SYNC_STEPS, "startedAt": utc_now_iso()})

    def emit_step_start(key: str) -> None:
        if on_progress_heartbeat:
            on_progress_heartbeat()
        emit(
            "step_update",
            {
                "key": key,
                "label": STEP_LABEL_MAP[key],
                "state": "running",
                "status": None,
                "message": None,
                "completedCount": completed_count,
                "totalCount": total_steps,
            },
        )

    def emit_step_finish(
        key: str,
        result: dict[str, Any],
        extra: dict[str, Any] | None = None,
    ) -> None:
        nonlocal completed_count
        status_val = result.get("status", "error")
        msg = result.get("message")
        state = (
            "error"
            if status_val == "error"
            else ("not_published" if status_val == "not_published" else "done")
        )
        completed_count += 1
        if state == "error":
            failed_steps.append(key)
        payload: dict[str, Any] = {
            "key": key,
            "label": STEP_LABEL_MAP[key],
            "state": state,
            "status": status_val,
            "message": msg,
            "completedCount": completed_count,
            "totalCount": total_steps,
        }
        if extra:
            payload.update(extra)
        emit("step_update", payload)

    def _record_fatal(exc: BaseException) -> None:
        if not fatal_error_box:
            fatal_error_box.append(exc)

    async def run_profile() -> None:
        emit_step_start("profile")
        dept_extra: dict[str, Any] = {}
        try:
            res, photo = await async_fetch_profile_and_photo(sessions)
            if res["status"] == "ready" and res.get("data"):
                pdata = await asyncio.to_thread(
                    _sync_student_department_and_year, db, roll_number, dict(res["data"])
                )
                res = {**res, "data": pdata}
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
            if photo:
                await asyncio.to_thread(db.set_student_photo, roll_number, photo[0], photo[1])
            elif res["status"] == "ready":
                await asyncio.to_thread(db.clear_student_photo, roll_number)
            saved = await asyncio.to_thread(save_dataset_safely, db, roll_number, "profile", res)
            emit_step_finish("profile", saved, extra=dept_extra or None)
        except (PortalThrottledError, PortalSessionExpiredError) as exc:
            _record_fatal(exc)
            saved = await asyncio.to_thread(
                save_dataset_safely, db, roll_number, "profile", {"status": "error", "data": None, "message": str(exc)}
            )
            emit_step_finish("profile", saved)
        except Exception as exc:
            saved = await asyncio.to_thread(
                save_dataset_safely,
                db,
                roll_number,
                "profile",
                {"status": "error", "data": None, "message": f"Profile error: {type(exc).__name__}"},
            )
            emit_step_finish("profile", saved)
        finally:
            profile_done.set()

    async def run_grades() -> None:
        emit_step_start("grades")
        try:
            res, raw_cs = await async_fetch_grades(sessions)
            shared["raw_cs_html"] = raw_cs
            saved = await asyncio.to_thread(save_dataset_safely, db, roll_number, "grades", res)
            emit_step_finish("grades", saved)
        except (PortalThrottledError, PortalSessionExpiredError) as exc:
            _record_fatal(exc)
            saved = await asyncio.to_thread(
                save_dataset_safely, db, roll_number, "grades", {"status": "error", "data": None, "message": str(exc)}
            )
            emit_step_finish("grades", saved)
        except Exception as exc:
            saved = await asyncio.to_thread(
                save_dataset_safely,
                db,
                roll_number,
                "grades",
                {"status": "error", "data": None, "message": f"Grades error: {type(exc).__name__}"},
            )
            emit_step_finish("grades", saved)
        finally:
            grades_done.set()

    async def run_courses() -> None:
        try:
            await asyncio.wait_for(grades_done.wait(), timeout=35.0)
        except asyncio.TimeoutError:
            pass
        emit_step_start("courses")
        try:
            res = await async_fetch_courses(sessions, course_selection_html=shared.get("raw_cs_html"))
            if res["status"] == "ready" and res.get("data"):
                for c in res["data"].get("courses", []):
                    shared["course_names"][c["code"]] = c["name"]
                    shared["credits_map"][c["code"]] = c.get("credits", 0)
            saved = await asyncio.to_thread(save_dataset_safely, db, roll_number, "courses", res)
            emit_step_finish("courses", saved)
        except (PortalThrottledError, PortalSessionExpiredError) as exc:
            _record_fatal(exc)
            saved = await asyncio.to_thread(
                save_dataset_safely, db, roll_number, "courses", {"status": "error", "data": None, "message": str(exc)}
            )
            emit_step_finish("courses", saved)
        except Exception as exc:
            saved = await asyncio.to_thread(
                save_dataset_safely,
                db,
                roll_number,
                "courses",
                {"status": "error", "data": None, "message": f"Courses error: {type(exc).__name__}"},
            )
            emit_step_finish("courses", saved)

    async def run_sz1_track() -> None:
        await run_profile()
        if fatal_error_box:
            return
        await run_courses()
        if fatal_error_box:
            return

        for step_key, coro_factory in (
            ("timetable", lambda: async_fetch_timetable(sessions, credits_by_code=shared["credits_map"])),
            (
                "internal_marks",
                lambda: _async_run_internal_marks_step(
                    db,
                    sessions,
                    roll_number,
                    shared.get("semester_number"),
                    shared["semester_label"],
                ),
            ),
            ("ca_timetable", lambda: async_fetch_ca_timetable(sessions)),
        ):
            if fatal_error_box:
                return
            emit_step_start(step_key)
            try:
                res = await coro_factory()
                saved = await asyncio.to_thread(save_dataset_safely, db, roll_number, step_key, res)
                emit_step_finish(step_key, saved)
            except (PortalThrottledError, PortalSessionExpiredError) as exc:
                _record_fatal(exc)
                saved = await asyncio.to_thread(
                    save_dataset_safely,
                    db,
                    roll_number,
                    step_key,
                    {"status": "error", "data": None, "message": str(exc)},
                )
                emit_step_finish(step_key, saved)
                return
            except Exception as exc:
                saved = await asyncio.to_thread(
                    save_dataset_safely,
                    db,
                    roll_number,
                    step_key,
                    {"status": "error", "data": None, "message": f"{step_key} error: {type(exc).__name__}"},
                )
                emit_step_finish(step_key, saved)

        if fatal_error_box:
            return
        emit_step_start("attendance")
        try:
            att = await async_fetch_attendance(sessions, course_name_map=shared["course_names"])
            saved_att, pruned = await asyncio.to_thread(save_attendance_safely, db, roll_number, att)
            pruned_count_box[0] = pruned
            if att.get("status") == "error":
                emit_step_finish(
                    "attendance",
                    {
                        "status": "error",
                        "data": saved_att.get("data"),
                        "message": f"{att.get('message') or 'Portal unavailable'} (showing cached data)",
                    },
                )
            else:
                emit_step_finish("attendance", saved_att)
        except (PortalThrottledError, PortalSessionExpiredError) as exc:
            _record_fatal(exc)
            saved_att, _ = await asyncio.to_thread(
                save_attendance_safely,
                db,
                roll_number,
                {"status": "error", "data": None, "message": str(exc)},
            )
            emit_step_finish("attendance", saved_att)

    async def run_sz2_track() -> None:
        await run_grades()
        if fatal_error_box:
            return

        for step_key, coro_factory in (
            ("exam_timetable", lambda: async_fetch_exam_timetable(sessions)),
            ("seating", lambda: async_fetch_seating(sessions)),
        ):
            if fatal_error_box:
                return
            emit_step_start(step_key)
            try:
                res = await coro_factory()
                saved = await asyncio.to_thread(save_dataset_safely, db, roll_number, step_key, res)
                emit_step_finish(step_key, saved)
            except (PortalThrottledError, PortalSessionExpiredError) as exc:
                _record_fatal(exc)
                saved = await asyncio.to_thread(
                    save_dataset_safely,
                    db,
                    roll_number,
                    step_key,
                    {"status": "error", "data": None, "message": str(exc)},
                )
                emit_step_finish(step_key, saved)
                return
            except Exception as exc:
                saved = await asyncio.to_thread(
                    save_dataset_safely,
                    db,
                    roll_number,
                    step_key,
                    {"status": "error", "data": None, "message": f"{step_key} error: {type(exc).__name__}"},
                )
                emit_step_finish(step_key, saved)

    async def run_schedule_track() -> None:
        try:
            await asyncio.wait_for(profile_done.wait(), timeout=20.0)
        except asyncio.TimeoutError:
            pass
        if fatal_error_box:
            return
        emit_step_start("holidays")
        try:
            hol = await async_fetch_holidays(
                semester_number=shared.get("semester_number"),
                programme=shared.get("programme") or "",
                configured_last_working_day=None,
                portal_config=sessions.config,
                connection_cap=sessions.connection_cap,
            )
            saved = await asyncio.to_thread(save_dataset_safely, db, roll_number, "holidays", hol)
            emit_step_finish("holidays", saved)
        except Exception as exc:
            saved = await asyncio.to_thread(
                save_dataset_safely,
                db,
                roll_number,
                "holidays",
                {"status": "error", "data": None, "message": f"Holidays error: {type(exc).__name__}"},
            )
            emit_step_finish("holidays", saved)

    await asyncio.gather(
        run_sz1_track(),
        run_sz2_track(),
        run_schedule_track(),
    )

    if fatal_error_box:
        exc = fatal_error_box[0]
        if isinstance(exc, PortalThrottledError):
            await asyncio.to_thread(db.set_sync_attempt_status, roll_number, "portal_throttled", str(exc))
        else:
            await asyncio.to_thread(db.set_sync_attempt_status, roll_number, "session_expired", str(exc))
        raise exc

    if len(failed_steps) == total_steps:
        await asyncio.to_thread(
            db.set_sync_attempt_status,
            roll_number,
            "portal_unavailable",
            "The college portal could not be reached. Showing cached data.",
        )
        student = await asyncio.to_thread(db.get_student, roll_number) or {}
        synced_at = student.get("last_synced_at") or utc_now_iso()
    else:
        sync_status = "partial" if failed_steps else "ok"
        sync_err = (
            f"{len(failed_steps)} dataset(s) could not refresh from the portal."
            if failed_steps
            else None
        )
        synced_at = await asyncio.to_thread(
            db.set_last_synced,
            roll_number,
            sync_status=sync_status,
            sync_error=sync_err,
        )

    summary = {
        "lastSyncedAt": synced_at,
        "completedCount": completed_count,
        "totalCount": total_steps,
        "failedSteps": failed_steps,
        "prunedSimulationsCount": pruned_count_box[0],
    }
    emit("sync_complete", summary)
    return summary


async def async_retry_single_step(
    db: Database,
    sessions: AsyncPortalSessions,
    roll_number: str,
    step_key: str,
) -> dict[str, Any]:
    """Async retry of a single dataset step without overwriting cached good data on failure."""
    if step_key not in STEP_LABEL_MAP:
        raise ValueError(f"Unknown sync step: {step_key}")

    courses_snap = await asyncio.to_thread(db.get_dataset, roll_number, "courses")
    course_names: dict[str, str] = {}
    credits_map: dict[str, int] = {}
    if courses_snap and courses_snap.get("data"):
        for c in courses_snap["data"].get("courses", []):
            course_names[c["code"]] = c["name"]
            credits_map[c["code"]] = c.get("credits", 0)

    profile_snap = await asyncio.to_thread(db.get_dataset, roll_number, "profile")
    sem_num = (profile_snap or {}).get("data", {}).get("semesterNumber") if profile_snap else None
    sem_label = (
        (profile_snap or {}).get("data", {}).get("semesterLabel", "Current Semester")
        if profile_snap
        else "Current Semester"
    )
    programme = (profile_snap or {}).get("data", {}).get("programme", "") if profile_snap else ""

    if step_key == "profile":
        res, photo = await async_fetch_profile_and_photo(sessions)
        if res["status"] == "ready" and res.get("data"):
            pdata = await asyncio.to_thread(
                _sync_student_department_and_year, db, roll_number, dict(res["data"])
            )
            res = {**res, "data": pdata}
        if photo:
            await asyncio.to_thread(db.set_student_photo, roll_number, photo[0], photo[1])
        elif res["status"] == "ready":
            await asyncio.to_thread(db.clear_student_photo, roll_number)
    elif step_key == "grades":
        res, _ = await async_fetch_grades(sessions)
    elif step_key == "courses":
        res = await async_fetch_courses(sessions)
    elif step_key == "timetable":
        res = await async_fetch_timetable(sessions, credits_by_code=credits_map)
    elif step_key == "internal_marks":
        res = await _async_run_internal_marks_step(db, sessions, roll_number, sem_num, sem_label)
    elif step_key == "ca_timetable":
        res = await async_fetch_ca_timetable(sessions)
    elif step_key == "exam_timetable":
        res = await async_fetch_exam_timetable(sessions)
    elif step_key == "seating":
        res = await async_fetch_seating(sessions)
    elif step_key == "attendance":
        raw_att = await async_fetch_attendance(sessions, course_name_map=course_names)
        res, _ = await asyncio.to_thread(save_attendance_safely, db, roll_number, raw_att)
        if raw_att.get("status") == "error":
            student = await asyncio.to_thread(db.get_student, roll_number) or {}
            last_synced = student.get("last_synced_at") or utc_now_iso()
            return {
                "key": step_key,
                "label": STEP_LABEL_MAP[step_key],
                "status": "error",
                "state": "error",
                "message": raw_att.get("message") or "Attendance sync failed.",
                "lastSyncedAt": last_synced,
            }
        last_synced = await asyncio.to_thread(db.set_last_synced, roll_number)
        return {
            "key": step_key,
            "label": STEP_LABEL_MAP[step_key],
            "status": res["status"],
            "state": "not_published" if res["status"] == "not_published" else "done",
            "message": res.get("message"),
            "lastSyncedAt": last_synced,
        }
    elif step_key == "holidays":
        res = await async_fetch_holidays(
            semester_number=sem_num,
            programme=programme,
            configured_last_working_day=None,
            portal_config=sessions.config,
            connection_cap=sessions.connection_cap,
        )
    else:
        raise ValueError(f"Unsupported step: {step_key}")

    saved = await asyncio.to_thread(save_dataset_safely, db, roll_number, step_key, res)
    if saved.get("status") != "error":
        last_synced = await asyncio.to_thread(db.set_last_synced, roll_number)
    else:
        student = await asyncio.to_thread(db.get_student, roll_number) or {}
        last_synced = student.get("last_synced_at") or utc_now_iso()
    return {
        "key": step_key,
        "label": STEP_LABEL_MAP[step_key],
        "status": saved["status"],
        "state": (
            "error"
            if saved["status"] == "error"
            else ("not_published" if saved["status"] == "not_published" else "done")
        ),
        "message": saved.get("message"),
        "lastSyncedAt": last_synced,
    }
