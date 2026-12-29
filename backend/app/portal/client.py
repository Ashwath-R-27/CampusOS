"""
Read-only client for PSG Tech Ecampus portals (studzone & studzone2).

Rules enforced:
- Always validates TLS certificates (`verify=True`) in production.
- NEVER retries a failed login automatically (protects against 5-attempt lockout).
- Detects active CAPTCHAs and raises CaptchaRequiredError immediately without bypassing.
- Detects HTTP 429 / Retry-After / portal throttle or lockout responses and raises
  PortalThrottledError with clear wait time (never bypasses limits or rotates IPs).
- Bounded exponential backoff with jitter ONLY for idempotent read-only dataset GETs
  on transient network errors or 502/504 — NEVER on wrong passwords, CAPTCHAs, or 429s.
- Strictly read-only: only login POSTs and read-only report/page GET/POST requests.
- Separate fetch functions for every dataset with per-page error isolation and polite spacing.
- Never logs credentials, cookies, roll numbers, images, or personal data.
"""

from __future__ import annotations

import asyncio
import email.utils
import html as html_lib
import logging
import random
import re
import ssl
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Literal
from urllib.parse import parse_qsl, quote, unquote, urljoin, urlsplit, urlunsplit

import certifi
import httpx
import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter

from app.logging_config import redact_pii
from app.portal_runtime import PortalConnectionCap, PortalConnectionCapError

from app.parsers.attendance import (
    extract_attendance_ajax_config,
    parse_attendance_ajax_payload,
    parse_attendance_percentage,
    parse_studzone2_attendance_status,
)
from app.parsers.ca_timetable import parse_ca_test_timetable
from app.parsers.calendar_meta import build_calendar_metadata, parse_academic_schedule
from app.parsers.common import (
    detect_active_captcha,
    detect_broken_html,
    detect_stale_aspnet_error,
    make_result,
)
from app.parsers.courses import (
    merge_courses,
    parse_course_selection_current,
    parse_courseplan_courses,
)
from app.parsers.exam_timetable import parse_semester_exam_timetable
from app.parsers.grades import (
    merge_semester_grades,
    parse_course_selection_grades,
    parse_provisional_exam_result,
)
from app.parsers.internal_marks import merge_ca_marks, parse_ca_marks
from app.parsers.profile import (
    decode_inline_photo,
    detect_image_content_type_and_bytes,
    is_placeholder_photo_url,
    merge_profiles,
    parse_studzone2_profile,
    parse_studzone_profile,
)
from app.parsers.seating import parse_exam_seating
from app.parsers.timetable import parse_weekly_timetable

STUDZONE1_BASE = "https://ecampus.psgtech.ac.in/studzone"
STUDZONE2_BASE = "https://ecampus.psgtech.ac.in/studzone2/"
ALLOWED_PORTAL_HOST = "ecampus.psgtech.ac.in"
PORTAL_EXTRA_CA_PEM = Path(__file__).resolve().parent / "certs" / "sectigo_r46_cross_signed.pem"

photo_logger = logging.getLogger("campusos.photo")
portal_logger = logging.getLogger("campusos.portal")


def build_portal_ssl_context(verify_tls: bool = True) -> ssl.SSLContext | bool:
    """
    Builds a strict TLS verification SSLContext backed by certifi plus the bundled
    official cross-signed Sectigo R46 intermediate (for servers that omit it).
    Never uses verify=False when verify_tls is True, and is unaffected by stale
    SSL_CERT_FILE environment overrides.
    """
    if not verify_tls:
        return False
    ctx = ssl.create_default_context(cafile=certifi.where())
    if PORTAL_EXTRA_CA_PEM.is_file():
        ctx.load_verify_locations(cafile=str(PORTAL_EXTRA_CA_PEM))
    return ctx


class _PortalTLSAdapter(HTTPAdapter):
    """Requests HTTPS adapter enforcing our verified portal SSLContext."""

    def __init__(self, ssl_context: ssl.SSLContext, **kwargs: Any) -> None:
        self._ssl_context = ssl_context
        super().__init__(**kwargs)

    def init_poolmanager(self, *args: Any, **kwargs: Any) -> Any:
        kwargs["ssl_context"] = self._ssl_context
        return super().init_poolmanager(*args, **kwargs)

    def proxy_manager_for(self, *args: Any, **kwargs: Any) -> Any:
        kwargs["ssl_context"] = self._ssl_context
        return super().proxy_manager_for(*args, **kwargs)


_REAL_REQUESTS_SESSION = requests.Session


def _attach_portal_tls_adapter(session: Any, verify_tls: bool) -> None:
    if not verify_tls or not isinstance(session, _REAL_REQUESTS_SESSION):
        return
    ctx = build_portal_ssl_context(True)
    if isinstance(ctx, ssl.SSLContext):
        session.mount("https://", _PortalTLSAdapter(ctx))


def sanitize_portal_url_for_log(url: Any) -> str:
    """Returns scheme://host/path with query/fragment/credentials stripped and PII scrubbed."""
    raw = str(url or "").strip()
    if not raw:
        return "<empty>"
    parsed = urlsplit(raw)
    host = (parsed.hostname or "").lower()
    port_part = f":{parsed.port}" if parsed.port else ""
    path = redact_pii(parsed.path or "/")
    if parsed.scheme and host:
        return f"{parsed.scheme.lower()}://{host}{port_part}{path}"
    return path


def format_redirect_chain(resp: Any) -> list[str]:
    """Formats redirect hops safely (status + host/path only; never cookies, query, or roll numbers)."""
    history = getattr(resp, "history", None)
    if not isinstance(history, (list, tuple)):
        return []
    chain: list[str] = []
    for hop in history:
        raw_code = getattr(hop, "status_code", 0)
        code = raw_code if isinstance(raw_code, int) else 0
        hop_url = sanitize_portal_url_for_log(getattr(hop, "url", ""))
        headers = getattr(hop, "headers", None)
        loc = None
        if headers is not None and hasattr(headers, "get"):
            loc = headers.get("location") or headers.get("Location")
        if isinstance(loc, str) and loc.strip():
            chain.append(f"{code} {hop_url} -> {sanitize_portal_url_for_log(loc)}")
        else:
            chain.append(f"{code} {hop_url}")
    return chain


def _describe_exception_chain(exc: BaseException) -> tuple[str, str]:
    """Extracts exception class chain and redacted root message (never logs credentials/PII)."""
    types: list[str] = []
    root: BaseException = exc
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen and len(types) < 6:
        seen.add(id(cur))
        types.append(f"{type(cur).__module__}.{type(cur).__name__}")
        root = cur
        cur = cur.__cause__ or cur.__context__
    return " -> ".join(types), redact_pii(str(root))[:300]


def sanitize_portal_path_for_log(url: Any) -> str:
    """Returns only the sanitized URL path (never host, query, credentials, cookies, or PII)."""
    raw = str(url or "").strip()
    if not raw:
        return "<empty>"
    parsed = urlsplit(raw)
    return redact_pii(parsed.path or "/")


def format_redirect_paths(resp: Any, *, requested_url: str = "") -> str:
    """Formats redirect hops strictly as status:path (never host, query, cookies, or PII)."""
    history = getattr(resp, "history", None)
    hops: list[str] = []
    if isinstance(history, (list, tuple)):
        for hop in history:
            raw_code = getattr(hop, "status_code", 0)
            code = raw_code if isinstance(raw_code, int) else 0
            headers = getattr(hop, "headers", None)
            loc = None
            if headers is not None and hasattr(headers, "get"):
                loc = headers.get("location") or headers.get("Location")
            if isinstance(loc, str) and loc.strip():
                hops.append(f"{code}:{sanitize_portal_path_for_log(loc)}")
            else:
                hops.append(f"{code}:{sanitize_portal_path_for_log(getattr(hop, 'url', ''))}")
    if hops:
        return "->".join(hops)
    req_path = sanitize_portal_path_for_log(requested_url) if requested_url else ""
    final_path = sanitize_portal_path_for_log(getattr(resp, "url", "")) if resp is not None else ""
    if req_path and final_path and final_path != "<empty>" and final_path != req_path:
        return final_path
    return "none"


_HTML_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def _extract_safe_page_title(resp: Any) -> str:
    """Extracts a PII-redacted, length-bounded HTML <title> for safe telemetry (never logs student data)."""
    if resp is None:
        return "none"
    headers = getattr(resp, "headers", None)
    if headers is not None and hasattr(headers, "get"):
        ctype = str(headers.get("content-type") or headers.get("Content-Type") or "").lower()
        if ctype and "html" not in ctype and "xml" not in ctype and "text/" not in ctype:
            return "none"
    raw_text = getattr(resp, "text", None)
    if not isinstance(raw_text, str) or not raw_text:
        return "none"
    m = _HTML_TITLE_RE.search(raw_text[:8192])
    if not m:
        return "none"
    cleaned = " ".join(html_lib.unescape(m.group(1)).replace("\xa0", " ").split()).strip()
    if not cleaned:
        return "none"
    return redact_pii(cleaned)[:80]


def _log_portal_exchange(
    portal: str,
    phase: str,
    *,
    method: str,
    target_url: str,
    elapsed_ms: float,
    resp: Any = None,
    exc: BaseException | None = None,
) -> None:
    """Logs portal HTTP telemetry: page (path only), status, redirect_path, and sanitized page_title only (zero PII)."""
    safe_page = sanitize_portal_path_for_log(target_url)
    if resp is None and exc is not None:
        resp = getattr(exc, "response", None)
    raw_status = getattr(resp, "status_code", 0) if resp is not None else 0
    status_code = raw_status if isinstance(raw_status, int) else 0
    redirect_path = format_redirect_paths(resp, requested_url=target_url) if resp is not None else "none"
    page_title = _extract_safe_page_title(resp)
    if exc is not None:
        exc_chain, exc_msg = _describe_exception_chain(exc)
        portal_logger.warning(
            "portal_http_error portal=%s phase=%s method=%s page=%s status=%d redirect_path=%s page_title=%r elapsed_ms=%.1f exc=%s detail=%s",
            portal,
            phase,
            method,
            safe_page,
            status_code,
            redirect_path,
            page_title,
            elapsed_ms,
            exc_chain,
            exc_msg,
        )
    else:
        portal_logger.info(
            "portal_http portal=%s phase=%s method=%s page=%s status=%d redirect_path=%s page_title=%r elapsed_ms=%.1f",
            portal,
            phase,
            method,
            safe_page,
            status_code,
            redirect_path,
            page_title,
            elapsed_ms,
        )


def build_portal_urls(
    sz1_base: str = STUDZONE1_BASE,
    sz2_base: str = STUDZONE2_BASE,
    schedule_url: str = "https://academicschedule.psgtech.ac.in/api/calendar/",
) -> dict[str, str]:
    s1 = sz1_base.rstrip("/")
    s2 = sz2_base.rstrip("/") + "/"
    return {
        "sz1_login": s1,
        "sz1_profile": f"{s1}/Home/Profile",
        "sz1_attendance": f"{s1}/Attendance/StudentPercentage",
        "sz1_timetable": f"{s1}/Attendance/TimeTable",
        "sz1_courseplan": f"{s1}/Attendance/courseplan",
        "sz1_courseplan_report": f"{s1}/Attendance/Reports",
        "sz1_ca_timetable": f"{s1}/ContinuousAssessment/CATestTimeTable",
        "sz1_ca_marks": f"{s1}/ContinuousAssessment/CAMarksView",
        "sz1_ca_marks_oe": f"{s1}/ContinuousAssessment/CAMarksViewOE",
        "sz2_login": s2,
        "sz2_menu": f"{s2}AttWfStudMenu.aspx",
        "sz2_profile": f"{s2}AttWfStudProfile.aspx",
        "sz2_photo": f"{s2}WfAttStudPhoto.aspx",
        "sz2_attendance": f"{s2}AttWfPercView.aspx",
        "sz2_grades": f"{s2}AttWfStudCourseSelection.aspx",
        "sz2_exam_timetable": f"{s2}FrmEpsTimetable.aspx",
        "sz2_seating": f"{s2}EpsWfSeating.aspx",
        "sz2_exam_result": f"{s2}FrmEpsStudResult.aspx",
        "academic_schedule": schedule_url,
    }


URLS = build_portal_urls()

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

IMAGE_ACCEPT_HEADER = "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8"

_IMAGE_EXT_RE = re.compile(r"(\.(?:jpe?g|png|gif|webp|bmp))$", re.IGNORECASE)
_DIGIT_RUN_RE = re.compile(r"\d{2,}")
_THROTTLE_TEXT_RE = re.compile(
    r"(?:too\s+many\s+(?:requests|attempts|logins)|rate\s*limit|temporarily\s+(?:blocked|locked|unavailable)|account\s+(?:is\s+)?locked|try\s+again\s+(?:after|later))",
    re.IGNORECASE,
)


_RETRYABLE_HTTP_STATUSES = frozenset({500, 502, 503, 504})
_SYNC_RETRYABLE_EXCEPTIONS = (
    requests.Timeout,
    requests.ConnectionError,
    requests.exceptions.ChunkedEncodingError,
)
_ASYNC_RETRYABLE_EXCEPTIONS = (
    httpx.TimeoutException,
    httpx.NetworkError,
    httpx.RemoteProtocolError,
)
_SESSION_EXPIRED_TEXT_RE = re.compile(
    r"(?:session\s+(?:has\s+)?expired|your\s+session\s+(?:has\s+)?timed\s*out|please\s+log\s*in\s+again|login\s+session\s+expired)",
    re.IGNORECASE,
)


def _is_sz2_unauthenticated_ora_error(status_code: int, html_text: str) -> bool:
    """
    Detects Studzone2's AttWfStudCourseSelection.aspx unauthenticated Oracle crash:
    when ASP.NET_SessionId has no authenticated student, IIS returns HTTP 500 with
    `ORA-01403: no data found` in `SRSC.ATTCPRSSTUDDETAILS1` instead of a 302 redirect.
    """
    if status_code != 500 or not html_text:
        return False
    low = html_text[:8192].lower()
    return "ora-01403" in low and "attcprsstuddetails" in low


def _compute_retry_delay(attempt: int, base_delay: float) -> float:
    """Strictly increasing backoff per retry attempt (attempt 0, 1, 2 -> base, 2*base, 4*base + tiny jitter)."""
    base = max(0.01, float(base_delay))
    raw = base * (2**attempt)
    jitter = random.uniform(0.0, max(0.005, base * 0.15))
    return min(raw + jitter, 8.0)


def _extract_form_hidden_inputs(form: Any, fallback_soup: BeautifulSoup | None = None) -> dict[str, str]:
    """Extracts all <input type='hidden'> fields from the login form (falling back to soup)."""
    fields: dict[str, str] = {}
    root = form if form is not None else fallback_soup
    if root is None:
        return fields
    hidden_inputs = root.find_all("input", {"type": re.compile(r"^hidden$", re.I)})
    if not hidden_inputs and fallback_soup is not None and root is not fallback_soup:
        hidden_inputs = fallback_soup.find_all("input", {"type": re.compile(r"^hidden$", re.I)})
    for hidden in hidden_inputs:
        name = (hidden.get("name") or "").strip()
        if name:
            fields[name] = hidden.get("value", "") or ""
    return fields


def _assert_roll_matches(parsed_roll: str | None, expected_roll: str, *, page: str) -> None:
    """Rejects cross-student responses if the portal ever renders a different student's roll number."""
    got = (parsed_roll or "").strip().upper()
    want = (expected_roll or "").strip().upper()
    if not got or not want:
        return
    if got != want:
        portal_logger.error(
            "portal_identity_mismatch page=%s",
            sanitize_portal_url_for_log(page),
        )
        raise PortalIdentityMismatchError(
            "Portal returned data belonging to a different student session."
        )


def _looks_like_changed_portal_html(
    html: str,
    *,
    portal: Literal["sz1", "sz2"],
    expected_markers: tuple[str, ...],
) -> bool:
    """
    Distinguishes genuinely empty/unpublished portal pages (which keep the portal chrome/shell)
    from broken or completely changed HTML pages returned with HTTP 200.
    Only triggers on full HTML documents with substantial body content and zero portal markers.
    """
    if not html:
        return True
    low = html.lower()
    if any(m in low for m in expected_markers):
        return False
    portal_chrome = (
        ("/studzone/", "student-info", "breadcrumb", "no-data", "not published", "yet to be")
        if portal == "sz1"
        else ("title1_", "studzone2", "student zone", "on process", "not published", "yet to be", "aspnet", "__viewstate", "form1")
    )
    if any(m in low for m in portal_chrome):
        return False
    # Compact test fragments (e.g. "<html></html>") with no real body text are treated as empty
    soup = BeautifulSoup(html, "lxml")
    body_text = " ".join(soup.get_text(" ", strip=True).split())
    return len(body_text) >= 12


class PortalError(Exception):
    """Base error for portal operations."""

    error_type: str = "portal_error"


class InvalidCredentialsError(PortalError):
    """Raised on rejected roll number / password. Caller must NOT auto-retry."""

    error_type: str = "invalid_credentials"


class CaptchaRequiredError(PortalError):
    """Raised immediately if an active CAPTCHA appears on either portal."""

    error_type: str = "captcha_required"


class PortalThrottledError(PortalError):
    """Raised when the college portal signals HTTP 429, Retry-After, or lockout/throttling."""

    error_type: str = "throttled"

    def __init__(
        self,
        message: str,
        *,
        retry_after: int = 60,
        scope: Literal["global", "student"] = "global",
    ) -> None:
        super().__init__(message)
        self.retry_after = max(5, min(600, int(retry_after)))
        self.scope = scope


class PortalSessionExpiredError(PortalError):
    """Raised when a previously authenticated portal cookie jar is redirected to login."""

    error_type: str = "session_expired"

    def __init__(
        self,
        message: str,
        *,
        portal: Literal["sz1", "sz2", "both"] = "both",
        confirmed: bool = True,
    ) -> None:
        super().__init__(message)
        self.portal = portal
        self.confirmed = confirmed


class PortalUnavailableError(PortalError):
    """Raised on network / TLS / upstream HTTP outages."""

    error_type: str = "connection_error"

    def __init__(self, message: str, *, error_type: str | None = None) -> None:
        super().__init__(message)
        if error_type:
            self.error_type = error_type


class PortalTimeoutError(PortalUnavailableError):
    """Raised when the college portal responds too slowly or times out."""

    error_type: str = "timeout"


class StaleAspNetFieldsError(PortalUnavailableError):
    """Raised when ASP.NET ViewState/EventValidation/AntiForgery tokens fail validation."""

    error_type: str = "stale_aspnet_fields"


class PortalChangedError(PortalError):
    """Raised when the college portal's login URL or expected page fields have changed."""

    error_type: str = "changed_html"


class PortalIdentityMismatchError(PortalError):
    """Raised when a portal response contains a different student's roll number."""

    error_type: str = "identity_mismatch"


def build_portal_config(settings: Any) -> "PortalConfig":
    """Builds a PortalConfig from app Settings."""
    return PortalConfig(
        sz1_base=settings.portal_sz1_base_url,
        sz2_base=settings.portal_sz2_base_url,
        schedule_url=settings.portal_schedule_url,
        verify_tls=bool(settings.portal_verify_tls),
        timeout_seconds=max(3, int(settings.portal_timeout_seconds)),
        delay_seconds=max(0.0, int(settings.portal_request_delay_ms) / 1000.0),
        max_retries=max(0, min(5, int(getattr(settings, "portal_max_retries", 3)))),
        retry_base_delay_seconds=max(
            0.01, float(getattr(settings, "portal_retry_base_delay_seconds", 0.3))
        ),
    )


@dataclass(frozen=True)
class PortalConfig:
    sz1_base: str = STUDZONE1_BASE
    sz2_base: str = STUDZONE2_BASE
    schedule_url: str = "https://academicschedule.psgtech.ac.in/api/calendar/"
    verify_tls: bool = True
    timeout_seconds: int = 20
    delay_seconds: float = 0.25
    max_retries: int = 3
    retry_base_delay_seconds: float = 0.3

    def urls(self) -> dict[str, str]:
        return build_portal_urls(self.sz1_base, self.sz2_base, self.schedule_url)

    def allowed_host(self) -> str:
        return (urlsplit(self.sz1_base).hostname or ALLOWED_PORTAL_HOST).lower()

    def allowed_scheme(self) -> str:
        return (urlsplit(self.sz1_base).scheme or "https").lower()


def parse_retry_after_header(resp: requests.Response, default_seconds: int = 60) -> int:
    raw = (getattr(resp, "headers", None) or {}).get("Retry-After")
    if not raw:
        return max(5, min(600, default_seconds))
    raw_s = str(raw).strip()
    if raw_s.isdigit():
        return max(5, min(600, int(raw_s)))
    try:
        dt = email.utils.parsedate_to_datetime(raw_s)
        delta = int(dt.timestamp() - time.time())
        return max(5, min(600, delta))
    except Exception:
        return max(5, min(600, default_seconds))


def _check_throttle_response(resp: requests.Response, *, context: str = "portal") -> None:
    status_code = int(getattr(resp, "status_code", 0) or 0)
    if status_code == 429:
        wait_s = parse_retry_after_header(resp, default_seconds=60)
        raise PortalThrottledError(
            f"The college portal is temporarily rate-limiting requests ({context}). Please wait {wait_s}s.",
            retry_after=wait_s,
            scope="global",
        )
    if status_code == 503 and (getattr(resp, "headers", None) or {}).get("Retry-After"):
        wait_s = parse_retry_after_header(resp, default_seconds=45)
        raise PortalThrottledError(
            f"The college portal is busy right now ({context}). Please wait {wait_s}s.",
            retry_after=wait_s,
            scope="global",
        )


def _export_session_cookies(sess: requests.Session) -> list[dict[str, Any]]:
    jar = getattr(sess, "cookies", None)
    if jar is None:
        return []
    out: list[dict[str, Any]] = []
    try:
        for cookie in jar:
            if not getattr(cookie, "name", None):
                continue
            is_exp = getattr(cookie, "is_expired", None)
            if callable(is_exp) and is_exp():
                continue
            out.append(
                {
                    "name": str(cookie.name),
                    "value": str(cookie.value or ""),
                    "domain": str(getattr(cookie, "domain", "") or ""),
                    "path": str(getattr(cookie, "path", "/") or "/"),
                    "secure": bool(getattr(cookie, "secure", False)),
                    "expires": getattr(cookie, "expires", None),
                }
            )
    except TypeError:
        # MagicMock in unit tests isn't iterable as a CookieJar
        return []
    return out


