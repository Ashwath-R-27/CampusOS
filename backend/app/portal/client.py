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
from app.parsers.common import detect_active_captcha, make_result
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
    """Logs portal HTTP telemetry (status, redirect chain, timing, exception) with zero PII."""
    safe_target = sanitize_portal_url_for_log(target_url)
    if resp is None and exc is not None:
        resp = getattr(exc, "response", None)
    raw_status = getattr(resp, "status_code", 0) if resp is not None else 0
    status_code = raw_status if isinstance(raw_status, int) else 0
    final_url = (
        sanitize_portal_url_for_log(getattr(resp, "url", ""))
        if resp is not None
        else "<none>"
    )
    redirects = format_redirect_chain(resp) if resp is not None else []
    if exc is not None:
        exc_chain, exc_msg = _describe_exception_chain(exc)
        portal_logger.warning(
            "portal_http_error portal=%s phase=%s method=%s url=%s status=%d final_url=%s redirects=%s elapsed_ms=%.1f exc=%s detail=%s",
            portal,
            phase,
            method,
            safe_target,
            status_code,
            final_url,
            redirects,
            elapsed_ms,
            exc_chain,
            exc_msg,
        )
    else:
        portal_logger.info(
            "portal_http portal=%s phase=%s method=%s url=%s status=%d final_url=%s redirects=%s elapsed_ms=%.1f",
            portal,
            phase,
            method,
            safe_target,
            status_code,
            final_url,
            redirects,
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


class PortalError(Exception):
    """Base error for portal operations."""


class InvalidCredentialsError(PortalError):
    """Raised on rejected roll number / password. Caller must NOT auto-retry."""


class CaptchaRequiredError(PortalError):
    """Raised immediately if an active CAPTCHA appears on either portal."""


class PortalThrottledError(PortalError):
    """Raised when the college portal signals HTTP 429, Retry-After, or lockout/throttling."""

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


class PortalUnavailableError(PortalError):
    """Raised on network / TLS / upstream HTTP outages."""


class PortalTimeoutError(PortalUnavailableError):
    """Raised when the college portal responds too slowly or times out."""


class PortalChangedError(PortalError):
    """Raised when the college portal's login URL or expected page fields have changed."""


def build_portal_config(settings: Any) -> "PortalConfig":
    """Builds a PortalConfig from app Settings."""
    return PortalConfig(
        sz1_base=settings.portal_sz1_base_url,
        sz2_base=settings.portal_sz2_base_url,
        schedule_url=settings.portal_schedule_url,
        verify_tls=bool(settings.portal_verify_tls),
        timeout_seconds=max(3, int(settings.portal_timeout_seconds)),
        delay_seconds=max(0.0, int(settings.portal_request_delay_ms) / 1000.0),
    )


@dataclass(frozen=True)
class PortalConfig:
    sz1_base: str = STUDZONE1_BASE
    sz2_base: str = STUDZONE2_BASE
    schedule_url: str = "https://academicschedule.psgtech.ac.in/api/calendar/"
    verify_tls: bool = True
    timeout_seconds: int = 20
    delay_seconds: float = 0.25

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
    _sz1_last_req: float = 0.0
    _sz2_last_req: float = 0.0

    def url(self, key: str) -> str:
        return self.config.urls()[key]

    def export_cookies(self) -> dict[str, list[dict[str, Any]]]:
        with self.sz1_lock:
            c1 = _export_session_cookies(self.sz1)
        with self.sz2_lock:
            c2 = _export_session_cookies(self.sz2)
        return {"sz1": c1, "sz2": c2}

    @classmethod
    def from_serialized_cookies(
        cls,
        roll_number: str,
        cookies: dict[str, list[dict[str, Any]]],
        portal_config: PortalConfig | None = None,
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
        )

    def _request_with_readonly_backoff(
        self,
        fn,
        *,
        max_retries: int = 2,
    ) -> requests.Response:
        """
        Executes a read-only portal request with bounded jittered exponential backoff
        ONLY on transient network errors or 502/504. Never retries 429, 401, 403, or 404.
        """
        last_exc: Exception | None = None
        for attempt in range(max_retries + 1):
            try:
                resp = fn()
            except (requests.Timeout, requests.ConnectionError) as exc:
                last_exc = exc
                if attempt >= max_retries:
                    raise
                backoff = (0.4 * (2**attempt)) + random.uniform(0.05, 0.25)
                time.sleep(min(backoff, 3.0))
                continue

            _check_throttle_response(resp)
            status_code = int(getattr(resp, "status_code", 0) or 0)
            if status_code in (502, 504) and attempt < max_retries:
                backoff = (0.4 * (2**attempt)) + random.uniform(0.05, 0.25)
                time.sleep(min(backoff, 3.0))
                continue
            return resp
        assert last_exc is not None
        raise last_exc

    def get_sz1(self, url: str, *, headers: dict[str, str] | None = None) -> requests.Response:
        resp = self._request_with_readonly_backoff(lambda: self.get_sz1_raw(url, headers=headers))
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

    def post_sz1_readonly(self, url: str, data: dict[str, str]) -> requests.Response:
        """Used ONLY for read-only courseplan PDF report viewing."""
        resp = self.post_sz1_readonly_raw(url, data=data)
        _check_throttle_response(resp)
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

    def get_sz2(self, url: str, *, headers: dict[str, str] | None = None) -> requests.Response:
        resp = self._request_with_readonly_backoff(lambda: self.get_sz2_raw(url, headers=headers))
        resp.raise_for_status()
        return resp

    def get_sz2_raw(
        self, url: str, *, headers: dict[str, str] | None = None
    ) -> requests.Response:
        with self.sz2_lock:
            self._polite_wait(is_sz1=False)
            kwargs: dict[str, Any] = {
                "verify": self.config.verify_tls,
                "timeout": self.timeout_seconds,
            }
            if headers:
                kwargs["headers"] = headers
            resp = self.sz2.get(url, **kwargs)
            self._sz2_last_req = time.monotonic()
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
    """Detects whether a studzone1 response is a login redirect / expired session / CAPTCHA."""
    base = sz1_base.rstrip("/").lower()
    if final_url:
        norm_url = final_url.split("?", 1)[0].rstrip("/").lower()
        if norm_url in (
            base,
            f"{base}/home/index",
            f"{base}/account/login",
        ) or norm_url.endswith("/login"):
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
    return False


def _is_sz2_login_html(html_text: str) -> bool:
    if not html_text:
        return False
    low = html_text.lower()
    return "txtpwdcheck" in low and "txtusercheck" in low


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


def login_studzone1(
    roll_number: str,
    password: str,
    timeout_seconds: int = 25,
    delay_seconds: float = 0.25,
    *,
    portal_config: PortalConfig | None = None,
) -> requests.Session:
    """Single-attempt login to studzone1. NEVER auto-retries wrong passwords."""
    cfg = portal_config or PortalConfig(timeout_seconds=timeout_seconds, delay_seconds=delay_seconds)
    urls = cfg.urls()
    session = requests.Session()
    _attach_portal_tls_adapter(session, cfg.verify_tls)
    session.headers.update(DEFAULT_HEADERS)
    t0 = time.monotonic()
    r1: requests.Response | None = None
    try:
        r1 = session.get(urls["sz1_login"], verify=cfg.verify_tls, timeout=timeout_seconds)
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        _log_portal_exchange(
            "studzone1", "login_get", method="GET", target_url=urls["sz1_login"], elapsed_ms=elapsed_ms, resp=r1
        )
        _check_throttle_response(r1, context="studzone1")
        if getattr(r1, "status_code", 200) in (404, 410):
            raise PortalChangedError(
                "PSG Tech Studzone's login page URL appears to have changed."
            )
        r1.raise_for_status()
    except (PortalThrottledError, PortalChangedError):
        raise
    except requests.Timeout as exc:
        _log_portal_exchange(
            "studzone1", "login_get", method="GET", target_url=urls["sz1_login"], elapsed_ms=(time.monotonic() - t0) * 1000.0, resp=r1, exc=exc
        )
        raise PortalTimeoutError(
            "PSG Tech Studzone timed out while loading the login page. Please try again in a moment."
        ) from exc
    except requests.RequestException as exc:
        _log_portal_exchange(
            "studzone1", "login_get", method="GET", target_url=urls["sz1_login"], elapsed_ms=(time.monotonic() - t0) * 1000.0, resp=r1, exc=exc
        )
        raise PortalUnavailableError(
            "PSG Tech Studzone appears to be down or unreachable right now. Please try again shortly."
        ) from exc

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
    token_el = soup.find("input", {"name": "__RequestVerificationToken"})
    action = urljoin(r1.url, form.get("action") or "")

    if delay_seconds > 0:
        time.sleep(delay_seconds)
    t1 = time.monotonic()
    r2: requests.Response | None = None
    try:
        r2 = session.post(
            action,
            data={
                "rollno": roll_number.strip().upper(),
                "password": password,
                "chkterms": "on",
                "__RequestVerificationToken": token_el.get("value", "") if token_el else "",
            },
            verify=cfg.verify_tls,
            timeout=timeout_seconds,
            allow_redirects=True,
        )
        elapsed_ms = (time.monotonic() - t1) * 1000.0
        _log_portal_exchange(
            "studzone1", "login_post", method="POST", target_url=action, elapsed_ms=elapsed_ms, resp=r2
        )
        _check_throttle_response(r2, context="studzone1 login")
        if getattr(r2, "status_code", 200) in (404, 410):
            raise PortalChangedError(
                "PSG Tech Studzone's login endpoint appears to have changed."
            )
        r2.raise_for_status()
    except (PortalThrottledError, PortalChangedError):
        raise
    except requests.Timeout as exc:
        _log_portal_exchange(
            "studzone1", "login_post", method="POST", target_url=action, elapsed_ms=(time.monotonic() - t1) * 1000.0, resp=r2, exc=exc
        )
        raise PortalTimeoutError(
            "PSG Tech Studzone timed out while verifying your sign-in. Please try again in a moment."
        ) from exc
    except requests.RequestException as exc:
        _log_portal_exchange(
            "studzone1", "login_post", method="POST", target_url=action, elapsed_ms=(time.monotonic() - t1) * 1000.0, resp=r2, exc=exc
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
        raise InvalidCredentialsError(err_msg)

    return session


def login_studzone2(
    roll_number: str,
    password: str,
    timeout_seconds: int = 25,
    delay_seconds: float = 0.25,
    *,
    portal_config: PortalConfig | None = None,
) -> requests.Session:
    """Single-attempt login to studzone2. NEVER auto-retries wrong passwords."""
    cfg = portal_config or PortalConfig(timeout_seconds=timeout_seconds, delay_seconds=delay_seconds)
    urls = cfg.urls()
    session = requests.Session()
    _attach_portal_tls_adapter(session, cfg.verify_tls)
    session.headers.update(DEFAULT_HEADERS)
    t0 = time.monotonic()
    r1: requests.Response | None = None
    try:
        r1 = session.get(urls["sz2_login"], verify=cfg.verify_tls, timeout=timeout_seconds)
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        _log_portal_exchange(
            "studzone2", "login_get", method="GET", target_url=urls["sz2_login"], elapsed_ms=elapsed_ms, resp=r1
        )
        _check_throttle_response(r1, context="studzone2")
        if getattr(r1, "status_code", 200) in (404, 410):
            raise PortalChangedError(
                "PSG Tech Studzone2's login page URL appears to have changed."
            )
        r1.raise_for_status()
    except (PortalThrottledError, PortalChangedError):
        raise
    except requests.Timeout as exc:
        _log_portal_exchange(
            "studzone2", "login_get", method="GET", target_url=urls["sz2_login"], elapsed_ms=(time.monotonic() - t0) * 1000.0, resp=r1, exc=exc
        )
        raise PortalTimeoutError(
            "PSG Tech Studzone2 timed out while loading the login page. Please try again in a moment."
        ) from exc
    except requests.RequestException as exc:
        _log_portal_exchange(
            "studzone2", "login_get", method="GET", target_url=urls["sz2_login"], elapsed_ms=(time.monotonic() - t0) * 1000.0, resp=r1, exc=exc
        )
        raise PortalUnavailableError(
            "PSG Tech Studzone2 appears to be down or unreachable right now. Please try again shortly."
        ) from exc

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

    payload: dict[str, str] = {}
    for hidden in soup.find_all("input", {"type": re.compile(r"^hidden$", re.I)}):
        name = hidden.get("name")
        if name:
            payload[name] = hidden.get("value", "")
    payload.update(
        {
            "rdolst": "S",
            "txtusercheck": roll_number.strip().upper(),
            "txtpwdcheck": password,
            "abcd3": "Login",
        }
    )

    action = urljoin(r1.url, form.get("action") or "")

    if delay_seconds > 0:
        time.sleep(delay_seconds)
    t1 = time.monotonic()
    r2: requests.Response | None = None
    try:
        r2 = session.post(
            action,
            data=payload,
            verify=cfg.verify_tls,
            timeout=timeout_seconds,
            allow_redirects=True,
        )
        elapsed_ms = (time.monotonic() - t1) * 1000.0
        _log_portal_exchange(
            "studzone2", "login_post", method="POST", target_url=action, elapsed_ms=elapsed_ms, resp=r2
        )
        _check_throttle_response(r2, context="studzone2 login")
        if getattr(r2, "status_code", 200) in (404, 410):
            raise PortalChangedError(
                "PSG Tech Studzone2's login endpoint appears to have changed."
            )
        r2.raise_for_status()
    except (PortalThrottledError, PortalChangedError):
        raise
    except requests.Timeout as exc:
        _log_portal_exchange(
            "studzone2", "login_post", method="POST", target_url=action, elapsed_ms=(time.monotonic() - t1) * 1000.0, resp=r2, exc=exc
        )
        raise PortalTimeoutError(
            "PSG Tech Studzone2 timed out during sign-in. Please try again in a moment."
        ) from exc
    except requests.RequestException as exc:
        _log_portal_exchange(
            "studzone2", "login_post", method="POST", target_url=action, elapsed_ms=(time.monotonic() - t1) * 1000.0, resp=r2, exc=exc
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
        raise InvalidCredentialsError("Incorrect roll number or password on studzone2.")

    return session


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
    if path_low.startswith("/studzone2/"):
        attempts = [("sz2", sessions.get_sz2_raw), ("sz1", sessions.get_sz1_raw)]
    elif path_low.startswith("/studzone/"):
        attempts = [("sz1", sessions.get_sz1_raw), ("sz2", sessions.get_sz2_raw)]
    elif preferred_portal == "sz1":
        attempts = [("sz1", sessions.get_sz1_raw), ("sz2", sessions.get_sz2_raw)]
    else:
        attempts = [("sz2", sessions.get_sz2_raw), ("sz1", sessions.get_sz1_raw)]

    req_headers = {
        "Referer": page_url,
        "Accept": IMAGE_ACCEPT_HEADER,
    }

    for idx, (_portal_tag, getter) in enumerate(attempts):
        try:
            pr = getter(resolved_url, headers=req_headers)
        except Exception:
            photo_logger.warning(
                "photo_fetch status=0 content_type=network_error size=0 url_pattern=%s",
                url_pattern,
            )
            return None

        raw_bytes = pr.content or b""
        raw_ctype = (pr.headers.get("Content-Type") or "").split(";")[0].strip().lower() or "none"
        status_code = int(getattr(pr, "status_code", 0) or 0)
        size = len(raw_bytes)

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


def fetch_profile_and_photo(
    sessions: PortalSessions,
) -> tuple[dict[str, Any], tuple[bytes, str] | None]:
    """Fetches profile from studzone1 & studzone2 and extracts verified student photo bytes."""
    sz1_data: dict[str, Any] | None = None
    sz2_data: dict[str, Any] | None = None
    photo: tuple[bytes, str] | None = None
    sz1_page_url = sessions.url("sz1_profile")
    sz2_page_url = sessions.url("sz2_profile")

    try:
        r1 = sessions.get_sz1(sessions.url("sz1_profile"))
        sz1_page_url = getattr(r1, "url", None) or sessions.url("sz1_profile")
        if _is_sz1_login_html(r1.text, sz1_page_url, sessions.config.sz1_base):
            raise PortalSessionExpiredError("Studzone1 session expired.")
        sz1_data, photo = parse_studzone_profile(r1.text)
        if photo is not None:
            photo_logger.info(
                "photo_fetch status=200 content_type=%s size=%d url_pattern=data:%s;base64",
                photo[1],
                len(photo[0]),
                photo[1],
            )
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception:
        sz1_data = None

    try:
        r2 = sessions.get_sz2(sessions.url("sz2_profile"))
        sz2_page_url = getattr(r2, "url", None) or sessions.url("sz2_profile")
        if _is_sz2_login_html(r2.text):
            raise PortalSessionExpiredError("Studzone2 session expired.")
        sz2_data = parse_studzone2_profile(r2.text)
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception:
        sz2_data = None

    if photo is None and sz1_data:
        sz1_candidates = list(sz1_data.get("photoCandidates") or [])
        if not sz1_candidates and sz1_data.get("photoSrc"):
            sz1_candidates = [sz1_data["photoSrc"]]
        for cand in sz1_candidates:
            photo = _fetch_photo_candidate(
                sessions,
                cand,
                page_url=sz1_page_url,
                portal_root=sessions.config.sz1_base.rstrip("/") + "/",
                preferred_portal="sz1",
            )
            if photo is not None:
                break

    if photo is None and sz2_data:
        sz2_candidates = list(sz2_data.get("photoCandidates") or [])
        if not sz2_candidates and sz2_data.get("photoSrc"):
            sz2_candidates = [sz2_data["photoSrc"]]
        for cand in sz2_candidates:
            photo = _fetch_photo_candidate(
                sessions,
                cand,
                page_url=sz2_page_url,
                portal_root=sessions.config.sz2_base.rstrip("/") + "/",
                preferred_portal="sz2",
            )
            if photo is not None:
                break

    if sz1_data is None and sz2_data is None:
        return make_result("error", None, "Unable to fetch profile from either portal."), None

    if photo is None:
        photo_logger.info(
            "photo_fetch status=404 content_type=none size=0 url_pattern=%s",
            sanitize_photo_url_pattern(sz2_page_url if sz2_data else sz1_page_url),
        )

    return merge_profiles(sessions.roll_number, sz1_data, sz2_data, has_photo=photo is not None), photo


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
        page_url = getattr(r1, "url", None) or sessions.url("sz1_attendance")
        if _is_sz1_login_html(r1.text, page_url, sessions.config.sz1_base):
            raise PortalSessionExpiredError("Studzone1 session expired.")

        ajax_cfg = extract_attendance_ajax_config(r1.text)
        if ajax_cfg:
            ajax_url = _resolve_same_host_portal_url(
                ajax_cfg["url"], page_url, sessions.config.allowed_host()
            )
            if not ajax_url:
                return make_result(
                    "error", None, "Attendance AJAX endpoint pointed outside the trusted portal host."
                )
            page_size = 1000
            ajax_headers = {
                "Referer": page_url,
                "X-Requested-With": "XMLHttpRequest",
                "Accept": "application/json, text/javascript, */*; q=0.01",
            }
            for _attempt in range(2):
                params = {"draw": "1", "start": "0", "length": str(page_size)}
                if ajax_cfg.get("method") == "POST":
                    r_ajax = sessions.post_sz1_readonly_raw(ajax_url, data=params, headers=ajax_headers)
                    _check_throttle_response(r_ajax, context="attendance ajax")
                    r_ajax.raise_for_status()
                else:
                    r_ajax = sessions.get_sz1(_append_query_params(ajax_url, params), headers=ajax_headers)
                if _is_sz1_login_html(r_ajax.text, getattr(r_ajax, "url", "") or "", sessions.config.sz1_base):
                    raise PortalSessionExpiredError("Studzone1 session expired.")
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

        if result["status"] == "not_published":
            try:
                r2 = sessions.get_sz2(sessions.url("sz2_attendance"))
                sz2_msg = parse_studzone2_attendance_status(r2.text)
                if sz2_msg:
                    result["message"] = f"Portal status: {sz2_msg} Attendance is not yet published."
            except PortalThrottledError:
                raise
            except Exception:
                pass
        return result
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception as exc:
        return make_result("error", None, f"Failed to fetch attendance: {type(exc).__name__}")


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

    try:
        html2 = course_selection_html or sessions.get_sz2(sessions.url("sz2_grades")).text
        sz2_current = parse_course_selection_current(html2)
    except PortalThrottledError:
        raise
    except Exception:
        sz2_current = None

    try:
        r1 = sessions.get_sz1(sessions.url("sz1_courseplan"))
        if _is_sz1_login_html(r1.text, getattr(r1, "url", "") or "", sessions.config.sz1_base):
            sz1_cp = None
            courseplan_check_error = True
        else:
            sz1_cp = parse_courseplan_courses(r1.text)
    except PortalThrottledError:
        raise
    except Exception:
        sz1_cp = None
        courseplan_check_error = True

    if sz2_current is None and sz1_cp is None:
        return make_result("error", None, "Failed to fetch enrolled courses.")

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

    return merge_courses(
        sz2_current,
        sz1_cp,
        pdf_statuses=pdf_statuses,
        courseplan_check_error=courseplan_check_error,
    )


def fetch_timetable(
    sessions: PortalSessions,
    credits_by_code: dict[str, int] | None = None,
) -> dict[str, Any]:
    try:
        resp = sessions.get_sz1(sessions.url("sz1_timetable"))
        if _is_sz1_login_html(resp.text, getattr(resp, "url", "") or "", sessions.config.sz1_base):
            raise PortalSessionExpiredError("Studzone1 session expired.")
        return parse_weekly_timetable(resp.text, credits_by_code=credits_by_code)
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception as exc:
        return make_result("error", None, f"Failed to fetch timetable: {type(exc).__name__}")


def fetch_internal_marks(
    sessions: PortalSessions,
    semester_label: str = "Current Semester",
    ca_pattern: str | None = None,
    term_key: str | None = None,
) -> dict[str, Any]:
    try:
        r_reg = sessions.get_sz1(sessions.url("sz1_ca_marks"))
        if _is_sz1_login_html(r_reg.text, getattr(r_reg, "url", "") or "", sessions.config.sz1_base):
            raise PortalSessionExpiredError("Studzone1 session expired.")
        reg = parse_ca_marks(
            r_reg.text,
            semester_label=semester_label,
            ca_pattern=ca_pattern,
            term_key=term_key,
        )
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception as exc:
        return make_result("error", None, f"Failed to fetch internal marks: {type(exc).__name__}")

    oe = None
    try:
        r_oe = sessions.get_sz1(sessions.url("sz1_ca_marks_oe"))
        oe = parse_ca_marks(
            r_oe.text,
            semester_label=semester_label,
            ca_pattern=ca_pattern,
            term_key=term_key,
        )
    except PortalThrottledError:
        raise
    except Exception:
        oe = None

    return merge_ca_marks(reg, oe)


def fetch_ca_timetable(sessions: PortalSessions) -> dict[str, Any]:
    try:
        resp = sessions.get_sz1(sessions.url("sz1_ca_timetable"))
        if _is_sz1_login_html(resp.text, getattr(resp, "url", "") or "", sessions.config.sz1_base):
            raise PortalSessionExpiredError("Studzone1 session expired.")
        return parse_ca_test_timetable(resp.text)
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception as exc:
        return make_result("error", None, f"Failed to fetch CA timetable: {type(exc).__name__}")


def fetch_exam_timetable(sessions: PortalSessions) -> dict[str, Any]:
    try:
        resp = sessions.get_sz2(sessions.url("sz2_exam_timetable"))
        if _is_sz2_login_html(resp.text):
            raise PortalSessionExpiredError("Studzone2 session expired.")
        return parse_semester_exam_timetable(resp.text)
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception as exc:
        return make_result(
            "error", None, f"Failed to fetch semester exam timetable: {type(exc).__name__}"
        )


def fetch_seating(sessions: PortalSessions) -> dict[str, Any]:
    try:
        resp = sessions.get_sz2(sessions.url("sz2_seating"))
        if _is_sz2_login_html(resp.text):
            raise PortalSessionExpiredError("Studzone2 session expired.")
        return parse_exam_seating(resp.text)
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception as exc:
        return make_result("error", None, f"Failed to fetch seating: {type(exc).__name__}")


def fetch_grades(
    sessions: PortalSessions,
    course_selection_html: str | None = None,
) -> tuple[dict[str, Any], str | None]:
    cs_parsed = None
    prov_parsed = None
    raw_cs_html = course_selection_html

    try:
        if raw_cs_html is None:
            r_cs = sessions.get_sz2(sessions.url("sz2_grades"))
            if _is_sz2_login_html(r_cs.text):
                raise PortalSessionExpiredError("Studzone2 session expired.")
            raw_cs_html = r_cs.text
        cs_parsed = parse_course_selection_grades(raw_cs_html, fallback_roll=sessions.roll_number)
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception:
        cs_parsed = None

    try:
        r_prov = sessions.get_sz2(sessions.url("sz2_exam_result"))
        prov_parsed = parse_provisional_exam_result(r_prov.text)
    except PortalThrottledError:
        raise
    except Exception:
        prov_parsed = None

    if cs_parsed is None and prov_parsed is None:
        return make_result("error", None, "Failed to fetch semester grades."), raw_cs_html

    return merge_semester_grades(cs_parsed, prov_parsed, fallback_roll=sessions.roll_number), raw_cs_html


def fetch_holidays(
    semester_number: int | None = None,
    programme: str = "",
    configured_last_working_day: str | None = None,
    timeout_seconds: int = 20,
    *,
    portal_config: PortalConfig | None = None,
) -> dict[str, Any]:
    cfg = portal_config or PortalConfig(timeout_seconds=timeout_seconds)
    try:
        resp = requests.get(
            cfg.urls()["academic_schedule"],
            headers=DEFAULT_HEADERS,
            verify=cfg.verify_tls,
            timeout=timeout_seconds,
        )
        resp.raise_for_status()
        calendars = resp.json()
        if isinstance(calendars, list):
            return parse_academic_schedule(
                calendars,
                semester_number=semester_number,
                programme=programme,
                configured_last_working_day=configured_last_working_day,
            )
    except Exception:
        pass
    return build_calendar_metadata(configured_last_working_day=configured_last_working_day)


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
    _sz1_last_req: float = 0.0
    _sz2_last_req: float = 0.0

    def url(self, key: str) -> str:
        return self.config.urls()[key]

    def export_cookies(self) -> dict[str, list[dict[str, Any]]]:
        return {
            "sz1": _export_httpx_cookies(self.sz1),
            "sz2": _export_httpx_cookies(self.sz2),
        }

    @classmethod
    def from_serialized_cookies(
        cls,
        roll_number: str,
        cookies: dict[str, list[dict[str, Any]]],
        portal_config: PortalConfig | None = None,
        connection_cap: PortalConnectionCap | None = None,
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
        max_retries: int = 2,
    ) -> httpx.Response:
        """
        Bounded jittered exponential backoff ONLY for idempotent read-only GETs
        on transient network/502/504 errors. Never retries 429, 401, 403, or 404.
        """
        last_exc: Exception | None = None
        for attempt in range(max_retries + 1):
            try:
                resp = await fn()
            except PortalConnectionCapError:
                raise
            except (httpx.TimeoutException, httpx.ConnectError, httpx.RemoteProtocolError) as exc:
                last_exc = exc
                if attempt >= max_retries:
                    raise
                backoff = (0.3 * (2**attempt)) + random.uniform(0.05, 0.2)
                await asyncio.sleep(min(backoff, 2.5))
                continue

            _check_throttle_response(resp)
            status_code = int(getattr(resp, "status_code", 0) or 0)
            if status_code in (502, 504) and attempt < max_retries:
                backoff = (0.3 * (2**attempt)) + random.uniform(0.05, 0.2)
                await asyncio.sleep(min(backoff, 2.5))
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
            lambda: self.get_sz1_raw(url, headers=headers)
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

    async def get_sz2_raw(
        self, url: str, *, headers: dict[str, str] | None = None
    ) -> httpx.Response:
        async with self.sz2_lock:
            await self._polite_wait(is_sz1=False)
            async with _maybe_cap(self.connection_cap):
                resp = await self.sz2.get(url, headers=headers)
            self._sz2_last_req = time.monotonic()
            return resp

    async def get_sz2(
        self, url: str, *, headers: dict[str, str] | None = None
    ) -> httpx.Response:
        resp = await self._request_with_readonly_backoff(
            lambda: self.get_sz2_raw(url, headers=headers)
        )
        resp.raise_for_status()
        return resp


async def async_login_studzone1(
    roll_number: str,
    password: str,
    *,
    portal_config: PortalConfig | None = None,
    connection_cap: PortalConnectionCap | None = None,
) -> httpx.AsyncClient:
    """Single-attempt async login to studzone1 with its own isolated client. NEVER auto-retries."""
    cfg = portal_config or PortalConfig()
    urls = cfg.urls()
    client = _new_async_http_client(cfg)
    try:
        t0 = time.monotonic()
        r1: httpx.Response | None = None
        try:
            async with _maybe_cap(connection_cap):
                r1 = await client.get(urls["sz1_login"])
            _log_portal_exchange(
                "studzone1",
                "login_get",
                method="GET",
                target_url=urls["sz1_login"],
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                resp=r1,
            )
            _check_throttle_response(r1, context="studzone1")
            if r1.status_code in (404, 410):
                raise PortalChangedError(
                    "PSG Tech Studzone's login page URL appears to have changed."
                )
            r1.raise_for_status()
        except (PortalThrottledError, PortalConnectionCapError, PortalChangedError):
            raise
        except httpx.TimeoutException as exc:
            _log_portal_exchange(
                "studzone1",
                "login_get",
                method="GET",
                target_url=urls["sz1_login"],
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                resp=r1,
                exc=exc,
            )
            raise PortalTimeoutError(
                "PSG Tech Studzone timed out while loading the login page. Please try again in a moment."
            ) from exc
        except httpx.HTTPError as exc:
            _log_portal_exchange(
                "studzone1",
                "login_get",
                method="GET",
                target_url=urls["sz1_login"],
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                resp=r1,
                exc=exc,
            )
            raise PortalUnavailableError(
                "PSG Tech Studzone appears to be down or unreachable right now. Please try again shortly."
            ) from exc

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

        token_el = soup.find("input", {"name": "__RequestVerificationToken"})
        r1_url = str(r1.url)
        action = urljoin(r1_url, form.get("action") or "")

        if cfg.delay_seconds > 0:
            await asyncio.sleep(cfg.delay_seconds)

        t1 = time.monotonic()
        r2: httpx.Response | None = None
        try:
            async with _maybe_cap(connection_cap):
                r2 = await client.post(
                    action,
                    data={
                        "rollno": roll_number.strip().upper(),
                        "password": password,
                        "chkterms": "on",
                        "__RequestVerificationToken": token_el.get("value", "") if token_el else "",
                    },
                )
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
            r2.raise_for_status()
        except (PortalThrottledError, PortalConnectionCapError, PortalChangedError):
            raise
        except httpx.TimeoutException as exc:
            _log_portal_exchange(
                "studzone1",
                "login_post",
                method="POST",
                target_url=action,
                elapsed_ms=(time.monotonic() - t1) * 1000.0,
                resp=r2,
                exc=exc,
            )
            raise PortalTimeoutError(
                "PSG Tech Studzone timed out while verifying your sign-in. Please try again in a moment."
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
            raise InvalidCredentialsError(err_msg)

        return client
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
    """Single-attempt async login to studzone2 with its own isolated client. NEVER auto-retries."""
    cfg = portal_config or PortalConfig()
    urls = cfg.urls()
    client = _new_async_http_client(cfg)
    try:
        t0 = time.monotonic()
        r1: httpx.Response | None = None
        try:
            async with _maybe_cap(connection_cap):
                r1 = await client.get(urls["sz2_login"])
            _log_portal_exchange(
                "studzone2",
                "login_get",
                method="GET",
                target_url=urls["sz2_login"],
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                resp=r1,
            )
            _check_throttle_response(r1, context="studzone2")
            if r1.status_code in (404, 410):
                raise PortalChangedError(
                    "PSG Tech Studzone2's login page URL appears to have changed."
                )
            r1.raise_for_status()
        except (PortalThrottledError, PortalConnectionCapError, PortalChangedError):
            raise
        except httpx.TimeoutException as exc:
            _log_portal_exchange(
                "studzone2",
                "login_get",
                method="GET",
                target_url=urls["sz2_login"],
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                resp=r1,
                exc=exc,
            )
            raise PortalTimeoutError(
                "PSG Tech Studzone2 timed out while loading the login page. Please try again in a moment."
            ) from exc
        except httpx.HTTPError as exc:
            _log_portal_exchange(
                "studzone2",
                "login_get",
                method="GET",
                target_url=urls["sz2_login"],
                elapsed_ms=(time.monotonic() - t0) * 1000.0,
                resp=r1,
                exc=exc,
            )
            raise PortalUnavailableError(
                "PSG Tech Studzone2 appears to be down or unreachable right now. Please try again shortly."
            ) from exc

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

        payload: dict[str, str] = {}
        for hidden in soup.find_all("input", {"type": re.compile(r"^hidden$", re.I)}):
            name = hidden.get("name")
            if name:
                payload[name] = hidden.get("value", "")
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

        if cfg.delay_seconds > 0:
            await asyncio.sleep(cfg.delay_seconds)

        t1 = time.monotonic()
        r2: httpx.Response | None = None
        try:
            async with _maybe_cap(connection_cap):
                r2 = await client.post(action, data=payload)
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
            r2.raise_for_status()
        except (PortalThrottledError, PortalConnectionCapError, PortalChangedError):
            raise
        except httpx.TimeoutException as exc:
            _log_portal_exchange(
                "studzone2",
                "login_post",
                method="POST",
                target_url=action,
                elapsed_ms=(time.monotonic() - t1) * 1000.0,
                resp=r2,
                exc=exc,
            )
            raise PortalTimeoutError(
                "PSG Tech Studzone2 timed out during sign-in. Please try again in a moment."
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
            raise InvalidCredentialsError("Incorrect roll number or password on studzone2.")

        return client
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
    if path_low.startswith("/studzone2/"):
        attempts = [sessions.get_sz2_raw, sessions.get_sz1_raw]
    elif path_low.startswith("/studzone/"):
        attempts = [sessions.get_sz1_raw, sessions.get_sz2_raw]
    elif preferred_portal == "sz1":
        attempts = [sessions.get_sz1_raw, sessions.get_sz2_raw]
    else:
        attempts = [sessions.get_sz2_raw, sessions.get_sz1_raw]

    req_headers = {"Referer": page_url, "Accept": IMAGE_ACCEPT_HEADER}

    for idx, getter in enumerate(attempts):
        try:
            pr = await getter(resolved_url, headers=req_headers)
        except Exception:
            photo_logger.warning(
                "photo_fetch status=0 content_type=network_error size=0 url_pattern=%s",
                url_pattern,
            )
            return None

        raw_bytes = pr.content or b""
        status_code = int(getattr(pr, "status_code", 0) or 0)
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

    try:
        r1 = await sessions.get_sz1(sessions.url("sz1_profile"))
        sz1_page_url = str(getattr(r1, "url", "") or sessions.url("sz1_profile"))
        if _is_sz1_login_html(r1.text, sz1_page_url, sessions.config.sz1_base):
            raise PortalSessionExpiredError("Studzone1 session expired.")
        sz1_data, photo = parse_studzone_profile(r1.text)
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception:
        sz1_data = None

    try:
        r2 = await sessions.get_sz2(sessions.url("sz2_profile"))
        sz2_page_url = str(getattr(r2, "url", "") or sessions.url("sz2_profile"))
        if _is_sz2_login_html(r2.text):
            raise PortalSessionExpiredError("Studzone2 session expired.")
        sz2_data = parse_studzone2_profile(r2.text)
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception:
        sz2_data = None

    if photo is None and sz1_data:
        sz1_candidates = list(sz1_data.get("photoCandidates") or [])
        if not sz1_candidates and sz1_data.get("photoSrc"):
            sz1_candidates = [sz1_data["photoSrc"]]
        for cand in sz1_candidates:
            photo = await _async_fetch_photo_candidate(
                sessions,
                cand,
                page_url=sz1_page_url,
                portal_root=sessions.config.sz1_base.rstrip("/") + "/",
                preferred_portal="sz1",
            )
            if photo is not None:
                break

    if photo is None and sz2_data:
        sz2_candidates = list(sz2_data.get("photoCandidates") or [])
        if not sz2_candidates and sz2_data.get("photoSrc"):
            sz2_candidates = [sz2_data["photoSrc"]]
        for cand in sz2_candidates:
            photo = await _async_fetch_photo_candidate(
                sessions,
                cand,
                page_url=sz2_page_url,
                portal_root=sessions.config.sz2_base.rstrip("/") + "/",
                preferred_portal="sz2",
            )
            if photo is not None:
                break

    if sz1_data is None and sz2_data is None:
        return make_result("error", None, "Unable to fetch profile from either portal."), None

    return merge_profiles(sessions.roll_number, sz1_data, sz2_data, has_photo=photo is not None), photo


async def async_fetch_attendance(
    sessions: AsyncPortalSessions,
    course_name_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    try:
        r1 = await sessions.get_sz1(sessions.url("sz1_attendance"))
        page_url = str(getattr(r1, "url", "") or sessions.url("sz1_attendance"))
        if _is_sz1_login_html(r1.text, page_url, sessions.config.sz1_base):
            raise PortalSessionExpiredError("Studzone1 session expired.")

        ajax_cfg = extract_attendance_ajax_config(r1.text)
        if ajax_cfg:
            ajax_url = _resolve_same_host_portal_url(
                ajax_cfg["url"], page_url, sessions.config.allowed_host()
            )
            if not ajax_url:
                return make_result(
                    "error", None, "Attendance AJAX endpoint pointed outside the trusted portal host."
                )
            page_size = 1000
            ajax_headers = {
                "Referer": page_url,
                "X-Requested-With": "XMLHttpRequest",
                "Accept": "application/json, text/javascript, */*; q=0.01",
            }
            for _attempt in range(2):
                params = {"draw": "1", "start": "0", "length": str(page_size)}
                if ajax_cfg.get("method") == "POST":
                    r_ajax = await sessions.post_sz1_readonly_raw(
                        ajax_url, data=params, headers=ajax_headers
                    )
                    _check_throttle_response(r_ajax, context="attendance ajax")
                    r_ajax.raise_for_status()
                else:
                    r_ajax = await sessions.get_sz1(
                        _append_query_params(ajax_url, params), headers=ajax_headers
                    )
                if _is_sz1_login_html(
                    r_ajax.text, str(getattr(r_ajax, "url", "") or ""), sessions.config.sz1_base
                ):
                    raise PortalSessionExpiredError("Studzone1 session expired.")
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

        if result["status"] == "not_published":
            try:
                r2 = await sessions.get_sz2(sessions.url("sz2_attendance"))
                sz2_msg = parse_studzone2_attendance_status(r2.text)
                if sz2_msg:
                    result["message"] = f"Portal status: {sz2_msg} Attendance is not yet published."
            except PortalThrottledError:
                raise
            except Exception:
                pass
        return result
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception as exc:
        return make_result("error", None, f"Failed to fetch attendance: {type(exc).__name__}")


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

    try:
        html2 = course_selection_html
        if html2 is None:
            r2 = await sessions.get_sz2(sessions.url("sz2_grades"))
            html2 = r2.text
        sz2_current = parse_course_selection_current(html2)
    except PortalThrottledError:
        raise
    except Exception:
        sz2_current = None

    try:
        r1 = await sessions.get_sz1(sessions.url("sz1_courseplan"))
        if _is_sz1_login_html(r1.text, str(getattr(r1, "url", "") or ""), sessions.config.sz1_base):
            sz1_cp = None
            courseplan_check_error = True
        else:
            sz1_cp = parse_courseplan_courses(r1.text)
    except PortalThrottledError:
        raise
    except Exception:
        sz1_cp = None
        courseplan_check_error = True

    if sz2_current is None and sz1_cp is None:
        return make_result("error", None, "Failed to fetch enrolled courses.")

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

    return merge_courses(
        sz2_current,
        sz1_cp,
        pdf_statuses=pdf_statuses,
        courseplan_check_error=courseplan_check_error,
    )


async def async_fetch_timetable(
    sessions: AsyncPortalSessions,
    credits_by_code: dict[str, int] | None = None,
) -> dict[str, Any]:
    try:
        resp = await sessions.get_sz1(sessions.url("sz1_timetable"))
        if _is_sz1_login_html(resp.text, str(getattr(resp, "url", "") or ""), sessions.config.sz1_base):
            raise PortalSessionExpiredError("Studzone1 session expired.")
        return parse_weekly_timetable(resp.text, credits_by_code=credits_by_code)
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception as exc:
        return make_result("error", None, f"Failed to fetch timetable: {type(exc).__name__}")


async def async_fetch_internal_marks(
    sessions: AsyncPortalSessions,
    semester_label: str = "Current Semester",
    ca_pattern: str | None = None,
    term_key: str | None = None,
) -> dict[str, Any]:
    try:
        r_reg = await sessions.get_sz1(sessions.url("sz1_ca_marks"))
        if _is_sz1_login_html(r_reg.text, str(getattr(r_reg, "url", "") or ""), sessions.config.sz1_base):
            raise PortalSessionExpiredError("Studzone1 session expired.")
        reg = parse_ca_marks(
            r_reg.text,
            semester_label=semester_label,
            ca_pattern=ca_pattern,
            term_key=term_key,
        )
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception as exc:
        return make_result("error", None, f"Failed to fetch internal marks: {type(exc).__name__}")

    oe = None
    try:
        r_oe = await sessions.get_sz1(sessions.url("sz1_ca_marks_oe"))
        oe = parse_ca_marks(
            r_oe.text,
            semester_label=semester_label,
            ca_pattern=ca_pattern,
            term_key=term_key,
        )
    except PortalThrottledError:
        raise
    except Exception:
        oe = None

    return merge_ca_marks(reg, oe)


async def async_fetch_ca_timetable(sessions: AsyncPortalSessions) -> dict[str, Any]:
    try:
        resp = await sessions.get_sz1(sessions.url("sz1_ca_timetable"))
        if _is_sz1_login_html(resp.text, str(getattr(resp, "url", "") or ""), sessions.config.sz1_base):
            raise PortalSessionExpiredError("Studzone1 session expired.")
        return parse_ca_test_timetable(resp.text)
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception as exc:
        return make_result("error", None, f"Failed to fetch CA timetable: {type(exc).__name__}")


async def async_fetch_exam_timetable(sessions: AsyncPortalSessions) -> dict[str, Any]:
    try:
        resp = await sessions.get_sz2(sessions.url("sz2_exam_timetable"))
        if _is_sz2_login_html(resp.text):
            raise PortalSessionExpiredError("Studzone2 session expired.")
        return parse_semester_exam_timetable(resp.text)
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception as exc:
        return make_result(
            "error", None, f"Failed to fetch semester exam timetable: {type(exc).__name__}"
        )


async def async_fetch_seating(sessions: AsyncPortalSessions) -> dict[str, Any]:
    try:
        resp = await sessions.get_sz2(sessions.url("sz2_seating"))
        if _is_sz2_login_html(resp.text):
            raise PortalSessionExpiredError("Studzone2 session expired.")
        return parse_exam_seating(resp.text)
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception as exc:
        return make_result("error", None, f"Failed to fetch seating: {type(exc).__name__}")


async def async_fetch_grades(
    sessions: AsyncPortalSessions,
    course_selection_html: str | None = None,
) -> tuple[dict[str, Any], str | None]:
    cs_parsed = None
    prov_parsed = None
    raw_cs_html = course_selection_html

    try:
        if raw_cs_html is None:
            r_cs = await sessions.get_sz2(sessions.url("sz2_grades"))
            if _is_sz2_login_html(r_cs.text):
                raise PortalSessionExpiredError("Studzone2 session expired.")
            raw_cs_html = r_cs.text
        cs_parsed = parse_course_selection_grades(raw_cs_html, fallback_roll=sessions.roll_number)
    except (PortalThrottledError, PortalSessionExpiredError):
        raise
    except Exception:
        cs_parsed = None

    try:
        r_prov = await sessions.get_sz2(sessions.url("sz2_exam_result"))
        prov_parsed = parse_provisional_exam_result(r_prov.text)
    except PortalThrottledError:
        raise
    except Exception:
        prov_parsed = None

    if cs_parsed is None and prov_parsed is None:
        return make_result("error", None, "Failed to fetch semester grades."), raw_cs_html

    return merge_semester_grades(cs_parsed, prov_parsed, fallback_roll=sessions.roll_number), raw_cs_html


async def async_fetch_holidays(
    semester_number: int | None = None,
    programme: str = "",
    configured_last_working_day: str | None = None,
    *,
    portal_config: PortalConfig | None = None,
    connection_cap: PortalConnectionCap | None = None,
) -> dict[str, Any]:
    cfg = portal_config or PortalConfig()
    client = _new_async_http_client(cfg)
    try:
        async with _maybe_cap(connection_cap):
            resp = await client.get(cfg.urls()["academic_schedule"])
        resp.raise_for_status()
        calendars = resp.json()
        if isinstance(calendars, list):
            return parse_academic_schedule(
                calendars,
                semester_number=semester_number,
                programme=programme,
                configured_last_working_day=configured_last_working_day,
            )
    except Exception:
        pass
    finally:
        await client.aclose()
    return build_calendar_metadata(configured_last_working_day=configured_last_working_day)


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
