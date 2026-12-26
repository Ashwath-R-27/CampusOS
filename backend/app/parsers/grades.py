"""Parser for Semester Grades & CGPA from studzone2 (AttWfStudCourseSelection.aspx & FrmEpsStudResult.aspx)."""

from __future__ import annotations

import re
from typing import Any

from bs4 import BeautifulSoup

from app.parsers.common import (
    PSG_2025_GRADE_POINTS,
    clean_ws,
    make_result,
    parse_optional_int,
    round_half_up,
)


def _grade_points(grade: str) -> float:
    return PSG_2025_GRADE_POINTS.get(grade.strip().upper(), 0.0)


def _format_exam_session(raw: str) -> str:
    s = clean_ws(raw)
    if not s:
        return ""
    return " ".join(part.title() if part.isalpha() else part for part in s.split())


def parse_course_selection_grades(html: str, fallback_roll: str = "") -> dict[str, Any]:
    """
    Parses /studzone2/AttWfStudCourseSelection.aspx:
    - `table#PDGCourse`: Details of Courses Completed (all published semesters)
    - `table#Prettydatagrid3`: Details of Courses Currently Studying (unpublished current semester)
    """
    soup = BeautifulSoup(html, "lxml")

    # Student metadata from header labels if present
    roll_el = soup.find(id="LblRollnotxt") or soup.find(id="Title1_LblStaffName")
    roll_text = clean_ws(roll_el.get_text(" ", strip=True)) if roll_el else ""
    student_name = ""
    roll_number = fallback_roll.strip().upper()
    if "(" in roll_text and ")" in roll_text:
        name_part, paren_part = roll_text.rsplit("(", 1)
        student_name = clean_ws(name_part)
        parsed_roll = clean_ws(paren_part.rstrip(")")).upper()
        if parsed_roll:
            roll_number = parsed_roll

    by_sem: dict[int, dict[str, Any]] = {}

    completed_tbl = soup.find("table", id="PDGCourse")
    if completed_tbl:
        for tr in completed_tbl.find_all("tr")[1:]:
            cells = [clean_ws(c.get_text(" ", strip=True)) for c in tr.find_all(["td", "th"])]
            if len(cells) < 9:
                continue
            code = cells[1].upper()
            title_raw = cells[2]
            category = cells[3]
            sem_no = parse_optional_int(cells[4])
            option = cells[5]
            grade = cells[6].upper()
            credits = parse_optional_int(cells[7]) or 0
            passing_ym = _format_exam_session(cells[8])

            if not code or sem_no is None:
                continue

            sem_bucket = by_sem.setdefault(
                sem_no,
                {
                    "semesterNumber": sem_no,
                    "label": f"Semester {sem_no}",
                    "examSession": passing_ym or f"Semester {sem_no}",
                    "status": "published",
                    "courses": [],
                },
            )
            if passing_ym and sem_bucket["examSession"].startswith("Semester "):
                sem_bucket["examSession"] = passing_ym

            sem_bucket["courses"].append(
                {
                    "courseCode": code,
                    "title": title_raw.title() if title_raw.isupper() else title_raw,
                    "category": category,
                    "courseOption": option,
                    "credits": credits,
                    "grade": grade,
                    "gradePoint": _grade_points(grade),
                    "passingSession": passing_ym,
                }
            )

    # Also detect currently studying semester(s) from #Prettydatagrid3
    current_courses_by_sem: dict[int, list[dict[str, Any]]] = {}
    current_tbl = soup.find("table", id="Prettydatagrid3")
    if current_tbl:
        for tr in current_tbl.find_all("tr")[1:]:
            cells = [clean_ws(c.get_text(" ", strip=True)) for c in tr.find_all(["td", "th"])]
            if len(cells) < 7:
                continue
            code = cells[1].upper()
            title_raw = cells[2]
            category = cells[3]
            sem_no = parse_optional_int(cells[4])
            option = cells[5]
            credits = parse_optional_int(cells[6]) or 0
            if not code or sem_no is None:
                continue
            current_courses_by_sem.setdefault(sem_no, []).append(
                {
                    "courseCode": code,
                    "title": title_raw.title() if title_raw.isupper() else title_raw,
                    "category": category,
                    "courseOption": option,
                    "credits": credits,
                }
            )

    for sem_no, curr_courses in current_courses_by_sem.items():
        if sem_no not in by_sem:
            by_sem[sem_no] = {
                "semesterNumber": sem_no,
                "label": f"Semester {sem_no}",
                "examSession": "Current Semester",
                "status": "not_published",
                "courses": [],
                "enrolledCourses": curr_courses,
            }
        else:
            by_sem[sem_no]["enrolledCourses"] = curr_courses

    semesters = sorted(by_sem.values(), key=lambda s: s["semesterNumber"])
    return {
        "studentName": student_name,
        "rollNumber": roll_number,
        "semesters": semesters,
    }