def _restore_session_cookies(
    cookies: list[dict[str, Any]],
    *,
    verify_tls: bool = True,
) -> requests.Session:
    sess = requests.Session()
    _attach_portal_tls_adapter(sess, verify_tls)
    sess.headers.update(DEFAULT_HEADERS)
    for c in cookies:
        name = c.get("name")
        if not name:
            continue
        kwargs: dict[str, Any] = {"path": c.get("path") or "/"}
        if c.get("domain"):
            kwargs["domain"] = c["domain"]
        sess.cookies.set(name, str(c.get("value") or ""), **kwargs)
    return sess


@dataclass
class PortalSessions:
    roll_number: str
    sz1: requests.Session
    sz2: requests.Session
    sz1_lock: threading.Lock
    sz2_lock: threading.Lock
    delay_seconds: float = 0.25
    timeout_seconds: int = 25
    config: PortalConfig = field(default_factory=PortalConfig)
    sz2_referer: str = ""
    sz2_menu_warmed: bool = False
    _sz1_last_req: float = 0.0
    _sz2_last_req: float = 0.0

    def __post_init__(self) -> None:
        landing = str(getattr(self.sz2, "_sz2_landing_url", "") or "").strip()
        if landing and not self.sz2_referer:
            self.sz2_referer = landing
        if self.sz2_referer and "attwfstudmenu.aspx" in self.sz2_referer.lower():
            self.sz2_menu_warmed = True

    def url(self, key: str) -> str:
        return self.config.urls()[key]

    def export_cookies(self) -> dict[str, list[dict[str, Any]]]:
        with self.sz1_lock:
            c1 = _export_session_cookies(self.sz1)
        with self.sz2_lock:
            c2 = _export_session_cookies(self.sz2)
        return {"sz1": c1, "sz2": c2}

    def replace_portal_client(
        self, portal: Literal["sz1", "sz2"], new_client: requests.Session
    ) -> requests.Session:
        """Replaces only one portal's isolated session, leaving the other portal untouched."""
        if portal == "sz1":
            with self.sz1_lock:
                old = self.sz1
                self.sz1 = new_client
                self._sz1_last_req = 0.0
                return old
        with self.sz2_lock:
            old = self.sz2
            self.sz2 = new_client
            self._sz2_last_req = 0.0
            landing = str(getattr(new_client, "_sz2_landing_url", "") or "").strip()
            self.sz2_referer = landing
            self.sz2_menu_warmed = bool(landing and "attwfstudmenu.aspx" in landing.lower())
            return old

    @classmethod
    def from_serialized_cookies(
        cls,
        roll_number: str,
        cookies: dict[str, list[dict[str, Any]]],
        portal_config: PortalConfig | None = None,
        *,
        sz2_referer: str = "",
    ) -> "PortalSessions":
        cfg = portal_config or PortalConfig()
        return cls(
            roll_number=roll_number.strip().upper(),
            sz1=_restore_session_cookies(list(cookies.get("sz1") or []), verify_tls=cfg.verify_tls),
            sz2=_restore_session_cookies(list(cookies.get("sz2") or []), verify_tls=cfg.verify_tls),
            sz1_lock=threading.Lock(),
            sz2_lock=threading.Lock(),
            delay_seconds=cfg.delay_seconds,
            timeout_seconds=cfg.timeout_seconds,
            config=cfg,
            sz2_referer=sz2_referer,
        )

    def _request_with_readonly_backoff(
        self,
        fn,
        *,
        portal: Literal["sz1", "sz2"] = "sz1",
        target_url: str = "",
        method: str = "GET",
        max_retries: int | None = None,
    ) -> requests.Response:
        """
        Executes a read-only portal request with strictly increasing backoff (up to 3 retries)
        ONLY on timeouts, connection errors, and temporary server errors (500/502/503 without
        Retry-After/504). Never retries 429, 401, 403, 404, or wrong passwords.
        """
        retries_limit = self.config.max_retries if max_retries is None else max(0, int(max_retries))
        base_delay = self.config.retry_base_delay_seconds
        last_exc: Exception | None = None
        for attempt in range(retries_limit + 1):
            t0 = time.monotonic()
            try:
                resp = fn()
            except _SYNC_RETRYABLE_EXCEPTIONS as exc:
                elapsed_ms = (time.monotonic() - t0) * 1000.0
                _log_portal_exchange(
                    f"studzone{'1' if portal == 'sz1' else '2'}",
                    f"attempt_{attempt}",
                    method=method,
                    target_url=target_url,
                    elapsed_ms=elapsed_ms,
                    exc=exc,
                )
                last_exc = exc
                if attempt >= retries_limit:
                    raise
                time.sleep(_compute_retry_delay(attempt, base_delay))
                continue

            elapsed_ms = (time.monotonic() - t0) * 1000.0
            _log_portal_exchange(
                f"studzone{'1' if portal == 'sz1' else '2'}",
                f"attempt_{attempt}",
                method=method,
                target_url=target_url,
                elapsed_ms=elapsed_ms,
                resp=resp,
            )
            _check_throttle_response(resp, context=f"studzone{'1' if portal == 'sz1' else '2'}")
            status_code = int(getattr(resp, "status_code", 0) or 0)
            if status_code in (401, 403):
                raise PortalSessionExpiredError(
                    f"Studzone{'1' if portal == 'sz1' else '2'} session expired (HTTP {status_code}).",
                    portal=portal,
                )
            if portal == "sz2" and _is_sz2_unauthenticated_ora_error(
                status_code, getattr(resp, "text", "") or ""
            ):
                raise PortalSessionExpiredError("Studzone2 session expired.", portal="sz2")
            if status_code in _RETRYABLE_HTTP_STATUSES and attempt < retries_limit:
                time.sleep(_compute_retry_delay(attempt, base_delay))
                continue
            return resp
        assert last_exc is not None
        raise last_exc

    def get_sz1(self, url: str, *, headers: dict[str, str] | None = None) -> requests.Response:
        resp = self._request_with_readonly_backoff(
            lambda: self.get_sz1_raw(url, headers=headers),
            portal="sz1",
            target_url=url,
            method="GET",
        )
        resp.raise_for_status()
        return resp

    def get_sz1_raw(
        self, url: str, *, headers: dict[str, str] | None = None
    ) -> requests.Response:
        with self.sz1_lock:
            self._polite_wait(is_sz1=True)
            kwargs: dict[str, Any] = {
                "verify": self.config.verify_tls,
                "timeout": self.timeout_seconds,
            }
            if headers:
                kwargs["headers"] = headers
            resp = self.sz1.get(url, **kwargs)
            self._sz1_last_req = time.monotonic()
            return resp

    def post_sz1_readonly(
        self,
        url: str,
        data: dict[str, str],
        *,
        headers: dict[str, str] | None = None,
    ) -> requests.Response:
        """Used ONLY for read-only report/AJAX viewing with transient retry protection."""
        resp = self._request_with_readonly_backoff(
            lambda: self.post_sz1_readonly_raw(url, data=data, headers=headers),
            portal="sz1",
            target_url=url,
            method="POST",
        )
        resp.raise_for_status()
        return resp

    def post_sz1_readonly_raw(
        self,
        url: str,
        data: dict[str, str],
        *,
        headers: dict[str, str] | None = None,
        stream: bool = False,
    ) -> requests.Response:
        """Used ONLY for read-only courseplan PDF report checking/viewing without auto-raising."""
        with self.sz1_lock:
            self._polite_wait(is_sz1=True)
            kwargs: dict[str, Any] = {
                "data": data,
                "verify": self.config.verify_tls,
                "timeout": self.timeout_seconds,
            }
            if headers:
                kwargs["headers"] = headers
            if stream:
                kwargs["stream"] = True
            resp = self.sz1.post(url, **kwargs)
            self._sz1_last_req = time.monotonic()
            return resp

    def get_sz2(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        timeout_seconds: float | None = None,
        max_retries: int | None = None,
    ) -> requests.Response:
        resp = self._request_with_readonly_backoff(
            lambda: self.get_sz2_raw(url, headers=headers, timeout_seconds=timeout_seconds),
            portal="sz2",
            target_url=url,
            method="GET",
            max_retries=max_retries,
        )
        resp.raise_for_status()
        return resp

    def get_sz2_raw(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        timeout_seconds: float | None = None,
    ) -> requests.Response:
        with self.sz2_lock:
            self._polite_wait(is_sz1=False)
            kwargs: dict[str, Any] = {
                "verify": self.config.verify_tls,
                "timeout": timeout_seconds if timeout_seconds is not None else self.timeout_seconds,
            }
            if headers:
                kwargs["headers"] = headers
            resp = self.sz2.get(url, **kwargs)
            self._sz2_last_req = time.monotonic()
            return resp

    def post_sz2_readonly_raw(
        self,
        url: str,
        data: dict[str, str],
        *,
        headers: dict[str, str] | None = None,
        timeout_seconds: float | None = None,
    ) -> requests.Response:
        """Strictly read-only ASP.NET WebForms postback (e.g. notice/'Ok' confirmation)."""
        with self.sz2_lock:
            self._polite_wait(is_sz1=False)
            kwargs: dict[str, Any] = {
                "data": data,
                "verify": self.config.verify_tls,
                "timeout": timeout_seconds if timeout_seconds is not None else self.timeout_seconds,
            }
            if headers:
                kwargs["headers"] = headers
            resp = self.sz2.post(url, **kwargs)
            self._sz2_last_req = time.monotonic()
            return resp

    def post_sz2_readonly(
        self,
        url: str,
        data: dict[str, str],
        *,
        headers: dict[str, str] | None = None,
        timeout_seconds: float | None = None,
        max_retries: int | None = None,
    ) -> requests.Response:
        resp = self._request_with_readonly_backoff(
            lambda: self.post_sz2_readonly_raw(
                url, data=data, headers=headers, timeout_seconds=timeout_seconds
            ),
            portal="sz2",
            target_url=url,
            method="POST",
            max_retries=max_retries,
        )
        resp.raise_for_status()
        return resp

    def _polite_wait(self, *, is_sz1: bool) -> None:
        last = self._sz1_last_req if is_sz1 else self._sz2_last_req
        elapsed = time.monotonic() - last
        if last > 0 and elapsed < self.delay_seconds:
            time.sleep(self.delay_seconds - elapsed)


# ---------------------------------------------------------------------------
# Helpers: safe URL normalization, PII-free logging, session & PDF checks
# ---------------------------------------------------------------------------


def sanitize_photo_url_pattern(url: str) -> str:
    """
    Produces a PII-free URL pattern for diagnostic logging:
    - Never includes base64 image payloads, roll numbers, student names, or query values.
    - Preserves path structure and exact file extension casing (e.g. .JPG vs .jpg vs .png).
    """
    raw = (url or "").strip()
    if not raw:
        return "<empty>"
    if raw.lower().startswith("data:"):
        mime = raw[5:].split(";", 1)[0].split(",", 1)[0].strip().lower() or "unknown"
        return f"data:{mime};base64"

    parsed = urlsplit(raw)
    sanitized_segments: list[str] = []
    for seg in parsed.path.split("/"):
        if not seg:
            sanitized_segments.append("")
            continue
        decoded_seg = unquote(seg)
        ext_match = _IMAGE_EXT_RE.search(decoded_seg)
        if ext_match:
            sanitized_segments.append(f"<file>{ext_match.group(1)}")
        elif _DIGIT_RUN_RE.search(decoded_seg) or " " in decoded_seg:
            sanitized_segments.append("<id>")
        else:
            sanitized_segments.append(decoded_seg)

    path_pattern = "/".join(sanitized_segments) or "/"
    query_pattern = ""
    if parsed.query:
        keys = [k for k, _ in parse_qsl(parsed.query, keep_blank_values=True)]
        if keys:
            query_pattern = "?" + "&".join(f"{k}=<redacted>" for k in keys)
        else:
            query_pattern = "?<redacted>"

    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme.lower()}://{parsed.netloc}{path_pattern}{query_pattern}"
    return f"{path_pattern}{query_pattern}"


def resolve_portal_image_url(
    raw_src: str,
    page_url: str,
    portal_root: str,
    *,
    allowed_host: str = ALLOWED_PORTAL_HOST,
    force_scheme: str = "https",
) -> str | None:
    """
    Resolves a real <img src> attribute the way a browser does and enforces trusted portal host.
    """
    s = (raw_src or "").strip()
    if not s or s.lower().startswith(("data:", "javascript:", "blob:", "about:", "#")):
        return None

    s = s.replace("\\", "/")
    if s.startswith("~/"):
        s = urljoin(portal_root.rstrip("/") + "/", s[2:])

    resolved = urljoin(page_url, s)
    parsed = urlsplit(resolved)
    scheme = parsed.scheme.lower()
    if scheme not in ("https", "http"):
        return None
    if (parsed.hostname or "").lower() != allowed_host.lower():
        return None

    safe_path = quote(unquote(parsed.path), safe="/:@!$&'()*+,;=-._~")
    safe_query = parsed.query.replace(" ", "%20") if parsed.query else ""
    out_scheme = force_scheme if force_scheme in ("https", "http") else "https"
    return urlunsplit((out_scheme, parsed.netloc, safe_path, safe_query, ""))


def _is_sz1_login_html(html_text: str, final_url: str = "", sz1_base: str = STUDZONE1_BASE) -> bool:
    """Detects whether a studzone1 response is a login redirect / expired session / CAPTCHA.
    Never treats ordinary error pages or unpublished data pages as session expiry."""
    base = sz1_base.rstrip("/").lower()
    if final_url:
        norm_url = final_url.split("?", 1)[0].rstrip("/").lower()
        if norm_url in (
            base,
            f"{base}/home/index",
            f"{base}/account/login",
            f"{base}/login/studlogin",
        ) or norm_url.endswith("/login") or norm_url.endswith("/login/studlogin"):
            return True
    if not html_text:
        return False
    low = html_text.lower()
    if 'name="rollno"' in low and 'name="password"' in low:
        return True
    if "name='rollno'" in low and "name='password'" in low:
        return True
    if "<form" in low and ("rollno" in low and "password" in low):
        soup = BeautifulSoup(html_text, "lxml")
        if soup.find("input", {"name": "rollno"}) and soup.find("input", {"name": "password"}):
            return True
    if "captcha" in low and detect_active_captcha(html_text):
        return True
    if detect_broken_html(html_text) is not None:
        return False
    if _SESSION_EXPIRED_TEXT_RE.search(html_text[:8192]) and not any(
        m in low
        for m in (
            "student-info",
            "profile-card",
            "<table",
            "yet to be published",
            "not yet published",
            "no data available",
            "on process",
        )
    ):
        return True
    return False


_SZ2_JS_LOGIN_REDIRECT_RE = re.compile(
    r"(?:window\.)?location(?:\.href|\.replace)?\s*(?:=|\()\s*['\"][^'\"]*(?:attwfloginpage|frmlogin|login)\.aspx",
    re.IGNORECASE,
)
_SZ2_NOTICE_OK_BTN_RE = re.compile(
    r"^(?:ok|okay|continue|proceed|view|i\s+agree|accept|next)$",
    re.IGNORECASE,
)
_SZ2_FORBIDDEN_BTN_NAME_RE = re.compile(
    r"(?:signout|logout|cancel|delete|remove|reset|link|login|refresh|back)",
    re.IGNORECASE,
)
_SZ2_UNPUBLISHED_TEXT_RE = re.compile(
    r"(?:yet\s+to\s+be\s+published|not\s+yet\s+published|timetable\s+(?:is\s+)?not\s+(?:yet\s+)?(?:available|published)|no\s+(?:exam\s+)?(?:timetable|records|data)\s+(?:found|available|published))",
    re.IGNORECASE,
)
_SZ2_NOTICE_PROMPT_RE = re.compile(
    r"(?:important\s+(?:notice|instruction)|examination\s+instruction|click\s+['\"]?ok['\"]?|press\s+['\"]?ok['\"]?|acknowledge|please\s+read\s+(?:carefully|the\s+following)|proceed\s+to\s+view|continue\s+to\s+view)",
    re.IGNORECASE,
)


def _origin_from_url(url: str) -> str:
    parsed = urlsplit((url or "").strip())
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme.lower()}://{parsed.netloc}"
    return ""


def _sz2_nav_headers(
    sessions: Any,
    *,
    referer_override: str = "",
    include_origin: bool = False,
) -> dict[str, str]:
    ref = (referer_override or getattr(sessions, "sz2_referer", "") or "").strip()
    if not ref:
        try:
            ref = sessions.url("sz2_menu")
        except Exception:
            ref = STUDZONE2_BASE
    headers: dict[str, str] = {"Referer": ref}
    if include_origin:
        origin = _origin_from_url(ref)
        if origin:
            headers["Origin"] = origin
    return headers


def _record_sz2_referer(sessions: Any, page_url: str, *, sz2_base: str) -> None:
    clean = (page_url or "").strip().split("?", 1)[0].split("#", 1)[0]
    if not clean:
        return
    if _is_sz2_login_html("", clean, sz2_base):
        return
    try:
        sessions.sz2_referer = clean
        if "attwfstudmenu.aspx" in clean.lower():
            sessions.sz2_menu_warmed = True
    except Exception:
        pass


def _exam_timetable_timeout(sessions: Any) -> float:
    base_timeout = float(getattr(sessions, "timeout_seconds", 20) or 20)
    # Studzone2's FrmEpsTimetable.aspx Oracle query routinely takes 13-22s on the live portal;
    # extend timeout when running with normal production timeouts while preserving fast test timeouts.
    if base_timeout >= 15.0:
        return max(base_timeout, 35.0)
    return base_timeout


def _is_sz2_menu_html(html_text: str, final_url: str = "", sz2_base: str = STUDZONE2_BASE) -> bool:
    if final_url and "attwfstudmenu.aspx" in final_url.lower():
        return True
    if not html_text:
        return False
    low = html_text.lower()
    if 'id="dgresult"' in low:
        return False
    return "title1_menu1" in low and "frmepstimetable.aspx" in low


def _extract_sz2_notice_ok_postback(
    html_text: str,
    page_url: str,
    *,
    allowed_host: str,
    sz2_base: str,
) -> tuple[str, dict[str, str]] | None:
    """
    Detects a read-only Studzone2 notice / confirmation interstitial before the exam timetable
    table (with fresh ASP.NET hidden fields and an 'Ok'/'Continue'/'Proceed' submit button).
    Returns `(action_url, post_payload)` or `None`.
    NEVER triggers if the page already has a populated exam timetable, is a login page,
    is broken HTML, or is an explicit unpublished timetable message without a notice prompt.
    """
    if not html_text or _is_sz2_login_html(html_text, page_url, sz2_base):
        return None
    if detect_broken_html(html_text) is not None:
        return None

    soup = BeautifulSoup(html_text, "lxml")
    form = soup.find("form")
    if form is None:
        return None

    method = (form.get("method") or "post").strip().lower()
    if method != "post":
        return None

    action_url = _resolve_same_host_portal_url(form.get("action") or "", page_url, allowed_host)
    if not action_url:
        return None
    sz2_path = (urlsplit(sz2_base).path or "/studzone2/").rstrip("/").lower() + "/"
    if not urlsplit(action_url).path.lower().startswith(sz2_path):
        return None

    page_text = " ".join(soup.get_text(" ", strip=True).split())
    if _SZ2_UNPUBLISHED_TEXT_RE.search(page_text) and not _SZ2_NOTICE_PROMPT_RE.search(page_text):
        return None

    # Find a single safe read-only confirmation button ('Ok', 'Continue', 'Proceed', etc.)
    btn_name = ""
    btn_val = ""
    for inp in form.find_all(["input", "button"]):
        itype = (inp.get("type") or ("submit" if inp.name == "button" else "")).strip().lower()
        if itype not in ("submit", "image"):
            continue
        name = (inp.get("name") or "").strip()
        val = (inp.get("value") or inp.get_text(" ", strip=True) or "").strip()
        if not name or _SZ2_FORBIDDEN_BTN_NAME_RE.search(name):
            continue
        if _SZ2_NOTICE_OK_BTN_RE.fullmatch(val):
            btn_name = name
            btn_val = val or "Ok"
            break

    if not btn_name:
        return None

    payload = _extract_form_hidden_inputs(form, soup)
    payload[btn_name] = btn_val
    return action_url, payload


def _is_sz2_login_html(
    html_text: str,
    final_url: str = "",
    sz2_base: str = STUDZONE2_BASE,
) -> bool:
    """Detects whether a studzone2 response is a login redirect / expired session.
    Never treats ordinary error pages or unpublished/on-process pages as session expiry."""
    base = sz2_base.rstrip("/").lower()
    if final_url:
        norm_url = final_url.split("?", 1)[0].rstrip("/").lower()
        if norm_url in (
            base,
            f"{base}/default.aspx",
            f"{base}/login.aspx",
            f"{base}/frmlogin.aspx",
            f"{base}/attwfloginpage.aspx",
        ) or norm_url.endswith("/login.aspx") or norm_url.endswith("/attwfloginpage.aspx"):
            return True
    if not html_text:
        return False
    low = html_text.lower()
    if "txtpwdcheck" in low and "txtusercheck" in low:
        return True
    if detect_broken_html(html_text) is not None:
        return False
    if _SZ2_JS_LOGIN_REDIRECT_RE.search(html_text[:8192]) and 'id="dgresult"' not in low:
        return True
    if _SESSION_EXPIRED_TEXT_RE.search(html_text[:8192]) and not any(
        m in low
        for m in (
            'id="pdgcourse"',
            'id="dgresult"',
            'id="itstud"',
            'id="prettydatagrid3"',
            "on process",
            "not yet published",
            "yet to be published",
        )
    ):
        return True
    return False


def is_valid_pdf_response(
    status_code: int,
    content_type: str | None,
    head_bytes: bytes,
) -> bool:
    if status_code != 200:
        return False
    ctype = (content_type or "").split(";")[0].strip().lower()
    if ctype not in ("application/pdf", "application/x-pdf"):
        return False
    return len(head_bytes) >= 5 and head_bytes.startswith(b"%PDF")


