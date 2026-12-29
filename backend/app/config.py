"""Application settings loaded from environment variables / backend/.env."""

from __future__ import annotations

import hashlib
import hmac
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.fernet import Fernet
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def normalize_database_url(raw_url: str) -> str:
    """Normalizes postgres:// or postgresql:// URLs to SQLAlchemy psycopg3 driver URLs."""
    url = (raw_url or "").strip()
    if not url:
        return ""
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


def psql_database_url(raw_url: str) -> str:
    """Returns a standard libpq/psql-compatible postgresql:// connection URI."""
    url = (raw_url or "").strip()
    if url.startswith("postgresql+psycopg://"):
        return "postgresql://" + url[len("postgresql+psycopg://") :]
    if url.startswith("postgres://"):
        return "postgresql://" + url[len("postgres://") :]
    return url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(Path(__file__).resolve().parents[1] / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Environment: development | test | production
    app_env: str = "development"

    # Database: PostgreSQL (Neon or local PostgreSQL). Standard postgresql:// URI works with psql.
    database_url: str = "postgresql://localhost:5432/campusos"
    direct_database_url: str = ""
    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_pool_timeout: int = 30

    # CORS & reverse proxy
    frontend_origin: str = "http://localhost:3000"

    # Secrets (comma-separated Fernet keys supported in encryption_key for zero-downtime key rotation)
    encryption_key: str = ""
    csrf_secret: str = ""

    # Trusted reverse proxies (only trust X-Real-IP / X-Forwarded-For from these CIDRs)
    trusted_proxy_cidrs: str = (
        "127.0.0.1/32,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,100.64.0.0/10"
    )

    # Cookies & rolling DB sessions (400 days = browser RFC 6265bis max cookie lifetime)
    cookie_name: str = "ecampus_session"
    admin_cookie_name: str = "campusos_admin_session"
    csrf_cookie_name: str = "campusos_csrf"
    cookie_domain: str = ""
    cookie_secure: bool = True
    cookie_samesite: str = "lax"
    session_ttl_days: int = 400
    session_roll_interval_seconds: int = 3600
    admin_session_ttl_hours: int = 12
    demo_session_ttl_hours: int = 12
    portal_session_ttl_seconds: int = 1800
    poster_max_bytes: int = 5 * 1024 * 1024

    # Sync cooldowns & automatic stale-data background sync
    manual_sync_cooldown_seconds: int = 600
    failed_retry_cooldown_seconds: int = 60
    auto_sync_stale_hours: float = 6.0

    # Async portal client controls (no login queue; bounded safety cap on total portal connections)
    portal_sz1_base_url: str = "https://ecampus.psgtech.ac.in/studzone"
    portal_sz2_base_url: str = "https://ecampus.psgtech.ac.in/studzone2/"
    portal_schedule_url: str = "https://academicschedule.psgtech.ac.in/api/calendar/"
    portal_verify_tls: bool = True
    portal_request_delay_ms: int = 250
    portal_timeout_seconds: int = 20
    portal_login_timeout_seconds: int = 35
    portal_sync_timeout_seconds: int = 180
    portal_max_retries: int = 3
    portal_retry_base_delay_seconds: float = 0.5
    portal_max_connections: int = 20
    portal_connection_wait_timeout_seconds: float = 15.0
    portal_throttle_base_seconds: int = 30
    portal_throttle_max_seconds: int = 300
    sync_step_timeout_seconds: int = 65
    sync_heartbeat_interval_seconds: float = 5.0
    sync_stale_timeout_seconds: float = 45.0
    sync_recover_on_startup: bool = True
    courseplan_verify_ttl_hours: int = 24

    # Failed-login rate limits (ONLY failed passwords count; successes & network errors never count)
    login_roll_max_failures: int = 4
    login_ip_max_failures: int = 30
    admin_user_max_failures: int = 5
    admin_ip_max_failures: int = 20
    login_rate_limit_window_seconds: int = 900

    # Privacy & consent
    privacy_policy_version: str = "2026-12-26"

    # Demo Mode: YES or NO (default NO). When NO, demo endpoints return 404 and login hides "Try Demo".
    demo_mode: str = "NO"

    # Error monitoring & structured logging (optional Sentry DSN, PII scrubbed)
    sentry_dsn: str = ""
    sentry_traces_sample_rate: float = 0.05
    log_level: str = "INFO"
    log_json: bool = False

    # Optional Gemini API (backend-only, department name only — never PII)
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_timeout_seconds: int = 12

    @field_validator("demo_mode", mode="before")
    @classmethod
    def _validate_demo_mode(cls, value: object) -> str:
        if value is None:
            return "NO"
        if isinstance(value, bool):
            return "YES" if value else "NO"
        norm = str(value).strip().upper()
        if not norm:
            return "NO"
        if norm not in ("YES", "NO"):
            raise ValueError("DEMO_MODE must be YES or NO.")
        return norm

    @property
    def is_demo_mode(self) -> bool:
        return self.demo_mode == "YES"

    @property
    def is_production(self) -> bool:
        return self.app_env.strip().lower() == "production"

    @property
    def is_test(self) -> bool:
        return self.app_env.strip().lower() == "test"

    @property
    def effective_roll_max_failures(self) -> int:
        return max(1, int(self.login_roll_max_failures))

    @property
    def effective_admin_user_max_failures(self) -> int:
        return max(1, int(self.admin_user_max_failures))

    def resolved_database_url(self) -> str:
        norm = normalize_database_url(self.database_url)
        if not norm or not norm.startswith("postgresql"):
            raise ValueError(
                "DATABASE_URL must be a valid PostgreSQL connection string "
                "(e.g. postgresql://user:pass@host/dbname?sslmode=require)."
            )
        return norm

    def resolved_migration_database_url(self) -> str:
        direct = normalize_database_url(self.direct_database_url)
        if direct:
            if not direct.startswith("postgresql"):
                raise ValueError("DIRECT_DATABASE_URL must be a valid PostgreSQL connection string.")
            return direct
        return self.resolved_database_url()

    @property
    def effective_session_ttl_seconds(self) -> int:
        # Clamp to 400 days (browser maximum cookie lifetime per RFC 6265bis).
        clamped_days = max(1, min(400, int(self.session_ttl_days)))
        return clamped_days * 86400

    @property
    def effective_cookie_domain(self) -> str | None:
        cleaned = (self.cookie_domain or "").strip()
        return cleaned or None

    @property
    def effective_auto_sync_stale_seconds(self) -> int:
        return max(1, int(round(float(self.auto_sync_stale_hours) * 3600.0)))

    @property
    def effective_manual_sync_cooldown_seconds(self) -> int:
        return max(0, int(self.manual_sync_cooldown_seconds))

    @property
    def effective_failed_retry_cooldown_seconds(self) -> int:
        return max(0, int(self.failed_retry_cooldown_seconds))

    def allowed_origins(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.frontend_origin.split(",") if o.strip()]

    def trusted_proxy_list(self) -> list[str]:
        return [c.strip() for c in self.trusted_proxy_cidrs.split(",") if c.strip()]

    def effective_csrf_secret(self) -> str:
        """
        Returns configured CSRF_SECRET, or a deterministic non-production dev fallback
        derived from local configuration so `uvicorn --reload` does not invalidate active
        browser CSRF cookies. Production startup still requires an explicit >=32-char CSRF_SECRET.
        """
        cleaned = (self.csrf_secret or "").strip()
        if cleaned:
            return cleaned
        seed = (self.encryption_key or self.database_url or "campusos-local-dev").encode("utf-8")
        return hmac.new(b"campusos-dev-csrf-secret-v1", seed, hashlib.sha256).hexdigest()

    def validate_for_runtime(self) -> None:
        """Fail fast on insecure or incomplete production configuration."""
        if not self.is_production:
            return

        errors: list[str] = []
        db_url = normalize_database_url(self.database_url)
        if not db_url or not db_url.startswith("postgresql"):
            errors.append("DATABASE_URL must be a PostgreSQL URL in production.")

        raw_keys = [k.strip() for k in (self.encryption_key or "").split(",") if k.strip()]
        if not raw_keys:
            errors.append("ENCRYPTION_KEY must be set in production.")
        else:
            for k in raw_keys:
                try:
                    Fernet(k.encode("utf-8"))
                except Exception:
                    errors.append("ENCRYPTION_KEY contains an invalid Fernet key.")
                    break

        if len((self.csrf_secret or "").strip()) < 32:
            errors.append("CSRF_SECRET must be at least 32 characters in production.")

        if not self.cookie_secure:
            errors.append("COOKIE_SECURE must be true in production.")

        if not self.portal_verify_tls:
            errors.append("PORTAL_VERIFY_TLS must be true in production.")

        if self.auto_sync_stale_hours <= 0:
            errors.append("AUTO_SYNC_STALE_HOURS must be greater than 0.")

        cookie_dom = self.effective_cookie_domain
        if cookie_dom and (
            "://" in cookie_dom
            or "/" in cookie_dom
            or any(ch.isspace() for ch in cookie_dom)
            or "." not in cookie_dom.lstrip(".")
        ):
            errors.append(
                "COOKIE_DOMAIN must be a bare domain such as '.example.com' (no scheme or path)."
            )

        origins = self.allowed_origins()
        if not origins:
            errors.append("FRONTEND_ORIGIN must specify at least one https:// origin in production.")
        for origin in origins:
            if origin == "*" or not origin.startswith("https://"):
                errors.append(
                    f"FRONTEND_ORIGIN '{origin}' is invalid in production; explicit https:// origins required."
                )

        for label, portal_url in (
            ("PORTAL_SZ1_BASE_URL", self.portal_sz1_base_url),
            ("PORTAL_SZ2_BASE_URL", self.portal_sz2_base_url),
        ):
            parsed = urlsplit(portal_url)
            if parsed.scheme != "https" or (parsed.hostname or "").lower() != "ecampus.psgtech.ac.in":
                errors.append(f"{label} must target https://ecampus.psgtech.ac.in in production.")

        if errors:
            raise RuntimeError(
                "Refusing to start in production with invalid configuration:\n- "
                + "\n- ".join(errors)
            )


@lru_cache
def get_settings() -> Settings:
    return Settings()
