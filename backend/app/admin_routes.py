"""Admin & Super-Admin FastAPI routes: auth, account lifecycle, departments, terms, events, audit logs."""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from typing import Any, Literal

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
    status,
)
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError

from app.admin_security import (
    dummy_verify_password,
    hash_admin_password,
    needs_rehash,
    normalize_admin_username,
    verify_admin_password,
)
from app.config import Settings
from app.db.database import Database
from app.holidays_service import EFFECT_OPTIONS, VALID_EFFECT_TYPES, resolve_holidays
from app.media import (
    MediaValidationError,
    sanitize_poster_image,
    validate_https_registration_url,
)
from app.rate_limit import FailedLoginRateLimiter
from app.security import (
    generate_session_token,
    hash_session_token,
)

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class AdminLoginRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=64)
    password: str = Field(..., min_length=1, max_length=128)


class ChangePasswordRequest(BaseModel):
    currentPassword: str = Field(..., min_length=1, max_length=128)
    newPassword: str = Field(..., min_length=10, max_length=128)


class CreateAdminUserRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=64)
    displayName: str = Field(..., min_length=1, max_length=100)
    password: str = Field(..., min_length=10, max_length=128)
    role: Literal["admin"] = "admin"


class UpdateAdminStatusRequest(BaseModel):
    isActive: bool


class ResetAdminPasswordRequest(BaseModel):
    newPassword: str = Field(..., min_length=10, max_length=128)


class CreateDepartmentRequest(BaseModel):
    code: str = Field(..., min_length=1, max_length=10)
    name: str = Field(..., min_length=2, max_length=160)


class UpdateDepartmentRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=160)


class MergeDepartmentRequest(BaseModel):
    targetCode: str = Field(..., min_length=1, max_length=20)


class CreateHolidayRequest(BaseModel):
    date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    name: str = Field(..., min_length=2, max_length=120)
    effectType: str = "auto"


class UpdateHolidayRequest(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    effectType: str | None = None
    isHidden: bool = False


class UpdateLastWorkingDayRequest(BaseModel):
    lastWorkingDay: str | None = Field(default=None, max_length=20)


def _parse_bool_form(raw: str | bool) -> bool:
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def _parse_json_list_form(raw: str | None, field_name: str) -> list[Any]:
    if not raw or not raw.strip():
        return []
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "invalid_audience", "message": f"Invalid {field_name} format."},
        ) from exc
    if not isinstance(parsed, list):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "invalid_audience", "message": f"{field_name} must be a list."},
        )
    return parsed


def _safe_unlink(posters_dir: Path, filename: str | None) -> None:
    if not filename:
        return
    try:
        target = (posters_dir / filename).resolve()
        if target.parent == posters_dir.resolve() and target.is_file():
            target.unlink(missing_ok=True)
    except OSError:
        pass