def _read_response_sample(resp: requests.Response, max_bytes: int = 65536) -> bytes:
    ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
    iter_fn = getattr(resp, "iter_content", None)
    if callable(iter_fn):
        buf = bytearray()
        try:
            it = iter_fn(chunk_size=4096)
            for chunk in it:
                if not isinstance(chunk, (bytes, bytearray)) or not chunk:
                    continue
                buf.extend(chunk)
                if ctype in ("application/pdf", "application/x-pdf") and len(buf) >= 16:
                    break
                if len(buf) >= max_bytes:
                    break
            if buf:
                return bytes(buf[:max_bytes])
        except Exception:
            pass

    raw_content = getattr(resp, "content", b"")
    if isinstance(raw_content, (bytes, bytearray)):
        return bytes(raw_content[:max_bytes])
    return b""


# ---------------------------------------------------------------------------
# Authentication (single-attempt, TLS-verified, zero auto-retry, throttle-aware)
# ---------------------------------------------------------------------------


def _sync_get_login_page(
    session: requests.Session,
    portal_name: str,
    url: str,
    *,
    cfg: PortalConfig,
    timeout_seconds: int,
) -> requests.Response:
    """Fetches a login page with no-cache headers and up to 3 transient retries (never retries 429/404)."""
    max_retries = cfg.max_retries
    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        t0 = time.monotonic()
        r1: requests.Response | None = None
        try:
            r1 = session.get(
                url,
                headers={"Cache-Control": "no-cache", "Pragma": "no-cache"},
                verify=cfg.verify_tls,
                timeout=timeout_seconds,
            )
            elapsed_ms = (time.monotonic() - t0) * 1000.0
            _log_portal_exchange(
                portal_name,
                "login_get",
                method="GET",
                target_url=url,
                elapsed_ms=elapsed_ms,
                resp=r1,
            )
            _check_throttle_response(r1, context=portal_name)
            status_code = int(getattr(r1, "status_code", 200) or 200)
            if status_code in (404, 410):
                raise PortalChangedError(
                    f"PSG Tech {portal_name.title()}'s login page URL appears to have changed."
                )
            if status_code in _RETRYABLE_HTTP_STATUSES and attempt < max_retries:
                time.sleep(_compute_retry_delay(attempt, cfg.retry_base_delay_seconds))
                continue
            r1.raise_for_status()
            return r1
        except (PortalThrottledError, PortalChangedError):
            raise
        except _SYNC_RETRYABLE_EXCEPTIONS as exc:
            _log_portal_exchange(
                portal_name,
                "login_get",
                method="GET",
                target_url=url,
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                resp=r1,
                exc=exc,
            )
            last_exc = exc
            if attempt < max_retries:
                time.sleep(_compute_retry_delay(attempt, cfg.retry_base_delay_seconds))
                continue
            if isinstance(exc, requests.Timeout):
                raise PortalTimeoutError(
                    f"PSG Tech {portal_name.title()} timed out while loading the login page. Please try again in a moment."
                ) from exc
            raise PortalUnavailableError(
                f"PSG Tech {portal_name.title()} appears to be down or unreachable right now. Please try again shortly."
            ) from exc
        except requests.RequestException as exc:
            _log_portal_exchange(
                portal_name,
                "login_get",
                method="GET",
                target_url=url,
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                resp=r1,
                exc=exc,
            )
            raise PortalUnavailableError(
                f"PSG Tech {portal_name.title()} appears to be down or unreachable right now. Please try again shortly.",
                error_type="server_error" if r1 is not None and int(getattr(r1, "status_code", 0) or 0) >= 500 else "connection_error",
            ) from exc
    assert last_exc is not None
    raise PortalUnavailableError(
        f"PSG Tech {portal_name.title()} appears to be down or unreachable right now. Please try again shortly."
    ) from last_exc


def login_studzone1(
    roll_number: str,
    password: str,
    timeout_seconds: int = 25,
    delay_seconds: float = 0.25,
    *,
    portal_config: PortalConfig | None = None,
) -> requests.Session:
    """Single-credential-attempt login to studzone1. NEVER retries wrong passwords, CAPTCHAs, or 429s."""
    cfg = portal_config or PortalConfig(timeout_seconds=timeout_seconds, delay_seconds=delay_seconds)
    urls = cfg.urls()
    session = requests.Session()
    _attach_portal_tls_adapter(session, cfg.verify_tls)
    session.headers.update(DEFAULT_HEADERS)

    stale_retried = False
    max_transient_retries = cfg.max_retries
    for attempt in range(max_transient_retries + 1):
        r1 = _sync_get_login_page(
            session, "studzone1", urls["sz1_login"], cfg=cfg, timeout_seconds=timeout_seconds
        )

        captcha = detect_active_captcha(r1.text)
        if captcha:
            raise CaptchaRequiredError(
                "A CAPTCHA challenge appeared on studzone. Automatic login cannot proceed."
            )

        soup = BeautifulSoup(r1.text, "lxml")
        form = soup.find("form")
        roll_el = soup.find("input", {"name": "rollno"})
        pwd_el = soup.find("input", {"name": "password"})
        if not (form and roll_el and pwd_el):
            missing = [
                name
                for name, el in (("form", form), ("rollno", roll_el), ("password", pwd_el))
                if el is None
            ]
            portal_logger.warning(
                "portal_form_changed portal=studzone1 url=%s missing_fields=%s",
                sanitize_portal_url_for_log(getattr(r1, "url", urls["sz1_login"])),
                missing,
            )
            raise PortalChangedError(
                "PSG Tech Studzone's login page fields appear to have changed, so CampusOS could not sign in automatically."
            )

        payload = _extract_form_hidden_inputs(form, soup)
        token_el = soup.find("input", {"name": "__RequestVerificationToken"})
        if token_el is not None:
            payload.setdefault("__RequestVerificationToken", token_el.get("value", "") or "")
        else:
            payload.setdefault("__RequestVerificationToken", "")
        payload.update(
            {
                "rollno": roll_number.strip().upper(),
                "password": password,
                "chkterms": "on",
            }
        )
        action = urljoin(r1.url, form.get("action") or "")
        post_headers: dict[str, str] = {"Referer": r1.url}
        origin = _origin_from_url(r1.url)
        if origin:
            post_headers["Origin"] = origin

        if delay_seconds > 0:
            time.sleep(delay_seconds)
        t1 = time.monotonic()
        r2: requests.Response | None = None
        try:
            r2 = session.post(
                action,
                data=payload,
                headers=post_headers,
                verify=cfg.verify_tls,
                timeout=timeout_seconds,
                allow_redirects=True,
            )
            elapsed_ms = (time.monotonic() - t1) * 1000.0
            _log_portal_exchange(
                "studzone1", "login_post", method="POST", target_url=action, elapsed_ms=elapsed_ms, resp=r2
            )
            _check_throttle_response(r2, context="studzone1 login")
            status_code = int(getattr(r2, "status_code", 200) or 200)
            if status_code in (404, 410):
                raise PortalChangedError(
                    "PSG Tech Studzone's login endpoint appears to have changed."
                )
            if detect_stale_aspnet_error(r2.text):
                if not stale_retried:
                    stale_retried = True
                    continue
                raise StaleAspNetFieldsError(
                    "PSG Tech Studzone rejected the login form token. Please try signing in again."
                )
            if status_code in _RETRYABLE_HTTP_STATUSES:
                if attempt < max_transient_retries:
                    time.sleep(_compute_retry_delay(attempt, cfg.retry_base_delay_seconds))
                    continue
                raise PortalUnavailableError(
                    "PSG Tech Studzone is unavailable right now during sign-in. Please try again shortly.",
                    error_type="server_error",
                )
            r2.raise_for_status()
        except (PortalThrottledError, PortalChangedError, StaleAspNetFieldsError, PortalUnavailableError):
            raise
        except _SYNC_RETRYABLE_EXCEPTIONS as exc:
            _log_portal_exchange(
                "studzone1",
                "login_post",
                method="POST",
                target_url=action,
                elapsed_ms=(time.monotonic() - t1) * 1000.0,
                resp=r2,
                exc=exc,
            )
            if attempt < max_transient_retries:
                time.sleep(_compute_retry_delay(attempt, cfg.retry_base_delay_seconds))
                continue
            if isinstance(exc, requests.Timeout):
                raise PortalTimeoutError(
                    "PSG Tech Studzone timed out while verifying your sign-in. Please try again in a moment."
                ) from exc
            raise PortalUnavailableError(
                "PSG Tech Studzone is unavailable right now during sign-in. Please try again shortly."
            ) from exc
        except requests.RequestException as exc:
            _log_portal_exchange(
                "studzone1",
                "login_post",
                method="POST",
                target_url=action,
                elapsed_ms=(time.monotonic() - t1) * 1000.0,
                resp=r2,
                exc=exc,
            )
            raise PortalUnavailableError(
                "PSG Tech Studzone is unavailable right now during sign-in. Please try again shortly."
            ) from exc

        captcha2 = detect_active_captcha(r2.text)
        if captcha2:
            raise CaptchaRequiredError("A CAPTCHA challenge appeared after submitting studzone login.")

        soup2 = BeautifulSoup(r2.text, "lxml")
        still_on_login = bool(
            soup2.find("input", {"name": "password"}) and soup2.find("input", {"name": "rollno"})
        )
        if still_on_login:
            err_msg = "Incorrect roll number or password."
            m = re.search(r'"message"\s*:\s*"([^"]{1,160})"', r2.text)
            if m:
                err_msg = m.group(1)
            if _THROTTLE_TEXT_RE.search(err_msg) or _THROTTLE_TEXT_RE.search(r2.text[:4096]):
                raise PortalThrottledError(
                    "The college portal temporarily restricted login for this account. Please wait before trying again.",
                    retry_after=300,
                    scope="student",
                )
            # NEVER retry wrong passwords!
            raise InvalidCredentialsError(err_msg)

        return session

    raise PortalUnavailableError(
        "PSG Tech Studzone is unavailable right now during sign-in. Please try again shortly."
    )


def login_studzone2(
    roll_number: str,
    password: str,
    timeout_seconds: int = 25,
    delay_seconds: float = 0.25,
    *,
    portal_config: PortalConfig | None = None,
) -> requests.Session:
    """Single-credential-attempt login to studzone2. NEVER retries wrong passwords, CAPTCHAs, or 429s."""
    cfg = portal_config or PortalConfig(timeout_seconds=timeout_seconds, delay_seconds=delay_seconds)
    urls = cfg.urls()
    session = requests.Session()
    _attach_portal_tls_adapter(session, cfg.verify_tls)
    session.headers.update(DEFAULT_HEADERS)

    stale_retried = False
    max_transient_retries = cfg.max_retries
    for attempt in range(max_transient_retries + 1):
        r1 = _sync_get_login_page(
            session, "studzone2", urls["sz2_login"], cfg=cfg, timeout_seconds=timeout_seconds
        )

        captcha = detect_active_captcha(r1.text)
        if captcha:
            raise CaptchaRequiredError(
                "A CAPTCHA challenge appeared on studzone2. Automatic login cannot proceed."
            )

        soup = BeautifulSoup(r1.text, "lxml")
        form = soup.find("form")
        user_el = soup.find("input", {"name": "txtusercheck"})
        pwd_el = soup.find("input", {"name": "txtpwdcheck"})
        if not (form and user_el and pwd_el):
            missing = [
                name
                for name, el in (("form", form), ("txtusercheck", user_el), ("txtpwdcheck", pwd_el))
                if el is None
            ]
            portal_logger.warning(
                "portal_form_changed portal=studzone2 url=%s missing_fields=%s",
                sanitize_portal_url_for_log(getattr(r1, "url", urls["sz2_login"])),
                missing,
            )
            raise PortalChangedError(
                "PSG Tech Studzone2's login page fields appear to have changed, so CampusOS could not sign in automatically."
            )

        payload = _extract_form_hidden_inputs(form, soup)
        payload.update(
            {
                "rdolst": "S",
                "txtusercheck": roll_number.strip().upper(),
                "txtpwdcheck": password,
                "abcd3": "Login",
            }
        )

        action = urljoin(r1.url, form.get("action") or "")
        post_headers: dict[str, str] = {"Referer": r1.url}
        origin = _origin_from_url(r1.url)
        if origin:
            post_headers["Origin"] = origin

        if delay_seconds > 0:
            time.sleep(delay_seconds)
        t1 = time.monotonic()
        r2: requests.Response | None = None
        try:
            r2 = session.post(
                action,
                data=payload,
                headers=post_headers,
                verify=cfg.verify_tls,
                timeout=timeout_seconds,
                allow_redirects=True,
            )
            elapsed_ms = (time.monotonic() - t1) * 1000.0
            _log_portal_exchange(
                "studzone2", "login_post", method="POST", target_url=action, elapsed_ms=elapsed_ms, resp=r2
            )
            _check_throttle_response(r2, context="studzone2 login")
            status_code = int(getattr(r2, "status_code", 200) or 200)
            if status_code in (404, 410):
                raise PortalChangedError(
                    "PSG Tech Studzone2's login endpoint appears to have changed."
                )
            if detect_stale_aspnet_error(r2.text):
                if not stale_retried:
                    stale_retried = True
                    continue
                raise StaleAspNetFieldsError(
                    "PSG Tech Studzone2 rejected stale ASP.NET ViewState fields. Please try signing in again."
                )
            if status_code in _RETRYABLE_HTTP_STATUSES:
                if attempt < max_transient_retries:
                    time.sleep(_compute_retry_delay(attempt, cfg.retry_base_delay_seconds))
                    continue
                raise PortalUnavailableError(
                    "PSG Tech Studzone2 is unavailable right now during sign-in. Please try again shortly.",
                    error_type="server_error",
                )
            r2.raise_for_status()
        except (PortalThrottledError, PortalChangedError, StaleAspNetFieldsError, PortalUnavailableError):
            raise
        except _SYNC_RETRYABLE_EXCEPTIONS as exc:
            _log_portal_exchange(
                "studzone2",
                "login_post",
                method="POST",
                target_url=action,
                elapsed_ms=(time.monotonic() - t1) * 1000.0,
                resp=r2,
                exc=exc,
            )
            if attempt < max_transient_retries:
                time.sleep(_compute_retry_delay(attempt, cfg.retry_base_delay_seconds))
                continue
            if isinstance(exc, requests.Timeout):
                raise PortalTimeoutError(
                    "PSG Tech Studzone2 timed out during sign-in. Please try again in a moment."
                ) from exc
            raise PortalUnavailableError(
                "PSG Tech Studzone2 is unavailable right now during sign-in. Please try again shortly."
            ) from exc
        except requests.RequestException as exc:
            _log_portal_exchange(
                "studzone2",
                "login_post",
                method="POST",
                target_url=action,
                elapsed_ms=(time.monotonic() - t1) * 1000.0,
                resp=r2,
                exc=exc,
            )
            raise PortalUnavailableError(
                "PSG Tech Studzone2 is unavailable right now during sign-in. Please try again shortly."
            ) from exc

        captcha2 = detect_active_captcha(r2.text)
        if captcha2:
            raise CaptchaRequiredError("A CAPTCHA challenge appeared on studzone2.")

        soup2 = BeautifulSoup(r2.text, "lxml")
        if soup2.find("input", {"name": "txtpwdcheck"}):
            if _THROTTLE_TEXT_RE.search(r2.text[:4096]):
                raise PortalThrottledError(
                    "The college portal temporarily restricted login on studzone2. Please wait before trying again.",
                    retry_after=300,
                    scope="student",
                )
            # NEVER retry wrong passwords!
            raise InvalidCredentialsError("Incorrect roll number or password on studzone2.")

        broken2 = detect_broken_html(r2.text)
        if broken2 is not None:
            raise PortalUnavailableError(
                "PSG Tech Studzone2 returned an error page during sign-in. Please try again shortly.",
                error_type=broken2[0],
            )

        r2_check_url = (getattr(r2, "url", "") or "") if getattr(r2, "history", None) else ""
        if _is_sz2_login_html(r2.text, r2_check_url, cfg.sz2_base):
            raise PortalUnavailableError(
                "PSG Tech Studzone2 did not establish a valid session during sign-in. Please try again shortly.",
                error_type="session_expired",
            )

        landing_url = str(getattr(r2, "url", "") or "").strip()
        if landing_url and not _is_sz2_login_html("", landing_url, cfg.sz2_base):
            setattr(session, "_sz2_landing_url", landing_url.split("?", 1)[0])

        return session

    raise PortalUnavailableError(
        "PSG Tech Studzone2 is unavailable right now during sign-in. Please try again shortly."
    )


def authenticate_portals(
    roll_number: str,
    password: str,
    timeout_seconds: int = 25,
    delay_seconds: float = 0.25,
    *,
    portal_config: PortalConfig | None = None,
) -> PortalSessions:
    """
    Authenticates against studzone1 first (single attempt, no retries), then studzone2
    (single attempt, no retries). If studzone1 rejects credentials, studzone2 is NOT called.
    """
    cfg = portal_config or PortalConfig(timeout_seconds=timeout_seconds, delay_seconds=delay_seconds)
    norm_roll = roll_number.strip().upper()
    s1 = login_studzone1(
        norm_roll,
        password,
        timeout_seconds=timeout_seconds,
        delay_seconds=delay_seconds,
        portal_config=cfg,
    )
    s2 = login_studzone2(
        norm_roll,
        password,
        timeout_seconds=timeout_seconds,
        delay_seconds=delay_seconds,
        portal_config=cfg,
    )
    return PortalSessions(
        roll_number=norm_roll,
        sz1=s1,
        sz2=s2,
        sz1_lock=threading.Lock(),
        sz2_lock=threading.Lock(),
        delay_seconds=delay_seconds,
        timeout_seconds=timeout_seconds,
        config=cfg,
    )


# ---------------------------------------------------------------------------
# Separate per-dataset fetch & parse functions (full per-page error isolation)
# ---------------------------------------------------------------------------


def _fetch_photo_candidate(
    sessions: PortalSessions,
    raw_src: str,
    *,
    page_url: str,
    portal_root: str,
    preferred_portal: str,
) -> tuple[bytes, str] | None:
    src = (raw_src or "").strip()
    if not src or is_placeholder_photo_url(src):
        return None

    if src.lower().startswith("data:"):
        decoded = decode_inline_photo(src)
        pattern = sanitize_photo_url_pattern(src)
        if decoded:
            photo_logger.info(
                "photo_fetch status=200 content_type=%s size=%d url_pattern=%s",
                decoded[1],
                len(decoded[0]),
                pattern,
            )
            return decoded
        photo_logger.warning(
            "photo_fetch status=0 content_type=invalid_inline size=0 url_pattern=%s",
            pattern,
        )
        return None

    resolved_url = resolve_portal_image_url(
        src,
        page_url,
        portal_root,
        allowed_host=sessions.config.allowed_host(),
        force_scheme=sessions.config.allowed_scheme(),
    )
    if not resolved_url:
        photo_logger.warning(
            "photo_fetch status=0 content_type=blocked_url size=0 url_pattern=%s",
            sanitize_photo_url_pattern(src),
        )
        return None

    url_pattern = sanitize_photo_url_pattern(resolved_url)
    path_low = urlsplit(resolved_url).path.lower()
    # Strictly isolate cookies per portal — never send sz1 cookies to /studzone2/ or vice versa.
    if path_low.startswith("/studzone2/"):
        attempts = [("sz2", sessions.get_sz2_raw)]
    elif path_low.startswith("/studzone/"):
        attempts = [("sz1", sessions.get_sz1_raw)]
    elif preferred_portal == "sz1":
        attempts = [("sz1", sessions.get_sz1_raw)]
    else:
        attempts = [("sz2", sessions.get_sz2_raw)]

    req_headers = {
        "Referer": page_url,
        "Accept": IMAGE_ACCEPT_HEADER,
    }

    for idx, (_portal_tag, getter) in enumerate(attempts):
        pr = None
        for retry_idx in range(min(2, sessions.config.max_retries) + 1):
            try:
                pr = getter(resolved_url, headers=req_headers)
            except _SYNC_RETRYABLE_EXCEPTIONS as exc:
                if retry_idx < min(2, sessions.config.max_retries):
                    time.sleep(_compute_retry_delay(retry_idx, sessions.config.retry_base_delay_seconds))
                    continue
                photo_logger.warning(
                    "photo_fetch status=0 content_type=network_error size=0 url_pattern=%s",
                    url_pattern,
                )
                raise PortalUnavailableError("Photo fetch network error") from exc
            except Exception as exc:
                photo_logger.warning(
                    "photo_fetch status=0 content_type=network_error size=0 url_pattern=%s",
                    url_pattern,
                )
                raise PortalUnavailableError("Photo fetch error") from exc

            st = int(getattr(pr, "status_code", 0) or 0)
            if st in _RETRYABLE_HTTP_STATUSES and retry_idx < min(2, sessions.config.max_retries):
                time.sleep(_compute_retry_delay(retry_idx, sessions.config.retry_base_delay_seconds))
                continue
            break

        assert pr is not None
        raw_bytes = pr.content or b""
        raw_ctype = (pr.headers.get("Content-Type") or "").split(";")[0].strip().lower() or "none"
        status_code = int(getattr(pr, "status_code", 0) or 0)
        size = len(raw_bytes)

        if status_code >= 500 or status_code == 0:
            photo_logger.warning(
                "photo_fetch status=%d content_type=%s size=%d url_pattern=%s",
                status_code,
                raw_ctype,
                size,
                url_pattern,
            )
            raise PortalUnavailableError(f"Photo server error (HTTP {status_code})")

        if status_code == 200:
            validated = detect_image_content_type_and_bytes(raw_bytes)
            if validated is not None:
                photo_logger.info(
                    "photo_fetch status=%d content_type=%s size=%d url_pattern=%s",
                    status_code,
                    validated[1],
                    len(validated[0]),
                    url_pattern,
                )
                return validated

            photo_logger.warning(
                "photo_fetch status=%d content_type=%s size=%d url_pattern=%s",
                status_code,
                raw_ctype,
                size,
                url_pattern,
            )
            text_sample = raw_bytes[:4096].decode("utf-8", errors="ignore")
            final_url = getattr(pr, "url", "") or ""
            if idx == 0 and (
                _is_sz1_login_html(text_sample, final_url, sessions.config.sz1_base)
                or _is_sz2_login_html(text_sample)
            ):
                continue
            return None

        photo_logger.warning(
            "photo_fetch status=%d content_type=%s size=%d url_pattern=%s",
            status_code,
            raw_ctype,
            size,
            url_pattern,
        )
        if idx == 0 and status_code in (401, 403):
            continue
        return None

    return None


