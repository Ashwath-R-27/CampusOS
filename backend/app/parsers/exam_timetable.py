"""Parser for Semester Exam Timetable from studzone2 (/studzone2/FrmEpsTimetable.aspx)."""

from __future__ import annotations

import re
from typing import Any

from bs4 import BeautifulSoup

from app.parsers.common import clean_ws, make_result, parse_portal_date

_TIME_RANGE_PATTERN = (
    r"(\d{1,2})[.:](\d{2})\s*(AM|PM|NOON)?\s*(?:to|[-–—])\s*(\d{1,2})[.:](\d{2})\s*(AM|PM|NOON)?"
)
_DATE_EXTRACT_RE = re.compile(r"\b(\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{1,2}[/-][A-Za-z]{3}[/-]\d{2,4})\b")


def _to_24h(hour: int, minute: int, meridiem: str | None, *, default_pm: bool) -> tuple[int, int, str]:
    """Converts a portal 12-hour clock reading (supporting AM/PM/NOON) to (24h, min, 'AM'|'PM')."""
    mer = (meridiem or "").strip().upper()
    if mer == "NOON":
        h24 = 12 if hour == 12 else (hour + 12 if hour < 12 else hour)
        return h24, minute, "PM"
    if mer == "AM":
        h24 = 0 if hour == 12 else hour
        return h24, minute, "AM"
    if mer == "PM":
        h24 = hour + 12 if hour < 12 else hour
        return h24, minute, "PM"
    # Fallback when meridiem omitted
    if default_pm and hour < 12:
        return hour + 12, minute, "PM"
    return hour, minute, ("PM" if hour >= 12 else "AM")


def _format_display_range(
    h1: int, m1: int, mer1: str, h2: int, m2: int, mer2: str
) -> str:
    h1_12 = 12 if h1 % 12 == 0 else h1 % 12
    h2_12 = 12 if h2 % 12 == 0 else h2 % 12
    if mer1 == mer2:
        return f"{h1_12}:{m1:02d} – {h2_12}:{m2:02d} {mer2}"
    return f"{h1_12}:{m1:02d} {mer1} – {h2_12}:{m2:02d} {mer2}"


def _parse_timing_legend(note_text: str) -> dict[str, tuple[str, str, str]]:
    """
    Parses `#lblnote5` (or fallback page timing legend):
    'Exam Timing : FORENOON : 08.55 AM to 12.05 NOON , AFTERNOON : 01.55 PM to 05.05 PM.'
    """
    defaults = {
        "FN": ("08:55", "12:05", "8:55 AM – 12:05 PM"),
        "AN": ("13:55", "17:05", "1:55 – 5:05 PM"),
    }
    if not note_text:
        return defaults

    fn_m = re.search(rf"FORENOON\s*[:\-]?\s*{_TIME_RANGE_PATTERN}", note_text, re.I)
    if fn_m:
        h1, m1, mer1_raw, h2, m2, mer2_raw = (
            int(fn_m.group(1)),
            int(fn_m.group(2)),
            fn_m.group(3),
            int(fn_m.group(4)),
            int(fn_m.group(5)),
            fn_m.group(6),
        )
        s_h, s_m, s_mer = _to_24h(h1, m1, mer1_raw or "AM", default_pm=False)
        e_h, e_m, e_mer = _to_24h(h2, m2, mer2_raw or ("NOON" if h2 == 12 else "PM"), default_pm=(h2 <= 6))
        defaults["FN"] = (
            f"{s_h:02d}:{s_m:02d}",
            f"{e_h:02d}:{e_m:02d}",
            _format_display_range(s_h, s_m, s_mer, e_h, e_m, e_mer),
        )

    an_m = re.search(rf"AFTERNOON\s*[:\-]?\s*{_TIME_RANGE_PATTERN}", note_text, re.I)
    if an_m:
        h1, m1, mer1_raw, h2, m2, mer2_raw = (
            int(an_m.group(1)),
            int(an_m.group(2)),
            an_m.group(3),
            int(an_m.group(4)),
            int(an_m.group(5)),
            an_m.group(6),
        )
        s_h, s_m, s_mer = _to_24h(h1, m1, mer1_raw or "PM", default_pm=True)
        e_h, e_m, e_mer = _to_24h(h2, m2, mer2_raw or "PM", default_pm=True)
        defaults["AN"] = (
            f"{s_h:02d}:{s_m:02d}",
            f"{e_h:02d}:{e_m:02d}",
            _format_display_range(s_h, s_m, s_mer, e_h, e_m, e_mer),
        )
    return defaults


def _find_timing_text(soup: BeautifulSoup) -> str:
    for el_id in ("lblnote5", "lblnote6", "lblnote4"):
        el = soup.find(id=re.compile(rf"^{el_id}$", re.I))
        if el:
            txt = clean_ws(el.get_text(" ", strip=True))
            if txt and ("forenoon" in txt.lower() or "afternoon" in txt.lower()):
                return txt
    full = clean_ws(soup.get_text(" ", strip=True))
    if "forenoon" in full.lower() or "afternoon" in full.lower():
        return full
    return ""


