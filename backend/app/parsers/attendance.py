"""Parser for attendance percentage from studzone1 (/Attendance/StudentPercentage) and studzone2 fallback.

Portal behavior verified from /studzone/Attendance/StudentPercentage:
- Uses client-side jQuery DataTables (`$('#example').DataTable({ pageLength: 5, ... })`)
  so the server HTML already renders all subject rows inside `table#example tbody`.
- If the portal ever configures a DataTables `ajax` / `serverSide` endpoint, we detect it
  and fetch with a page size large enough for every subject.
- Never hardcodes 5, 8, or 10: dynamically compares parsed subject count against the portal's
  reported total entries / table row count and returns an explicit error on mismatch instead
  of saving partial data.
- Preserves portal percentages exactly as given (e.g. 5 of 6 -> 84, 4 of 6 -> 67).
- Parses DD-MM-YYYY dates for `from` and `to`.
"""

from __future__ import annotations

import re
from typing import Any

from bs4 import BeautifulSoup

from app.parsers.common import (
    clean_ws,
    extract_studzone1_student_header,
    make_result,
    parse_optional_int,
    parse_portal_date,
    parse_portal_percent,
    round_half_up,
)

_DT_INFO_FILTERED_RE = re.compile(
    r"filtered\s+from\s+([\d,]+)\s+total\s+entr(?:y|ies)",
    re.IGNORECASE,
)
_DT_INFO_OF_RE = re.compile(
    r"showing\s+[\d,]+\s+to\s+[\d,]+\s+of\s+([\d,]+)\s+entr(?:y|ies)",
    re.IGNORECASE,
)
_DT_INFO_SIMPLE_OF_RE = re.compile(
    r"\bof\s+([\d,]+)\s+entr(?:y|ies)\b",
    re.IGNORECASE,
)
_DT_EXAMPLE_BLOCK_RE = re.compile(
    r"""['"]#example['"]\s*\)\s*\.\s*[dD]ataTable\s*\(\s*\{(?P<body>.*?)\}\s*\)""",
    re.DOTALL,
)
_DT_AJAX_STRING_RE = re.compile(
    r"""\bajax\s*:\s*['"](?P<url>[^'"]+)['"]""",
    re.IGNORECASE,
)
_DT_AJAX_OBJ_RE = re.compile(
    r"""\bajax\s*:\s*\{(?P<obj>[^}]*)\}""",
    re.DOTALL | re.IGNORECASE,
)
_DT_URL_PROP_RE = re.compile(
    r"""\burl\s*:\s*['"](?P<url>[^'"]+)['"]""",
    re.IGNORECASE,
)
_DT_TYPE_PROP_RE = re.compile(
    r"""\b(?:type|method)\s*:\s*['"](?P<method>GET|POST)['"]""",
    re.IGNORECASE,
)
_DT_SERVERSIDE_RE = re.compile(
    r"""\bserverSide\s*:\s*true\b""",
    re.IGNORECASE,
)

_EMPTY_ROW_MARKERS = frozenset(
    {
        "no data available in table",
        "no matching records found",
        "no records found",
    }
)
_SUMMARY_ROW_MARKERS = frozenset({"total", "overall", "grand total"})


def extract_attendance_ajax_config(html: str) -> dict[str, Any] | None:
    """
    Inspects inline scripts for a DataTables `ajax` endpoint configured on `#example`.
    Returns None when the table is purely server-rendered HTML (client-side DataTables).
    """
    if not html:
        return None
    soup = BeautifulSoup(html, "lxml")
    for script in soup.find_all("script"):
        text = script.string or script.get_text() or ""
        if "#example" not in text or "ajax" not in text.lower():
            continue
        match = _DT_EXAMPLE_BLOCK_RE.search(text)
        if not match:
            continue
        body = match.group("body")
        url: str | None = None
        method = "GET"

        m_str = _DT_AJAX_STRING_RE.search(body)
        if m_str:
            url = m_str.group("url").strip()
        else:
            m_obj = _DT_AJAX_OBJ_RE.search(body)
            if m_obj:
                obj = m_obj.group("obj")
                m_url = _DT_URL_PROP_RE.search(obj)
                if m_url:
                    url = m_url.group("url").strip()
                m_type = _DT_TYPE_PROP_RE.search(obj)
                if m_type:
                    method = m_type.group("method").upper()

        if url:
            return {
                "url": url,
                "method": method,
                "serverSide": bool(_DT_SERVERSIDE_RE.search(body)),
            }
    return None


