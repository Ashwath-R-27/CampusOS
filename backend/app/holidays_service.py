"""Deterministic holiday classification & 3-tier resolution (portal -> IN/TN fallback -> admin overrides).

Never uses an AI model to decide holiday dates.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import holidays as pyholidays

IST = timezone(timedelta(hours=5, minutes=30))

VALID_EFFECT_TYPES: tuple[str, ...] = (
    "diwali",
    "christmas",
    "new-year",
    "pongal",
    "ramzan",
    "holi",
    "national",
    "tamil-new-year",
    "temple-festive",
    "solemn",
    "festive",
    "none",
)

EFFECT_OPTIONS: list[dict[str, str]] = [
    {"id": "auto", "label": "Auto-detect from name"},
    {"id": "diwali", "label": "Diwali Lamps"},
    {"id": "holi", "label": "Holi Colors"},
    {"id": "ramzan", "label": "Ramzan / Eid Crescent"},
    {"id": "christmas", "label": "Christmas Snow"},
    {"id": "pongal", "label": "Pongal Harvest"},
    {"id": "new-year", "label": "New Year Confetti"},
    {"id": "national", "label": "National Day Tricolor"},
    {"id": "tamil-new-year", "label": "Tamil / Regional New Year"},
    {"id": "temple-festive", "label": "Traditional Festive"},
    {"id": "solemn", "label": "Solemn / Calm & Respectful"},
    {"id": "festive", "label": "General Festive"},
    {"id": "none", "label": "No Effect"},
]

_NAME_NORMALIZATIONS: dict[str, str] = {
    "ganthi jayanthi": "Gandhi Jayanti",
    "gandhi jayanthi": "Gandhi Jayanti",
    "mahatma gandhi's jayanti": "Gandhi Jayanti",
    "ramzon": "Ramzan",
    "id-ul-fitr": "Ramzan (Id-ul-Fitr)",
    "id-ul-zuha (bakrid)": "Bakrid (Id-ul-Zuha)",
    "new year": "New Year",
    "tamil new year": "Tamil New Year",
    "telugu new year": "Telugu New Year",
    "diwali (deepavali)": "Diwali",
}


def normalize_holiday_name(raw_name: str) -> str:
    cleaned = " ".join((raw_name or "").replace("\xa0", " ").split()).strip()
    mapped = _NAME_NORMALIZATIONS.get(cleaned.lower())
    return mapped or cleaned


def is_weekend_iso(date_iso: str) -> bool:
    try:
        dt = datetime.strptime(date_iso[:10], "%Y-%m-%d").date()
        return dt.weekday() >= 5  # 5 = Saturday, 6 = Sunday
    except ValueError:
        return False


def classify_holiday_effect(name: str) -> str:
    """
    Deterministically maps any holiday occasion name to a visual effect type.
    - Solemn days (Good Friday, Muharram, Gandhi Jayanti, etc.) -> 'solemn'
    - Known festivals & national days -> matching effect
    - Unknown occasions -> 'festive' (general festive design)
    - Plain weekend labels -> 'none'
    """
    low = (name or "").strip().lower()
    if not low or low in ("weekend", "saturday", "sunday"):
        return "none"

    # Solemn / calm days checked FIRST so Gandhi Jayanti doesn't match generic 'jayanti'
    if any(
        k in low
        for k in (
            "good friday",
            "muharram",
            "ashura",
            "gandhi",
            "martyr",
            "remembrance",
            "mourning",
            "condolence",
        )
    ):
        return "solemn"

    if any(k in low for k in ("republic day", "independence day")):
        return "national"

    if any(k in low for k in ("diwali", "deepavali", "karthigai")):
        return "diwali"

    if "holi" in low:
        return "holi"

    if any(k in low for k in ("christmas", "xmas")):
        return "christmas"

    if any(k in low for k in ("pongal", "thiruvalluvar", "uzhavar", "sankranti", "makar")):
        return "pongal"

    if any(k in low for k in ("ramzan", "ramzon", "ramadan", "id-ul", "eid", "bakrid", "milad")):
        return "ramzan"

    if any(
        k in low
        for k in ("puthandu", "tamil new year", "telugu new year", "ugadi", "onam", "vishu")
    ):
        return "tamil-new-year"

    if "new year" in low:
        return "new-year"

    if any(
        k in low
        for k in (
            "ganesh",
            "vinayaka",
            "ayudha",
            "ayutha",
            "dussehra",
            "vijayadashami",
            "ram navami",
            "janmashtami",
            "shivaratri",
            "thaipusam",
            "mahavir",
            "buddha",
            "guru nanak",
            "ambedkar",
            "navaratri",
            "saraswati",
            "lakshmi",
        )
    ):
        return "temple-festive"

    # General festive design for unknown / special occasions
    return "festive"


def get_india_tn_fallback_holidays(years: list[int]) -> list[dict[str, Any]]:
    """Loads India (Tamil Nadu) public holidays via the Python `holidays` package (marked tentative)."""
    clean_years = sorted({int(y) for y in years if 2000 <= int(y) <= 2100})
    if not clean_years:
        cur_y = datetime.now(IST).year
        clean_years = [cur_y - 1, cur_y, cur_y + 1]

    in_tn = pyholidays.country_holidays("IN", subdiv="TN", years=clean_years)
    items: list[dict[str, Any]] = []
    for d, raw_name in sorted(in_tn.items()):
        date_iso = d.strftime("%Y-%m-%d")
        pretty = normalize_holiday_name(str(raw_name))
        if not pretty:
            continue
        effect = classify_holiday_effect(pretty)
        items.append(
            {
                "date": date_iso,
                "name": pretty,
                "festivalTheme": effect if effect != "none" else None,
                "isHoliday": True,
                "hasDecoration": effect != "none",
                "isTentative": True,
                "source": "fallback",
                "note": "Tentative · India (Tamil Nadu)",
            }
        )
    return items


def resolve_holidays(
    portal_holidays: list[dict[str, Any]] | None = None,
    admin_overrides: list[dict[str, Any]] | None = None,
    *,
    years: list[int] | None = None,
    include_hidden: bool = False,
) -> list[dict[str, Any]]:
    """
    Deterministic 3-tier holiday resolution:
    1. Python `holidays` (India, Tamil Nadu) fallback — marked `isTentative: True`
    2. College portal academic schedule — takes priority over fallback (`isTentative: False`)
    3. Admin / Super Admin overrides & special occasions — highest priority (can add, correct, or hide)
    """
    if years is None:
        now_year = datetime.now(IST).year
        year_set = {now_year - 1, now_year, now_year + 1}
        for h in portal_holidays or []:
            d = str(h.get("date") or "")[:4]
            if d.isdigit():
                year_set.add(int(d))
        for ov in admin_overrides or []:
            d = str(ov.get("date") or "")[:4]
            if d.isdigit():
                year_set.add(int(d))
        years = sorted(year_set)

    by_date: dict[str, dict[str, Any]] = {}

    # Tier 1: India (Tamil Nadu) fallback marked tentative
    for fb in get_india_tn_fallback_holidays(years):
        by_date[fb["date"]] = fb

    # Tier 2: College portal calendar overrides fallback on matching dates
    for ph in portal_holidays or []:
        date_iso = str(ph.get("date") or "").strip()[:10]
        raw_name = str(ph.get("name") or "").strip()
        if not date_iso or not raw_name:
            continue
        pretty = normalize_holiday_name(raw_name)
        effect = classify_holiday_effect(pretty)
        by_date[date_iso] = {
            "date": date_iso,
            "name": pretty,
            "festivalTheme": effect if effect != "none" else None,
            "isHoliday": True,
            "hasDecoration": effect != "none",
            "isTentative": False,
            "source": "portal",
            "note": "PSG Tech Academic Schedule",
        }

    # Tier 3: Admin overrides & custom special-occasion holidays take highest priority
    for ov in admin_overrides or []:
        date_iso = str(ov.get("date") or "").strip()[:10]
        if not date_iso:
            continue
        base = by_date.get(date_iso)

        if ov.get("isHidden"):
            if include_hidden:
                hidden_name = (ov.get("name") or (base or {}).get("name") or "Hidden Holiday").strip()
                by_date[date_iso] = {
                    "date": date_iso,
                    "name": hidden_name,
                    "festivalTheme": (base or {}).get("festivalTheme"),
                    "isHoliday": False,
                    "hasDecoration": False,
                    "isTentative": bool((base or {}).get("isTentative", False)),
                    "source": (base or {}).get("source", "admin"),
                    "isHidden": True,
                    "isAdminOverride": True,
                    "note": "Hidden by admin",
                }
            else:
                by_date.pop(date_iso, None)
            continue

        chosen_name = normalize_holiday_name(
            str(ov.get("name") or (base or {}).get("name") or "College Holiday")
        )
        raw_effect = (ov.get("effectType") or "").strip().lower()
        if raw_effect and raw_effect != "auto" and raw_effect in VALID_EFFECT_TYPES:
            effect = raw_effect
        else:
            effect = classify_holiday_effect(chosen_name)

        by_date[date_iso] = {
            "date": date_iso,
            "name": chosen_name,
            "festivalTheme": effect if effect != "none" else None,
            "isHoliday": True,
            "hasDecoration": effect != "none",
            "isTentative": False,
            "source": "admin",
            "isHidden": False,
            "isAdminOverride": True,
            "note": "Admin Holiday",
        }

    # Enforce: plain weekends get no effect if any entry ever had a weekend-only label;
    # keep active holidays sorted chronologically.
    results = sorted(by_date.values(), key=lambda x: x["date"])
    return results


def is_date_blocked_for_attendance(
    date_iso: str,
    active_holidays: list[dict[str, Any]],
) -> bool:
    """Returns True if date_iso is a weekend or an active (non-hidden) holiday."""
    if is_weekend_iso(date_iso):
        return True
    holiday_dates = {h["date"] for h in active_holidays if h.get("isHoliday")}
    return date_iso in holiday_dates
