"""Extract student results from PSG Tech eCampus (studzone2), calculate SGPA,
and save Roll No, Name, and SGPA to an Excel workbook.
"""

from __future__ import annotations

import argparse
import getpass
import json
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import urljoin

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
import requests
from bs4 import BeautifulSoup, Tag


LOGIN_URL = "https://ecampus.psgtech.ac.in/studzone2/"
RESULT_URL = "https://ecampus.psgtech.ac.in/studzone2/FrmEpsStudResult.aspx"
DEFAULT_OUTPUT = Path("results.xlsx")
DEFAULT_CREDITS_CACHE = Path("credits.json")

# PSG Tech 10-point grading scale
GRADE_POINTS: Dict[str, float] = {
    "S": 10.0,
    "A+": 9.0,
    "A": 8.0,
    "B+": 7.0,
    "B": 6.5,
    "C+": 6.0,
    "C" : 5.0,
    "RA": 0.0
}

# Non-credit / pass-only / excluded status codes
EXCLUDED_GRADES = {"P", "PASS", "COM", "COMPLETED", "W", "WH", "AU", "AUDIT"}

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


@dataclass
class CourseResult:
    course_code: str
    course_title: str
    grade: str
    credits: Optional[float] = None
    grade_point: Optional[float] = None
    semester: str = ""
    result_status: str = ""


class LoginError(Exception):
    """Raised when eCampus authentication fails."""


class ParseError(Exception):
    """Raised when the results page cannot be parsed."""


def create_session() -> requests.Session:
    session = requests.Session()
    session.headers.update(HEADERS)
    return session


def extract_hidden_fields(soup: BeautifulSoup) -> Dict[str, str]:
    """Collect all hidden form fields (e.g., __VIEWSTATE, __EVENTVALIDATION)."""
    form = soup.find("form")
    scope = form if form else soup
    fields: Dict[str, str] = {}
    for inp in scope.find_all("input", attrs={"type": "hidden"}):
        name = inp.get("name")
        if name:
            fields[name] = inp.get("value") or ""
    return fields


def _extract_login_error(soup: BeautifulSoup) -> Optional[str]:
    """Check common ASP.NET error labels and JS alert() calls for login errors."""
    for elem_id in ("Lblerror", "lblerror", "lblError", "lblMsg", "LblMsg", "VSLogin"):
        el = soup.find(id=re.compile(f"^{elem_id}$", re.I))
        if el:
            text = _clean_text(el.get_text(" ", strip=True))
            if text:
                return text

    for script in soup.find_all("script"):
        script_text = script.string or script.get_text() or ""
        match = re.search(r"alert\(\s*['\"]([^'\"]+)['\"]\s*\)", script_text)
        if match:
            return _clean_text(match.group(1))
    return None


def _is_login_page(url: str, soup: BeautifulSoup) -> bool:
    """Return True if the response appears to be the studzone2 login page."""
    lower_url = (url or "").lower()
    if "attwfloginpage.aspx" in lower_url:
        return True
    if soup.find("input", attrs={"name": "txtusercheck"}) and soup.find(
        "input", attrs={"name": "txtpwdcheck"}
    ):
        return True
    return False


def login(
    session: requests.Session,
    roll_no: str,
    password: str,
    timeout: int = 20,
) -> Tuple[str, BeautifulSoup]:
    """Log into PSG Tech eCampus Student Zone and return (landing_url, landing_soup)."""
    resp = session.get(LOGIN_URL, timeout=timeout)
    resp.raise_for_status()
    login_soup = BeautifulSoup(resp.text, "html.parser")

    form = login_soup.find("form")
    action = form.get("action") if form and form.get("action") else "./"
    post_url = urljoin(resp.url, action)

    payload = extract_hidden_fields(login_soup)
    payload.update(
        {
            "rdolst": "S",  # Student radio button
            "txtusercheck": roll_no.strip(),
            "txtpwdcheck": password,
            "abcd3": "Login",
        }
    )

    post_headers = {
        "Referer": resp.url,
        "Origin": "https://ecampus.psgtech.ac.in",
    }
    post_resp = session.post(
        post_url,
        data=payload,
        headers=post_headers,
        timeout=timeout,
        allow_redirects=True,
    )
    post_resp.raise_for_status()
    landing_soup = BeautifulSoup(post_resp.text, "html.parser")

    if _is_login_page(post_resp.url, landing_soup):
        err_msg = _extract_login_error(landing_soup)
        raise LoginError(
            f"Login failed{f': {err_msg}' if err_msg else ' (check Roll No and Password)'}."
        )

    return post_resp.url, landing_soup


def login_staff(
    session: requests.Session,
    staff_id: str,
    password: str,
    timeout: int = 20,
) -> Tuple[str, BeautifulSoup]:
    """Log into PSG Tech eCampus using Staff Login (rdolst='F') and return (landing_url, landing_soup)."""
    resp = session.get(LOGIN_URL, timeout=timeout)
    resp.raise_for_status()
    initial_soup = BeautifulSoup(resp.text, "html.parser")

    form = initial_soup.find("form")
    action = form.get("action") if form and form.get("action") else "./"
    post_url = urljoin(resp.url, action)
    post_headers = {
        "Referer": resp.url,
        "Origin": "https://ecampus.psgtech.ac.in",
    }

    # Step 1: Trigger ASP.NET postback to switch radio selection to Staff (rdolst$2 -> value 'F')
    switch_payload = extract_hidden_fields(initial_soup)
    switch_payload.update(
        {
            "__EVENTTARGET": "rdolst$2",
            "__EVENTARGUMENT": "",
            "rdolst": "F",
        }
    )
    switch_resp = session.post(
        post_url,
        data=switch_payload,
        headers=post_headers,
        timeout=timeout,
        allow_redirects=True,
    )
    switch_resp.raise_for_status()
    staff_login_soup = BeautifulSoup(switch_resp.text, "html.parser")

    # Step 2: Submit Staff credentials
    staff_form = staff_login_soup.find("form")
    staff_action = staff_form.get("action") if staff_form and staff_form.get("action") else "./"
    staff_post_url = urljoin(switch_resp.url, staff_action)

    login_payload = extract_hidden_fields(staff_login_soup)
    login_payload.update(
        {
            "__EVENTTARGET": "",
            "__EVENTARGUMENT": "",
            "rdolst": "F",
            "txtusercheck": staff_id.strip(),
            "txtpwdcheck": password,
            "abcd3": "Login",
        }
    )
    post_resp = session.post(
        staff_post_url,
        data=login_payload,
        headers={
            "Referer": switch_resp.url,
            "Origin": "https://ecampus.psgtech.ac.in",
        },
        timeout=timeout,
        allow_redirects=True,
    )
    post_resp.raise_for_status()
    landing_soup = BeautifulSoup(post_resp.text, "html.parser")

    if _is_login_page(post_resp.url, landing_soup):
        err_msg = _extract_login_error(landing_soup)
        raise LoginError(
            f"Staff login failed{f': {err_msg}' if err_msg else ' (check Staff ID and Password)'}."
        )

    return post_resp.url, landing_soup


