"""Tests for Demo Mode (DEMO_MODE=NO default vs DEMO_MODE=YES), isolation, and admin blocking,
plus per-subject attendance locking & pruning and mismatch rejection on sync."""

from __future__ import annotations

import threading
from datetime import date, timedelta
from unittest.mock import MagicMock, patch

import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from app.cli import create_super_admin_cli
from app.config import Settings
from app.main import create_app
from app.portal.client import PortalSessions
from tests.helpers import (
    CURRENT_PRIVACY_VERSION,
    TEST_POSTGRES_URL,
    CsrfTestClient,
    make_clean_pg_db,
)


def _build_app(*, demo_mode: str | None = None):
    kwargs = dict(
        app_env="test",
        database_url=TEST_POSTGRES_URL,
        frontend_origin="http://localhost:3000",
        encryption_key=Fernet.generate_key().decode(),
        cookie_secure=False,
    )
    if demo_mode is not None:
        kwargs["demo_mode"] = demo_mode
    settings = Settings(**kwargs)
    db = make_clean_pg_db()
    app = create_app(settings_override=settings, db_override=db)
    return app, db, settings


def test_demo_mode_default_is_no_and_invalid_values_rejected():
    default_settings = Settings(
        _env_file=None,
        app_env="test",
        database_url=TEST_POSTGRES_URL,
        cookie_secure=False,
    )
    assert default_settings.demo_mode == "NO"
    assert default_settings.is_demo_mode is False

    yes_settings = Settings(
        _env_file=None,
        app_env="test",
        database_url=TEST_POSTGRES_URL,
        cookie_secure=False,
        demo_mode="yes",
    )
    assert yes_settings.demo_mode == "YES"
    assert yes_settings.is_demo_mode is True

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            app_env="test",
            database_url=TEST_POSTGRES_URL,
            cookie_secure=False,
            demo_mode="MAYBE",
        )


def test_demo_mode_no_hides_button_and_returns_404_on_demo_endpoints():
    app, _db, settings = _build_app(demo_mode="NO")
    assert settings.is_demo_mode is False
    client = CsrfTestClient(app)

    pub = client.get("/api/public/config")
    assert pub.status_code == 200
    assert pub.json()["demoMode"] is False

    assert client.get("/api/demo/status").status_code == 404
    assert client.post("/api/demo/login").status_code == 404
    assert client.get("/api/auth/me").status_code == 401


