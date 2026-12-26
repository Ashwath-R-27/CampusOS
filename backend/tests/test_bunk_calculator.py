"""Unit tests for the per-subject Bunk Calculator."""

from __future__ import annotations

from app.bunk_calculator import (
    calculate_bunk_allowance,
    compute_student_bunk_calculator,
    count_remaining_classes_by_course,
    resolve_last_working_day,
)


def test_bunk_formula_reference_case_p40_t45_r20_gives_11():
    res = calculate_bunk_allowance(attended=40, conducted=45, classes_left=20, target_percent=75.0)
    assert res["bunksPossible"] == 11
    assert res["rawBunks"] == 11
    assert res["canReachTarget"] is True
    assert res["status"] == "ready"
    assert res["message"] is None
    assert res["currentPercentage"] == 88.89
    assert res["bestPossiblePercentage"] == 92.31


def test_bunk_formula_clamps_to_r_and_handles_negative_unreachable():
    # High attendance with few remaining classes: floor(P + R - 0.75*(T+R)) > R -> capped at R
    capped = calculate_bunk_allowance(attended=50, conducted=50, classes_left=3, target_percent=75.0)
    assert capped["bunksPossible"] == 3
    assert capped["canReachTarget"] is True

    # Negative result -> Below 75% — no recovery possible + best possible percentage
    unreachable = calculate_bunk_allowance(attended=20, conducted=40, classes_left=10, target_percent=75.0)
    assert unreachable["canReachTarget"] is False
    assert unreachable["belowTarget"] is True
    assert unreachable["bunksPossible"] is None
    assert unreachable["rawBunks"] == -8
    assert unreachable["status"] == "cannot_reach"
    assert unreachable["message"] == "Below 75% — no recovery possible"
    assert unreachable["bestPossiblePercentage"] == 60.0
    assert unreachable["currentPercentage"] == 50.0

    # Zero classes left while below 75% -> Below 75% — no recovery possible
    zero_left_low = calculate_bunk_allowance(attended=6, conducted=10, classes_left=0, target_percent=75.0)
    assert zero_left_low["canReachTarget"] is False
    assert zero_left_low["message"] == "Below 75% — no recovery possible"
    assert zero_left_low["bestPossiblePercentage"] == 60.0

    # Raw hours (NOT rounded/ceilinged portal percentages):
    # 4/6 shows as 67% on portal, with R=1 -> max is 5/7 = 71.43% < 75% -> no recovery possible
    four_of_six_unrec = calculate_bunk_allowance(attended=4, conducted=6, classes_left=1, target_percent=75.0)
    assert four_of_six_unrec["canReachTarget"] is False
    assert four_of_six_unrec["status"] == "cannot_reach"
    assert four_of_six_unrec["message"] == "Below 75% — no recovery possible"
    # 4/6 with R=2 -> 6/8 = 75% exact -> 0 bunks (must attend next 2)
    four_of_six_exact = calculate_bunk_allowance(attended=4, conducted=6, classes_left=2, target_percent=75.0)
    assert four_of_six_exact["canReachTarget"] is True
    assert four_of_six_exact["bunksPossible"] == 0
    assert four_of_six_exact["belowTarget"] is True
    assert four_of_six_exact["classesNeeded"] == 2
    # 5/6 shows as 84% on portal, with R=2 -> floor(7 - 0.75*8) = 1 bunk
    five_of_six = calculate_bunk_allowance(attended=5, conducted=6, classes_left=2, target_percent=75.0)
    assert five_of_six["bunksPossible"] == 1

    # Exact 75% boundary (no floating-point off-by-one)
    exact = calculate_bunk_allowance(attended=27, conducted=36, classes_left=4, target_percent=75.0)
    assert exact["bunksPossible"] == 1
    assert exact["canReachTarget"] is True


def test_exemption_toggle_present_excludes_exemp():
    # Total=12, Exemp=2, Absent=2 -> Present=8 (excludes Exemp). R=8 -> total_final=20, need 15.
    attendance = {
        "lastSyncedDate": "2026-10-05",
        "courses": [
            {
                "courseCode": "24CS403",
                "courseName": "DBMS",
                "total": 12,
                "present": 8,
                "exempted": 2,
                "absent": 2,
                "percentage": 67,
                "exemptionPercentage": 84,
                "medicalExemptionPercentage": 84,
                "attendanceFrom": "2026-09-14",
                "attendanceTo": "2026-10-05",
            }
        ],
    }
    timetable = {"schedule": [{"day": 1, "slots": ["24CS403"] * 4}]}

    # 2 Mondays after Oct 5 through Oct 19 -> R = 8
    with_exemp = compute_student_bunk_calculator(
        attendance=attendance,
        timetable=timetable,
        holidays=[],
        exams=[],
        portal_last_working_day="2026-10-19",
        admin_last_working_day=None,
        exemption_counts_as_attended=True,
    )
    c_on = with_exemp["courses"][0]
    assert c_on["classesLeft"] == 8
    assert c_on["attended"] == 10
    assert c_on["bunksPossible"] == 3  # 2 exemp + 3 bunks
    assert c_on["bunksWithExemption"] == 3
    assert c_on["bunksWithoutExemption"] == 1

    without_exemp = compute_student_bunk_calculator(
        attendance=attendance,
        timetable=timetable,
        holidays=[],
        exams=[],
        portal_last_working_day="2026-10-19",
        admin_last_working_day=None,
        exemption_counts_as_attended=False,
    )
    c_off = without_exemp["courses"][0]
    assert c_off["attended"] == 8
    assert c_off["bunksPossible"] == 1
    assert c_off["belowTarget"] is True


