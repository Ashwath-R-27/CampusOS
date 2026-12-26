"""Parser for PSG Tech Academic Schedule (https://academicschedule.psgtech.ac.in/api/calendar/)."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from app.holidays_service import classify_holiday_effect, normalize_holiday_name
from app.parsers.common import clean_ws, make_result

IST = timezone(timedelta(hours=5, minutes=30))

YEAR_LABELS: dict[int, tuple[str, ...]] = {
    1: ("first year", "1st year", "i year"),
    2: ("second year", "2nd year", "ii year"),
    3: ("third year", "3rd year", "iii year"),
    4: ("fourth year", "4th year", "iv year", "final year"),
    5: ("fifth year", "5th year", "v year"),
}


def utc_iso_to_ist_date(raw: str | None) -> str | None:
    """
    Converts ISO timestamps from academicschedule.psgtech.ac.in (e.g. '2026-12-24T18:30:00.000Z')
    into IST local YYYY-MM-DD ('2026-12-25').
    """
    if not raw:
        return None
    s = raw.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return s
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt.astimezone(IST).strftime("%Y-%m-%d")
    except ValueError:
        return None


def detect_festival_theme(name: str) -> str | None:
    effect = classify_holiday_effect(name)
    return effect if effect != "none" else None


def _normalize_holiday_name(name: str) -> str:
    return normalize_holiday_name(clean_ws(name))


def select_matching_planner(
    calendars: list[dict[str, Any]],
    semester_number: int | None,
    programme: str = "",
    reference_date: str | None = None,
) -> dict[str, Any] | None:
    """
    Selects the best matching published academic planner for the student's year of study,
    programme (BE/BTech vs ME/MTech/MCA/BSc/MSc), and semester parity (odd/even).
    """
    published: list[dict[str, Any]] = []
    for cal in calendars:
        for p in cal.get("planner") or []:
            if not p.get("isPublished"):
                continue
            start_d = utc_iso_to_ist_date(p.get("startDate"))
            last_d = utc_iso_to_ist_date(p.get("lastDate"))
            if not start_d or not last_d:
                continue
            published.append(
                {
                    "id": p.get("id"),
                    "name": clean_ws(p.get("name")),
                    "calendarYear": p.get("calendarYear") or cal.get("year"),
                    "startDate": start_d,
                    "lastDate": last_d,
                    "totalWorkingDays": p.get("totalWorkingDays"),
                }
            )

    if not published:
        return None

    ref = reference_date or datetime.now(IST).strftime("%Y-%m-%d")
    year_of_study = ((semester_number + 1) // 2) if semester_number and semester_number > 0 else None
    is_odd = (semester_number % 2 == 1) if semester_number and semester_number > 0 else None
    prog_low = programme.lower()
    wants_be = any(k in prog_low for k in ("b.e", "be ", "b.tech", "btech", "computer science", "engineering")) or not prog_low

    def score(p: dict[str, Any]) -> tuple[int, str]:
        name_low = p["name"].lower()
        pts = 0

        if wants_be:
            if "be" in name_low or "b.e" in name_low or "btech" in name_low or "b.tech" in name_low:
                pts += 20
            if "sandwich" in name_low and "reg" not in name_low and "regular" not in name_low:
                pts -= 12
            if "sw" in name_low and "reg" not in name_low and "regular" not in name_low:
                pts -= 10

        if year_of_study and year_of_study in YEAR_LABELS:
            if any(lbl in name_low for lbl in YEAR_LABELS[year_of_study]):
                pts += 40

        # Match semester parity via start month: Odd semesters start Jun-Sep, Even semesters start Dec-Feb
        start_month = int(p["startDate"].split("-")[1])
        if is_odd is True and start_month in (6, 7, 8, 9):
            pts += 25
        elif is_odd is False and start_month in (12, 1, 2):
            pts += 25

        # Prefer planner covering or closest to reference date
        if p["startDate"] <= ref <= p["lastDate"]:
            pts += 30
        else:
            # Prefer same/most recent academic year
            try:
                ref_dt = datetime.strptime(ref, "%Y-%m-%d")
                end_dt = datetime.strptime(p["lastDate"], "%Y-%m-%d")
                diff_days = abs((ref_dt - end_dt).days)
                if diff_days <= 45:
                    pts += 18
                elif diff_days <= 160:
                    pts += 8
            except ValueError:
                pass

        return (pts, p["lastDate"])

    published.sort(key=score, reverse=True)
    return published[0]


def parse_academic_schedule(
    calendars: list[dict[str, Any]],
    semester_number: int | None = None,
    programme: str = "",
    configured_last_working_day: str | None = None,
    reference_date: str | None = None,
) -> dict[str, Any]:
    """
    Parses https://academicschedule.psgtech.ac.in/api/calendar/ JSON into holidays
    (with IST dates + festival theme tags) and matched planner's lastWorkingDay.
    """
    if not calendars:
        return build_calendar_metadata(configured_last_working_day=configured_last_working_day)

    # Sort calendars descending by year and collect recent/upcoming holidays (latest 2 academic years)
    sorted_cals = sorted(calendars, key=lambda c: int(c.get("year") or 0), reverse=True)
    relevant_cals = sorted_cals[:2]

    seen_holidays: dict[str, dict[str, Any]] = {}
    for cal in relevant_cals:
        for h in cal.get("holidays") or []:
            date_iso = utc_iso_to_ist_date(h.get("date"))
            raw_name = clean_ws(h.get("name"))
            if not date_iso or not raw_name:
                continue
            pretty_name = _normalize_holiday_name(raw_name)
            theme = detect_festival_theme(pretty_name)
            entry: dict[str, Any] = {
                "date": date_iso,
                "name": pretty_name,
                "isHoliday": True,
                "hasDecoration": theme is not None,
                "isTentative": False,
                "source": "portal",
                "note": "PSG Tech Academic Schedule",
            }
            if theme:
                entry["festivalTheme"] = theme
            seen_holidays[date_iso] = entry

    holidays = sorted(seen_holidays.values(), key=lambda x: x["date"])

    matched_planner = select_matching_planner(
        relevant_cals,
        semester_number=semester_number,
        programme=programme,
        reference_date=reference_date,
    )

    portal_last_working_day = matched_planner["lastDate"] if matched_planner else None
    effective_last_working_day = portal_last_working_day or configured_last_working_day

    payload = {
        "source": "https://academicschedule.psgtech.ac.in/",
        "portalProvidesHolidays": len(holidays) > 0,
        "portalProvidesLastWorkingDay": portal_last_working_day is not None,
        "portalLastWorkingDay": portal_last_working_day,
        "lastWorkingDay": effective_last_working_day,
        "matchedPlanner": matched_planner,
        "holidays": holidays,
    }
    return make_result("ready" if (holidays or portal_last_working_day) else "not_published", payload)


def build_calendar_metadata(
    configured_last_working_day: str | None = None,
    configured_holidays: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Fallback when academicschedule.psgtech.ac.in is unreachable."""
    holidays = list(configured_holidays or [])
    payload = {
        "source": "https://academicschedule.psgtech.ac.in/",
        "portalProvidesHolidays": False,
        "portalProvidesLastWorkingDay": False,
        "portalLastWorkingDay": None,
        "lastWorkingDay": configured_last_working_day or None,
        "matchedPlanner": None,
        "holidays": holidays,
    }
    return make_result(
        "not_published",
        payload,
        "Academic schedule could not be loaded. You can configure the last working day in Settings.",
    )