def test_demo_mode_yes_uses_invented_data_never_touches_portal_or_db_and_blocks_admin():
    app, db, settings = _build_app(demo_mode="YES")
    assert settings.is_demo_mode is True

    # Seed a real admin & real student in PostgreSQL to verify Demo NEVER touches them
    assert (
        create_super_admin_cli(
            db, username="realsuper", display_name="Real Super", password="StrongPassword!2026"
        )
        == 0
    )
    db.upsert_student("25Z999", full_name="REAL STUDENT", programme="CSE")
    db.save_dataset(
        "25Z999",
        "attendance",
        "ready",
        {
            "lastSyncedDate": "2026-12-09",
            "courses": [
                {
                    "courseCode": "23Z301",
                    "courseName": "Real Course",
                    "total": 40,
                    "present": 38,
                    "exempted": 0,
                    "absent": 2,
                    "percentage": 95,
                    "exemptionPercentage": 95,
                    "medicalExemptionPercentage": 95,
                    "attendanceFrom": "2026-07-07",
                    "attendanceTo": "2026-12-09",
                }
            ],
        },
    )

    client = CsrfTestClient(app)

    # Public config advertises demoMode=True
    pub = client.get("/api/public/config")
    assert pub.status_code == 200
    assert pub.json()["demoMode"] is True
    assert client.get("/api/demo/status").status_code == 200

    # Patch portal client to explode if demo ever attempts a portal call
    with (
        patch("app.main.async_authenticate_portals", side_effect=AssertionError("portal called")),
        patch("app.portal.client.fetch_attendance", side_effect=AssertionError("portal called")),
        patch("app.portal.client.async_fetch_attendance", side_effect=AssertionError("portal called")),
    ):
        login_resp = client.post("/api/demo/login")
        assert login_resp.status_code == 200
        body = login_resp.json()
        assert body["authenticated"] is True
        assert body["isDemo"] is True
        assert body["rollNumber"] == "DEMO01"
        assert body["hasSyncedData"] is True

        # Verify demo student was NOT written to PostgreSQL
        assert db.get_student("DEMO01") is None

        # /api/auth/me reports isDemo=True
        me = client.get("/api/auth/me")
        assert me.status_code == 200
        assert me.json()["isDemo"] is True

        # All student endpoints work purely from invented demo data
        att_resp = client.get("/api/student/attendance")
        assert att_resp.status_code == 200
        att = att_resp.json()["data"]
        assert len(att["courses"]) == 8  # > 5 subjects
        by_code = {c["courseCode"]: c for c in att["courses"]}
        assert by_code["24CS401"]["percentage"] == 84  # 5 of 6 -> 84
        assert by_code["24CS402"]["percentage"] == 67  # 4 of 6 -> 67
        assert by_code["24CS403"]["exempted"] == 2
        assert by_code["24CS403"]["present"] == 8  # Present excludes Exemp
        assert by_code["24CS404"]["attendanceTo"] < by_code["24CS401"]["attendanceTo"]

        # Bunk calculator supports exemption toggle and flags unrecoverable <75% subject
        bunk_on = client.get("/api/student/attendance/bunk?include_exemptions=true").json()["data"]
        bunk_off = client.get("/api/student/attendance/bunk?include_exemptions=false").json()["data"]
        b_on = {c["courseCode"]: c for c in bunk_on["courses"]}
        b_off = {c["courseCode"]: c for c in bunk_off["courses"]}
        assert b_on["24CS406"]["status"] == "cannot_reach"
        assert "no recovery possible" in (b_on["24CS406"]["message"] or "").lower()
        assert b_on["24CS403"]["bunksPossible"] == b_off["24CS403"]["bunksPossible"] + 2

        # Other student datasets serve invented data without touching real DB records
        for ep in (
            "/api/student/profile",
            "/api/student/courses",
            "/api/student/timetable",
            "/api/student/internal-marks",
            "/api/student/exams",
            "/api/student/seating",
            "/api/student/results",
            "/api/student/holidays",
            "/api/student/events",
            "/api/student/settings",
        ):
            r = client.get(ep)
            assert r.status_code == 200, f"{ep} failed: {r.text}"

        # Portal sync & reauth are blocked in Demo Mode (never calls portal)
        assert client.get("/api/sync/stream").status_code == 403
        assert client.post("/api/sync/retry/attendance").status_code == 403
        assert client.post("/api/auth/reauth", json={"password": "any"}).status_code == 403

        # Per-subject simulation lock works in Demo Mode (in-memory only, zero DB writes):
        # 24CS404 has an earlier `to` date than 24CS401. Find a non-blocked working day strictly
        # between 24CS404's `to` and 24CS401's `to`.
        hol_data = client.get("/api/student/holidays").json()["data"]
        exams_data = client.get("/api/student/exams").json()["data"]
        blocked = {h["date"] for h in hol_data["holidays"] if h.get("isHoliday")} | {
            e["date"] for e in exams_data
        }
        early_to = date.fromisoformat(by_code["24CS404"]["attendanceTo"])
        main_to = date.fromisoformat(by_code["24CS401"]["attendanceTo"])
        mid_day = early_to + timedelta(days=1)
        while mid_day <= main_to and (mid_day.isoweekday() > 5 or mid_day.isoformat() in blocked):
            mid_day += timedelta(days=1)
        assert mid_day <= main_to

        sim_put = client.put(
            "/api/student/attendance/simulations",
            json={
                "marks": [
                    # Locked for 24CS401 (<= main_to)
                    {"date": mid_day.isoformat(), "period": 1, "courseCode": "24CS401", "status": "absent"},
                    # Open for 24CS404 (> early_to)
                    {"date": mid_day.isoformat(), "period": 2, "courseCode": "24CS404", "status": "present"},
                ]
            },
        )
        assert sim_put.status_code == 200
        saved_marks = sim_put.json()["marks"]
        assert len(saved_marks) == 1
        assert saved_marks[0]["courseCode"] == "24CS404"
        assert db.get_simulations("DEMO01") == []  # Never touched DB!

        # Admin endpoints MUST reject demo sessions with 403 (even admin login!)
        assert client.get("/api/admin/auth/me").status_code == 403
        assert client.get("/api/admin/events").status_code == 403
        assert client.get("/api/admin/departments").status_code == 403
        assert (
            client.post(
                "/api/admin/auth/login",
                json={"username": "realsuper", "password": "StrongPassword!2026"},
            ).status_code
            == 403
        )

        # Settings & export & delete stay purely in-memory; real student 25Z999 untouched
        assert client.put("/api/student/settings", json={"includeExemptions": False}).status_code == 200
        assert client.get("/api/student/settings").json()["settings"]["includeExemptions"] is False
        exp = client.get("/api/student/export")
        assert exp.status_code == 200
        assert exp.json()["mode"] == "demo"

        assert client.delete("/api/student/account").status_code == 200
        assert client.get("/api/auth/me").status_code == 401

    # Confirm real student and real DB records were never modified
    assert db.get_student("DEMO01") is None
    real_att = db.get_dataset("25Z999", "attendance")
    assert real_att is not None
    assert real_att["data"]["courses"][0]["present"] == 38