def find_roll_selector_form(
    soup: BeautifulSoup,
    page_url: str,
) -> Optional[Tuple[str, str, Optional[Tuple[str, str]], Optional[str]]]:
    """Detect the post-staff-login Roll No entry form.

    Returns (post_url, roll_input_name, submit_button_kv, postback_target) or None if not found.
    - submit_button_kv is (name, value) for <input type="submit"> / <button>.
    - postback_target is the __EVENTTARGET string if submission uses __doPostBack.
    """
    form = soup.find("form")
    if not form:
        return None

    action = form.get("action") or ""
    post_url = urljoin(page_url, action) if action else page_url

    # Find candidate text inputs for Roll No
    text_inputs: List[Tag] = []
    for inp in form.find_all("input"):
        inp_type = (inp.get("type") or "text").lower()
        name = inp.get("name") or ""
        if inp_type in {"text", "search"} and name:
            text_inputs.append(inp)

    if not text_inputs:
        return None

    def score_input(inp: Tag) -> int:
        ident = f"{inp.get('name', '')} {inp.get('id', '')} {inp.get('placeholder', '')}".lower()
        score = 0
        if "roll" in ident:
            score += 50
        if "stud" in ident or "reg" in ident or "rno" in ident:
            score += 25
        if "txt" in ident:
            score += 10
        if any(bad in ident for bad in ("search", "date", "captcha")):
            score -= 20
        return score

    roll_input = max(text_inputs, key=score_input)
    roll_input_name = roll_input["name"]

    # Find candidate submit button (excluding sign out / logout / refresh / cancel)
    submit_candidates: List[Tuple[int, str, str]] = []
    for btn in form.find_all(["input", "button"]):
        b_type = (btn.get("type") or "").lower()
        if btn.name == "input" and b_type not in {"submit", "image"}:
            continue
        if btn.name == "button" and b_type not in {"", "submit"}:
            continue
        b_name = btn.get("name") or ""
        b_val = btn.get("value") or _clean_text(btn.get_text(" ", strip=True))
        if not b_name:
            continue
        ident = f"{b_name} {btn.get('id', '')} {b_val}".lower()
        if any(bad in ident for bad in ("signout", "sign out", "logout", "refresh", "cancel", "reset", "clear")):
            continue
        score = 0
        if any(good in ident for good in ("submit", "ok", "go", "view", "show", "get", "login", "next", "continue", "proceed", "enter")):
            score += 30
        if "btn" in ident or "button" in ident:
            score += 10
        submit_candidates.append((score, b_name, b_val))

    if submit_candidates:
        submit_candidates.sort(key=lambda item: item[0], reverse=True)
        _, b_name, b_val = submit_candidates[0]
        return post_url, roll_input_name, (b_name, b_val), None

    # Fallback: ASP.NET LinkButton using __doPostBack
    for link in form.find_all("a", href=True):
        href = link["href"]
        text = _clean_text(link.get_text(" ", strip=True)).lower()
        if any(bad in text for bad in ("sign out", "logout", "cancel", "forgot")):
            continue
        match = re.search(r"__doPostBack\(['\"]([^'\"]+)['\"]", href)
        if match:
            target = match.group(1)
            if "signout" not in target.lower():
                return post_url, roll_input_name, None, target

    return post_url, roll_input_name, None, None


def select_student_as_staff(
    session: requests.Session,
    roll_prompt_url: str,
    roll_prompt_soup: BeautifulSoup,
    roll_no: str,
    timeout: int = 20,
) -> Tuple[str, str]:
    """Submit a student's Roll No on the post-staff-login page and return (response_url, response_html)."""
    detected = find_roll_selector_form(roll_prompt_soup, roll_prompt_url)
    if detected is None:
        raise ParseError(
            "Could not find the Roll No input form after Staff login. "
            "Inspect debug_staff_landing.html to see the page structure."
        )

    post_url, roll_input_name, submit_kv, postback_target = detected
    payload = extract_hidden_fields(roll_prompt_soup)
    payload[roll_input_name] = roll_no.strip().upper()
    if submit_kv:
        payload[submit_kv[0]] = submit_kv[1]
        payload.setdefault("__EVENTTARGET", "")
        payload.setdefault("__EVENTARGUMENT", "")
    elif postback_target:
        payload["__EVENTTARGET"] = postback_target
        payload["__EVENTARGUMENT"] = ""

    resp = session.post(
        post_url,
        data=payload,
        headers={
            "Referer": roll_prompt_url,
            "Origin": "https://ecampus.psgtech.ac.in",
        },
        timeout=timeout,
        allow_redirects=True,
    )
    resp.raise_for_status()
    resp_soup = BeautifulSoup(resp.text, "html.parser")

    if _is_login_page(resp.url, resp_soup):
        raise LoginError("Session expired while selecting student Roll No.")

    # Check if the page stayed on the roll prompt with an explicit error message
    err_msg = _extract_login_error(resp_soup)
    if err_msg and not resp_soup.find("table", id=re.compile(r"dgresult", re.I)):
        raise ParseError(f"Portal rejected Roll No '{roll_no}': {err_msg}")

    return resp.url, resp.text