def _classify_fetch_exc(exc: BaseException) -> tuple[str, int]:
    resp = getattr(exc, "response", None)
    status_code = int(getattr(resp, "status_code", 0) or 0)
    explicit = getattr(exc, "error_type", None)
    if isinstance(explicit, str) and explicit:
        return explicit, status_code
    name = type(exc).__name__.lower()
    if "timeout" in name:
        return "timeout", status_code
    if any(k in name for k in ("connect", "network", "readerror", "writeerror", "closeerror", "remoteprotocol", "chunked")):
        return "connection_error", status_code
    if status_code >= 500:
        return "server_error", status_code
    if status_code in (404, 410):
        return "changed_html", status_code
    return "unknown", status_code


def _extract_page_antiforgery_token(html: str) -> str | None:
    if not html or "__requestverificationtoken" not in html.lower():
        return None
    soup = BeautifulSoup(html, "lxml")
    tok = soup.find("input", {"name": "__RequestVerificationToken"})
    if tok:
        val = (tok.get("value") or "").strip()
        if val:
            return val
    return None


def fetch_profile_and_photo(
    sessions: PortalSessions,
) -> tuple[dict[str, Any], tuple[bytes, str] | None]:
    """Fetches profile from studzone1 & studzone2 and extracts verified student photo bytes."""
    sz1_data: dict[str, Any] | None = None
    sz2_data: dict[str, Any] | None = None
    photo: tuple[bytes, str] | None = None
    sz1_page_url = sessions.url("sz1_profile")
    sz2_page_url = sessions.url("sz2_profile")
    last_err_type: str | None = None
    last_http_status = 0
    photo_fetch_failed = False

    try:
        r1 = sessions.get_sz1(sessions.url("sz1_profile"))
        last_http_status = int(getattr(r1, "status_code", 200) or 200)
        sz1_page_url = getattr(r1, "url", None) or sessions.url("sz1_profile")
        if _is_sz1_login_html(r1.text, sz1_page_url, sessions.config.sz1_base):
            raise PortalSessionExpiredError("Studzone1 session expired.", portal="sz1")
        broken1 = detect_broken_html(r1.text)
        if broken1 is not None:
            last_err_type = broken1[0]
            sz1_data = None
        else:
            parsed1, photo = parse_studzone_profile(r1.text)
            if parsed1:
                parsed_roll1 = (parsed1.get("fields") or {}).get("Roll No")
                _assert_roll_matches(parsed_roll1, sessions.roll_number, page=sz1_page_url)
                sz1_data = parsed1
                if photo is not None:
                    photo_logger.info(
                        "photo_fetch status=200 content_type=%s size=%d url_pattern=data:%s;base64",
                        photo[1],
                        len(photo[0]),
                        photo[1],
                    )
            elif _looks_like_changed_portal_html(
                r1.text, portal="sz1", expected_markers=("profile-card", "profile-info")
            ):
                last_err_type = "changed_html"
    except (PortalThrottledError, PortalSessionExpiredError, PortalIdentityMismatchError):
        raise
    except Exception as exc:
        last_err_type, st = _classify_fetch_exc(exc)
        if st:
            last_http_status = st
        sz1_data = None

    try:
        r2 = sessions.get_sz2(sessions.url("sz2_profile"), headers=_sz2_nav_headers(sessions))
        if not last_http_status:
            last_http_status = int(getattr(r2, "status_code", 200) or 200)
        sz2_page_url = getattr(r2, "url", None) or sessions.url("sz2_profile")
        if _is_sz2_login_html(r2.text, sz2_page_url, sessions.config.sz2_base):
            raise PortalSessionExpiredError("Studzone2 session expired.", portal="sz2")
        _record_sz2_referer(sessions, sz2_page_url, sz2_base=sessions.config.sz2_base)
        broken2 = detect_broken_html(r2.text)
        if broken2 is not None:
            if not last_err_type:
                last_err_type = broken2[0]
            sz2_data = None
        else:
            parsed2 = parse_studzone2_profile(r2.text)
            parsed_roll2 = (parsed2.get("academic") or {}).get("Rollno")
            _assert_roll_matches(parsed_roll2, sessions.roll_number, page=sz2_page_url)
            if (
                parsed2.get("academic")
                or parsed2.get("guardianName")
                or parsed2.get("contact")
                or parsed2.get("photoCandidates")
            ):
                sz2_data = parsed2
            elif _looks_like_changed_portal_html(
                r2.text, portal="sz2", expected_markers=("itstud", "dlsacad", "imgstud")
            ):
                if not last_err_type:
                    last_err_type = "changed_html"
    except (PortalThrottledError, PortalSessionExpiredError, PortalIdentityMismatchError):
        raise
    except Exception as exc:
        err2, st2 = _classify_fetch_exc(exc)
        if not last_err_type:
            last_err_type = err2
        if st2 and not last_http_status:
            last_http_status = st2
        sz2_data = None

    if photo is None and sz1_data:
        sz1_candidates = list(sz1_data.get("photoCandidates") or [])
        if not sz1_candidates and sz1_data.get("photoSrc"):
            sz1_candidates = [sz1_data["photoSrc"]]
        for cand in sz1_candidates:
            try:
                photo = _fetch_photo_candidate(
                    sessions,
                    cand,
                    page_url=sz1_page_url,
                    portal_root=sessions.config.sz1_base.rstrip("/") + "/",
                    preferred_portal="sz1",
                )
            except Exception:
                photo_fetch_failed = True
            if photo is not None:
                break

    if photo is None and sz2_data:
        sz2_candidates = list(sz2_data.get("photoCandidates") or [])
        if not sz2_candidates and sz2_data.get("photoSrc"):
            sz2_candidates = [sz2_data["photoSrc"]]
        for cand in sz2_candidates:
            try:
                photo = _fetch_photo_candidate(
                    sessions,
                    cand,
                    page_url=sz2_page_url,
                    portal_root=sessions.config.sz2_base.rstrip("/") + "/",
                    preferred_portal="sz2",
                )
            except Exception:
                photo_fetch_failed = True
            if photo is not None:
                break

    if sz1_data is None and sz2_data is None:
        return (
            make_result(
                "error",
                None,
                "Unable to fetch profile from either portal.",
                error_type=last_err_type or "unknown",
                http_status=last_http_status,
            ),
            None,
        )

    if photo is None:
        photo_logger.info(
            "photo_fetch status=404 content_type=none size=0 url_pattern=%s",
            sanitize_photo_url_pattern(sz2_page_url if sz2_data else sz1_page_url),
        )

    merged = merge_profiles(sessions.roll_number, sz1_data, sz2_data, has_photo=photo is not None)
    if photo_fetch_failed and isinstance(merged.get("data"), dict):
        merged["data"]["photoFetchFailed"] = True
    merged["httpStatus"] = last_http_status or 200
    return merged, photo


def _resolve_same_host_portal_url(raw_url: str, page_url: str, allowed_host: str) -> str | None:
    resolved = urljoin(page_url, (raw_url or "").strip())
    parsed = urlsplit(resolved)
    if parsed.scheme.lower() not in ("https", "http"):
        return None
    if (parsed.hostname or "").lower() != allowed_host.lower():
        return None
    return resolved


def _append_query_params(url: str, params: dict[str, str]) -> str:
    parsed = urlsplit(url)
    existing = dict(parse_qsl(parsed.query, keep_blank_values=True))
    existing.update(params)
    query = "&".join(f"{quote(str(k))}={quote(str(v))}" for k, v in existing.items())
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, query, ""))


def _extract_ajax_records_total(payload: Any) -> int | None:
    if not isinstance(payload, dict):
        return None
    for key in ("recordsTotal", "iTotalRecords", "total", "totalRecords"):
        raw = payload.get(key)
        if raw is not None:
            try:
                return int(str(raw).strip())
            except ValueError:
                continue
    return None


