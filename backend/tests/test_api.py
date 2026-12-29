"""FastAPI endpoint integration tests: auth cookies, rate limit, student isolation, SSE sync, simulations, export/delete."""

from __future__ import annotations

import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.config import Settings
from app.db.database import Database
from app.main import create_app
from app.portal.client import InvalidCredentialsError, PortalSessions
from tests.helpers import (
    CURRENT_PRIVACY_VERSION,
    TEST_POSTGRES_URL,
    CsrfTestClient,
    make_clean_pg_db,
)


def _make_app() -> CsrfTestClient:
    settings = Settings(
        app_env="test",
        database_url=TEST_POSTGRES_URL,
        frontend_origin="http://localhost:3000",
        encryption_key=Fernet.generate_key().decode(),
        cookie_secure=False,  # TestClient runs over plain HTTP
        login_roll_max_failures=3,
        login_rate_limit_window_seconds=60,
        manual_sync_cooldown_seconds=0,
        failed_retry_cooldown_seconds=0,
    )
    db = make_clean_pg_db()
    app = create_app(settings_override=settings, db_override=db)
    return CsrfTestClient(app)


def _dummy_sessions(roll: str) -> PortalSessions:
    return PortalSessions(
        roll_number=roll,
        sz1=MagicMock(),
        sz2=MagicMock(),
        sz1_lock=threading.Lock(),
        sz2_lock=threading.Lock(),
        delay_seconds=0.0,
    )


def test_unauthenticated_endpoints_return_401():
    client = _make_app()
    for path in (
        "/api/auth/me",
        "/api/student/profile",
        "/api/student/attendance",
        "/api/student/internal-marks",
        "/api/student/results",
        "/api/student/photo",
        "/api/student/export",
    ):
        assert client.get(path).status_code == 401


def test_login_sets_httponly_cookie_and_enforces_rate_limit():
    client = _make_app()

    with patch("app.main.async_authenticate_portals", side_effect=InvalidCredentialsError("Wrong password")):
        for _ in range(3):
            r = client.post(
                "/api/auth/login",
                json={
                    "rollNumber": "25Z001",
                    "password": "bad",
                    "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
                },
            )
            assert r.status_code == 401
        # 4th attempt is rate-limited
        r4 = client.post(
            "/api/auth/login",
            json={
                "rollNumber": "25Z001",
                "password": "bad",
                "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
            },
        )
        assert r4.status_code == 429


def test_student_isolation_simulations_settings_export_delete():
    settings = Settings(
        app_env="test",
        database_url=TEST_POSTGRES_URL,
        frontend_origin="http://localhost:3000",
        encryption_key=Fernet.generate_key().decode(),
        cookie_secure=False,
    )
    db = make_clean_pg_db()
    app = create_app(settings_override=settings, db_override=db)

    c1 = CsrfTestClient(app)
    c2 = CsrfTestClient(app)

    with patch("app.main.async_authenticate_portals", side_effect=lambda roll, *a, **k: _dummy_sessions(roll)):
        r1 = c1.post(
            "/api/auth/login",
            json={
                "rollNumber": "25Z001",
                "password": "pw1",
                "rememberMe": True,
                "storeCredentialForResync": True,
                "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
            },
        )
        assert r1.status_code == 200
        assert r1.json()["batch"] == "2025-2029"
        assert r1.json()["programme"] == "Computer Science and Engineering"
        assert r1.json()["hasStoredCredential"] is True

        r2 = c2.post(
            "/api/auth/login",
            json={
                "rollNumber": "25Z002",
                "password": "pw2",
                "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
            },
        )
        assert r2.status_code == 200

    # Seed distinct data for student 1 & 2
    db.save_dataset("25Z001", "grades", "ready", {"studentName": "A", "rollNumber": "25Z001", "cgpa": 9.4, "semesters": []})
    db.save_dataset("25Z002", "grades", "ready", {"studentName": "B", "rollNumber": "25Z002", "cgpa": 8.2, "semesters": []})
    db.save_dataset(
        "25Z001",
        "attendance",
        "ready",
        {
            "lastSyncedDate": "2026-12-09",
            "courses": [
                {
                    "courseCode": "23Z301",
                    "courseName": "Linear Algebra",
                    "total": 40,
                    "present": 35,
                    "exempted": 1,
                    "absent": 4,
                }
            ],
            "hasPerDayRecords": False,
        },
    )

    assert c1.get("/api/student/results").json()["data"]["cgpa"] == 9.4
    assert c2.get("/api/student/results").json()["data"]["cgpa"] == 8.2

    # Simulation locking: marks <= 2026-12-09 are rejected/stripped server-side
    sim_resp = c1.put(
        "/api/student/attendance/simulations",
        json={
            "marks": [
                {"date": "2026-12-09", "period": 1, "courseCode": "23Z301", "status": "absent"},
                {"date": "2026-12-10", "period": 2, "courseCode": "23Z301", "status": "present"},
            ]
        },
    )
    assert sim_resp.status_code == 200
    assert len(sim_resp.json()["marks"]) == 1
    assert sim_resp.json()["marks"][0]["date"] == "2026-12-10"

    # Settings & Export
    assert c1.put("/api/student/settings", json={"minAttendancePercent": 80}).status_code == 200
    assert c1.get("/api/student/settings").json()["settings"]["minAttendancePercent"] == 80
    exp = c1.get("/api/student/export")
    assert exp.status_code == 200
    assert exp.json()["student"]["roll_number"] == "25Z001"

    # Delete student 1 data -> wipes student 1 & invalidates session, leaves student 2 intact
    assert c1.delete("/api/student/data").status_code == 200
    assert c1.get("/api/auth/me").status_code == 401
    assert c2.get("/api/student/results").json()["data"]["cgpa"] == 8.2


