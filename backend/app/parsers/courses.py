"""Parser for enrolled courses & credits from studzone2 (AttWfStudCourseSelection) and studzone1 (courseplan)."""

from __future__ import annotations

from typing import Any

from bs4 import BeautifulSoup

from app.parsers.common import clean_ws, make_result, parse_optional_int


def _classify_course_kind(code: str, title: str, category: str) -> str:
    t = title.upper()
    cat = category.upper()
    if "LABORATORY" in t or " LAB" in t or "PRACTICES" in t or "SKILLS" in t and "COMMUNICATION" in t:
        return "lab"
    if cat == "MC" or "ENVIRONMENTAL" in t or "ACTIVITY POINT" in t or "HERITAGE" in t:
        return "ca_only"
    if code.upper() == "TWM" or "TUTOR WARD" in t:
        return "mentoring"
    return "theory"


def parse_course_selection_current(html: str) -> dict[str, Any]:
    """
    Parses `table#Prettydatagrid3` ("Details of Courses Currently Studying") from
    /studzone2/AttWfStudCourseSelection.aspx.
    Columns: S.No | COURSE CODE | COURSE TITLE | CATEGORY | COURSE SEM | COURSE OPTION | CREDITS
    """
    soup = BeautifulSoup(html, "lxml")
    table = soup.find("table", id="Prettydatagrid3")
    courses: list[dict[str, Any]] = []

    if table:
        rows = table.find_all("tr")
        for tr in rows[1:]:
            cells = [clean_ws(c.get_text(" ", strip=True)) for c in tr.find_all(["td", "th"])]
            if len(cells) < 7:
                continue
            code = cells[1].upper()
            title = cells[2]
            category = cells[3]
            sem_no = parse_optional_int(cells[4])
            option = cells[5]
            credits = parse_optional_int(cells[6]) or 0
            if not code:
                continue
            courses.append(
                {
                    "code": code,
                    "name": title.title() if title.isupper() else title,
                    "rawTitle": title,
                    "categoryCode": category,
                    "semester": sem_no,
                    "courseOption": option,
                    "credits": credits,
                    "kind": _classify_course_kind(code, title, category),
                    "hasCoursePlanPdf": False,
                    "coursePlanStatus": "missing",
                }
            )

    tot_el = soup.find(id="lbl_credit_reg")
    total_registered = (
        parse_optional_int(tot_el.get_text(" ", strip=True))
        if tot_el
        else sum(c["credits"] for c in courses)
    )

    return {
        "courses": courses,
        "totalCreditsRegistered": total_registered or sum(c["credits"] for c in courses),
    }


def parse_courseplan_courses(html: str) -> list[dict[str, Any]]:
    """
    Parses `.courseplan-card` items from /studzone/Attendance/courseplan.
    Note: A form/button on the portal page is NOT proof that a PDF has been uploaded;
    actual PDF availability must be verified against the report endpoint during sync.
    """
    soup = BeautifulSoup(html, "lxml")
    items: list[dict[str, Any]] = []
    for card in soup.select(".courseplan-card"):
        code_el = card.select_one(".coursecode")
        name_el = card.select_one(".coursename")
        form_el = card.select_one("form[action*='Reports']") or card.select_one("form")
        code = clean_ws(code_el.get_text(" ", strip=True)).upper() if code_el else ""
        title = clean_ws(name_el.get_text(" ", strip=True)) if name_el else ""
        if not code:
            continue

        form_action = ""
        form_data: dict[str, str] = {}
        if form_el is not None:
            form_action = (form_el.get("action") or "").strip()
            for inp in form_el.find_all("input"):
                inp_name = (inp.get("name") or "").strip()
                if inp_name:
                    form_data[inp_name] = (inp.get("value") or "").strip()
            if "coursecode" not in form_data:
                form_data["coursecode"] = code

        items.append(
            {
                "code": code,
                "name": title.title() if title.isupper() else title,
                "rawTitle": title,
                "hasCoursePlanForm": form_el is not None,
                "coursePlanFormAction": form_action,
                "coursePlanFormData": form_data,
                "hasCoursePlanPdf": False,
                "coursePlanStatus": "missing",
            }
        )
    return items


def merge_courses(
    sz2_current: dict[str, Any] | None,
    sz1_courseplan: list[dict[str, Any]] | None,
    *,
    pdf_statuses: dict[str, str] | None = None,
    courseplan_check_error: bool = False,
) -> dict[str, Any]:
    """
    Merges current enrolled courses (with credits/category) with studzone1 courseplan metadata
    and verified per-course PDF check statuses ('available' | 'missing' | 'check_failed').
    """
    sz2_current = sz2_current or {"courses": [], "totalCreditsRegistered": 0}
    sz1_courseplan = sz1_courseplan or []
    verified_statuses = pdf_statuses or {}

    by_code: dict[str, dict[str, Any]] = {}
    for c in sz2_current.get("courses", []):
        entry = dict(c)
        entry["hasCoursePlanPdf"] = False
        entry["coursePlanStatus"] = "check_failed" if courseplan_check_error else "missing"
        by_code[c["code"]] = entry

    for cp in sz1_courseplan:
        code = cp["code"]
        if code in by_code:
            if not by_code[code].get("name"):
                by_code[code]["name"] = cp["name"]
        else:
            by_code[code] = {
                "code": code,
                "name": cp["name"],
                "rawTitle": cp.get("rawTitle", cp["name"]),
                "categoryCode": "",
                "semester": None,
                "courseOption": "",
                "credits": 0,
                "kind": _classify_course_kind(code, cp.get("rawTitle", ""), ""),
                "hasCoursePlanPdf": False,
                "coursePlanStatus": "check_failed" if courseplan_check_error else "missing",
            }

    for code, entry in by_code.items():
        if courseplan_check_error and code not in verified_statuses:
            status = "check_failed"
        else:
            raw_status = verified_statuses.get(code, "missing")
            status = (
                raw_status
                if raw_status in ("available", "missing", "check_failed")
                else "missing"
            )
        entry["coursePlanStatus"] = status
        entry["hasCoursePlanPdf"] = status == "available"

    courses = sorted(by_code.values(), key=lambda x: x["code"])
    total_credits = sum(int(c.get("credits") or 0) for c in courses)
    payload = {
        "totalCredits": total_credits,
        "courseCount": len(courses),
        "courses": courses,
    }
    return make_result(
        "ready" if courses else "not_published",
        payload,
        None if courses else "No enrolled courses published on the portal.",
    )