def fetch_attendance(
    sessions: PortalSessions,
    course_name_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    try:
        r1 = sessions.get_sz1(sessions.url("sz1_attendance"))
        http_status = int(getattr(r1, "status_code", 200) or 200)
        page_url = getattr(r1, "url", None) or sessions.url("sz1_attendance")
        if _is_sz1_login_html(r1.text, page_url, sessions.config.sz1_base):
            raise PortalSessionExpiredError("Studzone1 session expired.", portal="sz1")
        broken = detect_broken_html(r1.text)
        if broken is not None:
            return make_result("error", None, broken[1], error_type=broken[0], http_status=http_status)

        ajax_cfg = extract_attendance_ajax_config(r1.text)
        if ajax_cfg:
            ajax_url = _resolve_same_host_portal_url(
                ajax_cfg["url"], page_url, sessions.config.allowed_host()
            )
            if not ajax_url:
                return make_result(
                    "error",
                    None,
                    "Attendance AJAX endpoint pointed outside the trusted portal host.",
                    error_type="changed_html",
                    http_status=http_status,
                )
            page_size = 1000
            anti_tok = _extract_page_antiforgery_token(r1.text)
            ajax_headers = {
                "Referer": page_url,
                "X-Requested-With": "XMLHttpRequest",
                "Accept": "application/json, text/javascript, */*; q=0.01",
            }
            for _attempt in range(2):
                params = {"draw": "1", "start": "0", "length": str(page_size)}
                if anti_tok and ajax_cfg.get("method") == "POST":
                    params["__RequestVerificationToken"] = anti_tok
                if ajax_cfg.get("method") == "POST":
                    r_ajax = sessions.post_sz1_readonly(ajax_url, data=params, headers=ajax_headers)
                else:
                    r_ajax = sessions.get_sz1(_append_query_params(ajax_url, params), headers=ajax_headers)
                if _is_sz1_login_html(r_ajax.text, getattr(r_ajax, "url", "") or "", sessions.config.sz1_base):
                    raise PortalSessionExpiredError("Studzone1 session expired.", portal="sz1")
                ajax_json = r_ajax.json()
                total_records = _extract_ajax_records_total(ajax_json)
                if total_records is not None and total_records > page_size:
                    page_size = total_records
                    continue
                result = parse_attendance_ajax_payload(
                    ajax_json,
                    page_html=r1.text,
                    course_name_map=course_name_map,
                    fallback_roll=sessions.roll_number,
                )
                break
        else:
            result = parse_attendance_percentage(
                r1.text, course_name_map=course_name_map, fallback_roll=sessions.roll_number
            )

        if isinstance(result.get("data"), dict):
            _assert_roll_matches(
                result["data"].get("rollNumber"),
                sessions.roll_number,
                page=page_url,
            )

        if result["status"] == "not_published":
            if _looks_like_changed_portal_html(
                r1.text, portal="sz1", expected_markers=("id=\"example\"", "course code", "student percentage")
            ):
                return make_result(
                    "error",
                    None,
                    "Attendance page format appears to have changed.",
                    error_type="changed_html",
                    http_status=http_status,
                )
            # Optional secondary lookup on Studzone2 to capture informational text
            # like "On Process.....". Studzone1 already returned a valid `not_published`
            # page, so a Studzone2 session expiry or redirect here must NEVER turn
            # unpublished attendance into a sync error.
            try:
                r2 = sessions.get_sz2(sessions.url("sz2_attendance"))
                if not _is_sz2_login_html(
                    r2.text, getattr(r2, "url", "") or "", sessions.config.sz2_base
                ):
                    sz2_msg = parse_studzone2_attendance_status(r2.text)
                    if sz2_msg:
                        result["message"] = f"Portal status: {sz2_msg} Attendance is not yet published."
            except PortalThrottledError:
                raise
            except Exception:
                pass

        if result.get("status") == "error" and not result.get("errorType"):
            result["errorType"] = "partial_html"
        result["httpStatus"] = http_status
        return result
    except (PortalThrottledError, PortalSessionExpiredError, PortalIdentityMismatchError):
        raise
    except Exception as exc:
        err_type, st = _classify_fetch_exc(exc)
        return make_result(
            "error",
            None,
            f"Failed to fetch attendance: {type(exc).__name__}",
            error_type=err_type,
            http_status=st,
        )


def verify_course_plan_pdf(
    sessions: PortalSessions,
    course_code: str,
    *,
    action_url: str | None = None,
    form_data: dict[str, str] | None = None,
) -> str:
    clean_code = course_code.strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{4,12}", clean_code):
        return "missing"

    target_url = action_url or sessions.url("sz1_courseplan_report")
    payload = dict(form_data) if form_data else {"coursecode": clean_code}
    payload.setdefault("coursecode", clean_code)

    resp: requests.Response | None = None
    try:
        resp = sessions.post_sz1_readonly_raw(
            target_url,
            data=payload,
            headers={"Referer": sessions.url("sz1_courseplan")},
            stream=True,
        )
        status_code = int(getattr(resp, "status_code", 0) or 0)
        if status_code in (401, 403, 429) or status_code >= 500 or status_code == 0:
            return "check_failed"

        sample = _read_response_sample(resp)
        if is_valid_pdf_response(status_code, resp.headers.get("Content-Type"), sample):
            return "available"

        if status_code in (404, 204):
            return "missing"

        final_url = getattr(resp, "url", "") or ""
        text_sample = sample.decode("utf-8", errors="ignore")
        if _is_sz1_login_html(text_sample, final_url, sessions.config.sz1_base):
            return "check_failed"

        return "missing"
    except requests.RequestException:
        return "check_failed"
    except Exception:
        return "check_failed"
    finally:
        if resp is not None:
            close_fn = getattr(resp, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass


def fetch_courses(
    sessions: PortalSessions,
    course_selection_html: str | None = None,
    *,
    cached_pdf_statuses: dict[str, str] | None = None,
) -> dict[str, Any]:
    sz2_current = None
    sz1_cp = None
    courseplan_check_error = False
    last_err_type: str | None = None
    last_http_status = 0

    try:
        if course_selection_html is not None:
            html2 = course_selection_html
            sz2_url = sessions.url("sz2_grades")
        else:
            r2 = sessions.get_sz2(sessions.url("sz2_grades"))
            last_http_status = int(getattr(r2, "status_code", 200) or 200)
            sz2_url = getattr(r2, "url", "") or sessions.url("sz2_grades")
            html2 = r2.text
        if _is_sz2_login_html(html2, sz2_url, sessions.config.sz2_base):
            raise PortalSessionExpiredError("Studzone2 session expired.", portal="sz2")
        broken2 = detect_broken_html(html2)
        if broken2 is not None:
            last_err_type = broken2[0]
            sz2_current = None
        else:
            parsed2 = parse_course_selection_current(html2)
            if parsed2.get("courses") or not _looks_like_changed_portal_html(
                html2, portal="sz2", expected_markers=("prettydatagrid3", "pdgcourse", "course")
            ):
                sz2_current = parsed2
            else:
                last_err_type = "changed_html"
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception as exc:
        last_err_type, st = _classify_fetch_exc(exc)
        if st:
            last_http_status = st
        sz2_current = None

    try:
        r1 = sessions.get_sz1(sessions.url("sz1_courseplan"))
        if not last_http_status:
            last_http_status = int(getattr(r1, "status_code", 200) or 200)
        sz1_url = getattr(r1, "url", "") or sessions.url("sz1_courseplan")
        if _is_sz1_login_html(r1.text, sz1_url, sessions.config.sz1_base):
            raise PortalSessionExpiredError("Studzone1 session expired.", portal="sz1")
        broken1 = detect_broken_html(r1.text)
        if broken1 is not None:
            if not last_err_type:
                last_err_type = broken1[0]
            sz1_cp = None
            courseplan_check_error = True
        else:
            parsed1 = parse_courseplan_courses(r1.text)
            if parsed1 or not _looks_like_changed_portal_html(
                r1.text, portal="sz1", expected_markers=("courseplan", "coursecode")
            ):
                sz1_cp = parsed1
            else:
                if not last_err_type:
                    last_err_type = "changed_html"
                sz1_cp = None
                courseplan_check_error = True
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception as exc:
        err1, st1 = _classify_fetch_exc(exc)
        if not last_err_type:
            last_err_type = err1
        if st1 and not last_http_status:
            last_http_status = st1
        sz1_cp = None
        courseplan_check_error = True

    if sz2_current is None and sz1_cp is None:
        return make_result(
            "error",
            None,
            "Failed to fetch enrolled courses.",
            error_type=last_err_type or "unknown",
            http_status=last_http_status,
        )

    pdf_statuses: dict[str, str] = {}
    if sz1_cp is not None:
        for cp in sz1_cp:
            code = cp["code"]
            if cached_pdf_statuses and cached_pdf_statuses.get(code) == "available":
                pdf_statuses[code] = "available"
                continue
            if not cp.get("hasCoursePlanForm"):
                pdf_statuses[code] = "missing"
                continue
            action_url = (
                urljoin(sessions.url("sz1_courseplan"), cp["coursePlanFormAction"])
                if cp.get("coursePlanFormAction")
                else sessions.url("sz1_courseplan_report")
            )
            form_data = cp.get("coursePlanFormData") or {"coursecode": code}
            pdf_statuses[code] = verify_course_plan_pdf(
                sessions,
                code,
                action_url=action_url,
                form_data=form_data,
            )

    merged = merge_courses(
        sz2_current,
        sz1_cp,
        pdf_statuses=pdf_statuses,
        courseplan_check_error=courseplan_check_error,
    )
    merged["httpStatus"] = last_http_status or 200
    return merged


def fetch_timetable(
    sessions: PortalSessions,
    credits_by_code: dict[str, int] | None = None,
) -> dict[str, Any]:
    try:
        resp = sessions.get_sz1(sessions.url("sz1_timetable"))
        http_status = int(getattr(resp, "status_code", 200) or 200)
        page_url = getattr(resp, "url", "") or sessions.url("sz1_timetable")
        if _is_sz1_login_html(resp.text, page_url, sessions.config.sz1_base):
            raise PortalSessionExpiredError("Studzone1 session expired.", portal="sz1")
        broken = detect_broken_html(resp.text)
        if broken is not None:
            return make_result("error", None, broken[1], error_type=broken[0], http_status=http_status)
        parsed = parse_weekly_timetable(resp.text, credits_by_code=credits_by_code)
        if parsed["status"] == "not_published" and _looks_like_changed_portal_html(
            resp.text, portal="sz1", expected_markers=("timetable-table", "time table")
        ):
            return make_result(
                "error",
                None,
                "Timetable page format appears to have changed.",
                error_type="changed_html",
                http_status=http_status,
            )
        parsed["httpStatus"] = http_status
        return parsed
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception as exc:
        err_type, st = _classify_fetch_exc(exc)
        return make_result(
            "error",
            None,
            f"Failed to fetch timetable: {type(exc).__name__}",
            error_type=err_type,
            http_status=st,
        )


def fetch_internal_marks(
    sessions: PortalSessions,
    semester_label: str = "Current Semester",
    ca_pattern: str | None = None,
    term_key: str | None = None,
) -> dict[str, Any]:
    try:
        r_reg = sessions.get_sz1(sessions.url("sz1_ca_marks"))
        http_status = int(getattr(r_reg, "status_code", 200) or 200)
        page_url = getattr(r_reg, "url", "") or sessions.url("sz1_ca_marks")
        if _is_sz1_login_html(r_reg.text, page_url, sessions.config.sz1_base):
            raise PortalSessionExpiredError("Studzone1 session expired.", portal="sz1")
        broken = detect_broken_html(r_reg.text)
        if broken is not None:
            return make_result("error", None, broken[1], error_type=broken[0], http_status=http_status)
        reg = parse_ca_marks(
            r_reg.text,
            semester_label=semester_label,
            ca_pattern=ca_pattern,
            term_key=term_key,
        )
        if reg["status"] == "not_published" and _looks_like_changed_portal_html(
            r_reg.text, portal="sz1", expected_markers=("camarks", "assessment marks", "course code", "no-data-ca")
        ):
            return make_result(
                "error",
                None,
                "Internal marks page format appears to have changed.",
                error_type="changed_html",
                http_status=http_status,
            )
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception as exc:
        err_type, st = _classify_fetch_exc(exc)
        return make_result(
            "error",
            None,
            f"Failed to fetch internal marks: {type(exc).__name__}",
            error_type=err_type,
            http_status=st,
        )

    oe = None
    try:
        r_oe = sessions.get_sz1(sessions.url("sz1_ca_marks_oe"))
        if _is_sz1_login_html(r_oe.text, getattr(r_oe, "url", "") or "", sessions.config.sz1_base):
            raise PortalSessionExpiredError("Studzone1 session expired.", portal="sz1")
        if detect_broken_html(r_oe.text) is None:
            oe = parse_ca_marks(
                r_oe.text,
                semester_label=semester_label,
                ca_pattern=ca_pattern,
                term_key=term_key,
            )
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception:
        oe = None

    merged = merge_ca_marks(reg, oe)
    merged["httpStatus"] = http_status
    return merged


def fetch_ca_timetable(sessions: PortalSessions) -> dict[str, Any]:
    try:
        resp = sessions.get_sz1(sessions.url("sz1_ca_timetable"))
        http_status = int(getattr(resp, "status_code", 200) or 200)
        page_url = getattr(resp, "url", "") or sessions.url("sz1_ca_timetable")
        if _is_sz1_login_html(resp.text, page_url, sessions.config.sz1_base):
            raise PortalSessionExpiredError("Studzone1 session expired.", portal="sz1")
        broken = detect_broken_html(resp.text)
        if broken is not None:
            return make_result("error", None, broken[1], error_type=broken[0], http_status=http_status)
        parsed = parse_ca_test_timetable(resp.text)
        if parsed["status"] == "not_published" and _looks_like_changed_portal_html(
            resp.text, portal="sz1", expected_markers=("test-card", "ca test", "timetable", "no-data")
        ):
            return make_result(
                "error",
                None,
                "CA test timetable page format appears to have changed.",
                error_type="changed_html",
                http_status=http_status,
            )
        parsed["httpStatus"] = http_status
        return parsed
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception as exc:
        err_type, st = _classify_fetch_exc(exc)
        return make_result(
            "error",
            None,
            f"Failed to fetch CA timetable: {type(exc).__name__}",
            error_type=err_type,
            http_status=st,
        )


def _ensure_sz2_menu_context(sessions: PortalSessions) -> None:
    """
    Follows the browser's read-only navigation through Studzone2's authenticated menu page
    (`/studzone2/AttWfStudMenu.aspx`) once per session so subsequent exam pages carry a real
    Studzone2 Referer and session state. Confirms session expiry immediately if the menu
    itself redirects to login.
    """
    if getattr(sessions, "sz2_menu_warmed", False):
        return
    menu_url = sessions.url("sz2_menu")
    ref = getattr(sessions, "sz2_referer", "") or sessions.url("sz2_login")
    try:
        resp = sessions._request_with_readonly_backoff(
            lambda: sessions.get_sz2_raw(menu_url, headers={"Referer": ref}),
            portal="sz2",
            target_url=menu_url,
            method="GET",
            max_retries=0,
        )
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception:
        return

    status_code = int(getattr(resp, "status_code", 0) or 0)
    final_url = str(getattr(resp, "url", "") or menu_url)
    if status_code == 404:
        sessions.sz2_menu_warmed = True
        return
    if status_code == 200:
        if _is_sz2_login_html(getattr(resp, "text", "") or "", final_url, sessions.config.sz2_base):
            raise PortalSessionExpiredError(
                "Studzone2 session expired.", portal="sz2", confirmed=True
            )
        if detect_broken_html(getattr(resp, "text", "") or "") is None:
            _record_sz2_referer(sessions, final_url, sz2_base=sessions.config.sz2_base)
            sessions.sz2_menu_warmed = True


def _verify_sz2_session_alive(sessions: PortalSessions) -> bool:
    """
    Confirms whether the Studzone2 portal login itself is still authenticated before
    declaring the whole Studzone2 session expired from a single failing page.
    Returns True if Studzone2 is still authenticated, False if the login is confirmed expired.
    """
    for url_key in ("sz2_menu", "sz2_profile"):
        probe_url = sessions.url(url_key)
        try:
            resp = sessions._request_with_readonly_backoff(
                lambda u=probe_url: sessions.get_sz2_raw(
                    u, headers={"Referer": sessions.sz2_referer or sessions.url("sz2_login")}
                ),
                portal="sz2",
                target_url=probe_url,
                method="GET",
                max_retries=0,
            )
        except PortalSessionExpiredError:
            return False
        except PortalThrottledError:
            raise
        except Exception:
            # Network/transient issue during probe: do not falsely claim session expired
            return True

        status_code = int(getattr(resp, "status_code", 0) or 0)
        final_url = str(getattr(resp, "url", "") or probe_url)
        if status_code == 404 and url_key == "sz2_menu":
            continue
        if status_code in (401, 403):
            return False
        if status_code == 200:
            body = getattr(resp, "text", "") or ""
            if _is_sz2_login_html(body, final_url, sessions.config.sz2_base):
                return False
            if detect_broken_html(body) is None:
                _record_sz2_referer(sessions, final_url, sz2_base=sessions.config.sz2_base)
                return True
        return False
    return False


def fetch_exam_timetable(sessions: PortalSessions) -> dict[str, Any]:
    target_url = sessions.url("sz2_exam_timetable")
    tt_timeout = _exam_timetable_timeout(sessions)

    def _get_once() -> requests.Response:
        return sessions.get_sz2(
            target_url,
            headers=_sz2_nav_headers(sessions),
            timeout_seconds=tt_timeout,
        )

    def _handle_possible_redirect(http_status: int) -> requests.Response | dict[str, Any]:
        alive = _verify_sz2_session_alive(sessions)
        if not alive:
            raise PortalSessionExpiredError(
                "Studzone2 session expired.", portal="sz2", confirmed=True
            )
        # Studzone2 login itself is still valid — retry once with refreshed menu Referer
        retry_resp = _get_once()
        retry_status = int(getattr(retry_resp, "status_code", 200) or 200)
        retry_url = str(getattr(retry_resp, "url", "") or target_url)
        if _is_sz2_login_html(retry_resp.text, retry_url, sessions.config.sz2_base):
            return make_result(
                "error",
                None,
                "Semester exam timetable could not be loaded from Studzone2 right now. Click Retry to try again.",
                error_type="page_redirect",
                http_status=retry_status or http_status,
                page="/studzone2/FrmEpsTimetable.aspx",
            )
        return retry_resp

    try:
        _ensure_sz2_menu_context(sessions)
        try:
            resp = _get_once()
        except PortalSessionExpiredError as exc:
            recovered = _handle_possible_redirect(401)
            if isinstance(recovered, dict):
                return recovered
            resp = recovered

        http_status = int(getattr(resp, "status_code", 200) or 200)
        page_url = str(getattr(resp, "url", "") or target_url)
        if _is_sz2_login_html(resp.text, page_url, sessions.config.sz2_base):
            recovered = _handle_possible_redirect(http_status)
            if isinstance(recovered, dict):
                return recovered
            resp = recovered
            http_status = int(getattr(resp, "status_code", 200) or 200)
            page_url = str(getattr(resp, "url", "") or target_url)

        _record_sz2_referer(sessions, page_url, sz2_base=sessions.config.sz2_base)
        broken = detect_broken_html(resp.text)
        if broken is not None:
            return make_result("error", None, broken[1], error_type=broken[0], http_status=http_status)

        parsed = parse_semester_exam_timetable(resp.text)
        if parsed["status"] != "ready":
            notice_post = _extract_sz2_notice_ok_postback(
                resp.text,
                page_url,
                allowed_host=sessions.config.allowed_host(),
                sz2_base=sessions.config.sz2_base,
            )
            if notice_post is not None:
                post_url, post_payload = notice_post
                post_headers = _sz2_nav_headers(
                    sessions, referer_override=page_url, include_origin=True
                )
                try:
                    post_resp = sessions.post_sz2_readonly(
                        post_url,
                        data=post_payload,
                        headers=post_headers,
                        timeout_seconds=tt_timeout,
                    )
                except PortalSessionExpiredError:
                    if not _verify_sz2_session_alive(sessions):
                        raise PortalSessionExpiredError(
                            "Studzone2 session expired.", portal="sz2", confirmed=True
                        )
                    return make_result(
                        "error",
                        None,
                        "Semester exam timetable could not be loaded after the notice page. Click Retry to try again.",
                        error_type="page_redirect",
                        http_status=401,
                        page="/studzone2/FrmEpsTimetable.aspx",
                    )

                post_status = int(getattr(post_resp, "status_code", 200) or 200)
                post_final_url = str(getattr(post_resp, "url", "") or post_url)
                if _is_sz2_login_html(post_resp.text, post_final_url, sessions.config.sz2_base):
                    if not _verify_sz2_session_alive(sessions):
                        raise PortalSessionExpiredError(
                            "Studzone2 session expired.", portal="sz2", confirmed=True
                        )
                    return make_result(
                        "error",
                        None,
                        "Semester exam timetable could not be loaded after the notice page. Click Retry to try again.",
                        error_type="page_redirect",
                        http_status=post_status,
                        page="/studzone2/FrmEpsTimetable.aspx",
                    )
                if _is_sz2_menu_html(post_resp.text, post_final_url, sessions.config.sz2_base):
                    _record_sz2_referer(sessions, post_final_url, sz2_base=sessions.config.sz2_base)
                    return make_result(
                        "not_published",
                        [],
                        "Yet to be Published",
                        http_status=post_status,
                    )
                broken_post = detect_broken_html(post_resp.text)
                if broken_post is not None:
                    return make_result(
                        "error", None, broken_post[1], error_type=broken_post[0], http_status=post_status
                    )
                _record_sz2_referer(sessions, post_final_url, sz2_base=sessions.config.sz2_base)
                resp = post_resp
                http_status = post_status
                parsed = parse_semester_exam_timetable(post_resp.text)

        if parsed["status"] == "not_published" and _looks_like_changed_portal_html(
            resp.text,
            portal="sz2",
            expected_markers=("dgresult", "lblexamname", "exam", "timetable", "notice", "instructions"),
        ):
            return make_result(
                "error",
                None,
                "Exam timetable page format appears to have changed.",
                error_type="changed_html",
                http_status=http_status,
            )
        parsed["httpStatus"] = http_status
        return parsed
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception as exc:
        err_type, st = _classify_fetch_exc(exc)
        return make_result(
            "error",
            None,
            f"Failed to fetch semester exam timetable: {type(exc).__name__}",
            error_type=err_type,
            http_status=st,
        )


def fetch_seating(sessions: PortalSessions) -> dict[str, Any]:
    target_url = sessions.url("sz2_seating")

    def _get_once() -> requests.Response:
        return sessions.get_sz2(target_url, headers=_sz2_nav_headers(sessions))

    def _handle_possible_redirect(http_status: int) -> requests.Response | dict[str, Any]:
        if not _verify_sz2_session_alive(sessions):
            raise PortalSessionExpiredError(
                "Studzone2 session expired.", portal="sz2", confirmed=True
            )
        retry_resp = _get_once()
        retry_status = int(getattr(retry_resp, "status_code", 200) or 200)
        retry_url = str(getattr(retry_resp, "url", "") or target_url)
        if _is_sz2_login_html(retry_resp.text, retry_url, sessions.config.sz2_base):
            return make_result(
                "error",
                None,
                "Exam hall seating could not be loaded from Studzone2 right now. Click Retry to try again.",
                error_type="page_redirect",
                http_status=retry_status or http_status,
                page="/studzone2/EpsWfSeating.aspx",
            )
        return retry_resp

    try:
        _ensure_sz2_menu_context(sessions)
        try:
            resp = _get_once()
        except PortalSessionExpiredError:
            recovered = _handle_possible_redirect(401)
            if isinstance(recovered, dict):
                return recovered
            resp = recovered

        http_status = int(getattr(resp, "status_code", 200) or 200)
        page_url = str(getattr(resp, "url", "") or target_url)
        if _is_sz2_login_html(resp.text, page_url, sessions.config.sz2_base):
            recovered = _handle_possible_redirect(http_status)
            if isinstance(recovered, dict):
                return recovered
            resp = recovered
            http_status = int(getattr(resp, "status_code", 200) or 200)
            page_url = str(getattr(resp, "url", "") or target_url)

        _record_sz2_referer(sessions, page_url, sz2_base=sessions.config.sz2_base)
        broken = detect_broken_html(resp.text)
        if broken is not None:
            return make_result("error", None, broken[1], error_type=broken[0], http_status=http_status)
        parsed = parse_exam_seating(resp.text)
        if parsed["status"] == "not_published" and _looks_like_changed_portal_html(
            resp.text, portal="sz2", expected_markers=("seating", "epswfseating", "hall", "instructions")
        ):
            return make_result(
                "error",
                None,
                "Exam seating page format appears to have changed.",
                error_type="changed_html",
                http_status=http_status,
            )
        parsed["httpStatus"] = http_status
        return parsed
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception as exc:
        err_type, st = _classify_fetch_exc(exc)
        return make_result(
            "error",
            None,
            f"Failed to fetch seating: {type(exc).__name__}",
            error_type=err_type,
            http_status=st,
        )


def fetch_grades(
    sessions: PortalSessions,
    course_selection_html: str | None = None,
) -> tuple[dict[str, Any], str | None]:
    cs_parsed = None
    prov_parsed = None
    raw_cs_html = course_selection_html
    last_err_type: str | None = None
    last_http_status = 0

    try:
        if raw_cs_html is None:
            r_cs = sessions.get_sz2(sessions.url("sz2_grades"), headers=_sz2_nav_headers(sessions))
            last_http_status = int(getattr(r_cs, "status_code", 200) or 200)
            cs_url = getattr(r_cs, "url", "") or sessions.url("sz2_grades")
            if _is_sz2_login_html(r_cs.text, cs_url, sessions.config.sz2_base):
                raise PortalSessionExpiredError("Studzone2 session expired.", portal="sz2")
            _record_sz2_referer(sessions, cs_url, sz2_base=sessions.config.sz2_base)
            raw_cs_html = r_cs.text
        else:
            cs_url = sessions.url("sz2_grades")
        broken_cs = detect_broken_html(raw_cs_html)
        if broken_cs is not None:
            last_err_type = broken_cs[0]
            cs_parsed = None
        else:
            parsed_cs = parse_course_selection_grades(raw_cs_html, fallback_roll=sessions.roll_number)
            _assert_roll_matches(parsed_cs.get("rollNumber"), sessions.roll_number, page=cs_url)
            if parsed_cs.get("semesters") or not _looks_like_changed_portal_html(
                raw_cs_html, portal="sz2", expected_markers=("pdgcourse", "prettydatagrid3", "course")
            ):
                cs_parsed = parsed_cs
            else:
                last_err_type = "changed_html"
    except (PortalThrottledError, PortalSessionExpiredError, PortalIdentityMismatchError):
        raise
    except Exception as exc:
        last_err_type, st = _classify_fetch_exc(exc)
        if st:
            last_http_status = st
        cs_parsed = None

    try:
        r_prov = sessions.get_sz2(
            sessions.url("sz2_exam_result"), headers=_sz2_nav_headers(sessions)
        )
        if not last_http_status:
            last_http_status = int(getattr(r_prov, "status_code", 200) or 200)
        prov_url = getattr(r_prov, "url", "") or sessions.url("sz2_exam_result")
        if _is_sz2_login_html(r_prov.text, prov_url, sessions.config.sz2_base):
            raise PortalSessionExpiredError("Studzone2 session expired.", portal="sz2")
        _record_sz2_referer(sessions, prov_url, sz2_base=sessions.config.sz2_base)
        broken_p = detect_broken_html(r_prov.text)
        if broken_p is not None:
            if not last_err_type:
                last_err_type = broken_p[0]
            prov_parsed = None
        else:
            parsed_p = parse_provisional_exam_result(r_prov.text)
            if parsed_p.get("rollNumber"):
                _assert_roll_matches(parsed_p.get("rollNumber"), sessions.roll_number, page=prov_url)
            if parsed_p.get("semesters") or not _looks_like_changed_portal_html(
                r_prov.text, portal="sz2", expected_markers=("dgresult", "result")
            ):
                prov_parsed = parsed_p
            else:
                if not last_err_type:
                    last_err_type = "changed_html"
    except (PortalThrottledError, PortalSessionExpiredError, PortalIdentityMismatchError):
        raise
    except Exception as exc:
        err_p, st_p = _classify_fetch_exc(exc)
        if not last_err_type:
            last_err_type = err_p
        if st_p and not last_http_status:
            last_http_status = st_p
        prov_parsed = None

    if cs_parsed is None and prov_parsed is None:
        return (
            make_result(
                "error",
                None,
                "Failed to fetch semester grades.",
                error_type=last_err_type or "unknown",
                http_status=last_http_status,
            ),
            raw_cs_html,
        )

    merged = merge_semester_grades(cs_parsed, prov_parsed, fallback_roll=sessions.roll_number)
    merged["httpStatus"] = last_http_status or 200
    return merged, raw_cs_html


def fetch_holidays(
    semester_number: int | None = None,
    programme: str = "",
    configured_last_working_day: str | None = None,
    timeout_seconds: int = 20,
    *,
    portal_config: PortalConfig | None = None,
) -> dict[str, Any]:
    cfg = portal_config or PortalConfig(timeout_seconds=timeout_seconds)
    url = cfg.urls()["academic_schedule"]
    max_retries = cfg.max_retries
    last_err_type = "connection_error"
    last_status = 0

    for attempt in range(max_retries + 1):
        t0 = time.monotonic()
        resp: requests.Response | None = None
        try:
            resp = requests.get(
                url,
                headers=DEFAULT_HEADERS,
                verify=cfg.verify_tls,
                timeout=timeout_seconds,
            )
            _log_portal_exchange(
                "academic_schedule",
                f"attempt_{attempt}",
                method="GET",
                target_url=url,
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                resp=resp,
            )
            last_status = int(getattr(resp, "status_code", 0) or 0)
            _check_throttle_response(resp, context="academic schedule")
            if last_status in _RETRYABLE_HTTP_STATUSES and attempt < max_retries:
                time.sleep(_compute_retry_delay(attempt, cfg.retry_base_delay_seconds))
                continue
            resp.raise_for_status()
            calendars = resp.json()
            if not isinstance(calendars, list):
                return make_result(
                    "error",
                    None,
                    "Academic schedule returned an unexpected response format.",
                    error_type="changed_html",
                    http_status=last_status,
                )
            parsed = parse_academic_schedule(
                calendars,
                semester_number=semester_number,
                programme=programme,
                configured_last_working_day=configured_last_working_day,
            )
            parsed["httpStatus"] = last_status or 200
            return parsed
        except PortalThrottledError:
            raise
        except _SYNC_RETRYABLE_EXCEPTIONS as exc:
            _log_portal_exchange(
                "academic_schedule",
                f"attempt_{attempt}",
                method="GET",
                target_url=url,
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                resp=resp,
                exc=exc,
            )
            last_err_type, _ = _classify_fetch_exc(exc)
            if attempt < max_retries:
                time.sleep(_compute_retry_delay(attempt, cfg.retry_base_delay_seconds))
                continue
        except ValueError:
            return make_result(
                "error",
                None,
                "Academic schedule returned malformed JSON.",
                error_type="partial_html",
                http_status=last_status,
            )
        except Exception as exc:
            last_err_type, st = _classify_fetch_exc(exc)
            if st:
                last_status = st
            break

    return make_result(
        "error",
        None,
        "Academic schedule could not be loaded from the portal.",
        error_type=last_err_type,
        http_status=last_status,
    )


def fetch_course_plan_pdf(sessions: PortalSessions, course_code: str) -> tuple[bytes, str] | None:
    clean_code = course_code.strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{4,12}", clean_code):
        return None
    try:
        resp = sessions.post_sz1_readonly_raw(
            sessions.url("sz1_courseplan_report"),
            data={"coursecode": clean_code},
            headers={"Referer": sessions.url("sz1_courseplan")},
        )
    except requests.RequestException as exc:
        raise PortalUnavailableError("Unable to reach studzone course plan endpoint.") from exc

    _check_throttle_response(resp, context="course plan")
    status_code = int(getattr(resp, "status_code", 0) or 0)
    if status_code in (401, 403):
        raise InvalidCredentialsError("Portal session expired.")
    if status_code >= 500 or status_code == 0:
        raise PortalUnavailableError("Portal course plan endpoint is temporarily unavailable.")

    content = resp.content or b""
    if is_valid_pdf_response(status_code, resp.headers.get("Content-Type"), content[:16]):
        return content, "application/pdf"

    if status_code not in (404, 204):
        text_sample = content[:65536].decode("utf-8", errors="ignore")
        if _is_sz1_login_html(text_sample, getattr(resp, "url", "") or "", sessions.config.sz1_base):
            raise InvalidCredentialsError("Portal session expired.")

    return None


# ===========================================================================
# Async Portal Client (httpx.AsyncClient) — immediate non-blocking logins &
# sync with per-student isolated cookie jars and global connection safety cap
# ===========================================================================


@asynccontextmanager
async def _maybe_cap(cap: PortalConnectionCap | None) -> AsyncIterator[None]:
    if cap is None:
        yield
        return
    async with cap.acquire():
        yield


def _new_async_http_client(cfg: PortalConfig) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        headers=dict(DEFAULT_HEADERS),
        verify=build_portal_ssl_context(cfg.verify_tls),
        follow_redirects=True,
        timeout=httpx.Timeout(
            connect=min(10.0, float(cfg.timeout_seconds)),
            read=float(cfg.timeout_seconds),
            write=min(10.0, float(cfg.timeout_seconds)),
            pool=min(10.0, float(cfg.timeout_seconds)),
        ),
        limits=httpx.Limits(max_connections=4, max_keepalive_connections=2),
    )


def _export_httpx_cookies(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    jar = getattr(getattr(client, "cookies", None), "jar", None)
    if jar is None:
        return []
    out: list[dict[str, Any]] = []
    try:
        for cookie in jar:
            if not getattr(cookie, "name", None):
                continue
            is_exp = getattr(cookie, "is_expired", None)
            if callable(is_exp) and is_exp():
                continue
            out.append(
                {
                    "name": str(cookie.name),
                    "value": str(cookie.value or ""),
                    "domain": str(getattr(cookie, "domain", "") or ""),
                    "path": str(getattr(cookie, "path", "/") or "/"),
                    "secure": bool(getattr(cookie, "secure", False)),
                    "expires": getattr(cookie, "expires", None),
                }
            )
    except TypeError:
        return []
    return out


def _restore_httpx_client(
    cookies: list[dict[str, Any]],
    cfg: PortalConfig,
) -> httpx.AsyncClient:
    client = _new_async_http_client(cfg)
    for c in cookies:
        name = c.get("name")
        if not name:
            continue
        domain = c.get("domain") or ""
        path = c.get("path") or "/"
        client.cookies.set(name, str(c.get("value") or ""), domain=domain, path=path)
    return client


@dataclass
class AsyncPortalSessions:
    """Strictly per-student isolated async HTTP sessions for Studzone1 and Studzone2."""

    roll_number: str
    sz1: httpx.AsyncClient
    sz2: httpx.AsyncClient
    sz1_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    sz2_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    delay_seconds: float = 0.25
    timeout_seconds: int = 20
    config: PortalConfig = field(default_factory=PortalConfig)
    connection_cap: PortalConnectionCap | None = None
    sz2_referer: str = ""
    sz2_menu_warmed: bool = False
    _sz1_last_req: float = 0.0
    _sz2_last_req: float = 0.0

    def __post_init__(self) -> None:
        landing = str(getattr(self.sz2, "_sz2_landing_url", "") or "").strip()
        if landing and not self.sz2_referer:
            self.sz2_referer = landing
        if self.sz2_referer and "attwfstudmenu.aspx" in self.sz2_referer.lower():
            self.sz2_menu_warmed = True

    def url(self, key: str) -> str:
        return self.config.urls()[key]

    def export_cookies(self) -> dict[str, list[dict[str, Any]]]:
        return {
            "sz1": _export_httpx_cookies(self.sz1),
            "sz2": _export_httpx_cookies(self.sz2),
        }

    def replace_portal_client(
        self, portal: Literal["sz1", "sz2"], new_client: httpx.AsyncClient
    ) -> httpx.AsyncClient:
        """Replaces only one portal's isolated AsyncClient, keeping the other portal untouched."""
        if portal == "sz1":
            old = self.sz1
            self.sz1 = new_client
            self._sz1_last_req = 0.0
            return old
        old = self.sz2
        self.sz2 = new_client
        self._sz2_last_req = 0.0
        landing = str(getattr(new_client, "_sz2_landing_url", "") or "").strip()
        self.sz2_referer = landing
        self.sz2_menu_warmed = bool(landing and "attwfstudmenu.aspx" in landing.lower())
        return old

    @classmethod
    def from_serialized_cookies(
        cls,
        roll_number: str,
        cookies: dict[str, list[dict[str, Any]]],
        portal_config: PortalConfig | None = None,
        connection_cap: PortalConnectionCap | None = None,
        *,
        sz2_referer: str = "",
    ) -> "AsyncPortalSessions":
        cfg = portal_config or PortalConfig()
        return cls(
            roll_number=roll_number.strip().upper(),
            sz1=_restore_httpx_client(list(cookies.get("sz1") or []), cfg),
            sz2=_restore_httpx_client(list(cookies.get("sz2") or []), cfg),
            delay_seconds=cfg.delay_seconds,
            timeout_seconds=cfg.timeout_seconds,
            config=cfg,
            connection_cap=connection_cap,
            sz2_referer=sz2_referer,
        )

    async def aclose(self) -> None:
        for client in (self.sz1, self.sz2):
            close_fn = getattr(client, "aclose", None)
            if callable(close_fn):
                try:
                    await close_fn()
                except Exception:
                    pass

    async def _polite_wait(self, *, is_sz1: bool) -> None:
        last = self._sz1_last_req if is_sz1 else self._sz2_last_req
        elapsed = time.monotonic() - last
        if last > 0 and elapsed < self.delay_seconds:
            await asyncio.sleep(self.delay_seconds - elapsed)

    async def _request_with_readonly_backoff(
        self,
        fn,
        *,
        portal: Literal["sz1", "sz2"] = "sz1",
        target_url: str = "",
        method: str = "GET",
        max_retries: int | None = None,
    ) -> httpx.Response:
        """
        Strictly increasing backoff (up to 3 retries) ONLY for idempotent read-only requests
        on timeouts, connection/network errors, and temporary server errors (500/502/503 without
        Retry-After/504). Never retries 429, 401, 403, 404, or wrong passwords.
        """
        retries_limit = self.config.max_retries if max_retries is None else max(0, int(max_retries))
        base_delay = self.config.retry_base_delay_seconds
        last_exc: Exception | None = None
        for attempt in range(retries_limit + 1):
            t0 = time.monotonic()
            try:
                resp = await fn()
            except PortalConnectionCapError:
                raise
            except _ASYNC_RETRYABLE_EXCEPTIONS as exc:
                _log_portal_exchange(
                    f"studzone{'1' if portal == 'sz1' else '2'}",
                    f"attempt_{attempt}",
                    method=method,
                    target_url=target_url,
                    elapsed_ms=(time.monotonic() - t0) * 1000.0,
                    exc=exc,
                )
                last_exc = exc
                if attempt >= retries_limit:
                    raise
                await asyncio.sleep(_compute_retry_delay(attempt, base_delay))
                continue

            _log_portal_exchange(
                f"studzone{'1' if portal == 'sz1' else '2'}",
                f"attempt_{attempt}",
                method=method,
                target_url=target_url,
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                resp=resp,
            )
            _check_throttle_response(resp, context=f"studzone{'1' if portal == 'sz1' else '2'}")
            status_code = int(getattr(resp, "status_code", 0) or 0)
            if status_code in (401, 403):
                raise PortalSessionExpiredError(
                    f"Studzone{'1' if portal == 'sz1' else '2'} session expired (HTTP {status_code}).",
                    portal=portal,
                )
            if portal == "sz2" and _is_sz2_unauthenticated_ora_error(
                status_code, getattr(resp, "text", "") or ""
            ):
                raise PortalSessionExpiredError("Studzone2 session expired.", portal="sz2")
            if status_code in _RETRYABLE_HTTP_STATUSES and attempt < retries_limit:
                await asyncio.sleep(_compute_retry_delay(attempt, base_delay))
                continue
            return resp
        assert last_exc is not None
        raise last_exc

    async def get_sz1_raw(
        self, url: str, *, headers: dict[str, str] | None = None
    ) -> httpx.Response:
        async with self.sz1_lock:
            await self._polite_wait(is_sz1=True)
            async with _maybe_cap(self.connection_cap):
                resp = await self.sz1.get(url, headers=headers)
            self._sz1_last_req = time.monotonic()
            return resp

    async def get_sz1(
        self, url: str, *, headers: dict[str, str] | None = None
    ) -> httpx.Response:
        resp = await self._request_with_readonly_backoff(
            lambda: self.get_sz1_raw(url, headers=headers),
            portal="sz1",
            target_url=url,
            method="GET",
        )
        resp.raise_for_status()
        return resp

    async def post_sz1_readonly_raw(
        self,
        url: str,
        data: dict[str, str],
        *,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        async with self.sz1_lock:
            await self._polite_wait(is_sz1=True)
            async with _maybe_cap(self.connection_cap):
                resp = await self.sz1.post(url, data=data, headers=headers)
            self._sz1_last_req = time.monotonic()
            return resp

    async def post_sz1_readonly(
        self,
        url: str,
        data: dict[str, str],
        *,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        resp = await self._request_with_readonly_backoff(
            lambda: self.post_sz1_readonly_raw(url, data=data, headers=headers),
            portal="sz1",
            target_url=url,
            method="POST",
        )
        resp.raise_for_status()
        return resp

    async def get_sz2_raw(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        timeout_seconds: float | None = None,
    ) -> httpx.Response:
        async with self.sz2_lock:
            await self._polite_wait(is_sz1=False)
            req_kwargs: dict[str, Any] = {}
            if headers:
                req_kwargs["headers"] = headers
            if timeout_seconds is not None:
                req_kwargs["timeout"] = httpx.Timeout(
                    connect=min(10.0, float(timeout_seconds)),
                    read=float(timeout_seconds),
                    write=min(10.0, float(timeout_seconds)),
                    pool=min(10.0, float(timeout_seconds)),
                )
            async with _maybe_cap(self.connection_cap):
                resp = await self.sz2.get(url, **req_kwargs)
            self._sz2_last_req = time.monotonic()
            return resp

    async def get_sz2(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        timeout_seconds: float | None = None,
        max_retries: int | None = None,
    ) -> httpx.Response:
        resp = await self._request_with_readonly_backoff(
            lambda: self.get_sz2_raw(url, headers=headers, timeout_seconds=timeout_seconds),
            portal="sz2",
            target_url=url,
            method="GET",
            max_retries=max_retries,
        )
        resp.raise_for_status()
        return resp

    async def post_sz2_readonly_raw(
        self,
        url: str,
        data: dict[str, str],
        *,
        headers: dict[str, str] | None = None,
        timeout_seconds: float | None = None,
    ) -> httpx.Response:
        """Strictly read-only ASP.NET WebForms postback (e.g. notice/'Ok' confirmation)."""
        async with self.sz2_lock:
            await self._polite_wait(is_sz1=False)
            req_kwargs: dict[str, Any] = {"data": data}
            if headers:
                req_kwargs["headers"] = headers
            if timeout_seconds is not None:
                req_kwargs["timeout"] = httpx.Timeout(
                    connect=min(10.0, float(timeout_seconds)),
                    read=float(timeout_seconds),
                    write=min(10.0, float(timeout_seconds)),
                    pool=min(10.0, float(timeout_seconds)),
                )
            async with _maybe_cap(self.connection_cap):
                resp = await self.sz2.post(url, **req_kwargs)
            self._sz2_last_req = time.monotonic()
            return resp

    async def post_sz2_readonly(
        self,
        url: str,
        data: dict[str, str],
        *,
        headers: dict[str, str] | None = None,
        timeout_seconds: float | None = None,
        max_retries: int | None = None,
    ) -> httpx.Response:
        resp = await self._request_with_readonly_backoff(
            lambda: self.post_sz2_readonly_raw(
                url, data=data, headers=headers, timeout_seconds=timeout_seconds
            ),
            portal="sz2",
            target_url=url,
            method="POST",
            max_retries=max_retries,
        )
        resp.raise_for_status()
        return resp


async def _async_get_login_page(
    client: httpx.AsyncClient,
    portal_name: str,
    url: str,
    *,
    cfg: PortalConfig,
    connection_cap: PortalConnectionCap | None = None,
) -> httpx.Response:
    """Fetches a login page with no-cache headers and up to 3 transient retries (never retries 429/404)."""
    max_retries = cfg.max_retries
    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        t0 = time.monotonic()
        r1: httpx.Response | None = None
        try:
            async with _maybe_cap(connection_cap):
                r1 = await client.get(
                    url,
                    headers={"Cache-Control": "no-cache", "Pragma": "no-cache"},
                )
            _log_portal_exchange(
                portal_name,
                "login_get",
                method="GET",
                target_url=url,
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                resp=r1,
            )
            _check_throttle_response(r1, context=portal_name)
            if r1.status_code in (404, 410):
                raise PortalChangedError(
                    f"PSG Tech {portal_name.title()}'s login page URL appears to have changed."
                )
            if r1.status_code in _RETRYABLE_HTTP_STATUSES and attempt < max_retries:
                await asyncio.sleep(_compute_retry_delay(attempt, cfg.retry_base_delay_seconds))
                continue
            r1.raise_for_status()
            return r1
        except (PortalThrottledError, PortalConnectionCapError, PortalChangedError):
            raise
        except _ASYNC_RETRYABLE_EXCEPTIONS as exc:
            _log_portal_exchange(
                portal_name,
                "login_get",
                method="GET",
                target_url=url,
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                resp=r1,
                exc=exc,
            )
            last_exc = exc
            if attempt < max_retries:
                await asyncio.sleep(_compute_retry_delay(attempt, cfg.retry_base_delay_seconds))
                continue
            if isinstance(exc, httpx.TimeoutException):
                raise PortalTimeoutError(
                    f"PSG Tech {portal_name.title()} timed out while loading the login page. Please try again in a moment."
                ) from exc
            raise PortalUnavailableError(
                f"PSG Tech {portal_name.title()} appears to be down or unreachable right now. Please try again shortly."
            ) from exc
        except httpx.HTTPError as exc:
            _log_portal_exchange(
                portal_name,
                "login_get",
                method="GET",
                target_url=url,
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                resp=r1,
                exc=exc,
            )
            raise PortalUnavailableError(
                f"PSG Tech {portal_name.title()} appears to be down or unreachable right now. Please try again shortly.",
                error_type="server_error" if r1 is not None and r1.status_code >= 500 else "connection_error",
            ) from exc
    assert last_exc is not None
    raise PortalUnavailableError(
        f"PSG Tech {portal_name.title()} appears to be down or unreachable right now. Please try again shortly."
    ) from last_exc


async def async_login_studzone1(
    roll_number: str,
    password: str,
    *,
    portal_config: PortalConfig | None = None,
    connection_cap: PortalConnectionCap | None = None,
) -> httpx.AsyncClient:
    """Async login to studzone1 with its own isolated client. NEVER retries wrong passwords, CAPTCHAs, or 429s."""
    cfg = portal_config or PortalConfig()
    urls = cfg.urls()
    client = _new_async_http_client(cfg)
    try:
        stale_retried = False
        max_transient_retries = cfg.max_retries
        for attempt in range(max_transient_retries + 1):
            r1 = await _async_get_login_page(
                client,
                "studzone1",
                urls["sz1_login"],
                cfg=cfg,
                connection_cap=connection_cap,
            )

            if detect_active_captcha(r1.text):
                raise CaptchaRequiredError(
                    "A CAPTCHA challenge appeared on studzone. Automatic login cannot proceed."
                )

            soup = BeautifulSoup(r1.text, "lxml")
            form = soup.find("form")
            roll_el = soup.find("input", {"name": "rollno"})
            pwd_el = soup.find("input", {"name": "password"})
            if not (form and roll_el and pwd_el):
                missing = [
                    name
                    for name, el in (("form", form), ("rollno", roll_el), ("password", pwd_el))
                    if el is None
                ]
                portal_logger.warning(
                    "portal_form_changed portal=studzone1 url=%s missing_fields=%s",
                    sanitize_portal_url_for_log(r1.url),
                    missing,
                )
                raise PortalChangedError(
                    "PSG Tech Studzone's login page fields appear to have changed, so CampusOS could not sign in automatically."
                )

            payload = _extract_form_hidden_inputs(form, soup)
            token_el = soup.find("input", {"name": "__RequestVerificationToken"})
            if token_el is not None:
                payload.setdefault("__RequestVerificationToken", token_el.get("value", "") or "")
            else:
                payload.setdefault("__RequestVerificationToken", "")
            payload.update(
                {
                    "rollno": roll_number.strip().upper(),
                    "password": password,
                    "chkterms": "on",
                }
            )
            r1_url = str(r1.url)
            action = urljoin(r1_url, form.get("action") or "")

            if cfg.delay_seconds > 0:
                await asyncio.sleep(cfg.delay_seconds)

            t1 = time.monotonic()
            r2: httpx.Response | None = None
            try:
                async with _maybe_cap(connection_cap):
                    r2 = await client.post(action, data=payload)
                _log_portal_exchange(
                    "studzone1",
                    "login_post",
                    method="POST",
                    target_url=action,
                    elapsed_ms=(time.monotonic() - t1) * 1000.0,
                    resp=r2,
                )
                _check_throttle_response(r2, context="studzone1 login")
                if r2.status_code in (404, 410):
                    raise PortalChangedError(
                        "PSG Tech Studzone's login submission endpoint appears to have changed."
                    )
                if detect_stale_aspnet_error(r2.text):
                    if not stale_retried:
                        stale_retried = True
                        continue
                    raise StaleAspNetFieldsError(
                        "PSG Tech Studzone rejected the login form token. Please try signing in again."
                    )
                if r2.status_code in _RETRYABLE_HTTP_STATUSES:
                    if attempt < max_transient_retries:
                        await asyncio.sleep(_compute_retry_delay(attempt, cfg.retry_base_delay_seconds))
                        continue
                    raise PortalUnavailableError(
                        "PSG Tech Studzone is unavailable right now during sign-in. Please try again shortly.",
                        error_type="server_error",
                    )
                r2.raise_for_status()
            except (
                PortalThrottledError,
                PortalConnectionCapError,
                PortalChangedError,
                StaleAspNetFieldsError,
                PortalUnavailableError,
            ):
                raise
            except _ASYNC_RETRYABLE_EXCEPTIONS as exc:
                _log_portal_exchange(
                    "studzone1",
                    "login_post",
                    method="POST",
                    target_url=action,
                    elapsed_ms=(time.monotonic() - t1) * 1000.0,
                    resp=r2,
                    exc=exc,
                )
                if attempt < max_transient_retries:
                    await asyncio.sleep(_compute_retry_delay(attempt, cfg.retry_base_delay_seconds))
                    continue
                if isinstance(exc, httpx.TimeoutException):
                    raise PortalTimeoutError(
                        "PSG Tech Studzone timed out while verifying your sign-in. Please try again in a moment."
                    ) from exc
                raise PortalUnavailableError(
                    "PSG Tech Studzone is unavailable right now during sign-in. Please try again shortly."
                ) from exc
            except httpx.HTTPError as exc:
                _log_portal_exchange(
                    "studzone1",
                    "login_post",
                    method="POST",
                    target_url=action,
                    elapsed_ms=(time.monotonic() - t1) * 1000.0,
                    resp=r2,
                    exc=exc,
                )
                raise PortalUnavailableError(
                    "PSG Tech Studzone is unavailable right now during sign-in. Please try again shortly."
                ) from exc

            if detect_active_captcha(r2.text):
                raise CaptchaRequiredError("A CAPTCHA challenge appeared after submitting studzone login.")

            soup2 = BeautifulSoup(r2.text, "lxml")
            still_on_login = bool(
                soup2.find("input", {"name": "password"}) and soup2.find("input", {"name": "rollno"})
            )
            if still_on_login:
                err_msg = "Incorrect roll number or password."
                m = re.search(r'"message"\s*:\s*"([^"]{1,160})"', r2.text)
                if m:
                    err_msg = m.group(1)
                if _THROTTLE_TEXT_RE.search(err_msg) or _THROTTLE_TEXT_RE.search(r2.text[:4096]):
                    raise PortalThrottledError(
                        "The college portal temporarily restricted login for this account. Please wait before trying again.",
                        retry_after=300,
                        scope="student",
                    )
                # NEVER retry wrong passwords!
                raise InvalidCredentialsError(err_msg)

            return client

        raise PortalUnavailableError(
            "PSG Tech Studzone is unavailable right now during sign-in. Please try again shortly."
        )
    except Exception:
        await client.aclose()
        raise


async def async_login_studzone2(
    roll_number: str,
    password: str,
    *,
    portal_config: PortalConfig | None = None,
    connection_cap: PortalConnectionCap | None = None,
) -> httpx.AsyncClient:
    """Async login to studzone2 with its own isolated client. NEVER retries wrong passwords, CAPTCHAs, or 429s."""
    cfg = portal_config or PortalConfig()
    urls = cfg.urls()
    client = _new_async_http_client(cfg)
    try:
        stale_retried = False
        max_transient_retries = cfg.max_retries
        for attempt in range(max_transient_retries + 1):
            r1 = await _async_get_login_page(
                client,
                "studzone2",
                urls["sz2_login"],
                cfg=cfg,
                connection_cap=connection_cap,
            )

            if detect_active_captcha(r1.text):
                raise CaptchaRequiredError(
                    "A CAPTCHA challenge appeared on studzone2. Automatic login cannot proceed."
                )

            soup = BeautifulSoup(r1.text, "lxml")
            form = soup.find("form")
            user_el = soup.find("input", {"name": "txtusercheck"})
            pwd_el = soup.find("input", {"name": "txtpwdcheck"})
            if not (form and user_el and pwd_el):
                missing = [
                    name
                    for name, el in (("form", form), ("txtusercheck", user_el), ("txtpwdcheck", pwd_el))
                    if el is None
                ]
                portal_logger.warning(
                    "portal_form_changed portal=studzone2 url=%s missing_fields=%s",
                    sanitize_portal_url_for_log(r1.url),
                    missing,
                )
                raise PortalChangedError(
                    "PSG Tech Studzone2's login page fields appear to have changed, so CampusOS could not sign in automatically."
                )

            payload = _extract_form_hidden_inputs(form, soup)
            payload.update(
                {
                    "rdolst": "S",
                    "txtusercheck": roll_number.strip().upper(),
                    "txtpwdcheck": password,
                    "abcd3": "Login",
                }
            )

            r1_url = str(r1.url)
            action = urljoin(r1_url, form.get("action") or "")
            post_headers: dict[str, str] = {"Referer": r1_url}
            origin = _origin_from_url(r1_url)
            if origin:
                post_headers["Origin"] = origin

            if cfg.delay_seconds > 0:
                await asyncio.sleep(cfg.delay_seconds)

            t1 = time.monotonic()
            r2: httpx.Response | None = None
            try:
                async with _maybe_cap(connection_cap):
                    r2 = await client.post(action, data=payload, headers=post_headers)
                _log_portal_exchange(
                    "studzone2",
                    "login_post",
                    method="POST",
                    target_url=action,
                    elapsed_ms=(time.monotonic() - t1) * 1000.0,
                    resp=r2,
                )
                _check_throttle_response(r2, context="studzone2 login")
                if r2.status_code in (404, 410):
                    raise PortalChangedError(
                        "PSG Tech Studzone2's login submission endpoint appears to have changed."
                    )
                if detect_stale_aspnet_error(r2.text):
                    if not stale_retried:
                        stale_retried = True
                        continue
                    raise StaleAspNetFieldsError(
                        "PSG Tech Studzone2 rejected stale ASP.NET ViewState fields. Please try signing in again."
                    )
                if r2.status_code in _RETRYABLE_HTTP_STATUSES:
                    if attempt < max_transient_retries:
                        await asyncio.sleep(_compute_retry_delay(attempt, cfg.retry_base_delay_seconds))
                        continue
                    raise PortalUnavailableError(
                        "PSG Tech Studzone2 is unavailable right now during sign-in. Please try again shortly.",
                        error_type="server_error",
                    )
                r2.raise_for_status()
            except (
                PortalThrottledError,
                PortalConnectionCapError,
                PortalChangedError,
                StaleAspNetFieldsError,
                PortalUnavailableError,
            ):
                raise
            except _ASYNC_RETRYABLE_EXCEPTIONS as exc:
                _log_portal_exchange(
                    "studzone2",
                    "login_post",
                    method="POST",
                    target_url=action,
                    elapsed_ms=(time.monotonic() - t1) * 1000.0,
                    resp=r2,
                    exc=exc,
                )
                if attempt < max_transient_retries:
                    await asyncio.sleep(_compute_retry_delay(attempt, cfg.retry_base_delay_seconds))
                    continue
                if isinstance(exc, httpx.TimeoutException):
                    raise PortalTimeoutError(
                        "PSG Tech Studzone2 timed out during sign-in. Please try again in a moment."
                    ) from exc
                raise PortalUnavailableError(
                    "PSG Tech Studzone2 is unavailable right now during sign-in. Please try again shortly."
                ) from exc
            except httpx.HTTPError as exc:
                _log_portal_exchange(
                    "studzone2",
                    "login_post",
                    method="POST",
                    target_url=action,
                    elapsed_ms=(time.monotonic() - t1) * 1000.0,
                    resp=r2,
                    exc=exc,
                )
                raise PortalUnavailableError(
                    "PSG Tech Studzone2 is unavailable right now during sign-in. Please try again shortly."
                ) from exc

            if detect_active_captcha(r2.text):
                raise CaptchaRequiredError("A CAPTCHA challenge appeared on studzone2.")

            soup2 = BeautifulSoup(r2.text, "lxml")
            if soup2.find("input", {"name": "txtpwdcheck"}):
                if _THROTTLE_TEXT_RE.search(r2.text[:4096]):
                    raise PortalThrottledError(
                        "The college portal temporarily restricted login on studzone2. Please wait before trying again.",
                        retry_after=300,
                        scope="student",
                    )
                # NEVER retry wrong passwords!
                raise InvalidCredentialsError("Incorrect roll number or password on studzone2.")

            broken2 = detect_broken_html(r2.text)
            if broken2 is not None:
                raise PortalUnavailableError(
                    "PSG Tech Studzone2 returned an error page during sign-in. Please try again shortly.",
                    error_type=broken2[0],
                )

            r2_check_url = str(getattr(r2, "url", "") or "") if getattr(r2, "history", None) else ""
            if _is_sz2_login_html(r2.text, r2_check_url, cfg.sz2_base):
                raise PortalUnavailableError(
                    "PSG Tech Studzone2 did not establish a valid session during sign-in. Please try again shortly.",
                    error_type="session_expired",
                )

            landing_url = str(getattr(r2, "url", "") or "").strip()
            if landing_url and not _is_sz2_login_html("", landing_url, cfg.sz2_base):
                setattr(client, "_sz2_landing_url", landing_url.split("?", 1)[0])

            return client

        raise PortalUnavailableError(
            "PSG Tech Studzone2 is unavailable right now during sign-in. Please try again shortly."
        )
    except Exception:
        await client.aclose()
        raise


async def async_authenticate_portals(
    roll_number: str,
    password: str,
    *,
    portal_config: PortalConfig | None = None,
    connection_cap: PortalConnectionCap | None = None,
) -> AsyncPortalSessions:
    """
    Authenticates studzone1 first (single attempt), then studzone2 (single attempt),
    creating completely isolated httpx.AsyncClient sessions for this student.
    """
    cfg = portal_config or PortalConfig()
    norm_roll = roll_number.strip().upper()
    s1 = await async_login_studzone1(
        norm_roll,
        password,
        portal_config=cfg,
        connection_cap=connection_cap,
    )
    try:
        s2 = await async_login_studzone2(
            norm_roll,
            password,
            portal_config=cfg,
            connection_cap=connection_cap,
        )
    except Exception:
        await s1.aclose()
        raise

    return AsyncPortalSessions(
        roll_number=norm_roll,
        sz1=s1,
        sz2=s2,
        delay_seconds=cfg.delay_seconds,
        timeout_seconds=cfg.timeout_seconds,
        config=cfg,
        connection_cap=connection_cap,
    )


async def _async_fetch_photo_candidate(
    sessions: AsyncPortalSessions,
    raw_src: str,
    *,
    page_url: str,
    portal_root: str,
    preferred_portal: str,
) -> tuple[bytes, str] | None:
    src = (raw_src or "").strip()
    if not src or is_placeholder_photo_url(src):
        return None

    if src.lower().startswith("data:"):
        decoded = decode_inline_photo(src)
        pattern = sanitize_photo_url_pattern(src)
        if decoded:
            photo_logger.info(
                "photo_fetch status=200 content_type=%s size=%d url_pattern=%s",
                decoded[1],
                len(decoded[0]),
                pattern,
            )
            return decoded
        return None

    resolved_url = resolve_portal_image_url(
        src,
        page_url,
        portal_root,
        allowed_host=sessions.config.allowed_host(),
        force_scheme=sessions.config.allowed_scheme(),
    )
    if not resolved_url:
        return None

    url_pattern = sanitize_photo_url_pattern(resolved_url)
    path_low = urlsplit(resolved_url).path.lower()
    # Strictly isolate cookies per portal — never send sz1 cookies to /studzone2/ or vice versa.
    if path_low.startswith("/studzone2/"):
        attempts = [sessions.get_sz2_raw]
    elif path_low.startswith("/studzone/"):
        attempts = [sessions.get_sz1_raw]
    elif preferred_portal == "sz1":
        attempts = [sessions.get_sz1_raw]
    else:
        attempts = [sessions.get_sz2_raw]

    req_headers = {"Referer": page_url, "Accept": IMAGE_ACCEPT_HEADER}

    for idx, getter in enumerate(attempts):
        pr = None
        for retry_idx in range(min(2, sessions.config.max_retries) + 1):
            try:
                pr = await getter(resolved_url, headers=req_headers)
            except _ASYNC_RETRYABLE_EXCEPTIONS as exc:
                if retry_idx < min(2, sessions.config.max_retries):
                    await asyncio.sleep(_compute_retry_delay(retry_idx, sessions.config.retry_base_delay_seconds))
                    continue
                photo_logger.warning(
                    "photo_fetch status=0 content_type=network_error size=0 url_pattern=%s",
                    url_pattern,
                )
                raise PortalUnavailableError("Photo fetch network error") from exc
            except Exception as exc:
                photo_logger.warning(
                    "photo_fetch status=0 content_type=network_error size=0 url_pattern=%s",
                    url_pattern,
                )
                raise PortalUnavailableError("Photo fetch error") from exc

            st = int(getattr(pr, "status_code", 0) or 0)
            if st in _RETRYABLE_HTTP_STATUSES and retry_idx < min(2, sessions.config.max_retries):
                await asyncio.sleep(_compute_retry_delay(retry_idx, sessions.config.retry_base_delay_seconds))
                continue
            break

        assert pr is not None
        raw_bytes = pr.content or b""
        status_code = int(getattr(pr, "status_code", 0) or 0)
        if status_code >= 500 or status_code == 0:
            raise PortalUnavailableError(f"Photo server error (HTTP {status_code})")
        if status_code == 200:
            validated = detect_image_content_type_and_bytes(raw_bytes)
            if validated is not None:
                photo_logger.info(
                    "photo_fetch status=%d content_type=%s size=%d url_pattern=%s",
                    status_code,
                    validated[1],
                    len(validated[0]),
                    url_pattern,
                )
                return validated
            text_sample = raw_bytes[:4096].decode("utf-8", errors="ignore")
            final_url = str(getattr(pr, "url", "") or "")
            if idx == 0 and (
                _is_sz1_login_html(text_sample, final_url, sessions.config.sz1_base)
                or _is_sz2_login_html(text_sample)
            ):
                continue
            return None
        if idx == 0 and status_code in (401, 403):
            continue
        return None
    return None


async def async_fetch_profile_and_photo(
    sessions: AsyncPortalSessions,
) -> tuple[dict[str, Any], tuple[bytes, str] | None]:
    sz1_data: dict[str, Any] | None = None
    sz2_data: dict[str, Any] | None = None
    photo: tuple[bytes, str] | None = None
    sz1_page_url = sessions.url("sz1_profile")
    sz2_page_url = sessions.url("sz2_profile")
    last_err_type: str | None = None
    last_http_status = 0
    photo_fetch_failed = False

    try:
        r1 = await sessions.get_sz1(sessions.url("sz1_profile"))
        last_http_status = int(getattr(r1, "status_code", 200) or 200)
        sz1_page_url = str(getattr(r1, "url", "") or sessions.url("sz1_profile"))
        if _is_sz1_login_html(r1.text, sz1_page_url, sessions.config.sz1_base):
            raise PortalSessionExpiredError("Studzone1 session expired.", portal="sz1")
        broken1 = detect_broken_html(r1.text)
        if broken1 is not None:
            last_err_type = broken1[0]
            sz1_data = None
        else:
            parsed1, photo = parse_studzone_profile(r1.text)
            if parsed1:
                parsed_roll1 = (parsed1.get("fields") or {}).get("Roll No")
                _assert_roll_matches(parsed_roll1, sessions.roll_number, page=sz1_page_url)
                sz1_data = parsed1
            elif _looks_like_changed_portal_html(
                r1.text, portal="sz1", expected_markers=("profile-card", "profile-info")
            ):
                last_err_type = "changed_html"
    except (PortalThrottledError, PortalSessionExpiredError, PortalIdentityMismatchError):
        raise
    except Exception as exc:
        last_err_type, st = _classify_fetch_exc(exc)
        if st:
            last_http_status = st
        sz1_data = None

    try:
        r2 = await sessions.get_sz2(sessions.url("sz2_profile"), headers=_sz2_nav_headers(sessions))
        if not last_http_status:
            last_http_status = int(getattr(r2, "status_code", 200) or 200)
        sz2_page_url = str(getattr(r2, "url", "") or sessions.url("sz2_profile"))
        if _is_sz2_login_html(r2.text, sz2_page_url, sessions.config.sz2_base):
            raise PortalSessionExpiredError("Studzone2 session expired.", portal="sz2")
        _record_sz2_referer(sessions, sz2_page_url, sz2_base=sessions.config.sz2_base)
        broken2 = detect_broken_html(r2.text)
        if broken2 is not None:
            if not last_err_type:
                last_err_type = broken2[0]
            sz2_data = None
        else:
            parsed2 = parse_studzone2_profile(r2.text)
            parsed_roll2 = (parsed2.get("academic") or {}).get("Rollno")
            _assert_roll_matches(parsed_roll2, sessions.roll_number, page=sz2_page_url)
            if (
                parsed2.get("academic")
                or parsed2.get("guardianName")
                or parsed2.get("contact")
                or parsed2.get("photoCandidates")
            ):
                sz2_data = parsed2
            elif _looks_like_changed_portal_html(
                r2.text, portal="sz2", expected_markers=("itstud", "dlsacad", "imgstud")
            ):
                if not last_err_type:
                    last_err_type = "changed_html"
    except (PortalThrottledError, PortalSessionExpiredError, PortalIdentityMismatchError):
        raise
    except Exception as exc:
        err2, st2 = _classify_fetch_exc(exc)
        if not last_err_type:
            last_err_type = err2
        if st2 and not last_http_status:
            last_http_status = st2
        sz2_data = None

    if photo is None and sz1_data:
        sz1_candidates = list(sz1_data.get("photoCandidates") or [])
        if not sz1_candidates and sz1_data.get("photoSrc"):
            sz1_candidates = [sz1_data["photoSrc"]]
        for cand in sz1_candidates:
            try:
                photo = await _async_fetch_photo_candidate(
                    sessions,
                    cand,
                    page_url=sz1_page_url,
                    portal_root=sessions.config.sz1_base.rstrip("/") + "/",
                    preferred_portal="sz1",
                )
            except Exception:
                photo_fetch_failed = True
            if photo is not None:
                break

    if photo is None and sz2_data:
        sz2_candidates = list(sz2_data.get("photoCandidates") or [])
        if not sz2_candidates and sz2_data.get("photoSrc"):
            sz2_candidates = [sz2_data["photoSrc"]]
        for cand in sz2_candidates:
            try:
                photo = await _async_fetch_photo_candidate(
                    sessions,
                    cand,
                    page_url=sz2_page_url,
                    portal_root=sessions.config.sz2_base.rstrip("/") + "/",
                    preferred_portal="sz2",
                )
            except Exception:
                photo_fetch_failed = True
            if photo is not None:
                break

    if sz1_data is None and sz2_data is None:
        return (
            make_result(
                "error",
                None,
                "Unable to fetch profile from either portal.",
                error_type=last_err_type or "unknown",
                http_status=last_http_status,
            ),
            None,
        )

    merged = merge_profiles(sessions.roll_number, sz1_data, sz2_data, has_photo=photo is not None)
    if photo_fetch_failed and isinstance(merged.get("data"), dict):
        merged["data"]["photoFetchFailed"] = True
    merged["httpStatus"] = last_http_status or 200
    return merged, photo


async def async_fetch_attendance(
    sessions: AsyncPortalSessions,
    course_name_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    try:
        r1 = await sessions.get_sz1(sessions.url("sz1_attendance"))
        http_status = int(getattr(r1, "status_code", 200) or 200)
        page_url = str(getattr(r1, "url", "") or sessions.url("sz1_attendance"))
        if _is_sz1_login_html(r1.text, page_url, sessions.config.sz1_base):
            raise PortalSessionExpiredError("Studzone1 session expired.", portal="sz1")
        broken = detect_broken_html(r1.text)
        if broken is not None:
            return make_result("error", None, broken[1], error_type=broken[0], http_status=http_status)

        ajax_cfg = extract_attendance_ajax_config(r1.text)
        if ajax_cfg:
            ajax_url = _resolve_same_host_portal_url(
                ajax_cfg["url"], page_url, sessions.config.allowed_host()
            )
            if not ajax_url:
                return make_result(
                    "error",
                    None,
                    "Attendance AJAX endpoint pointed outside the trusted portal host.",
                    error_type="changed_html",
                    http_status=http_status,
                )
            page_size = 1000
            anti_tok = _extract_page_antiforgery_token(r1.text)
            ajax_headers = {
                "Referer": page_url,
                "X-Requested-With": "XMLHttpRequest",
                "Accept": "application/json, text/javascript, */*; q=0.01",
            }
            for _attempt in range(2):
                params = {"draw": "1", "start": "0", "length": str(page_size)}
                if anti_tok and ajax_cfg.get("method") == "POST":
                    params["__RequestVerificationToken"] = anti_tok
                if ajax_cfg.get("method") == "POST":
                    r_ajax = await sessions.post_sz1_readonly(
                        ajax_url, data=params, headers=ajax_headers
                    )
                else:
                    r_ajax = await sessions.get_sz1(
                        _append_query_params(ajax_url, params), headers=ajax_headers
                    )
                if _is_sz1_login_html(
                    r_ajax.text, str(getattr(r_ajax, "url", "") or ""), sessions.config.sz1_base
                ):
                    raise PortalSessionExpiredError("Studzone1 session expired.", portal="sz1")
                ajax_json = r_ajax.json()
                total_records = _extract_ajax_records_total(ajax_json)
                if total_records is not None and total_records > page_size:
                    page_size = total_records
                    continue
                result = parse_attendance_ajax_payload(
                    ajax_json,
                    page_html=r1.text,
                    course_name_map=course_name_map,
                    fallback_roll=sessions.roll_number,
                )
                break
        else:
            result = parse_attendance_percentage(
                r1.text, course_name_map=course_name_map, fallback_roll=sessions.roll_number
            )

        if isinstance(result.get("data"), dict):
            _assert_roll_matches(
                result["data"].get("rollNumber"),
                sessions.roll_number,
                page=page_url,
            )

        if result["status"] == "not_published":
            if _looks_like_changed_portal_html(
                r1.text, portal="sz1", expected_markers=("id=\"example\"", "course code", "student percentage")
            ):
                return make_result(
                    "error",
                    None,
                    "Attendance page format appears to have changed.",
                    error_type="changed_html",
                    http_status=http_status,
                )
            # Optional secondary lookup on Studzone2 to capture informational text
            # like "On Process.....". Studzone1 already returned a valid `not_published`
            # page, so a Studzone2 session expiry or redirect here must NEVER turn
            # unpublished attendance into a sync error.
            try:
                r2 = await sessions.get_sz2(sessions.url("sz2_attendance"))
                if not _is_sz2_login_html(
                    r2.text, str(getattr(r2, "url", "") or ""), sessions.config.sz2_base
                ):
                    sz2_msg = parse_studzone2_attendance_status(r2.text)
                    if sz2_msg:
                        result["message"] = f"Portal status: {sz2_msg} Attendance is not yet published."
            except PortalThrottledError:
                raise
            except Exception:
                pass

        if result.get("status") == "error" and not result.get("errorType"):
            result["errorType"] = "partial_html"
        result["httpStatus"] = http_status
        return result
    except (PortalThrottledError, PortalSessionExpiredError, PortalIdentityMismatchError):
        raise
    except Exception as exc:
        err_type, st = _classify_fetch_exc(exc)
        return make_result(
            "error",
            None,
            f"Failed to fetch attendance: {type(exc).__name__}",
            error_type=err_type,
            http_status=st,
        )


async def async_verify_course_plan_pdf(
    sessions: AsyncPortalSessions,
    course_code: str,
    *,
    action_url: str | None = None,
    form_data: dict[str, str] | None = None,
) -> str:
    clean_code = course_code.strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{4,12}", clean_code):
        return "missing"

    target_url = action_url or sessions.url("sz1_courseplan_report")
    payload = dict(form_data) if form_data else {"coursecode": clean_code}
    payload.setdefault("coursecode", clean_code)

    try:
        resp = await sessions.post_sz1_readonly_raw(
            target_url,
            data=payload,
            headers={"Referer": sessions.url("sz1_courseplan")},
        )
        status_code = int(getattr(resp, "status_code", 0) or 0)
        if status_code in (401, 403, 429) or status_code >= 500 or status_code == 0:
            return "check_failed"
        sample = (resp.content or b"")[:65536]
        if is_valid_pdf_response(status_code, resp.headers.get("Content-Type"), sample):
            return "available"
        if status_code in (404, 204):
            return "missing"
        final_url = str(getattr(resp, "url", "") or "")
        if _is_sz1_login_html(sample.decode("utf-8", errors="ignore"), final_url, sessions.config.sz1_base):
            return "check_failed"
        return "missing"
    except Exception:
        return "check_failed"


async def async_fetch_courses(
    sessions: AsyncPortalSessions,
    course_selection_html: str | None = None,
    *,
    cached_pdf_statuses: dict[str, str] | None = None,
) -> dict[str, Any]:
    sz2_current = None
    sz1_cp = None
    courseplan_check_error = False
    last_err_type: str | None = None
    last_http_status = 0

    try:
        html2 = course_selection_html
        sz2_url = sessions.url("sz2_grades")
        if html2 is None:
            r2 = await sessions.get_sz2(sessions.url("sz2_grades"))
            last_http_status = int(getattr(r2, "status_code", 200) or 200)
            sz2_url = str(getattr(r2, "url", "") or sz2_url)
            html2 = r2.text
        if _is_sz2_login_html(html2, sz2_url, sessions.config.sz2_base):
            raise PortalSessionExpiredError("Studzone2 session expired.", portal="sz2")
        broken2 = detect_broken_html(html2)
        if broken2 is not None:
            last_err_type = broken2[0]
            sz2_current = None
        else:
            parsed2 = parse_course_selection_current(html2)
            if parsed2.get("courses") or not _looks_like_changed_portal_html(
                html2, portal="sz2", expected_markers=("prettydatagrid3", "pdgcourse", "course")
            ):
                sz2_current = parsed2
            else:
                last_err_type = "changed_html"
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception as exc:
        last_err_type, st = _classify_fetch_exc(exc)
        if st:
            last_http_status = st
        sz2_current = None

    try:
        r1 = await sessions.get_sz1(sessions.url("sz1_courseplan"))
        if not last_http_status:
            last_http_status = int(getattr(r1, "status_code", 200) or 200)
        sz1_url = str(getattr(r1, "url", "") or sessions.url("sz1_courseplan"))
        if _is_sz1_login_html(r1.text, sz1_url, sessions.config.sz1_base):
            raise PortalSessionExpiredError("Studzone1 session expired.", portal="sz1")
        broken1 = detect_broken_html(r1.text)
        if broken1 is not None:
            if not last_err_type:
                last_err_type = broken1[0]
            sz1_cp = None
            courseplan_check_error = True
        else:
            parsed1 = parse_courseplan_courses(r1.text)
            if parsed1 or not _looks_like_changed_portal_html(
                r1.text, portal="sz1", expected_markers=("courseplan", "coursecode")
            ):
                sz1_cp = parsed1
            else:
                if not last_err_type:
                    last_err_type = "changed_html"
                sz1_cp = None
                courseplan_check_error = True
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception as exc:
        err1, st1 = _classify_fetch_exc(exc)
        if not last_err_type:
            last_err_type = err1
        if st1 and not last_http_status:
            last_http_status = st1
        sz1_cp = None
        courseplan_check_error = True

    if sz2_current is None and sz1_cp is None:
        return make_result(
            "error",
            None,
            "Failed to fetch enrolled courses.",
            error_type=last_err_type or "unknown",
            http_status=last_http_status,
        )

    pdf_statuses: dict[str, str] = {}
    if sz1_cp is not None:
        for cp in sz1_cp:
            code = cp["code"]
            if cached_pdf_statuses and cached_pdf_statuses.get(code) == "available":
                pdf_statuses[code] = "available"
                continue
            if not cp.get("hasCoursePlanForm"):
                pdf_statuses[code] = "missing"
                continue
            action_url = (
                urljoin(sessions.url("sz1_courseplan"), cp["coursePlanFormAction"])
                if cp.get("coursePlanFormAction")
                else sessions.url("sz1_courseplan_report")
            )
            form_data = cp.get("coursePlanFormData") or {"coursecode": code}
            pdf_statuses[code] = await async_verify_course_plan_pdf(
                sessions,
                code,
                action_url=action_url,
                form_data=form_data,
            )

    merged = merge_courses(
        sz2_current,
        sz1_cp,
        pdf_statuses=pdf_statuses,
        courseplan_check_error=courseplan_check_error,
    )
    merged["httpStatus"] = last_http_status or 200
    return merged


async def async_fetch_timetable(
    sessions: AsyncPortalSessions,
    credits_by_code: dict[str, int] | None = None,
) -> dict[str, Any]:
    try:
        resp = await sessions.get_sz1(sessions.url("sz1_timetable"))
        http_status = int(getattr(resp, "status_code", 200) or 200)
        page_url = str(getattr(resp, "url", "") or sessions.url("sz1_timetable"))
        if _is_sz1_login_html(resp.text, page_url, sessions.config.sz1_base):
            raise PortalSessionExpiredError("Studzone1 session expired.", portal="sz1")
        broken = detect_broken_html(resp.text)
        if broken is not None:
            return make_result("error", None, broken[1], error_type=broken[0], http_status=http_status)
        parsed = parse_weekly_timetable(resp.text, credits_by_code=credits_by_code)
        if parsed["status"] == "not_published" and _looks_like_changed_portal_html(
            resp.text, portal="sz1", expected_markers=("timetable-table", "time table")
        ):
            return make_result(
                "error",
                None,
                "Timetable page format appears to have changed.",
                error_type="changed_html",
                http_status=http_status,
            )
        parsed["httpStatus"] = http_status
        return parsed
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception as exc:
        err_type, st = _classify_fetch_exc(exc)
        return make_result(
            "error",
            None,
            f"Failed to fetch timetable: {type(exc).__name__}",
            error_type=err_type,
            http_status=st,
        )


async def async_fetch_internal_marks(
    sessions: AsyncPortalSessions,
    semester_label: str = "Current Semester",
    ca_pattern: str | None = None,
    term_key: str | None = None,
) -> dict[str, Any]:
    try:
        r_reg = await sessions.get_sz1(sessions.url("sz1_ca_marks"))
        http_status = int(getattr(r_reg, "status_code", 200) or 200)
        page_url = str(getattr(r_reg, "url", "") or sessions.url("sz1_ca_marks"))
        if _is_sz1_login_html(r_reg.text, page_url, sessions.config.sz1_base):
            raise PortalSessionExpiredError("Studzone1 session expired.", portal="sz1")
        broken = detect_broken_html(r_reg.text)
        if broken is not None:
            return make_result("error", None, broken[1], error_type=broken[0], http_status=http_status)
        reg = parse_ca_marks(
            r_reg.text,
            semester_label=semester_label,
            ca_pattern=ca_pattern,
            term_key=term_key,
        )
        if reg["status"] == "not_published" and _looks_like_changed_portal_html(
            r_reg.text, portal="sz1", expected_markers=("camarks", "assessment marks", "course code", "no-data-ca")
        ):
            return make_result(
                "error",
                None,
                "Internal marks page format appears to have changed.",
                error_type="changed_html",
                http_status=http_status,
            )
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception as exc:
        err_type, st = _classify_fetch_exc(exc)
        return make_result(
            "error",
            None,
            f"Failed to fetch internal marks: {type(exc).__name__}",
            error_type=err_type,
            http_status=st,
        )

    oe = None
    try:
        r_oe = await sessions.get_sz1(sessions.url("sz1_ca_marks_oe"))
        if _is_sz1_login_html(
            r_oe.text, str(getattr(r_oe, "url", "") or ""), sessions.config.sz1_base
        ):
            raise PortalSessionExpiredError("Studzone1 session expired.", portal="sz1")
        if detect_broken_html(r_oe.text) is None:
            oe = parse_ca_marks(
                r_oe.text,
                semester_label=semester_label,
                ca_pattern=ca_pattern,
                term_key=term_key,
            )
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception:
        oe = None

    merged = merge_ca_marks(reg, oe)
    merged["httpStatus"] = http_status
    return merged


async def async_fetch_ca_timetable(sessions: AsyncPortalSessions) -> dict[str, Any]:
    try:
        resp = await sessions.get_sz1(sessions.url("sz1_ca_timetable"))
        http_status = int(getattr(resp, "status_code", 200) or 200)
        page_url = str(getattr(resp, "url", "") or sessions.url("sz1_ca_timetable"))
        if _is_sz1_login_html(resp.text, page_url, sessions.config.sz1_base):
            raise PortalSessionExpiredError("Studzone1 session expired.", portal="sz1")
        broken = detect_broken_html(resp.text)
        if broken is not None:
            return make_result("error", None, broken[1], error_type=broken[0], http_status=http_status)
        parsed = parse_ca_test_timetable(resp.text)
        if parsed["status"] == "not_published" and _looks_like_changed_portal_html(
            resp.text, portal="sz1", expected_markers=("test-card", "ca test", "timetable", "no-data")
        ):
            return make_result(
                "error",
                None,
                "CA test timetable page format appears to have changed.",
                error_type="changed_html",
                http_status=http_status,
            )
        parsed["httpStatus"] = http_status
        return parsed
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception as exc:
        err_type, st = _classify_fetch_exc(exc)
        return make_result(
            "error",
            None,
            f"Failed to fetch CA timetable: {type(exc).__name__}",
            error_type=err_type,
            http_status=st,
        )


async def _async_ensure_sz2_menu_context(sessions: AsyncPortalSessions) -> None:
    """
    Follows the browser's read-only navigation through Studzone2's authenticated menu page
    (`/studzone2/AttWfStudMenu.aspx`) once per session so subsequent exam pages carry a real
    Studzone2 Referer and session state. Confirms session expiry immediately if the menu
    itself redirects to login.
    """
    if getattr(sessions, "sz2_menu_warmed", False):
        return
    menu_url = sessions.url("sz2_menu")
    ref = getattr(sessions, "sz2_referer", "") or sessions.url("sz2_login")
    try:
        resp = await sessions._request_with_readonly_backoff(
            lambda: sessions.get_sz2_raw(menu_url, headers={"Referer": ref}),
            portal="sz2",
            target_url=menu_url,
            method="GET",
            max_retries=0,
        )
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception:
        return

    status_code = int(getattr(resp, "status_code", 0) or 0)
    final_url = str(getattr(resp, "url", "") or menu_url)
    if status_code == 404:
        sessions.sz2_menu_warmed = True
        return
    if status_code == 200:
        if _is_sz2_login_html(getattr(resp, "text", "") or "", final_url, sessions.config.sz2_base):
            raise PortalSessionExpiredError(
                "Studzone2 session expired.", portal="sz2", confirmed=True
            )
        if detect_broken_html(getattr(resp, "text", "") or "") is None:
            _record_sz2_referer(sessions, final_url, sz2_base=sessions.config.sz2_base)
            sessions.sz2_menu_warmed = True


async def _async_verify_sz2_session_alive(sessions: AsyncPortalSessions) -> bool:
    """
    Confirms whether the Studzone2 portal login itself is still authenticated before
    declaring the whole Studzone2 session expired from a single failing page.
    Returns True if Studzone2 is still authenticated, False if the login is confirmed expired.
    """
    for url_key in ("sz2_menu", "sz2_profile"):
        probe_url = sessions.url(url_key)
        try:
            resp = await sessions._request_with_readonly_backoff(
                lambda u=probe_url: sessions.get_sz2_raw(
                    u, headers={"Referer": sessions.sz2_referer or sessions.url("sz2_login")}
                ),
                portal="sz2",
                target_url=probe_url,
                method="GET",
                max_retries=0,
            )
        except PortalSessionExpiredError:
            return False
        except PortalThrottledError:
            raise
        except Exception:
            # Network/transient issue during probe: do not falsely claim session expired
            return True

        status_code = int(getattr(resp, "status_code", 0) or 0)
        final_url = str(getattr(resp, "url", "") or probe_url)
        if status_code == 404 and url_key == "sz2_menu":
            continue
        if status_code in (401, 403):
            return False
        if status_code == 200:
            body = getattr(resp, "text", "") or ""
            if _is_sz2_login_html(body, final_url, sessions.config.sz2_base):
                return False
            if detect_broken_html(body) is None:
                _record_sz2_referer(sessions, final_url, sz2_base=sessions.config.sz2_base)
                return True
        return False
    return False


async def async_fetch_exam_timetable(sessions: AsyncPortalSessions) -> dict[str, Any]:
    target_url = sessions.url("sz2_exam_timetable")
    tt_timeout = _exam_timetable_timeout(sessions)

    async def _get_once() -> httpx.Response:
        return await sessions.get_sz2(
            target_url,
            headers=_sz2_nav_headers(sessions),
            timeout_seconds=tt_timeout,
        )

    async def _handle_possible_redirect(http_status: int) -> httpx.Response | dict[str, Any]:
        alive = await _async_verify_sz2_session_alive(sessions)
        if not alive:
            raise PortalSessionExpiredError(
                "Studzone2 session expired.", portal="sz2", confirmed=True
            )
        # Studzone2 login itself is still valid — retry once with refreshed menu Referer
        retry_resp = await _get_once()
        retry_status = int(getattr(retry_resp, "status_code", 200) or 200)
        retry_url = str(getattr(retry_resp, "url", "") or target_url)
        if _is_sz2_login_html(retry_resp.text, retry_url, sessions.config.sz2_base):
            return make_result(
                "error",
                None,
                "Semester exam timetable could not be loaded from Studzone2 right now. Click Retry to try again.",
                error_type="page_redirect",
                http_status=retry_status or http_status,
                page="/studzone2/FrmEpsTimetable.aspx",
            )
        return retry_resp

    try:
        await _async_ensure_sz2_menu_context(sessions)
        try:
            resp = await _get_once()
        except PortalSessionExpiredError:
            recovered = await _handle_possible_redirect(401)
            if isinstance(recovered, dict):
                return recovered
            resp = recovered

        http_status = int(getattr(resp, "status_code", 200) or 200)
        page_url = str(getattr(resp, "url", "") or target_url)
        if _is_sz2_login_html(resp.text, page_url, sessions.config.sz2_base):
            recovered = await _handle_possible_redirect(http_status)
            if isinstance(recovered, dict):
                return recovered
            resp = recovered
            http_status = int(getattr(resp, "status_code", 200) or 200)
            page_url = str(getattr(resp, "url", "") or target_url)

        _record_sz2_referer(sessions, page_url, sz2_base=sessions.config.sz2_base)
        broken = detect_broken_html(resp.text)
        if broken is not None:
            return make_result("error", None, broken[1], error_type=broken[0], http_status=http_status)

        parsed = parse_semester_exam_timetable(resp.text)
        if parsed["status"] != "ready":
            notice_post = _extract_sz2_notice_ok_postback(
                resp.text,
                page_url,
                allowed_host=sessions.config.allowed_host(),
                sz2_base=sessions.config.sz2_base,
            )
            if notice_post is not None:
                post_url, post_payload = notice_post
                post_headers = _sz2_nav_headers(
                    sessions, referer_override=page_url, include_origin=True
                )
                try:
                    post_resp = await sessions.post_sz2_readonly(
                        post_url,
                        data=post_payload,
                        headers=post_headers,
                        timeout_seconds=tt_timeout,
                    )
                except PortalSessionExpiredError:
                    if not await _async_verify_sz2_session_alive(sessions):
                        raise PortalSessionExpiredError(
                            "Studzone2 session expired.", portal="sz2", confirmed=True
                        )
                    return make_result(
                        "error",
                        None,
                        "Semester exam timetable could not be loaded after the notice page. Click Retry to try again.",
                        error_type="page_redirect",
                        http_status=401,
                        page="/studzone2/FrmEpsTimetable.aspx",
                    )

                post_status = int(getattr(post_resp, "status_code", 200) or 200)
                post_final_url = str(getattr(post_resp, "url", "") or post_url)
                if _is_sz2_login_html(post_resp.text, post_final_url, sessions.config.sz2_base):
                    if not await _async_verify_sz2_session_alive(sessions):
                        raise PortalSessionExpiredError(
                            "Studzone2 session expired.", portal="sz2", confirmed=True
                        )
                    return make_result(
                        "error",
                        None,
                        "Semester exam timetable could not be loaded after the notice page. Click Retry to try again.",
                        error_type="page_redirect",
                        http_status=post_status,
                        page="/studzone2/FrmEpsTimetable.aspx",
                    )
                if _is_sz2_menu_html(post_resp.text, post_final_url, sessions.config.sz2_base):
                    _record_sz2_referer(sessions, post_final_url, sz2_base=sessions.config.sz2_base)
                    return make_result(
                        "not_published",
                        [],
                        "Yet to be Published",
                        http_status=post_status,
                    )
                broken_post = detect_broken_html(post_resp.text)
                if broken_post is not None:
                    return make_result(
                        "error", None, broken_post[1], error_type=broken_post[0], http_status=post_status
                    )
                _record_sz2_referer(sessions, post_final_url, sz2_base=sessions.config.sz2_base)
                resp = post_resp
                http_status = post_status
                parsed = parse_semester_exam_timetable(post_resp.text)

        if parsed["status"] == "not_published" and _looks_like_changed_portal_html(
            resp.text,
            portal="sz2",
            expected_markers=("dgresult", "lblexamname", "exam", "timetable", "notice", "instructions"),
        ):
            return make_result(
                "error",
                None,
                "Exam timetable page format appears to have changed.",
                error_type="changed_html",
                http_status=http_status,
            )
        parsed["httpStatus"] = http_status
        return parsed
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception as exc:
        err_type, st = _classify_fetch_exc(exc)
        return make_result(
            "error",
            None,
            f"Failed to fetch semester exam timetable: {type(exc).__name__}",
            error_type=err_type,
            http_status=st,
        )


async def async_fetch_seating(sessions: AsyncPortalSessions) -> dict[str, Any]:
    target_url = sessions.url("sz2_seating")

    async def _get_once() -> httpx.Response:
        return await sessions.get_sz2(target_url, headers=_sz2_nav_headers(sessions))

    async def _handle_possible_redirect(http_status: int) -> httpx.Response | dict[str, Any]:
        if not await _async_verify_sz2_session_alive(sessions):
            raise PortalSessionExpiredError(
                "Studzone2 session expired.", portal="sz2", confirmed=True
            )
        retry_resp = await _get_once()
        retry_status = int(getattr(retry_resp, "status_code", 200) or 200)
        retry_url = str(getattr(retry_resp, "url", "") or target_url)
        if _is_sz2_login_html(retry_resp.text, retry_url, sessions.config.sz2_base):
            return make_result(
                "error",
                None,
                "Exam hall seating could not be loaded from Studzone2 right now. Click Retry to try again.",
                error_type="page_redirect",
                http_status=retry_status or http_status,
                page="/studzone2/EpsWfSeating.aspx",
            )
        return retry_resp

    try:
        await _async_ensure_sz2_menu_context(sessions)
        try:
            resp = await _get_once()
        except PortalSessionExpiredError:
            recovered = await _handle_possible_redirect(401)
            if isinstance(recovered, dict):
                return recovered
            resp = recovered

        http_status = int(getattr(resp, "status_code", 200) or 200)
        page_url = str(getattr(resp, "url", "") or target_url)
        if _is_sz2_login_html(resp.text, page_url, sessions.config.sz2_base):
            recovered = await _handle_possible_redirect(http_status)
            if isinstance(recovered, dict):
                return recovered
            resp = recovered
            http_status = int(getattr(resp, "status_code", 200) or 200)
            page_url = str(getattr(resp, "url", "") or target_url)

        _record_sz2_referer(sessions, page_url, sz2_base=sessions.config.sz2_base)
        broken = detect_broken_html(resp.text)
        if broken is not None:
            return make_result("error", None, broken[1], error_type=broken[0], http_status=http_status)
        parsed = parse_exam_seating(resp.text)
        if parsed["status"] == "not_published" and _looks_like_changed_portal_html(
            resp.text, portal="sz2", expected_markers=("seating", "epswfseating", "hall", "instructions")
        ):
            return make_result(
                "error",
                None,
                "Exam seating page format appears to have changed.",
                error_type="changed_html",
                http_status=http_status,
            )
        parsed["httpStatus"] = http_status
        return parsed
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception as exc:
        err_type, st = _classify_fetch_exc(exc)
        return make_result(
            "error",
            None,
            f"Failed to fetch seating: {type(exc).__name__}",
            error_type=err_type,
            http_status=st,
        )


async def async_fetch_grades(
    sessions: AsyncPortalSessions,
    course_selection_html: str | None = None,
) -> tuple[dict[str, Any], str | None]:
    cs_parsed = None
    prov_parsed = None
    raw_cs_html = course_selection_html
    last_err_type: str | None = None
    last_http_status = 0

    try:
        cs_url = sessions.url("sz2_grades")
        if raw_cs_html is None:
            r_cs = await sessions.get_sz2(
                sessions.url("sz2_grades"), headers=_sz2_nav_headers(sessions)
            )
            last_http_status = int(getattr(r_cs, "status_code", 200) or 200)
            cs_url = str(getattr(r_cs, "url", "") or cs_url)
            if _is_sz2_login_html(r_cs.text, cs_url, sessions.config.sz2_base):
                raise PortalSessionExpiredError("Studzone2 session expired.", portal="sz2")
            _record_sz2_referer(sessions, cs_url, sz2_base=sessions.config.sz2_base)
            raw_cs_html = r_cs.text
        broken_cs = detect_broken_html(raw_cs_html)
        if broken_cs is not None:
            last_err_type = broken_cs[0]
            cs_parsed = None
        else:
            parsed_cs = parse_course_selection_grades(raw_cs_html, fallback_roll=sessions.roll_number)
            _assert_roll_matches(parsed_cs.get("rollNumber"), sessions.roll_number, page=cs_url)
            if parsed_cs.get("semesters") or not _looks_like_changed_portal_html(
                raw_cs_html, portal="sz2", expected_markers=("pdgcourse", "prettydatagrid3", "course")
            ):
                cs_parsed = parsed_cs
            else:
                last_err_type = "changed_html"
    except (PortalThrottledError, PortalSessionExpiredError, PortalIdentityMismatchError):
        raise
    except Exception as exc:
        last_err_type, st = _classify_fetch_exc(exc)
        if st:
            last_http_status = st
        cs_parsed = None

    try:
        r_prov = await sessions.get_sz2(
            sessions.url("sz2_exam_result"), headers=_sz2_nav_headers(sessions)
        )
        if not last_http_status:
            last_http_status = int(getattr(r_prov, "status_code", 200) or 200)
        prov_url = str(getattr(r_prov, "url", "") or sessions.url("sz2_exam_result"))
        if _is_sz2_login_html(r_prov.text, prov_url, sessions.config.sz2_base):
            raise PortalSessionExpiredError("Studzone2 session expired.", portal="sz2")
        _record_sz2_referer(sessions, prov_url, sz2_base=sessions.config.sz2_base)
        broken_p = detect_broken_html(r_prov.text)
        if broken_p is not None:
            if not last_err_type:
                last_err_type = broken_p[0]
            prov_parsed = None
        else:
            parsed_p = parse_provisional_exam_result(r_prov.text)
            if parsed_p.get("rollNumber"):
                _assert_roll_matches(parsed_p.get("rollNumber"), sessions.roll_number, page=prov_url)
            if parsed_p.get("semesters") or not _looks_like_changed_portal_html(
                r_prov.text, portal="sz2", expected_markers=("dgresult", "result")
            ):
                prov_parsed = parsed_p
            else:
                if not last_err_type:
                    last_err_type = "changed_html"
    except (PortalThrottledError, PortalSessionExpiredError, PortalIdentityMismatchError):
        raise
    except Exception as exc:
        err_p, st_p = _classify_fetch_exc(exc)
        if not last_err_type:
            last_err_type = err_p
        if st_p and not last_http_status:
            last_http_status = st_p
        prov_parsed = None

    if cs_parsed is None and prov_parsed is None:
        return (
            make_result(
                "error",
                None,
                "Failed to fetch semester grades.",
                error_type=last_err_type or "unknown",
                http_status=last_http_status,
            ),
            raw_cs_html,
        )

    merged = merge_semester_grades(cs_parsed, prov_parsed, fallback_roll=sessions.roll_number)
    merged["httpStatus"] = last_http_status or 200
    return merged, raw_cs_html


async def async_fetch_holidays(
    semester_number: int | None = None,
    programme: str = "",
    configured_last_working_day: str | None = None,
    *,
    portal_config: PortalConfig | None = None,
    connection_cap: PortalConnectionCap | None = None,
) -> dict[str, Any]:
    cfg = portal_config or PortalConfig()
    url = cfg.urls()["academic_schedule"]
    max_retries = cfg.max_retries
    last_err_type = "connection_error"
    last_status = 0
    client = _new_async_http_client(cfg)
    try:
        for attempt in range(max_retries + 1):
            t0 = time.monotonic()
            resp: httpx.Response | None = None
            try:
                async with _maybe_cap(connection_cap):
                    resp = await client.get(url)
                _log_portal_exchange(
                    "academic_schedule",
                    f"attempt_{attempt}",
                    method="GET",
                    target_url=url,
                    elapsed_ms=(time.monotonic() - t0) * 1000.0,
                    resp=resp,
                )
                last_status = int(getattr(resp, "status_code", 0) or 0)
                _check_throttle_response(resp, context="academic schedule")
                if last_status in _RETRYABLE_HTTP_STATUSES and attempt < max_retries:
                    await asyncio.sleep(_compute_retry_delay(attempt, cfg.retry_base_delay_seconds))
                    continue
                resp.raise_for_status()
                calendars = resp.json()
                if not isinstance(calendars, list):
                    return make_result(
                        "error",
                        None,
                        "Academic schedule returned an unexpected response format.",
                        error_type="changed_html",
                        http_status=last_status,
                    )
                parsed = parse_academic_schedule(
                    calendars,
                    semester_number=semester_number,
                    programme=programme,
                    configured_last_working_day=configured_last_working_day,
                )
                parsed["httpStatus"] = last_status or 200
                return parsed
            except (PortalThrottledError, PortalConnectionCapError):
                raise
            except _ASYNC_RETRYABLE_EXCEPTIONS as exc:
                _log_portal_exchange(
                    "academic_schedule",
                    f"attempt_{attempt}",
                    method="GET",
                    target_url=url,
                    elapsed_ms=(time.monotonic() - t0) * 1000.0,
                    resp=resp,
                    exc=exc,
                )
                last_err_type, _ = _classify_fetch_exc(exc)
                if attempt < max_retries:
                    await asyncio.sleep(_compute_retry_delay(attempt, cfg.retry_base_delay_seconds))
                    continue
            except ValueError:
                return make_result(
                    "error",
                    None,
                    "Academic schedule returned malformed JSON.",
                    error_type="partial_html",
                    http_status=last_status,
                )
            except Exception as exc:
                last_err_type, st = _classify_fetch_exc(exc)
                if st:
                    last_status = st
                break
    finally:
        await client.aclose()

    return make_result(
        "error",
        None,
        "Academic schedule could not be loaded from the portal.",
        error_type=last_err_type,
        http_status=last_status,
    )


async def async_fetch_course_plan_pdf(
    sessions: AsyncPortalSessions,
    course_code: str,
) -> tuple[bytes, str] | None:
    clean_code = course_code.strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{4,12}", clean_code):
        return None
    try:
        resp = await sessions.post_sz1_readonly_raw(
            sessions.url("sz1_courseplan_report"),
            data={"coursecode": clean_code},
            headers={"Referer": sessions.url("sz1_courseplan")},
        )
    except PortalConnectionCapError:
        raise
    except httpx.TimeoutException as exc:
        raise PortalTimeoutError(
            "The college portal timed out while fetching the course plan PDF."
        ) from exc
    except httpx.HTTPError as exc:
        raise PortalUnavailableError("Unable to reach studzone course plan endpoint.") from exc

    _check_throttle_response(resp, context="course plan")
    status_code = int(getattr(resp, "status_code", 0) or 0)
    if status_code in (401, 403):
        raise InvalidCredentialsError("Portal session expired.")
    if status_code >= 500 or status_code == 0:
        raise PortalUnavailableError("Portal course plan endpoint is temporarily unavailable.")

    content = resp.content or b""
    if is_valid_pdf_response(status_code, resp.headers.get("Content-Type"), content[:16]):
        return content, "application/pdf"

    if status_code not in (404, 204):
        text_sample = content[:65536].decode("utf-8", errors="ignore")
        if _is_sz1_login_html(text_sample, str(getattr(resp, "url", "") or ""), sessions.config.sz1_base):
            raise InvalidCredentialsError("Portal session expired.")

    return None
