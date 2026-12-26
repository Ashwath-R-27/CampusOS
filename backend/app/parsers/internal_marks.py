"""Parser for CA / Internal Marks from studzone1 (/ContinuousAssessment/CAMarksView & CAMarksViewOE)."""

from __future__ import annotations

import re
from typing import Any

from bs4 import BeautifulSoup

from app.parsers.common import clean_ws, make_result, parse_optional_float, round_half_up

MAX_RE = re.compile(r"max\s*:\s*([0-9]+(?:\.[0-9]+)?)", re.I)


def _norm_header(label: str) -> str:
    return re.sub(r"\s+", " ", clean_ws(label)).upper()


def _parse_max(raw: str) -> float:
    m = MAX_RE.search(raw or "")
    return float(m.group(1)) if m else 0.0


def _parse_cell_value(raw: str) -> tuple[float | None, bool, bool]:
    """
    Parses a portal CA marks cell into `(numeric_value_or_None, is_pending_star, is_absent)`.
    - `*` -> pending mark entry (`is_pending=True`)
    - `Absent` (exact portal marker, case-insensitive) -> absent (`is_absent=True`, NOT 0, blank, or pending)
    - blank / `-` / `--` -> empty/not applicable (`None, False, False`)
    """
    s = clean_ws(raw)
    if s == "*":
        return None, True, False
    if s.lower() == "absent":
        return None, False, True
    if not s or s in ("-", "--"):
        return None, False, False
    val = parse_optional_float(s)
    return val, False, False


def _canonical_component_key(norm_label: str) -> tuple[str, str, bool]:
    """
    Maps portal column header to (key, group, isOptional).
    """
    mapping: dict[str, tuple[str, str, bool]] = {
        "T1": ("T1", "test", False),
        "T 1": ("T1", "test", False),
        "CA1": ("T1", "test", False),
        "CA 1": ("T1", "test", False),
        "T2": ("T2", "test", False),
        "T 2": ("T2", "test", False),
        "CA2": ("T2", "test", False),
        "CA 2": ("T2", "test", False),
        "T3": ("T3", "test", False),
        "T 3": ("T3", "test", False),
        "CA3": ("T3", "test", False),
        "CA 3": ("T3", "test", False),
        "RT": ("RT", "test", True),
        "RT1": ("RT1", "test", True),
        "RT 1": ("RT1", "test", True),
        "RT2": ("RT2", "test", True),
        "RT 2": ("RT2", "test", True),
        "RT3": ("RT3", "test", True),
        "RT 3": ("RT3", "test", True),
        "AT1": ("AT1", "assignment", False),
        "AT 1": ("AT1", "assignment", False),
        "AT2": ("AT2", "assignment", False),
        "AT 2": ("AT2", "assignment", False),
        "AP": ("AP", "assignment", False),
        "MQ1": ("MQ1", "mcq", False),
        "MQ 1": ("MQ1", "mcq", False),
        "MQ2": ("MQ2", "mcq", False),
        "MQ 2": ("MQ2", "mcq", False),
        "IR I": ("IR1", "lab_ir", False),
        "IR II": ("IR2", "lab_ir", False),
        "PLRO I": ("PLRO1", "lab_plro", False),
        "PLRO II": ("PLRO2", "lab_plro", False),
        "A I": ("A1", "ca", False),
        "A II": ("A2", "ca", False),
        "EH": ("EH", "ca", False),
    }
    if norm_label in mapping:
        return mapping[norm_label]
    safe_key = re.sub(r"[^A-Z0-9]+", "_", norm_label).strip("_") or "COMP"
    return safe_key, "ca", False


def _detect_table_category(headers_norm: list[str], converted_max: float) -> tuple[str, bool, float]:
    """Determines (category, hasEndSemesterExam, eseWeight) from table headers."""
    has_tests = any(h in ("T1", "T 1", "CA1", "CA 1") for h in headers_norm)
    has_ap = "AP" in headers_norm
    has_at = any(h in ("AT1", "AT 1", "AT2", "AT 2") for h in headers_norm)
    has_lab = any(
        re.match(r"^(?:IR(?:\s*\d|\s+[IVX]+|\b)|PLRO|LAB\b|PRACTICAL|RECORD|VIVA)", h)
        for h in headers_norm
    )
    has_eh = "EH" in headers_norm

    if has_tests and has_ap:
        return "theory_ap", True, 0.6
    if has_tests and has_at:
        return "theory_at", True, 0.6
    if has_tests:
        return "theory_at", True, 0.6
    if has_lab or converted_max == 60:
        return "lab", True, 0.4
    if has_eh:
        return "ca_eh", False, 0.0
    return "ca_env", False, 0.0


