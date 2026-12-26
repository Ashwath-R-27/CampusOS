"""Parser for weekly timetable from studzone1 (/Attendance/TimeTable)."""

from __future__ import annotations

import re
from typing import Any

from bs4 import BeautifulSoup

from app.parsers.common import clean_ws, extract_studzone1_student_header, make_result

DAY_MAP: dict[str, tuple[int, str, str]] = {
    "monday": (1, "Monday", "Mon"),
    "tuesday": (2, "Tuesday", "Tue"),
    "wednesday": (3, "Wednesday", "Wed"),
    "thursday": (4, "Thursday", "Thu"),
    "friday": (5, "Friday", "Fri"),
}


def _to_24h(time_str: str) -> str:
    """Converts PSG timetable time strings like '8.30' or '1.40' to 24h 'HH:MM'."""
    parts = re.split(r"[:.]", time_str.strip())
    if len(parts) < 2:
        return "00:00"
    hour = int(parts[0])
    minute = int(parts[1])
    # PSG Tech timetable runs 8:30 AM to 5:10 PM without AM/PM suffix
    if 1 <= hour <= 7:
        hour += 12
    return f"{hour:02d}:{minute:02d}"


def _parse_time_range(raw: str) -> tuple[str, str, str]:
    cleaned = clean_ws(raw)
    m = re.match(r"(\d{1,2}[.:]\d{2})\s*[-–]\s*(\d{1,2}[.:]\d{2})", cleaned)
    if not m:
        return "00:00", "00:00", cleaned
    start_raw, end_raw = m.group(1), m.group(2)
    start_24 = _to_24h(start_raw)
    end_24 = _to_24h(end_raw)
    display = f"{start_raw.replace('.', ':')} – {end_raw.replace('.', ':')}"
    return start_24, end_24, display


def _short_course_name(full_name: str, code: str) -> str:
    if not full_name:
        return code
    t = full_name.title() if full_name.isupper() else full_name
    replacements = {
        "Computer Organization And Architecture": "COA",
        "Object Oriented Programming Laboratory": "OOP Lab",
        "Data Structures Laboratory": "DS Lab",
        "Engineering Economics": "Engg. Economics",
        "Environmental Science": "Env. Science",
        "Activity Point Programme": "Activity Points",
        "Tutor Ward Meeting": "Tutor Ward",
    }
    if t in replacements:
        return replacements[t]
    return t if len(t) <= 24 else t[:22].rstrip() + "…"


def parse_weekly_timetable(
    html: str,
    credits_by_code: dict[str, int] | None = None,
) -> dict[str, Any]:
    """
    Parses `table.timetable-table` from /studzone/Attendance/TimeTable,
    properly expanding `colspan` for multi-period labs and blocks.
    """
    soup = BeautifulSoup(html, "lxml")
    header = extract_studzone1_student_header(soup)
    credits_by_code = credits_by_code or {}

    sem_no = header.get("sem no") or ""
    semester_label = f"Semester {sem_no}" if sem_no else "Current Semester"

    table = soup.select_one("table.timetable-table")
    if not table:
        return make_result(
            "not_published",
            {"semesterLabel": semester_label, "periods": [], "courses": {}, "schedule": []},
            "Yet to be Published",
        )

    thead_rows = table.select("thead tr")
    period_numbers: list[int] = []
    time_ranges: list[str] = []
    if len(thead_rows) >= 1:
        for th in thead_rows[0].find_all(["th", "td"])[1:]:
            txt = clean_ws(th.get_text(" ", strip=True))
            if txt.isdigit():
                period_numbers.append(int(txt))
    if len(thead_rows) >= 2:
        for td in thead_rows[1].find_all(["td", "th"])[1:]:
            time_ranges.append(clean_ws(td.get_text(" ", strip=True)))

    num_periods = max(len(period_numbers), len(time_ranges), 8)
    periods: list[dict[str, Any]] = []
    for i in range(num_periods):
        p_num = period_numbers[i] if i < len(period_numbers) else i + 1
        t_raw = time_ranges[i] if i < len(time_ranges) else ""
        start_24, end_24, display = _parse_time_range(t_raw)
        periods.append(
            {
                "period": p_num,
                "label": f"P{p_num}",
                "startTime": start_24,
                "endTime": end_24,
                "displayRange": display,
            }
        )

    courses: dict[str, dict[str, Any]] = {}
    schedule: list[dict[str, Any]] = []

    for tr in table.select("tbody tr"):
        day_cell = tr.find(["th", "td"])
        if not day_cell:
            continue
        day_key = clean_ws(day_cell.get_text(" ", strip=True)).lower()
        if day_key not in DAY_MAP:
            continue
        day_num, day_name, short_name = DAY_MAP[day_key]

        slots: list[str | None] = []
        for td in tr.find_all("td"):
            try:
                span = max(1, int(td.get("colspan") or 1))
            except ValueError:
                span = 1

            wrapper = td.select_one(".tooltip-wrapper")
            raw_text = clean_ws(td.get_text(" ", strip=True))
            if not wrapper and raw_text in ("", "-", "—"):
                slots.extend([None] * span)
                continue

            code_el = wrapper.find("b") if wrapper else td.find("b")
            title_el = wrapper.select_one(".tooltip-text") if wrapper else None
            code = clean_ws(code_el.get_text(" ", strip=True)).upper() if code_el else ""
            title_raw = clean_ws(title_el.get_text(" ", strip=True)) if title_el else ""

            if not code:
                slots.extend([None] * span)
                continue

            slots.extend([code] * span)

            if code not in courses:
                upper_title = title_raw.upper()
                is_mentoring = code == "TWM" or "TUTOR WARD" in upper_title
                is_lab = "LABORATORY" in upper_title or " LAB" in upper_title or span >= 3
                is_ca_only = "ENVIRONMENTAL" in upper_title or "ACTIVITY POINT" in upper_title
                kind = (
                    "mentoring"
                    if is_mentoring
                    else "lab"
                    if is_lab
                    else "ca_only"
                    if is_ca_only
                    else "theory"
                )
                pretty_name = title_raw.title() if title_raw.isupper() else (title_raw or code)
                courses[code] = {
                    "code": code,
                    "name": pretty_name,
                    "shortName": _short_course_name(title_raw, code),
                    "kind": kind,
                    "credits": credits_by_code.get(code, 0),
                    "tracksAttendance": not is_mentoring,
                }

        # Normalize to exact period count
        if len(slots) < num_periods:
            slots.extend([None] * (num_periods - len(slots)))
        else:
            slots = slots[:num_periods]

        schedule.append(
            {
                "day": day_num,
                "dayName": day_name,
                "shortName": short_name,
                "slots": slots,
            }
        )

    schedule.sort(key=lambda d: d["day"])
    payload = {
        "semesterLabel": semester_label,
        "periods": periods,
        "courses": courses,
        "schedule": schedule,
    }
    return make_result(
        "ready" if schedule else "not_published",
        payload,
        None if schedule else "Yet to be Published",
    )
