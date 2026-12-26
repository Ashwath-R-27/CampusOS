"""Completely invented Demo Mode dataset and isolated in-memory DemoSessionStore.

Guarantees:
- Uses ONLY fictional student data (never real student names, roll numbers, or DB records).
- NEVER calls the PSG Tech portal and NEVER reads or writes PostgreSQL.
- Attendance follows the exact Studzone portal format:
  courseCode, total, exempted, absent, present (excluding exempted),
  percentage, exemptionPercentage, medicalExemptionPercentage (portal-rounded integers
  such as 5/6 -> 84 and 4/6 -> 67), attendanceFrom and attendanceTo.
- Demonstrates >5 subjects (8 subjects), per-subject varied `to` lock dates,
  exemption hours > 0, recoverable <75% subjects, and an unrecoverable <75% subject.
"""

from __future__ import annotations

import copy
import secrets
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

from app.holidays_service import resolve_holidays
from app.security import hash_session_token

IST = timezone(timedelta(hours=5, minutes=30))

DEMO_ROLL_NUMBER = "DEMO01"
DEMO_STUDENT_NAME = "Aarav Nair"
DEMO_PROGRAMME = "B.E. Computer Science and Engineering"
DEMO_DEPARTMENT_CODE = "Z"
DEMO_BATCH = "2025-2029"
DEMO_SEMESTER_NUMBER = 4
DEMO_YEAR_OF_STUDY = 2
DEMO_SEMESTER_LABEL = "Semester 4"
DEMO_TOKEN_PREFIX = "demo."


def is_demo_cookie_token(raw_token: str | None) -> bool:
    return bool(raw_token and raw_token.startswith(DEMO_TOKEN_PREFIX))


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _today_ist() -> date:
    return datetime.now(IST).date()


def _most_recent_weekday(anchor: date) -> date:
    d = anchor
    while d.isoweekday() > 5:
        d -= timedelta(days=1)
    return d


def _next_weekday(anchor: date, target_isoweekday: int | None = None) -> date:
    d = anchor
    while d.isoweekday() > 5 or (target_isoweekday is not None and d.isoweekday() != target_isoweekday):
        d += timedelta(days=1)
    return d


def _add_working_days(start: date, count: int) -> date:
    d = start
    step = 1 if count >= 0 else -1
    rem = abs(count)
    while rem > 0:
        d += timedelta(days=step)
        if d.isoweekday() <= 5:
            rem -= 1
    return d


