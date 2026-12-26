"""Parser for Semester Exam Timetable from studzone2 (/studzone2/FrmEpsTimetable.aspx)."""

from __future__ import annotations

import re
from typing import Any

from bs4 import BeautifulSoup

from app.parsers.common import clean_ws, make_result, parse_portal_date


def _parse_timing_legend(note_text: str) -> dict[str, tuple[str, str, str]]:
    """
    Parses `#lblnote5`:
    'Exam Timing : FORENOON : 08.55 AM to 12.05 NOON , AFTERNOON : 01.55 PM to 05.05 PM.'
    """
    defaults = {
        "FN": ("08:55", "12:05", "8:55 AM – 12:05 PM"),
        "AN": ("13:55", "17:05", "1:55 – 5:05 PM"),
    }
    if not note_text:
        return defaults
    # Check custom FN/AN timings if present
    fn_m = re.search(r"FORENOON\s*:\s*(\d{1,2})[.:](\d{2})\s*AM\s*to\s*(\d{1,2})[.:](\d{2})", note_text, re.I)
    if fn_m:
        h1, m1, h2, m2 = int(fn_m.group(1)), int(fn_m.group(2)), int(fn_m.group(3)), int(fn_m.group(4))
        defaults["FN"] = (f"{h1:02d}:{m1:02d}", f"{h2:02d}:{m2:02d}", f"{h1}:{m1:02d} AM – {h2}:{m2:02d} PM")
    an_m = re.search(r"AFTERNOON\s*:\s*(\d{1,2})[.:](\d{2})\s*PM\s*to\s*(\d{1,2})[.:](\d{2})\s*PM", note_text, re.I)
    if an_m:
        h1, m1, h2, m2 = int(an_m.group(1)), int(an_m.group(2)), int(an_m.group(3)), int(an_m.group(4))
        h1_24 = h1 + 12 if h1 < 12 else h1
        h2_24 = h2 + 12 if h2 < 12 else h2
        defaults["AN"] = (f"{h1_24:02d}:{m1:02d}", f"{h2_24:02d}:{m2:02d}", f"{h1}:{m1:02d} – {h2}:{m2:02d} PM")
    return defaults


def parse_semester_exam_timetable(html: str) -> dict[str, Any]:
    """
    Parses `table#DgResult` on /studzone2/FrmEpsTimetable.aspx.
    Columns: Sem | Course | Title | Date | Slot
    """
    soup = BeautifulSoup(html, "lxml")

    exam_name_el = soup.find(id="LblExamName")
    exam_session_name = clean_ws(exam_name_el.get_text(" ", strip=True)) if exam_name_el else ""

    timing_el = soup.find(id="lblnote5")
    timings = _parse_timing_legend(clean_ws(timing_el.get_text(" ", strip=True)) if timing_el else "")

    table = soup.find("table", id="DgResult")
    entries: list[dict[str, Any]] = []
    if table:
        rows = table.find_all("tr")
        current_sem = ""
        for tr in rows[1:]:
            cells = [clean_ws(c.get_text(" ", strip=True)) for c in tr.find_all(["td", "th"])]
            if len(cells) < 5:
                continue
            if cells[0]:
                current_sem = cells[0]
            code = cells[1].upper()
            title_raw = cells[2]
            date_iso = parse_portal_date(cells[3])
            slot_text = cells[4].upper()
            if not code or not date_iso:
                continue

            is_fn = "FORE" in slot_text or slot_text == "FN"
            slot_code = "FN" if is_fn else "AN"
            start_24, end_24, display_time = timings[slot_code]

            entries.append(
                {
                    "id": f"sem-{code}-{date_iso}",
                    "category": "semester",
                    "examSession": exam_session_name or None,
                    "semester": int(current_sem) if current_sem.isdigit() else None,
                    "courseCode": code,
                    "courseName": title_raw.title() if title_raw.isupper() else title_raw,
                    "date": date_iso,
                    "slot": slot_code,
                    "sessionLabel": "Forenoon Session" if is_fn else "Afternoon Session",
                    "startTime": start_24,
                    "endTime": end_24,
                    "displayTime": display_time,
                }
            )

    entries.sort(key=lambda e: (e["date"], e["startTime"], e["courseCode"]))
    return make_result(
        "ready" if entries else "not_published",
        entries,
        None if entries else "Yet to be Published",
    )