def parse_provisional_exam_result(html: str) -> dict[str, Any]:
    """
    Parses /studzone2/FrmEpsStudResult.aspx (`table#DgResult`).
    Columns: Sem/Trim | Course | Title | Credit Point | Mark | Result
    Mark looks like '9   A+' or '10   S' or 'Completed'.
    """
    soup = BeautifulSoup(html, "lxml")
    name_el = soup.find(id="Label5")
    roll_el = soup.find(id="Label8")
    table = soup.find("table", id="DgResult")

    by_sem: dict[int, list[dict[str, Any]]] = {}
    if table:
        current_sem: int | None = None
        for tr in table.find_all("tr")[1:]:
            cells = [clean_ws(c.get_text(" ", strip=True)) for c in tr.find_all(["td", "th"])]
            if len(cells) < 6:
                continue
            if cells[0].isdigit():
                current_sem = int(cells[0])
            code = cells[1].upper()
            title_raw = cells[2]
            credits = parse_optional_int(cells[3]) or 0
            mark_raw = cells[4]
            result_str = cells[5]
            if not code or current_sem is None:
                continue

            grade = ""
            m_grade = re.search(r"\b(A\+|B\+|C\+|S|A|B|C|U|SA|WC)\b", mark_raw.upper())
            if m_grade:
                grade = m_grade.group(1)
            elif "COMPLETED" in mark_raw.upper():
                grade = "C"

            if not grade:
                continue

            by_sem.setdefault(current_sem, []).append(
                {
                    "courseCode": code,
                    "title": title_raw.title() if title_raw.isupper() else title_raw,
                    "credits": credits,
                    "grade": grade,
                    "gradePoint": _grade_points(grade),
                    "result": result_str,
                }
            )

    semesters = [
        {
            "semesterNumber": sem_no,
            "label": f"Semester {sem_no}",
            "examSession": "Provisional Result",
            "status": "published",
            "courses": courses,
        }
        for sem_no, courses in sorted(by_sem.items())
    ]

    return {
        "studentName": clean_ws(name_el.get_text(" ", strip=True)) if name_el else "",
        "rollNumber": clean_ws(roll_el.get_text(" ", strip=True)).upper() if roll_el else "",
        "semesters": semesters,
    }


def merge_semester_grades(
    course_selection: dict[str, Any] | None,
    provisional: dict[str, Any] | None,
    fallback_roll: str = "",
) -> dict[str, Any]:
    """
    Combines AttWfStudCourseSelection.aspx (all completed semesters + current enrolled)
    with FrmEpsStudResult.aspx (latest provisional semester if not yet in completed list).
    """
    cs = course_selection or {"studentName": "", "rollNumber": fallback_roll, "semesters": []}
    prov = provisional or {"studentName": "", "rollNumber": "", "semesters": []}

    by_sem: dict[int, dict[str, Any]] = {
        s["semesterNumber"]: dict(s) for s in cs.get("semesters", [])
    }

    for ps in prov.get("semesters", []):
        sem_no = ps["semesterNumber"]
        if sem_no not in by_sem or by_sem[sem_no]["status"] != "published":
            existing_enrolled = by_sem.get(sem_no, {}).get("enrolledCourses")
            merged = dict(ps)
            if existing_enrolled:
                merged["enrolledCourses"] = existing_enrolled
            by_sem[sem_no] = merged

    semesters = sorted(by_sem.values(), key=lambda s: s["semesterNumber"])

    # Compute summary SGPA/CGPA (ignoring 0-credit courses) for backend verification
    total_weighted = 0.0
    total_credits = 0
    for sem in semesters:
        if sem["status"] != "published":
            continue
        sem_w = sum(c["credits"] * c["gradePoint"] for c in sem["courses"] if c["credits"] > 0)
        sem_c = sum(c["credits"] for c in sem["courses"] if c["credits"] > 0)
        sem["sgpa"] = round_half_up(sem_w / sem_c, 2) if sem_c > 0 else None
        sem["gpaCredits"] = sem_c
        total_weighted += sem_w
        total_credits += sem_c

    cgpa = round_half_up(total_weighted / total_credits, 2) if total_credits > 0 else None

    payload = {
        "studentName": cs.get("studentName") or prov.get("studentName") or "",
        "rollNumber": (cs.get("rollNumber") or prov.get("rollNumber") or fallback_roll).upper(),
        "cgpa": cgpa,
        "totalCredits": total_credits,
        "semesters": semesters,
    }
    return make_result(
        "ready" if semesters else "not_published",
        payload,
        None if semesters else "Semester grades are not yet published on the portal.",
    )
