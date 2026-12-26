"""Parser for student profile & photo from studzone1 (/Home/Profile) and studzone2 (AttWfStudProfile.aspx)."""

from __future__ import annotations

import base64
import io
import re
from typing import Any
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from PIL import Image, UnidentifiedImageError

from app.parsers.common import clean_ws, make_result
from app.security import clean_portal_programme, compute_year_of_study, decode_roll_number

DATA_URI_RE = re.compile(
    r"^data:\s*([^;,\s]+)?(?:;[^,]*)*;\s*base64\s*,(.+)$",
    re.IGNORECASE | re.S,
)

MAX_PHOTO_BYTES = 10 * 1024 * 1024
Image.MAX_IMAGE_PIXELS = 25_000_000

_SUPPORTED_PIL_MIME: dict[str, str] = {
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
    "GIF": "image/gif",
    "BMP": "image/bmp",
}

_PLACEHOLDER_PATTERNS = (
    "user_profile",
    "user-profile",
    "default_user",
    "default-user",
    "default_avatar",
    "default-avatar",
    "nophoto",
    "no_photo",
    "no-photo",
    "noimage",
    "no_image",
    "no-image",
    "placeholder",
    "images/psg.png",
    "/psg.png",
    "logo",
    "captcha",
    "courseplan",
    "exam.svg",
)

SENSITIVE_LABELS = {
    "contact no",
    "mobile",
    "student mobile",
    "phone",
    "emergency contact no",
    "e-mail id",
    "email",
    "personal email",
    "address",
    "postal address",
    "guardian / parent",
    "parent / guardian",
    "date of birth",
    "dob",
    "aadhaar",
    "pan",
}


def detect_image_content_type_and_bytes(raw_bytes: bytes) -> tuple[bytes, str] | None:
    """
    Verifies that `raw_bytes` is a genuine supported image (JPEG, PNG, WebP, GIF, BMP)
    using actual binary decoding rather than trusting HTTP Content-Type headers.
    Converts BMP to PNG for universal browser compatibility under `nosniff`.
    Returns `(image_bytes, canonical_content_type)` or `None`.
    """
    if not raw_bytes or len(raw_bytes) < 24 or len(raw_bytes) > MAX_PHOTO_BYTES:
        return None

    head = raw_bytes[:64].lstrip()
    if head.startswith((b"<", b"{", b"[")):
        # Reject HTML error pages, XML/SVG, and JSON payloads
        return None

    try:
        with Image.open(io.BytesIO(raw_bytes)) as probe:
            fmt = (probe.format or "").upper()
            if fmt not in _SUPPORTED_PIL_MIME:
                return None
            probe.verify()
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError):
        return None

    if fmt == "BMP":
        try:
            with Image.open(io.BytesIO(raw_bytes)) as src:
                out = io.BytesIO()
                src.convert("RGB").save(out, format="PNG", optimize=True)
                return out.getvalue(), "image/png"
        except Exception:
            return None

    return raw_bytes, _SUPPORTED_PIL_MIME[fmt]


def is_placeholder_photo_url(src: str | None) -> bool:
    """Returns True for empty, non-image scheme, or known default/chrome placeholder URLs."""
    s = (src or "").strip()
    if not s:
        return True
    low = s.lower()
    if low.startswith(("javascript:", "about:", "blob:", "#")):
        return True
    if low.startswith("data:"):
        return False
    normalized = low.replace("\\", "/")
    path = urlsplit(normalized).path or normalized
    return any(tok in path for tok in _PLACEHOLDER_PATTERNS)


def _extract_raw_img_src(img: Any) -> str:
    """
    Extracts the real <img> src attribute preserving exact case and internal spaces
    (never collapsing whitespace inside filenames). Falls back to lazy attributes.
    """
    for attr in ("src", "data-src", "data-original"):
        val = img.get(attr)
        if isinstance(val, str):
            stripped = val.strip()
            if stripped:
                return stripped
    return ""