def build_admin_router(
    *,
    settings: Settings,
    db: Database,
    client_ip_fn,
    rate_limiter: FailedLoginRateLimiter,
    ensure_csrf_cookie_fn=None,
    system_health_fn=None,
    is_demo_request_fn=None,
) -> APIRouter:
    router = APIRouter(prefix="/api/admin", tags=["admin"])
    posters_dir = settings.resolved_posters_dir()

    samesite = settings.cookie_samesite.lower()
    if samesite not in ("lax", "strict", "none"):
        samesite = "lax"

    def _reject_if_demo_session(request: Request) -> None:
        if is_demo_request_fn and is_demo_request_fn(request):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "demo_forbidden",
                    "message": "Demo accounts cannot access admin pages.",
                },
            )

    def require_admin(request: Request) -> dict[str, Any]:
        _reject_if_demo_session(request)
        raw_token = request.cookies.get(settings.admin_cookie_name)
        if not raw_token:
            student_token = request.cookies.get(settings.cookie_name)
            if student_token and db.get_session(hash_session_token(student_token)):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"code": "forbidden", "message": "Admin privileges required."},
                )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "admin_unauthenticated", "message": "Admin sign-in required."},
            )
        token_hash = hash_session_token(raw_token)
        sess = db.get_admin_session(token_hash)
        if not sess:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "admin_session_expired", "message": "Admin session expired."},
            )
        if sess["role"] not in ("admin", "super_admin"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "forbidden", "message": "Admin privileges required."},
            )
        return sess

    def require_super_admin(admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
        if admin["role"] != "super_admin":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "super_admin_required", "message": "Super admin privileges required."},
            )
        return admin

    def _validate_and_normalize_event_fields(
        *,
        title: str,
        description: str,
        event_date: str,
        event_time: str,
        venue: str | None,
        registration_url: str | None,
        open_to_all: bool,
        raw_departments: list[Any],
        raw_years: list[Any],
    ) -> dict[str, Any]:
        clean_title = " ".join(title.split()).strip()
        clean_desc = description.strip()
        clean_venue = " ".join((venue or "").split()).strip() or None

        if len(clean_title) < 2 or len(clean_title) > 160:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "invalid_title", "message": "Title must be 2–160 characters."},
            )
        if len(clean_desc) < 1 or len(clean_desc) > 4000:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "invalid_description", "message": "Description is required (max 4000 chars)."},
            )
        if not DATE_RE.fullmatch(event_date.strip()):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "invalid_date", "message": "Date must be YYYY-MM-DD."},
            )
        if not TIME_RE.fullmatch(event_time.strip()):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "invalid_time", "message": "Time must be HH:MM (24-hour)."},
            )
        if clean_venue and len(clean_venue) > 200:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "invalid_venue", "message": "Venue must be at most 200 characters."},
            )

        try:
            clean_url = validate_https_registration_url(registration_url)
        except MediaValidationError as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail={"code": "invalid_registration_url", "message": str(exc)},
            ) from exc

        norm_depts: list[str] = []
        norm_years: list[int] = []
        if not open_to_all:
            seen_d: set[str] = set()
            for d in raw_departments:
                code = str(d).strip().upper()
                if not code:
                    continue
                resolved = db.resolve_department(code)
                if not resolved:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail={"code": "unknown_department", "message": f"Unknown department code: {code}"},
                    )
                if resolved["code"] not in seen_d:
                    seen_d.add(resolved["code"])
                    norm_depts.append(resolved["code"])

            seen_y: set[int] = set()
            for y in raw_years:
                try:
                    yi = int(y)
                except (TypeError, ValueError) as exc:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail={"code": "invalid_year", "message": "Years must be integers 1, 2, 3, or 4."},
                    ) from exc
                if yi not in (1, 2, 3, 4):
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail={"code": "invalid_year", "message": "Years must be 1, 2, 3, or 4."},
                    )
                if yi not in seen_y:
                    seen_y.add(yi)
                    norm_years.append(yi)

            norm_depts.sort()
            norm_years.sort()
            if not norm_depts and not norm_years:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={
                        "code": "empty_audience",
                        "message": "Select Open to all, or at least one department or year.",
                    },
                )

        return {
            "title": clean_title,
            "description": clean_desc,
            "event_date": event_date.strip(),
            "event_time": event_time.strip(),
            "venue": clean_venue,
            "registration_url": clean_url,
            "open_to_all": open_to_all,
            "departments": norm_depts,
            "years": norm_years,
        }

    # ------------------------------------------------------------------
    # Admin Auth (Argon2id, failed-only rate limiting, no public signup)
    # ------------------------------------------------------------------

    @router.post("/auth/login")
    def admin_login(body: AdminLoginRequest, request: Request, response: Response):
        _reject_if_demo_session(request)
        ip = client_ip_fn(request)
        raw_user = body.username.strip().lower()

        allowed, retry_after, _scope = rate_limiter.check_admin_allowed(raw_user, ip)
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "code": "rate_limited",
                    "message": f"Too many failed login attempts. Try again in {retry_after}s.",
                    "retryAfter": retry_after,
                },
            )

        record = db.get_admin_auth_record(raw_user)
        if not record:
            dummy_verify_password(body.password)
            rate_limiter.record_admin_failure(raw_user, ip)
            db.add_audit_log(
                actor_id=None,
                actor_username=raw_user[:64] or "unknown",
                actor_role="anonymous",
                action="admin.login_failed",
                entity_type="admin_session",
                details={"reason": "invalid_credentials"},
                ip_address=ip,
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "invalid_credentials", "message": "Invalid username or password."},
            )

        if not record["is_active"]:
            dummy_verify_password(body.password)
            rate_limiter.record_admin_failure(raw_user, ip)
            db.add_audit_log(
                actor_id=record["id"],
                actor_username=record["username"],
                actor_role=record["role"],
                action="admin.login_blocked_disabled",
                entity_type="admin_user",
                entity_id=str(record["id"]),
                details={},
                ip_address=ip,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "account_disabled", "message": "This admin account has been disabled."},
            )

        if not verify_admin_password(record["password_hash"], body.password):
            rate_limiter.record_admin_failure(raw_user, ip)
            db.add_audit_log(
                actor_id=record["id"],
                actor_username=record["username"],
                actor_role=record["role"],
                action="admin.login_failed",
                entity_type="admin_session",
                entity_id=str(record["id"]),
                details={"reason": "invalid_credentials"},
                ip_address=ip,
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "invalid_credentials", "message": "Invalid username or password."},
            )

        # Success: clear failed attempts for this username (IP bucket was never incremented)
        rate_limiter.reset_admin_user(raw_user)
        if needs_rehash(record["password_hash"]):
            db.set_admin_password(
                record["id"],
                hash_admin_password(body.password),
                revoke_sessions=False,
            )
        db.touch_admin_last_login(record["id"])

        raw_token = generate_session_token()
        token_hash = hash_session_token(raw_token)
        ttl_seconds = settings.admin_session_ttl_hours * 3600
        expires_at = db.create_admin_session(token_hash, record["id"], ttl_seconds)

        response.set_cookie(
            key=settings.admin_cookie_name,
            value=raw_token,
            httponly=True,
            secure=settings.cookie_secure,
            samesite=samesite,
            path="/",
            max_age=ttl_seconds,
        )
        if ensure_csrf_cookie_fn:
            ensure_csrf_cookie_fn(request, response)

        db.add_audit_log(
            actor_id=record["id"],
            actor_username=record["username"],
            actor_role=record["role"],
            action="admin.login",
            entity_type="admin_session",
            entity_id=str(record["id"]),
            details={},
            ip_address=ip,
        )

        return {
            "authenticated": True,
            "id": record["id"],
            "username": record["username"],
            "displayName": record["display_name"],
            "role": record["role"],
            "expiresAt": expires_at,
        }

    @router.post("/auth/logout")
    def admin_logout(request: Request, response: Response):
        raw_token = request.cookies.get(settings.admin_cookie_name)
        if raw_token:
            th = hash_session_token(raw_token)
            sess = db.get_admin_session(th)
            db.delete_admin_session(th)
            if sess:
                db.add_audit_log(
                    actor_id=sess["id"],
                    actor_username=sess["username"],
                    actor_role=sess["role"],
                    action="admin.logout",
                    entity_type="admin_session",
                    entity_id=str(sess["id"]),
                    details={},
                    ip_address=client_ip_fn(request),
                )
        response.delete_cookie(
            key=settings.admin_cookie_name,
            path="/",
            httponly=True,
            secure=settings.cookie_secure,
            samesite=samesite,
        )
        return {"ok": True}

    @router.get("/auth/me")
    def admin_me(request: Request, response: Response, admin: dict[str, Any] = Depends(require_admin)):
        if ensure_csrf_cookie_fn:
            ensure_csrf_cookie_fn(request, response)
        return {
            "authenticated": True,
            "id": admin["id"],
            "username": admin["username"],
            "displayName": admin["displayName"],
            "role": admin["role"],
            "expiresAt": admin["expiresAt"],
        }

    @router.post("/auth/change-password")
    def admin_change_password(
        body: ChangePasswordRequest,
        request: Request,
        admin: dict[str, Any] = Depends(require_admin),
    ):
        record = db.get_admin_auth_record(admin["username"])
        if not record or not verify_admin_password(record["password_hash"], body.currentPassword):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "invalid_password", "message": "Current password is incorrect."},
            )
        try:
            new_hash = hash_admin_password(body.newPassword)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "weak_password", "message": str(exc)},
            ) from exc
        db.set_admin_password(
            admin["id"],
            new_hash,
            revoke_sessions=True,
            keep_token_hash=admin["tokenHash"],
        )
        db.add_audit_log(
            actor_id=admin["id"],
            actor_username=admin["username"],
            actor_role=admin["role"],
            action="admin.change_password",
            entity_type="admin_user",
            entity_id=str(admin["id"]),
            details={},
            ip_address=client_ip_fn(request),
        )
        return {"ok": True}

    # ------------------------------------------------------------------
    # Super-Admin Account Management & System Health
    # ------------------------------------------------------------------

    @router.get("/system-health")
    def admin_system_health(super_admin: dict[str, Any] = Depends(require_super_admin)):
        _ = super_admin
        if system_health_fn:
            return system_health_fn()
        return {"status": "ok"}

    @router.get("/users")
    def list_admins(super_admin: dict[str, Any] = Depends(require_super_admin)):
        return {"users": db.list_admin_users()}

    @router.post("/users", status_code=status.HTTP_201_CREATED)
    def create_admin(
        body: CreateAdminUserRequest,
        request: Request,
        super_admin: dict[str, Any] = Depends(require_super_admin),
    ):
        try:
            username = normalize_admin_username(body.username)
            pw_hash = hash_admin_password(body.password)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "validation_error", "message": str(exc)},
            ) from exc

        try:
            created = db.create_admin_user(
                username=username,
                display_name=body.displayName.strip(),
                role="admin",
                password_hash=pw_hash,
                created_by=super_admin["id"],
            )
        except IntegrityError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "username_exists", "message": "Username is already in use."},
            ) from exc

        db.add_audit_log(
            actor_id=super_admin["id"],
            actor_username=super_admin["username"],
            actor_role=super_admin["role"],
            action="admin.create",
            entity_type="admin_user",
            entity_id=str(created["id"]),
            details={"username": created["username"], "role": created["role"]},
            ip_address=client_ip_fn(request),
        )
        return {"user": created}

    @router.patch("/users/{admin_id}/status")
    def update_admin_status(
        admin_id: int,
        body: UpdateAdminStatusRequest,
        request: Request,
        super_admin: dict[str, Any] = Depends(require_super_admin),
    ):
        if admin_id == super_admin["id"] and not body.isActive:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "cannot_disable_self", "message": "You cannot disable your own account."},
            )
        target = db.get_admin_by_id(admin_id)
        if not target:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Admin user not found.")
        updated = db.set_admin_active(admin_id, body.isActive)
        db.add_audit_log(
            actor_id=super_admin["id"],
            actor_username=super_admin["username"],
            actor_role=super_admin["role"],
            action="admin.enable" if body.isActive else "admin.disable",
            entity_type="admin_user",
            entity_id=str(admin_id),
            details={"targetUsername": target["username"], "isActive": body.isActive},
            ip_address=client_ip_fn(request),
        )
        return {"user": updated}

    @router.post("/users/{admin_id}/reset-password")
    def reset_admin_password(
        admin_id: int,
        body: ResetAdminPasswordRequest,
        request: Request,
        super_admin: dict[str, Any] = Depends(require_super_admin),
    ):
        target = db.get_admin_by_id(admin_id)
        if not target:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Admin user not found.")
        try:
            new_hash = hash_admin_password(body.newPassword)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "weak_password", "message": str(exc)},
            ) from exc

        db.set_admin_password(admin_id, new_hash, revoke_sessions=True)
        db.add_audit_log(
            actor_id=super_admin["id"],
            actor_username=super_admin["username"],
            actor_role=super_admin["role"],
            action="admin.reset_password",
            entity_type="admin_user",
            entity_id=str(admin_id),
            details={"targetUsername": target["username"]},
            ip_address=client_ip_fn(request),
        )
        return {"ok": True}

    # ------------------------------------------------------------------
    # Departments (Read & Add for Admin; Correct & Merge for Super Admin)
    # ------------------------------------------------------------------

    @router.get("/departments")
    def admin_list_departments(admin: dict[str, Any] = Depends(require_admin)):
        return {"departments": db.list_departments(include_merged=False)}

    @router.post("/departments", status_code=status.HTTP_201_CREATED)
    def admin_create_department(
        body: CreateDepartmentRequest,
        request: Request,
        admin: dict[str, Any] = Depends(require_admin),
    ):
        try:
            created = db.create_department(body.code, body.name)
        except FileExistsError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "department_exists", "message": str(exc)},
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "invalid_department", "message": str(exc)},
            ) from exc

        db.add_audit_log(
            actor_id=admin["id"],
            actor_username=admin["username"],
            actor_role=admin["role"],
            action="department.create",
            entity_type="department",
            entity_id=created["code"],
            details={"name": created["name"]},
            ip_address=client_ip_fn(request),
        )
        return {"department": created}

    @router.patch("/departments/{code}")
    def admin_update_department(
        code: str,
        body: UpdateDepartmentRequest,
        request: Request,
        super_admin: dict[str, Any] = Depends(require_super_admin),
    ):
        try:
            updated = db.update_department_name(code, body.name)
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

        db.add_audit_log(
            actor_id=super_admin["id"],
            actor_username=super_admin["username"],
            actor_role=super_admin["role"],
            action="department.update",
            entity_type="department",
            entity_id=updated["code"],
            details={"name": updated["name"]},
            ip_address=client_ip_fn(request),
        )
        return {"department": updated}

    @router.post("/departments/{code}/merge")
    def admin_merge_department(
        code: str,
        body: MergeDepartmentRequest,
        request: Request,
        super_admin: dict[str, Any] = Depends(require_super_admin),
    ):
        try:
            merged = db.merge_department(code, body.targetCode)
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

        db.add_audit_log(
            actor_id=super_admin["id"],
            actor_username=super_admin["username"],
            actor_role=super_admin["role"],
            action="department.merge",
            entity_type="department",
            entity_id=code.strip().upper(),
            details={"sourceCode": code.strip().upper(), "targetCode": merged["code"]},
            ip_address=client_ip_fn(request),
        )
        return {"department": merged}

    # ------------------------------------------------------------------
    # Events (CRUD + EXIF-stripped poster upload & preview)
    # ------------------------------------------------------------------

    @router.get("/events")
    def admin_list_events(admin: dict[str, Any] = Depends(require_admin)):
        return {"events": db.list_all_events()}

    @router.get("/events/{event_id}")
    def admin_get_event(event_id: int, admin: dict[str, Any] = Depends(require_admin)):
        ev = db.get_event(event_id, for_admin=True)
        if not ev:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found.")
        return {"event": ev}

    @router.post("/events", status_code=status.HTTP_201_CREATED)
    async def admin_create_event(
        request: Request,
        title: str = Form(...),
        description: str = Form(...),
        eventDate: str = Form(...),
        eventTime: str = Form(...),
        venue: str | None = Form(None),
        registrationUrl: str | None = Form(None),
        openToAll: str = Form("true"),
        departments: str = Form("[]"),
        years: str = Form("[]"),
        poster: UploadFile | None = File(None),
        admin: dict[str, Any] = Depends(require_admin),
    ):
        fields = _validate_and_normalize_event_fields(
            title=title,
            description=description,
            event_date=eventDate,
            event_time=eventTime,
            venue=venue,
            registration_url=registrationUrl,
            open_to_all=_parse_bool_form(openToAll),
            raw_departments=_parse_json_list_form(departments, "departments"),
            raw_years=_parse_json_list_form(years, "years"),
        )

        poster_filename: str | None = None
        poster_ctype: str | None = None
        if poster is not None and poster.filename:
            raw = await poster.read(settings.poster_max_bytes + 1)
            try:
                clean_bytes, ctype, ext = sanitize_poster_image(
                    raw, max_bytes=settings.poster_max_bytes
                )
            except MediaValidationError as exc:
                raise HTTPException(
                    status_code=exc.status_code,
                    detail={"code": "invalid_poster", "message": str(exc)},
                ) from exc
            poster_filename = f"{uuid.uuid4().hex}{ext}"
            poster_ctype = ctype
            (posters_dir / poster_filename).write_bytes(clean_bytes)

        created = db.create_event(
            title=fields["title"],
            description=fields["description"],
            event_date=fields["event_date"],
            event_time=fields["event_time"],
            venue=fields["venue"],
            registration_url=fields["registration_url"],
            poster_filename=poster_filename,
            poster_content_type=poster_ctype,
            open_to_all=fields["open_to_all"],
            departments=fields["departments"],
            years=fields["years"],
            actor_id=admin["id"],
        )
        db.add_audit_log(
            actor_id=admin["id"],
            actor_username=admin["username"],
            actor_role=admin["role"],
            action="event.create",
            entity_type="event",
            entity_id=str(created["id"]),
            details={
                "title": created["title"],
                "eventDate": created["eventDate"],
                "openToAll": created["openToAll"],
                "departments": created["departments"],
                "years": created["years"],
            },
            ip_address=client_ip_fn(request),
        )
        return {"event": created}

    @router.put("/events/{event_id}")
    async def admin_update_event(
        event_id: int,
        request: Request,
        title: str = Form(...),
        description: str = Form(...),
        eventDate: str = Form(...),
        eventTime: str = Form(...),
        venue: str | None = Form(None),
        registrationUrl: str | None = Form(None),
        openToAll: str = Form("true"),
        departments: str = Form("[]"),
        years: str = Form("[]"),
        removePoster: str = Form("false"),
        poster: UploadFile | None = File(None),
        admin: dict[str, Any] = Depends(require_admin),
    ):
        existing = db.get_event(event_id, for_admin=True)
        if not existing:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found.")

        fields = _validate_and_normalize_event_fields(
            title=title,
            description=description,
            event_date=eventDate,
            event_time=eventTime,
            venue=venue,
            registration_url=registrationUrl,
            open_to_all=_parse_bool_form(openToAll),
            raw_departments=_parse_json_list_form(departments, "departments"),
            raw_years=_parse_json_list_form(years, "years"),
        )

        old_filename = existing.get("posterFilename")
        poster_filename = old_filename
        poster_ctype = existing.get("posterContentType")
        should_remove = _parse_bool_form(removePoster)
        replaced_file = False

        if poster is not None and poster.filename:
            raw = await poster.read(settings.poster_max_bytes + 1)
            try:
                clean_bytes, ctype, ext = sanitize_poster_image(
                    raw, max_bytes=settings.poster_max_bytes
                )
            except MediaValidationError as exc:
                raise HTTPException(
                    status_code=exc.status_code,
                    detail={"code": "invalid_poster", "message": str(exc)},
                ) from exc
            poster_filename = f"{uuid.uuid4().hex}{ext}"
            poster_ctype = ctype
            (posters_dir / poster_filename).write_bytes(clean_bytes)
            replaced_file = True
        elif should_remove:
            poster_filename = None
            poster_ctype = None

        updated = db.update_event(
            event_id,
            title=fields["title"],
            description=fields["description"],
            event_date=fields["event_date"],
            event_time=fields["event_time"],
            venue=fields["venue"],
            registration_url=fields["registration_url"],
            poster_filename=poster_filename,
            poster_content_type=poster_ctype,
            open_to_all=fields["open_to_all"],
            departments=fields["departments"],
            years=fields["years"],
            actor_id=admin["id"],
        )
        if not updated:
            if replaced_file:
                _safe_unlink(posters_dir, poster_filename)
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found.")

        if (replaced_file or should_remove) and old_filename and old_filename != poster_filename:
            _safe_unlink(posters_dir, old_filename)

        db.add_audit_log(
            actor_id=admin["id"],
            actor_username=admin["username"],
            actor_role=admin["role"],
            action="event.update",
            entity_type="event",
            entity_id=str(event_id),
            details={
                "title": updated["title"],
                "eventDate": updated["eventDate"],
                "openToAll": updated["openToAll"],
                "departments": updated["departments"],
                "years": updated["years"],
            },
            ip_address=client_ip_fn(request),
        )
        return {"event": updated}

    @router.delete("/events/{event_id}")
    def admin_delete_event(
        event_id: int,
        request: Request,
        admin: dict[str, Any] = Depends(require_admin),
    ):
        deleted = db.delete_event(event_id)
        if not deleted:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found.")
        _safe_unlink(posters_dir, deleted.get("posterFilename"))
        db.add_audit_log(
            actor_id=admin["id"],
            actor_username=admin["username"],
            actor_role=admin["role"],
            action="event.delete",
            entity_type="event",
            entity_id=str(event_id),
            details={"title": deleted["title"]},
            ip_address=client_ip_fn(request),
        )
        return {"deleted": True}

    @router.get("/events/{event_id}/poster")
    def admin_get_event_poster(event_id: int, admin: dict[str, Any] = Depends(require_admin)):
        meta = db.get_event_poster_meta(event_id)
        if not meta or not meta[1]:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Poster not found.")
        _, filename, ctype = meta
        target = (posters_dir / filename).resolve()
        if target.parent != posters_dir.resolve() or not target.is_file():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Poster not found.")
        return Response(
            content=target.read_bytes(),
            media_type=ctype or "image/jpeg",
            headers={
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    # ------------------------------------------------------------------
    # Holidays
    # ------------------------------------------------------------------

    @router.get("/holidays")
    def admin_list_holidays(admin: dict[str, Any] = Depends(require_admin)):
        portal_holidays = db.get_latest_portal_holidays()
        overrides = db.list_holiday_overrides()
        merged = resolve_holidays(portal_holidays, overrides, include_hidden=True)
        return {"holidays": merged, "effectOptions": EFFECT_OPTIONS}

    @router.post("/holidays", status_code=status.HTTP_201_CREATED)
    def admin_create_holiday(
        body: CreateHolidayRequest,
        request: Request,
        admin: dict[str, Any] = Depends(require_admin),
    ):
        clean_name = " ".join(body.name.split()).strip()
        if len(clean_name) < 2:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "invalid_holiday", "message": "Holiday name must be at least 2 characters."},
            )
        eff = (body.effectType or "auto").strip().lower()
        if eff != "auto" and eff not in VALID_EFFECT_TYPES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "invalid_effect", "message": f"Unsupported effect type: {eff}"},
            )
        saved = db.upsert_holiday_override(
            date_iso=body.date,
            name=clean_name,
            effect_type=eff,
            is_hidden=False,
            actor_id=admin["id"],
        )
        db.add_audit_log(
            actor_id=admin["id"],
            actor_username=admin["username"],
            actor_role=admin["role"],
            action="holiday.upsert",
            entity_type="holiday",
            entity_id=body.date,
            details={"name": clean_name, "effectType": eff, "isHidden": False},
            ip_address=client_ip_fn(request),
        )
        return {"holiday": saved}

    @router.put("/holidays/{date_iso}")
    def admin_update_holiday(
        date_iso: str,
        body: UpdateHolidayRequest,
        request: Request,
        admin: dict[str, Any] = Depends(require_admin),
    ):
        if not DATE_RE.fullmatch(date_iso):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "invalid_date", "message": "Date must be YYYY-MM-DD."},
            )
        clean_name = " ".join((body.name or "").split()).strip() or None
        eff = (body.effectType or "auto").strip().lower() if body.effectType is not None else None
        if eff is not None and eff != "auto" and eff not in VALID_EFFECT_TYPES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "invalid_effect", "message": f"Unsupported effect type: {eff}"},
            )
        saved = db.upsert_holiday_override(
            date_iso=date_iso,
            name=clean_name,
            effect_type=eff,
            is_hidden=body.isHidden,
            actor_id=admin["id"],
        )
        action_name = "holiday.hide" if body.isHidden else "holiday.update"
        db.add_audit_log(
            actor_id=admin["id"],
            actor_username=admin["username"],
            actor_role=admin["role"],
            action=action_name,
            entity_type="holiday",
            entity_id=date_iso,
            details={"name": clean_name, "effectType": eff, "isHidden": body.isHidden},
            ip_address=client_ip_fn(request),
        )
        return {"holiday": saved}

    @router.delete("/holidays/{date_iso}")
    def admin_delete_holiday(
        date_iso: str,
        request: Request,
        admin: dict[str, Any] = Depends(require_admin),
    ):
        if not DATE_RE.fullmatch(date_iso):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "invalid_date", "message": "Date must be YYYY-MM-DD."},
            )
        removed = db.delete_holiday_override(date_iso)
        if not removed:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Holiday override not found.")
        db.add_audit_log(
            actor_id=admin["id"],
            actor_username=admin["username"],
            actor_role=admin["role"],
            action="holiday.delete",
            entity_type="holiday",
            entity_id=date_iso,
            details={"name": removed.get("name")},
            ip_address=client_ip_fn(request),
        )
        return {"deleted": True}

    # ------------------------------------------------------------------
    # Academic Settings: Admin Last Working Day (fallback when portal hasn't published one)
    # ------------------------------------------------------------------

    @router.get("/academic-settings/last-working-day")
    def admin_list_last_working_days(admin: dict[str, Any] = Depends(require_admin)):
        _ = admin
        rows = db.list_year_academic_settings()
        by_year = {r["yearOfStudy"]: r for r in rows}
        items = []
        labels = {
            0: "All Years (Default Fallback)",
            1: "1st Year",
            2: "2nd Year",
            3: "3rd Year",
            4: "4th Year",
            5: "5th Year",
        }
        for yr in range(0, 6):
            rec = by_year.get(yr)
            items.append(
                {
                    "yearOfStudy": yr,
                    "label": labels[yr],
                    "lastWorkingDay": rec["lastWorkingDay"] if rec else None,
                    "updatedAt": rec["updatedAt"] if rec else None,
                }
            )
        return {"settings": items}

    @router.put("/academic-settings/last-working-day/{year_of_study}")
    def admin_set_last_working_day(
        year_of_study: int,
        body: UpdateLastWorkingDayRequest,
        request: Request,
        admin: dict[str, Any] = Depends(require_admin),
    ):
        if year_of_study < 0 or year_of_study > 5:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "invalid_year", "message": "Year of study must be 0 (default) to 5."},
            )
        raw_date = (body.lastWorkingDay or "").strip() or None
        if raw_date is not None and not DATE_RE.fullmatch(raw_date):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "invalid_date", "message": "Last working day must be YYYY-MM-DD."},
            )
        saved = db.upsert_year_academic_setting(
            year_of_study, raw_date, actor_id=admin["id"]
        )
        db.add_audit_log(
            actor_id=admin["id"],
            actor_username=admin["username"],
            actor_role=admin["role"],
            action="academic_settings.last_working_day_upsert",
            entity_type="year_academic_settings",
            entity_id=str(year_of_study),
            details={"yearOfStudy": year_of_study, "lastWorkingDay": raw_date},
            ip_address=client_ip_fn(request),
        )
        return {"setting": saved}

    @router.delete("/academic-settings/last-working-day/{year_of_study}")
    def admin_clear_last_working_day(
        year_of_study: int,
        request: Request,
        admin: dict[str, Any] = Depends(require_admin),
    ):
        if year_of_study < 0 or year_of_study > 5:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "invalid_year", "message": "Year of study must be 0 (default) to 5."},
            )
        db.delete_year_academic_setting(year_of_study)
        db.add_audit_log(
            actor_id=admin["id"],
            actor_username=admin["username"],
            actor_role=admin["role"],
            action="academic_settings.last_working_day_delete",
            entity_type="year_academic_settings",
            entity_id=str(year_of_study),
            details={"yearOfStudy": year_of_study},
            ip_address=client_ip_fn(request),
        )
        return {"deleted": True}

    # ------------------------------------------------------------------
    # Audit Logs
    # ------------------------------------------------------------------

    @router.get("/audit-logs")
    def admin_audit_logs(
        limit: int = 100,
        action: str | None = None,
        admin: dict[str, Any] = Depends(require_admin),
    ):
        return {"logs": db.list_audit_logs(limit=limit, action_prefix=action)}

    return router