def test_classes_left_excludes_weekends_holidays_exam_days_and_counts_every_lab_period():
    # Attendance up to Monday 2026-10-05; last working day Monday 2026-10-12.
    # Dates strictly after Oct 5 through Oct 12:
    # - Tue 2026-10-06: working day -> 23Z301 (2 periods), 23Z310 Lab (4 periods)
    # - Wed 2026-10-07: HOLIDAY -> excluded!
    # - Thu 2026-10-08: CA EXAM DAY -> excluded!
    # - Fri 2026-10-09: working day -> 23Z301 (1 period)
    # - Sat 2026-10-10: weekend -> excluded!
    # - Sun 2026-10-11: weekend -> excluded!
    # - Mon 2026-10-12: working day -> 23Z301 (1 period), 23Z310 Lab (3 periods)
    timetable = {
        "schedule": [
            {"day": 1, "slots": ["23Z301", None, "23Z310", "23Z310", "23Z310", None, None, None]},
            {"day": 2, "slots": ["23Z301", "23Z301", None, "23Z310", "23Z310", "23Z310", "23Z310", None]},
            {"day": 3, "slots": ["23Z301", "23Z301", "23Z301", None, None, None, None, None]},
            {"day": 4, "slots": ["23Z301", "23Z310", "23Z310", None, None, None, None, None]},
            {"day": 5, "slots": ["23Z301", None, None, None, None, None, None, None]},
        ]
    }
    holidays = [
        {"date": "2026-10-07", "name": "College Holiday", "isHoliday": True, "isHidden": False},
        # Hidden holiday should NOT exclude a working day
        {"date": "2026-10-09", "name": "Hidden Holiday", "isHoliday": False, "isHidden": True},
    ]
    exams = [
        {"date": "2026-10-08", "category": "ca2", "courseCode": "23Z301"},
        {"date": "2026-10-15", "category": "semester", "courseCode": "23Z301"},
    ]

    counts = count_remaining_classes_by_course(
        timetable,
        after_date="2026-10-05",
        last_working_day="2026-10-12",
        holidays=holidays,
        exams=exams,
    )
    assert counts is not None
    # 23Z301: Tue(2) + Fri(1) + Mon(1) = 4 (Wed holiday & Thu exam excluded; Mon Oct 5 not counted)
    assert counts["23Z301"] == 4
    # 23Z310 Lab: Tue(4 periods) + Mon(3 periods) = 7 periods (every lab period counted!)
    assert counts["23Z310"] == 7


def test_last_working_day_priority_portal_then_admin_then_yet_to_be_published():
    assert resolve_last_working_day("2026-11-20", "2026-11-25") == ("2026-11-20", "portal")
    assert resolve_last_working_day(None, "2026-11-25") == ("2026-11-25", "admin")
    assert resolve_last_working_day("", "") == (None, None)

    attendance = {
        "lastSyncedDate": "2026-10-05",
        "courses": [
            {
                "courseCode": "23Z301",
                "courseName": "Linear Algebra",
                "total": 45,
                "present": 40,
                "exempted": 0,
                "absent": 5,
                "attendanceTo": "2026-10-05",
            }
        ],
    }
    timetable = {"schedule": [{"day": 1, "slots": ["23Z301"] * 4}]}

    # Neither portal nor admin LWD -> Yet to be Published
    res_none = compute_student_bunk_calculator(
        attendance=attendance,
        timetable=timetable,
        holidays=[],
        exams=[],
        portal_last_working_day=None,
        admin_last_working_day=None,
    )
    assert res_none["status"] == "yet_to_be_published"
    assert res_none["message"] == "Yet to be Published"
    assert res_none["courses"][0]["status"] == "yet_to_be_published"
    assert res_none["courses"][0]["message"] == "Yet to be Published"
    assert res_none["courses"][0]["classesLeft"] is None
    assert res_none["courses"][0]["bunksPossible"] is None
    assert res_none["courses"][0]["currentPercentage"] == 88.89

    # Admin fallback used when portal LWD is absent (5 Mondays: Oct 12, 19, 26, Nov 2, 9 -> 5 * 4 = 20 periods!)
    res_admin = compute_student_bunk_calculator(
        attendance=attendance,
        timetable=timetable,
        holidays=[],
        exams=[],
        portal_last_working_day=None,
        admin_last_working_day="2026-11-09",
    )
    assert res_admin["status"] == "ready"
    assert res_admin["lastWorkingDay"] == "2026-11-09"
    assert res_admin["lastWorkingDaySource"] == "admin"
    assert res_admin["courses"][0]["classesLeft"] == 20
    assert res_admin["courses"][0]["bunksPossible"] == 11