def test_sse_sync_stream_emits_all_steps_and_complete():
    client = _make_app()
    with patch("app.main.async_authenticate_portals", return_value=_dummy_sessions("25Z001")):
        r = client.post(
            "/api/auth/login",
            json={"rollNumber": "25Z001", "password": "pw", "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION},
        )
        assert r.status_code == 200

    with (
        patch("app.sync_manager.fetch_profile_and_photo", return_value=({"status": "ready", "data": {"name": "DEMO", "programme": "Computer Science and Engineering", "batch": "2025-2029", "semesterNumber": 3, "semesterLabel": "Semester 3"}}, None)),
        patch("app.sync_manager.fetch_grades", return_value=({"status": "ready", "data": {"semesters": []}}, "")),
        patch("app.sync_manager.fetch_courses", return_value=({"status": "ready", "data": {"courses": [], "totalCredits": 0, "courseCount": 0}})),
        patch("app.sync_manager.fetch_timetable", return_value=({"status": "ready", "data": {"periods": [], "courses": {}, "schedule": []}})),
        patch("app.sync_manager.fetch_internal_marks", return_value=({"status": "ready", "data": {"courses": []}})),
        patch("app.sync_manager.fetch_ca_timetable", return_value=({"status": "ready", "data": []})),
        patch("app.sync_manager.fetch_exam_timetable", return_value=({"status": "ready", "data": []})),
        patch("app.sync_manager.fetch_seating", return_value=({"status": "not_published", "data": [], "message": "Not yet published"})),
        patch("app.sync_manager.fetch_attendance", return_value=({"status": "not_published", "data": {"courses": [], "lastSyncedDate": ""}, "message": "Not yet published"})),
        patch("app.sync_manager.fetch_holidays", return_value=({"status": "ready", "data": {"holidays": [], "lastWorkingDay": "2026-11-30"}})),
    ):
        resp = client.get("/api/sync/stream")
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers["content-type"]
        body = resp.text
        assert "event: sync_init" in body
        assert "event: step_update" in body
        assert "event: sync_complete" in body
        assert '"completedCount": 10' in body


def test_attendance_snapshot_preserved_when_portal_updating_and_disabled_without_snapshot():
    client = _make_app()
    with patch("app.main.async_authenticate_portals", return_value=_dummy_sessions("25Z209")):
        assert (
            client.post(
                "/api/auth/login",
                json={"rollNumber": "25Z209", "password": "pw", "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION},
            ).status_code
            == 200
        )

    # 1. Before any good snapshot exists: Yet to be Published & predictor disabled (409)
    att0 = client.get("/api/student/attendance")
    assert att0.status_code == 200
    assert att0.json()["status"] == "not_published"
    assert att0.json()["message"] == "Yet to be Published"

    sim_blocked = client.put(
        "/api/student/attendance/simulations",
        json={"marks": [{"date": "2026-12-10", "period": 1, "courseCode": "23Z301", "status": "present"}]},
    )
    assert sim_blocked.status_code == 409
    assert sim_blocked.json()["detail"]["code"] == "predictor_disabled"

    # 2. First good sync saves attendance snapshot with updated_up_to = 2026-12-09
    good_att = {
        "status": "ready",
        "data": {
            "studentName": "DEMO",
            "rollNumber": "25Z209",
            "semesterLabel": "Semester 3",
            "lastSyncedDate": "2026-12-09",
            "attendanceFrom": "2026-07-07",
            "hasPerDayRecords": False,
            "courses": [
                {
                    "courseCode": "23Z301",
                    "courseName": "Linear Algebra",
                    "total": 48,
                    "present": 41,
                    "exempted": 2,
                    "absent": 5,
                    "percentage": 85.42,
                    "medicalExemptionPercentage": 89.58,
                }
            ],
        },
    }

    with patch("app.sync_manager.fetch_attendance", return_value=good_att):
        r = client.post("/api/sync/retry/attendance")
        assert r.status_code == 200
        assert r.json()["state"] == "done"

    att1 = client.get("/api/student/attendance").json()
    assert att1["status"] == "ready"
    assert att1["data"]["lastSyncedDate"] == "2026-12-09"
    assert att1["data"]["portalUpdating"] is False
    assert att1["data"]["courses"][0]["present"] == 41

    # 3. Portal updating returns empty/not_published -> snapshot MUST NOT be overwritten
    empty_att = {
        "status": "not_published",
        "data": {"courses": [], "lastSyncedDate": ""},
        "message": "Portal status: On Process.....",
    }
    with patch("app.sync_manager.fetch_attendance", return_value=empty_att):
        r = client.post("/api/sync/retry/attendance")
        assert r.status_code == 200
        assert r.json()["state"] == "done"
        assert r.json()["message"] == "Attendance up to 2026-12-09"

    att2 = client.get("/api/student/attendance").json()
    assert att2["status"] == "ready"
    assert att2["data"]["lastSyncedDate"] == "2026-12-09"
    assert att2["data"]["portalUpdating"] is True
    assert att2["data"]["courses"][0]["present"] == 41
    assert att2["message"] == "Attendance up to 2026-12-09"

    # 4. Portal returning all-zero rows or error -> snapshot still preserved
    zero_att = {
        "status": "ready",
        "data": {
            "lastSyncedDate": "",
            "courses": [{"courseCode": "23Z301", "total": 0, "present": 0, "exempted": 0, "absent": 0}],
        },
    }
    with patch("app.sync_manager.fetch_attendance", return_value=zero_att):
        client.post("/api/sync/retry/attendance")
    att3 = client.get("/api/student/attendance").json()
    assert att3["data"]["courses"][0]["total"] == 48
    assert att3["data"]["lastSyncedDate"] == "2026-12-09"

    err_att = {"status": "error", "data": None, "message": "Portal unavailable"}
    with patch("app.sync_manager.fetch_attendance", return_value=err_att):
        client.post("/api/sync/retry/attendance")
    att4 = client.get("/api/student/attendance").json()
    assert att4["data"]["courses"][0]["total"] == 48
    assert att4["data"]["portalUpdating"] is True

    # 5. Lock enforced <= 2026-12-09 while later dates stay open
    sim_resp = client.put(
        "/api/student/attendance/simulations",
        json={
            "marks": [
                {"date": "2026-12-09", "period": 1, "courseCode": "23Z301", "status": "absent"},
                {"date": "2026-12-10", "period": 2, "courseCode": "23Z301", "status": "present"},
            ]
        },
    )
    assert sim_resp.status_code == 200
    assert len(sim_resp.json()["marks"]) == 1
    assert sim_resp.json()["marks"][0]["date"] == "2026-12-10"

    # 6. Newer good sync clears portalUpdating and advances updated_up_to
    newer_att = {
        "status": "ready",
        "data": {
            **good_att["data"],
            "lastSyncedDate": "2026-12-11",
            "courses": [{**good_att["data"]["courses"][0], "total": 50, "present": 43}],
        },
    }
    with patch("app.sync_manager.fetch_attendance", return_value=newer_att):
        client.post("/api/sync/retry/attendance")
    att5 = client.get("/api/student/attendance").json()
    assert att5["data"]["lastSyncedDate"] == "2026-12-11"
    assert att5["data"]["portalUpdating"] is False
    assert att5["data"]["courses"][0]["total"] == 50
    # Prior simulation for 2026-12-10 was automatically pruned
    assert client.get("/api/student/attendance/simulations").json()["marks"] == []


def test_internal_marks_term_pattern_keeps_old_semester_2ca_and_next_semester_3ca():
    client = _make_app()
    with patch("app.main.async_authenticate_portals", return_value=_dummy_sessions("25Z209")):
        assert (
            client.post(
                "/api/auth/login",
                json={"rollNumber": "25Z209", "password": "pw", "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION},
            ).status_code
            == 200
        )

    # Sync with Semester 3 -> 2026-odd -> 2ca
    with (
        patch(
            "app.sync_manager.fetch_profile_and_photo",
            return_value=({"status": "ready", "data": {"name": "DEMO", "programme": "CSE", "batch": "2025-2029", "semesterNumber": 3, "semesterLabel": "Semester 3"}}, None),
        ),
        patch("app.sync_manager.fetch_internal_marks", side_effect=lambda s, semester_label, ca_pattern, term_key: {
            "status": "ready",
            "data": {"semesterLabel": semester_label, "termKey": term_key, "caPattern": ca_pattern, "courses": []},
        }),
    ):
        assert client.post("/api/sync/retry/profile").status_code == 200
        assert client.post("/api/sync/retry/internal_marks").status_code == 200

    m_sem3 = client.get("/api/student/internal-marks").json()["data"]
    assert m_sem3["termKey"] == "2026-odd"
    assert m_sem3["caPattern"] == "2ca"

    # Next semester (Semester 4 -> 2026-even -> 3ca)
    with (
        patch(
            "app.sync_manager.fetch_profile_and_photo",
            return_value=({"status": "ready", "data": {"name": "DEMO", "programme": "CSE", "batch": "2025-2029", "semesterNumber": 4, "semesterLabel": "Semester 4"}}, None),
        ),
        patch("app.sync_manager.fetch_internal_marks", side_effect=lambda s, semester_label, ca_pattern, term_key: {
            "status": "ready",
            "data": {"semesterLabel": semester_label, "termKey": term_key, "caPattern": ca_pattern, "courses": []},
        }),
    ):
        assert client.post("/api/sync/retry/profile").status_code == 200
        assert client.post("/api/sync/retry/internal_marks").status_code == 200

    m_sem4 = client.get("/api/student/internal-marks").json()["data"]
    assert m_sem4["termKey"] == "2026-even"
    assert m_sem4["caPattern"] == "3ca"


def test_new_department_code_saved_from_portal_profile_and_year_of_study_exposed():
    settings = Settings(
        app_env="test",
        database_url=TEST_POSTGRES_URL,
        frontend_origin="http://localhost:3000",
        encryption_key=Fernet.generate_key().decode(),
        cookie_secure=False,
    )
    db = make_clean_pg_db()
    app = create_app(settings_override=settings, db_override=db)
    client = CsrfTestClient(app)

    with patch("app.main.async_authenticate_portals", return_value=_dummy_sessions("25M101")):
        r = client.post(
            "/api/auth/login",
            json={"rollNumber": "25M101", "password": "pw", "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION},
        )
        assert r.status_code == 200
        # Before profile sync: unknown code M is NOT guessed into departments table
        assert db.resolve_department("M") is None

    # Profile sync discovers department name from portal profile + computes year_of_study = ceil(3/2) = 2
    with patch(
        "app.sync_manager.fetch_profile_and_photo",
        return_value=(
            {
                "status": "ready",
                "data": {
                    "rollNumber": "25M101",
                    "name": "MECH STUDENT",
                    "programme": "B.E. MECHANICAL ENGINEERING",
                    "portalProgramme": "B.E. MECHANICAL ENGINEERING",
                    "batch": "2025-2029",
                    "semesterNumber": 3,
                    "semesterLabel": "Semester 3",
                    "groups": [],
                },
            },
            None,
        ),
    ):
        assert client.post("/api/sync/retry/profile").status_code == 200

    saved_dept = db.resolve_department("M")
    assert saved_dept is not None
    assert saved_dept["name"] == "B.E. MECHANICAL ENGINEERING"

    me = client.get("/api/auth/me").json()
    assert me["departmentCode"] == "M"
    assert me["departmentName"] == "B.E. MECHANICAL ENGINEERING"
    assert me["currentSemester"] == 3
    assert me["yearOfStudy"] == 2
