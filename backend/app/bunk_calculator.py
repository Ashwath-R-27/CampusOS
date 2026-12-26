"""Per-subject Bunk Calculator using raw hours, timetable periods, per-subject attendance 'to' dates,
holidays, exam days, and last working day.

Rules:
- Per-subject only (no total/overall attendance percentage).
- Portal `Total Present` excludes `Exemp hr` (e.g. Total=10, Exemp=2, Absent=1 -> Present=7).
  When `exemption_counts_as_attended=True`, effective attended = Present + Exemp;
  when `exemption_counts_as_attended=False`, effective attended = Present.
- Always uses RAW hours — NEVER rounded/ceilinged portal percentages (e.g. 5/6 uses 5 and 6, not 84%).
- Classes left (R) = subject's timetable periods strictly after that subject's `attendanceTo` date
  (i.e. starting the day after `to`) up to and including the last working day, excluding weekends,
  active holidays, and exam days (CA + semester). Labs count every period.
- Last working day priority: portal first, otherwise admin setting. If neither exists, status is
  "yet_to_be_published" with message "Yet to be Published".
- Formula (target = 75%):
  Bunks possible = min(R, floor(P + R - 0.75 * (T + R)))
  where T = conducted, P = attended (raw hours), R = classes left.
- If negative: status = "cannot_reach", message clearly states below 75% with no recovery possible,
  and bestPossiblePercentage = ((P + R) / (T + R)) * 100.
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

DEFAULT_TARGET_PERCENT = 75.0


def _parse_iso_date(raw: str | None) -> date | None:
    if not raw:
        return None
    s = str(raw).strip()[:10]
    if len(s) != 10:
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def _round_pct(value: float) -> float:
    return round(value, 2)


def get_course_lock_date(course: dict[str, Any], fallback_up_to: str | None = None) -> str | None:
    """
    Returns the inclusive ISO lock cutoff date for a subject.
    Everything from `from` through `to` AND anything earlier (`<= to`) is locked;
    entries start the day after `to`.
    """
    to_dt = _parse_iso_date(course.get("attendanceTo"))
    if to_dt is not None:
        return to_dt.isoformat()
    from_dt = _parse_iso_date(course.get("attendanceFrom"))
    if from_dt is not None:
        return from_dt.isoformat()
    fb_dt = _parse_iso_date(fallback_up_to)
    return fb_dt.isoformat() if fb_dt is not None else None


def resolve_last_working_day(
    portal_last_working_day: str | None,
    admin_last_working_day: str | None,
) -> tuple[str | None, str | None]:
    """
    Returns (last_working_day_iso, source) where source is 'portal', 'admin', or None.
    Portal always takes priority over admin setting.
    """
    portal_dt = _parse_iso_date(portal_last_working_day)
    if portal_dt is not None:
        return portal_dt.isoformat(), "portal"
    admin_dt = _parse_iso_date(admin_last_working_day)
    if admin_dt is not None:
        return admin_dt.isoformat(), "admin"
    return None, None


def calculate_bunk_allowance(
    *,
    attended: int,
    conducted: int,
    classes_left: int,
    target_percent: float = DEFAULT_TARGET_PERCENT,
) -> dict[str, Any]:
    """
    Computes per-subject bunk allowance using exact Decimal arithmetic on RAW hours:
      Bunks possible = min(R, floor(P + R - (target/100) * (T + R)))
    """
    p = max(0, int(attended))
    t = max(0, int(conducted))
    r = max(0, int(classes_left))

    target_ratio = Decimal(str(target_percent)) / Decimal(100)
    current_pct = _round_pct((p / t) * 100.0) if t > 0 else 0.0
    below_target = t > 0 and (Decimal(p) < target_ratio * Decimal(t))

    total_final = t + r
    best_possible_pct = _round_pct(((p + r) / total_final) * 100.0) if total_final > 0 else 0.0

    raw_exact = Decimal(p + r) - target_ratio * Decimal(total_final)
    raw_bunks = min(r, math.floor(raw_exact))

    classes_needed = 0
    if below_target and target_ratio < Decimal(1):
        deficit = target_ratio * Decimal(t) - Decimal(p)
        denom = Decimal(1) - target_ratio
        classes_needed = max(0, math.ceil(deficit / denom))

    target_label = (
        f"{int(target_percent)}%"
        if float(target_percent).is_integer()
        else f"{target_percent}%"
    )

    if raw_bunks < 0:
        msg = (
            f"Below {target_label} — no recovery possible"
            if below_target
            else f"Cannot reach {target_label}"
        )
        return {
            "attended": p,
            "conducted": t,
            "classesLeft": r,
            "currentPercentage": current_pct,
            "belowTarget": below_target,
            "classesNeeded": classes_needed,
            "rawBunks": raw_bunks,
            "bunksPossible": None,
            "canReachTarget": False,
            "bestPossiblePercentage": best_possible_pct,
            "targetPercent": target_percent,
            "status": "cannot_reach",
            "message": msg,
        }

    return {
        "attended": p,
        "conducted": t,
        "classesLeft": r,
        "currentPercentage": current_pct,
        "belowTarget": below_target,
        "classesNeeded": classes_needed,
        "rawBunks": raw_bunks,
        "bunksPossible": raw_bunks,
        "canReachTarget": True,
        "bestPossiblePercentage": best_possible_pct,
        "targetPercent": target_percent,
        "status": "ready",
        "message": None,
    }


def count_remaining_classes_by_course(
    timetable: dict[str, Any] | None,
    *,
    after_date: str | None,
    last_working_day: str | None,
    holidays: list[dict[str, Any]] | None = None,
    exams: list[dict[str, Any]] | None = None,
) -> dict[str, int] | None:
    """
    Counts remaining scheduled periods per course code strictly AFTER `after_date`
    (starting `after_date + 1 day`) up to and including `last_working_day`,
    excluding weekends, active holidays, and exam days (CA tests + semester exams).
    Every timetable period counts (so multi-period labs count every period).
    Returns None if `after_date`, `last_working_day`, or `timetable.schedule` is missing.
    """
    start_after = _parse_iso_date(after_date)
    end_inclusive = _parse_iso_date(last_working_day)
    if start_after is None or end_inclusive is None:
        return None
    if not isinstance(timetable, dict):
        return None
    schedule = timetable.get("schedule")
    if not isinstance(schedule, list) or len(schedule) == 0:
        return None

    # Build weekday (1=Mon..5=Fri) -> list of normalized course codes (one per period slot)
    slots_by_weekday: dict[int, list[str]] = {}
    for row in schedule:
        if not isinstance(row, dict):
            continue
        day_num = row.get("day")
        raw_slots = row.get("slots")
        if not isinstance(day_num, int) or not isinstance(raw_slots, list):
            continue
        codes = [str(c).strip().upper() for c in raw_slots if c is not None and str(c).strip()]
        slots_by_weekday[day_num] = codes

    if not slots_by_weekday:
        return None

    blocked_dates: set[date] = set()
    for h in holidays or []:
        if not isinstance(h, dict):
            continue
        if h.get("isHidden") or not h.get("isHoliday", True):
            continue
        hd = _parse_iso_date(h.get("date"))
        if hd is not None:
            blocked_dates.add(hd)

    for ex in exams or []:
        if not isinstance(ex, dict):
            continue
        ed = _parse_iso_date(ex.get("date"))
        if ed is not None:
            blocked_dates.add(ed)

    counts: dict[str, int] = {}
    cur = start_after + timedelta(days=1)
    while cur <= end_inclusive:
        weekday = cur.isoweekday()  # 1=Mon..5=Fri, 6=Sat, 7=Sun
        if weekday <= 5 and cur not in blocked_dates:
            for code in slots_by_weekday.get(weekday, ()):
                counts[code] = counts.get(code, 0) + 1
        cur += timedelta(days=1)

    return counts


def compute_student_bunk_calculator(
    *,
    attendance: dict[str, Any] | None,
    timetable: dict[str, Any] | None,
    holidays: list[dict[str, Any]] | None,
    exams: list[dict[str, Any]] | None,
    portal_last_working_day: str | None,
    admin_last_working_day: str | None,
    target_percent: float = DEFAULT_TARGET_PERCENT,
    exemption_counts_as_attended: bool = True,
) -> dict[str, Any]:
    """
    Computes per-subject bunk stats for Attendance and Overview views using raw hours.
    Portal `present` excludes `exempted`:
      - With exemptions included: attended = present + exempted
      - With exemptions excluded: attended = present
    """
    resolved_lwd, lwd_source = resolve_last_working_day(
        portal_last_working_day, admin_last_working_day
    )

    courses_raw = (attendance or {}).get("courses") if isinstance(attendance, dict) else None
    global_up_to = (attendance or {}).get("lastSyncedDate") if isinstance(attendance, dict) else None
    if not isinstance(courses_raw, list) or not any(
        int(c.get("total") or 0) > 0 for c in courses_raw if isinstance(c, dict)
    ):
        return {
            "status": "not_published",
            "message": "Yet to be Published",
            "targetPercent": target_percent,
            "exemptionCountsAsAttended": exemption_counts_as_attended,
            "attendanceUpTo": None,
            "lastWorkingDay": resolved_lwd,
            "lastWorkingDaySource": lwd_source,
            "portalLastWorkingDay": _parse_iso_date(portal_last_working_day).isoformat()
            if _parse_iso_date(portal_last_working_day)
            else None,
            "adminLastWorkingDay": _parse_iso_date(admin_last_working_day).isoformat()
            if _parse_iso_date(admin_last_working_day)
            else None,
            "courses": [],
        }

    # Cache remaining counts by distinct attendanceTo date to avoid duplicate scans
    counts_cache: dict[str, dict[str, int] | None] = {}

    def _counts_for_up_to(up_to_date: str | None) -> dict[str, int] | None:
        if not up_to_date or not resolved_lwd:
            return None
        if up_to_date not in counts_cache:
            counts_cache[up_to_date] = count_remaining_classes_by_course(
                timetable,
                after_date=up_to_date,
                last_working_day=resolved_lwd,
                holidays=holidays,
                exams=exams,
            )
        return counts_cache[up_to_date]

    has_timetable = bool(
        isinstance(timetable, dict)
        and isinstance(timetable.get("schedule"), list)
        and len(timetable.get("schedule") or []) > 0
    )

    results: list[dict[str, Any]] = []
    for c in courses_raw:
        if not isinstance(c, dict):
            continue
        code = str(c.get("courseCode") or "").strip().upper()
        name = str(c.get("courseName") or code)
        total = max(0, int(c.get("total") or 0))
        present = max(0, int(c.get("present") or 0))
        exempted = max(0, int(c.get("exempted") or 0))
        absent = max(0, int(c.get("absent") or 0))
        attended = present + (exempted if exemption_counts_as_attended else 0)
        current_pct = _round_pct((attended / total) * 100.0) if total > 0 else 0.0
        course_from = (c.get("attendanceFrom") or "").strip() or None
        course_up_to = get_course_lock_date(c, global_up_to)

        counts_map = _counts_for_up_to(course_up_to)
        if counts_map is None:
            below_target = total > 0 and (
                Decimal(attended) < (Decimal(str(target_percent)) / Decimal(100)) * Decimal(total)
            )
            results.append(
                {
                    "courseCode": code,
                    "courseName": name,
                    "conducted": total,
                    "attended": attended,
                    "present": present,
                    "exempted": exempted,
                    "absent": absent,
                    "attendanceFrom": course_from,
                    "attendanceUpTo": course_up_to,
                    "currentPercentage": current_pct,
                    "belowTarget": below_target,
                    "classesNeeded": None,
                    "classesLeft": None,
                    "rawBunks": None,
                    "bunksPossible": None,
                    "bunksWithoutExemption": None,
                    "bunksWithExemption": None,
                    "canReachTarget": None,
                    "bestPossiblePercentage": None,
                    "targetPercent": target_percent,
                    "status": "yet_to_be_published",
                    "message": "Yet to be Published",
                }
            )
            continue

        classes_left = counts_map.get(code, 0)
        calc = calculate_bunk_allowance(
            attended=attended,
            conducted=total,
            classes_left=classes_left,
            target_percent=target_percent,
        )
        calc_regular = calculate_bunk_allowance(
            attended=present,
            conducted=total,
            classes_left=classes_left,
            target_percent=target_percent,
        )
        calc_with_exemp = calculate_bunk_allowance(
            attended=present + exempted,
            conducted=total,
            classes_left=classes_left,
            target_percent=target_percent,
        )
        results.append(
            {
                "courseCode": code,
                "courseName": name,
                "conducted": total,
                "attended": attended,
                "present": present,
                "exempted": exempted,
                "absent": absent,
                "attendanceFrom": course_from,
                "attendanceUpTo": course_up_to,
                "bunksWithoutExemption": calc_regular["bunksPossible"],
                "bunksWithExemption": calc_with_exemp["bunksPossible"],
                **calc,
            }
        )

    any_ready = any(r["status"] in ("ready", "cannot_reach") for r in results)
    overall_status = "ready" if (resolved_lwd and has_timetable and any_ready) else "yet_to_be_published"
    return {
        "status": overall_status,
        "message": None if overall_status == "ready" else "Yet to be Published",
        "targetPercent": target_percent,
        "exemptionCountsAsAttended": exemption_counts_as_attended,
        "attendanceUpTo": global_up_to or None,
        "lastWorkingDay": resolved_lwd,
        "lastWorkingDaySource": lwd_source,
        "portalLastWorkingDay": _parse_iso_date(portal_last_working_day).isoformat()
        if _parse_iso_date(portal_last_working_day)
        else None,
        "adminLastWorkingDay": _parse_iso_date(admin_last_working_day).isoformat()
        if _parse_iso_date(admin_last_working_day)
        else None,
        "courses": results,
    }