def test_per_subject_locking_pruning_and_mismatch_error_preservation():
    app, db, _settings = _build_app(demo_mode="NO")
    client = CsrfTestClient(app)

    dummy = PortalSessions(
        roll_number="25Z321",
        sz1=MagicMock(),
        sz2=MagicMock(),
        sz1_lock=threading.Lock(),
        sz2_lock=threading.Lock(),
        delay_seconds=0.0,
    )
    with patch("app.main.async_authenticate_portals", return_value=dummy):
        assert (
            client.post(
                "/api/auth/login",
                json={"rollNumber": "25Z321", "password": "pw", "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION},
            ).status_code
            == 200
        )

    # Initial valid sync with two subjects having DIFFERENT `to` dates (Tue Feb 9 vs Fri Feb 12, 2027)
    good_att = {
        "status": "ready",
        "data": {
            "studentName": "STUDENT",
            "rollNumber": "25Z321",
            "semesterLabel": "Semester 4",
            "lastSyncedDate": "2027-02-12",
            "attendanceFrom": "2027-02-01",
            "hasPerDayRecords": False,
            "portalTotalEntries": 2,
            "courses": [
                {
                    "courseCode": "24CS101",
                    "courseName": "Subject A",
                    "total": 6,
                    "present": 5,
                    "exempted": 0,
                    "absent": 1,
                    "percentage": 84,
                    "exemptionPercentage": 84,
                    "medicalExemptionPercentage": 84,
                    "attendanceFrom": "2027-02-01",
                    "attendanceTo": "2027-02-12",
                },
                {
                    "courseCode": "24CS102",
                    "courseName": "Subject B",
                    "total": 6,
                    "present": 4,
                    "exempted": 0,
                    "absent": 2,
                    "percentage": 67,
                    "exemptionPercentage": 67,
                    "medicalExemptionPercentage": 67,
                    "attendanceFrom": "2027-02-01",
                    "attendanceTo": "2027-02-09",
                },
            ],
        },
    }
    with patch("app.sync_manager.fetch_attendance", return_value=good_att):
        r_sync = client.post("/api/sync/retry/attendance")
        assert r_sync.status_code == 200
        assert r_sync.json()["state"] == "done"

    # Per-subject lock check:
    # - 2027-01-29 (before `from`) -> locked for BOTH
    # - 2027-02-09 (`to` of B) -> locked for BOTH
    # - 2027-02-10 (day after B's `to`, still <= A's `to`) -> OPEN for B, LOCKED for A
    # - 2027-02-15 (Monday after A's `to`) -> OPEN for BOTH
    sim_resp = client.put(
        "/api/student/attendance/simulations",
        json={
            "marks": [
                {"date": "2027-01-29", "period": 1, "courseCode": "24CS102", "status": "present"},
                {"date": "2027-02-09", "period": 1, "courseCode": "24CS102", "status": "present"},
                {"date": "2027-02-10", "period": 1, "courseCode": "24CS101", "status": "absent"},
                {"date": "2027-02-10", "period": 2, "courseCode": "24CS102", "status": "present"},
                {"date": "2027-02-15", "period": 3, "courseCode": "24CS101", "status": "present"},
            ]
        },
    )
    assert sim_resp.status_code == 200
    marks = sim_resp.json()["marks"]
    assert [(m["date"], m["courseCode"]) for m in marks] == [
        ("2027-02-10", "24CS102"),
        ("2027-02-15", "24CS101"),
    ]

    # When A advances to 2027-02-15 while B stays at 2027-02-09, ONLY A's 2027-02-15 mark is pruned!
    advanced_a = {
        "status": "ready",
        "data": {
            **good_att["data"],
            "lastSyncedDate": "2027-02-15",
            "courses": [
                {**good_att["data"]["courses"][0], "attendanceTo": "2027-02-15", "total": 7, "present": 6},
                good_att["data"]["courses"][1],
            ],
        },
    }
    with patch("app.sync_manager.fetch_attendance", return_value=advanced_a):
        assert client.post("/api/sync/retry/attendance").json()["state"] == "done"

    remaining_marks = client.get("/api/student/attendance/simulations").json()["marks"]
    assert [(m["date"], m["courseCode"]) for m in remaining_marks] == [("2027-02-10", "24CS102")]

    # Count mismatch on subsequent retry reports state="error" and preserves previous full snapshot
    mismatch_att = {
        "status": "error",
        "data": None,
        "message": "Attendance subject count mismatch: parsed 5 of 8 portal entries. Partial data was not saved.",
    }
    with patch("app.sync_manager.fetch_attendance", return_value=mismatch_att):
        r_err = client.post("/api/sync/retry/attendance")
        assert r_err.status_code == 200
        assert r_err.json()["state"] == "error"
        assert "5 of 8" in r_err.json()["message"]

    saved_att = client.get("/api/student/attendance").json()["data"]
    assert len(saved_att["courses"]) == 2
    assert saved_att["courses"][0]["total"] == 7