def _extract_portal_total_entries(soup: BeautifulSoup, table: Any) -> int | None:
    """Extracts portal-reported total entry count from DataTables info text or table attributes."""
    for attr in ("data-total-entries", "data-total", "data-records-total"):
        raw = table.get(attr)
        if raw is not None:
            val = parse_optional_int(str(raw))
            if val is not None and val >= 0:
                return val

    info_nodes = []
    by_id = soup.find(id="example_info")
    if by_id is not None:
        info_nodes.append(by_id)
    for node in soup.select(".dataTables_info"):
        if node not in info_nodes:
            info_nodes.append(node)

    for node in info_nodes:
        text = clean_ws(node.get_text(" ", strip=True))
        if not text:
            continue
        for pat in (_DT_INFO_FILTERED_RE, _DT_INFO_OF_RE, _DT_INFO_SIMPLE_OF_RE):
            m = pat.search(text)
            if m:
                try:
                    return int(m.group(1).replace(",", ""))
                except ValueError:
                    continue
    return None


def _has_multi_page_controls(soup: BeautifulSoup) -> bool:
    """Detects rendered DataTables pagination controls indicating > 1 page."""
    pag = soup.find(id="example_paginate") or soup.select_one(".dataTables_paginate")
    if not pag:
        return False
    page_nums: set[int] = set()
    for el in pag.find_all(["a", "button", "li"]):
        txt = clean_ws(el.get_text(" ", strip=True))
        if txt.isdigit():
            page_nums.add(int(txt))
    return len(page_nums) > 1 or any(n > 1 for n in page_nums)


def _norm_header(raw: str) -> str:
    return re.sub(r"\s+", " ", clean_ws(raw).lower().replace("–", "-").replace("—", "-"))


def _resolve_column_indices(header_cells: list[str]) -> dict[str, int | None]:
    norm_headers = [_norm_header(h) for h in header_cells]

    def col_idx(
        exact_candidates: tuple[str, ...],
        contains_candidates: tuple[str, ...] = (),
        exclude_terms: tuple[str, ...] = (),
    ) -> int | None:
        for cand in exact_candidates:
            for idx, h in enumerate(norm_headers):
                if h == cand:
                    return idx
        for cand in contains_candidates:
            for idx, h in enumerate(norm_headers):
                if cand in h and not any(ex in h for ex in exclude_terms):
                    return idx
        return None

    return {
        "code": col_idx(("course code", "code"), ("course code", "code")),
        "total": col_idx(("total hr", "total hrs", "total hours"), ("total hr", "total hour", "total"), ("present", "absent")),
        "exemp": col_idx(("exemp hr", "exemp hrs", "exemption hr", "exemption hours"), ("exemp hr", "exemption hr", "exemp"), ("%", "med")),
        "absent": col_idx(("tot absent", "total absent", "absent"), ("absent",)),
        "present": col_idx(("total present", "tot present", "present"), ("present",)),
        "pct": col_idx(("(%) attendance", "% attendance", "attendance (%)"), ("attendance", "percentage"), ("from", "to", "exemp", "med")),
        "pct_med": col_idx(
            ("(%) exemp - med", "(%) exemp-med", "% exemp - med", "% exemp-med", "% exemption-medical", "% exemption - medical"),
            ("med",),
        ),
        "pct_exemp": col_idx(
            ("(%) exemp", "% exemp", "(%) exemption", "% exemption"),
            ("exemp",),
            ("med", "hr", "hour"),
        ),
        "from": col_idx(("attendance from", "from", "from date"), ("from",)),
        "to": col_idx(("attendance to", "to", "to date"), ("attendance to", "to date", "to"), ("tot", "total")),
    }