def decode_inline_photo(data_uri: str | None) -> tuple[bytes, str] | None:
    """
    Decodes an inline `data:...;base64,...` URI (case-insensitive, tolerating whitespace,
    missing '=' padding, or non-standard image MIME types) and validates actual image bytes.
    """
    if not data_uri:
        return None
    m = DATA_URI_RE.match(data_uri.strip())
    if not m:
        return None
    raw_b64 = re.sub(r"\s+", "", m.group(2))
    if not raw_b64:
        return None
    pad = len(raw_b64) % 4
    if pad:
        raw_b64 += "=" * (4 - pad)
    try:
        decoded = base64.b64decode(raw_b64, validate=False)
    except Exception:
        return None
    return detect_image_content_type_and_bytes(decoded)


def parse_studzone_profile(html: str) -> tuple[dict[str, Any], tuple[bytes, str] | None]:
    """
    Parses /studzone/Home/Profile returning (profile_dict, optional (photo_bytes, content_type)).
    Supports both inline base64 data URIs and real <img src> URLs (preserving case, spaces,
    relative paths, and file extensions) without constructing URLs from the roll number.
    """
    soup = BeautifulSoup(html, "lxml")
    card = soup.select_one(".profile-card")
    if not card:
        return {}, None

    name_el = card.select_one(".profile-name")
    role_el = card.select_one(".profile-role")
    name = clean_ws(name_el.get_text(" ", strip=True)) if name_el else ""
    portal_programme = clean_ws(role_el.get_text(" ", strip=True)) if role_el else ""

    photo_tuple: tuple[bytes, str] | None = None
    photo_candidates: list[str] = []
    seen_imgs: set[int] = set()

    def _collect_imgs(imgs: list[Any]) -> None:
        nonlocal photo_tuple
        for img in imgs:
            if id(img) in seen_imgs:
                continue
            seen_imgs.add(id(img))
            src = _extract_raw_img_src(img)
            if not src:
                continue
            if src.lower().startswith("data:"):
                if photo_tuple is None:
                    decoded = decode_inline_photo(src)
                    if decoded:
                        photo_tuple = decoded
            elif not is_placeholder_photo_url(src):
                if src not in photo_candidates:
                    photo_candidates.append(src)

    # Search in specificity order inside profile card, then fallback to profile-labeled images
    _collect_imgs(card.select(".profile-picture img"))
    _collect_imgs(card.select(".profile-circle img, .profile-header img, img.profile-img, img.profile-photo"))
    _collect_imgs(card.select("img"))
    if photo_tuple is None and not photo_candidates:
        fallback_imgs = []
        for img in soup.find_all("img"):
            ident = " ".join(
                [
                    str(img.get("id") or ""),
                    " ".join(img.get("class") or []),
                    str(img.get("alt") or ""),
                ]
            ).lower()
            if any(k in ident for k in ("profile", "photo", "stud", "avatar")):
                fallback_imgs.append(img)
        _collect_imgs(fallback_imgs)

    fields: dict[str, str] = {}
    for li in card.select("ul.profile-info li"):
        label_el = li.find("strong")
        val_el = li.find("span")
        if label_el and val_el:
            key = clean_ws(label_el.get_text(" ", strip=True))
            val = clean_ws(val_el.get_text(" ", strip=True))
            if key:
                fields[key] = val

    return (
        {
            "name": name,
            "portalProgramme": portal_programme,
            "fields": fields,
            "hasInlinePhoto": photo_tuple is not None,
            "photoSrc": photo_candidates[0] if photo_candidates else "",
            "photoCandidates": photo_candidates,
        },
        photo_tuple,
    )


