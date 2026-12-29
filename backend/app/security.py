"""Security utilities: token hashing, Fernet/MultiFernet encryption, CSRF, trusted-proxy IP, roll decoding."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import math
import re
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import date
from typing import Any

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from fastapi import Request

logger = logging.getLogger(__name__)

SEEDED_DEPARTMENTS: dict[str, str] = {
    "Z": "Computer Science and Engineering",
    "L": "Electronics and Communication Engineering",
}

_GROUP_SUFFIX_RE = re.compile(r"\s*[-–]?\s*\bgroup\b.*$", re.I)


def generate_session_token() -> str:
    return secrets.token_urlsafe(32)


def hash_session_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


class CredentialCipher:
    """Encrypts/decrypts server-side portal passwords & PostgreSQL portal cookies via Fernet/MultiFernet."""

    def __init__(self, key: str) -> None:
        raw_keys = [k.strip() for k in (key or "").split(",") if k.strip()]
        if not raw_keys:
            self._fernet: Fernet | MultiFernet | None = None
        elif len(raw_keys) == 1:
            self._fernet = Fernet(raw_keys[0].encode("utf-8"))
        else:
            self._fernet = MultiFernet([Fernet(k.encode("utf-8")) for k in raw_keys])

    @property
    def configured(self) -> bool:
        return self._fernet is not None

    def encrypt(self, plaintext: str) -> str:
        if not self._fernet:
            raise RuntimeError("ENCRYPTION_KEY is not configured in environment.")
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")

    def decrypt(self, ciphertext: str) -> str:
        if not self._fernet:
            raise RuntimeError("ENCRYPTION_KEY is not configured in environment.")
        try:
            return self._fernet.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
        except InvalidToken as exc:
            raise ValueError("Stored encrypted payload could not be decrypted") from exc


class CsrfManager:
    """HMAC-signed double-submit CSRF token generator and validator."""

    def __init__(self, secret: str) -> None:
        cleaned = (secret or "").strip()
        if not cleaned:
            cleaned = secrets.token_urlsafe(32)
        self._secret = cleaned.encode("utf-8")

    def _sign(self, nonce: str) -> str:
        return hmac.new(self._secret, nonce.encode("utf-8"), hashlib.sha256).hexdigest()

    def generate_token(self) -> str:
        nonce = secrets.token_urlsafe(24)
        return f"{nonce}.{self._sign(nonce)}"

    def is_valid_token(self, token: str | None) -> bool:
        if not token or "." not in token:
            return False
        nonce, sig = token.rsplit(".", 1)
        if not nonce or len(sig) != 64:
            return False
        expected = self._sign(nonce)
        return hmac.compare_digest(sig, expected)

    def verify_double_submit(self, cookie_token: str | None, header_token: str | None) -> bool:
        if not cookie_token or not header_token:
            return False
        if not hmac.compare_digest(cookie_token, header_token):
            return False
        return self.is_valid_token(cookie_token)


# ---------------------------------------------------------------------------
# Trusted Reverse-Proxy Client IP Extraction
# ---------------------------------------------------------------------------

IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network


def parse_trusted_proxies(cidrs: list[str]) -> list[IPNetwork]:
    nets: list[IPNetwork] = []
    for raw in cidrs:
        s = (raw or "").strip()
        if not s:
            continue
        try:
            nets.append(ipaddress.ip_network(s, strict=False))
        except ValueError:
            logger.warning("Ignoring invalid trusted proxy CIDR entry.")
    return nets


def _parse_ip(raw: str | None) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    if not raw:
        return None
    s = raw.strip()
    if s.startswith("[") and "]" in s:
        s = s[1 : s.index("]")]
    elif s.count(":") == 1 and "." in s:
        # IPv4 with port
        s = s.split(":", 1)[0]
    try:
        return ipaddress.ip_address(s)
    except ValueError:
        return None


def _is_trusted_ip(
    addr: ipaddress.IPv4Address | ipaddress.IPv6Address | None,
    trusted_networks: list[IPNetwork],
) -> bool:
    if addr is None:
        return False
    return any(addr in net for net in trusted_networks)


def extract_client_ip(request: Request, trusted_networks: list[IPNetwork]) -> str:
    """
    Extracts the real client IP safely:
    - If the direct TCP peer (`request.client.host`) is NOT in `trusted_networks`,
      ignores all X-Forwarded-For / X-Real-IP headers (prevents IP spoofing).
    - If the peer IS a trusted proxy, prefers X-Real-IP set by the reverse proxy or walks
      X-Forwarded-For from right to left skipping trusted proxy hops.
    """
    peer_raw = request.client.host if request.client and request.client.host else ""
    peer_ip = _parse_ip(peer_raw)
    if not _is_trusted_ip(peer_ip, trusted_networks):
        return str(peer_ip) if peer_ip else (peer_raw or "unknown")

    # Prefer the reverse proxy's X-Real-IP if present and valid
    real_ip = _parse_ip(request.headers.get("x-real-ip"))
    if real_ip is not None and not _is_trusted_ip(real_ip, trusted_networks):
        return str(real_ip)

    # Otherwise walk X-Forwarded-For right-to-left, picking the first non-trusted hop
    xff = request.headers.get("x-forwarded-for") or ""
    if xff:
        parts = [p.strip() for p in xff.split(",") if p.strip()]
        for raw_hop in reversed(parts):
            hop_ip = _parse_ip(raw_hop)
            if hop_ip is not None and not _is_trusted_ip(hop_ip, trusted_networks):
                return str(hop_ip)
        # If all hops are private/trusted (e.g. local test), take the leftmost valid IP
        for raw_hop in parts:
            hop_ip = _parse_ip(raw_hop)
            if hop_ip is not None:
                return str(hop_ip)

    if real_ip is not None:
        return str(real_ip)

    return str(peer_ip) if peer_ip else (peer_raw or "unknown")


# ---------------------------------------------------------------------------
# Roll Number Decoding & Academic Year Cross-Check (Zero PII in logs!)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RollMetadata:
    roll_number: str
    joining_year: int | None
    graduation_year: int | None
    batch: str | None
    dept_code: str | None
    programme: str


ROLL_RE = re.compile(r"^(\d{2})([A-Z]+)(\d+)$")


def clean_portal_programme(raw: str | None) -> str:
    """Cleans portal programme text (stripping trailing group suffixes) without guessing names."""
    if not raw:
        return ""
    cleaned = " ".join(raw.replace("\xa0", " ").split()).strip()
    cleaned = _GROUP_SUFFIX_RE.sub("", cleaned).strip(" -–,")
    if cleaned.lower() in ("not yet published", "yet to be published", "unknown", "-", "--"):
        return ""
    return cleaned


def extract_department_code(roll_number: str) -> str | None:
    """Department code = the letters in the roll number (e.g. 25Z209 -> Z, 25L101 -> L)."""
    norm = roll_number.strip().upper()
    m = ROLL_RE.match(norm)
    if m:
        return m.group(2)
    letters = "".join(re.findall(r"[A-Z]+", norm))
    return letters or None


def compute_year_of_study(semester_number: int | None) -> int | None:
    """Year of study = ceil(current semester / 2), using the portal semester."""
    if semester_number is None or semester_number < 1:
        return None
    return math.ceil(semester_number / 2)


def expected_year_from_joining_year(
    joining_year: int | None,
    reference_date: date | None = None,
) -> int | None:
    """Expected academic year of study from joining year (Indian academic year starts June)."""
    if joining_year is None or joining_year < 2000:
        return None
    ref = reference_date or date.today()
    acad_start_year = ref.year if ref.month >= 6 else ref.year - 1
    expected = acad_start_year - joining_year + 1
    return expected if expected >= 1 else None


def crosscheck_year_of_study(
    roll_number: str,
    semester_number: int | None,
    joining_year: int | None,
    reference_date: date | None = None,
) -> dict[str, Any]:
    """
    Computes year of study from portal semester = ceil(semester / 2), cross-checks
    against joining year, and logs a PII-free warning on mismatch (NEVER logs roll number).
    """
    _ = roll_number  # Never logged (PII invariant)
    year_of_study = compute_year_of_study(semester_number)
    expected_year = expected_year_from_joining_year(joining_year, reference_date=reference_date)
    mismatch = (
        year_of_study is not None
        and expected_year is not None
        and year_of_study != expected_year
    )
    if mismatch:
        logger.warning(
            "Year-of-study mismatch detected: portal_semester=%s (year=%s) vs joining_year=%s (expected_year=%s)",
            semester_number,
            year_of_study,
            joining_year,
            expected_year,
        )
    return {
        "yearOfStudy": year_of_study,
        "expectedYear": expected_year,
        "mismatch": mismatch,
    }


def decode_roll_number(
    roll_number: str,
    portal_programme: str | None = None,
    department_name_override: str | None = None,
) -> RollMetadata:
    """
    Decode PSG Tech roll number:
    - First two digits = joining year (e.g., 25 -> batch 2025-2029)
    - Letters = department code (Z = Computer Science and Engineering,
      L = Electronics and Communication Engineering; other codes come from
      the departments table or portal profile — never guessed).
    """
    norm = roll_number.strip().upper()
    cleaned_portal = clean_portal_programme(portal_programme)
    match = ROLL_RE.match(norm)
    if not match:
        dept_code = extract_department_code(norm)
        resolved_prog = (
            (department_name_override or "").strip()
            or (SEEDED_DEPARTMENTS.get(dept_code) if dept_code else None)
            or cleaned_portal
            or "Not yet published"
        )
        return RollMetadata(
            roll_number=norm,
            joining_year=None,
            graduation_year=None,
            batch=None,
            dept_code=dept_code,
            programme=resolved_prog,
        )

    yy = int(match.group(1))
    dept_code = match.group(2)
    joining_year = 2000 + yy
    graduation_year = joining_year + 4
    batch = f"{joining_year}-{graduation_year}"

    if department_name_override and department_name_override.strip():
        programme = department_name_override.strip()
    elif dept_code in SEEDED_DEPARTMENTS:
        programme = SEEDED_DEPARTMENTS[dept_code]
    elif cleaned_portal:
        programme = cleaned_portal
    else:
        programme = "Not yet published"

    return RollMetadata(
        roll_number=norm,
        joining_year=joining_year,
        graduation_year=graduation_year,
        batch=batch,
        dept_code=dept_code,
        programme=programme,
    )


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter (kept for unit-test fallback)."""

    def __init__(self, max_attempts: int, window_seconds: int) -> None:
        self.max_attempts = max(1, max_attempts)
        self.window_seconds = max(1, window_seconds)
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def _prune(self, dq: deque[float], now: float) -> None:
        cutoff = now - self.window_seconds
        while dq and dq[0] <= cutoff:
            dq.popleft()

    def check_allowed(self, key: str) -> tuple[bool, int]:
        now = time.monotonic()
        with self._lock:
            dq = self._hits.get(key)
            if not dq:
                return True, 0
            self._prune(dq, now)
            if not dq:
                self._hits.pop(key, None)
                return True, 0
            if len(dq) >= self.max_attempts:
                retry_after = max(1, int(self.window_seconds - (now - dq[0])))
                return False, retry_after
            return True, 0

    def record(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            dq = self._hits.setdefault(key, deque())
            self._prune(dq, now)
            dq.append(now)

    def reset(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)