def build_demo_bundle(reference_date: date | None = None) -> dict[str, Any]:
    """
    Builds a self-consistent set of invented datasets anchored around `reference_date` (IST today)
    so the calendar, upcoming classes, holidays, exams, per-subject locks, and bunk calculator
    all work immediately on any date.
    """
    today = reference_date or _today_ist()
    att_to_main = _most_recent_weekday(today - timedelta(days=1))
    att_to_early = _add_working_days(att_to_main, -3)
    att_from = _add_working_days(att_to_main, -14)
    # Place last working day ~28 working days (~6 weeks) after att_to_main
    last_working_day = _add_working_days(att_to_main, 28)

    # Upcoming demo holidays (two weekdays strictly after att_to_main and before LWD)
    hol_1 = _add_working_days(att_to_main, 6)
    hol_2 = _add_working_days(att_to_main, 16)

    # Upcoming CA test days & semester exam days (avoiding holiday dates)
    ca_1 = _add_working_days(att_to_main, 10)
    ca_2 = _add_working_days(att_to_main, 11)
    sem_1 = _add_working_days(last_working_day, 5)
    sem_2 = _add_working_days(last_working_day, 7)
    sem_3 = _add_working_days(last_working_day, 9)

    # Demo campus events
    ev_1 = today + timedelta(days=4)
    ev_2 = today + timedelta(days=12)

    synced_iso = _utc_now_iso()

    profile = {
        "rollNumber": DEMO_ROLL_NUMBER,
        "name": DEMO_STUDENT_NAME,
        "departmentCode": DEMO_DEPARTMENT_CODE,
        "departmentName": DEMO_PROGRAMME,
        "programme": DEMO_PROGRAMME,
        "portalProgramme": DEMO_PROGRAMME,
        "batch": DEMO_BATCH,
        "joiningYear": 2025,
        "graduationYear": 2029,
        "semesterNumber": DEMO_SEMESTER_NUMBER,
        "yearOfStudy": DEMO_YEAR_OF_STUDY,
        "semesterLabel": DEMO_SEMESTER_LABEL,
        "residentStatus": "Day Scholar",
        "hasPhoto": False,
        "photoUrl": None,
        "groups": [
            {
                "id": "academic",
                "title": "Academic Profile (Demo)",
                "fields": [
                    {"label": "Roll Number", "value": DEMO_ROLL_NUMBER, "sensitive": False},
                    {"label": "Programme", "value": DEMO_PROGRAMME, "sensitive": False},
                    {"label": "Batch", "value": DEMO_BATCH, "sensitive": False},
                    {"label": "Semester", "value": DEMO_SEMESTER_LABEL, "sensitive": False},
                    {"label": "Mode", "value": "Demo Account (Sample Data)", "sensitive": False},
                ],
            },
            {
                "id": "contact",
                "title": "Contact Details (Demo)",
                "fields": [
                    {"label": "Email", "value": "demo.student@campusos.invalid", "sensitive": True},
                    {"label": "Phone", "value": "+91 90000 00000", "sensitive": True},
                ],
            },
            {
                "id": "personal",
                "title": "Personal Info (Demo)",
                "fields": [
                    {"label": "Resident Status", "value": "Day Scholar", "sensitive": False},
                    {"label": "City", "value": "Coimbatore (Sample)", "sensitive": True},
                ],
            },
        ],
    }

    courses_list = [
        {
            "code": "24CS401",
            "name": "Algorithms & Complexity",
            "categoryCode": "PCC",
            "semester": DEMO_SEMESTER_NUMBER,
            "courseOption": "Regular",
            "credits": 4,
            "kind": "theory",
            "hasCoursePlanPdf": False,
            "coursePlanStatus": "missing",
        },
        {
            "code": "24CS402",
            "name": "Operating Systems",
            "categoryCode": "PCC",
            "semester": DEMO_SEMESTER_NUMBER,
            "courseOption": "Regular",
            "credits": 4,
            "kind": "theory",
            "hasCoursePlanPdf": False,
            "coursePlanStatus": "missing",
        },
        {
            "code": "24CS403",
            "name": "Database Management Systems",
            "categoryCode": "PCC",
            "semester": DEMO_SEMESTER_NUMBER,
            "courseOption": "Regular",
            "credits": 3,
            "kind": "theory",
            "hasCoursePlanPdf": False,
            "coursePlanStatus": "missing",
        },
        {
            "code": "24CS404",
            "name": "Computer Networks",
            "categoryCode": "PCC",
            "semester": DEMO_SEMESTER_NUMBER,
            "courseOption": "Regular",
            "credits": 3,
            "kind": "theory",
            "hasCoursePlanPdf": False,
            "coursePlanStatus": "missing",
        },
        {
            "code": "24CS405",
            "name": "Software Engineering",
            "categoryCode": "PCC",
            "semester": DEMO_SEMESTER_NUMBER,
            "courseOption": "Regular",
            "credits": 3,
            "kind": "theory",
            "hasCoursePlanPdf": False,
            "coursePlanStatus": "missing",
        },
        {
            "code": "24CS406",
            "name": "Discrete Optimization",
            "categoryCode": "PEC",
            "semester": DEMO_SEMESTER_NUMBER,
            "courseOption": "Elective",
            "credits": 3,
            "kind": "theory",
            "hasCoursePlanPdf": False,
            "coursePlanStatus": "missing",
        },
        {
            "code": "24CS410",
            "name": "Systems Programming Lab",
            "categoryCode": "PCC",
            "semester": DEMO_SEMESTER_NUMBER,
            "courseOption": "Regular",
            "credits": 2,
            "kind": "lab",
            "hasCoursePlanPdf": False,
            "coursePlanStatus": "missing",
        },
        {
            "code": "24CS411",
            "name": "Database Systems Lab",
            "categoryCode": "PCC",
            "semester": DEMO_SEMESTER_NUMBER,
            "courseOption": "Regular",
            "credits": 2,
            "kind": "lab",
            "hasCoursePlanPdf": False,
            "coursePlanStatus": "missing",
        },
    ]

    courses_payload = {
        "totalCredits": sum(c["credits"] for c in courses_list),
        "courseCount": len(courses_list),
        "courses": courses_list,
    }

    periods = [
        {"period": 1, "label": "P1", "startTime": "08:30", "endTime": "09:20", "displayRange": "8:30 – 9:20"},
        {"period": 2, "label": "P2", "startTime": "09:20", "endTime": "10:10", "displayRange": "9:20 – 10:10"},
        {"period": 3, "label": "P3", "startTime": "10:30", "endTime": "11:20", "displayRange": "10:30 – 11:20"},
        {"period": 4, "label": "P4", "startTime": "11:20", "endTime": "12:10", "displayRange": "11:20 – 12:10"},
        {"period": 5, "label": "P5", "startTime": "13:40", "endTime": "14:30", "displayRange": "1:40 – 2:30"},
        {"period": 6, "label": "P6", "startTime": "14:30", "endTime": "15:20", "displayRange": "2:30 – 3:20"},
        {"period": 7, "label": "P7", "startTime": "15:30", "endTime": "16:20", "displayRange": "3:30 – 4:20"},
        {"period": 8, "label": "P8", "startTime": "16:20", "endTime": "17:10", "displayRange": "4:20 – 5:10"},
    ]

    timetable_courses = {
        "24CS401": {"code": "24CS401", "name": "Algorithms & Complexity", "shortName": "Algorithms", "kind": "theory", "credits": 4, "tracksAttendance": True},
        "24CS402": {"code": "24CS402", "name": "Operating Systems", "shortName": "OS", "kind": "theory", "credits": 4, "tracksAttendance": True},
        "24CS403": {"code": "24CS403", "name": "Database Management Systems", "shortName": "DBMS", "kind": "theory", "credits": 3, "tracksAttendance": True},
        "24CS404": {"code": "24CS404", "name": "Computer Networks", "shortName": "Networks", "kind": "theory", "credits": 3, "tracksAttendance": True},
        "24CS405": {"code": "24CS405", "name": "Software Engineering", "shortName": "Soft Eng", "kind": "theory", "credits": 3, "tracksAttendance": True},
        "24CS406": {"code": "24CS406", "name": "Discrete Optimization", "shortName": "Optimization", "kind": "theory", "credits": 3, "tracksAttendance": True},
        "24CS410": {"code": "24CS410", "name": "Systems Programming Lab", "shortName": "Sys Lab", "kind": "lab", "credits": 2, "tracksAttendance": True},
        "24CS411": {"code": "24CS411", "name": "Database Systems Lab", "shortName": "DBMS Lab", "kind": "lab", "credits": 2, "tracksAttendance": True},
    }

    # Weekly schedule:
    # - 24CS406 is scheduled once per week (Friday P1) so with 12/28 conducted, max possible < 75% (no recovery possible!)
    # - 24CS404 & 24CS410 have an earlier `attendanceTo` so mixed locked/unlocked days show clearly in Smart Calendar.
    timetable = {
        "semesterLabel": DEMO_SEMESTER_LABEL,
        "periods": periods,
        "courses": timetable_courses,
        "schedule": [
            {"day": 1, "dayName": "Monday", "shortName": "Mon", "slots": ["24CS401", "24CS402", "24CS403", "24CS404", "24CS410", "24CS410", "24CS410", None]},
            {"day": 2, "dayName": "Tuesday", "shortName": "Tue", "slots": ["24CS402", "24CS401", "24CS405", "24CS403", None, None, None, None]},
            {"day": 3, "dayName": "Wednesday", "shortName": "Wed", "slots": ["24CS404", "24CS405", "24CS401", "24CS402", "24CS411", "24CS411", "24CS411", None]},
            {"day": 4, "dayName": "Thursday", "shortName": "Thu", "slots": ["24CS403", "24CS404", "24CS402", "24CS405", None, None, None, None]},
            {"day": 5, "dayName": "Friday", "shortName": "Fri", "slots": ["24CS406", "24CS401", "24CS403", None, None, None, None, None]},
        ],
    }

    # 8 invented subjects in exact Studzone portal format:
    # - Present excludes Exempted (Present + Exempted + Absent = Total)
    # - Percentages match Studzone's integer ceiling convention (5/6 -> 84, 4/6 -> 67, etc.)
    attendance_courses = [
        {
            "courseCode": "24CS401",
            "courseName": "Algorithms & Complexity",
            "total": 6,
            "exempted": 0,
            "absent": 1,
            "present": 5,
            "percentage": 84,
            "exemptionPercentage": 84,
            "medicalExemptionPercentage": 84,
            "attendanceFrom": att_from.isoformat(),
            "attendanceTo": att_to_main.isoformat(),
        },
        {
            "courseCode": "24CS402",
            "courseName": "Operating Systems",
            "total": 6,
            "exempted": 0,
            "absent": 2,
            "present": 4,
            "percentage": 67,
            "exemptionPercentage": 67,
            "medicalExemptionPercentage": 67,
            "attendanceFrom": att_from.isoformat(),
            "attendanceTo": att_to_main.isoformat(),
        },
        {
            "courseCode": "24CS403",
            "courseName": "Database Management Systems",
            "total": 12,
            "exempted": 2,
            "absent": 2,
            "present": 8,
            "percentage": 67,
            "exemptionPercentage": 84,
            "medicalExemptionPercentage": 84,
            "attendanceFrom": att_from.isoformat(),
            "attendanceTo": att_to_main.isoformat(),
        },
        {
            "courseCode": "24CS404",
            "courseName": "Computer Networks",
            "total": 10,
            "exempted": 1,
            "absent": 0,
            "present": 9,
            "percentage": 90,
            "exemptionPercentage": 100,
            "medicalExemptionPercentage": 100,
            "attendanceFrom": att_from.isoformat(),
            "attendanceTo": att_to_early.isoformat(),
        },
        {
            "courseCode": "24CS405",
            "courseName": "Software Engineering",
            "total": 5,
            "exempted": 0,
            "absent": 0,
            "present": 5,
            "percentage": 100,
            "exemptionPercentage": 100,
            "medicalExemptionPercentage": 100,
            "attendanceFrom": att_from.isoformat(),
            "attendanceTo": att_to_main.isoformat(),
        },
        {
            "courseCode": "24CS406",
            "courseName": "Discrete Optimization",
            "total": 28,
            "exempted": 0,
            "absent": 16,
            "present": 12,
            "percentage": 43,
            "exemptionPercentage": 43,
            "medicalExemptionPercentage": 43,
            "attendanceFrom": att_from.isoformat(),
            "attendanceTo": att_to_main.isoformat(),
        },
        {
            "courseCode": "24CS410",
            "courseName": "Systems Programming Lab",
            "total": 12,
            "exempted": 0,
            "absent": 1,
            "present": 11,
            "percentage": 92,
            "exemptionPercentage": 92,
            "medicalExemptionPercentage": 92,
            "attendanceFrom": att_from.isoformat(),
            "attendanceTo": att_to_early.isoformat(),
        },
        {
            "courseCode": "24CS411",
            "courseName": "Database Systems Lab",
            "total": 9,
            "exempted": 1,
            "absent": 1,
            "present": 7,
            "percentage": 78,
            "exemptionPercentage": 89,
            "medicalExemptionPercentage": 89,
            "attendanceFrom": att_from.isoformat(),
            "attendanceTo": att_to_main.isoformat(),
        },
    ]

    attendance = {
        "studentName": DEMO_STUDENT_NAME,
        "rollNumber": DEMO_ROLL_NUMBER,
        "semesterLabel": DEMO_SEMESTER_LABEL,
        "lastSyncedDate": att_to_main.isoformat(),
        "attendanceFrom": att_from.isoformat(),
        "hasPerDayRecords": False,
        "portalTotalEntries": len(attendance_courses),
        "portalUpdating": False,
        "portalStatusMessage": None,
        "lastCheckedAt": synced_iso,
        "courses": attendance_courses,
    }

    portal_holidays = [
        {"date": hol_1.isoformat(), "name": "Founders Day (Demo Holiday)"},
        {"date": hol_2.isoformat(), "name": "Institute Cultural Holiday (Demo)"},
    ]
    resolved_holidays = resolve_holidays(
        portal_holidays,
        [],
        years=[today.year - 1, today.year, today.year + 1],
        include_hidden=False,
    )
    holidays = {
        "source": "Demo Academic Schedule",
        "portalProvidesHolidays": True,
        "portalProvidesLastWorkingDay": True,
        "portalLastWorkingDay": last_working_day.isoformat(),
        "adminLastWorkingDay": None,
        "lastWorkingDay": last_working_day.isoformat(),
        "lastWorkingDaySource": "portal",
        "matchedPlanner": {
            "id": 999,
            "name": "Demo Semester Academic Planner",
            "calendarYear": today.year,
            "startDate": att_from.isoformat(),
            "lastDate": last_working_day.isoformat(),
            "totalWorkingDays": 85,
        },
        "holidays": resolved_holidays,
    }

    exams = [
        {
            "id": "demo-ca-1",
            "category": "ca2",
            "testLabel": "CA Test 2",
            "courseCode": "24CS401",
            "courseName": "Algorithms & Complexity",
            "date": ca_1.isoformat(),
            "slot": "P1",
            "sessionLabel": "Slot P1",
            "startTime": "08:30",
            "endTime": "10:00",
            "displayTime": "8:30 – 10:00 AM",
        },
        {
            "id": "demo-ca-2",
            "category": "ca2",
            "testLabel": "CA Test 2",
            "courseCode": "24CS402",
            "courseName": "Operating Systems",
            "date": ca_2.isoformat(),
            "slot": "P2",
            "sessionLabel": "Slot P2",
            "startTime": "13:45",
            "endTime": "15:15",
            "displayTime": "1:45 – 3:15 PM",
        },
        {
            "id": "demo-sem-1",
            "category": "semester",
            "examSession": "Demo Semester Exam",
            "semester": DEMO_SEMESTER_NUMBER,
            "courseCode": "24CS401",
            "courseName": "Algorithms & Complexity",
            "date": sem_1.isoformat(),
            "slot": "FN",
            "sessionLabel": "FN",
            "startTime": "09:15",
            "endTime": "12:15",
            "displayTime": "9:15 AM – 12:15 PM",
        },
        {
            "id": "demo-sem-2",
            "category": "semester",
            "examSession": "Demo Semester Exam",
            "semester": DEMO_SEMESTER_NUMBER,
            "courseCode": "24CS402",
            "courseName": "Operating Systems",
            "date": sem_2.isoformat(),
            "slot": "AN",
            "sessionLabel": "AN",
            "startTime": "13:55",
            "endTime": "16:55",
            "displayTime": "1:55 – 4:55 PM",
        },
        {
            "id": "demo-sem-3",
            "category": "semester",
            "examSession": "Demo Semester Exam",
            "semester": DEMO_SEMESTER_NUMBER,
            "courseCode": "24CS403",
            "courseName": "Database Management Systems",
            "date": sem_3.isoformat(),
            "slot": "FN",
            "sessionLabel": "FN",
            "startTime": "09:15",
            "endTime": "12:15",
            "displayTime": "9:15 AM – 12:15 PM",
        },
    ]

    seating = [
        {
            "examId": "demo-sem-1",
            "courseCode": "24CS401",
            "courseName": "Algorithms & Complexity",
            "date": sem_1.isoformat(),
            "session": "FN",
            "displayTime": "9:15 AM – 12:15 PM",
            "hall": "D-204",
            "block": "Demo Block",
            "floor": "2nd Floor",
            "seatNumber": "A-12",
            "reportingTime": "08:50 AM",
        },
        {
            "examId": "demo-sem-2",
            "courseCode": "24CS402",
            "courseName": "Operating Systems",
            "date": sem_2.isoformat(),
            "session": "AN",
            "displayTime": "1:55 – 4:55 PM",
            "hall": "D-301",
            "block": "Demo Block",
            "floor": "3rd Floor",
            "seatNumber": "C-07",
            "reportingTime": "01:30 PM",
        },
    ]

    internal_marks = {
        "semesterLabel": DEMO_SEMESTER_LABEL,
        "termKey": "2026-even",
        "caPattern": "3ca",
        "courses": [
            {
                "courseCode": "24CS401",
                "courseName": "Algorithms & Complexity",
                "category": "theory_at",
                "hasEndSemesterExam": True,
                "eseWeight": 0.6,
                "testTotalMax": 30,
                "mcqTotalMax": 10,
                "rawMax": 50,
                "convertedMax": 40,
                "portalTestTotal": 27.5,
                "portalMcqTotal": 9.0,
                "portalRawTotal": 45.5,
                "portalConvertedTotal": 36.0,
                "hasPortalPending": False,
                "components": [
                    {"key": "T1", "label": "CA1", "max": 30, "value": 27.0, "group": "test"},
                    {"key": "T2", "label": "CA2", "max": 30, "value": 28.0, "group": "test"},
                    {"key": "T3", "label": "CA3", "max": 30, "value": 24.0, "group": "test"},
                    {"key": "AT1", "label": "AT1", "max": 5, "value": 4.5, "group": "assignment"},
                    {"key": "AT2", "label": "AT2", "max": 5, "value": 4.5, "group": "assignment"},
                    {"key": "MQ1", "label": "MQ1", "max": 10, "value": 9.0, "group": "mcq"},
                    {"key": "MQ2", "label": "MQ2", "max": 10, "value": 9.0, "group": "mcq"},
                ],
            },
            {
                "courseCode": "24CS402",
                "courseName": "Operating Systems",
                "category": "theory_at",
                "hasEndSemesterExam": True,
                "eseWeight": 0.6,
                "testTotalMax": 30,
                "mcqTotalMax": 10,
                "rawMax": 50,
                "convertedMax": 40,
                "portalTestTotal": None,
                "portalMcqTotal": None,
                "portalRawTotal": None,
                "portalConvertedTotal": None,
                "hasPortalPending": True,
                "components": [
                    {"key": "T1", "label": "CA1", "max": 30, "value": 23.0, "group": "test"},
                    {"key": "T2", "label": "CA2", "max": 30, "value": 25.0, "group": "test"},
                    {"key": "T3", "label": "CA3", "max": 30, "value": None, "isPending": True, "group": "test"},
                    {"key": "AT1", "label": "AT1", "max": 5, "value": 4.0, "group": "assignment"},
                    {"key": "AT2", "label": "AT2", "max": 5, "value": 4.5, "group": "assignment"},
                    {"key": "MQ1", "label": "MQ1", "max": 10, "value": 8.0, "group": "mcq"},
                    {"key": "MQ2", "label": "MQ2", "max": 10, "value": None, "isPending": True, "group": "mcq"},
                ],
            },
            {
                "courseCode": "24CS403",
                "courseName": "Database Management Systems",
                "category": "theory_ap",
                "hasEndSemesterExam": True,
                "eseWeight": 0.6,
                "testTotalMax": 30,
                "mcqTotalMax": 10,
                "rawMax": 50,
                "convertedMax": 40,
                "portalTestTotal": 26.0,
                "portalMcqTotal": 8.5,
                "portalRawTotal": 43.5,
                "portalConvertedTotal": 35.0,
                "hasPortalPending": False,
                "components": [
                    {"key": "T1", "label": "CA1", "max": 30, "value": 25.0, "group": "test"},
                    {"key": "T2", "label": "CA2", "max": 30, "value": 27.0, "group": "test"},
                    {"key": "T3", "label": "CA3", "max": 30, "value": 22.0, "group": "test"},
                    {"key": "AP", "label": "AP", "max": 10, "value": 9.0, "group": "assignment"},
                    {"key": "MQ1", "label": "MQ1", "max": 10, "value": 8.0, "group": "mcq"},
                    {"key": "MQ2", "label": "MQ2", "max": 10, "value": 9.0, "group": "mcq"},
                ],
            },
            {
                "courseCode": "24CS410",
                "courseName": "Systems Programming Lab",
                "category": "lab",
                "hasEndSemesterExam": True,
                "eseWeight": 0.4,
                "rawMax": 50,
                "convertedMax": 60,
                "portalRawTotal": 46.0,
                "portalConvertedTotal": 55.0,
                "hasPortalPending": False,
                "components": [
                    {"key": "IR1", "label": "IR1", "max": 25, "value": 23.0, "group": "lab_ir"},
                    {"key": "IR2", "label": "IR2", "max": 25, "value": 23.0, "group": "lab_ir"},
                ],
            },
        ],
    }

    results = {
        "studentName": DEMO_STUDENT_NAME,
        "rollNumber": DEMO_ROLL_NUMBER,
        "cgpa": 8.86,
        "totalCredits": 43,
        "semesters": [
            {
                "semesterNumber": 1,
                "label": "Semester 1",
                "examSession": "Nov 2025",
                "status": "published",
                "sgpa": 8.73,
                "gpaCredits": 22,
                "courses": [
                    {"courseCode": "24CS101", "title": "Calculus & Matrices", "credits": 4, "grade": "A+", "gradePoint": 9.0},
                    {"courseCode": "24CS102", "title": "Structured Programming", "credits": 4, "grade": "S", "gradePoint": 10.0},
                    {"courseCode": "24CS103", "title": "Digital Systems", "credits": 4, "grade": "A", "gradePoint": 8.0},
                    {"courseCode": "24CS104", "title": "Engineering Physics", "credits": 4, "grade": "A", "gradePoint": 8.0},
                    {"courseCode": "24CS105", "title": "Technical Communication", "credits": 4, "grade": "A+", "gradePoint": 9.0},
                    {"courseCode": "24CS110", "title": "Programming Lab", "credits": 2, "grade": "A", "gradePoint": 8.0},
                ],
            },
            {
                "semesterNumber": 2,
                "label": "Semester 2",
                "examSession": "Apr 2026",
                "status": "published",
                "sgpa": 9.0,
                "gpaCredits": 21,
                "courses": [
                    {"courseCode": "24CS201", "title": "Discrete Structures", "credits": 4, "grade": "A+", "gradePoint": 9.0},
                    {"courseCode": "24CS202", "title": "Data Structures", "credits": 4, "grade": "S", "gradePoint": 10.0},
                    {"courseCode": "24CS203", "title": "Computer Architecture", "credits": 4, "grade": "A", "gradePoint": 8.0},
                    {"courseCode": "24CS204", "title": "Probability & Queuing", "credits": 4, "grade": "A+", "gradePoint": 9.0},
                    {"courseCode": "24CS205", "title": "Object Oriented Design", "credits": 3, "grade": "A+", "gradePoint": 9.0},
                    {"courseCode": "24CS210", "title": "Data Structures Lab", "credits": 2, "grade": "A+", "gradePoint": 9.0},
                ],
            },
            {
                "semesterNumber": DEMO_SEMESTER_NUMBER,
                "label": DEMO_SEMESTER_LABEL,
                "examSession": "Current",
                "status": "not_published",
                "sgpa": None,
                "gpaCredits": 0,
                "courses": [],
                "enrolledCourses": [
                    {
                        "courseCode": c["code"],
                        "title": c["name"],
                        "credits": c["credits"],
                        "category": c["categoryCode"],
                        "courseOption": c["courseOption"],
                    }
                    for c in courses_list
                ],
            },
        ],
    }

    events = [
        {
            "id": 9001,
            "title": "Demo Hackathon: Systems & AI Sprint",
            "description": "Sample campus event in Demo Mode. Build a prototype in 12 hours with teammates across departments.",
            "eventDate": ev_1.isoformat(),
            "eventTime": "09:30",
            "venue": "Demo Auditorium, Main Block",
            "registrationUrl": None,
            "hasPoster": False,
            "posterUrl": None,
            "openToAll": True,
            "departments": [],
            "years": [],
            "createdAt": synced_iso,
            "updatedAt": synced_iso,
        },
        {
            "id": 9002,
            "title": "Demo Workshop: Open-Source Tooling",
            "description": "Hands-on sample workshop covering Git workflows, testing, and Linux server deployment.",
            "eventDate": ev_2.isoformat(),
            "eventTime": "14:00",
            "venue": "Lab D-102",
            "registrationUrl": None,
            "hasPoster": False,
            "posterUrl": None,
            "openToAll": False,
            "departments": [DEMO_DEPARTMENT_CODE],
            "years": [DEMO_YEAR_OF_STUDY],
            "createdAt": synced_iso,
            "updatedAt": synced_iso,
        },
    ]

    return {
        "syncedAt": synced_iso,
        "profile": profile,
        "courses": courses_payload,
        "timetable": timetable,
        "attendance": attendance,
        "holidays": holidays,
        "exams": exams,
        "seating": seating,
        "internal_marks": internal_marks,
        "results": results,
        "events": events,
    }


