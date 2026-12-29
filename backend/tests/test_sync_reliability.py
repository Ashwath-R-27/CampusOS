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

    # Student B: did NOT consent to storing encrypted password.
    # 1) First sync right after login can use the short-lived in-memory password for ONE recovery
    #    attempt, and discards the in-memory password as soon as that sync finishes.
    # 2) Subsequent sync after the in-memory password is discarded has 0 auto re-logins and
    #    prompts "Sign In Again", while SZ2 + holidays still succeed!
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

    # First sync right after login succeeds cleanly and discards the in-memory password
    with (
        patch("app.main.async_authenticate_portals", side_effect=auth_b),
        patch("app.sync_manager.async_fetch_profile_and_photo", return_value=({"status": "ready", "data": {"rollNumber": "25Z102", "name": "NO CONSENT", "programme": "BE CSE", "semesterNumber": 3}}, None)),
        patch("app.sync_manager.async_fetch_grades", return_value=({"status": "ready", "data": {"rollNumber": "25Z102", "semesters": [{"semesterNumber": 1, "courses": []}]}}, "")),
        patch("app.sync_manager.async_fetch_courses", return_value={"status": "ready", "data": {"courses": [{"code": "23Z301", "name": "LA", "credits": 4}]}}),
        patch("app.sync_manager.async_fetch_timetable", return_value={"status": "ready", "data": {"periods": [], "courses": {}, "schedule": [{"day": 1, "slots": ["23Z301"]}]}}),
        patch("app.sync_manager.async_fetch_internal_marks", return_value={"status": "ready", "data": {"courses": [{"courseCode": "23Z301", "components": []}]}}),
        patch("app.sync_manager.async_fetch_ca_timetable", return_value={"status": "ready", "data": [{"courseCode": "23Z301", "date": "2026-12-01"}]}),
        patch("app.sync_manager.async_fetch_exam_timetable", return_value={"status": "ready", "data": [{"courseCode": "23Z301", "date": "2026-12-16"}]}),
        patch("app.sync_manager.async_fetch_seating", return_value={"status": "not_published", "data": []}),
        patch("app.sync_manager.async_fetch_attendance", return_value={"status": "not_published", "data": {"courses": []}}),
        patch("app.sync_manager.async_fetch_holidays", return_value={"status": "ready", "data": {"holidays": [{"date": "2026-12-25", "name": "Christmas"}]}}),
    ):
        r_b1 = c_no_consent.get("/api/sync/stream")
        assert r_b1.status_code == 200
        assert '"syncOutcome": "success"' in r_b1.text
    assert login_calls_b == 1

    # Second sync later: in-memory password was already discarded -> 0 auto re-logins; prompts sign-in!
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

    assert login_calls_b == 1  # Strictly NO auto re-login after in-memory password discarded!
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