def test_bunk_calculator_api_and_admin_last_working_day_flow():
    import threading
    from unittest.mock import MagicMock, patch
    from cryptography.fernet import Fernet

    from app.cli import create_super_admin_cli
    from app.config import Settings
    from app.main import create_app
    from app.portal.client import PortalSessions
    from tests.helpers import CURRENT_PRIVACY_VERSION, TEST_POSTGRES_URL, CsrfTestClient, make_clean_pg_db

    db = make_clean_pg_db()
    settings = Settings(
        app_env="test",
        database_url=TEST_POSTGRES_URL,
        frontend_origin="http://localhost:3000",
        encryption_key=Fernet.generate_key().decode(),
        cookie_secure=False,
    )
    app = create_app(settings_override=settings, db_override=db)

    assert create_super_admin_cli(db, username="superbunk", display_name="Super", password="StrongPassword!2026") == 0
    admin = CsrfTestClient(app)
    assert admin.post("/api/admin/auth/login", json={"username": "superbunk", "password": "StrongPassword!2026"}).status_code == 200

    student = CsrfTestClient(app)
    dummy = PortalSessions(
        roll_number="25Z209",
        sz1=MagicMock(),
        sz2=MagicMock(),
        sz1_lock=threading.Lock(),
        sz2_lock=threading.Lock(),
        delay_seconds=0.0,
    )
    with patch("app.main.async_authenticate_portals", return_value=dummy):
        assert student.post(
            "/api/auth/login",
            json={"rollNumber": "25Z209", "password": "pw", "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION},
        ).status_code == 200

    db.upsert_student("25Z209", current_semester=3, year_of_study=2)
    # Use a 5-Monday window in Feb-Mar 2027 with zero Tamil Nadu Monday public holidays:
    # After 2027-02-01 through 2027-03-08 -> Mondays: Feb 8, Feb 15, Feb 22, Mar 1, Mar 8 (5 * 4 = 20 periods)
    db.save_dataset(
        "25Z209",
        "attendance",
        "ready",
        {
            "studentName": "DEMO",
            "rollNumber": "25Z209",
            "semesterLabel": "Semester 3",
            "lastSyncedDate": "2027-02-01",
            "courses": [
                {
                    "courseCode": "23Z301",
                    "courseName": "Linear Algebra",
                    "total": 45,
                    "present": 40,
                    "exempted": 0,
                    "absent": 5,
                    "attendanceTo": "2027-02-01",
                }
            ],
        },
    )
    db.save_dataset(
        "25Z209",
        "timetable",
        "ready",
        {
            "semesterLabel": "Semester 3",
            "periods": [],
            "courses": {},
            "schedule": [{"day": 1, "dayName": "Monday", "shortName": "Mon", "slots": ["23Z301"] * 4}],
        },
    )

    # 1. Neither portal nor admin LWD -> Yet to be Published
    b0 = student.get("/api/student/attendance/bunk").json()["data"]
    assert b0["status"] == "yet_to_be_published"
    assert b0["message"] == "Yet to be Published"
    assert b0["courses"][0]["message"] == "Yet to be Published"

    # 2. Admin sets LWD for 2nd year -> student gets classesLeft=20, bunksPossible=11!
    r_set = admin.put(
        "/api/admin/academic-settings/last-working-day/2",
        json={"lastWorkingDay": "2027-03-08"},
    )
    assert r_set.status_code == 200
    b1 = student.get("/api/student/attendance/bunk").json()["data"]
    assert b1["status"] == "ready"
    assert b1["lastWorkingDay"] == "2027-03-08"
    assert b1["lastWorkingDaySource"] == "admin"
    assert b1["courses"][0]["classesLeft"] == 20
    assert b1["courses"][0]["bunksPossible"] == 11

    # 3. Portal publishes its own LWD -> portal takes priority over admin setting!
    db.save_dataset(
        "25Z209",
        "holidays",
        "ready",
        {
            "portalProvidesHolidays": True,
            "portalProvidesLastWorkingDay": True,
            "portalLastWorkingDay": "2027-02-15",
            "lastWorkingDay": "2027-02-15",
            "holidays": [],
        },
    )
    b2 = student.get("/api/student/attendance/bunk").json()["data"]
    assert b2["lastWorkingDay"] == "2027-02-15"
    assert b2["lastWorkingDaySource"] == "portal"
    # Feb 8 & Feb 15 -> 2 Mondays * 4 periods = 8 classes left
    assert b2["courses"][0]["classesLeft"] == 8