def _build_course_record(
    *,
    code: str,
    total: int,
    exempted: int,
    absent: int,
    present: int,
    portal_pct: int | float | None,
    portal_exemp_pct: int | float | None,
    portal_med_pct: int | float | None,
    date_from: str | None,
    date_to: str | None,
    course_name_map: dict[str, str],
) -> dict[str, Any]:
    # Portal `Total Present` excludes `Exemp hr`, so attended with exemption = present + exempted.
    computed_pct = round_half_up((present / total) * 100, 2) if total > 0 else 0
    computed_with_exemp = (
        round_half_up(((present + exempted) / total) * 100, 2) if total > 0 else 0
    )

    pct_val = portal_pct if portal_pct is not None else computed_pct
    exemp_pct_val = portal_exemp_pct if portal_exemp_pct is not None else computed_with_exemp
    med_pct_val = (
        portal_med_pct
        if portal_med_pct is not None
        else (portal_exemp_pct if portal_exemp_pct is not None else computed_with_exemp)
    )

    return {
        "courseCode": code,
        "courseName": course_name_map.get(code, code),
        "total": total,
        "present": present,
        "exempted": exempted,
        "absent": absent,
        "percentage": pct_val,
        "exemptionPercentage": exemp_pct_val,
        "medicalExemptionPercentage": med_pct_val,
        "attendanceFrom": date_from,
        "attendanceTo": date_to,
    }


def _finalize_attendance_result(
    *,
    name: str,
    roll: str,
    semester_label: str,
    courses: list[dict[str, Any]],
    from_dates: list[str],
    to_dates: list[str],
    expected_total_entries: int | None,
    raw_data_rows: int,
    malformed_rows: int,
    has_multi_page_controls: bool,
) -> dict[str, Any]:
    parsed_count = len(courses)

    # Strict mismatch checks — NEVER save partial data when parsed count disagrees with portal total
    if expected_total_entries is not None and expected_total_entries > 0 and parsed_count != expected_total_entries:
        return make_result(
            "error",
            None,
            (
                f"Attendance subject count mismatch: parsed {parsed_count} of "
                f"{expected_total_entries} portal entries. Partial data was not saved."
            ),
        )

    if malformed_rows > 0 or (raw_data_rows > 0 and parsed_count != raw_data_rows):
        return make_result(
            "error",
            None,
            (
                f"Attendance subject count mismatch: parsed {parsed_count} of "
                f"{raw_data_rows} table rows ({malformed_rows} unreadable). Partial data was not saved."
            ),
        )

    if expected_total_entries is None and has_multi_page_controls and parsed_count > 0:
        return make_result(
            "error",
            None,
            (
                f"Attendance page appears paginated with only {parsed_count} visible row(s) "
                "and no complete entry list. Partial data was not saved."
            ),
        )

    updated_up_to = max(to_dates) if to_dates else ""
    attendance_from = min(from_dates) if from_dates else None
    reported_total = expected_total_entries if expected_total_entries is not None else parsed_count

    payload = {
        "studentName": name,
        "rollNumber": roll,
        "semesterLabel": semester_label,
        "lastSyncedDate": updated_up_to,
        "attendanceFrom": attendance_from,
        "hasPerDayRecords": False,
        "portalTotalEntries": reported_total,
        "courses": courses,
    }

    has_valid_hours = any(c["total"] > 0 for c in courses)
    if not courses or not has_valid_hours:
        empty_payload = {
            "studentName": name,
            "rollNumber": roll,
            "semesterLabel": semester_label,
            "lastSyncedDate": "",
            "attendanceFrom": None,
            "hasPerDayRecords": False,
            "portalTotalEntries": 0,
            "courses": [],
        }
        return make_result(
            "not_published",
            empty_payload,
            "Yet to be Published",
        )

    return make_result("ready", payload)


