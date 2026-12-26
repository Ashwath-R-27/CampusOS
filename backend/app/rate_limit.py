"""PostgreSQL-backed failed-only sliding-window rate limiter (per-roll & looser per-IP limits).

Key guarantees:
- NEVER counts successful logins.
- NEVER counts network / portal outages, timeouts, CAPTCHAs, or portal throttles.
- Limits failed passwords strictly per roll number (default 4 / 15m, below portal 5-attempt lockout)
  and more loosely per real client IP (default 30 / 15m) so students sharing college Wi-Fi aren't blocked.
- Persisted in PostgreSQL (`auth_rate_limit_failures`) with hashed identifiers so it works across workers.
"""

from __future__ import annotations

import hashlib
import threading
import time
from collections import deque

from app.db.database import Database


def _hash_identifier(value: str) -> str:
    """Hashes identifiers so roll numbers/usernames/IPs aren't stored in plaintext."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:32]


class FailedLoginRateLimiter:
    """Failed-password-only sliding-window rate limiter backed by PostgreSQL."""

    def __init__(
        self,
        db: Database | None = None,
        *,
        window_seconds: int = 900,
        roll_max_failures: int = 4,
        ip_max_failures: int = 30,
        admin_user_max_failures: int = 5,
        admin_ip_max_failures: int = 20,
    ) -> None:
        self._db = db
        self.window_seconds = max(1, int(window_seconds))
        self.roll_max_failures = max(1, int(roll_max_failures))
        self.ip_max_failures = max(1, int(ip_max_failures))
        self.admin_user_max_failures = max(1, int(admin_user_max_failures))
        self.admin_ip_max_failures = max(1, int(admin_ip_max_failures))

        self._lock = threading.Lock()
        self._mem_hits: dict[tuple[str, str], deque[float]] = {}

    def _check_bucket(self, scope: str, identifier: str, max_failures: int) -> tuple[bool, int]:
        key_hash = _hash_identifier(identifier)
        if self._db is not None:
            return self._db.check_rate_limit_failures(
                scope,
                key_hash,
                window_seconds=self.window_seconds,
                max_failures=max_failures,
            )

        mono_now = time.monotonic()
        with self._lock:
            dq = self._mem_hits.get((scope, key_hash))
            if not dq:
                return True, 0
            cutoff = mono_now - self.window_seconds
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if not dq:
                self._mem_hits.pop((scope, key_hash), None)
                return True, 0
            if len(dq) >= max_failures:
                retry_after = max(1, int(self.window_seconds - (mono_now - dq[0])))
                return False, retry_after
            return True, 0

    def _record_bucket(self, scope: str, identifier: str) -> int:
        key_hash = _hash_identifier(identifier)
        if self._db is not None:
            return self._db.record_rate_limit_failure(
                scope,
                key_hash,
                window_seconds=self.window_seconds,
            )

        mono_now = time.monotonic()
        with self._lock:
            dq = self._mem_hits.setdefault((scope, key_hash), deque())
            cutoff = mono_now - self.window_seconds
            while dq and dq[0] <= cutoff:
                dq.popleft()
            dq.append(mono_now)
            return len(dq)

    def _reset_bucket(self, scope: str, identifier: str) -> None:
        key_hash = _hash_identifier(identifier)
        if self._db is not None:
            self._db.clear_rate_limit_failures(scope, key_hash)
        with self._lock:
            self._mem_hits.pop((scope, key_hash), None)

    # --- Student Auth Policies ---

    def check_student_allowed(self, roll_number: str, client_ip: str) -> tuple[bool, int, str | None]:
        """Checks per-roll limit first, then looser per-IP limit. Read-only (does not record)."""
        norm_roll = roll_number.strip().upper()
        ok_roll, retry_roll = self._check_bucket(
            "student_roll", norm_roll, self.roll_max_failures
        )
        if not ok_roll:
            return False, retry_roll, "roll"

        ok_ip, retry_ip = self._check_bucket(
            "student_ip", client_ip, self.ip_max_failures
        )
        if not ok_ip:
            return False, retry_ip, "ip"

        return True, 0, None

    def record_student_failure(self, roll_number: str, client_ip: str) -> None:
        """Record ONLY when credentials are rejected (wrong password)."""
        norm_roll = roll_number.strip().upper()
        self._record_bucket("student_roll", norm_roll)
        self._record_bucket("student_ip", client_ip)

    def reset_student_roll(self, roll_number: str) -> None:
        """Clears per-roll failure history after a successful login."""
        norm_roll = roll_number.strip().upper()
        self._reset_bucket("student_roll", norm_roll)

    # --- Admin Auth Policies ---

    def check_admin_allowed(self, username: str, client_ip: str) -> tuple[bool, int, str | None]:
        norm_user = username.strip().lower()
        ok_user, retry_user = self._check_bucket(
            "admin_user", norm_user, self.admin_user_max_failures
        )
        if not ok_user:
            return False, retry_user, "user"

        ok_ip, retry_ip = self._check_bucket(
            "admin_ip", client_ip, self.admin_ip_max_failures
        )
        if not ok_ip:
            return False, retry_ip, "ip"

        return True, 0, None

    def record_admin_failure(self, username: str, client_ip: str) -> None:
        """Record ONLY when admin credentials fail."""
        norm_user = username.strip().lower()
        self._record_bucket("admin_user", norm_user)
        self._record_bucket("admin_ip", client_ip)

    def reset_admin_user(self, username: str) -> None:
        norm_user = username.strip().lower()
        self._reset_bucket("admin_user", norm_user)
