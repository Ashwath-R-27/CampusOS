"""Shared parsing helpers: half-up rounding, date normalization, CAPTCHA detection, grading scale."""

from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from bs4 import BeautifulSoup

# PSG Tech circular (2025-26 admissions onwards, absolute grading)
PSG_2025_GRADE_POINTS: dict[str, float] = {
    "S": 10.0,
    "A+": 9.0,
    "A": 8.0,
    "B+": 7.0,
    "B": 6.5,
    "C+": 6.0,
    "C": 5.0,
    "U": 0.0,
    "SA": 0.0,
    "WC": 0.0,
    "W": 0.0,
    "RA": 0.0,
}


def round_half_up(value: float | Decimal, decimals: int = 2) -> float:
    """Deterministic decimal half-up rounding (fixes IEEE-754 44.885 -> 44.88 bugs)."""
    d = Decimal(str(value))
    quant = Decimal("1") if decimals <= 0 else Decimal("1." + "0" * decimals)
    rounded = d.quantize(quant, rounding=ROUND_HALF_UP)
    return float(rounded) if decimals > 0 else float(int(rounded))


def clean_ws(text: str | None) -> str:
    if not text:
        return ""
    return " ".join(text.replace("\xa0", " ").split()).strip()


def parse_optional_float(raw: str | None) -> float | None:
    s = clean_ws(raw)
    if not s or s in ("-", "--", "*", "NA", "N/A", "AB"):
        return None
    cleaned = s.replace("%", "").strip()
    try:
        return float(cleaned)
    except ValueError:
        return None


def parse_optional_int(raw: str | None) -> int | None:
    val = parse_optional_float(raw)
    if val is None:
        return None
    return int(round(val))


def parse_portal_percent(raw: str | None) -> int | float | None:
    """
    Parses a portal percentage value while preserving exact integer values as int
    (e.g. '84' -> 84, '67' -> 67, '100' -> 100) and decimals as float ('85.42' -> 85.42).
    """
    s = clean_ws(raw)
    if not s or s in ("-", "--", "*", "NA", "N/A", "AB"):
        return None
    cleaned = s.replace("%", "").strip()
    try:
        val = float(cleaned)
    except ValueError:
        return None
    if val.is_integer():
        return int(val)
    return val


def parse_portal_date(raw: str | None) -> str | None:
    """
    Parses PSG Tech portal date formats into ISO YYYY-MM-DD:
    - '07-12-2026', '20-12-2026' (DD-MM-YYYY — primary Studzone attendance format)
    - '16/12/2026'
    - '01/DEC/26', '01/DEC/2026'
    - '07-Jul-2026', '07 Jul 2026'
    - '2026-12-09'
    """
    s = clean_ws(raw)
    if not s or s in ("-", "--", "*"):
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return s

    formats = (
        "%d-%m-%Y",
        "%d/%m/%Y",
        "%d/%b/%y",
        "%d/%b/%Y",
        "%d-%b-%y",
        "%d-%b-%Y",
        "%d %b %Y",
        "%d %B %Y",
        "%Y/%m/%d",
    )
    for fmt in formats:
        try:
            dt = datetime.strptime(s, fmt)
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def detect_active_captcha(html: str) -> list[str]:
    """
    Detects active CAPTCHA challenges (third-party widgets, captcha text inputs, or visible
    captcha images with non-empty src). Ignores studzone2's dormant hidden placeholder table.
    """
    soup = BeautifulSoup(html, "lxml")
    findings: list[str] = []

    for el in soup.find_all(["div", "iframe", "script"]):
        cls = " ".join(el.get("class") or []).lower()
        src = (el.get("src") or "").lower()
        if any(
            k in cls or k in src
            for k in (
                "g-recaptcha",
                "h-captcha",
                "cf-turnstile",
                "recaptcha/api",
                "hcaptcha.com",
                "challenges.cloudflare.com/turnstile",
            )
        ):
            findings.append(f"widget:{el.name}")

    for inp in soup.find_all("input"):
        itype = (inp.get("type") or "text").lower()
        if itype == "hidden":
            continue
        ident = (
            f"{inp.get('name') or ''} {inp.get('id') or ''} {inp.get('placeholder') or ''}"
        ).lower()
        if "captcha" in ident:
            findings.append(f"input:{inp.get('name') or inp.get('id')}")

    for img in soup.find_all("img"):
        src = clean_ws(img.get("src"))
        iid = (img.get("id") or "").lower()
        if ("captcha" in iid or "captcha" in src.lower()) and src:
            hidden = False
            for parent in img.parents:
                style = (parent.get("style") or "").replace(" ", "").lower()
                if "visibility:hidden" in style or "display:none" in style:
                    hidden = True
                    break
            if not hidden:
                findings.append(f"img:{iid or 'captcha'}")

    return sorted(set(findings))


def extract_studzone1_student_header(soup: BeautifulSoup) -> dict[str, str]:
    """Extracts Roll No, Name, Program, Sem No from .student-info banner cards on studzone1."""
    info: dict[str, str] = {}
    for block in soup.select(".student-info"):
        label_el = block.find("label")
        val_el = block.find("b")
        if label_el and val_el:
            key = clean_ws(label_el.get_text(" ", strip=True)).lower()
            val = clean_ws(val_el.get_text(" ", strip=True))
            if key and val:
                info[key] = val
    return info


def make_result(status: str, data: Any, message: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"status": status, "data": data}
    if message:
        out["message"] = message
    return out