@dataclass
class DemoSession:
    token_hash: str
    roll_number: str
    created_at: float
    expires_at: float
    bundle: dict[str, Any]
    simulations: list[dict[str, Any]] = field(default_factory=list)
    simulation_history: list[dict[str, Any]] = field(default_factory=list)
    settings: dict[str, Any] = field(default_factory=dict)
    _history_seq: int = 0

    def replace_simulations(
        self,
        marks: list[dict[str, Any]],
        action: str = "update",
        detail: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        now_iso = _utc_now_iso()
        self.simulations = [
            {
                "date": str(m["date"]),
                "period": int(m["period"]),
                "courseCode": str(m["courseCode"]).strip().upper(),
                "status": str(m["status"]),
                "updatedAt": str(m.get("updatedAt") or now_iso),
            }
            for m in marks
        ]
        self._history_seq += 1
        self.simulation_history.insert(
            0,
            {
                "id": self._history_seq,
                "action": action,
                "detail": detail or {"count": len(self.simulations)},
                "createdAt": now_iso,
            },
        )
        self.simulation_history = self.simulation_history[:30]
        return copy.deepcopy(self.simulations)


class DemoSessionStore:
    """Thread-safe, bounded, purely in-memory store for ephemeral Demo Mode sessions."""

    def __init__(self, *, ttl_seconds: int = 12 * 3600, max_sessions: int = 200) -> None:
        self._ttl = max(300, int(ttl_seconds))
        self._max_sessions = max(10, int(max_sessions))
        self._lock = threading.Lock()
        self._sessions: dict[str, DemoSession] = {}

    def _evict_expired_locked(self, now: float) -> None:
        expired = [k for k, v in self._sessions.items() if now >= v.expires_at]
        for k in expired:
            self._sessions.pop(k, None)
        while len(self._sessions) >= self._max_sessions:
            oldest_key = min(self._sessions, key=lambda k: self._sessions[k].created_at)
            self._sessions.pop(oldest_key, None)

    def create(self) -> tuple[str, DemoSession]:
        raw_token = f"{DEMO_TOKEN_PREFIX}{secrets.token_urlsafe(32)}"
        token_hash = hash_session_token(raw_token)
        now = time.monotonic()
        sess = DemoSession(
            token_hash=token_hash,
            roll_number=DEMO_ROLL_NUMBER,
            created_at=now,
            expires_at=now + self._ttl,
            bundle=build_demo_bundle(),
        )
        with self._lock:
            self._evict_expired_locked(now)
            self._sessions[token_hash] = sess
        return raw_token, sess

    def get(self, raw_token: str | None) -> DemoSession | None:
        if not is_demo_cookie_token(raw_token):
            return None
        token_hash = hash_session_token(raw_token)  # type: ignore[arg-type]
        now = time.monotonic()
        with self._lock:
            sess = self._sessions.get(token_hash)
            if not sess:
                return None
            if now >= sess.expires_at:
                self._sessions.pop(token_hash, None)
                return None
            return sess

    def delete(self, raw_token: str | None) -> None:
        if not is_demo_cookie_token(raw_token):
            return
        token_hash = hash_session_token(raw_token)  # type: ignore[arg-type]
        with self._lock:
            self._sessions.pop(token_hash, None)
