"""FastAPI application for CampusOS (PostgreSQL-only, immediate async login without queue, bunk calculator, CSRF, PII-free logs)."""

from __future__ import annotations

import asyncio
import copy
import inspect
import logging
import re
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Literal
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.admin_routes import build_admin_router
from app.bunk_calculator import (
    compute_student_bunk_calculator,
    get_course_lock_date,
    resolve_last_working_day,
)
from app.config import Settings, get_settings
from app.db.database import Database
from app.demo_data import DemoSession, DemoSessionStore, is_demo_cookie_token
from app.holidays_service import is_date_blocked_for_attendance, resolve_holidays
from app.logging_config import configure_logging, init_sentry, request_id_ctx
from app.portal.client import (
    AsyncPortalSessions,
    CaptchaRequiredError,
    InvalidCredentialsError,
    PortalChangedError,
    PortalSessionExpiredError,
    PortalSessions,
    PortalThrottledError,
    PortalTimeoutError,
    PortalUnavailableError,
    async_authenticate_portals,
    async_fetch_course_plan_pdf,
    async_login_studzone1,
    async_login_studzone2,
    async_verify_course_plan_pdf,
    build_portal_config,
    fetch_course_plan_pdf,
    login_studzone1,
    login_studzone2,
    verify_course_plan_pdf,
)
from app.portal_runtime import ActiveSyncStream, PortalConnectionCapError, PortalRuntime
from app.portal_session_store import EphemeralSyncPasswordStore, PortalSessionStore
from app.rate_limit import FailedLoginRateLimiter
from app.security import (
    CredentialCipher,
    CsrfManager,
    decode_roll_number,
    extract_client_ip,
    generate_session_token,
    hash_session_token,
    parse_trusted_proxies,
)
from app.sync_content import SyncContentService
from app.sync_manager import (
    ALL_STEP_KEYS,
    STEP_LABEL_MAP,
    SYNC_STEPS,
    _build_initial_steps_state,
    _parse_iso_utc,
    async_execute_full_sync,
    async_retry_single_step,
    build_student_sync_status,
    compute_student_sync_policy,
    compute_sync_outcome,
    execute_full_sync,
    format_sse,
    is_valid_attendance_snapshot,
    retry_single_step,
)

logger = logging.getLogger("campusos.api")
_REAL_ASYNC_AUTH_PORTALS = async_authenticate_portals

_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_SAFE_REQ_ID_RE = re.compile(r"^[A-Za-z0-9._-]{8,64}$")


class LoginRequest(BaseModel):
    rollNumber: str = Field(..., min_length=3, max_length=20)
    password: str = Field(..., min_length=1, max_length=64)
    rememberMe: bool = True
    storeCredentialForResync: bool = False
    acceptedPrivacyVersion: str | None = Field(default=None, max_length=40)


class ReauthRequest(BaseModel):
    password: str = Field(..., min_length=1, max_length=64)
    storeCredentialForResync: bool | None = None


class RetryFailedRequest(BaseModel):
    steps: list[str] | None = None


class SimulationMarkModel(BaseModel):
    date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    period: int = Field(..., ge=1, le=12)
    courseCode: str = Field(..., min_length=1, max_length=20)
    status: Literal["present", "exemption", "absent"]
    updatedAt: str | None = None


class SimulationUpdateRequest(BaseModel):
    marks: list[SimulationMarkModel]
    action: str = "update"
    detail: dict[str, Any] | None = None


def _origin_from_headers(request: Request) -> str | None:
    origin = (request.headers.get("origin") or "").strip()
    if origin:
        return origin.rstrip("/")
    referer = (request.headers.get("referer") or "").strip()
    if referer:
        parsed = urlsplit(referer)
        if parsed.scheme and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
    return None