def parse_attendance_percentage(
    html: str,
    course_name_map: dict[str, str] | None = None,
    fallback_roll: str = "",
    *,
    expected_total_entries: int | None = None,
) -> dict[str, Any]:
    """
    Parses /studzone/Attendance/StudentPercentage (`table#example`).
    Columns:
      Course Code | Total hr | Exemp hr | Tot Absent | Total Present |
      (%) Attendance | (%) Exemp | (%) Exemp - MED | Attendance from | Attendance to
    Portal does NOT provide per-day Present/Absent logs; `hasPerDayRecords` is always False.
    """
    soup = BeautifulSoup(html, "lxml")
    header = extract_studzone1_student_header(soup)
    course_name_map = course_name_map or {}

    roll = (header.get("roll no") or fallback_roll).strip().upper()
    name = header.get("name") or ""
    sem_no = header.get("sem no") or ""
    semester_label = f"Semester {sem_no}" if sem_no else "Current Semester"

    table = soup.find("table", id="example") or soup.find("table")
    if not table:
        return make_result(
            "not_published",
            {
                "studentName": name,
                "rollNumber": roll,
                "semesterLabel": semester_label,
                "lastSyncedDate": "",
                "attendanceFrom": None,
                "hasPerDayRecords": False,
                "portalTotalEntries": 0,
                "courses": [],
            },
            "Yet to be Published",
        )

    portal_total = (
        expected_total_entries
        if expected_total_entries is not None
        else _extract_portal_total_entries(soup, table)
    )
    multi_page = _has_multi_page_controls(soup)

    header_cells = [
        clean_ws(th.get_text(" ", strip=True))
        for th in table.select("thead th")
    ]
    if not header_cells:
        first_tr = table.find("tr")
        if first_tr:
            header_cells = [
                clean_ws(c.get_text(" ", strip=True))
                for c in first_tr.find_all(["th", "td"])
            ]

    idx = _resolve_column_indices(header_cells)
    tbody = table.find("tbody")
    rows = tbody.find_all("tr") if tbody else table.find_all("tr")[1:]

    courses: list[dict[str, Any]] = []
    from_dates: list[str] = []
    to_dates: list[str] = []
    raw_data_rows = 0
    malformed_rows = 0

    def cell(cells: list[str], col: int | None) -> str:
        if col is None or col >= len(cells):
            return ""
        return cells[col]

    for tr in rows:
        td_els = tr.find_all("td")
        if not td_els:
            continue
        tds = [clean_ws(td.get_text(" ", strip=True)) for td in td_els]
        if not any(tds):
            continue

        # Skip DataTables empty-table placeholder or explicit summary row
        joined_low = " ".join(tds).lower()
        first_cell_low = tds[0].lower()
        if (
            len(tds) == 1
            and (
                any(m in joined_low for m in _EMPTY_ROW_MARKERS)
                or "dataTables_empty" in (td_els[0].get("class") or [])
            )
        ):
            continue
        if first_cell_low in _EMPTY_ROW_MARKERS or first_cell_low in _SUMMARY_ROW_MARKERS:
            continue

        raw_data_rows += 1

        code = cell(tds, idx["code"]).strip().upper()
        if not code or code.lower() in _EMPTY_ROW_MARKERS or code.lower() in _SUMMARY_ROW_MARKERS:
            malformed_rows += 1
            continue

        total_opt = parse_optional_int(cell(tds, idx["total"]))
        absent_opt = parse_optional_int(cell(tds, idx["absent"]))
        present_opt = parse_optional_int(cell(tds, idx["present"]))
        if total_opt is None or absent_opt is None or present_opt is None:
            malformed_rows += 1
            continue

        exempted_raw = cell(tds, idx["exemp"])
        exempted_opt = parse_optional_int(exempted_raw)
        if exempted_opt is None:
            if exempted_raw in ("", "-", "--"):
                exempted_opt = 0
            else:
                malformed_rows += 1
                continue

        portal_pct = parse_portal_percent(cell(tds, idx["pct"]))
        portal_exemp_pct = parse_portal_percent(cell(tds, idx["pct_exemp"]))
        portal_med_pct = parse_portal_percent(cell(tds, idx["pct_med"]))

        date_from = parse_portal_date(cell(tds, idx["from"]))
        date_to = parse_portal_date(cell(tds, idx["to"]))
        if date_from:
            from_dates.append(date_from)
        if date_to:
            to_dates.append(date_to)

        courses.append(
            _build_course_record(
                code=code,
                total=total_opt,
                exempted=exempted_opt,
                absent=absent_opt,
                present=present_opt,
                portal_pct=portal_pct,
                portal_exemp_pct=portal_exemp_pct,
                portal_med_pct=portal_med_pct,
                date_from=date_from,
                date_to=date_to,
                course_name_map=course_name_map,
            )
        )

    return _finalize_attendance_result(
        name=name,
        roll=roll,
        semester_label=semester_label,
        courses=courses,
        from_dates=from_dates,
        to_dates=to_dates,
        expected_total_entries=portal_total,
        raw_data_rows=raw_data_rows,
        malformed_rows=malformed_rows,
        has_multi_page_controls=multi_page,
    )