def _find_exam_table(soup: BeautifulSoup) -> tuple[Any | None, dict[str, int]]:
    """Locates `table#DgResult` (or header-matched fallback) and maps column indices."""
    default_cols = {"sem": 0, "course": 1, "title": 2, "date": 3, "slot": 4}
    table = soup.find("table", id=re.compile(r"^dgresult$", re.I))
    if table is None:
        for cand in soup.find_all("table"):
            tid = (cand.get("id") or "").lower()
            if tid.startswith("title1_") or cand.find("table"):
                continue
            rows = cand.find_all("tr")
            if len(rows) < 2:
                continue
            hdr = [clean_ws(c.get_text(" ", strip=True)).lower() for c in rows[0].find_all(["th", "td"])]
            joined = " ".join(hdr)
            if (
                any(k in joined for k in ("course", "code", "subject"))
                and "date" in joined
                and any(k in joined for k in ("slot", "session"))
            ):
                table = cand
                break

    if table is None:
        return None, default_cols

    rows = table.find_all("tr")
    if not rows:
        return table, default_cols

    hdr = [clean_ws(c.get_text(" ", strip=True)).lower() for c in rows[0].find_all(["th", "td"])]
    cols: dict[str, int] = {}
    for i, h in enumerate(hdr):
        if "sem" in h and "sem" not in cols:
            cols["sem"] = i
        elif ("course" in h or "code" in h) and "title" not in h and "name" not in h and "course" not in cols:
            cols["course"] = i
        elif ("title" in h or "subject" in h or "name" in h) and "title" not in cols:
            cols["title"] = i
        elif "date" in h and "date" not in cols:
            cols["date"] = i
        elif ("slot" in h or "session" in h) and "slot" not in cols:
            cols["slot"] = i

    if {"course", "date", "slot"}.issubset(cols.keys()):
        return table, cols
    return table, default_cols


def _parse_exam_date_cell(raw: str) -> str | None:
    direct = parse_portal_date(raw)
    if direct:
        return direct
    m = _DATE_EXTRACT_RE.search(clean_ws(raw))
    if m:
        return parse_portal_date(m.group(1))
    return None


def _parse_sem_number(raw: str) -> int | None:
    s = clean_ws(raw)
    if not s:
        return None
    if s.isdigit():
        return int(s)
    m = re.search(r"\b(\d{1,2})\b", s)
    return int(m.group(1)) if m else None


def parse_semester_exam_timetable(html: str) -> dict[str, Any]:
    """
    Parses `table#DgResult` on /studzone2/FrmEpsTimetable.aspx.
    Columns: Sem | Course | Title | Date (DD/MM/YYYY) | Slot
    Also parses Forenoon & Afternoon timings shown on the page.
    """
    soup = BeautifulSoup(html, "lxml")

    exam_name_el = soup.find(id=re.compile(r"^lblexamname$", re.I))
    exam_session_name = clean_ws(exam_name_el.get_text(" ", strip=True)) if exam_name_el else ""

    timings = _parse_timing_legend(_find_timing_text(soup))
    table, cols = _find_exam_table(soup)

    entries: list[dict[str, Any]] = []
    if table is not None:
        rows = table.find_all("tr")
        current_sem: int | None = None
        for tr in rows[1:]:
            cells = [clean_ws(c.get_text(" ", strip=True)) for c in tr.find_all(["td", "th"])]
            if len(cells) < 3:
                continue

            def _cell(key: str) -> str:
                idx = cols.get(key)
                return cells[idx] if idx is not None and idx < len(cells) else ""

            sem_val = _parse_sem_number(_cell("sem"))
            if sem_val is not None:
                current_sem = sem_val

            code = _cell("course").upper()
            title_raw = _cell("title")
            date_iso = _parse_exam_date_cell(_cell("date"))
            slot_text = _cell("slot").upper()
            if not code or not date_iso:
                continue

            is_fn = "FORE" in slot_text or slot_text == "FN" or "MORNING" in slot_text
            slot_code = "FN" if is_fn else "AN"
            start_24, end_24, display_time = timings[slot_code]

            entries.append(
                {
                    "id": f"sem-{code}-{date_iso}",
                    "category": "semester",
                    "examSession": exam_session_name or None,
                    "semester": current_sem,
                    "courseCode": code,
                    "courseName": title_raw.title() if title_raw.isupper() else (title_raw or code),
                    "date": date_iso,
                    "slot": slot_code,
                    "sessionLabel": "Forenoon Session" if is_fn else "Afternoon Session",
                    "startTime": start_24,
                    "endTime": end_24,
                    "displayTime": display_time,
                    "forenoonTiming": timings["FN"][2],
                    "afternoonTiming": timings["AN"][2],
                }
            )

    entries.sort(key=lambda e: (e["date"], e["startTime"], e["courseCode"]))
    return make_result(
        "ready" if entries else "not_published",
        entries,
        None if entries else "Yet to be Published",
    )