def test_attendance_unpublished_ignores_optional_sz2_session_expiry():
    """
    Regression test for Attendance Standing failing when attendance is unpublished
    ("On Process.....") on Studzone1 and the optional Studzone2 status lookup
    redirects to the Studzone2 login page (or returns 401/403).
    """
    from unittest.mock import MagicMock
    from app.portal.client import (
        AsyncPortalSessions,
        PortalConfig,
        PortalSessionExpiredError,
        PortalSessions,
        async_fetch_attendance,
        fetch_attendance,
    )

    test_db = make_clean_pg_db()

    roll = "25Z081"
    sz1_unpublished_html = """<!doctype html><html><body>
      <div class="student-info"><label>Roll No</label><b>25Z081</b></div>
      <div class="student-info"><label>Name</label><b>Demo Student</b></div>
      <table id="example"><thead><tr><th>Course Code</th></tr></thead>
      <tbody><tr><td class="dataTables_empty">No data available in table</td></tr></tbody></table>
    </body></html>"""
    sz2_login_html = """<html><head><title>Login</title></head><body>
      <form><input name="txtusercheck" /><input name="txtpwdcheck" /><input name="abcd3" /></form>
    </body></html>"""

    # 1. Async path: Studzone1 succeeds with unpublished attendance; optional sz2 lookup hits login HTML
    async def _run_async():
        def handler(request: httpx.Request) -> httpx.Response:
            if "Attendance/StudentPercentage" in str(request.url):
                return httpx.Response(200, text=sz1_unpublished_html, request=request)
            if "AttWfPercView.aspx" in str(request.url):
                return httpx.Response(200, text=sz2_login_html, request=request)
            return httpx.Response(404, text="not found", request=request)

        transport = httpx.MockTransport(handler)
        cfg = PortalConfig(
            sz1_base="https://ecampus.psgtech.ac.in",
            sz2_base="https://ecampus.psgtech.ac.in",
            delay_seconds=0.0,
            max_retries=0,
        )
        sessions = AsyncPortalSessions(
            sz1=httpx.AsyncClient(transport=transport),
            sz2=httpx.AsyncClient(transport=transport),
            roll_number=roll,
            config=cfg,
        )
        try:
            res = await async_fetch_attendance(sessions)
        finally:
            await sessions.aclose()

        assert res["status"] == "not_published"
        assert res["message"] == "Yet to be Published"
        assert res["data"]["courses"] == []

        # Also verify HTTP 401 from optional sz2 lookup does not fail unpublished attendance
        def handler_401(request: httpx.Request) -> httpx.Response:
            if "Attendance/StudentPercentage" in str(request.url):
                return httpx.Response(200, text=sz1_unpublished_html, request=request)
            if "AttWfPercView.aspx" in str(request.url):
                return httpx.Response(401, text="Unauthorized", request=request)
            return httpx.Response(404, text="not found", request=request)

        t401 = httpx.MockTransport(handler_401)
        s401 = AsyncPortalSessions(
            sz1=httpx.AsyncClient(transport=t401),
            sz2=httpx.AsyncClient(transport=t401),
            roll_number=roll,
            config=cfg,
        )
        try:
            res_401 = await async_fetch_attendance(s401)
        finally:
            await s401.aclose()

        assert res_401["status"] == "not_published"
        assert res_401["message"] == "Yet to be Published"

        # 2. Full sync treats unpublished attendance as success (NOT failure) and marks "Yet to be Published"
        test_db.upsert_student(roll, full_name="Demo Student")
        events: list[tuple[str, dict]] = []
        dummy_sessions = _async_cookie_sessions(roll, "U1")
        try:
            with (
                patch("app.sync_manager.async_fetch_profile_and_photo", return_value=({"status": "ready", "data": {"rollNumber": roll, "name": "Demo Student", "programme": "BE CSE", "semesterNumber": 3}}, None)),
                patch("app.sync_manager.async_fetch_grades", return_value=({"status": "not_published", "data": {"rollNumber": roll, "semesters": []}, "message": "Semester grades are not yet published on the portal."}, "")),
                patch("app.sync_manager.async_fetch_courses", return_value={"status": "ready", "data": {"courses": [{"code": "23Z301", "name": "LA", "credits": 4}]}}),
                patch("app.sync_manager.async_fetch_timetable", return_value={"status": "ready", "data": {"periods": [], "courses": {}, "schedule": [{"day": 1, "slots": ["23Z301"]}]}}),
                patch("app.sync_manager.async_fetch_internal_marks", return_value={"status": "not_published", "data": {"courses": []}}),
                patch("app.sync_manager.async_fetch_ca_timetable", return_value={"status": "not_published", "data": [], "message": "CA test timetable not yet published on the portal."}),
                patch("app.sync_manager.async_fetch_exam_timetable", return_value={"status": "not_published", "data": []}),
                patch("app.sync_manager.async_fetch_seating", return_value={"status": "not_published", "data": []}),
                patch("app.sync_manager.async_fetch_attendance", return_value=res),
                patch("app.sync_manager.async_fetch_holidays", return_value={"status": "ready", "data": {"holidays": [{"date": "2026-12-25", "name": "Christmas"}]}}),
            ):
                summary = await async_execute_full_sync(
                    test_db,
                    dummy_sessions,
                    roll,
                    emit=lambda ev, data: events.append((ev, data)),
                )
        finally:
            await dummy_sessions.aclose()

        assert summary["syncOutcome"] == "success"
        assert summary["failedSteps"] == []
        assert summary["reauthRequired"] is False
        att_snap = test_db.get_dataset(roll, "attendance")
        assert att_snap is not None
        assert att_snap["status"] == "not_published"
        assert att_snap["message"] == "Yet to be Published"
        grades_snap = test_db.get_dataset(roll, "grades")
        assert grades_snap is not None
        assert grades_snap["status"] == "not_published"
        assert grades_snap["message"] == "Yet to be Published"

    asyncio.run(_run_async())

    # 3. Sync path: same guarantee in fetch_attendance
    class _StubResp:
        def __init__(self, status_code: int, text: str, url: str) -> None:
            self.status_code = status_code
            self.text = text
            self.url = url

    cfg = PortalConfig(delay_seconds=0.0, max_retries=0)
    urls = cfg.urls()
    sync_sessions = MagicMock(spec=PortalSessions)
    sync_sessions.roll_number = roll
    sync_sessions.config = cfg
    sync_sessions.url.side_effect = lambda key: urls[key]
    sync_sessions.get_sz1.return_value = _StubResp(200, sz1_unpublished_html, urls["sz1_attendance"])
    sync_sessions.get_sz2.side_effect = PortalSessionExpiredError("Studzone2 session expired.", portal="sz2")

    sync_res = fetch_attendance(sync_sessions)
    assert sync_res["status"] == "not_published"
    assert sync_res["message"] == "Yet to be Published"