def parse_studzone2_profile(html: str) -> dict[str, Any]:
    """Parses /studzone2/AttWfStudProfile.aspx academic, address, and student photo elements."""
    soup = BeautifulSoup(html, "lxml")
    academic: dict[str, str] = {}

    it_stud = soup.find("table", id="ItStud")
    if it_stud:
        for tr in it_stud.find_all("tr"):
            cells = [clean_ws(td.get_text(" ", strip=True)) for td in tr.find_all(["td", "th"])]
            # Pattern: [Label, ':', Value, Label2, ':', Value2]
            i = 0
            while i + 2 < len(cells):
                if cells[i + 1] == ":":
                    key = cells[i]
                    val = cells[i + 2]
                    if key and val:
                        academic[key] = val
                    i += 3
                else:
                    i += 1

    address_lines: list[str] = []
    contact_fields: dict[str, str] = {}
    guardian_name = ""

    dls_addr = soup.find("table", id="DlsAddr")
    if dls_addr:
        leaf_rows = [
            clean_ws(tr.get_text(" ", strip=True))
            for tr in dls_addr.find_all("tr")
            if not tr.find("table")
        ]
        leaf_rows = [r for r in leaf_rows if r]
        for idx, line in enumerate(leaf_rows):
            if ":" in line:
                k, v = line.split(":", 1)
                k_clean = clean_ws(k)
                v_clean = clean_ws(v)
                if k_clean and v_clean:
                    contact_fields[k_clean] = v_clean
            elif idx == 0:
                guardian_name = line
            else:
                address_lines.append(line)

    # Locate the real student photo <img> (handling case/ASP.NET naming container prefixes)
    photo_candidates: list[str] = []
    primary_imgs: list[Any] = []
    fallback_imgs: list[Any] = []

    for img in soup.find_all("img"):
        img_id = (img.get("id") or "").strip().lower()
        img_alt = (img.get("alt") or "").strip().lower()
        raw_src = _extract_raw_img_src(img)
        if not raw_src:
            continue
        if img_id.startswith("title1_") or is_placeholder_photo_url(raw_src):
            continue
        if img_id == "imgstud" or img_id.endswith("imgstud"):
            primary_imgs.append(raw_src)
        else:
            src_low = raw_src.lower()
            if (
                src_low.startswith("data:")
                or any(
                    k in src_low
                    for k in ("wfattstudphoto", "studphoto", "studentphoto", "photo", "/stud/", "/student/")
                )
                or any(k in img_id for k in ("stud", "photo", "pic"))
                or any(k in img_alt for k in ("student", "photo", "profile"))
            ):
                fallback_imgs.append(raw_src)

    for cand in primary_imgs + fallback_imgs:
        if cand not in photo_candidates:
            photo_candidates.append(cand)

    return {
        "academic": academic,
        "guardianName": guardian_name,
        "postalAddress": " ".join(address_lines),
        "contact": contact_fields,
        "photoSrc": photo_candidates[0] if photo_candidates else "",
        "photoCandidates": photo_candidates,
    }