def parse_ca_marks(
    html: str,
    semester_label: str = "Current Semester",
    ca_pattern: str | None = None,
    term_key: str | None = None,
) -> dict[str, Any]:
    """
    Parses all CA mark tables on /studzone/ContinuousAssessment/CAMarksView
    (and identically structured CAMarksViewOE).
    Supports both 2-CA (CA1, CA2) and 3-CA (CA1, CA2, CA3 -> best 2 of 3) patterns.
    Reads all maximum marks dynamically from the portal's 'Max: N' header row and
    preserves portal-calculated totals directly alongside every raw component.
    """
    soup = BeautifulSoup(html, "lxml")
    tables = soup.select("table.table-bordered")
    if not tables:
        tables = soup.find_all("table")

    courses: list[dict[str, Any]] = []
    seen_codes: set[str] = set()
    detected_three_ca = False

    for tbl in tables:
        thead = tbl.find("thead")
        tbody = tbl.find("tbody")
        if not thead or not tbody:
            continue

        header_rows = thead.find_all("tr")
        if not header_rows:
            continue

        row0_ths = [clean_ws(th.get_text(" ", strip=True)) for th in header_rows[0].find_all(["th", "td"])]
        if len(row0_ths) < 4 or "COURSE CODE" not in _norm_header(row0_ths[0]):
            continue

        # Row 1 contains 'Max: N' for every column AFTER COURSE CODE and COURSE TITLE (which have rowspan=2)
        max_cells = (
            [clean_ws(th.get_text(" ", strip=True)) for th in header_rows[1].find_all(["th", "td"])]
            if len(header_rows) > 1
            else []
        )

        # Map column index (starting at 2) -> max mark
        col_max: dict[int, float] = {}
        for offset, mtext in enumerate(max_cells):
            col_max[offset + 2] = _parse_max(mtext)

        headers_norm = [_norm_header(h) for h in row0_ths]
        if any(h in ("T3", "T 3", "CA3", "CA 3") for h in headers_norm):
            detected_three_ca = True

        # Identify summary columns
        idx_test_total: int | None = None
        idx_mcq_total: int | None = None
        idx_raw_total: int | None = None
        idx_conv_total: int | None = None

        for idx, h in enumerate(headers_norm):
            if idx < 2:
                continue
            if ("BEST" in h and ("TEST" in h or "CA" in h)) or h in ("TOTAL (CA)", "CA TOTAL", "TEST TOTAL"):
                idx_test_total = idx
            elif ("BEST" in h and "MCQ" in h) or h in ("TOTAL (MQ)", "MCQ TOTAL"):
                idx_mcq_total = idx
            elif h == "TOTAL":
                idx_raw_total = idx
            elif "CONV" in h:
                idx_conv_total = idx

        test_total_max = col_max.get(idx_test_total, 30.0) if idx_test_total is not None else 30.0
        mcq_total_max = col_max.get(idx_mcq_total, 10.0) if idx_mcq_total is not None else 10.0
        raw_max = col_max.get(idx_raw_total, 50.0) if idx_raw_total is not None else 50.0
        converted_max = col_max.get(idx_conv_total, 40.0) if idx_conv_total is not None else 40.0
        category, has_ese, ese_weight = _detect_table_category(headers_norm, converted_max)

        summary_indices = {
            i for i in (idx_test_total, idx_mcq_total, idx_raw_total, idx_conv_total) if i is not None
        }

        for tr in tbody.find_all("tr"):
            tds = [clean_ws(td.get_text(" ", strip=True)) for td in tr.find_all("td")]
            if len(tds) < 3:
                continue
            code = tds[0].upper()
            title_raw = tds[1]
            if not code or code in seen_codes:
                continue
            seen_codes.add(code)

            components: list[dict[str, Any]] = []
            for idx in range(2, len(row0_ths)):
                if idx in summary_indices:
                    continue
                raw_val = tds[idx] if idx < len(tds) else ""
                val, is_star, is_absent = _parse_cell_value(raw_val)
                key, group, is_opt = _canonical_component_key(headers_norm[idx])
                comp_max = col_max.get(idx, 0.0)
                components.append(
                    {
                        "key": key,
                        "label": row0_ths[idx],
                        "max": comp_max,
                        "value": val,
                        "isPending": is_star,
                        "isAbsent": is_absent,
                        "isOptional": is_opt,
                        "group": group,
                    }
                )

            def get_summary(idx: int | None) -> tuple[float | None, bool]:
                if idx is None or idx >= len(tds):
                    return None, False
                val_s, is_star_s, _is_abs_s = _parse_cell_value(tds[idx])
                return val_s, is_star_s

            p_test_total, p_test_pending = get_summary(idx_test_total)
            p_mcq_total, p_mcq_pending = get_summary(idx_mcq_total)
            p_raw_total, p_raw_pending = get_summary(idx_raw_total)
            p_conv_total, p_conv_pending = get_summary(idx_conv_total)

            # Fallback computation when portal total isn't present, scaling strictly by portal maxes
            has_comp_pending = any(c["isPending"] for c in components)
            if (
                p_raw_total is None
                and not p_raw_pending
                and not has_comp_pending
                and category in ("theory_at", "theory_ap")
            ):
                test_comps = [
                    c
                    for c in components
                    if c["group"] == "test" and not c["isAbsent"] and c["value"] is not None
                ]
                test_vals = sorted([c["value"] for c in test_comps], reverse=True)
                best_two = test_vals[:2]
                ca_max = next(
                    (c["max"] for c in components if c["group"] == "test" and c["max"] > 0),
                    30.0,
                )

                assign_vals = [
                    c["value"]
                    for c in components
                    if c["group"] == "assignment" and not c["isAbsent"] and c["value"] is not None
                ]
                mcq_comps = [
                    c
                    for c in components
                    if c["group"] == "mcq" and not c["isAbsent"] and c["value"] is not None
                ]
                mcq_vals = [c["value"] for c in mcq_comps]
                req_mcq_count = len([c for c in components if c["group"] == "mcq" and not c["isOptional"]])
                mcq_denom_count = max(req_mcq_count, len(mcq_vals))
                mcq_comp_max = next(
                    (c["max"] for c in components if c["group"] == "mcq" and c["max"] > 0),
                    10.0,
                )

                if len(best_two) == 2 and assign_vals and mcq_vals and mcq_denom_count > 0:
                    calc_test = round_half_up(
                        (sum(best_two) / (2.0 * ca_max)) * test_total_max, 2
                    )
                    calc_mcq = round_half_up(
                        (sum(mcq_vals) / (mcq_denom_count * mcq_comp_max)) * mcq_total_max, 2
                    )
                    p_test_total = p_test_total if p_test_total is not None else calc_test
                    p_mcq_total = p_mcq_total if p_mcq_total is not None else calc_mcq
                    p_raw_total = round_half_up(calc_test + sum(assign_vals) + calc_mcq, 2)
                    if p_conv_total is None and raw_max > 0:
                        p_conv_total = round_half_up((p_raw_total / raw_max) * converted_max, 0)

            record: dict[str, Any] = {
                "courseCode": code,
                "courseName": title_raw.title() if title_raw.isupper() else title_raw,
                "category": category,
                "hasEndSemesterExam": has_ese,
                "eseWeight": ese_weight,
                "testTotalMax": int(test_total_max) if test_total_max.is_integer() else test_total_max,
                "mcqTotalMax": int(mcq_total_max) if mcq_total_max.is_integer() else mcq_total_max,
                "rawMax": int(raw_max) if raw_max.is_integer() else raw_max,
                "convertedMax": int(converted_max) if converted_max.is_integer() else converted_max,
                "portalTestTotal": p_test_total,
                "portalMcqTotal": p_mcq_total,
                "portalRawTotal": p_raw_total,
                "portalConvertedTotal": p_conv_total,
                "hasPortalPending": any(
                    [
                        p_test_pending,
                        p_mcq_pending,
                        p_raw_pending,
                        p_conv_pending,
                        any(c["isPending"] for c in components),
                    ]
                ),
                "components": components,
            }
            if category == "ca_eh" and p_conv_total is not None:
                record["publishedConvertedOverride"] = p_conv_total
            courses.append(record)

    resolved_pattern = "3ca" if detected_three_ca else (ca_pattern if ca_pattern in ("2ca", "3ca") else "2ca")
    payload = {
        "semesterLabel": semester_label,
        "termKey": term_key,
        "caPattern": resolved_pattern,
        "courses": courses,
    }
    return make_result(
        "ready" if courses else "not_published",
        payload,
        None if courses else "Yet to be Published",
    )


def merge_ca_marks(regular_result: dict[str, Any], oe_result: dict[str, Any] | None) -> dict[str, Any]:
    """Merges regular CA marks and Open Elective CA marks without duplicates."""
    reg_data = regular_result.get("data", {}) or {}
    oe_data = (oe_result or {}).get("data", {}) or {}
    reg_courses = list(reg_data.get("courses", []))
    seen = {c["courseCode"] for c in reg_courses}
    if oe_result:
        for c in oe_data.get("courses", []):
            if c["courseCode"] not in seen:
                reg_courses.append(c)
                seen.add(c["courseCode"])

    ca_pattern = (
        "3ca"
        if reg_data.get("caPattern") == "3ca" or oe_data.get("caPattern") == "3ca"
        else (reg_data.get("caPattern") or "2ca")
    )
    payload = {
        "semesterLabel": reg_data.get("semesterLabel", "Current Semester"),
        "termKey": reg_data.get("termKey"),
        "caPattern": ca_pattern,
        "courses": reg_courses,
    }
    return make_result(
        "ready" if reg_courses else "not_published",
        payload,
        None if reg_courses else "Yet to be Published",
    )