def create_app(
    settings_override: Settings | None = None,
    db_override: Database | None = None,
) -> FastAPI:
    settings = settings_override or get_settings()
    settings.validate_for_runtime()
    configure_logging(settings)
    init_sentry(settings)

    db = db_override or Database(
        settings.resolved_database_url(),
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout,
        auto_create_schema=not settings.is_production,
    )

    cipher = CredentialCipher(settings.encryption_key)
    csrf = CsrfManager(settings.effective_csrf_secret())
    trusted_proxies = parse_trusted_proxies(settings.trusted_proxy_list())
    portal_config = build_portal_config(settings)

    rate_limiter = FailedLoginRateLimiter(
        db,
        window_seconds=settings.login_rate_limit_window_seconds,
        roll_max_failures=settings.effective_roll_max_failures,
        ip_max_failures=settings.login_ip_max_failures,
        admin_user_max_failures=settings.effective_admin_user_max_failures,
        admin_ip_max_failures=settings.admin_ip_max_failures,
    )
    live_sessions = PortalSessionStore(
        db,
        cipher,
        ttl_seconds=settings.portal_session_ttl_seconds,
    )
    ephemeral_sync_passwords = EphemeralSyncPasswordStore(ttl_seconds=180)
    portal_runtime = PortalRuntime(
        db,
        max_connections=settings.portal_max_connections,
        connection_wait_timeout_seconds=settings.portal_connection_wait_timeout_seconds,
        throttle_base_seconds=settings.portal_throttle_base_seconds,
        throttle_max_seconds=settings.portal_throttle_max_seconds,
        stale_sync_timeout_seconds=settings.sync_stale_timeout_seconds,
    )
    if settings.sync_recover_on_startup:
        portal_runtime.recover_stuck_syncs(on_startup=True)
    sync_content_service = SyncContentService(settings)
    demo_sessions = DemoSessionStore(ttl_seconds=settings.demo_session_ttl_hours * 3600)

    def _is_demo_request(request: Request) -> bool:
        return is_demo_cookie_token(request.cookies.get(settings.cookie_name))

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            if db_override is None:
                db.dispose()

    app = FastAPI(
        title="CampusOS Read-Only API",
        version="5.0.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None if settings.is_production else "/openapi.json",
        lifespan=lifespan,
    )

    # Expose internal handles for tests and diagnostics
    app.state.db = db
    app.state.portal_runtime = portal_runtime
    app.state.rate_limiter = rate_limiter
    app.state.portal_sessions = live_sessions
    app.state.ephemeral_sync_passwords = ephemeral_sync_passwords

    origins = settings.allowed_origins()
    allowed_origin_set = set(origins)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Accept", "X-CSRF-Token"],
    )

    samesite = settings.cookie_samesite.lower()
    if samesite not in ("lax", "strict", "none"):
        samesite = "lax"
    cookie_domain = settings.effective_cookie_domain
    session_ttl_seconds = settings.effective_session_ttl_seconds

    def _client_ip(request: Request) -> str:
        return extract_client_ip(request, trusted_proxies)

    def _format_cooldown_text(seconds: int) -> str:
        secs = max(1, int(seconds))
        mins, rem_s = divmod(secs, 60)
        if mins > 0:
            return f"{mins}m {rem_s:02d}s"
        return f"{rem_s}s"

    def _set_student_session_cookie(response: Response, raw_token: str) -> None:
        response.set_cookie(
            key=settings.cookie_name,
            value=raw_token,
            httponly=True,
            secure=settings.cookie_secure,
            samesite=samesite,
            domain=cookie_domain,
            path="/",
            max_age=session_ttl_seconds,
        )

    def _delete_student_session_cookie(response: Response) -> None:
        response.delete_cookie(
            key=settings.cookie_name,
            path="/",
            domain=cookie_domain,
            httponly=True,
            secure=settings.cookie_secure,
            samesite=samesite,
        )

    def _set_csrf_cookie(response: Response, token: str) -> None:
        response.set_cookie(
            key=settings.csrf_cookie_name,
            value=token,
            httponly=False,
            secure=settings.cookie_secure,
            samesite=samesite,
            domain=cookie_domain,
            path="/",
            max_age=session_ttl_seconds,
        )

    def _delete_csrf_cookie(response: Response) -> None:
        response.delete_cookie(
            key=settings.csrf_cookie_name,
            path="/",
            domain=cookie_domain,
            httponly=False,
            secure=settings.cookie_secure,
            samesite=samesite,
        )

    def _ensure_csrf_cookie(request: Request, response: Response) -> str:
        existing = request.cookies.get(settings.csrf_cookie_name)
        if csrf.is_valid_token(existing):
            return existing  # type: ignore[return-value]
        token = csrf.generate_token()
        _set_csrf_cookie(response, token)
        return token

    def _maybe_roll_student_session(
        request: Request, response: Response, sess: dict[str, Any]
    ) -> None:
        """Rolls the DB session expiry & 400-day HttpOnly cookie forward on active use."""
        if sess.get("is_demo"):
            return
        raw_token = request.cookies.get(settings.cookie_name)
        if not raw_token or is_demo_cookie_token(raw_token):
            return
        interval = max(0, int(settings.session_roll_interval_seconds))
        last_seen_dt = _parse_iso_utc(sess.get("last_seen_at") or sess.get("created_at"))
        now_dt = datetime.now(timezone.utc)
        if last_seen_dt is not None and interval > 0:
            if (now_dt - last_seen_dt).total_seconds() < interval:
                return
        try:
            db.touch_session(sess["token_hash"], session_ttl_seconds)
        except Exception:
            return
        _set_student_session_cookie(response, raw_token)
        existing_csrf = request.cookies.get(settings.csrf_cookie_name)
        if csrf.is_valid_token(existing_csrf):
            _set_csrf_cookie(response, existing_csrf)  # type: ignore[arg-type]

    async def _invoke_portal_auth(roll: str, password: str) -> AsyncPortalSessions | PortalSessions:
        """Calls module-level `async_authenticate_portals` with overall login timeout."""
        call_coro = async_authenticate_portals(
            roll,
            password,
            portal_config=portal_config,
            connection_cap=portal_runtime.connection_cap,
        )
        if inspect.isawaitable(call_coro):
            return await asyncio.wait_for(
                call_coro, timeout=float(settings.portal_login_timeout_seconds)
            )
        return call_coro

    def _map_portal_exception(
        exc: BaseException,
        *,
        roll: str | None = None,
        client_ip: str | None = None,
        record_failure: bool = False,
    ) -> HTTPException:
        if isinstance(exc, InvalidCredentialsError):
            if record_failure and roll and client_ip:
                rate_limiter.record_student_failure(roll, client_ip)
            return HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "invalid_credentials", "message": str(exc)},
            )
        if isinstance(exc, CaptchaRequiredError):
            return HTTPException(
                status_code=status.HTTP_428_PRECONDITION_REQUIRED,
                detail={"code": "captcha_required", "message": str(exc)},
            )
        if isinstance(exc, PortalThrottledError):
            wait_s = exc.retry_after
            if exc.scope == "global":
                wait_s = portal_runtime.set_global_throttle(exc.retry_after, str(exc))
            return HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "code": "portal_throttled",
                    "message": str(exc),
                    "retryAfter": wait_s,
                },
            )
        if isinstance(exc, PortalConnectionCapError):
            return HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "code": "portal_busy",
                    "message": str(exc),
                },
            )
        if isinstance(exc, (PortalTimeoutError, asyncio.TimeoutError)):
            return HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail={
                    "code": "portal_slow",
                    "message": str(exc)
                    if isinstance(exc, PortalTimeoutError) and str(exc)
                    else "PSG Tech Studzone timed out while responding. Please try again in a moment.",
                },
            )
        if isinstance(exc, PortalChangedError):
            return HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail={
                    "code": "portal_changed",
                    "message": str(exc)
                    or "PSG Tech Studzone's login page appears to have changed, so CampusOS could not sign in automatically.",
                },
            )
        if isinstance(exc, PortalUnavailableError):
            return HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "code": "portal_unavailable",
                    "message": str(exc)
                    or "PSG Tech Studzone appears to be down or unreachable right now. Please try again shortly.",
                },
            )
        logger.exception("Unexpected internal server error during portal authentication")
        return HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "code": "internal_error",
                "message": "Something went wrong on the CampusOS server while signing you in. Please try again shortly.",
            },
        )

    @app.middleware("http")
    async def request_id_csrf_and_security_headers(request: Request, call_next):
        incoming_id = (request.headers.get("x-request-id") or "").strip()
        req_id = incoming_id if _SAFE_REQ_ID_RE.fullmatch(incoming_id) else uuid.uuid4().hex
        tok = request_id_ctx.set(req_id)

        try:
            path = request.url.path
            if request.method in _MUTATING_METHODS and path.startswith("/api/"):
                req_origin = _origin_from_headers(request)
                if req_origin and req_origin not in allowed_origin_set:
                    return JSONResponse(
                        status_code=status.HTTP_403_FORBIDDEN,
                        content={
                            "detail": {
                                "code": "csrf_origin_mismatch",
                                "message": "Cross-origin request rejected.",
                            }
                        },
                        headers={"X-Request-ID": req_id},
                    )

                has_auth_cookie = bool(
                    request.cookies.get(settings.cookie_name)
                    or request.cookies.get(settings.admin_cookie_name)
                )
                is_public_auth_post = path in (
                    "/api/auth/login",
                    "/api/admin/auth/login",
                    "/api/demo/login",
                )

                if has_auth_cookie and not is_public_auth_post:
                    cookie_csrf = request.cookies.get(settings.csrf_cookie_name)
                    header_csrf = request.headers.get("x-csrf-token")
                    if not csrf.verify_double_submit(cookie_csrf, header_csrf):
                        return JSONResponse(
                            status_code=status.HTTP_403_FORBIDDEN,
                            content={
                                "detail": {
                                    "code": "csrf_failed",
                                    "message": "Security token missing or expired. Please refresh and try again.",
                                }
                            },
                            headers={"X-Request-ID": req_id},
                        )

            response = await call_next(request)
        except Exception:
            logger.exception("Unhandled exception while processing request")
            return JSONResponse(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                content={
                    "detail": {
                        "code": "internal_error",
                        "message": "Something went wrong on our side. Please try again shortly.",
                        "requestId": req_id,
                    }
                },
                headers={"X-Request-ID": req_id},
            )
        finally:
            request_id_ctx.reset(tok)

        response.headers.setdefault("X-Request-ID", req_id)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()"
        )
        response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        if settings.cookie_secure:
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )

        ctype = (response.headers.get("content-type") or "").lower()
        student_sess = getattr(request.state, "student_session", None)
        if (
            student_sess is not None
            and not getattr(request.state, "skip_session_roll", False)
            and "text/event-stream" not in ctype
            and response.status_code < 500
        ):
            _maybe_roll_student_session(request, response, student_sess)

        if (
            path.startswith(("/api/student/", "/api/auth/", "/api/admin/", "/api/demo/", "/api/sync/"))
            and "text/event-stream" not in ctype
        ):
            response.headers.setdefault("Cache-Control", "private, no-store, max-age=0")
            response.headers.setdefault("Pragma", "no-cache")
            existing_vary = response.headers.get("Vary")
            if not existing_vary:
                response.headers["Vary"] = "Cookie"
            elif "cookie" not in existing_vary.lower():
                response.headers["Vary"] = f"{existing_vary}, Cookie"

        return response

    def require_session(request: Request) -> dict[str, Any]:
        raw_token = request.cookies.get(settings.cookie_name)
        if not raw_token:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "unauthenticated", "message": "Please sign in to continue."},
            )
        if is_demo_cookie_token(raw_token):
            if not settings.is_demo_mode:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail={"code": "session_expired", "message": "Demo mode is disabled."},
                )
            demo_sess = demo_sessions.get(raw_token)
            if not demo_sess:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail={"code": "session_expired", "message": "Demo session expired. Please try again."},
                )
            return {
                "token_hash": demo_sess.token_hash,
                "roll_number": demo_sess.roll_number,
                "is_demo": True,
                "demo_session": demo_sess,
                "raw_token": raw_token,
            }
        token_hash = hash_session_token(raw_token)
        sess = db.get_session(token_hash)
        if not sess:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "session_expired", "message": "Session expired. Please sign in again."},
            )
        request.state.student_session = sess
        return sess

    def _demo_auth_payload(demo_sess: DemoSession) -> dict[str, Any]:
        prof = demo_sess.bundle["profile"]
        return {
            "authenticated": True,
            "isDemo": True,
            "role": "student",
            "rollNumber": demo_sess.roll_number,
            "name": prof["name"],
            "batch": prof["batch"],
            "departmentCode": prof["departmentCode"],
            "departmentName": prof["departmentName"],
            "programme": prof["programme"],
            "joiningYear": prof["joiningYear"],
            "currentSemester": prof["semesterNumber"],
            "yearOfStudy": prof["yearOfStudy"],
            "hasPhoto": False,
            "photoUrl": None,
            "lastSyncedAt": demo_sess.bundle["syncedAt"],
            "lastSuccessfulSyncAt": demo_sess.bundle["syncedAt"],
            "lastSyncStatus": "ok",
            "lastSyncError": None,
            "lastSyncAttemptedAt": demo_sess.bundle["syncedAt"],
            "hasSyncedData": True,
            "rememberMe": False,
            "hasStoredCredential": False,
            "hasLivePortalSession": False,
            "loginSyncPending": False,
            "passwordChangedRequired": False,
            "manualSyncCooldownSeconds": 0,
            "manualSyncCooldownUntil": None,
            "failedRetryCooldownSeconds": 0,
            "failedRetryCooldownUntil": None,
            "staleSyncThresholdHours": float(settings.auto_sync_stale_hours),
            "staleAfterAt": None,
            "isDataStale": False,
            "privacyConsentVersion": settings.privacy_policy_version,
            "privacyConsentedAt": demo_sess.bundle["syncedAt"],
            "currentPrivacyPolicyVersion": settings.privacy_policy_version,
            "portalThrottledForSeconds": 0,
            "portalThrottleReason": None,
        }

    def _reject_demo_portal_action(sess: dict[str, Any]) -> None:
        if sess.get("is_demo"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "demo_mode_disabled",
                    "message": "Portal sync is disabled in Demo Mode.",
                },
            )

    def _handle_stored_password_invalidated(token_hash: str, roll_number: str) -> None:
        """
        Called when an automatic portal login with a stored or ephemeral password fails
        with InvalidCredentialsError (portal password changed).
        - Immediately wipes stored encrypted passwords and marks `password_invalidated=1` in DB.
        - Clears ephemeral password and expired portal cookies.
        - NEVER retries and NEVER logs the student out of CampusOS.
        """
        ephemeral_sync_passwords.discard(token_hash, roll_number)
        live_sessions.remove(token_hash, roll_number=roll_number)
        db.invalidate_stored_password_for_roll(roll_number, token_hash=token_hash)

    def _password_changed_http_exception() -> HTTPException:
        return HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "password_changed",
                "message": (
                    "Your PSG Tech portal password appears to have changed. "
                    "Enter your new password to sync — CampusOS did not retry the old password."
                ),
                "passwordChangedRequired": True,
            },
        )

    async def _get_reusable_portal_sessions(
        sess: dict[str, Any],
    ) -> tuple[AsyncPortalSessions | PortalSessions, bool]:
        """
        Reuses valid encrypted portal cookies from PostgreSQL for this student.
        Returns `(sessions, should_close_after_use)`.
        Never silently logs in unless the student explicitly consented to stored encrypted
        credentials AND the stored password has not been invalidated AND no global portal
        throttle is active.
        """
        token_hash = sess["token_hash"]
        roll_number = sess["roll_number"]

        live_async = await asyncio.to_thread(
            live_sessions.get_async,
            token_hash,
            roll_number=roll_number,
            portal_config=portal_config,
            connection_cap=portal_runtime.connection_cap,
        )
        if live_async is not None:
            return live_async, True

        live_sync = await asyncio.to_thread(
            live_sessions.get,
            token_hash,
            roll_number=roll_number,
            portal_config=portal_config,
        )
        if live_sync is not None:
            return live_sync, isinstance(live_sync, AsyncPortalSessions)

        ephemeral_pw = ephemeral_sync_passwords.get(token_hash, roll_number)
        if not ephemeral_pw and sess.get("password_invalidated"):
            raise _password_changed_http_exception()

        throttle_rem, _ = await asyncio.to_thread(portal_runtime.get_global_throttle)
        if throttle_rem > 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "code": "portal_throttled",
                    "message": f"The college portal is busy right now. Please wait {throttle_rem}s.",
                    "retryAfter": throttle_rem,
                },
            )

        enc_pw = sess.get("encrypted_password")
        password: str | None = ephemeral_pw
        used_stored_pw = False
        if not password and enc_pw and cipher.configured:
            try:
                password = cipher.decrypt(enc_pw)
                used_stored_pw = bool(password)
            except ValueError:
                password = None
        if password:
            try:
                fresh = await _invoke_portal_auth(roll_number, password)
            except InvalidCredentialsError as exc:
                await asyncio.to_thread(
                    _handle_stored_password_invalidated, token_hash, roll_number
                )
                if used_stored_pw or sess.get("encrypted_password"):
                    raise _password_changed_http_exception() from exc
                raise _map_portal_exception(exc) from exc
            except Exception as exc:
                raise _map_portal_exception(exc) from exc
            await asyncio.to_thread(live_sessions.put, token_hash, fresh)
            return fresh, isinstance(fresh, AsyncPortalSessions)

        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "reauth_required",
                "message": "Enter your password once to refresh live data from the portal.",
            },
        )

    def _system_health_snapshot() -> dict[str, Any]:
        db_ok = db.ping()
        p_stats = (
            portal_runtime.stats()
            if db_ok
            else {
                "activeConnections": 0,
                "peakConnections": 0,
                "maxConnections": settings.portal_max_connections,
                "activeSyncs": 0,
                "throttledForSeconds": 0,
                "throttleReason": None,
            }
        )
        return {
            "status": "ok" if db_ok else "degraded",
            "database": "ok" if db_ok else "error",
            "portal": {
                "activeConnections": p_stats["activeConnections"],
                "maxConnections": p_stats["maxConnections"],
                "activeSyncs": p_stats["activeSyncs"],
                "throttledForSeconds": p_stats["throttledForSeconds"],
            },
        }

    app.include_router(
        build_admin_router(
            settings=settings,
            db=db,
            client_ip_fn=_client_ip,
            rate_limiter=rate_limiter,
            ensure_csrf_cookie_fn=_ensure_csrf_cookie,
            system_health_fn=_system_health_snapshot,
            is_demo_request_fn=_is_demo_request,
        )
    )

    # ------------------------------------------------------------------
    # Health & Public Config
    # ------------------------------------------------------------------

    @app.get("/api/health/live")
    async def health_live():
        return {"status": "ok"}

    @app.get("/api/health/ready")
    def health_ready():
        snap = _system_health_snapshot()
        code = status.HTTP_200_OK if snap["status"] == "ok" else status.HTTP_503_SERVICE_UNAVAILABLE
        return JSONResponse(status_code=code, content=snap)

    @app.get("/api/health")
    def health():
        return _system_health_snapshot()

    @app.get("/api/public/config")
    def public_config(request: Request, response: Response):
        csrf_tok = _ensure_csrf_cookie(request, response)
        throttle_rem, throttle_reason = portal_runtime.get_global_throttle()
        return {
            "privacyPolicyVersion": settings.privacy_policy_version,
            "csrfToken": csrf_tok,
            "demoMode": settings.is_demo_mode,
            "portalThrottledForSeconds": throttle_rem,
            "portalThrottleReason": throttle_reason,
        }

    # ------------------------------------------------------------------
    # Demo Mode Endpoints (return 404 when DEMO_MODE=NO; zero DB / zero portal)
    # ------------------------------------------------------------------

    @app.get("/api/demo/status")
    def demo_status():
        if not settings.is_demo_mode:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "not_found", "message": "Not found."},
            )
        return {"enabled": True}

    @app.post("/api/demo/login")
    def demo_login(request: Request, response: Response):
        if not settings.is_demo_mode:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "not_found", "message": "Not found."},
            )
        raw_token, demo_sess = demo_sessions.create()
        response.set_cookie(
            key=settings.cookie_name,
            value=raw_token,
            httponly=True,
            secure=settings.cookie_secure,
            samesite=samesite,
            domain=cookie_domain,
            path="/",
        )
        # Ensure any pre-existing admin cookie is cleared when entering Demo Mode
        response.delete_cookie(
            key=settings.admin_cookie_name,
            path="/",
            domain=cookie_domain,
            httponly=True,
            secure=settings.cookie_secure,
            samesite=samesite,
        )
        _ensure_csrf_cookie(request, response)
        return _demo_auth_payload(demo_sess)

    @app.get("/api/auth/csrf")
    async def get_csrf_token(request: Request, response: Response):
        token = _ensure_csrf_cookie(request, response)
        return {"csrfToken": token}

    # ------------------------------------------------------------------
    # Immediate Async Student Auth (NO queue, separate portal session per student)
    # ------------------------------------------------------------------

    @app.post("/api/auth/login")
    async def login(body: LoginRequest, request: Request, response: Response):
        roll = body.rollNumber.strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{4,16}", roll):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "invalid_roll", "message": "Enter a valid PSG Tech roll number."},
            )

        existing_student = await asyncio.to_thread(db.get_student, roll)
        already_consented = bool(
            existing_student
            and existing_student.get("privacy_consent_version") == settings.privacy_policy_version
        )
        accepted_ver = (body.acceptedPrivacyVersion or "").strip() or None
        if not already_consented and accepted_ver != settings.privacy_policy_version:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "code": "consent_required",
                    "message": "Please review and accept the CampusOS Privacy Policy before signing in.",
                    "privacyPolicyVersion": settings.privacy_policy_version,
                },
            )

        throttle_rem, throttle_reason = await asyncio.to_thread(portal_runtime.get_global_throttle)
        if throttle_rem > 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "code": "portal_throttled",
                    "message": f"The college portal is temporarily busy. Paused automatically — please wait {throttle_rem}s.",
                    "retryAfter": throttle_rem,
                    "reason": throttle_reason,
                },
            )

        client_ip = _client_ip(request)
        allowed, retry_after, scope = await asyncio.to_thread(
            rate_limiter.check_student_allowed, roll, client_ip
        )
        if not allowed:
            msg = (
                f"Too many failed password attempts for this roll number. Please wait {retry_after}s before trying again."
                if scope == "roll"
                else f"Too many failed login attempts from this network. Please wait {retry_after}s before trying again."
            )
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "code": "rate_limited",
                    "message": msg,
                    "retryAfter": retry_after,
                    "scope": scope,
                },
            )

        if body.storeCredentialForResync and not cipher.configured:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={
                    "code": "encryption_unconfigured",
                    "message": "Server ENCRYPTION_KEY is not configured for credential storage.",
                },
            )

        if not portal_runtime.try_begin_login(roll):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "login_in_progress",
                    "message": "A sign-in for this roll number is already in progress. Please wait a moment.",
                },
            )

        portal_sessions: AsyncPortalSessions | PortalSessions | None = None
        try:
            portal_sessions = await _invoke_portal_auth(roll, body.password)
        except Exception as exc:
            raise _map_portal_exception(
                exc, roll=roll, client_ip=client_ip, record_failure=True
            ) from exc
        finally:
            portal_runtime.end_login(roll)

        try:
            await asyncio.to_thread(rate_limiter.reset_student_roll, roll)

            resolved_dept = await asyncio.to_thread(
                db.resolve_department, decode_roll_number(roll).dept_code
            )
            decoded = decode_roll_number(
                roll, department_name_override=(resolved_dept or {}).get("name")
            )
            await asyncio.to_thread(
                db.upsert_student,
                roll,
                programme=(resolved_dept or {}).get("name")
                or (decoded.programme if decoded.programme != "Not yet published" else None),
                batch=decoded.batch,
                department_code=(resolved_dept or {}).get("code") or decoded.dept_code,
                joining_year=decoded.joining_year,
                privacy_consent_version=accepted_ver or settings.privacy_policy_version,
            )
            await asyncio.to_thread(
                db.record_privacy_consent, roll, accepted_ver or settings.privacy_policy_version
            )

            raw_token = generate_session_token()
            token_hash = hash_session_token(raw_token)
            enc_pw = (
                cipher.encrypt(body.password)
                if (body.storeCredentialForResync and cipher.configured)
                else None
            )
            await asyncio.to_thread(
                db.create_session,
                token_hash,
                roll,
                session_ttl_seconds,
                True,
                enc_pw,
                login_sync_pending=True,
            )
            await asyncio.to_thread(live_sessions.put, token_hash, portal_sessions)
            # Hold password strictly in memory for the immediate post-login sync;
            # discarded automatically as soon as that sync finishes.
            ephemeral_sync_passwords.put(token_hash, roll, body.password)
        finally:
            # Close temporary login HTTP clients after cookies are saved to PostgreSQL
            if isinstance(portal_sessions, AsyncPortalSessions) and cipher.configured:
                cookies = portal_sessions.export_cookies()
                if cookies.get("sz1") or cookies.get("sz2"):
                    await portal_sessions.aclose()

        student = await asyncio.to_thread(db.get_student, roll) or {}
        datasets = await asyncio.to_thread(db.get_all_datasets, roll)
        policy = compute_student_sync_policy(
            student,
            manual_cooldown_seconds=settings.effective_manual_sync_cooldown_seconds,
            failed_retry_cooldown_seconds=settings.effective_failed_retry_cooldown_seconds,
            stale_threshold_hours=settings.auto_sync_stale_hours,
        )

        _set_student_session_cookie(response, raw_token)
        _ensure_csrf_cookie(request, response)

        return {
            "authenticated": True,
            "isDemo": False,
            "role": "student",
            "rollNumber": roll,
            "name": student.get("full_name") or roll,
            "batch": student.get("batch") or decoded.batch,
            "departmentCode": (resolved_dept or {}).get("code")
            or student.get("department_code")
            or decoded.dept_code,
            "departmentName": (resolved_dept or {}).get("name") or student.get("programme"),
            "programme": (resolved_dept or {}).get("name")
            or student.get("programme")
            or decoded.programme,
            "joiningYear": student.get("joining_year") or decoded.joining_year,
            "currentSemester": student.get("current_semester"),
            "yearOfStudy": student.get("year_of_study"),
            "hasPhoto": bool(student.get("has_photo")),
            "photoUrl": "/api/student/photo" if student.get("has_photo") else None,
            "lastSyncedAt": student.get("last_synced_at"),
            "lastSyncStatus": student.get("last_sync_status"),
            "lastSyncError": student.get("last_sync_error"),
            "lastSyncAttemptedAt": student.get("last_sync_attempted_at"),
            "hasSyncedData": len(datasets) > 0,
            "rememberMe": True,
            "hasStoredCredential": bool(enc_pw),
            "hasLivePortalSession": True,
            "loginSyncPending": True,
            "passwordChangedRequired": False,
            "privacyConsentVersion": student.get("privacy_consent_version"),
            "privacyConsentedAt": student.get("privacy_consented_at"),
            "currentPrivacyPolicyVersion": settings.privacy_policy_version,
            "portalThrottledForSeconds": 0,
            "portalThrottleReason": None,
            **policy,
        }

    @app.post("/api/auth/reauth")
    async def reauth(
        body: ReauthRequest,
        request: Request,
        sess: dict[str, Any] = Depends(require_session),
    ):
        """Re-establishes isolated portal sessions immediately via async requests."""
        _reject_demo_portal_action(sess)
        roll = sess["roll_number"]
        token_hash = sess["token_hash"]
        client_ip = _client_ip(request)

        if body.storeCredentialForResync is True and not cipher.configured:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={
                    "code": "encryption_unconfigured",
                    "message": "Server ENCRYPTION_KEY is not configured for credential storage.",
                },
            )

        throttle_rem, _ = await asyncio.to_thread(portal_runtime.get_global_throttle)
        if throttle_rem > 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "code": "portal_throttled",
                    "message": f"The college portal is busy. Please wait {throttle_rem}s.",
                    "retryAfter": throttle_rem,
                },
            )

        allowed, retry_after, _ = await asyncio.to_thread(
            rate_limiter.check_student_allowed, roll, client_ip
        )
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "code": "rate_limited",
                    "message": f"Too many failed attempts. Wait {retry_after}s before retrying.",
                    "retryAfter": retry_after,
                },
            )

        if not portal_runtime.try_begin_login(roll):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "login_in_progress",
                    "message": "Authentication for this roll number is already in progress.",
                },
            )

        portal_sessions: AsyncPortalSessions | PortalSessions | None = None
        try:
            portal_sessions = await _invoke_portal_auth(roll, body.password)
        except Exception as exc:
            raise _map_portal_exception(
                exc, roll=roll, client_ip=client_ip, record_failure=True
            ) from exc
        finally:
            portal_runtime.end_login(roll)

        stored_cred = bool(sess.get("encrypted_password"))
        try:
            await asyncio.to_thread(rate_limiter.reset_student_roll, roll)
            await asyncio.to_thread(live_sessions.put, token_hash, portal_sessions)
            if body.storeCredentialForResync is True:
                enc_pw = cipher.encrypt(body.password)
                await asyncio.to_thread(db.update_session_stored_password, token_hash, enc_pw)
                stored_cred = True
            elif body.storeCredentialForResync is False:
                await asyncio.to_thread(db.update_session_stored_password, token_hash, None)
                stored_cred = False
            else:
                await asyncio.to_thread(db.clear_session_password_invalidated, token_hash)

            # If the prior sync failure was caused by an expired portal session or changed
            # password, allow the student to sync immediately now that they re-authenticated.
            latest_run = await asyncio.to_thread(db.get_latest_sync_run, roll)
            student_cur = await asyncio.to_thread(db.get_student, roll) or {}
            if (
                (latest_run and latest_run.get("errorCode") in ("reauth_required", "password_changed"))
                or student_cur.get("last_sync_status") == "session_expired"
            ):
                await asyncio.to_thread(db.clear_last_failed_sync, roll)

            # Hold password strictly in memory for the immediate post-reauth sync;
            # discarded automatically as soon as that sync finishes.
            ephemeral_sync_passwords.put(token_hash, roll, body.password)
        finally:
            if isinstance(portal_sessions, AsyncPortalSessions) and cipher.configured:
                cookies = portal_sessions.export_cookies()
                if cookies.get("sz1") or cookies.get("sz2"):
                    await portal_sessions.aclose()

        return {
            "ok": True,
            "rollNumber": roll,
            "hasStoredCredential": stored_cred,
            "passwordChangedRequired": False,
        }

    @app.post("/api/auth/logout")
    def logout(request: Request, response: Response):
        request.state.skip_session_roll = True
        raw_token = request.cookies.get(settings.cookie_name)
        if raw_token:
            if is_demo_cookie_token(raw_token):
                demo_sessions.delete(raw_token)
            else:
                th = hash_session_token(raw_token)
                sess = db.get_session(th)
                roll = sess["roll_number"] if sess else None
                ephemeral_sync_passwords.discard(th, roll)
                live_sessions.remove(th, roll_number=roll)
                db.delete_session(th)
        _delete_student_session_cookie(response)
        _delete_csrf_cookie(response)
        return {"ok": True}

    @app.post("/api/auth/logout-all")
    def logout_all_devices(
        request: Request,
        response: Response,
        sess: dict[str, Any] = Depends(require_session),
    ):
        """Revokes every active CampusOS session, stored encrypted password, and portal cookie jar for this student."""
        request.state.skip_session_roll = True
        if sess.get("is_demo"):
            demo_sessions.delete(sess.get("raw_token"))
            _delete_student_session_cookie(response)
            _delete_csrf_cookie(response)
            return {"ok": True, "revokedSessions": 1}

        roll = sess["roll_number"]
        revoked = db.delete_all_sessions_for_student(roll)
        ephemeral_sync_passwords.discard_for_roll(roll)
        live_sessions.clear_memory_for_roll(roll)
        _delete_student_session_cookie(response)
        _delete_csrf_cookie(response)
        return {"ok": True, "revokedSessions": revoked}

    @app.get("/api/auth/me")
    def auth_me(request: Request, response: Response, sess: dict[str, Any] = Depends(require_session)):
        _ensure_csrf_cookie(request, response)
        if sess.get("is_demo"):
            return _demo_auth_payload(sess["demo_session"])
        roll = sess["roll_number"]
        student = db.get_student(roll) or {}
        resolved_dept = db.resolve_department(
            student.get("department_code") or decode_roll_number(roll).dept_code
        )
        decoded = decode_roll_number(
            roll,
            portal_programme=student.get("programme"),
            department_name_override=(resolved_dept or {}).get("name"),
        )
        datasets = db.get_all_datasets(roll)
        throttle_rem, throttle_reason = portal_runtime.get_global_throttle()
        active_stream = portal_runtime.get_active_sync(roll)
        pw_changed_req = bool(sess.get("password_invalidated"))
        sync_snap = build_student_sync_status(
            db,
            roll,
            is_running=active_stream is not None,
            active_run_id=active_stream.run_id if active_stream else None,
            throttle_rem=throttle_rem,
            throttle_reason=throttle_reason,
            manual_cooldown_seconds=settings.effective_manual_sync_cooldown_seconds,
            failed_retry_cooldown_seconds=settings.effective_failed_retry_cooldown_seconds,
            stale_threshold_hours=settings.auto_sync_stale_hours,
            password_changed_required=pw_changed_req,
        )
        return {
            "authenticated": True,
            "isDemo": False,
            "role": "student",
            "rollNumber": roll,
            "name": student.get("full_name") or roll,
            "batch": student.get("batch") or decoded.batch,
            "departmentCode": (resolved_dept or {}).get("code")
            or student.get("department_code")
            or decoded.dept_code,
            "departmentName": (resolved_dept or {}).get("name") or student.get("programme"),
            "programme": (resolved_dept or {}).get("name")
            or student.get("programme")
            or decoded.programme,
            "joiningYear": student.get("joining_year") or decoded.joining_year,
            "currentSemester": student.get("current_semester"),
            "yearOfStudy": student.get("year_of_study"),
            "hasPhoto": bool(student.get("has_photo")),
            "photoUrl": "/api/student/photo" if student.get("has_photo") else None,
            "lastSyncedAt": student.get("last_synced_at"),
            "lastSuccessfulSyncAt": sync_snap["lastSuccessfulSyncAt"],
            "lastSyncStatus": student.get("last_sync_status"),
            "lastSyncError": student.get("last_sync_error"),
            "lastSyncAttemptedAt": student.get("last_sync_attempted_at"),
            "syncOutcome": sync_snap["overallStatus"]
            if sync_snap["overallStatus"] in ("success", "partly_synced", "failed")
            else None,
            "activeSyncRunId": active_stream.run_id if active_stream else None,
            "failedSyncSteps": sync_snap["failedSteps"],
            "hasSyncedData": len(datasets) > 0,
            "rememberMe": True,
            "hasStoredCredential": bool(sess.get("encrypted_password")),
            "hasLivePortalSession": live_sessions.exists(sess["token_hash"], roll_number=roll),
            "loginSyncPending": bool(sess.get("login_sync_pending")),
            "passwordChangedRequired": pw_changed_req,
            "manualSyncCooldownSeconds": sync_snap["manualSyncCooldownSeconds"],
            "manualSyncCooldownUntil": sync_snap["manualSyncCooldownUntil"],
            "failedRetryCooldownSeconds": sync_snap["failedRetryCooldownSeconds"],
            "failedRetryCooldownUntil": sync_snap["failedRetryCooldownUntil"],
            "staleSyncThresholdHours": sync_snap["staleSyncThresholdHours"],
            "staleAfterAt": sync_snap["staleAfterAt"],
            "isDataStale": sync_snap["isDataStale"],
            "privacyConsentVersion": student.get("privacy_consent_version"),
            "privacyConsentedAt": student.get("privacy_consented_at"),
            "currentPrivacyPolicyVersion": settings.privacy_policy_version,
            "portalThrottledForSeconds": throttle_rem,
            "portalThrottleReason": throttle_reason,
        }

    # ------------------------------------------------------------------
    # Direct Async Sync (NO queue, strict 1 sync per student, disconnect-safe SSE)
    # ------------------------------------------------------------------

    def _resolve_sync_password(sess: dict[str, Any]) -> str | None:
        """
        Resolves the password eligible for one recovery login during this sync:
        1. Short-lived in-memory password held from login/reauth for THIS sync, OR
        2. Encrypted password in PostgreSQL ONLY if the student explicitly consented
           and the stored password has not been invalidated.
        """
        token_hash = sess["token_hash"]
        roll = sess["roll_number"]
        in_mem = ephemeral_sync_passwords.get(token_hash, roll)
        if in_mem:
            return in_mem
        if sess.get("password_invalidated"):
            return None
        enc_pw = sess.get("encrypted_password")
        if enc_pw and cipher.configured:
            try:
                decrypted = cipher.decrypt(enc_pw)
            except ValueError:
                return None
            if decrypted:
                return decrypted
        return None

    def _make_portal_relogin_async(sess: dict[str, Any]):
        """Returns a single-portal async recovery callback (re-logs in ONLY the expired portal)."""
        password = _resolve_sync_password(sess)
        if not password:
            return None

        roll = sess["roll_number"]

        async def _relogin_portal(portal: Literal["sz1", "sz2"]) -> Any:
            throttle_rem, _ = await asyncio.to_thread(portal_runtime.get_global_throttle)
            if throttle_rem > 0:
                raise PortalThrottledError(
                    f"The college portal is busy right now. Please wait {throttle_rem}s.",
                    retry_after=throttle_rem,
                    scope="global",
                )
            # If unit tests patched `async_authenticate_portals`, invoke it; otherwise
            # authenticate ONLY the expired portal so the healthy portal stays untouched.
            if async_authenticate_portals is not _REAL_ASYNC_AUTH_PORTALS:
                return await _invoke_portal_auth(roll, password)
            if portal == "sz1":
                return await asyncio.wait_for(
                    async_login_studzone1(
                        roll,
                        password,
                        portal_config=portal_config,
                        connection_cap=portal_runtime.connection_cap,
                    ),
                    timeout=float(settings.portal_login_timeout_seconds),
                )
            return await asyncio.wait_for(
                async_login_studzone2(
                    roll,
                    password,
                    portal_config=portal_config,
                    connection_cap=portal_runtime.connection_cap,
                ),
                timeout=float(settings.portal_login_timeout_seconds),
            )

        return _relogin_portal

    def _make_consented_async_relogin(sess: dict[str, Any]):
        """Returns a full-session async recovery callback for single-step retry endpoints."""
        password = _resolve_sync_password(sess)
        if not password:
            return None

        roll = sess["roll_number"]
        token_hash = sess["token_hash"]

        async def _relogin() -> AsyncPortalSessions | PortalSessions:
            throttle_rem, _ = await asyncio.to_thread(portal_runtime.get_global_throttle)
            if throttle_rem > 0:
                raise PortalThrottledError(
                    f"The college portal is busy right now. Please wait {throttle_rem}s.",
                    retry_after=throttle_rem,
                    scope="global",
                )
            fresh = await _invoke_portal_auth(roll, password)
            await asyncio.to_thread(live_sessions.put, token_hash, fresh)
            return fresh

        return _relogin

    def _make_portal_relogin_sync(sess: dict[str, Any]):
        """Sync counterpart for unit-test sync sessions (re-logs in ONLY the expired portal)."""
        password = _resolve_sync_password(sess)
        if not password:
            return None

        roll = sess["roll_number"]

        def _sync_relogin_portal(portal: Literal["sz1", "sz2"]) -> Any:
            if async_authenticate_portals is not _REAL_ASYNC_AUTH_PORTALS:
                res = asyncio.run(_invoke_portal_auth(roll, password))
                if isinstance(res, PortalSessions):
                    return res
                cookies = res.export_cookies()
                return PortalSessions.from_serialized_cookies(
                    roll_number=roll,
                    cookies=cookies,
                    portal_config=portal_config,
                )
            if portal == "sz1":
                return login_studzone1(roll, password, portal_config=portal_config)
            return login_studzone2(roll, password, portal_config=portal_config)

        return _sync_relogin_portal

    def _make_consented_sync_relogin(sess: dict[str, Any]):
        """Sync counterpart for unit-test sync sessions (only if student consented to storing password)."""
        async_fn = _make_consented_async_relogin(sess)
        if async_fn is None:
            return None

        def _sync_relogin() -> PortalSessions:
            res = asyncio.run(async_fn())
            if isinstance(res, PortalSessions):
                return res
            cookies = res.export_cookies()
            return PortalSessions.from_serialized_cookies(
                roll_number=sess["roll_number"],
                cookies=cookies,
                portal_config=portal_config,
            )

        return _sync_relogin

    async def _persist_rotated_cookies_async(
        token_hash: str, active_sessions: AsyncPortalSessions | PortalSessions
    ) -> None:
        cookies = active_sessions.export_cookies()
        if cookies.get("sz1") or cookies.get("sz2"):
            await asyncio.to_thread(live_sessions.put, token_hash, active_sessions)

    def _persist_rotated_cookies_sync(
        token_hash: str, active_sessions: AsyncPortalSessions | PortalSessions
    ) -> None:
        cookies = active_sessions.export_cookies()
        if cookies.get("sz1") or cookies.get("sz2"):
            live_sessions.put(token_hash, active_sessions)

    def _replay_status_as_sse(snap: dict[str, Any]) -> StreamingResponse:
        async def _gen() -> AsyncIterator[str]:
            yield format_sse(
                "sync_init",
                {
                    "runId": snap.get("runId"),
                    "mode": snap.get("mode") or "full",
                    "targetSteps": [],
                    "steps": snap.get("datasets") or [],
                    "startedAt": snap.get("startedAt") or snap.get("lastSyncedAt"),
                    "replayed": True,
                },
            )
            completed = 0
            total = len(snap.get("datasets") or SYNC_STEPS)
            for ds in snap.get("datasets") or []:
                if ds.get("state") in ("done", "not_published", "error"):
                    completed += 1
                yield format_sse(
                    "step_update",
                    {
                        "runId": snap.get("runId"),
                        "key": ds["key"],
                        "label": ds["label"],
                        "state": ds["state"],
                        "status": ds.get("status"),
                        "message": ds.get("message"),
                        "errorType": ds.get("errorType"),
                        "lastSyncedAt": ds.get("lastSyncedAt"),
                        "preservedCached": bool(ds.get("preservedCached")),
                        "completedCount": completed,
                        "totalCount": total,
                    },
                )
            outcome = snap.get("overallStatus")
            if outcome not in ("success", "partly_synced", "failed"):
                outcome = compute_sync_outcome(len(snap.get("failedSteps") or []), total)
            yield format_sse(
                "sync_complete",
                {
                    "runId": snap.get("runId"),
                    "mode": snap.get("mode") or "full",
                    "syncOutcome": outcome,
                    "lastSyncedAt": snap.get("lastSyncedAt"),
                    "completedCount": snap.get("completedCount") or completed,
                    "totalCount": total,
                    "failedSteps": snap.get("failedSteps") or [],
                    "reauthRequired": bool(snap.get("reauthRequired")),
                    "passwordChangedRequired": bool(snap.get("passwordChangedRequired")),
                    "errorCode": snap.get("errorCode"),
                    "errorMessage": snap.get("errorMessage"),
                    "retryAfter": snap.get("portalThrottledForSeconds") or None,
                    "prunedSimulationsCount": snap.get("prunedSimulationsCount") or 0,
                    "lastSuccessfulSyncAt": snap.get("lastSuccessfulSyncAt"),
                    "manualSyncCooldownSeconds": snap.get("manualSyncCooldownSeconds") or 0,
                    "manualSyncCooldownUntil": snap.get("manualSyncCooldownUntil"),
                    "failedRetryCooldownSeconds": snap.get("failedRetryCooldownSeconds") or 0,
                    "failedRetryCooldownUntil": snap.get("failedRetryCooldownUntil"),
                    "staleSyncThresholdHours": snap.get("staleSyncThresholdHours"),
                    "staleAfterAt": snap.get("staleAfterAt"),
                    "isDataStale": bool(snap.get("isDataStale")),
                    "datasets": snap.get("datasets") or [],
                    "replayed": True,
                },
            )

        return StreamingResponse(
            _gen(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    def _student_sync_status(
        sess: dict[str, Any],
        *,
        is_running: bool = False,
        active_run_id: str | None = None,
        throttle_rem: int = 0,
        throttle_reason: str | None = None,
    ) -> dict[str, Any]:
        return build_student_sync_status(
            db,
            sess["roll_number"],
            is_running=is_running,
            active_run_id=active_run_id,
            throttle_rem=throttle_rem,
            throttle_reason=throttle_reason,
            manual_cooldown_seconds=settings.effective_manual_sync_cooldown_seconds,
            failed_retry_cooldown_seconds=settings.effective_failed_retry_cooldown_seconds,
            stale_threshold_hours=settings.auto_sync_stale_hours,
            password_changed_required=bool(sess.get("password_invalidated")),
        )

    def _spawn_background_sync_task(
        *,
        created_stream: ActiveSyncStream,
        portal_sessions: AsyncPortalSessions | PortalSessions,
        should_close: bool,
        sess: dict[str, Any],
        target_steps_list: list[str] | None,
        lock_ttl: int,
        trigger: Literal["manual", "login", "auto", "retry"],
    ) -> None:
        roll = sess["roll_number"]
        token_hash = sess["token_hash"]

        async def _run_sync_task() -> None:
            hb_stop = asyncio.Event()

            async def _heartbeat_loop() -> None:
                interval = max(1.0, float(settings.sync_heartbeat_interval_seconds))
                while not hb_stop.is_set():
                    try:
                        await asyncio.wait_for(hb_stop.wait(), timeout=interval)
                        break
                    except asyncio.TimeoutError:
                        try:
                            await asyncio.to_thread(
                                portal_runtime.renew_sync,
                                created_stream,
                                ttl_seconds=lock_ttl,
                            )
                        except Exception:
                            pass

            hb_task = asyncio.create_task(_heartbeat_loop())
            try:
                def _on_profile(dept_code: str | None, dept_name: str | None) -> None:
                    sync_content_service.trigger_background_generation(db, dept_code, dept_name)

                def _heartbeat() -> None:
                    try:
                        portal_runtime.renew_sync(created_stream, ttl_seconds=lock_ttl)
                    except Exception:
                        pass

                def _on_invalid_creds() -> None:
                    _handle_stored_password_invalidated(token_hash, roll)

                if isinstance(portal_sessions, AsyncPortalSessions):
                    summary = await asyncio.wait_for(
                        async_execute_full_sync(
                            db,
                            portal_sessions,
                            roll,
                            emit=created_stream.publish,
                            on_profile_ready=_on_profile,
                            on_progress_heartbeat=_heartbeat,
                            target_steps=target_steps_list,
                            portal_relogin_fn=_make_portal_relogin_async(sess),
                            on_invalid_credentials=_on_invalid_creds,
                            on_sessions_rotated=lambda s: _persist_rotated_cookies_async(
                                token_hash, s
                            ),
                            run_id=created_stream.run_id,
                            mode=created_stream.mode,
                            trigger=trigger,
                            step_timeout_seconds=float(settings.sync_step_timeout_seconds),
                            manual_cooldown_seconds=settings.effective_manual_sync_cooldown_seconds,
                            failed_retry_cooldown_seconds=settings.effective_failed_retry_cooldown_seconds,
                            stale_threshold_hours=settings.auto_sync_stale_hours,
                        ),
                        timeout=float(settings.portal_sync_timeout_seconds),
                    )
                else:
                    summary = await asyncio.wait_for(
                        asyncio.to_thread(
                            execute_full_sync,
                            db,
                            portal_sessions,
                            roll,
                            emit=created_stream.publish,
                            on_profile_ready=_on_profile,
                            on_progress_heartbeat=_heartbeat,
                            target_steps=target_steps_list,
                            portal_relogin_fn=_make_portal_relogin_sync(sess),
                            on_invalid_credentials=_on_invalid_creds,
                            on_sessions_rotated=lambda s: _persist_rotated_cookies_sync(
                                token_hash, s
                            ),
                            run_id=created_stream.run_id,
                            mode=created_stream.mode,
                            trigger=trigger,
                            manual_cooldown_seconds=settings.effective_manual_sync_cooldown_seconds,
                            failed_retry_cooldown_seconds=settings.effective_failed_retry_cooldown_seconds,
                            stale_threshold_hours=settings.auto_sync_stale_hours,
                        ),
                        timeout=float(settings.portal_sync_timeout_seconds),
                    )

                if summary.get("errorCode") == "portal_throttled" and summary.get("retryAfter"):
                    await asyncio.to_thread(
                        portal_runtime.set_global_throttle,
                        int(summary["retryAfter"]),
                        summary.get("errorMessage") or "Portal throttled",
                    )
                if summary.get("reauthRequired"):
                    await asyncio.to_thread(
                        live_sessions.remove, token_hash, roll_number=roll
                    )
            except PortalThrottledError as exc:
                wait_s = exc.retry_after
                if exc.scope == "global":
                    wait_s = await asyncio.to_thread(
                        portal_runtime.set_global_throttle, exc.retry_after, str(exc)
                    )
                created_stream.publish(
                    "sync_error",
                    {
                        "runId": created_stream.run_id,
                        "code": "portal_throttled",
                        "message": str(exc),
                        "retryAfter": wait_s,
                    },
                )
            except PortalSessionExpiredError as exc:
                await asyncio.to_thread(live_sessions.remove, token_hash, roll_number=roll)
                created_stream.publish(
                    "sync_error",
                    {
                        "runId": created_stream.run_id,
                        "code": "reauth_required",
                        "message": str(exc)
                        or "Your portal session expired. Sign in again to refresh live data.",
                    },
                )
            except (PortalTimeoutError, asyncio.TimeoutError):
                await asyncio.to_thread(
                    db.set_sync_attempt_status,
                    roll,
                    "portal_unavailable",
                    "The college portal took too long to respond. Showing cached data.",
                    mark_failed=True,
                )
                created_stream.publish(
                    "sync_error",
                    {
                        "runId": created_stream.run_id,
                        "code": "portal_slow",
                        "message": "The college portal is responding too slowly right now. Your cached data remains available.",
                    },
                )
            except PortalConnectionCapError as exc:
                await asyncio.to_thread(
                    db.set_sync_attempt_status,
                    roll,
                    "portal_unavailable",
                    str(exc),
                    mark_failed=True,
                )
                created_stream.publish(
                    "sync_error",
                    {
                        "runId": created_stream.run_id,
                        "code": "portal_busy",
                        "message": str(exc),
                    },
                )
            except Exception:
                logger.exception("Unhandled error during student portal sync")
                await asyncio.to_thread(
                    db.set_sync_attempt_status,
                    roll,
                    "portal_unavailable",
                    "The college portal could not complete this sync. Showing cached data.",
                    mark_failed=True,
                )
                created_stream.publish(
                    "sync_error",
                    {
                        "runId": created_stream.run_id,
                        "code": "portal_unavailable",
                        "message": "The college portal is currently unavailable. Your cached data remains available.",
                    },
                )
            finally:
                hb_stop.set()
                hb_task.cancel()
                try:
                    await hb_task
                except BaseException:
                    pass
                # Always discard the short-lived in-memory password when this sync ends!
                ephemeral_sync_passwords.discard(token_hash, roll)
                if should_close and isinstance(portal_sessions, AsyncPortalSessions):
                    await portal_sessions.aclose()
                await asyncio.to_thread(portal_runtime.finish_sync, created_stream)

        asyncio.create_task(_run_sync_task())

    @app.get("/api/sync/steps")
    def sync_steps(sess: dict[str, Any] = Depends(require_session)):
        _ = sess
        return {"steps": SYNC_STEPS}

    @app.get("/api/sync/status")
    def sync_status_endpoint(sess: dict[str, Any] = Depends(require_session)):
        if sess.get("is_demo"):
            demo: DemoSession = sess["demo_session"]
            synced_at = demo.bundle["syncedAt"]
            return {
                "isRunning": False,
                "runId": None,
                "mode": "full",
                "overallStatus": "success",
                "startedAt": synced_at,
                "finishedAt": synced_at,
                "lastSyncedAt": synced_at,
                "lastSuccessfulSyncAt": synced_at,
                "lastSyncStatus": "ok",
                "errorCode": None,
                "errorMessage": None,
                "reauthRequired": False,
                "passwordChangedRequired": False,
                "manualSyncCooldownSeconds": 0,
                "manualSyncCooldownUntil": None,
                "failedRetryCooldownSeconds": 0,
                "failedRetryCooldownUntil": None,
                "staleSyncThresholdHours": float(settings.auto_sync_stale_hours),
                "staleAfterAt": None,
                "isDataStale": False,
                "portalThrottledForSeconds": 0,
                "portalThrottleReason": None,
                "completedCount": len(SYNC_STEPS),
                "totalCount": len(SYNC_STEPS),
                "failedSteps": [],
                "prunedSimulationsCount": 0,
                "datasets": [
                    {
                        "key": s["key"],
                        "label": s["label"],
                        "state": "done",
                        "status": "ready",
                        "message": None,
                        "errorType": None,
                        "lastSyncedAt": synced_at,
                        "preservedCached": False,
                    }
                    for s in SYNC_STEPS
                ],
            }
        roll = sess["roll_number"]
        portal_runtime.recover_stuck_syncs(on_startup=False)
        active = portal_runtime.get_active_sync(roll)
        throttle_rem, throttle_reason = portal_runtime.get_global_throttle()
        return _student_sync_status(
            sess,
            is_running=active is not None,
            active_run_id=active.run_id if active else None,
            throttle_rem=throttle_rem,
            throttle_reason=throttle_reason,
        )

    @app.post("/api/sync/auto")
    async def sync_auto_background(sess: dict[str, Any] = Depends(require_session)):
        """
        Triggers a non-blocking background full sync ONLY when the student's last
        successful sync is older than `AUTO_SYNC_STALE_HOURS` (default 6 hours).
        Never logs the student out of CampusOS; never retries a changed password.
        """
        if sess.get("is_demo"):
            return {"started": False, "reason": "demo_mode"}

        roll = sess["roll_number"]
        await asyncio.to_thread(portal_runtime.recover_stuck_syncs, on_startup=False)

        active = portal_runtime.get_active_sync(roll)
        if active is not None:
            return {
                "started": False,
                "alreadyRunning": True,
                "runId": active.run_id,
                "reason": "already_running",
            }

        student = await asyncio.to_thread(db.get_student, roll) or {}
        policy = compute_student_sync_policy(
            student,
            manual_cooldown_seconds=settings.effective_manual_sync_cooldown_seconds,
            failed_retry_cooldown_seconds=settings.effective_failed_retry_cooldown_seconds,
            stale_threshold_hours=settings.auto_sync_stale_hours,
        )
        if not policy["isDataStale"]:
            return {"started": False, "reason": "fresh", **policy}

        if sess.get("password_invalidated"):
            return {
                "started": False,
                "reason": "password_changed",
                "reauthRequired": True,
                "passwordChangedRequired": True,
                **policy,
            }

        throttle_rem, throttle_reason = await asyncio.to_thread(
            portal_runtime.get_global_throttle
        )
        if throttle_rem > 0:
            return {
                "started": False,
                "reason": "portal_throttled",
                "retryAfter": throttle_rem,
                "message": throttle_reason,
                **policy,
            }

        lock_ttl = max(30, int(settings.sync_stale_timeout_seconds))
        created_stream, existing_stream = await asyncio.to_thread(
            portal_runtime.try_start_sync, roll, ttl_seconds=lock_ttl, mode="auto"
        )
        if created_stream is None:
            return {
                "started": False,
                "alreadyRunning": True,
                "runId": existing_stream.run_id if existing_stream else None,
                "reason": "already_running",
                **policy,
            }

        try:
            portal_sessions, should_close = await _get_reusable_portal_sessions(sess)
            eff_targets = list(ALL_STEP_KEYS)
            init_steps = await asyncio.to_thread(
                _build_initial_steps_state, db, roll, eff_targets
            )
            await asyncio.to_thread(
                db.create_sync_run,
                run_id=created_stream.run_id,
                roll_number=roll,
                mode="auto",
                worker_id=portal_runtime.worker_id,
                target_steps=eff_targets,
                steps=init_steps,
            )
        except HTTPException as exc:
            await asyncio.to_thread(portal_runtime.finish_sync, created_stream)
            detail = exc.detail if isinstance(exc.detail, dict) else {}
            code = detail.get("code") or "portal_unavailable"
            if code == "password_changed":
                return {
                    "started": False,
                    "reason": "password_changed",
                    "reauthRequired": True,
                    "passwordChangedRequired": True,
                    "message": detail.get("message"),
                    **policy,
                }
            if code == "reauth_required":
                return {
                    "started": False,
                    "reason": "reauth_required",
                    "reauthRequired": True,
                    "message": detail.get("message"),
                    **policy,
                }
            if code == "portal_throttled":
                return {
                    "started": False,
                    "reason": "portal_throttled",
                    "retryAfter": detail.get("retryAfter"),
                    "message": detail.get("message"),
                    **policy,
                }
            return {
                "started": False,
                "reason": code,
                "message": detail.get("message"),
                **policy,
            }
        except Exception:
            await asyncio.to_thread(portal_runtime.finish_sync, created_stream)
            logger.exception("Unhandled error starting background stale-data sync")
            return {
                "started": False,
                "reason": "portal_unavailable",
                "message": "Could not start background sync right now. Showing saved data.",
                **policy,
            }

        _spawn_background_sync_task(
            created_stream=created_stream,
            portal_sessions=portal_sessions,
            should_close=should_close,
            sess=sess,
            target_steps_list=None,
            lock_ttl=lock_ttl,
            trigger="auto",
        )
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content={
                "started": True,
                "runId": created_stream.run_id,
                "mode": "auto",
                **policy,
            },
        )

    @app.get("/api/sync/stream")
    async def sync_stream(
        mode: Literal["full", "retry_failed", "attach"] = "full",
        run_id: str | None = None,
        steps: str | None = None,
        sess: dict[str, Any] = Depends(require_session),
    ):
        _reject_demo_portal_action(sess)
        roll = sess["roll_number"]
        token_hash = sess["token_hash"]

        # 1. Reconnect by run_id (if running OR already finished while browser was disconnected)
        if run_id:
            existing_by_id = portal_runtime.get_stream_by_run_id(roll, run_id)
            if existing_by_id is not None:
                sub_q = existing_by_id.subscribe()

                async def _attached_gen() -> AsyncIterator[str]:
                    try:
                        while True:
                            try:
                                item = await asyncio.wait_for(sub_q.get(), timeout=10.0)
                            except asyncio.TimeoutError:
                                yield ": keep-alive\n\n"
                                if existing_by_id.done:
                                    break
                                continue
                            if item is None:
                                break
                            ev_name, ev_data = item
                            yield format_sse(ev_name, ev_data)
                            if ev_name in ("sync_complete", "sync_error"):
                                break
                    finally:
                        existing_by_id.unsubscribe(sub_q)

                return StreamingResponse(
                    _attached_gen(),
                    media_type="text/event-stream",
                    headers={
                        "Cache-Control": "no-cache, no-transform",
                        "Connection": "keep-alive",
                        "X-Accel-Buffering": "no",
                    },
                )

            await asyncio.to_thread(portal_runtime.recover_stuck_syncs, on_startup=False)
            persisted_run = await asyncio.to_thread(db.get_sync_run, run_id, roll_number=roll)
            if persisted_run is not None and persisted_run["status"] != "running":
                throttle_rem, throttle_reason = await asyncio.to_thread(
                    portal_runtime.get_global_throttle
                )
                snap = await asyncio.to_thread(
                    _student_sync_status,
                    sess,
                    is_running=False,
                    active_run_id=run_id,
                    throttle_rem=throttle_rem,
                    throttle_reason=throttle_reason,
                )
                return _replay_status_as_sse(snap)

        # 2. Attach-only mode: attach to active sync if running, or replay latest finished run without starting new sync
        if mode == "attach":
            active = portal_runtime.get_active_sync(roll)
            if active is None:
                await asyncio.to_thread(portal_runtime.recover_stuck_syncs, on_startup=False)
                throttle_rem, throttle_reason = await asyncio.to_thread(
                    portal_runtime.get_global_throttle
                )
                snap = await asyncio.to_thread(
                    _student_sync_status,
                    sess,
                    is_running=False,
                    throttle_rem=throttle_rem,
                    throttle_reason=throttle_reason,
                )
                return _replay_status_as_sse(snap)

        # Resolve target steps for retry_failed mode
        target_steps_list: list[str] | None = None
        if mode == "retry_failed":
            if steps:
                requested = [s.strip() for s in steps.split(",") if s.strip()]
                invalid = [s for s in requested if s not in STEP_LABEL_MAP]
                if invalid:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail={
                            "code": "invalid_step",
                            "message": f"Unknown sync step(s): {', '.join(invalid)}",
                        },
                    )
                target_steps_list = requested
            else:
                cur_snap = await asyncio.to_thread(_student_sync_status, sess)
                target_steps_list = list(cur_snap["failedSteps"])
            if not target_steps_list:
                throttle_rem, throttle_reason = await asyncio.to_thread(
                    portal_runtime.get_global_throttle
                )
                snap = await asyncio.to_thread(
                    _student_sync_status,
                    sess,
                    is_running=False,
                    throttle_rem=throttle_rem,
                    throttle_reason=throttle_reason,
                )
                return _replay_status_as_sse(snap)

        # 3. Server-enforced sync cooldowns (unless attaching to an already-running sync
        #    or consuming the one-time server-side post-login full-sync flag)
        effective_trigger: Literal["manual", "login", "auto", "retry"] = (
            "retry" if mode == "retry_failed" else "manual"
        )
        will_consume_login_sync = False
        if mode != "attach" and portal_runtime.get_active_sync(roll) is None:
            student_cur = await asyncio.to_thread(db.get_student, roll) or {}
            policy = compute_student_sync_policy(
                student_cur,
                manual_cooldown_seconds=settings.effective_manual_sync_cooldown_seconds,
                failed_retry_cooldown_seconds=settings.effective_failed_retry_cooldown_seconds,
                stale_threshold_hours=settings.auto_sync_stale_hours,
            )
            if mode == "retry_failed":
                if policy["failedRetryCooldownSeconds"] > 0:
                    rem = policy["failedRetryCooldownSeconds"]
                    raise HTTPException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail={
                            "code": "retry_cooldown",
                            "message": f"Failed items can be retried in {_format_cooldown_text(rem)}.",
                            "retryAfter": rem,
                            "cooldownUntil": policy["failedRetryCooldownUntil"],
                        },
                    )
            else:
                if sess.get("login_sync_pending"):
                    will_consume_login_sync = True
                    effective_trigger = "login"
                else:
                    if policy["manualSyncCooldownSeconds"] > 0:
                        rem = policy["manualSyncCooldownSeconds"]
                        raise HTTPException(
                            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                            detail={
                                "code": "sync_cooldown",
                                "message": f"You can run another manual sync in {_format_cooldown_text(rem)}.",
                                "retryAfter": rem,
                                "cooldownUntil": policy["manualSyncCooldownUntil"],
                            },
                        )
                    if policy["failedRetryCooldownSeconds"] > 0:
                        rem = policy["failedRetryCooldownSeconds"]
                        raise HTTPException(
                            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                            detail={
                                "code": "retry_cooldown",
                                "message": f"Please wait {_format_cooldown_text(rem)} before trying to sync again.",
                                "retryAfter": rem,
                                "cooldownUntil": policy["failedRetryCooldownUntil"],
                            },
                        )

        # 4. Start or attach to the single allowed sync for this student
        lock_ttl = max(30, int(settings.sync_stale_timeout_seconds))
        created_stream, existing_stream = await asyncio.to_thread(
            portal_runtime.try_start_sync,
            roll,
            ttl_seconds=lock_ttl,
            mode=mode if mode != "attach" else "full",
        )

        if created_stream is None and existing_stream is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "sync_in_progress",
                    "message": "A portal sync is already in progress for your account.",
                },
            )

        target_stream: ActiveSyncStream = created_stream or existing_stream  # type: ignore[assignment]
        sub_queue = target_stream.subscribe()

        if created_stream is not None:
            try:
                if will_consume_login_sync:
                    consumed = await asyncio.to_thread(
                        db.consume_session_login_sync_pending, token_hash
                    )
                    if not consumed:
                        # Another concurrent request already consumed the login sync bypass;
                        # re-verify manual sync cooldown so it cannot be bypassed twice.
                        effective_trigger = "manual"
                        student_recheck = await asyncio.to_thread(db.get_student, roll) or {}
                        recheck_policy = compute_student_sync_policy(
                            student_recheck,
                            manual_cooldown_seconds=settings.effective_manual_sync_cooldown_seconds,
                            failed_retry_cooldown_seconds=settings.effective_failed_retry_cooldown_seconds,
                            stale_threshold_hours=settings.auto_sync_stale_hours,
                        )
                        if recheck_policy["manualSyncCooldownSeconds"] > 0:
                            rem = recheck_policy["manualSyncCooldownSeconds"]
                            raise HTTPException(
                                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                                detail={
                                    "code": "sync_cooldown",
                                    "message": f"You can run another manual sync in {_format_cooldown_text(rem)}.",
                                    "retryAfter": rem,
                                    "cooldownUntil": recheck_policy["manualSyncCooldownUntil"],
                                },
                            )

                throttle_rem, throttle_reason = await asyncio.to_thread(
                    portal_runtime.get_global_throttle
                )
                if throttle_rem > 0:
                    raise HTTPException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail={
                            "code": "portal_throttled",
                            "message": f"The college portal is busy right now. Please wait {throttle_rem}s.",
                            "retryAfter": throttle_rem,
                            "reason": throttle_reason,
                        },
                    )
                portal_sessions, should_close = await _get_reusable_portal_sessions(sess)
                eff_targets = target_steps_list or list(ALL_STEP_KEYS)
                init_steps = await asyncio.to_thread(
                    _build_initial_steps_state, db, roll, eff_targets
                )
                await asyncio.to_thread(
                    db.create_sync_run,
                    run_id=created_stream.run_id,
                    roll_number=roll,
                    mode=created_stream.mode,
                    worker_id=portal_runtime.worker_id,
                    target_steps=eff_targets,
                    steps=init_steps,
                )
            except Exception:
                target_stream.unsubscribe(sub_queue)
                await asyncio.to_thread(portal_runtime.finish_sync, created_stream)
                raise

            _spawn_background_sync_task(
                created_stream=created_stream,
                portal_sessions=portal_sessions,
                should_close=should_close,
                sess=sess,
                target_steps_list=target_steps_list,
                lock_ttl=lock_ttl,
                trigger=effective_trigger,
            )

        async def _sse_generator() -> AsyncIterator[str]:
            try:
                while True:
                    try:
                        item = await asyncio.wait_for(sub_queue.get(), timeout=10.0)
                    except asyncio.TimeoutError:
                        # Frequent keep-alive comment for reverse proxies (Render / Vercel)
                        yield ": keep-alive\n\n"
                        if target_stream.done:
                            break
                        continue
                    if item is None:
                        break
                    ev_name, ev_data = item
                    yield format_sse(ev_name, ev_data)
                    if ev_name in ("sync_complete", "sync_error"):
                        break
            finally:
                # Browser disconnect ONLY unsubscribes — background sync task keeps running!
                target_stream.unsubscribe(sub_queue)

        return StreamingResponse(
            _sse_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/api/sync/retry-failed")
    async def sync_retry_failed(
        body: RetryFailedRequest | None = None,
        sess: dict[str, Any] = Depends(require_session),
    ):
        """Retries ONLY failed datasets (never re-fetching already-succeeded items)."""
        _reject_demo_portal_action(sess)
        roll = sess["roll_number"]
        token_hash = sess["token_hash"]

        throttle_rem, _ = await asyncio.to_thread(portal_runtime.get_global_throttle)
        if throttle_rem > 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "code": "portal_throttled",
                    "message": f"The college portal is busy right now. Please wait {throttle_rem}s.",
                    "retryAfter": throttle_rem,
                },
            )

        student_cur = await asyncio.to_thread(db.get_student, roll) or {}
        retry_policy = compute_student_sync_policy(
            student_cur,
            manual_cooldown_seconds=settings.effective_manual_sync_cooldown_seconds,
            failed_retry_cooldown_seconds=settings.effective_failed_retry_cooldown_seconds,
            stale_threshold_hours=settings.auto_sync_stale_hours,
        )
        if retry_policy["failedRetryCooldownSeconds"] > 0:
            rem = retry_policy["failedRetryCooldownSeconds"]
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "code": "retry_cooldown",
                    "message": f"Failed items can be retried in {_format_cooldown_text(rem)}.",
                    "retryAfter": rem,
                    "cooldownUntil": retry_policy["failedRetryCooldownUntil"],
                },
            )

        requested = body.steps if body and body.steps else None
        if requested is not None:
            invalid = [s for s in requested if s not in STEP_LABEL_MAP]
            if invalid:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={
                        "code": "invalid_step",
                        "message": f"Unknown sync step(s): {', '.join(invalid)}",
                    },
                )
            target_steps_list = requested
        else:
            cur_snap = await asyncio.to_thread(_student_sync_status, sess)
            target_steps_list = list(cur_snap["failedSteps"])

        if not target_steps_list:
            cur_snap = await asyncio.to_thread(_student_sync_status, sess)
            return {
                "runId": cur_snap.get("runId"),
                "mode": "retry_failed",
                "syncOutcome": cur_snap["overallStatus"]
                if cur_snap["overallStatus"] in ("success", "partly_synced", "failed")
                else "success",
                "lastSyncedAt": cur_snap.get("lastSyncedAt"),
                "completedCount": cur_snap["completedCount"],
                "totalCount": cur_snap["totalCount"],
                "failedSteps": [],
                "reauthRequired": False,
                "passwordChangedRequired": cur_snap["passwordChangedRequired"],
                "datasets": cur_snap["datasets"],
                **retry_policy,
            }

        lock_ttl = max(30, int(settings.sync_stale_timeout_seconds))
        created_stream, _existing = await asyncio.to_thread(
            portal_runtime.try_start_sync, roll, ttl_seconds=lock_ttl, mode="retry_failed"
        )
        if created_stream is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "sync_in_progress",
                    "message": "A portal sync is already in progress for your account.",
                },
            )

        portal_sessions: AsyncPortalSessions | PortalSessions | None = None
        should_close = False
        try:
            portal_sessions, should_close = await _get_reusable_portal_sessions(sess)
            init_steps = await asyncio.to_thread(
                _build_initial_steps_state, db, roll, target_steps_list
            )
            await asyncio.to_thread(
                db.create_sync_run,
                run_id=created_stream.run_id,
                roll_number=roll,
                mode="retry_failed",
                worker_id=portal_runtime.worker_id,
                target_steps=target_steps_list,
                steps=init_steps,
            )

            def _hb() -> None:
                try:
                    portal_runtime.renew_sync(created_stream, ttl_seconds=lock_ttl)
                except Exception:
                    pass

            def _on_invalid_creds() -> None:
                _handle_stored_password_invalidated(token_hash, roll)

            if isinstance(portal_sessions, AsyncPortalSessions):
                summary = await asyncio.wait_for(
                    async_execute_full_sync(
                        db,
                        portal_sessions,
                        roll,
                        emit=created_stream.publish,
                        on_progress_heartbeat=_hb,
                        target_steps=target_steps_list,
                        portal_relogin_fn=_make_portal_relogin_async(sess),
                        on_invalid_credentials=_on_invalid_creds,
                        on_sessions_rotated=lambda s: _persist_rotated_cookies_async(
                            token_hash, s
                        ),
                        run_id=created_stream.run_id,
                        mode="retry_failed",
                        trigger="retry",
                        step_timeout_seconds=float(settings.sync_step_timeout_seconds),
                        manual_cooldown_seconds=settings.effective_manual_sync_cooldown_seconds,
                        failed_retry_cooldown_seconds=settings.effective_failed_retry_cooldown_seconds,
                        stale_threshold_hours=settings.auto_sync_stale_hours,
                    ),
                    timeout=float(settings.portal_sync_timeout_seconds),
                )
            else:
                summary = await asyncio.wait_for(
                    asyncio.to_thread(
                        execute_full_sync,
                        db,
                        portal_sessions,
                        roll,
                        emit=created_stream.publish,
                        on_progress_heartbeat=_hb,
                        target_steps=target_steps_list,
                        portal_relogin_fn=_make_portal_relogin_sync(sess),
                        on_invalid_credentials=_on_invalid_creds,
                        on_sessions_rotated=lambda s: _persist_rotated_cookies_sync(
                            token_hash, s
                        ),
                        run_id=created_stream.run_id,
                        mode="retry_failed",
                        trigger="retry",
                        manual_cooldown_seconds=settings.effective_manual_sync_cooldown_seconds,
                        failed_retry_cooldown_seconds=settings.effective_failed_retry_cooldown_seconds,
                        stale_threshold_hours=settings.auto_sync_stale_hours,
                    ),
                    timeout=float(settings.portal_sync_timeout_seconds),
                )

            if summary.get("reauthRequired"):
                await asyncio.to_thread(live_sessions.remove, token_hash, roll_number=roll)
            return summary
        except HTTPException:
            raise
        except Exception as exc:
            raise _map_portal_exception(exc) from exc
        finally:
            ephemeral_sync_passwords.discard(token_hash, roll)
            if should_close and isinstance(portal_sessions, AsyncPortalSessions):
                await portal_sessions.aclose()
            await asyncio.to_thread(portal_runtime.finish_sync, created_stream)

    @app.get("/api/student/sync-content")
    def get_student_sync_content(sess: dict[str, Any] = Depends(require_session)):
        if sess.get("is_demo"):
            from app.sync_content import BUILTIN_GENERAL_CONTENT

            prof = sess["demo_session"].bundle["profile"]
            return {
                "departmentCode": prof["departmentCode"],
                "departmentName": prof["departmentName"],
                "source": "builtin",
                "cacheStatus": "fallback",
                "content": BUILTIN_GENERAL_CONTENT,
            }
        roll = sess["roll_number"]
        student = db.get_student(roll) or {}
        decoded = decode_roll_number(roll)
        dept_code = student.get("department_code") or decoded.dept_code
        resolved_dept = db.resolve_department(dept_code)
        dept_name = (resolved_dept or {}).get("name") or student.get("programme")
        if not dept_name:
            prof_snap = db.get_dataset(roll, "profile")
            if prof_snap and isinstance(prof_snap.get("data"), dict):
                dept_name = (
                    prof_snap["data"].get("departmentName")
                    or prof_snap["data"].get("programme")
                )
        return sync_content_service.get_content_for_department(
            db,
            (resolved_dept or {}).get("code") or dept_code,
            dept_name,
        )

    @app.post("/api/sync/retry/{step_key}")
    async def sync_retry_step(step_key: str, sess: dict[str, Any] = Depends(require_session)):
        _reject_demo_portal_action(sess)
        roll = sess["roll_number"]
        token_hash = sess["token_hash"]
        throttle_rem, _ = await asyncio.to_thread(portal_runtime.get_global_throttle)
        if throttle_rem > 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "code": "portal_throttled",
                    "message": f"The college portal is busy right now. Please wait {throttle_rem}s.",
                    "retryAfter": throttle_rem,
                },
            )

        student_cur = await asyncio.to_thread(db.get_student, roll) or {}
        retry_policy = compute_student_sync_policy(
            student_cur,
            manual_cooldown_seconds=settings.effective_manual_sync_cooldown_seconds,
            failed_retry_cooldown_seconds=settings.effective_failed_retry_cooldown_seconds,
            stale_threshold_hours=settings.auto_sync_stale_hours,
        )
        if retry_policy["failedRetryCooldownSeconds"] > 0:
            rem = retry_policy["failedRetryCooldownSeconds"]
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "code": "retry_cooldown",
                    "message": f"Failed items can be retried in {_format_cooldown_text(rem)}.",
                    "retryAfter": rem,
                    "cooldownUntil": retry_policy["failedRetryCooldownUntil"],
                },
            )

        # Enforce 1 sync per student (even on single-step retry!)
        created_stream, _existing = await asyncio.to_thread(
            portal_runtime.try_start_sync, roll, ttl_seconds=60, mode="single"
        )
        if created_stream is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "sync_in_progress",
                    "message": "A portal sync is already in progress for your account.",
                },
            )

        portal_sessions: AsyncPortalSessions | PortalSessions | None = None
        should_close = False
        try:
            portal_sessions, should_close = await _get_reusable_portal_sessions(sess)
            on_inv_creds = lambda: _handle_stored_password_invalidated(token_hash, roll)
            if isinstance(portal_sessions, AsyncPortalSessions):
                res = await asyncio.wait_for(
                    async_retry_single_step(
                        db,
                        portal_sessions,
                        roll,
                        step_key,
                        relogin_fn=_make_consented_async_relogin(sess),
                        on_invalid_credentials=on_inv_creds,
                        on_sessions_rotated=lambda s: _persist_rotated_cookies_async(
                            token_hash, s
                        ),
                    ),
                    timeout=float(max(30, settings.sync_step_timeout_seconds)),
                )
            else:
                res = await asyncio.wait_for(
                    asyncio.to_thread(
                        retry_single_step,
                        db,
                        portal_sessions,
                        roll,
                        step_key,
                        relogin_fn=_make_consented_sync_relogin(sess),
                        on_invalid_credentials=on_inv_creds,
                        on_sessions_rotated=lambda s: _persist_rotated_cookies_sync(
                            token_hash, s
                        ),
                    ),
                    timeout=float(max(30, settings.sync_step_timeout_seconds)),
                )

            # Sync latest sync_runs entry so `/api/sync/status` reflects the retried step immediately
            latest = await asyncio.to_thread(db.get_latest_sync_run, roll)
            if latest and latest["status"] != "running":
                upd_steps = dict(latest["steps"] or {})
                upd_steps[step_key] = {
                    "key": step_key,
                    "label": res["label"],
                    "state": res["state"],
                    "status": res["status"],
                    "message": res.get("message"),
                    "errorType": res.get("errorType"),
                    "lastSyncedAt": res.get("lastSyncedAt"),
                    "preservedCached": bool(res.get("preservedCached")),
                    "refreshedInRun": bool(
                        res.get("refreshedInRun", res["state"] == "done" and not res.get("preservedCached"))
                    ),
                }
                new_failed = [
                    k for k in ALL_STEP_KEYS if (upd_steps.get(k) or {}).get("state") == "error"
                ]
                has_session_expired = any(
                    (upd_steps.get(k) or {}).get("state") == "error"
                    and (upd_steps.get(k) or {}).get("errorType") == "session_expired"
                    for k in ALL_STEP_KEYS
                )
                new_outcome = compute_sync_outcome(len(new_failed), len(ALL_STEP_KEYS))
                new_err_code = (
                    None
                    if not new_failed
                    else (
                        "reauth_required"
                        if has_session_expired
                        else (
                            None
                            if latest.get("errorCode") in ("reauth_required", "password_changed")
                            else latest.get("errorCode")
                        )
                    )
                )
                new_err_msg = (
                    None
                    if not new_failed
                    else (
                        latest.get("errorMessage")
                        if has_session_expired
                        else (
                            res.get("message")
                            if latest.get("errorCode") in ("reauth_required", "password_changed")
                            else latest.get("errorMessage")
                        )
                    )
                )
                await asyncio.to_thread(
                    db.finish_sync_run,
                    latest["runId"],
                    status=new_outcome,
                    steps=upd_steps,
                    failed_steps=new_failed,
                    error_code=new_err_code,
                    error_message=new_err_msg,
                    pruned_simulations_count=latest.get("prunedSimulationsCount") or 0,
                )
                if not new_failed and res["state"] != "error":
                    await asyncio.to_thread(
                        db.set_last_synced,
                        roll,
                        sync_status="ok",
                        sync_error=None,
                        mark_successful=True,
                        mark_manual_success=False,
                        clear_failed=True,
                    )
                res["syncOutcome"] = new_outcome
            elif res["state"] != "error":
                await asyncio.to_thread(
                    db.set_last_synced,
                    roll,
                    sync_status="ok",
                    sync_error=None,
                    mark_successful=True,
                    mark_manual_success=False,
                    clear_failed=True,
                )

            student_after = await asyncio.to_thread(db.get_student, roll) or {}
            res.update(
                compute_student_sync_policy(
                    student_after,
                    manual_cooldown_seconds=settings.effective_manual_sync_cooldown_seconds,
                    failed_retry_cooldown_seconds=settings.effective_failed_retry_cooldown_seconds,
                    stale_threshold_hours=settings.auto_sync_stale_hours,
                )
            )
            return res
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "invalid_step", "message": str(exc)},
            ) from exc
        except InvalidCredentialsError as exc:
            await asyncio.to_thread(_handle_stored_password_invalidated, token_hash, roll)
            raise _password_changed_http_exception() from exc
        except PortalSessionExpiredError as exc:
            if getattr(exc, "confirmed", True):
                await asyncio.to_thread(live_sessions.remove, token_hash, roll_number=roll)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "reauth_required", "message": str(exc)},
            ) from exc
        except HTTPException:
            raise
        except Exception as exc:
            raise _map_portal_exception(exc) from exc
        finally:
            ephemeral_sync_passwords.discard(token_hash, roll)
            if should_close and isinstance(portal_sessions, AsyncPortalSessions):
                await portal_sessions.aclose()
            await asyncio.to_thread(portal_runtime.finish_sync, created_stream)

    # ------------------------------------------------------------------
    # Student-scoped read endpoints (ALWAYS serve cached DB data — NEVER hit portal!)
    # ------------------------------------------------------------------

    def _dataset_or_not_published(
        roll: str, key: str, empty_data: Any, default_msg: str
    ) -> dict[str, Any]:
        snap = db.get_dataset(roll, key)
        if not snap:
            return {
                "status": "not_published",
                "data": empty_data,
                "message": default_msg,
            }
        return snap

    def _student_resolved_holidays_and_lwd(roll: str) -> dict[str, Any]:
        student = db.get_student(roll) or {}
        year_of_study = student.get("year_of_study")
        admin_lwd = db.get_admin_last_working_day(year_of_study)
        snap = db.get_dataset(roll, "holidays")
        overrides = db.list_holiday_overrides()

        if not snap or not isinstance(snap.get("data"), dict):
            merged = resolve_holidays([], overrides, include_hidden=False)
            effective_lwd, lwd_source = resolve_last_working_day(None, admin_lwd)
            return {
                "status": "ready" if (merged or effective_lwd) else "not_published",
                "data": {
                    "source": "https://academicschedule.psgtech.ac.in/",
                    "portalProvidesHolidays": False,
                    "portalProvidesLastWorkingDay": False,
                    "portalLastWorkingDay": None,
                    "adminLastWorkingDay": admin_lwd,
                    "lastWorkingDay": effective_lwd,
                    "lastWorkingDaySource": lwd_source,
                    "matchedPlanner": None,
                    "holidays": merged,
                },
                "message": None if effective_lwd else "Yet to be Published",
            }

        data = dict(snap["data"])
        portal_hols = list(data.get("holidays") or [])
        merged = resolve_holidays(portal_hols, overrides, include_hidden=False)
        portal_lwd = data.get("portalLastWorkingDay") or None
        effective_lwd, lwd_source = resolve_last_working_day(portal_lwd, admin_lwd)
        data["holidays"] = merged
        data["portalLastWorkingDay"] = portal_lwd
        data["adminLastWorkingDay"] = admin_lwd
        data["lastWorkingDay"] = effective_lwd
        data["lastWorkingDaySource"] = lwd_source
        return {
            "status": "ready" if (merged or effective_lwd) else snap["status"],
            "data": data,
            "message": snap.get("message"),
            "updatedAt": snap.get("updatedAt"),
        }

    def _student_combined_exams(roll: str) -> list[dict[str, Any]]:
        ca_snap = db.get_dataset(roll, "ca_timetable")
        sem_snap = db.get_dataset(roll, "exam_timetable")
        ca_items = (ca_snap or {}).get("data") or []
        sem_items = (sem_snap or {}).get("data") or []
        combined = list(ca_items) + list(sem_items)
        combined.sort(key=lambda e: (e.get("date", ""), e.get("startTime", "")))
        return combined

    def _filter_valid_simulation_marks(
        marks: list[SimulationMarkModel],
        *,
        att_data: dict[str, Any],
        active_holidays: list[dict[str, Any]],
        exams: list[dict[str, Any]],
        last_working_day: str | None,
    ) -> list[dict[str, Any]]:
        """
        Enforces per-subject lock (from..to and anything earlier; entries start the day after `to`)
        plus weekends, holidays, exam days (CA + semester), and dates after last working day.
        """
        global_up_to = (att_data.get("lastSyncedDate") or "").strip() or None
        course_lock_map: dict[str, str | None] = {}
        for c in att_data.get("courses") or []:
            if not isinstance(c, dict):
                continue
            code = str(c.get("courseCode") or "").strip().upper()
            if code:
                course_lock_map[code] = get_course_lock_date(c, global_up_to)

        exam_dates = {
            str(e.get("date") or "").strip()[:10]
            for e in exams
            if isinstance(e, dict) and e.get("date")
        }

        filtered: list[dict[str, Any]] = []
        for m in marks:
            norm_code = m.courseCode.strip().upper()
            if course_lock_map and norm_code not in course_lock_map:
                continue
            lock_date = course_lock_map.get(norm_code) if course_lock_map else global_up_to
            if lock_date and m.date <= lock_date:
                continue
            if is_date_blocked_for_attendance(m.date, active_holidays):
                continue
            if m.date in exam_dates:
                continue
            if last_working_day and m.date > last_working_day:
                continue
            item = m.model_dump()
            item["courseCode"] = norm_code
            filtered.append(item)
        return filtered

    @app.get("/api/student/profile")
    def get_profile(sess: dict[str, Any] = Depends(require_session)):
        if sess.get("is_demo"):
            demo: DemoSession = sess["demo_session"]
            return {
                "status": "ready",
                "data": copy.deepcopy(demo.bundle["profile"]),
                "updatedAt": demo.bundle["syncedAt"],
            }
        roll = sess["roll_number"]
        student = db.get_student(roll) or {}
        decoded = decode_roll_number(roll)
        resolved_dept = db.resolve_department(student.get("department_code") or decoded.dept_code)
        snap = _dataset_or_not_published(
            roll,
            "profile",
            {
                "rollNumber": roll,
                "name": roll,
                "departmentCode": (resolved_dept or {}).get("code") or decoded.dept_code,
                "departmentName": (resolved_dept or {}).get("name"),
                "programme": (resolved_dept or {}).get("name") or decoded.programme,
                "batch": decoded.batch or "Yet to be Published",
                "joiningYear": decoded.joining_year,
                "yearOfStudy": student.get("year_of_study"),
                "hasPhoto": False,
                "photoUrl": None,
                "groups": [],
            },
            "Profile not yet synced.",
        )
        if resolved_dept and isinstance(snap.get("data"), dict):
            snap["data"]["departmentCode"] = resolved_dept["code"]
            snap["data"]["departmentName"] = resolved_dept["name"]
            snap["data"]["programme"] = resolved_dept["name"]
        if isinstance(snap.get("data"), dict) and snap.get("status") == "ready":
            has_photo = bool(student.get("has_photo"))
            snap["data"]["hasPhoto"] = has_photo
            snap["data"]["photoUrl"] = "/api/student/photo" if has_photo else None
        return snap

    @app.get("/api/student/photo")
    def get_photo(sess: dict[str, Any] = Depends(require_session)):
        if sess.get("is_demo"):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Photo not available.")
        photo = db.get_student_photo(sess["roll_number"])
        if not photo:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Photo not available.")
        photo_bytes, content_type = photo
        return Response(
            content=photo_bytes,
            media_type=content_type,
            headers={
                "Cache-Control": "private, no-store, max-age=0",
                "Vary": "Cookie",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.get("/api/student/attendance")
    def get_attendance(sess: dict[str, Any] = Depends(require_session)):
        if sess.get("is_demo"):
            demo: DemoSession = sess["demo_session"]
            return {
                "status": "ready",
                "data": copy.deepcopy(demo.bundle["attendance"]),
                "updatedAt": demo.bundle["syncedAt"],
            }
        roll = sess["roll_number"]
        snap = db.get_dataset(roll, "attendance")
        if not snap or not is_valid_attendance_snapshot(snap):
            return {
                "status": "not_published",
                "data": {
                    "studentName": "",
                    "rollNumber": roll,
                    "semesterLabel": "Current Semester",
                    "lastSyncedDate": "",
                    "attendanceFrom": None,
                    "hasPerDayRecords": False,
                    "portalUpdating": False,
                    "courses": [],
                },
                "message": "Yet to be Published",
            }
        return snap

    @app.get("/api/student/attendance/bunk")
    def get_attendance_bunk_calculator(
        include_exemptions: bool = True,
        sess: dict[str, Any] = Depends(require_session),
    ):
        if sess.get("is_demo"):
            demo: DemoSession = sess["demo_session"]
            hol_data = demo.bundle["holidays"]
            result = compute_student_bunk_calculator(
                attendance=demo.bundle["attendance"],
                timetable=demo.bundle["timetable"],
                holidays=hol_data.get("holidays") or [],
                exams=demo.bundle["exams"],
                portal_last_working_day=hol_data.get("portalLastWorkingDay"),
                admin_last_working_day=hol_data.get("adminLastWorkingDay"),
                target_percent=75.0,
                exemption_counts_as_attended=include_exemptions,
            )
            return {
                "status": result["status"],
                "data": result,
                "message": result.get("message"),
            }
        roll = sess["roll_number"]
        att_snap = db.get_dataset(roll, "attendance")
        tt_snap = db.get_dataset(roll, "timetable")
        hol_payload = _student_resolved_holidays_and_lwd(roll)
        hol_data = hol_payload["data"]
        exams = _student_combined_exams(roll)

        att_data = att_snap["data"] if (att_snap and is_valid_attendance_snapshot(att_snap)) else None
        tt_data = tt_snap["data"] if (tt_snap and isinstance(tt_snap.get("data"), dict)) else None

        result = compute_student_bunk_calculator(
            attendance=att_data,
            timetable=tt_data,
            holidays=hol_data.get("holidays") or [],
            exams=exams,
            portal_last_working_day=hol_data.get("portalLastWorkingDay"),
            admin_last_working_day=hol_data.get("adminLastWorkingDay"),
            target_percent=75.0,
            exemption_counts_as_attended=include_exemptions,
        )
        return {
            "status": result["status"],
            "data": result,
            "message": result.get("message"),
        }

    @app.get("/api/student/attendance/history")
    def get_attendance_history(sess: dict[str, Any] = Depends(require_session)):
        if sess.get("is_demo"):
            return {"status": "empty", "data": []}
        history = db.get_attendance_history(sess["roll_number"])
        return {
            "status": "ready" if history else "empty",
            "data": history,
        }

    @app.get("/api/student/attendance/simulations")
    def get_attendance_simulations(sess: dict[str, Any] = Depends(require_session)):
        if sess.get("is_demo"):
            demo: DemoSession = sess["demo_session"]
            return {
                "marks": copy.deepcopy(demo.simulations),
                "history": copy.deepcopy(demo.simulation_history),
            }
        roll = sess["roll_number"]
        return {
            "marks": db.get_simulations(roll),
            "history": db.get_simulation_history(roll),
        }

    @app.put("/api/student/attendance/simulations")
    def save_attendance_simulations(
        body: SimulationUpdateRequest,
        sess: dict[str, Any] = Depends(require_session),
    ):
        if sess.get("is_demo"):
            demo: DemoSession = sess["demo_session"]
            hol_data = demo.bundle["holidays"]
            filtered = _filter_valid_simulation_marks(
                body.marks,
                att_data=demo.bundle["attendance"],
                active_holidays=hol_data.get("holidays") or [],
                exams=demo.bundle["exams"],
                last_working_day=hol_data.get("lastWorkingDay"),
            )
            saved = demo.replace_simulations(
                filtered,
                action=body.action,
                detail=body.detail or {"count": len(filtered)},
            )
            return {
                "marks": saved,
                "history": copy.deepcopy(demo.simulation_history),
            }

        roll = sess["roll_number"]
        att_snap = db.get_dataset(roll, "attendance")
        if not is_valid_attendance_snapshot(att_snap):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "predictor_disabled",
                    "message": "Attendance is Yet to be Published. Predictor is disabled.",
                },
            )

        hol_payload = _student_resolved_holidays_and_lwd(roll)
        hol_data = hol_payload["data"]
        active_holidays = hol_data.get("holidays") or []
        exams = _student_combined_exams(roll)
        filtered = _filter_valid_simulation_marks(
            body.marks,
            att_data=att_snap["data"],
            active_holidays=active_holidays,
            exams=exams,
            last_working_day=hol_data.get("lastWorkingDay"),
        )
        saved = db.replace_simulations(
            roll,
            filtered,
            action=body.action,
            detail=body.detail or {"count": len(filtered)},
        )
        return {
            "marks": saved,
            "history": db.get_simulation_history(roll),
        }

    @app.delete("/api/student/attendance/simulations")
    def reset_attendance_simulations(sess: dict[str, Any] = Depends(require_session)):
        if sess.get("is_demo"):
            demo: DemoSession = sess["demo_session"]
            saved = demo.replace_simulations([], action="reset", detail={"count": 0})
            return {
                "marks": saved,
                "history": copy.deepcopy(demo.simulation_history),
            }
        roll = sess["roll_number"]
        saved = db.replace_simulations(roll, [], action="reset", detail={"count": 0})
        return {
            "marks": saved,
            "history": db.get_simulation_history(roll),
        }

    @app.get("/api/student/courses")
    def get_courses(sess: dict[str, Any] = Depends(require_session)):
        if sess.get("is_demo"):
            demo: DemoSession = sess["demo_session"]
            return {
                "status": "ready",
                "data": copy.deepcopy(demo.bundle["courses"]),
                "updatedAt": demo.bundle["syncedAt"],
            }
        return _dataset_or_not_published(
            sess["roll_number"],
            "courses",
            {"totalCredits": 0, "courseCount": 0, "courses": []},
            "Courses not yet published on the portal.",
        )

    @app.post("/api/student/courses/{course_code}/plan/check")
    async def check_course_plan_status(
        course_code: str, sess: dict[str, Any] = Depends(require_session)
    ):
        clean_code = course_code.strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{4,12}", clean_code):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "invalid_course_code", "message": "Invalid course code."},
            )
        if sess.get("is_demo"):
            return {
                "courseCode": clean_code,
                "coursePlanStatus": "missing",
                "hasCoursePlanPdf": False,
            }
        portal_sessions, should_close = await _get_reusable_portal_sessions(sess)
        try:
            if isinstance(portal_sessions, AsyncPortalSessions):
                plan_status = await async_verify_course_plan_pdf(portal_sessions, clean_code)
            else:
                plan_status = await asyncio.to_thread(
                    verify_course_plan_pdf, portal_sessions, clean_code
                )
        finally:
            if should_close and isinstance(portal_sessions, AsyncPortalSessions):
                await portal_sessions.aclose()

        roll = sess["roll_number"]
        snap = await asyncio.to_thread(db.get_dataset, roll, "courses")
        if snap and isinstance(snap.get("data"), dict):
            courses_list = snap["data"].get("courses")
            if isinstance(courses_list, list):
                updated = False
                for course in courses_list:
                    if (
                        isinstance(course, dict)
                        and str(course.get("code") or "").upper() == clean_code
                    ):
                        course["coursePlanStatus"] = plan_status
                        course["hasCoursePlanPdf"] = plan_status == "available"
                        updated = True
                if updated:
                    await asyncio.to_thread(
                        db.save_dataset,
                        roll,
                        "courses",
                        snap["status"],
                        snap["data"],
                        snap.get("message"),
                    )

        return {
            "courseCode": clean_code,
            "coursePlanStatus": plan_status,
            "hasCoursePlanPdf": plan_status == "available",
        }

    @app.get("/api/student/courses/{course_code}/plan")
    async def get_course_plan_pdf(
        course_code: str, sess: dict[str, Any] = Depends(require_session)
    ):
        if sess.get("is_demo"):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Course plan PDFs are unavailable in Demo Mode.",
            )
        portal_sessions, should_close = await _get_reusable_portal_sessions(sess)
        try:
            if isinstance(portal_sessions, AsyncPortalSessions):
                pdf = await async_fetch_course_plan_pdf(portal_sessions, course_code)
            else:
                pdf = await asyncio.to_thread(fetch_course_plan_pdf, portal_sessions, course_code)
        except PortalThrottledError as exc:
            wait_s = await asyncio.to_thread(
                portal_runtime.set_global_throttle, exc.retry_after, str(exc)
            )
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "code": "portal_throttled",
                    "message": f"The college portal is busy. Please wait {wait_s}s.",
                    "retryAfter": wait_s,
                },
            ) from exc
        except InvalidCredentialsError as exc:
            await asyncio.to_thread(
                live_sessions.remove, sess["token_hash"], roll_number=sess["roll_number"]
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={
                    "code": "reauth_required",
                    "message": "Your portal session expired. Sign in again to open this course plan.",
                },
            ) from exc
        except Exception as exc:
            raise _map_portal_exception(exc) from exc
        finally:
            if should_close and isinstance(portal_sessions, AsyncPortalSessions):
                await portal_sessions.aclose()

        if not pdf:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Course plan not yet uploaded.",
            )
        pdf_bytes, ctype = pdf
        safe_code = re.sub(r"[^A-Z0-9_-]", "", course_code.upper()) or "course"
        return Response(
            content=pdf_bytes,
            media_type=ctype,
            headers={
                "Content-Disposition": f'inline; filename="{safe_code}_course_plan.pdf"',
                "Cache-Control": "private, no-store",
            },
        )

    @app.get("/api/student/timetable")
    def get_timetable(sess: dict[str, Any] = Depends(require_session)):
        if sess.get("is_demo"):
            demo: DemoSession = sess["demo_session"]
            return {
                "status": "ready",
                "data": copy.deepcopy(demo.bundle["timetable"]),
                "updatedAt": demo.bundle["syncedAt"],
            }
        return _dataset_or_not_published(
            sess["roll_number"],
            "timetable",
            {"semesterLabel": "Current Semester", "periods": [], "courses": {}, "schedule": []},
            "Yet to be Published",
        )

    @app.get("/api/student/internal-marks")
    def get_internal_marks(sess: dict[str, Any] = Depends(require_session)):
        if sess.get("is_demo"):
            demo: DemoSession = sess["demo_session"]
            return {
                "status": "ready",
                "data": copy.deepcopy(demo.bundle["internal_marks"]),
                "updatedAt": demo.bundle["syncedAt"],
            }
        snap = _dataset_or_not_published(
            sess["roll_number"],
            "internal_marks",
            {
                "semesterLabel": "Current Semester",
                "termKey": None,
                "caPattern": "2ca",
                "courses": [],
            },
            "Yet to be Published",
        )
        data = snap.get("data")
        if isinstance(data, dict):
            term_key = data.get("termKey")
            courses = data.get("courses") or []
            portal_has_t3 = any(
                any(comp.get("key") == "T3" for comp in (c.get("components") or []))
                for c in courses
                if isinstance(c, dict)
            )
            if portal_has_t3:
                data["caPattern"] = "3ca"
            elif term_key:
                data["caPattern"] = db.resolve_ca_pattern_for_term(term_key)
            else:
                data.setdefault("caPattern", "2ca")
        return snap

    @app.get("/api/student/exams")
    def get_exams(sess: dict[str, Any] = Depends(require_session)):
        if sess.get("is_demo"):
            demo: DemoSession = sess["demo_session"]
            return {
                "status": "ready",
                "data": copy.deepcopy(demo.bundle["exams"]),
                "updatedAt": demo.bundle["syncedAt"],
                "message": None,
                "semesterStatus": "ready",
                "semesterMessage": None,
                "caStatus": "ready",
                "caMessage": None,
            }
        roll = sess["roll_number"]
        ca_snap = db.get_dataset(roll, "ca_timetable")
        sem_snap = db.get_dataset(roll, "exam_timetable")
        latest_run = db.get_latest_sync_run(roll)
        run_steps = (latest_run or {}).get("steps") or {}
        sem_step = run_steps.get("exam_timetable") if isinstance(run_steps, dict) else None
        ca_step = run_steps.get("ca_timetable") if isinstance(run_steps, dict) else None

        sem_status = (sem_snap or {}).get("status") or "not_published"
        sem_msg = (sem_snap or {}).get("message")
        if isinstance(sem_step, dict) and sem_step.get("state") == "error":
            sem_status = "error"
            sem_msg = sem_step.get("message") or sem_msg or "Semester exam timetable could not be refreshed."

        ca_status = (ca_snap or {}).get("status") or "not_published"
        ca_msg = (ca_snap or {}).get("message")
        if isinstance(ca_step, dict) and ca_step.get("state") == "error":
            ca_status = "error"
            ca_msg = ca_step.get("message") or ca_msg

        combined = _student_combined_exams(roll)
        updated_at = max(
            [x for x in [(ca_snap or {}).get("updatedAt"), (sem_snap or {}).get("updatedAt")] if x],
            default=None,
        )
        return {
            "status": "ready" if combined else "not_published",
            "data": combined,
            "updatedAt": updated_at,
            "message": None if combined else "Yet to be Published",
            "semesterStatus": sem_status,
            "semesterMessage": sem_msg if sem_status == "error" else ("Yet to be Published" if sem_status == "not_published" else None),
            "caStatus": ca_status,
            "caMessage": ca_msg if ca_status == "error" else ("Yet to be Published" if ca_status == "not_published" else None),
        }

    @app.get("/api/student/seating")
    def get_seating(sess: dict[str, Any] = Depends(require_session)):
        if sess.get("is_demo"):
            demo: DemoSession = sess["demo_session"]
            return {
                "status": "ready",
                "data": copy.deepcopy(demo.bundle["seating"]),
                "updatedAt": demo.bundle["syncedAt"],
            }
        roll = sess["roll_number"]
        snap = _dataset_or_not_published(
            roll,
            "seating",
            [],
            "Yet to be Published",
        )
        latest_run = db.get_latest_sync_run(roll)
        run_steps = (latest_run or {}).get("steps") or {}
        seat_step = run_steps.get("seating") if isinstance(run_steps, dict) else None
        if isinstance(seat_step, dict) and seat_step.get("state") == "error":
            if snap.get("status") != "ready":
                return {
                    **snap,
                    "status": "error",
                    "message": seat_step.get("message") or snap.get("message") or "Exam hall seating could not be refreshed.",
                }
            return {
                **snap,
                "refreshFailed": True,
                "refreshMessage": seat_step.get("message"),
            }
        return snap

    @app.get("/api/student/results")
    def get_results(sess: dict[str, Any] = Depends(require_session)):
        if sess.get("is_demo"):
            demo: DemoSession = sess["demo_session"]
            return {
                "status": "ready",
                "data": copy.deepcopy(demo.bundle["results"]),
                "updatedAt": demo.bundle["syncedAt"],
            }
        roll = sess["roll_number"]
        return _dataset_or_not_published(
            roll,
            "grades",
            {"studentName": "", "rollNumber": roll, "cgpa": None, "totalCredits": 0, "semesters": []},
            "Semester grades are not yet published on the portal.",
        )

    @app.get("/api/student/holidays")
    def get_holidays(sess: dict[str, Any] = Depends(require_session)):
        if sess.get("is_demo"):
            demo: DemoSession = sess["demo_session"]
            return {
                "status": "ready",
                "data": copy.deepcopy(demo.bundle["holidays"]),
                "updatedAt": demo.bundle["syncedAt"],
                "message": None,
            }
        return _student_resolved_holidays_and_lwd(sess["roll_number"])

    # ------------------------------------------------------------------
    # Student-Scoped Events
    # ------------------------------------------------------------------

    @app.get("/api/student/events")
    def get_student_events(sess: dict[str, Any] = Depends(require_session)):
        if sess.get("is_demo"):
            demo: DemoSession = sess["demo_session"]
            evs = copy.deepcopy(demo.bundle["events"])
            return {"status": "ready" if evs else "empty", "data": evs}
        roll = sess["roll_number"]
        events = db.list_events_for_student(roll)
        return {
            "status": "ready" if events else "empty",
            "data": events,
        }

    @app.get("/api/student/events/{event_id}")
    def get_student_event_detail(event_id: int, sess: dict[str, Any] = Depends(require_session)):
        if sess.get("is_demo"):
            demo: DemoSession = sess["demo_session"]
            for ev in demo.bundle["events"]:
                if ev["id"] == event_id:
                    return {"status": "ready", "data": copy.deepcopy(ev)}
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "event_not_found", "message": "Event not found."},
            )
        ev = db.get_event_for_student(sess["roll_number"], event_id)
        if not ev:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "event_not_found", "message": "Event not found."},
            )
        return {"status": "ready", "data": ev}

    @app.get("/api/student/events/{event_id}/poster")
    def get_student_event_poster(event_id: int, sess: dict[str, Any] = Depends(require_session)):
        if sess.get("is_demo"):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "poster_not_found", "message": "Poster not found."},
            )
        roll = sess["roll_number"]
        ev = db.get_event_for_student(roll, event_id)
        if not ev:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "event_not_found", "message": "Event not found."},
            )
        poster = db.get_event_poster_bytes(event_id)
        if not poster:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "poster_not_found", "message": "Poster not found."},
            )
        poster_bytes, ctype = poster
        return Response(
            content=poster_bytes,
            media_type=ctype or "image/jpeg",
            headers={
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    # ------------------------------------------------------------------
    # Settings, Export & Delete My Account / Data
    # ------------------------------------------------------------------

    @app.get("/api/student/settings")
    def get_user_settings_endpoint(sess: dict[str, Any] = Depends(require_session)):
        if sess.get("is_demo"):
            return {"settings": copy.deepcopy(sess["demo_session"].settings)}
        return {"settings": db.get_user_settings(sess["roll_number"])}

    @app.put("/api/student/settings")
    def save_user_settings_endpoint(
        payload: dict[str, Any],
        sess: dict[str, Any] = Depends(require_session),
    ):
        if sess.get("is_demo"):
            demo: DemoSession = sess["demo_session"]
            demo.settings = copy.deepcopy(payload)
            return {"settings": copy.deepcopy(demo.settings)}
        saved = db.save_user_settings(sess["roll_number"], payload)
        return {"settings": saved}

    @app.get("/api/student/export")
    def export_data(sess: dict[str, Any] = Depends(require_session)):
        if sess.get("is_demo"):
            demo: DemoSession = sess["demo_session"]
            exported = {
                "mode": "demo",
                "student": copy.deepcopy(demo.bundle["profile"]),
                "datasets": {
                    k: copy.deepcopy(demo.bundle[k])
                    for k in (
                        "profile",
                        "courses",
                        "timetable",
                        "attendance",
                        "holidays",
                        "exams",
                        "seating",
                        "internal_marks",
                        "results",
                    )
                },
                "simulations": copy.deepcopy(demo.simulations),
                "settings": copy.deepcopy(demo.settings),
            }
            return JSONResponse(
                content=exported,
                headers={
                    "Content-Disposition": 'attachment; filename="campusos_DEMO_export.json"',
                    "Cache-Control": "private, no-store",
                },
            )
        roll = sess["roll_number"]
        exported = db.export_student_data(roll)
        return JSONResponse(
            content=exported,
            headers={
                "Content-Disposition": f'attachment; filename="campusos_{roll}_export.json"',
                "Cache-Control": "private, no-store",
            },
        )

    def _delete_student_account_impl(
        request: Request, response: Response, sess: dict[str, Any]
    ) -> dict[str, bool]:
        request.state.skip_session_roll = True
        if sess.get("is_demo"):
            demo_sessions.delete(sess.get("raw_token"))
            _delete_student_session_cookie(response)
            _delete_csrf_cookie(response)
            return {"deleted": True}
        roll = sess["roll_number"]
        # Execute all database deletions atomically in ONE single transaction
        db.delete_student_data(roll)
        ephemeral_sync_passwords.discard_for_roll(roll)
        live_sessions.clear_memory_for_roll(roll)
        portal_runtime.purge_student(roll, release_db_lock=False)
        _delete_student_session_cookie(response)
        _delete_csrf_cookie(response)
        logger.info("student_account_deleted status=ok")
        return {"deleted": True}

    @app.delete("/api/student/data")
    def delete_my_data(
        request: Request,
        response: Response,
        sess: dict[str, Any] = Depends(require_session),
    ):
        return _delete_student_account_impl(request, response, sess)

    @app.delete("/api/student/account")
    def delete_my_account(
        request: Request,
        response: Response,
        sess: dict[str, Any] = Depends(require_session),
    ):
        return _delete_student_account_impl(request, response, sess)

    return app


app = create_app()