def merge_profiles(
    roll_number: str,
    sz1: dict[str, Any] | None,
    sz2: dict[str, Any] | None,
    has_photo: bool,
) -> dict[str, Any]:
    """Merges studzone1 + studzone2 profile data into structured, sensitivity-tagged groups."""
    sz1 = sz1 or {}
    sz2 = sz2 or {}
    sz1_fields: dict[str, str] = sz1.get("fields", {})
    sz2_acad: dict[str, str] = sz2.get("academic", {})
    sz2_contact: dict[str, str] = sz2.get("contact", {})

    roll = (sz1_fields.get("Roll No") or sz2_acad.get("Rollno") or roll_number).strip().upper()
    raw_portal_programme = sz1.get("portalProgramme") or sz2_acad.get("Programme") or ""
    portal_programme = clean_portal_programme(raw_portal_programme)
    decoded = decode_roll_number(roll, portal_programme)

    full_name = sz1.get("name") or sz2_acad.get("Name") or roll
    sem_no_raw = sz1_fields.get("Sem No", "")
    sem_no = int(sem_no_raw) if sem_no_raw.isdigit() else None
    year_of_study = compute_year_of_study(sem_no)
    batch_str = decoded.batch or sz1_fields.get("Batch") or sz2_acad.get("Batch") or ""
    resident_status = sz1_fields.get("Resident Status") or sz2_acad.get("Resident-Status") or ""

    def field_item(label: str, value: str, sensitive: bool | None = None) -> dict[str, Any]:
        is_sens = (
            sensitive
            if sensitive is not None
            else label.strip().lower() in SENSITIVE_LABELS
        )
        return {"label": label, "value": value, "sensitive": is_sens}

    academic_items: list[dict[str, Any]] = [
        field_item("Roll Number", roll, False),
        field_item("Programme", decoded.programme, False),
    ]
    if portal_programme and portal_programme.lower() != decoded.programme.lower():
        academic_items.append(field_item("Portal Programme", portal_programme, False))
    if batch_str:
        academic_items.append(field_item("Batch", batch_str, False))
    if sem_no is not None:
        academic_items.append(field_item("Current Semester", str(sem_no), False))
    if year_of_study is not None:
        academic_items.append(field_item("Year of Study", f"Year {year_of_study}", False))
    if sz2_acad.get("Numeric RollNo"):
        academic_items.append(field_item("Numeric Roll No", sz2_acad["Numeric RollNo"], False))
    if resident_status:
        academic_items.append(field_item("Resident Status", resident_status, False))

    contact_items: list[dict[str, Any]] = []
    if sz1_fields.get("E-Mail ID"):
        contact_items.append(field_item("E-Mail ID", sz1_fields["E-Mail ID"], True))
    mobile = sz1_fields.get("Contact No") or sz2_contact.get("Student Mobile", "")
    if mobile:
        contact_items.append(field_item("Contact No", mobile, True))
    if sz1_fields.get("Emergency Contact No"):
        contact_items.append(
            field_item("Emergency Contact No", sz1_fields["Emergency Contact No"], True)
        )
    if sz2_contact.get("Phone"):
        contact_items.append(field_item("Phone", sz2_contact["Phone"], True))
    for k, v in sz2_contact.items():
        if k.lower() not in ("student mobile", "phone") and v:
            contact_items.append(field_item(k, v, True))

    personal_items: list[dict[str, Any]] = []
    if sz2.get("guardianName"):
        personal_items.append(field_item("Parent / Guardian", sz2["guardianName"], True))
    address = sz1_fields.get("Address") or sz2.get("postalAddress") or ""
    if address:
        personal_items.append(field_item("Address", address, True))

    # Any extra unmapped fields from studzone1
    known_sz1 = {
        "Roll No",
        "Batch",
        "Sem No",
        "Contact No",
        "E-Mail ID",
        "Emergency Contact No",
        "Resident Status",
        "Address",
    }
    for k, v in sz1_fields.items():
        if k not in known_sz1 and v:
            personal_items.append(field_item(k, v))

    groups = [
        {"id": "academic", "title": "Academic Identity", "fields": academic_items},
    ]
    if contact_items:
        groups.append({"id": "contact", "title": "Contact Details", "fields": contact_items})
    if personal_items:
        groups.append({"id": "personal", "title": "Personal & Residential", "fields": personal_items})

    has_any = bool(sz1_fields or sz2_acad or full_name != roll)
    payload = {
        "rollNumber": roll,
        "name": full_name,
        "departmentCode": decoded.dept_code,
        "departmentName": decoded.programme if decoded.programme != "Not yet published" else None,
        "programme": decoded.programme,
        "portalProgramme": portal_programme or "",
        "batch": batch_str or "Not yet published",
        "joiningYear": decoded.joining_year,
        "graduationYear": decoded.graduation_year,
        "semesterNumber": sem_no,
        "yearOfStudy": year_of_study,
        "semesterLabel": f"Semester {sem_no}" if sem_no else "Current Semester",
        "residentStatus": resident_status or None,
        "hasPhoto": has_photo,
        "photoUrl": "/api/student/photo" if has_photo else None,
        "groups": groups,
    }
    return make_result("ready" if has_any else "not_published", payload)
