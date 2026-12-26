"""Parser for Exam Hall Seating from studzone2 (/studzone2/EpsWfSeating.aspx)."""

from __future__ import annotations

import re
from typing import Any

from bs4 import BeautifulSoup

from app.parsers.common import clean_ws, make_result, parse_portal_date


def _infer_block_and_floor(hall: str) -> tuple[str, str]:
    h = clean_ws(hall).upper()
    block = ""
    floor = ""
    m_block = re.match(r"^([A-Z]+)[-\s]?(\d)", h)
    if m_block:
        block = f"{m_block.group(1)} Block"
        digit = m_block.group(2)
        floor_map = {"0": "Ground Floor", "1": "1st Floor", "2": "2nd Floor", "3": "3rd Floor"}
        floor = floor_map.get(digit, f"{digit}th Floor")
    return block, floor


def parse_exam_seating(html: str) -> dict[str, Any]:
    """
    Parses seating tables on /studzone2/EpsWfSeating.aspx.
    When no seating is currently published (e.g. between exam sessions), returns
    status='not_published' with an empty list — never invents hall/seat numbers.
    """
    soup = BeautifulSoup(html, "lxml")

    candidate_tables = []
    for tbl in soup.find_all("table"):
        tid = tbl.get("id") or ""
        if tid.startswith("Title1_") or tbl.find("table"):
            continue
        rows = tbl.find_all("tr")
        if len(rows) < 2:
            continue
        first_row = [clean_ws(c.get_text(" ", strip=True)).lower() for c in rows[0].find_all(["th", "td"])]
        joined = " ".join(first_row)
        if any(k in joined for k in ("hall", "room", "seat", "venue")) and any(
            k in joined for k in ("course", "date", "subject", "code")
        ):
            candidate_tables.append((first_row, rows[1:]))

    entries: list[dict[str, Any]] = []

    for headers, data_rows in candidate_tables:
        def find_col(*keys: str) -> int | None:
            for k in keys:
                for i, h in enumerate(headers):
                    if k in h:
                        return i
            return None

        idx_date = find_col("date")
        idx_session = find_col("session", "slot", "time")
        idx_code = find_col("course code", "code", "course")
        idx_title = find_col("title", "name", "subject")
        idx_hall = find_col("hall", "room", "venue")
        idx_seat = find_col("seat")
        idx_block = find_col("block")
        idx_floor = find_col("floor")

        for tr in data_rows:
            cells = [clean_ws(c.get_text(" ", strip=True)) for c in tr.find_all(["td", "th"])]
            if not cells or not any(cells):
                continue

            def getc(idx: int | None) -> str:
                return cells[idx] if idx is not None and idx < len(cells) else ""

            code = getc(idx_code).upper()
            hall = getc(idx_hall)
            if not code and not hall:
                continue

            date_iso = parse_portal_date(getc(idx_date)) or getc(idx_date)
            session_raw = getc(idx_session)
            is_fn = "FORE" in session_raw.upper() or "FN" in session_raw.upper()
            display_time = "8:55 AM – 12:05 PM" if is_fn else "1:55 – 5:05 PM"
            reporting = "8:35 AM" if is_fn else "1:35 PM"

            inferred_block, inferred_floor = _infer_block_and_floor(hall)
            block = getc(idx_block) or inferred_block
            floor = getc(idx_floor) or inferred_floor
            title_raw = getc(idx_title)

            entries.append(
                {
                    "examId": f"sem-{code}-{date_iso}" if date_iso else f"sem-{code}",
                    "courseCode": code,
                    "courseName": title_raw.title() if title_raw.isupper() else (title_raw or code),
                    "date": date_iso,
                    "session": session_raw or ("Forenoon (FN)" if is_fn else "Afternoon (AN)"),
                    "displayTime": display_time,
                    "hall": hall or "Yet to be Published",
                    "block": block or "Yet to be Published",
                    "floor": floor or "Yet to be Published",
                    "seatNumber": getc(idx_seat) or "Yet to be Published",
                    "reportingTime": reporting,
                }
            )

    if not entries:
        return make_result(
            "not_published",
            [],
            "Yet to be Published",
        )

    return make_result("ready", entries)