def test_attendance_sync_failure_preserves_saved_data_with_attendance_up_to_date(capsys):
    """
    When attendance fails to sync (either via exception like timeout OR error result),
    previously saved attendance data MUST remain intact, marked with `portalUpdating=True`
    and `message="Attendance up to <date>"` (and original `fetched_at` preserved),
    while real failures continue to be logged PII-free.
    """
    from app.logging_config import configure_logging
    from app.sync_manager import save_attendance_safely

    test_db = make_clean_pg_db()
    configure_logging(Settings(log_level="INFO"))
    roll = "25Z082"
    test_db.upsert_student(roll, full_name="Saved Attendance Student")

    # Seed valid saved attendance snapshot up to 2026-03-14
    good_att = {
        "status": "ready",
        "data": {
            "studentName": "Saved Attendance Student",
            "rollNumber": roll,
            "semesterLabel": "Semester 4",
            "lastSyncedDate": "2026-03-14",
            "attendanceFrom": "2026-01-05",
            "hasPerDayRecords": False,
            "courses": [
                {
                    "courseCode": "23Z301",
                    "courseName": "Linear Algebra",
                    "total": 40,
                    "present": 35,
                    "absent": 4,
                    "exempted": 1,
                    "percentage": 88,
                    "medicalExemptionPercentage": 90,
                    "attendanceFrom": "2026-01-05",
                    "attendanceTo": "2026-03-14",
                }
            ],
        },
    }
    saved_initial, _ = save_attendance_safely(test_db, roll, good_att)
    original_synced_at = saved_initial["lastSyncedAt"]
    assert saved_initial["data"]["portalUpdating"] is False

    async def _run():
        sessions = _async_cookie_sessions(roll, "F1")
        try:
            # Failure case 1: async_fetch_attendance raises asyncio.TimeoutError
            with (
                patch("app.sync_manager.async_fetch_attendance", side_effect=asyncio.TimeoutError()),
            ):
                summary_timeout = await async_execute_full_sync(
                    test_db,
                    sessions,
                    roll,
                    emit=lambda _ev, _data: None,
                    target_steps=["attendance"],
                )
        finally:
            await sessions.aclose()

        assert "attendance" in summary_timeout["failedSteps"]
        snap_after_timeout = test_db.get_dataset(roll, "attendance")
        assert snap_after_timeout is not None
        assert snap_after_timeout["status"] == "ready"
        assert snap_after_timeout["updatedAt"] == original_synced_at
        assert snap_after_timeout["message"] == "Attendance up to 2026-03-14"
        assert snap_after_timeout["data"]["portalUpdating"] is True
        assert snap_after_timeout["data"]["lastSyncedDate"] == "2026-03-14"
        assert snap_after_timeout["data"]["courses"][0]["present"] == 35

    asyncio.run(_run())

    out = capsys.readouterr().out
    assert "sync_step step=attendance" in out
    assert "status=error" in out
    assert "error_type=timeout" in out
    assert "preserved_cached=true" in out
    assert roll not in out
    assert "Saved Attendance Student" not in out