def parse_attendance_ajax_payload(
    ajax_payload: Any,
    *,
    page_html: str = "",
    course_name_map: dict[str, str] | None = None,
    fallback_roll: str = "",
) -> dict[str, Any]:
    """
    Parses a DataTables JSON response if the portal loads attendance rows via a separate
    AJAX request (e.g. `{ recordsTotal, data: [...] }` or `{ iTotalRecords, aaData: [...] }`).
    Validates parsed subject count against `recordsTotal` so partial responses are rejected.
    """
    soup = BeautifulSoup(page_html, "lxml") if page_html else None
    header = extract_studzone1_student_header(soup) if soup else {}
    course_name_map = course_name_map or {}

    roll = (header.get("roll no") or fallback_roll).strip().upper()
    name = header.get("name") or ""
    sem_no = header.get("sem no") or ""
    semester_label = f"Semester {sem_no}" if sem_no else "Current Semester"

    if not isinstance(ajax_payload, dict):
        return make_result("error", None, "Attendance AJAX response was not a valid JSON object.")

    raw_rows = ajax_payload.get("data")
    if raw_rows is None:
        raw_rows = ajax_payload.get("aaData")
    if not isinstance(raw_rows, list):
        return make_result("error", None, "Attendance AJAX response did not contain row data.")

    expected_total: int | None = None
    for total_key in ("recordsTotal", "iTotalRecords", "total", "totalRecords", "recordsFiltered"):
        raw_tot = ajax_payload.get(total_key)
        if raw_tot is not None:
            parsed_tot = parse_optional_int(str(raw_tot))
            if parsed_tot is not None:
                expected_total = parsed_tot
                break

    header_cells: list[str] = []
    if soup:
        table = soup.find("table", id="example") or soup.find("table")
        if table:
            header_cells = [clean_ws(th.get_text(" ", strip=True)) for th in table.select("thead th")]
    idx = (
        _resolve_column_indices(header_cells)
        if header_cells
        else {
            "code": 0,
            "total": 1,
            "exemp": 2,
            "absent": 3,
            "present": 4,
            "pct": 5,
            "pct_exemp": 6,
            "pct_med": 7,
            "from": 8,
            "to": 9,
        }
    )

    courses: list[dict[str, Any]] = []
    from_dates: list[str] = []
    to_dates: list[str] = []
    raw_data_rows = 0
    malformed_rows = 0

    def _pick_dict(row: dict[str, Any], *keys: str) -> str:
        low_map = {str(k).strip().lower(): v for k, v in row.items()}
        for k in keys:
            if k in low_map and low_map[k] is not None:
                return clean_ws(str(low_map[k]))
        return ""

    for row in raw_rows:
        raw_data_rows += 1
        if isinstance(row, list):
            cells = [clean_ws(str(v) if v is not None else "") for v in row]

            def cell(col: int | None) -> str:
                if col is None or col >= len(cells):
                    return ""
                return cells[col]

            code = cell(idx["code"]).strip().upper()
            total_s = cell(idx["total"])
            exemp_s = cell(idx["exemp"])
            absent_s = cell(idx["absent"])
            present_s = cell(idx["present"])
            pct_s = cell(idx["pct"])
            exemp_pct_s = cell(idx["pct_exemp"])
            med_pct_s = cell(idx["pct_med"])
            from_s = cell(idx["from"])
            to_s = cell(idx["to"])
        elif isinstance(row, dict):
            code = _pick_dict(row, "coursecode", "course_code", "course code", "code").upper()
            total_s = _pick_dict(row, "totalhr", "total_hr", "total hr", "totalhours", "total")
            exemp_s = _pick_dict(row, "exemphr", "exemp_hr", "exemp hr", "exemption", "exempted")
            absent_s = _pick_dict(row, "totabsent", "tot_absent", "tot absent", "absent")
            present_s = _pick_dict(row, "totalpresent", "total_present", "total present", "present")
            pct_s = _pick_dict(row, "percentage", "attendancepercentage", "(%) attendance", "att_per")
            exemp_pct_s = _pick_dict(row, "exemptionpercentage", "(%) exemp", "exemp_per")
            med_pct_s = _pick_dict(row, "medicalexemptionpercentage", "(%) exemp - med", "med_per")
            from_s = _pick_dict(row, "attendancefrom", "attendance_from", "attendance from", "from", "fromdate")
            to_s = _pick_dict(row, "attendanceto", "attendance_to", "attendance to", "to", "todate")
        else:
            malformed_rows += 1
            continue

        total_opt = parse_optional_int(total_s)
        absent_opt = parse_optional_int(absent_s)
        present_opt = parse_optional_int(present_s)
        exemp_opt = parse_optional_int(exemp_s)
        if exemp_opt is None and exemp_s in ("", "-", "--"):
            exemp_opt = 0

        if not code or total_opt is None or absent_opt is None or present_opt is None or exemp_opt is None:
            malformed_rows += 1
            continue

        date_from = parse_portal_date(from_s)
        date_to = parse_portal_date(to_s)
        if date_from:
            from_dates.append(date_from)
        if date_to:
            to_dates.append(date_to)

        courses.append(
            _build_course_record(
                code=code,
                total=total_opt,
                exempted=exemp_opt,
                absent=absent_opt,
                present=present_opt,
                portal_pct=parse_portal_percent(pct_s),
                portal_exemp_pct=parse_portal_percent(exemp_pct_s),
                portal_med_pct=parse_portal_percent(med_pct_s),
                date_from=date_from,
                date_to=date_to,
                course_name_map=course_name_map,
            )
        )

    return _finalize_attendance_result(
        name=name,
        roll=roll,
        semester_label=semester_label,
        courses=courses,
        from_dates=from_dates,
        to_dates=to_dates,
        expected_total_entries=expected_total,
        raw_data_rows=raw_data_rows,
        malformed_rows=malformed_rows,
        has_multi_page_controls=False,
    )


def parse_studzone2_attendance_status(html: str) -> str | None:
    """Checks /studzone2/AttWfPercView.aspx for status messages like 'On Process.....'."""
    soup = BeautifulSoup(html, "lxml")
    msg = soup.find(id="Message")
    if msg:
        text = clean_ws(msg.get_text(" ", strip=True))
        if text:
            return text
    return None
