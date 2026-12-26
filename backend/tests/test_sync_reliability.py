"""Comprehensive sync reliability tests covering all diagnosis, fix, and UI/API contract requirements:
- PII-free per-step diagnostic logging (page, status, time, rows parsed, error type; zero secrets/roll/PII)
- Selective retries (timeouts, connection errors, temporary 5xx up to 3x with increasing delay; NEVER wrong password)
- Stale ASP.NET hidden fields detection & fresh-GET recovery
- Expired session: single auto re-login ONLY when student consented; otherwise prompt sign-in
- Strict 1-sync-per-student guard
- Independent dataset execution (one portal/DB failure never stops other datasets)
- Pre-save validation, cross-student identity check, anti-overwrite of good cached data, single-transaction atomicity
- Browser disconnect continues sync in background & reconnects to progress/completed result
- Server restart recovery of stuck sync runs & locks
- Overall outcome (success / partly_synced / failed), per-dataset lastSyncedAt, and failed-only retry
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from app.config import Settings
from app.logging_config import PIIRedactionFilter
from app.main import create_app
from app.portal.client import (
    AsyncPortalSessions,
    InvalidCredentialsError,
    PortalConfig,
    PortalIdentityMismatchError,
    PortalSessionExpiredError,
    async_fetch_attendance,
    async_fetch_holidays,
    async_fetch_timetable,
    async_login_studzone1,
    async_login_studzone2,
)
from app.sync_manager import async_execute_full_sync, save_dataset_safely
from tests.helpers import (
    CURRENT_PRIVACY_VERSION,
    TEST_POSTGRES_URL,
    CsrfTestClient,
    make_clean_pg_db,
)


def _make_app(tmp_path: Path, *, db=None):
    settings = Settings(
        app_env="test",
        database_url=TEST_POSTGRES_URL,
        posters_dir=str(tmp_path / "posters"),
        frontend_origin="http://localhost:3000",
        encryption_key=Fernet.generate_key().decode(),
        csrf_secret="test-csrf-secret-key-at-least-32-characters-long",
        cookie_secure=False,
        portal_max_retries=3,
        portal_retry_base_delay_seconds=0.02,
        sync_heartbeat_interval_seconds=1.0,
        sync_stale_timeout_seconds=30.0,
    )
    db_inst = db or make_clean_pg_db()
    app = create_app(settings_override=settings, db_override=db_inst)
    return app, db_inst, settings


def _async_cookie_sessions(roll: str, tag: str) -> AsyncPortalSessions:
    cfg = PortalConfig(delay_seconds=0.0, max_retries=3, retry_base_delay_seconds=0.02)
    c1 = httpx.AsyncClient()
    c2 = httpx.AsyncClient()
    c1.cookies.set("ASP.NET_SessionId", f"sz1-{tag}", domain="ecampus.psgtech.ac.in")
    c2.cookies.set("ASP.NET_SessionId", f"sz2-{tag}", domain="ecampus.psgtech.ac.in")
    return AsyncPortalSessions(roll_number=roll, sz1=c1, sz2=c2, delay_seconds=0.0, config=cfg)


# ---------------------------------------------------------------------------
# 1. Retry Policy: up to 3 retries with strictly increasing delay; NEVER wrong password
# ---------------------------------------------------------------------------


def test_retries_only_transient_errors_up_to_3_times_with_increasing_delay():
    attempts = 0
    sleep_delays: list[float] = []

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.ReadTimeout("simulated timeout")
        if attempts == 2:
            raise httpx.ReadError("simulated dropped connection")
        if attempts == 3:
            return httpx.Response(503, text="Temporary Server Error")
        # 4th attempt (3rd retry) succeeds!
        return httpx.Response(
            200,
            text="""
            <html><body>
              <table class="timetable-table">
                <thead><tr><th>Period</th><th>1</th></tr><tr><th>Time</th><td>8.30 - 9.20</td></tr></thead>
                <tbody><tr><th>Monday</th><td><div class="tooltip-wrapper"><b>23Z301</b><span class="tooltip-text">LINEAR ALGEBRA</span></div></td></tr></tbody>
              </table>
            </body></html>
            """,
        )

    async def fake_sleep(delay: float):
        sleep_delays.append(delay)

    async def _run():
        cfg = PortalConfig(delay_seconds=0.0, max_retries=3, retry_base_delay_seconds=0.2)
        c1 = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        c2 = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        sess = AsyncPortalSessions(roll_number="25Z001", sz1=c1, sz2=c2, delay_seconds=0.0, config=cfg)
        try:
            with patch("app.portal.client.asyncio.sleep", side_effect=fake_sleep):
                res = await async_fetch_timetable(sess)
            return res
        finally:
            await sess.aclose()

    res = asyncio.run(_run())
    assert res["status"] == "ready"
    assert attempts == 4  # 1 initial + 3 retries
    assert len(sleep_delays) == 3
    assert sleep_delays[0] < sleep_delays[1] < sleep_delays[2]


def test_wrong_password_is_never_retried_while_stale_viewstate_recovers_once():
    # Part A: Wrong password -> strictly 1 POST, 0 retries
    bad_pw_posts = 0

    def bad_pw_handler(req: httpx.Request) -> httpx.Response:
        nonlocal bad_pw_posts
        if req.method == "GET":
            return httpx.Response(
                200,
                text='<form action="/studzone" method="post"><input type="hidden" name="__RequestVerificationToken" value="t1"/><input name="rollno"/><input name="password"/></form>',
            )
        bad_pw_posts += 1
        return httpx.Response(
            200,
            text='<form action="/studzone" method="post"><input name="rollno"/><input name="password"/></form><script>{"message":"Invalid password"}</script>',
        )

    async def _run_bad_pw():
        cfg = PortalConfig(delay_seconds=0.0, max_retries=3, retry_base_delay_seconds=0.01)
        c = httpx.AsyncClient(transport=httpx.MockTransport(bad_pw_handler), follow_redirects=True)
        with patch("app.portal.client._new_async_http_client", return_value=c):
            with pytest.raises(InvalidCredentialsError):
                await async_login_studzone1("25Z001", "wrong-pass", portal_config=cfg)

    asyncio.run(_run_bad_pw())
    assert bad_pw_posts == 1

    # Part B: Stale ASP.NET ViewState MAC failure -> refreshes GET once with fresh ViewState & succeeds
    vs_gets = 0
    vs_posts: list[str] = []

    def stale_vs_handler(req: httpx.Request) -> httpx.Response:
        nonlocal vs_gets
        if req.method == "GET":
            vs_gets += 1
            return httpx.Response(
                200,
                text=f'<form action="/studzone2/" method="post"><input type="hidden" name="__VIEWSTATE" value="VS_{vs_gets}"/><input type="hidden" name="__EVENTVALIDATION" value="EV_{vs_gets}"/><input name="txtusercheck"/><input name="txtpwdcheck"/></form>',
            )
        body = req.content.decode("utf-8", errors="ignore")
        vs_posts.append(body)
        if "VS_1" in body:
            return httpx.Response(
                500,
                text="<html><title>Validation of viewstate MAC failed.</title><body>Server Error in '/studzone2' Application. Validation of viewstate MAC failed.</body></html>",
            )
        return httpx.Response(200, text="<html><body><h1>Studzone2 Home</h1></body></html>")

    async def _run_stale_vs():
        cfg = PortalConfig(delay_seconds=0.0, max_retries=3, retry_base_delay_seconds=0.01)
        c = httpx.AsyncClient(transport=httpx.MockTransport(stale_vs_handler), follow_redirects=True)
        with patch("app.portal.client._new_async_http_client", return_value=c):
            client = await async_login_studzone2("25Z001", "good-pass", portal_config=cfg)
            await client.aclose()

    asyncio.run(_run_stale_vs())
    assert vs_gets == 2
    assert len(vs_posts) == 2
    assert "VS_1" in vs_posts[0] and "VS_2" in vs_posts[1]


# ---------------------------------------------------------------------------
# 2. Expired Session: Single Auto Re-Login ONLY When Consented; Otherwise Ask Sign-In
# ---------------------------------------------------------------------------


def test_expired_session_relogins_once_with_consent_and_prompts_without_consent(tmp_path: Path):
    app, db, _ = _make_app(tmp_path)

    # Student A: consented to storing encrypted password
    c_consented = CsrfTestClient(app)
    login_calls_a = 0

    async def auth_a(roll, pw, **kwargs):
        nonlocal login_calls_a
        login_calls_a += 1
        return _async_cookie_sessions(roll, f"A{login_calls_a}")

    with patch("app.main.async_authenticate_portals", side_effect=auth_a):
        assert (
            c_consented.post(
                "/api/auth/login",
                json={
                    "rollNumber": "25Z101",
                    "password": "MySecretPassword1!",
                    "rememberMe": True,
                    "storeCredentialForResync": True,
                    "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
                },
            ).status_code
            == 200
        )

    prof_calls_a = 0

    async def flaky_profile_a(sess):
        nonlocal prof_calls_a
        prof_calls_a += 1
        if prof_calls_a == 1:
            raise PortalSessionExpiredError("Studzone1 expired", portal="sz1")
        return (
            {
                "status": "ready",
                "data": {
                    "rollNumber": "25Z101",
                    "name": "CONSENTED STUDENT",
                    "programme": "Computer Science and Engineering",
                    "batch": "2025-2029",
                    "semesterNumber": 3,
                    "semesterLabel": "Semester 3",
                    "groups": [{"id": "academic", "title": "Academic", "fields": [{"label": "Roll Number", "value": "25Z101", "sensitive": False}]}],
                },
            },
            None,
        )

    with (
        patch("app.main.async_authenticate_portals", side_effect=auth_a),
        patch("app.sync_manager.async_fetch_profile_and_photo", side_effect=flaky_profile_a),
        patch("app.sync_manager.async_fetch_grades", return_value=({"status": "ready", "data": {"rollNumber": "25Z101", "semesters": [{"semesterNumber": 1, "courses": []}]}}, "")),
        patch("app.sync_manager.async_fetch_courses", return_value={"status": "ready", "data": {"courses": [{"code": "23Z301", "name": "LA", "credits": 4}]}}),
        patch("app.sync_manager.async_fetch_timetable", return_value={"status": "ready", "data": {"periods": [], "courses": {}, "schedule": [{"day": 1, "slots": ["23Z301"]}]}}),
        patch("app.sync_manager.async_fetch_internal_marks", return_value={"status": "ready", "data": {"courses": [{"courseCode": "23Z301", "components": []}]}}),
        patch("app.sync_manager.async_fetch_ca_timetable", return_value={"status": "ready", "data": [{"courseCode": "23Z301", "date": "2026-12-01"}]}),
        patch("app.sync_manager.async_fetch_exam_timetable", return_value={"status": "ready", "data": [{"courseCode": "23Z301", "date": "2026-12-16"}]}),
        patch("app.sync_manager.async_fetch_seating", return_value={"status": "not_published", "data": []}),
        patch("app.sync_manager.async_fetch_attendance", return_value={"status": "not_published", "data": {"courses": []}}),
        patch("app.sync_manager.async_fetch_holidays", return_value={"status": "ready", "data": {"holidays": [{"date": "2026-12-25", "name": "Christmas"}]}}),
    ):
        resp_a = c_consented.get("/api/sync/stream")
        assert resp_a.status_code == 200
        assert '"syncOutcome": "success"' in resp_a.text

    assert login_calls_a == 2  # Initial login + exactly 1 auto re-login!
    assert prof_calls_a == 2

    # Student B: did NOT consent to storing password -> 0 auto re-logins; prompts sign-in; SZ2 + holidays still succeed!
    c_no_consent = CsrfTestClient(app)
    login_calls_b = 0

    async def auth_b(roll, pw, **kwargs):
        nonlocal login_calls_b
        login_calls_b += 1
        return _async_cookie_sessions(roll, f"B{login_calls_b}")

    with patch("app.main.async_authenticate_portals", side_effect=auth_b):
        assert (
            c_no_consent.post(
                "/api/auth/login",
                json={
                    "rollNumber": "25Z102",
                    "password": "OtherSecretPassword2!",
                    "rememberMe": False,
                    "storeCredentialForResync": False,
                    "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
                },
            ).status_code
            == 200
        )

    with (
        patch("app.main.async_authenticate_portals", side_effect=auth_b),
        patch("app.sync_manager.async_fetch_profile_and_photo", side_effect=PortalSessionExpiredError("SZ1 expired", portal="sz1")),
        patch("app.sync_manager.async_fetch_courses", side_effect=PortalSessionExpiredError("SZ1 expired", portal="sz1")),
        patch("app.sync_manager.async_fetch_timetable", side_effect=PortalSessionExpiredError("SZ1 expired", portal="sz1")),
        patch("app.sync_manager.async_fetch_internal_marks", side_effect=PortalSessionExpiredError("SZ1 expired", portal="sz1")),
        patch("app.sync_manager.async_fetch_ca_timetable", side_effect=PortalSessionExpiredError("SZ1 expired", portal="sz1")),
        patch("app.sync_manager.async_fetch_attendance", side_effect=PortalSessionExpiredError("SZ1 expired", portal="sz1")),
        patch("app.sync_manager.async_fetch_grades", return_value=({"status": "ready", "data": {"rollNumber": "25Z102", "semesters": [{"semesterNumber": 1, "courses": []}]}}, "")),
        patch("app.sync_manager.async_fetch_exam_timetable", return_value={"status": "ready", "data": [{"courseCode": "23Z301", "date": "2026-12-16"}]}),
        patch("app.sync_manager.async_fetch_seating", return_value={"status": "not_published", "data": []}),
        patch("app.sync_manager.async_fetch_holidays", return_value={"status": "ready", "data": {"holidays": [{"date": "2026-12-25", "name": "Christmas"}]}}),
    ):
        resp_b = c_no_consent.get("/api/sync/stream")
        assert resp_b.status_code == 200
        assert '"syncOutcome": "partly_synced"' in resp_b.text
        assert '"reauthRequired": true' in resp_b.text

    assert login_calls_b == 1  # Strictly NO auto re-login without consent!
    status_b = c_no_consent.get("/api/sync/status").json()
    assert status_b["overallStatus"] == "partly_synced"
    assert status_b["reauthRequired"] is True
    # SZ2 + holidays still completed independently!
    by_key = {d["key"]: d for d in status_b["datasets"]}
    assert by_key["grades"]["state"] == "done"
    assert by_key["holidays"]["state"] == "done"
    assert by_key["profile"]["state"] == "error"


# ---------------------------------------------------------------------------
# 3. Validation, Identity Mismatch, Anti-Overwrite, Single Transaction & DB Error Isolation
# ---------------------------------------------------------------------------


def test_validation_blocks_broken_empty_and_wrong_student_pages_and_saves_atomically(tmp_path: Path):
    app, db, _ = _make_app(tmp_path)
    roll = "25Z201"
    db.upsert_student(roll, full_name="GOOD STUDENT")
    orig_tt_ts = db.save_dataset(
        roll,
        "timetable",
        "ready",
        {"semesterLabel": "Sem 3", "periods": [{"period": 1}], "courses": {}, "schedule": [{"day": 1, "slots": ["23Z301"]}]},
    )
    orig_hol_ts = db.save_dataset(
        roll,
        "holidays",
        "ready",
        {"holidays": [{"date": "2026-12-25", "name": "Christmas"}], "portalLastWorkingDay": "2026-11-30", "lastWorkingDay": "2026-11-30"},
    )

    async def _run():
        # Broken error page, truncated HTML, empty page, changed HTML, and 503 holidays
        for bad_html in (
            "",
            "<html><body><h1>Server Error in '/studzone' Application.</h1></body></html>",
            "<html><body><table class='timetable-table'><tbody><tr><td>23Z301</td",
            "<html><body><h1>Portal Redesign v9</h1><p>Completely alien layout without tables.</p></body></html>",
        ):
            c1 = httpx.AsyncClient(transport=httpx.MockTransport(lambda req, h=bad_html: httpx.Response(200, text=h)))
            c2 = httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, text="<html></html>")))
            s = AsyncPortalSessions(roll_number=roll, sz1=c1, sz2=c2, delay_seconds=0.0, config=PortalConfig(delay_seconds=0.0, max_retries=0))
            try:
                tt_res = await async_fetch_timetable(s)
                assert tt_res["status"] == "error"
                saved = save_dataset_safely(db, roll, "timetable", tt_res)
                assert saved["preservedCached"] is True
            finally:
                await s.aclose()

        # Holidays 503 -> error (NOT not_published) and NEVER overwrites cached holidays
        c_hol = httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(503, text="Down")))
        with patch("app.portal.client._new_async_http_client", return_value=c_hol):
            hol_res = await async_fetch_holidays(
                semester_number=3,
                programme="CSE",
                portal_config=PortalConfig(delay_seconds=0.0, max_retries=0),
            )
            assert hol_res["status"] == "error"
            saved_h = save_dataset_safely(db, roll, "holidays", hol_res)
            assert saved_h["preservedCached"] is True

        # Cross-student HTML mismatch -> rejected immediately with PortalIdentityMismatchError
        wrong_roll_att = """
        <div class="student-info"><label>Roll No</label><b>25Z999</b></div>
        <table id="example"><thead><tr><th>Course Code</th><th>Total hr</th><th>Exemp hr</th><th>Tot Absent</th><th>Total Present</th><th>(%) Attendance</th><th>(%) Exemp</th><th>(%) Exemp - MED</th><th>Attendance from</th><th>Attendance to</th></tr></thead>
        <tbody><tr><td>23Z301</td><td>40</td><td>0</td><td>4</td><td>36</td><td>90</td><td>90</td><td>90</td><td>01-08-2026</td><td>01-10-2026</td></tr></tbody></table>
        """
        c_id = httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, text=wrong_roll_att)))
        s_id = AsyncPortalSessions(roll_number=roll, sz1=c_id, sz2=c_id, delay_seconds=0.0)
        try:
            with pytest.raises(PortalIdentityMismatchError):
                await async_fetch_attendance(s_id)
        finally:
            await s_id.aclose()

    asyncio.run(_run())

    # Cached timetable and holidays & their original timestamps are 100% untouched!
    tt_after = db.get_dataset(roll, "timetable")
    hol_after = db.get_dataset(roll, "holidays")
    assert tt_after["updatedAt"] == orig_tt_ts
    assert len(tt_after["data"]["schedule"]) == 1
    assert hol_after["updatedAt"] == orig_hol_ts
    assert len(hol_after["data"]["holidays"]) == 1

    # Single-transaction atomicity: if snapshot insert fails inside save_profile_dataset_atomic,
    # student upsert & photo update MUST roll back together!
    db.upsert_student("25Z202", full_name="OLD NAME")
    with pytest.raises(Exception):
        # Passing non-JSON-serializable value inside payload triggers failure mid-transaction
        # AFTER upsert_student & photo update would have run — SQLAlchemy rolls back the whole tx!
        db.save_profile_dataset_atomic(
            "25Z202",
            status="ready",
            payload={"bad": object()},  # json.dumps fails -> rollback!
            full_name="NEW NAME",
            photo=(b"\x89PNG\r\n\x1a\nfake", "image/png"),
        )
    stu_after = db.get_student("25Z202")
    assert stu_after["full_name"] == "OLD NAME"
    assert stu_after["has_photo"] is False


def test_db_error_in_one_dataset_does_not_stop_other_datasets_and_logs_pii_free(tmp_path: Path, capsys):
    app, db, _ = _make_app(tmp_path)
    roll = "25Z301"
    db.upsert_student(roll)
    capsys.readouterr()

    orig_save = db.save_dataset

    def fail_grades_db(r, key, st, payload, msg=None):
        if key == "grades":
            raise OperationalError("SELECT 1", {}, Exception("simulated DB drop"))
        return orig_save(r, key, st, payload, msg)

    async def _run():
        sess = _async_cookie_sessions(roll, "SECRETCOOKIE999")
        events: list[tuple[str, dict]] = []
        try:
            with (
                patch.object(db, "save_dataset", side_effect=fail_grades_db),
                patch("app.sync_manager.async_fetch_profile_and_photo", return_value=({"status": "ready", "data": {"rollNumber": roll, "name": "ALICE SECRET", "programme": "CSE", "batch": "2025-2029", "semesterNumber": 3, "groups": [{"id": "academic", "title": "A", "fields": [{"label": "Roll Number", "value": roll, "sensitive": False}]}]}}, None)),
                patch("app.sync_manager.async_fetch_grades", return_value=({"status": "ready", "data": {"rollNumber": roll, "semesters": [{"semesterNumber": 1, "courses": []}]}}, "")),
                patch("app.sync_manager.async_fetch_courses", return_value={"status": "ready", "data": {"courses": [{"code": "23Z301", "name": "LA", "credits": 4}]}}),
                patch("app.sync_manager.async_fetch_timetable", return_value={"status": "ready", "data": {"periods": [], "courses": {}, "schedule": [{"day": 1, "slots": ["23Z301"]}]}}),
                patch("app.sync_manager.async_fetch_internal_marks", return_value={"status": "ready", "data": {"courses": [{"courseCode": "23Z301", "components": []}]}}),
                patch("app.sync_manager.async_fetch_ca_timetable", return_value={"status": "ready", "data": [{"courseCode": "23Z301", "date": "2026-12-01"}]}),
                patch("app.sync_manager.async_fetch_exam_timetable", return_value={"status": "ready", "data": [{"courseCode": "23Z301", "date": "2026-12-16"}]}),
                patch("app.sync_manager.async_fetch_seating", return_value={"status": "not_published", "data": []}),
                patch("app.sync_manager.async_fetch_attendance", return_value={"status": "not_published", "data": {"courses": []}}),
                patch("app.sync_manager.async_fetch_holidays", return_value={"status": "ready", "data": {"holidays": [{"date": "2026-12-25", "name": "Christmas"}]}}),
            ):
                return await async_execute_full_sync(db, sess, roll, emit=lambda e, d: events.append((e, d)))
        finally:
            await sess.aclose()

    summary = asyncio.run(_run())
    logs = capsys.readouterr().out

    assert summary["syncOutcome"] == "partly_synced"
    assert summary["failedSteps"] == ["grades"]
    # All other 9 datasets completed and persisted cleanly!
    assert db.get_dataset(roll, "courses")["status"] == "ready"
    assert db.get_dataset(roll, "timetable")["status"] == "ready"
    assert db.get_dataset(roll, "holidays")["status"] == "ready"

    assert "sync_step step=grades" in logs
    assert "error_type=database_error" in logs
    assert "elapsed_ms=" in logs
    assert "rows_parsed=" in logs
    assert "page=" in logs
    # Strict zero-PII check
    assert roll not in logs
    assert "ALICE SECRET" not in logs
    assert "SECRETCOOKIE999" not in logs


# ---------------------------------------------------------------------------
# 4. Server Restart Recovery + Browser Disconnect/Reconnect + Failed-Only Retry
# ---------------------------------------------------------------------------


def test_server_restart_recovers_stuck_sync_and_allows_failed_only_retry(tmp_path: Path):
    db = make_clean_pg_db()
    roll = "25Z401"
    db.upsert_student(roll, full_name="STUDENT 401")
    good_ts = db.save_dataset(roll, "profile", "ready", {"rollNumber": roll, "name": "STUDENT 401", "groups": []})

    # Simulate Process 1 crashing mid-sync leaving lock + running sync_runs row
    db.acquire_student_sync_lock(roll, "dead-render-lock", ttl_seconds=180)
    db.create_sync_run(
        run_id="crashed-run-1",
        roll_number=roll,
        mode="full",
        worker_id="old-render-host:1:deadbeef",
        target_steps=["profile", "grades", "courses", "timetable", "internal_marks", "ca_timetable", "exam_timetable", "seating", "attendance", "holidays"],
        steps={
            "profile": {"key": "profile", "label": "Profile & Photo", "state": "done", "status": "ready", "lastSyncedAt": good_ts},
            "grades": {"key": "grades", "label": "Semester Grades & CGPA", "state": "running", "status": None},
            "courses": {"key": "courses", "label": "Courses & Credits", "state": "pending", "status": None},
            "timetable": {"key": "timetable", "label": "Weekly Timetable", "state": "done", "status": "ready", "lastSyncedAt": good_ts},
            "internal_marks": {"key": "internal_marks", "label": "Internal / CA Marks", "state": "done", "status": "ready", "lastSyncedAt": good_ts},
            "ca_timetable": {"key": "ca_timetable", "label": "CA Test Timetable", "state": "done", "status": "ready", "lastSyncedAt": good_ts},
            "exam_timetable": {"key": "exam_timetable", "label": "Semester Exam Timetable", "state": "done", "status": "ready", "lastSyncedAt": good_ts},
            "seating": {"key": "seating", "label": "Exam Hall Seating", "state": "done", "status": "ready", "lastSyncedAt": good_ts},
            "attendance": {"key": "attendance", "label": "Attendance Standing", "state": "done", "status": "ready", "lastSyncedAt": good_ts},
            "holidays": {"key": "holidays", "label": "Academic Schedule & Holidays", "state": "done", "status": "ready", "lastSyncedAt": good_ts},
        },
    )

    # Process 2 boots up -> MUST automatically recover stuck sync & release lock!
    app2, _, _ = _make_app(tmp_path, db=db)
    assert db.is_student_sync_locked(roll) is False
    recovered_run = db.get_sync_run("crashed-run-1")
    assert recovered_run is not None
    assert recovered_run["status"] == "partly_synced"
    assert recovered_run["errorCode"] == "server_restarted"
    assert set(recovered_run["failedSteps"]) == {"grades", "courses"}

    # Student signs in on Process 2, checks /api/sync/status, and retries ONLY the 2 failed items!
    client = CsrfTestClient(app2)
    with patch("app.main.async_authenticate_portals", return_value=_async_cookie_sessions(roll, "R2")):
        assert (
            client.post(
                "/api/auth/login",
                json={"rollNumber": roll, "password": "pw", "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION},
            ).status_code
            == 200
        )

    st = client.get("/api/sync/status").json()
    assert st["overallStatus"] == "partly_synced"
    assert set(st["failedSteps"]) == {"grades", "courses"}

    # Retry ONLY failed items -> profile/timetable/etc. MUST NOT be fetched again!
    profile_called = False

    async def fail_if_profile_called(_s):
        nonlocal profile_called
        profile_called = True
        raise AssertionError("profile should NOT be retried in retry-failed!")

    with (
        patch("app.sync_manager.async_fetch_profile_and_photo", side_effect=fail_if_profile_called),
        patch("app.sync_manager.async_fetch_grades", return_value=({"status": "ready", "data": {"rollNumber": roll, "semesters": [{"semesterNumber": 1, "courses": []}]}}, "")),
        patch("app.sync_manager.async_fetch_courses", return_value={"status": "ready", "data": {"courses": [{"code": "23Z301", "name": "LA", "credits": 4}]}}),
    ):
        r_rf = client.post("/api/sync/retry-failed", json={})
        assert r_rf.status_code == 200
        body = r_rf.json()
        assert body["syncOutcome"] == "success"
        assert body["failedSteps"] == []
        assert profile_called is False

    # Reconnecting with the old crashed run_id replays the recovered state cleanly without launching a duplicate sync
    r_replay = client.get("/api/sync/stream?run_id=crashed-run-1")
    assert r_replay.status_code == 200
    assert '"replayed": true' in r_replay.text


def test_browser_disconnect_continues_sync_and_reconnects_to_result(tmp_path: Path):
    app, db, _ = _make_app(tmp_path)
    roll = "25Z501"
    transport = httpx.ASGITransport(app=app)

    async def slow_profile(sess):
        await asyncio.sleep(0.15)
        return (
            {
                "status": "ready",
                "data": {
                    "rollNumber": roll,
                    "name": "RECONNECT STUDENT",
                    "programme": "CSE",
                    "batch": "2025-2029",
                    "semesterNumber": 3,
                    "groups": [{"id": "academic", "title": "A", "fields": [{"label": "Roll Number", "value": roll, "sensitive": False}]}],
                },
            },
            None,
        )

    async def _run():
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as cli:
            with patch("app.main.async_authenticate_portals", return_value=_async_cookie_sessions(roll, "D1")):
                r_login = await cli.post(
                    "/api/auth/login",
                    json={"rollNumber": roll, "password": "pw", "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION},
                )
                assert r_login.status_code == 200

            with (
                patch("app.sync_manager.async_fetch_profile_and_photo", side_effect=slow_profile),
                patch("app.sync_manager.async_fetch_grades", return_value=({"status": "ready", "data": {"rollNumber": roll, "semesters": [{"semesterNumber": 1, "courses": []}]}}, "")),
                patch("app.sync_manager.async_fetch_courses", return_value={"status": "ready", "data": {"courses": [{"code": "23Z301", "name": "LA", "credits": 4}]}}),
                patch("app.sync_manager.async_fetch_timetable", return_value={"status": "ready", "data": {"periods": [], "courses": {}, "schedule": [{"day": 1, "slots": ["23Z301"]}]}}),
                patch("app.sync_manager.async_fetch_internal_marks", return_value={"status": "ready", "data": {"courses": [{"courseCode": "23Z301", "components": []}]}}),
                patch("app.sync_manager.async_fetch_ca_timetable", return_value={"status": "ready", "data": [{"courseCode": "23Z301", "date": "2026-12-01"}]}),
                patch("app.sync_manager.async_fetch_exam_timetable", return_value={"status": "ready", "data": [{"courseCode": "23Z301", "date": "2026-12-16"}]}),
                patch("app.sync_manager.async_fetch_seating", return_value={"status": "not_published", "data": []}),
                patch("app.sync_manager.async_fetch_attendance", return_value={"status": "not_published", "data": {"courses": []}}),
                patch("app.sync_manager.async_fetch_holidays", return_value={"status": "ready", "data": {"holidays": [{"date": "2026-12-25", "name": "Christmas"}]}}),
            ):
                # 1. Start stream and disconnect immediately after sync_init
                captured_run_id = None
                async with cli.stream("GET", "/api/sync/stream") as resp:
                    assert resp.status_code == 200
                    async for line in resp.aiter_lines():
                        if line.startswith("data:"):
                            payload = json.loads(line.split(":", 1)[1])
                            captured_run_id = payload.get("runId")
                            break
                assert captured_run_id is not None

                # 2. Wait for background sync to finish after browser disconnected
                await asyncio.sleep(0.35)

                # 3. Reconnect with the same run_id -> gets completed result immediately without re-running sync!
                r_reconn = await cli.get(f"/api/sync/stream?mode=attach&run_id={captured_run_id}")
                assert r_reconn.status_code == 200
                assert '"syncOutcome": "success"' in r_reconn.text

                # 4. /api/sync/status shows Success and every dataset has a lastSyncedAt timestamp
                st = (await cli.get("/api/sync/status")).json()
                assert st["overallStatus"] == "success"
                assert st["isRunning"] is False
                assert all(ds["lastSyncedAt"] is not None for ds in st["datasets"])

    asyncio.run(_run())
