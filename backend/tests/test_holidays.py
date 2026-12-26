"""Tests for Part 6: deterministic holiday classification, 3-tier resolution, admin overrides, and attendance blocking."""

from __future__ import annotations

import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

from cryptography.fernet import Fernet

from app.cli import create_super_admin_cli
from app.config import Settings
from app.db.database import Database
from app.holidays_service import (
    classify_holiday_effect,
    is_date_blocked_for_attendance,
    resolve_holidays,
)
from app.main import create_app
from app.portal.client import PortalSessions
from tests.helpers import (
    CURRENT_PRIVACY_VERSION,
    TEST_POSTGRES_URL,
    CsrfTestClient as TestClient,
    make_clean_pg_db,
)


def _dummy_sessions(roll: str) -> PortalSessions:
    return PortalSessions(
        roll_number=roll,
        sz1=MagicMock(),
        sz2=MagicMock(),
        sz1_lock=threading.Lock(),
        sz2_lock=threading.Lock(),
        delay_seconds=0.0,
    )


def _make_env(tmp_path: Path):
    settings = Settings(
        app_env="test",
        database_url=TEST_POSTGRES_URL,
        posters_dir=str(tmp_path / "posters"),
        frontend_origin="http://localhost:3000",
        encryption_key=Fernet.generate_key().decode(),
        cookie_secure=False,
    )
    db = make_clean_pg_db()
    app = create_app(settings_override=settings, db_override=db)
    return app, db