# ---------------------------------------------------------------------------
# 8. Real Fake-Portal Integration Tests:
#    - Expiry halfway through Studzone1 & halfway through Studzone2 (302 + ORA-01403)
#    - Ephemeral in-memory password used once for recovery, then discarded on sync end
#    - Wrong password during recovery NEVER retried -> prompts "Sign In Again"
#    - Concurrent users (strict session & per-portal serialization, zero cross-student leaks)
#    - Repeated syncs & non-false-positive error/unpublished page detection
# ---------------------------------------------------------------------------


def _start_fake_portal_server():
    import socket
    import threading
    import uvicorn
    from loadtest.fake_portal import create_fake_portal_app

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    fp_app = create_fake_portal_app()
    config = uvicorn.Config(fp_app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    base = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        try:
            r = httpx.get(f"{base}/health", timeout=0.5)
            if r.status_code == 200:
                return base, server, thread
        except Exception:
            time.sleep(0.05)
    raise RuntimeError("Fake portal server failed to start")


def _make_fake_portal_backend(tmp_path: Path, fp_base: str):
    settings = Settings(
        app_env="test",
        database_url=TEST_POSTGRES_URL,
        posters_dir=str(tmp_path / "posters"),
        frontend_origin="http://localhost:3000",
        encryption_key=Fernet.generate_key().decode(),
        csrf_secret="test-csrf-secret-key-at-least-32-characters-long",
        cookie_secure=False,
        portal_sz1_base_url=f"{fp_base}/studzone",
        portal_sz2_base_url=f"{fp_base}/studzone2/",
        portal_schedule_url=f"{fp_base}/api/calendar/",
        portal_verify_tls=False,
        portal_request_delay_ms=0,
        portal_max_retries=2,
        portal_retry_base_delay_seconds=0.02,
        sync_heartbeat_interval_seconds=2.0,
        sync_stale_timeout_seconds=30.0,
        manual_sync_cooldown_seconds=0,
        failed_retry_cooldown_seconds=0,
    )
    db_inst = make_clean_pg_db()
    app = create_app(settings_override=settings, db_override=db_inst)
    return app, db_inst, settings


def test_login_detectors_and_path_only_logging(capsys):
    """
    Verifies:
    - Error pages and unpublished pages are NEVER misclassified as 'session expired'.
    - Real redirect paths (/studzone/Login/StudLogin, /studzone2/AttWfLoginPage.aspx) ARE detected.
    - Portal exchange logs include ONLY page path, status, and redirect_path (zero PII/query/cookies).
    """
    from app.logging_config import configure_logging
    from app.portal.client import (
        _is_sz1_login_html,
        _is_sz2_login_html,
        _is_sz2_unauthenticated_ora_error,
        _log_portal_exchange,
    )

    configure_logging(Settings(log_level="INFO"))

    # Error pages and unpublished pages must NOT trigger session_expired
    err_html = "<html><title>Runtime Error</title><body><h1>Server Error in '/studzone2' Application.</h1><p>Your session timed out due to internal error</p></body></html>"
    assert _is_sz2_login_html(err_html, "https://ecampus.psgtech.ac.in/studzone2/FrmEpsTimetable.aspx") is False
    assert _is_sz1_login_html(err_html, "https://ecampus.psgtech.ac.in/studzone/Attendance/TimeTable") is False

    unpub_sz2 = "<html><body><span>Portal status: On Process..... Attendance is not yet published.</span></body></html>"
    assert _is_sz2_login_html(unpub_sz2, "https://ecampus.psgtech.ac.in/studzone2/AttWfPercView.aspx") is False

    unpub_sz1 = "<html><body><div class='student-info'>Yet to be Published</div></body></html>"
    assert _is_sz1_login_html(unpub_sz1, "https://ecampus.psgtech.ac.in/studzone/Attendance/StudentPercentage") is False

    # Actual login redirects ARE detected
    assert _is_sz1_login_html(
        "<html><body>Login</body></html>",
        "https://ecampus.psgtech.ac.in/studzone/Login/StudLogin?ReturnUrl=%2Fstudzone%2FHome%2FProfile",
    ) is True
    assert _is_sz2_login_html(
        "<html><body>Login</body></html>",
        "https://ecampus.psgtech.ac.in/studzone2/AttWfLoginPage.aspx",
    ) is True

    # Real Studzone2 unauthenticated ORA-01403 500 on AttWfStudCourseSelection.aspx IS detected
    ora_500 = '<html><title>ORA-01403: no data found at "SRSC.ATTCPRSSTUDDETAILS1"</title></html>'
    assert _is_sz2_unauthenticated_ora_error(500, ora_500) is True
    assert _is_sz2_unauthenticated_ora_error(200, ora_500) is False
    assert _is_sz2_unauthenticated_ora_error(500, "<html><body>Generic 500</body></html>") is False

    # Log format records page (path only), status, and redirect_path (zero host/query/PII)
    req_orig = httpx.Request("GET", "https://ecampus.psgtech.ac.in/studzone2/AttWfStudProfile.aspx?roll=25Z999")
    hop = httpx.Response(
        302,
        headers={"Location": "/studzone2/AttWfLoginPage.aspx?ReturnUrl=%2Fstudzone2%2F25Z999"},
        request=req_orig,
    )
    final_req = httpx.Request("GET", "https://ecampus.psgtech.ac.in/studzone2/AttWfLoginPage.aspx")
    resp = httpx.Response(200, text="login", request=final_req, history=[hop])
    _log_portal_exchange(
        "studzone2",
        "attempt_0",
        method="GET",
        target_url=str(req_orig.url),
        elapsed_ms=42.0,
        resp=resp,
    )
    out = capsys.readouterr().out
    assert "page=/studzone2/AttWfStudProfile.aspx" in out
    assert "status=200" in out
    assert "redirect_path=302:/studzone2/AttWfLoginPage.aspx" in out
    assert "25Z999" not in out
    assert "ReturnUrl" not in out


def test_fake_portal_mid_sync_expiry_per_portal_recovery_concurrency_and_repeated_syncs(tmp_path: Path):
    """
    End-to-end integration test against the real HTTP Fake Portal covering:
    1. Expiry halfway through Studzone2 (302 AttWfLoginPage.aspx + ORA-01403 500):
       recovers ONLY Studzone2 once using in-memory password (no stored consent),
       resumes ONLY failed pages, succeeds with reauthRequired=False, and discards
       the in-memory password when the sync ends.
    2. Expiry halfway through Studzone1 (302 /studzone/Login/StudLogin):
       recovers ONLY Studzone1 once, leaves Studzone2 untouched, succeeds cleanly,
       and discards in-memory password on sync end.
    3. Wrong password during recovery: NEVER retried (strictly 1 recovery attempt),
       discards in-memory password, sets reauthRequired=True ("Sign In Again").
    4. Concurrent users (6 students syncing simultaneously with mid-sync expiries):
       zero cross-student leaks, strict per-(student, portal) concurrency <= 1, all succeed.
    5. Repeated syncs (same student syncing repeatedly with & without stored consent).
    """
    from loadtest.fake_portal import expected_present_for_roll, valid_password_for_roll

    fp_base, fp_server, fp_thread = _start_fake_portal_server()
    try:
        app, db, _ = _make_fake_portal_backend(tmp_path, fp_base)

        async def _run():
            transport = httpx.ASGITransport(app=app)

            async def _csrf_post(cli: httpx.AsyncClient, path: str, payload: dict):
                csrf = cli.cookies.get("campusos_csrf")
                if not csrf:
                    await cli.get("/api/auth/csrf")
                    csrf = cli.cookies.get("campusos_csrf")
                return await cli.post(path, json=payload, headers={"X-CSRF-Token": csrf or ""})

            async def _parse_sync_complete(text: str) -> dict:
                last_complete = {}
                cur_event = None
                for line in text.splitlines():
                    if line.startswith("event:"):
                        cur_event = line.split(":", 1)[1].strip()
                    elif line.startswith("data:") and cur_event == "sync_complete":
                        last_complete = json.loads(line.split(":", 1)[1])
                return last_complete

            # ---------------------------------------------------------------
            # Scenario 1: Expiry halfway through Studzone2 (no stored consent)
            # ---------------------------------------------------------------
            httpx.post(f"{fp_base}/metrics/reset").raise_for_status()
            roll_sz2 = "25Z701"
            httpx.post(
                f"{fp_base}/control/expire-on-path",
                json={"path": "/studzone2/FrmEpsTimetable.aspx", "roll": roll_sz2, "remaining": 1},
            ).raise_for_status()
            # Also test ORA-01403 500 on AttWfStudCourseSelection.aspx for another student below

            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as cli:
                r_login = await _csrf_post(
                    cli,
                    "/api/auth/login",
                    {
                        "rollNumber": roll_sz2,
                        "password": valid_password_for_roll(roll_sz2),
                        "rememberMe": False,
                        "storeCredentialForResync": False,
                        "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
                    },
                )
                assert r_login.status_code == 200
                # In-memory password is held for this sync right after login
                raw_tok = cli.cookies.get("ecampus_session") or ""
                from app.security import hash_session_token
                tok_hash = hash_session_token(raw_tok)
                assert app.state.ephemeral_sync_passwords.has(tok_hash, roll_sz2) is True

                r_sync = await cli.get("/api/sync/stream")
                assert r_sync.status_code == 200
                comp = await _parse_sync_complete(r_sync.text)
                assert comp["syncOutcome"] == "success"
                assert comp["failedSteps"] == []
                assert comp["reauthRequired"] is False
                # Every refreshed step has refreshedInRun=True
                assert all(
                    ds["refreshedInRun"] is True
                    for ds in comp["datasets"]
                    if ds["state"] == "done"
                )
                # In-memory password MUST be discarded as soon as the sync ends!
                assert app.state.ephemeral_sync_passwords.has(tok_hash, roll_sz2) is False

                m = httpx.get(f"{fp_base}/metrics").json()
                # ONLY Studzone2 re-logged in once (1 initial + 1 recovery = 2); Studzone1 stayed at 1!
                assert m["sz1LoginPostsByRoll"][roll_sz2] == 1
                assert m["sz2LoginPostsByRoll"][roll_sz2] == 2
                # Already-succeeded sz2 pages (profile, grades) were NOT re-fetched!
                assert m["pathHitsByRoll"][roll_sz2]["/studzone2/AttWfStudProfile.aspx"] == 1
                assert m["pathHitsByRoll"][roll_sz2]["/studzone2/AttWfStudCourseSelection.aspx"] == 1
                # Failed page (exam timetable) was retried once after recovery (1 expired + 1 succeeded = 2)
                assert m["pathHitsByRoll"][roll_sz2]["/studzone2/FrmEpsTimetable.aspx"] == 2
                # Strict sequential per-(student, portal) execution!
                assert m["peakPerStudentPortalConcurrency"] == 1

                # Subsequent sync WITHOUT consent after in-memory password was discarded:
                # expiring sz2 now MUST NOT auto-relogin and MUST prompt "Sign In Again"!
                httpx.post(f"{fp_base}/control/expire-sessions", params={"portal": "sz2"}).raise_for_status()
                r_sync2 = await cli.get("/api/sync/stream")
                assert r_sync2.status_code == 200
                comp2 = await _parse_sync_complete(r_sync2.text)
                assert comp2["syncOutcome"] == "partly_synced"
                assert comp2["reauthRequired"] is True
                assert "grades" in comp2["failedSteps"]
                assert "exam_timetable" in comp2["failedSteps"]
                # Unrefreshed steps MUST have refreshedInRun=False
                by_key2 = {ds["key"]: ds for ds in comp2["datasets"]}
                assert by_key2["grades"]["refreshedInRun"] is False
                assert by_key2["exam_timetable"]["refreshedInRun"] is False
                assert by_key2["timetable"]["refreshedInRun"] is True
                m2 = httpx.get(f"{fp_base}/metrics").json()
                assert m2["sz2LoginPostsByRoll"][roll_sz2] == 2  # Still 2 -> 0 silent re-logins!

            # ---------------------------------------------------------------
            # Scenario 2: Expiry halfway through Studzone1 + ORA-01403 on sz2_grades
            # ---------------------------------------------------------------
            httpx.post(f"{fp_base}/metrics/reset").raise_for_status()
            roll_sz1 = "25Z702"
            httpx.post(
                f"{fp_base}/control/expire-on-path",
                json={"path": "/studzone/Attendance/TimeTable", "roll": roll_sz1, "remaining": 1},
            ).raise_for_status()
            httpx.post(
                f"{fp_base}/control/expire-on-path",
                json={
                    "path": "/studzone2/AttWfStudCourseSelection.aspx",
                    "roll": roll_sz1,
                    "remaining": 1,
                    "ora_500": True,
                },
            ).raise_for_status()

            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as cli:
                r_login = await _csrf_post(
                    cli,
                    "/api/auth/login",
                    {
                        "rollNumber": roll_sz1,
                        "password": valid_password_for_roll(roll_sz1),
                        "rememberMe": False,
                        "storeCredentialForResync": False,
                        "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
                    },
                )
                assert r_login.status_code == 200
                r_sync = await cli.get("/api/sync/stream")
                comp = await _parse_sync_complete(r_sync.text)
                assert comp["syncOutcome"] == "success"
                assert comp["failedSteps"] == []
                assert comp["reauthRequired"] is False

                # Courses kept real credits (not wiped to 0 by ORA-01403!)
                courses_snap = db.get_dataset(roll_sz1, "courses")
                assert courses_snap is not None
                assert courses_snap["status"] == "ready"
                assert courses_snap["data"]["totalCredits"] > 0

                m = httpx.get(f"{fp_base}/metrics").json()
                # Each portal recovered independently ONCE (1 initial + 1 recovery = 2 each)
                assert m["sz1LoginPostsByRoll"][roll_sz1] == 2
                assert m["sz2LoginPostsByRoll"][roll_sz1] == 2
                assert m["peakPerStudentPortalConcurrency"] == 1

            # ---------------------------------------------------------------
            # Scenario 3: Wrong password during recovery -> NEVER retried!
            # ---------------------------------------------------------------
            httpx.post(f"{fp_base}/metrics/reset").raise_for_status()
            roll_bad = "25Z703"
            httpx.post(
                f"{fp_base}/control/expire-on-path",
                json={"path": "/studzone2/FrmEpsTimetable.aspx", "roll": roll_bad, "remaining": 1},
            ).raise_for_status()

            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as cli:
                r_login = await _csrf_post(
                    cli,
                    "/api/auth/login",
                    {
                        "rollNumber": roll_bad,
                        "password": valid_password_for_roll(roll_bad),
                        "rememberMe": False,
                        "storeCredentialForResync": False,
                        "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
                    },
                )
                assert r_login.status_code == 200
                # Change portal password right after login so recovery attempt fails with wrong password
                httpx.post(
                    f"{fp_base}/control/password-override",
                    json={"roll": roll_bad, "password": "brand-new-changed-pw"},
                ).raise_for_status()

                r_sync = await cli.get("/api/sync/stream")
                comp = await _parse_sync_complete(r_sync.text)
                assert comp["syncOutcome"] == "partly_synced"
                assert comp["reauthRequired"] is True
                assert "exam_timetable" in comp["failedSteps"]
                m = httpx.get(f"{fp_base}/metrics").json()
                # Strictly 1 initial login + 1 failed recovery attempt (NEVER retried wrong password!)
                assert m["sz2LoginPostsByRoll"][roll_bad] == 2
                # In-memory password was immediately discarded
                tok_hash_bad = hash_session_token(cli.cookies.get("ecampus_session") or "")
                assert app.state.ephemeral_sync_passwords.has(tok_hash_bad, roll_bad) is False

            # ---------------------------------------------------------------
            # Scenario 4: Concurrent users (6 simultaneous students with mid-sync expiries)
            # ---------------------------------------------------------------
            httpx.post(f"{fp_base}/metrics/reset").raise_for_status()
            conc_rolls = [f"25Z71{i}" for i in range(6)]
            for idx, r in enumerate(conc_rolls):
                if idx % 2 == 0:
                    httpx.post(
                        f"{fp_base}/control/expire-on-path",
                        json={"path": "/studzone2/FrmEpsTimetable.aspx", "roll": r, "remaining": 1},
                    ).raise_for_status()
                else:
                    httpx.post(
                        f"{fp_base}/control/expire-on-path",
                        json={"path": "/studzone/Attendance/TimeTable", "roll": r, "remaining": 1},
                    ).raise_for_status()

            async def _sync_one_student(roll: str):
                async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as cli:
                    rl = await _csrf_post(
                        cli,
                        "/api/auth/login",
                        {
                            "rollNumber": roll,
                            "password": valid_password_for_roll(roll),
                            "rememberMe": True,
                            "storeCredentialForResync": True,
                            "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
                        },
                    )
                    assert rl.status_code == 200
                    rs = await cli.get("/api/sync/stream")
                    assert rs.status_code == 200
                    comp_c = await _parse_sync_complete(rs.text)
                    assert comp_c["syncOutcome"] == "success", f"{roll} failed: {comp_c}"
                    assert comp_c["reauthRequired"] is False
                    return roll

            results = await asyncio.gather(*(_sync_one_student(r) for r in conc_rolls))
            assert len(results) == 6
            m_conc = httpx.get(f"{fp_base}/metrics").json()
            # Zero overlapping requests within any single (student, portal) session!
            assert m_conc["peakPerStudentPortalConcurrency"] == 1
            # Zero cross-student leakage in saved snapshots!
            for r in conc_rolls:
                prof = db.get_dataset(r, "profile")
                att = db.get_dataset(r, "attendance")
                assert prof is not None and prof["data"]["rollNumber"] == r
                assert att is not None and att["data"]["rollNumber"] == r
                assert att["data"]["courses"][0]["present"] == expected_present_for_roll(r)

            # ---------------------------------------------------------------
            # Scenario 5: Repeated syncs (5 consecutive runs with mid-sync expiry)
            # ---------------------------------------------------------------
            httpx.post(f"{fp_base}/metrics/reset").raise_for_status()
            roll_rep = "25Z720"
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as cli:
                rl = await _csrf_post(
                    cli,
                    "/api/auth/login",
                    {
                        "rollNumber": roll_rep,
                        "password": valid_password_for_roll(roll_rep),
                        "rememberMe": True,
                        "storeCredentialForResync": True,
                        "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
                    },
                )
                assert rl.status_code == 200
                for run_idx in range(5):
                    if run_idx == 2:
                        httpx.post(
                            f"{fp_base}/control/expire-sessions", params={"portal": "sz2"}
                        ).raise_for_status()
                    elif run_idx == 4:
                        httpx.post(
                            f"{fp_base}/control/expire-sessions", params={"portal": "sz1"}
                        ).raise_for_status()
                    rs = await cli.get("/api/sync/stream")
                    assert rs.status_code == 200
                    comp_r = await _parse_sync_complete(rs.text)
                    assert comp_r["syncOutcome"] == "success", f"repeat run {run_idx} failed: {comp_r}"
                    assert comp_r["reauthRequired"] is False

        asyncio.run(_run())
    finally:
        fp_server.should_exit = True
        fp_thread.join(timeout=5.0)
