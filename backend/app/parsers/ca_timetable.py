"""Parser for CA Test Timetable from studzone1 (/ContinuousAssessment/CATestTimeTable)."""

from __future__ import annotations

import re
from typing import Any

from bs4 import BeautifulSoup

from app.parsers.common import clean_ws, make_result, parse_portal_date


def _parse_12h_range(session: str) -> tuple[str, str, str]:
    """Parses strings like '8.30 AM - 10.00 AM' or '1.45 PM - 3.15 PM' into (start24, end24, display)."""
    s = clean_ws(session)
    m = re.match(
        r"(\d{1,2})[.:](\d{2})\s*(AM|PM)\s*[-–]\s*(\d{1,2})[.:](\d{2})\s*(AM|PM)",
        s,
        re.I,
    )
    if not m:
        return "00:00", "00:00", s

    def to24(h_s: str, m_s: str, mer: str) -> str:
        h = int(h_s)
        mm = int(m_s)
        mer_u = mer.upper()
        if mer_u == "PM" and h != 12:
            h += 12
        elif mer_u == "AM" and h == 12:
            h = 0
        return f"{h:02d}:{mm:02d}"

    start_24 = to24(m.group(1), m.group(2), m.group(3))
    end_24 = to24(m.group(4), m.group(5), m.group(6))
    display = f"{int(m.group(1))}:{m.group(2)} {m.group(3).upper()} – {int(m.group(4))}:{m.group(5)} {m.group(6).upper()}"
    return start_24, end_24, display


def parse_ca_test_timetable(html: str) -> dict[str, Any]:
    """
    Parses `.card.Test-card` entries on /studzone/ContinuousAssessment/CATestTimeTable.
    """
    soup = BeautifulSoup(html, "lxml")

    test_heading_el = soup.find("h4")
    test_label = clean_ws(test_heading_el.get_text(" ", strip=True)) if test_heading_el else "CA Test"

    entries: list[dict[str, Any]] = []
    for card in soup.select(".Test-card"):
        fields: dict[str, str] = {}
        for p in card.find_all("p"):
            key_el = p.select_one(".side-titles")
            val_el = p.select_one(".sol")
            if key_el and val_el:
                k = clean_ws(key_el.get_text(" ", strip=True)).lower()
                v = clean_ws(val_el.get_text(" ", strip=True)).lstrip(":").strip()
                fields[k] = v

        code = fields.get("course code", "").upper()
        name_raw = fields.get("course name", "")
        date_iso = parse_portal_date(fields.get("test date", ""))
        slot_raw = fields.get("slot no", "P1").upper()
        slot = slot_raw if slot_raw in ("P1", "P2") else "P1"
        session_raw = fields.get("session", "")
        start_24, end_24, display = _parse_12h_range(session_raw)

        badge_el = card.select_one(".card-footer .badge")
        portal_status = clean_ws(badge_el.get_text(" ", strip=True)) if badge_el else ""

        if not code or not date_iso:
            continue

        entries.append(
            {
                "id": f"ca-{code}-{date_iso}",
                "category": "ca2",
                "testLabel": test_label,
                "courseCode": code,
                "courseName": name_raw.title() if name_raw.isupper() else name_raw,
                "date": date_iso,
                "slot": slot,
                "sessionLabel": f"Slot {slot} · {'Forenoon' if slot == 'P1' else 'Afternoon'}",
                "startTime": start_24,
                "endTime": end_24,
                "displayTime": display,
                "portalStatus": portal_status or None,
            }
        )

    entries.sort(key=lambda e: (e["date"], e["startTime"], e["courseCode"]))
    return make_result(
        "ready" if entries else "not_published",
        entries,
        None if entries else "CA test timetable not yet published on the portal.",
    )