def parse_roll_numbers(raw_items: List[str]) -> List[str]:
    """Parse roll numbers from CLI args, comma/space-separated text, or ranges like 25Z201-25Z210."""
    tokens: List[str] = []
    for item in raw_items:
        for part in re.split(r"[\s,;]+", item.strip()):
            if part:
                tokens.append(part.upper())

    result: List[str] = []
    seen = set()

    def add_roll(roll: str) -> None:
        if roll and roll not in seen:
            seen.add(roll)
            result.append(roll)

    for token in tokens:
        # Support inclusive range with matching prefix, e.g., 25Z201-25Z210 or 25Z201-210
        range_match = re.match(r"^([A-Za-z0-9]*?)(\d+)-([A-Za-z0-9]*?)(\d+)$", token)
        if range_match:
            prefix1, start_s, prefix2, end_s = range_match.groups()
            if not prefix2 or prefix2 == prefix1:
                start_n = int(start_s)
                end_n = int(end_s)
                if start_n <= end_n and (end_n - start_n) <= 500:
                    width = max(len(start_s), len(end_s))
                    for n in range(start_n, end_n + 1):
                        add_roll(f"{prefix1}{str(n).zfill(width)}")
                    continue
        add_roll(token)

    return result


def load_roll_numbers_from_file(path: Path) -> List[str]:
    """Load roll numbers from a text file (one per line, or comma/space-separated; # comments ignored)."""
    lines: List[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        cleaned = line.split("#", 1)[0].strip()
        if cleaned:
            lines.append(cleaned)
    return parse_roll_numbers(lines)


def fetch_results_page(
    session: requests.Session,
    timeout: int = 20,
) -> Tuple[str, str]:
    """Fetch FrmEpsStudResult.aspx using an authenticated session."""
    resp = session.get(RESULT_URL, timeout=timeout, allow_redirects=True)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    if _is_login_page(resp.url, soup):
        raise LoginError(
            "Redirected back to login page when accessing FrmEpsStudResult.aspx. "
            "Authentication failed or session expired."
        )
    return resp.url, resp.text


def _clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\xa0", " ")).strip()


def _looks_like_label(text: str) -> bool:
    t = _clean_text(text).lower().rstrip(":").strip()
    return t in {
        "",
        "name",
        "student name",
        "stud name",
        "roll no",
        "rollno",
        "roll number",
        "register no",
        "reg no",
    }


def extract_student_info(
    result_soup: BeautifulSoup,
    fallback_soup: Optional[BeautifulSoup] = None,
    default_roll_no: str = "",
) -> Tuple[str, str]:
    """Extract (roll_no, student_name) from the results page or post-login page."""
    soups = [s for s in (result_soup, fallback_soup) if s is not None]

    roll_no = ""
    name = ""

    for soup in soups:
        if not name:
            name = _find_student_name(soup)
        if not roll_no:
            roll_no = _find_roll_no(soup)
        if name and roll_no:
            break

    if not roll_no:
        roll_no = default_roll_no.strip().upper()
    return roll_no, name


def _find_student_name(soup: BeautifulSoup) -> str:
    # 0. Exact PSG Tech FrmEpsStudResult.aspx controls:
    #    <span id="Label3">Name :</span><span id="Label5">STUDENT NAME</span>
    #    <span id="Title1_LblStaffName">STUDENT NAME ( 25Z209 )</span>
    label5 = soup.find("span", id="Label5")
    if label5:
        val = _clean_text(label5.get_text(" ", strip=True))
        if val and not _looks_like_label(val):
            return val

    header_name = soup.find("span", id=re.compile(r"LblStaffName$", re.I))
    if header_name:
        raw = _clean_text(header_name.get_text(" ", strip=True))
        cleaned = re.sub(r"\s*\([^)]*\)\s*$", "", raw).strip()
        if cleaned and not _looks_like_label(cleaned):
            return cleaned

    # 1. Check common ASP.NET label IDs
    id_patterns = [
        re.compile(r"lbl.*stud.*name", re.I),
        re.compile(r"lbl.*name", re.I),
        re.compile(r"stud.*name", re.I),
        re.compile(r"sname", re.I),
    ]
    for pattern in id_patterns:
        for el in soup.find_all(["span", "label", "td", "div", "b", "strong"], id=pattern):
            text = _clean_text(el.get_text(" ", strip=True))
            # Strip leading "Name:" or "Welcome" prefixes if embedded
            cleaned = re.sub(r"^(?:student\s*)?name\s*[:\-]\s*", "", text, flags=re.I)
            cleaned = re.sub(r"^welcome\s*[,:\-]?\s*", "", cleaned, flags=re.I)
            cleaned = re.sub(r"\s*\([^)]*\)\s*$", "", cleaned).strip()
            if cleaned and not _looks_like_label(cleaned) and "login" not in cleaned.lower():
                return cleaned

    # 2. Check table key-value cells (e.g., <td>Name</td><td>JOHN DOE</td> or <td>Name</td><td>:</td><td>JOHN DOE</td>)
    for row in soup.find_all("tr"):
        cells = row.find_all(["td", "th"], recursive=False)
        for idx, cell in enumerate(cells):
            label = _clean_text(cell.get_text(" ", strip=True)).lower().rstrip(":").strip()
            if label in {"name", "student name", "stud name", "name of the student"}:
                for next_cell in cells[idx + 1 : idx + 3]:
                    val = _clean_text(next_cell.get_text(" ", strip=True)).lstrip(":-").strip()
                    if not val:
                        continue
                    if not _looks_like_label(val):
                        return val
                    break

    # 3. Check inline text patterns like "Student Name : JOHN DOE" or "Welcome JOHN DOE"
    full_text = "\n".join(
        _clean_text(line) for line in soup.get_text("\n").splitlines() if _clean_text(line)
    )
    for regex in (
        r"(?:student\s+name|name\s+of\s+the\s+student)\s*[:\-]\s*([A-Za-z][A-Za-z .]{1,80})",
        r"\bname\s*[:\-]\s*([A-Za-z][A-Za-z .]{1,80})",
        r"\bwelcome\s+([A-Za-z][A-Za-z .]{1,80})",
    ):
        match = re.search(regex, full_text, re.I)
        if match:
            candidate = _clean_text(match.group(1))
            # Stop if another field label leaked into the same line
            candidate = re.split(
                r"\b(?:roll\s*no|reg\s*no|programme|program|branch|semester|dept|department|to\s+students\s+zone)\b",
                candidate,
                maxsplit=1,
                flags=re.I,
            )[0].strip(" :-,")
            if candidate and not _looks_like_label(candidate):
                return candidate

    return ""


def _find_roll_no(soup: BeautifulSoup) -> str:
    # 0. Exact PSG Tech FrmEpsStudResult.aspx controls:
    #    <span id="Label7">Roll No :</span> <span id="Label8">25Z209</span>
    #    <span id="Title1_LblStaffName">STUDENT NAME ( 25Z209 )</span>
    label8 = soup.find("span", id="Label8")
    if label8:
        val = _clean_text(label8.get_text(" ", strip=True))
        if val and re.match(r"^[A-Za-z0-9]{4,15}$", val):
            return val.upper()

    header_name = soup.find("span", id=re.compile(r"LblStaffName$", re.I))
    if header_name:
        raw = _clean_text(header_name.get_text(" ", strip=True))
        match = re.search(r"\(\s*([A-Za-z0-9]{4,15})\s*\)", raw)
        if match:
            return match.group(1).upper()

    id_patterns = [
        re.compile(r"lbl.*roll", re.I),
        re.compile(r"roll.*no", re.I),
    ]
    for pattern in id_patterns:
        for el in soup.find_all(["span", "label", "td", "div"], id=pattern):
            text = _clean_text(el.get_text(" ", strip=True))
            cleaned = re.sub(r"^roll\s*(?:no|number)?\s*[:\-]\s*", "", text, flags=re.I).strip()
            if cleaned and not _looks_like_label(cleaned) and re.match(r"^[A-Za-z0-9]{4,15}$", cleaned):
                return cleaned.upper()

    for row in soup.find_all("tr"):
        cells = row.find_all(["td", "th"], recursive=False)
        for idx, cell in enumerate(cells):
            label = _clean_text(cell.get_text(" ", strip=True)).lower().rstrip(":").strip()
            if label in {"roll no", "rollno", "roll number", "register no", "reg no"}:
                for next_cell in cells[idx + 1 : idx + 3]:
                    val = _clean_text(next_cell.get_text(" ", strip=True)).lstrip(":-").strip()
                    if not val:
                        continue
                    if re.match(r"^[A-Za-z0-9]{4,15}$", val):
                        return val.upper()
                    break

    return ""


def _normalize_header(header: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", _clean_text(header).lower()).strip()


def _map_columns(headers: List[str]) -> Dict[str, int]:
    """Map semantic column roles to indices from a table's header cells."""
    normalized = [_normalize_header(raw) for raw in headers]
    has_title_col = any(
        h in {"title", "course title", "course name", "subject name", "subject title"}
        for h in normalized
    )

    col_map: Dict[str, int] = {}
    for idx, h in enumerate(normalized):
        if not h:
            continue
        if "semester" in h or "sem" in h.split() or h in {"sem trim", "sem", "sem no"}:
            col_map.setdefault("semester", idx)
        elif any(k in h for k in ("course code", "sub code", "subject code", "course no")) or h == "code":
            col_map.setdefault("course_code", idx)
        elif h == "course" and has_title_col:
            # PSG Tech DgResult uses "Course" for code and "Title" for course title
            col_map.setdefault("course_code", idx)
        elif any(k in h for k in ("course title", "course name", "subject name", "subject title")) or h in {
            "title",
            "subject",
            "course",
        }:
            col_map.setdefault("course_title", idx)
        elif "credit" in h or h in {"cr", "c"}:
            # PSG Tech DgResult labels the credits column "Credit Point"
            col_map.setdefault("credits", idx)
        elif "grade point" in h or h in {"gp", "point", "points"}:
            col_map.setdefault("grade_point", idx)
        elif "grade" in h or h == "grd":
            col_map.setdefault("grade", idx)
        elif h in {"mark", "marks"} or "mark" in h:
            # PSG Tech DgResult uses "Mark" for "<grade_point> <letter_grade>" (e.g. "9 A+", "10 S", "Completed")
            col_map.setdefault("mark", idx)
        elif "result" in h or h in {"status", "res"}:
            col_map.setdefault("result", idx)
    return col_map


def _parse_mark_cell(text: str) -> Tuple[str, Optional[float]]:
    """Parse PSG Tech 'Mark' cell values like '9 A+', '10 S', 'Completed', or 'RA'.

    Returns (letter_grade_or_text, numeric_grade_point_or_None).
    """
    cleaned = _clean_text(text)
    if not cleaned:
        return "", None

    upper = cleaned.upper()
    if upper in EXCLUDED_GRADES:
        return upper, None

    # Pattern like "10 S", "9 A+", "8 A", "0 RA"
    match = re.match(r"^(\d+(?:\.\d+)?)\s+([A-Za-z][A-Za-z+\-]*)$", cleaned)
    if match:
        gp = float(match.group(1))
        grade = match.group(2).upper()
        return grade, gp

    # Pattern like "A+ 9"
    match_rev = re.match(r"^([A-Za-z][A-Za-z+\-]*)\s+(\d+(?:\.\d+)?)$", cleaned)
    if match_rev:
        grade = match_rev.group(1).upper()
        gp = float(match_rev.group(2))
        return grade, gp

    # Pure letter grade (e.g., "S", "A+", "RA")
    if re.match(r"^[A-Za-z][A-Za-z+\-]*$", cleaned):
        return upper, GRADE_POINTS.get(upper)

    # Pure numeric grade point (e.g., "9", "10")
    num = _parse_float(cleaned)
    if num is not None and 0.0 <= num <= 10.0:
        return upper, num

    return upper, None


def _parse_float(value: str) -> Optional[float]:
    text = _clean_text(value)
    match = re.search(r"\d+(?:\.\d+)?", text)
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def parse_results_table(soup: BeautifulSoup) -> List[CourseResult]:
    """Locate and parse the semester results table from FrmEpsStudResult.aspx."""
    best_candidate: Optional[Tuple[int, Tag, int, Dict[str, int]]] = None

    for table in soup.find_all("table"):
        # Skip layout wrapper tables that contain nested data tables
        rows = table.find_all("tr")
        if len(rows) < 2:
            continue

        # Check the first few rows for a recognizable header row
        for header_idx in range(min(3, len(rows))):
            header_cells = rows[header_idx].find_all(["th", "td"], recursive=False)
            if len(header_cells) < 2:
                continue
            header_texts = [_clean_text(c.get_text(" ", strip=True)) for c in header_cells]
            col_map = _map_columns(header_texts)

            # Must have at least grade/mark/grade_point and a course identifier
            has_grade = "grade" in col_map or "grade_point" in col_map or "mark" in col_map
            has_course = "course_code" in col_map or "course_title" in col_map
            if not (has_grade and has_course):
                continue

            # Score candidate: prefer innermost tables with more recognized columns
            nested_tables = len(table.find_all("table"))
            score = len(col_map) * 10 - nested_tables * 20
            table_id = (table.get("id") or "").lower()
            if table_id == "dgresult":
                score += 50
            elif any(k in table_id for k in ("result", "dg", "gv", "grid")):
                score += 15

            if best_candidate is None or score > best_candidate[0]:
                best_candidate = (score, table, header_idx, col_map)
            break

    if best_candidate is None:
        raise ParseError(
            "Could not locate a results table on FrmEpsStudResult.aspx. "
            "Run with --debug to inspect the downloaded HTML."
        )

    _, table, header_idx, col_map = best_candidate
    rows = table.find_all("tr")
    courses: List[CourseResult] = []
    current_semester = ""

    for row in rows[header_idx + 1 :]:
        # Ignore nested table rows if any
        if row.find_parent("table") != table:
            continue
        cells = row.find_all(["td", "th"], recursive=False)
        if len(cells) < 2:
            continue

        def get_cell(key: str) -> str:
            idx = col_map.get(key)
            if idx is None or idx >= len(cells):
                return ""
            return _clean_text(cells[idx].get_text(" ", strip=True))

        course_code = get_cell("course_code")
        course_title = get_cell("course_title")
        result_status = get_cell("result").upper()
        sem_cell = get_cell("semester")
        if sem_cell:
            current_semester = sem_cell
        semester = current_semester
        credits_val = _parse_float(get_cell("credits")) if "credits" in col_map else None

        if "mark" in col_map and "grade" not in col_map:
            grade, gp_val = _parse_mark_cell(get_cell("mark"))
        else:
            grade = get_cell("grade").upper()
            gp_val = _parse_float(get_cell("grade_point")) if "grade_point" in col_map else None
            if gp_val is None and grade:
                parsed_grade, parsed_gp = _parse_mark_cell(grade)
                if parsed_gp is not None:
                    grade, gp_val = parsed_grade, parsed_gp

        if gp_val is None and result_status in {"RA", "FAIL", "U", "SA", "AB"}:
            gp_val = 0.0
            if not grade or grade in {"-", "--"}:
                grade = result_status

        # Skip empty or summary/total rows
        combined = f"{course_code} {course_title}".strip().lower()
        if not combined or any(
            combined.startswith(prefix)
            for prefix in ("total", "sgpa", "cgpa", "gpa", "note", "*")
        ):
            continue
        if not grade and gp_val is None:
            continue

        courses.append(
            CourseResult(
                course_code=course_code,
                course_title=course_title,
                grade=grade,
                credits=credits_val,
                grade_point=gp_val,
                semester=semester,
                result_status=result_status,
            )
        )

    if not courses:
        raise ParseError(
            "Found the results table header, but no course rows were extracted."
        )

    return courses


def load_credits_cache(path: Path) -> Dict[str, float]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {str(k).upper(): float(v) for k, v in data.items()}
    except Exception:
        return {}


def save_credits_cache(path: Path, cache: Dict[str, float]) -> None:
    path.write_text(json.dumps(cache, indent=2, sort_keys=True), encoding="utf-8")


def resolve_missing_credits(
    courses: List[CourseResult],
    credits_cache_path: Path = DEFAULT_CREDITS_CACHE,
    interactive: bool = True,
) -> None:
    """Populate missing credits from credits.json or interactive user prompts."""
    missing = [c for c in courses if c.credits is None]
    if not missing:
        return

    cache = load_credits_cache(credits_cache_path)
    cache_updated = False

    for course in missing:
        key = (course.course_code or course.course_title).upper()
        if key in cache:
            course.credits = cache[key]
            continue

        if not interactive:
            raise ParseError(
                f"Credits column not found on results page and no cached credit for '{key}'. "
                f"Add '{key}' to {credits_cache_path} or run interactively."
            )

        if not cache_updated:
            print(
                "\nNote: The results table does not include a Credits column. "
                "Please enter credits for each course (they will be saved to "
                f"{credits_cache_path} for future runs):"
            )

        label = (
            f"{course.course_code} - {course.course_title}"
            if course.course_code and course.course_title
            else (course.course_code or course.course_title)
        )
        while True:
            raw = input(f"  Credits for {label} (Grade: {course.grade}) [0 to exclude]: ").strip()
            try:
                val = float(raw)
                if val < 0:
                    print("  Credits cannot be negative.")
                    continue
                course.credits = val
                if key:
                    cache[key] = val
                    cache_updated = True
                break
            except ValueError:
                print("  Please enter a valid number (e.g., 3, 4, 1.5, or 0).")

    if cache_updated:
        save_credits_cache(credits_cache_path, cache)


def get_grade_point(course: CourseResult) -> Optional[float]:
    """Return the numeric grade point for a course, or None if excluded from SGPA."""
    if course.grade_point is not None:
        return course.grade_point

    grade = course.grade.strip().upper()
    if grade in EXCLUDED_GRADES:
        return None
    if grade in GRADE_POINTS:
        return GRADE_POINTS[grade]
    # Handle numeric grade directly (e.g., "10", "9")
    num = _parse_float(grade)
    if num is not None and 0.0 <= num <= 10.0:
        return num
    return None


def calculate_sgpa(courses: List[CourseResult]) -> Tuple[float, float, float]:
    """Calculate SGPA = sum(credits * grade_point) / sum(credits).

    Returns (sgpa, total_credit_points, total_credits).
    Zero-credit courses and pass-only/excluded grades are excluded from the average.
    """
    total_credit_points = 0.0
    total_credits = 0.0

    for course in courses:
        credits = course.credits
        if credits is None or credits <= 0:
            continue
        gp = get_grade_point(course)
        if gp is None:
            continue
        total_credit_points += credits * gp
        total_credits += credits

    if total_credits == 0:
        raise ValueError(
            "Total credit weight is 0; cannot calculate SGPA. "
            "Check that courses have positive credits and recognized grades."
        )

    sgpa = round(total_credit_points / total_credits, 2)
    return sgpa, total_credit_points, total_credits


def filter_semester(courses: List[CourseResult], interactive: bool = True) -> List[CourseResult]:
    """If multiple semesters appear in the table, let the user pick one (default: latest)."""
    semesters: List[str] = []
    for c in courses:
        sem = c.semester.strip()
        if sem and sem not in semesters:
            semesters.append(sem)

    if len(semesters) <= 1:
        return courses

    if not interactive:
        latest = semesters[-1]
        return [c for c in courses if c.semester.strip() == latest]

    print(f"\nMultiple semesters found: {', '.join(semesters)}")
    choice = input(
        f"Enter semester to calculate SGPA for (press Enter for '{semesters[-1]}', or 'all'): "
    ).strip()
    if not choice:
        target = semesters[-1]
        return [c for c in courses if c.semester.strip() == target]
    if choice.lower() == "all":
        return courses
    matched = [c for c in courses if c.semester.strip().lower() == choice.lower()]
    if not matched:
        print(f"Semester '{choice}' not found; defaulting to '{semesters[-1]}'.")
        target = semesters[-1]
        return [c for c in courses if c.semester.strip() == target]
    return matched


def save_to_excel(
    output_path: Path,
    roll_no: str,
    name: str,
    sgpa: float,
) -> str:
    """Create or update an Excel workbook with columns: Roll No, Name, SGPA.

    Returns 'updated' if an existing row for roll_no was updated, else 'added'.
    """
    output_path = Path(output_path)

    if output_path.exists():
        wb = openpyxl.load_workbook(output_path)
        ws = wb.active
    else:
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "SGPA Results"
        ws.append(["Roll No", "Name", "SGPA"])

        header_fill = PatternFill(start_color="0D4F8B", end_color="0D4F8B", fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True, size=11)
        for col_idx in range(1, 4):
            cell = ws.cell(row=1, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")

    # Upsert by Roll No (case-insensitive)
    normalized_roll = roll_no.strip().upper()
    action = "added"
    target_row = None

    for row_idx in range(2, ws.max_row + 1):
        existing_roll = str(ws.cell(row=row_idx, column=1).value or "").strip().upper()
        if existing_roll == normalized_roll:
            target_row = row_idx
            action = "updated"
            break

    if target_row is None:
        target_row = ws.max_row + 1

    c_roll = ws.cell(row=target_row, column=1, value=normalized_roll)
    c_name = ws.cell(row=target_row, column=2, value=name.strip())
    c_sgpa = ws.cell(row=target_row, column=3, value=round(float(sgpa), 2))

    c_roll.alignment = Alignment(horizontal="center")
    c_name.alignment = Alignment(horizontal="left")
    c_sgpa.alignment = Alignment(horizontal="center")
    c_sgpa.number_format = "0.00"

    # Auto-fit column widths
    min_widths = {1: 15, 2: 28, 3: 12}
    for col_idx in range(1, 4):
        max_len = min_widths[col_idx]
        for row_idx in range(1, ws.max_row + 1):
            val = ws.cell(row=row_idx, column=col_idx).value
            if val is not None:
                max_len = max(max_len, len(str(val)) + 4)
        col_letter = openpyxl.utils.get_column_letter(col_idx)
        ws.column_dimensions[col_letter].width = max_len

    wb.save(output_path)
    return action


def print_summary(
    roll_no: str,
    name: str,
    courses: List[CourseResult],
    sgpa: float,
    total_points: float,
    total_credits: float,
) -> None:
    print("\n" + "=" * 78)
    print(f"Roll No : {roll_no}")
    print(f"Name    : {name or '(Not detected)'}")
    print("-" * 78)
    print(f"{'Code':<12} {'Course Title':<36} {'Cr':>5} {'Grade':>10} {'GP':>5}")
    print("-" * 78)
    for c in courses:
        gp = get_grade_point(c)
        cr_str = f"{c.credits:g}" if c.credits is not None else "-"
        gp_str = f"{gp:g}" if gp is not None else "-"
        title = (c.course_title[:33] + "...") if len(c.course_title) > 36 else c.course_title
        print(f"{c.course_code:<12} {title:<36} {cr_str:>5} {c.grade:>10} {gp_str:>5}")
    print("-" * 78)
    print(f"Total Credits: {total_credits:g} | Total Points: {total_points:g} | SGPA: {sgpa:.2f}")
    print("=" * 78)


def process_single_student(
    output_path: Path,
    credits_cache_path: Path,
    debug: bool = False,
) -> None:
    roll_no_input = input("Enter Roll No: ").strip()
    if not roll_no_input:
        print("Roll No cannot be empty.")
        return
    password = getpass.getpass("Enter Password: ")
    if not password:
        print("Password cannot be empty.")
        return

    session = create_session()
    print(f"\nLogging in as {roll_no_input}...")
    _, landing_soup = login(session, roll_no_input, password)
    print("Login successful! Fetching results...")

    _, result_html = fetch_results_page(session)
    if debug:
        debug_path = Path("debug_result.html")
        debug_path.write_text(result_html, encoding="utf-8")
        print(f"[debug] Saved results HTML to {debug_path.resolve()}")

    result_soup = BeautifulSoup(result_html, "html.parser")
    roll_no, name = extract_student_info(
        result_soup,
        fallback_soup=landing_soup,
        default_roll_no=roll_no_input,
    )

    if not name:
        name = input("Student Name could not be auto-detected. Enter Student Name: ").strip()

    try:
        courses = parse_results_table(result_soup)
    except ParseError:
        debug_path = Path("debug_result.html")
        debug_path.write_text(result_html, encoding="utf-8")
        print(
            f"\nSaved raw results page to {debug_path.resolve()} so you can inspect its HTML structure."
        )
        raise

    courses = filter_semester(courses, interactive=True)
    resolve_missing_credits(courses, credits_cache_path=credits_cache_path, interactive=True)
    sgpa, total_points, total_credits = calculate_sgpa(courses)

    print_summary(roll_no, name, courses, sgpa, total_points, total_credits)

    action = save_to_excel(output_path, roll_no, name, sgpa)
    print(f"\nRecord {action} in {output_path.resolve()} (Roll No: {roll_no}, Name: {name}, SGPA: {sgpa:.2f}).")


def process_local_html(
    html_path: Path,
    output_path: Path,
    credits_cache_path: Path,
    roll_no_override: str = "",
) -> None:
    """Parse a saved FrmEpsStudResult.aspx HTML file offline (useful for testing/debugging)."""
    html = html_path.read_text(encoding="utf-8", errors="replace")
    soup = BeautifulSoup(html, "html.parser")
    roll_no, name = extract_student_info(soup, default_roll_no=roll_no_override)
    if not roll_no:
        roll_no = input("Enter Roll No: ").strip()
    if not name:
        name = input("Enter Student Name: ").strip()

    courses = parse_results_table(soup)
    courses = filter_semester(courses, interactive=True)
    resolve_missing_credits(courses, credits_cache_path=credits_cache_path, interactive=True)
    sgpa, total_points, total_credits = calculate_sgpa(courses)
    print_summary(roll_no, name, courses, sgpa, total_points, total_credits)
    action = save_to_excel(output_path, roll_no, name, sgpa)
    print(f"\nRecord {action} in {output_path.resolve()}.")


def process_staff_batch(
    output_path: Path,
    credits_cache_path: Path,
    roll_numbers: Optional[List[str]] = None,
    debug: bool = False,
    delay: float = 0.5,
) -> None:
    """Log in once as Staff and extract SGPA for a list of student Roll Nos into Excel."""
    staff_id = input("Enter Staff ID / User ID: ").strip()
    if not staff_id:
        print("Staff ID cannot be empty.")
        return
    password = getpass.getpass("Enter Staff Password: ")
    if not password:
        print("Password cannot be empty.")
        return

    if not roll_numbers:
        raw = input(
            "Enter Roll Nos (comma/space separated, range like 25Z201-25Z210, or path to a .txt file): "
        ).strip()
        if not raw:
            print("No Roll Nos provided.")
            return
        maybe_path = Path(raw)
        if maybe_path.is_file():
            roll_numbers = load_roll_numbers_from_file(maybe_path)
        else:
            roll_numbers = parse_roll_numbers([raw])

    if not roll_numbers:
        print("No valid Roll Nos found.")
        return

    session = create_session()
    print(f"\nLogging in as Staff ({staff_id})...")
    roll_prompt_url, roll_prompt_soup = login_staff(session, staff_id, password)
    print(f"Staff login successful! Landing page: {roll_prompt_url}")

    if debug:
        staff_debug = Path("debug_staff_landing.html")
        staff_debug.write_text(str(roll_prompt_soup), encoding="utf-8")
        print(f"[debug] Saved staff landing HTML to {staff_debug.resolve()}")

    if find_roll_selector_form(roll_prompt_soup, roll_prompt_url) is None:
        staff_debug = Path("debug_staff_landing.html")
        staff_debug.write_text(str(roll_prompt_soup), encoding="utf-8")
        raise ParseError(
            "Could not auto-detect the Roll No input form on the post-staff-login page. "
            f"Saved the page HTML to {staff_debug.resolve()} so the form selector can be updated."
        )

    print(f"\nProcessing {len(roll_numbers)} Roll No(s): {', '.join(roll_numbers)}")
    succeeded: List[Tuple[str, str, float]] = []
    failed: List[Tuple[str, str]] = []

    for idx, target_roll in enumerate(roll_numbers, start=1):
        print(f"\n[{idx}/{len(roll_numbers)}] Fetching {target_roll}...")
        try:
            # Refresh the Roll No selector form before each student (after the first)
            if idx > 1:
                refresh_resp = session.get(roll_prompt_url, timeout=20, allow_redirects=True)
                refresh_resp.raise_for_status()
                refreshed_soup = BeautifulSoup(refresh_resp.text, "html.parser")
                if find_roll_selector_form(refreshed_soup, refresh_resp.url) is not None:
                    roll_prompt_url, roll_prompt_soup = refresh_resp.url, refreshed_soup
                else:
                    # Fallback: start a fresh staff session if portal locked session to previous student
                    session = create_session()
                    roll_prompt_url, roll_prompt_soup = login_staff(session, staff_id, password)

            _, post_roll_html = select_student_as_staff(
                session,
                roll_prompt_url,
                roll_prompt_soup,
                target_roll,
            )
            post_roll_soup = BeautifulSoup(post_roll_html, "html.parser")
            if debug and idx == 1:
                Path("debug_staff_after_roll.html").write_text(post_roll_html, encoding="utf-8")

            # If selecting the Roll No already landed on the results table, use it;
            # otherwise fetch FrmEpsStudResult.aspx in the now-impersonated session.
            if post_roll_soup.find("table", id=re.compile(r"dgresult", re.I)):
                result_html = post_roll_html
                result_soup = post_roll_soup
            else:
                _, result_html = fetch_results_page(session)
                result_soup = BeautifulSoup(result_html, "html.parser")

            if debug:
                debug_path = Path(f"debug_result_{target_roll}.html")
                debug_path.write_text(result_html, encoding="utf-8")

            roll_no, name = extract_student_info(
                result_soup,
                fallback_soup=post_roll_soup,
                default_roll_no=target_roll,
            )

            try:
                courses = parse_results_table(result_soup)
            except ParseError:
                if debug or idx == 1:
                    Path("debug_staff_landing.html").write_text(str(roll_prompt_soup), encoding="utf-8")
                    Path("debug_staff_after_roll.html").write_text(post_roll_html, encoding="utf-8")
                    debug_path = Path(f"debug_result_{target_roll}.html")
                    debug_path.write_text(result_html, encoding="utf-8")
                    print(
                        f"  Saved debug HTML files (debug_staff_landing.html, debug_staff_after_roll.html, "
                        f"{debug_path.name}) for inspection."
                    )
                raise

            # In batch mode, auto-pick latest semester if multiple appear
            courses = filter_semester(courses, interactive=False)
            resolve_missing_credits(courses, credits_cache_path=credits_cache_path, interactive=True)
            sgpa, total_points, total_credits = calculate_sgpa(courses)

            print_summary(roll_no, name, courses, sgpa, total_points, total_credits)
            action = save_to_excel(output_path, roll_no, name, sgpa)
            print(f"  -> Record {action} in {output_path.resolve()}")
            succeeded.append((roll_no, name, sgpa))
        except (LoginError, ParseError, ValueError, requests.RequestException) as exc:
            print(f"  [SKIP] {target_roll}: {exc}", file=sys.stderr)
            failed.append((target_roll, str(exc)))

        if idx < len(roll_numbers) and delay > 0:
            time.sleep(delay)

    print("\n" + "=" * 78)
    print(f"Batch Complete: {len(succeeded)} saved, {len(failed)} failed/skipped.")
    if failed:
        print("Failed / Skipped Roll Nos:")
        for rno, reason in failed:
            print(f"  - {rno}: {reason}")
    print(f"Excel saved at: {output_path.resolve()}")
    print("=" * 78)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Log into PSG Tech eCampus (studzone2), calculate SGPA, and save to Excel."
    )
    parser.add_argument(
        "--mode",
        choices=("student", "staff"),
        help="Login mode: 'student' (single login per student) or 'staff' (batch list of Roll Nos)",
    )
    parser.add_argument(
        "--staff",
        action="store_true",
        help="Shortcut for --mode staff",
    )
    parser.add_argument(
        "--roll-nos",
        nargs="+",
        help="Roll numbers for staff batch mode (e.g., --roll-nos 25Z201 25Z202 or 25Z201-25Z210)",
    )
    parser.add_argument(
        "--roll-file",
        type=Path,
        help="Text file containing Roll Nos (one per line or comma/space-separated) for staff batch mode",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"Output Excel file path (default: {DEFAULT_OUTPUT})",
    )
    parser.add_argument(
        "--credits-file",
        type=Path,
        default=DEFAULT_CREDITS_CACHE,
        help=f"JSON cache for course credits if not shown on result page (default: {DEFAULT_CREDITS_CACHE})",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.5,
        help="Delay in seconds between students in staff batch mode (default: 0.5)",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Save fetched HTML pages to debug_*.html files",
    )
    parser.add_argument(
        "--html-file",
        type=Path,
        help="Parse a locally saved results HTML file instead of logging in",
    )
    parser.add_argument(
        "--roll-no",
        default="",
        help="Optional Roll No override when using --html-file",
    )
    args = parser.parse_args()

    try:
        if args.html_file:
            process_local_html(args.html_file, args.output, args.credits_file, args.roll_no)
            return 0

        # Resolve batch roll numbers if supplied via CLI
        batch_rolls: List[str] = []
        if args.roll_file:
            batch_rolls.extend(load_roll_numbers_from_file(args.roll_file))
        if args.roll_nos:
            batch_rolls.extend(parse_roll_numbers(args.roll_nos))
        # Deduplicate while preserving order
        batch_rolls = list(dict.fromkeys(batch_rolls))

        mode = args.mode
        if args.staff or batch_rolls:
            mode = "staff"

        if mode is None:
            choice = input("Select Login Mode: [1] Student  [2] Staff (Batch Roll Nos) [1]: ").strip().lower()
            mode = "staff" if choice in {"2", "staff", "f"} else "student"

        if mode == "staff":
            try:
                process_staff_batch(
                    output_path=args.output,
                    credits_cache_path=args.credits_file,
                    roll_numbers=batch_rolls or None,
                    debug=args.debug,
                    delay=args.delay,
                )
            except (LoginError, ParseError, ValueError) as exc:
                print(f"\nError: {exc}", file=sys.stderr)
                return 1
            except requests.RequestException as exc:
                print(f"\nNetwork error: {exc}", file=sys.stderr)
                return 1
            return 0

        while True:
            try:
                process_single_student(args.output, args.credits_file, debug=args.debug)
            except (LoginError, ParseError, ValueError) as exc:
                print(f"\nError: {exc}", file=sys.stderr)
            except requests.RequestException as exc:
                print(f"\nNetwork error: {exc}", file=sys.stderr)

            again = input("\nExtract another student? [y/N]: ").strip().lower()
            if again not in {"y", "yes"}:
                break
        return 0
    except KeyboardInterrupt:
        print("\nCancelled.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