def _login_student(app, db: Database, roll: str = "25Z209") -> TestClient:
    client = TestClient(app)
    with patch("app.main.async_authenticate_portals", side_effect=lambda r, *a, **k: _dummy_sessions(r)):
        res = client.post(
            "/api/auth/login",
            json={"rollNumber": roll, "password": "pw", "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION},
        )
        assert res.status_code == 200
    return client


def test_deterministic_holiday_effect_classification():
    # Known festive & national days
    assert classify_holiday_effect("Diwali") == "diwali"
    assert classify_holiday_effect("Deepavali") == "diwali"
    assert classify_holiday_effect("Holi") == "holi"
    assert classify_holiday_effect("Ramzan (Id-ul-Fitr)") == "ramzan"
    assert classify_holiday_effect("Christmas") == "christmas"
    assert classify_holiday_effect("Pongal") == "pongal"
    assert classify_holiday_effect("Republic Day") == "national"
    assert classify_holiday_effect("Independence Day") == "national"
    assert classify_holiday_effect("Tamil New Year") == "tamil-new-year"
    assert classify_holiday_effect("New Year") == "new-year"
    assert classify_holiday_effect("Ayudha Puja") == "temple-festive"

    # Solemn days -> calm, respectful design (never festive)
    assert classify_holiday_effect("Good Friday") == "solemn"
    assert classify_holiday_effect("Muharram") == "solemn"
    assert classify_holiday_effect("Gandhi Jayanti") == "solemn"
    assert classify_holiday_effect("Mahatma Gandhi's Jayanti") == "solemn"

    # Unknown occasions -> general festive design
    assert classify_holiday_effect("Founder's Day") == "festive"
    assert classify_holiday_effect("College Platinum Jubilee") == "festive"

    # Plain weekend labels -> no effect
    assert classify_holiday_effect("Weekend") == "none"
    assert classify_holiday_effect("Saturday") == "none"
    assert classify_holiday_effect("Sunday") == "none"
    assert classify_holiday_effect("") == "none"


def test_three_tier_holiday_priority_and_tentative_marking():
    # Tier 1: IN-TN fallback marked tentative
    fallback_only = resolve_holidays([], [], years=[2027])
    by_date_fb = {h["date"]: h for h in fallback_only}
    assert "2027-01-26" in by_date_fb
    assert by_date_fb["2027-01-26"]["isTentative"] is True
    assert by_date_fb["2027-01-26"]["source"] == "fallback"
    assert by_date_fb["2027-01-26"]["festivalTheme"] == "national"
    # Good Friday 2027 (2027-03-26) is solemn & tentative
    assert by_date_fb["2027-03-26"]["festivalTheme"] == "solemn"
    assert by_date_fb["2027-03-26"]["isTentative"] is True
    # Holi 2027 (2027-03-23) is holi & tentative
    assert by_date_fb["2027-03-23"]["festivalTheme"] == "holi"
    # Ordinary weekend 2027-02-06 (Saturday) is not decorated as a holiday
    assert "2027-02-06" not in by_date_fb
    assert is_date_blocked_for_attendance("2027-02-06", fallback_only) is True  # weekend blocks attendance

    # Tier 2: College portal overrides fallback date and clears tentative flag
    portal = [{"date": "2027-01-26", "name": "Republic Day"}]
    with_portal = resolve_holidays(portal, [], years=[2027])
    by_date_p = {h["date"]: h for h in with_portal}
    assert by_date_p["2027-01-26"]["isTentative"] is False
    assert by_date_p["2027-01-26"]["source"] == "portal"

    # Tier 3: Admin overrides take priority over both portal & fallback, and can hide automatic entries
    overrides = [
        {"date": "2027-01-26", "name": "Republic Day Parade Holiday", "effectType": "national", "isHidden": False},
        {"date": "2027-02-18", "name": "Founder's Day", "effectType": "auto", "isHidden": False},
        {"date": "2027-03-23", "name": "Holi", "effectType": "holi", "isHidden": True},
    ]
    resolved_student = resolve_holidays(portal, overrides, years=[2027], include_hidden=False)
    by_date_s = {h["date"]: h for h in resolved_student}
    assert by_date_s["2027-01-26"]["name"] == "Republic Day Parade Holiday"
    assert by_date_s["2027-01-26"]["source"] == "admin"
    assert by_date_s["2027-02-18"]["festivalTheme"] == "festive"
    assert by_date_s["2027-02-18"]["hasDecoration"] is True
    assert "2027-03-23" not in by_date_s  # Hidden from students

    resolved_admin = resolve_holidays(portal, overrides, years=[2027], include_hidden=True)
    by_date_a = {h["date"]: h for h in resolved_admin}
    assert by_date_a["2027-03-23"]["isHidden"] is True
    assert by_date_a["2027-03-23"]["isHoliday"] is False


def test_admin_holidays_api_rbac_and_attendance_simulation_blocking(tmp_path: Path):
    app, db = _make_env(tmp_path)
    assert create_super_admin_cli(db, username="root", display_name="Root", password="StrongPassword!2026") == 0

    # Create regular admin
    super_client = TestClient(app)
    assert super_client.post("/api/admin/auth/login", json={"username": "root", "password": "StrongPassword!2026"}).status_code == 200
    assert (
        super_client.post(
            "/api/admin/users",
            json={"username": "mod1", "displayName": "Mod", "password": "AdminPassword!2026", "role": "admin"},
        ).status_code
        == 201
    )

    admin_client = TestClient(app)
    assert admin_client.post("/api/admin/auth/login", json={"username": "mod1", "password": "AdminPassword!2026"}).status_code == 200

    # Unauthenticated returns 401; authenticated student returns 403
    anon = TestClient(app)
    assert anon.get("/api/admin/holidays").status_code == 401
    student = _login_student(app, db, "25Z209")
    assert student.get("/api/admin/holidays").status_code == 403
    assert student.post("/api/admin/holidays", json={"date": "2027-02-18", "name": "Fake"}).status_code == 403

    # Seed valid attendance snapshot for student so predictor is enabled
    db.save_dataset(
        "25Z209",
        "attendance",
        "ready",
        {
            "studentName": "Student",
            "rollNumber": "25Z209",
            "semesterLabel": "Semester 4",
            "lastSyncedDate": "2027-02-01",
            "courses": [
                {"courseCode": "23Z401", "courseName": "OS", "total": 20, "present": 18, "exempted": 0, "absent": 2}
            ],
        },
    )

    # Admin adds a special-occasion holiday on 2027-02-18 (Thursday)
    r_add = admin_client.post(
        "/api/admin/holidays",
        json={"date": "2027-02-18", "name": "Founder's Day", "effectType": "auto"},
    )
    assert r_add.status_code == 201

    # Student sees Founder's Day (general festive) AND IN-TN fallback Holi (2027-03-23, tentative)
    stu_hols = student.get("/api/student/holidays").json()["data"]["holidays"]
    by_date = {h["date"]: h for h in stu_hols}
    assert by_date["2027-02-18"]["name"] == "Founder's Day"
    assert by_date["2027-02-18"]["festivalTheme"] == "festive"
    assert by_date["2027-02-18"]["isTentative"] is False
    assert by_date["2027-03-23"]["isTentative"] is True
    assert by_date["2027-03-23"]["festivalTheme"] == "holi"

    # Server-side attendance simulation MUST reject/strip marks on:
    # - 2027-02-01 (locked <= lastSyncedDate)
    # - 2027-02-06 (Saturday weekend)
    # - 2027-02-18 (Admin custom holiday)
    # - 2027-03-23 (Tentative IN-TN holiday Holi)
    # And MUST keep:
    # - 2027-02-19 (normal Friday working day)
    sim_res = student.put(
        "/api/student/attendance/simulations",
        json={
            "action": "bulk",
            "marks": [
                {"date": "2027-02-01", "period": 1, "courseCode": "23Z401", "status": "absent"},
                {"date": "2027-02-06", "period": 1, "courseCode": "23Z401", "status": "absent"},
                {"date": "2027-02-18", "period": 1, "courseCode": "23Z401", "status": "absent"},
                {"date": "2027-03-23", "period": 1, "courseCode": "23Z401", "status": "absent"},
                {"date": "2027-02-19", "period": 1, "courseCode": "23Z401", "status": "present"},
            ],
        },
    )
    assert sim_res.status_code == 200
    saved_dates = [m["date"] for m in sim_res.json()["marks"]]
    assert saved_dates == ["2027-02-19"]

    # Admin hides tentative Holi (2027-03-23) -> students no longer see it AND can now mark attendance on it
    r_hide = admin_client.put(
        "/api/admin/holidays/2027-03-23",
        json={"name": "Holi", "effectType": "holi", "isHidden": True},
    )
    assert r_hide.status_code == 200
    stu_hols_after = {h["date"]: h for h in student.get("/api/student/holidays").json()["data"]["holidays"]}
    assert "2027-03-23" not in stu_hols_after

    sim_after_hide = student.put(
        "/api/student/attendance/simulations",
        json={
            "action": "mark",
            "marks": [
                {"date": "2027-03-23", "period": 2, "courseCode": "23Z401", "status": "present"},
            ],
        },
    )
    assert sim_after_hide.status_code == 200
    assert [m["date"] for m in sim_after_hide.json()["marks"]] == ["2027-03-23"]

    # Admin deletes override -> Holi returns as tentative IN-TN holiday
    r_del = admin_client.delete("/api/admin/holidays/2027-03-23")
    assert r_del.status_code == 200
    stu_hols_restored = {h["date"]: h for h in student.get("/api/student/holidays").json()["data"]["holidays"]}
    assert "2027-03-23" in stu_hols_restored
    assert stu_hols_restored["2027-03-23"]["isTentative"] is True

    # Audit log recorded all admin holiday actions
    logs = super_client.get("/api/admin/audit-logs?limit=20").json()["logs"]
    actions = [l["action"] for l in logs]
    assert "holiday.upsert" in actions
    assert "holiday.hide" in actions
    assert "holiday.delete" in actions
