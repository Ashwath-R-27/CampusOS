"""Encrypted per-student portal cookie jar store backed by PostgreSQL (`portal_sessions` table).

Isolation guarantees:
- Every record is strictly scoped to `(token_hash, roll_number)`.
- Cookie jars are Fernet-encrypted at rest in PostgreSQL.
- Deserializing always constructs brand-new, isolated HTTP clients and verifies
  the embedded `roll_number` matches the requested student before returning.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any

from app.db.database import Database
from app.portal.client import AsyncPortalSessions, PortalConfig, PortalSessions
from app.portal_runtime import PortalConnectionCap
from app.security import CredentialCipher


class PortalSessionStore:
    """Persists and reuses authenticated studzone1 + studzone2 cookie jars per student in PostgreSQL."""

    def __init__(
        self,
        db: Database | None,
        cipher: CredentialCipher,
        *,
        ttl_seconds: int = 1800,
    ) -> None:
        self._db = db
        self._cipher = cipher
        self._ttl = max(60, int(ttl_seconds))

        # Same-process memory fallback ONLY for mock sessions without serializable cookies in unit tests
        self._lock = threading.Lock()
        self._mem: dict[tuple[str, str], tuple[PortalSessions | AsyncPortalSessions, float]] = {}

    def put(self, token_hash: str, sessions: PortalSessions | AsyncPortalSessions) -> None:
        norm_roll = sessions.roll_number.strip().upper()
        cookies = sessions.export_cookies()
        has_cookies = bool(cookies.get("sz1") or cookies.get("sz2"))
        if self._db is not None and self._cipher.configured and has_cookies:
            raw_ref = str(getattr(sessions, "sz2_referer", "") or "").strip()
            safe_ref = raw_ref.split("?", 1)[0].split("#", 1)[0] if raw_ref else ""
            blob = json.dumps(
                {
                    "roll_number": norm_roll,
                    "cookies": cookies,
                    "sz2_referer": safe_ref,
                    "saved_at": time.time(),
                }
            )
            encrypted = self._cipher.encrypt(blob)
            self._db.save_portal_session(
                token_hash=token_hash,
                roll_number=norm_roll,
                encrypted_cookies=encrypted,
                ttl_seconds=self._ttl,
            )
            # Clear any stale in-memory entry; PostgreSQL is authoritative
            with self._lock:
                self._mem.pop((norm_roll, token_hash), None)
            return

        with self._lock:
            self._mem[(norm_roll, token_hash)] = (sessions, time.monotonic() + self._ttl)

    def _load_session_payload_from_db(
        self,
        token_hash: str,
        norm_roll: str,
    ) -> tuple[dict[str, list[dict[str, Any]]], str] | None:
        if self._db is None or not self._cipher.configured:
            return None
        row = self._db.get_portal_session(
            token_hash,
            roll_number=norm_roll,
            sliding_ttl_seconds=self._ttl,
        )
        if not row:
            return None
        try:
            decrypted = self._cipher.decrypt(row["encrypted_cookies"])
            payload = json.loads(decrypted)
        except Exception:
            return None
        if str(payload.get("roll_number") or "").upper() != norm_roll:
            # Hard cross-student isolation guard
            return None
        cookies = payload.get("cookies") or {}
        if cookies.get("sz1") or cookies.get("sz2"):
            sz2_ref = str(payload.get("sz2_referer") or "").strip()
            return cookies, sz2_ref
        return None

    def _load_cookies_from_db(
        self,
        token_hash: str,
        norm_roll: str,
    ) -> dict[str, list[dict[str, Any]]] | None:
        loaded = self._load_session_payload_from_db(token_hash, norm_roll)
        return loaded[0] if loaded is not None else None

    def get_async(
        self,
        token_hash: str,
        *,
        roll_number: str,
        portal_config: PortalConfig | None = None,
        connection_cap: PortalConnectionCap | None = None,
    ) -> AsyncPortalSessions | None:
        norm_roll = roll_number.strip().upper()

        loaded = self._load_session_payload_from_db(token_hash, norm_roll)
        if loaded is not None:
            cookies, sz2_ref = loaded
            return AsyncPortalSessions.from_serialized_cookies(
                roll_number=norm_roll,
                cookies=cookies,
                portal_config=portal_config,
                connection_cap=connection_cap,
                sz2_referer=sz2_ref,
            )

        now = time.monotonic()
        with self._lock:
            item = self._mem.get((norm_roll, token_hash))
            if not item:
                return None
            sess, exp = item
            if now >= exp:
                self._mem.pop((norm_roll, token_hash), None)
                return None
            self._mem[(norm_roll, token_hash)] = (sess, now + self._ttl)
            # Always clone real cookies into a fresh isolated AsyncPortalSessions so callers
            # closing their client never close or share cookies with another request/student.
            c = sess.export_cookies()
            if c.get("sz1") or c.get("sz2"):
                return AsyncPortalSessions.from_serialized_cookies(
                    roll_number=norm_roll,
                    cookies=c,
                    portal_config=portal_config,
                    connection_cap=connection_cap,
                    sz2_referer=str(getattr(sess, "sz2_referer", "") or ""),
                )
            if isinstance(sess, AsyncPortalSessions):
                return sess
            return None

    def get(
        self,
        token_hash: str,
        *,
        roll_number: str | None = None,
        portal_config: PortalConfig | None = None,
    ) -> PortalSessions | AsyncPortalSessions | None:
        norm_roll = roll_number.strip().upper() if roll_number else None

        if norm_roll:
            loaded = self._load_session_payload_from_db(token_hash, norm_roll)
            if loaded is not None:
                cookies, sz2_ref = loaded
                return PortalSessions.from_serialized_cookies(
                    roll_number=norm_roll,
                    cookies=cookies,
                    portal_config=portal_config,
                    sz2_referer=sz2_ref,
                )

        now = time.monotonic()
        with self._lock:
            if norm_roll:
                item = self._mem.get((norm_roll, token_hash))
                if not item:
                    return None
                sess, exp = item
                if now >= exp:
                    self._mem.pop((norm_roll, token_hash), None)
                    return None
                self._mem[(norm_roll, token_hash)] = (sess, now + self._ttl)
                return sess

            for (r, th), (sess, exp) in list(self._mem.items()):
                if th == token_hash:
                    if now >= exp:
                        self._mem.pop((r, th), None)
                        return None
                    self._mem[(r, th)] = (sess, now + self._ttl)
                    return sess
        return None

    def exists(self, token_hash: str, *, roll_number: str) -> bool:
        norm_roll = roll_number.strip().upper()
        if self._db is not None and self._cipher.configured:
            if self._db.portal_session_exists(token_hash, roll_number=norm_roll):
                return True
        now = time.monotonic()
        with self._lock:
            item = self._mem.get((norm_roll, token_hash))
            if item and now < item[1]:
                return True
        return False

    def remove(self, token_hash: str, *, roll_number: str | None = None) -> None:
        norm_roll = roll_number.strip().upper() if roll_number else None
        if self._db is not None:
            self._db.delete_portal_session(token_hash)
        with self._lock:
            if norm_roll:
                self._mem.pop((norm_roll, token_hash), None)
            else:
                for k in [k for k in self._mem if k[1] == token_hash]:
                    self._mem.pop(k, None)

    def clear_memory_for_roll(self, roll_number: str) -> None:
        norm_roll = roll_number.strip().upper()
        with self._lock:
            for k in [k for k in self._mem if k[0] == norm_roll]:
                self._mem.pop(k, None)

    def remove_for_roll(self, roll_number: str) -> None:
        norm_roll = roll_number.strip().upper()
        if self._db is not None:
            self._db.delete_portal_sessions_for_roll(norm_roll)
        self.clear_memory_for_roll(norm_roll)


class EphemeralSyncPasswordStore:
    """
    Strictly in-memory, short-lived password holder scoped to a single student login/reauth
    for the immediate sync that follows.

    Guarantees:
    - Never persisted to PostgreSQL, disk, or logs.
    - Scoped to `(roll_number, token_hash)` with a short TTL.
    - Explicitly discarded as soon as the sync ends, on logout, or on InvalidCredentialsError.
    """

    def __init__(self, *, ttl_seconds: int = 180) -> None:
        self._ttl = max(30, int(ttl_seconds))
        self._lock = threading.Lock()
        self._entries: dict[tuple[str, str], tuple[str, float]] = {}

    def put(self, token_hash: str, roll_number: str, password: str) -> None:
        if not token_hash or not roll_number or not password:
            return
        norm_roll = roll_number.strip().upper()
        with self._lock:
            self._prune_locked()
            self._entries[(norm_roll, token_hash)] = (password, time.monotonic() + self._ttl)

    def get(self, token_hash: str, roll_number: str) -> str | None:
        if not token_hash or not roll_number:
            return None
        norm_roll = roll_number.strip().upper()
        now = time.monotonic()
        with self._lock:
            item = self._entries.get((norm_roll, token_hash))
            if not item:
                return None
            pw, exp = item
            if now >= exp:
                self._entries.pop((norm_roll, token_hash), None)
                return None
            return pw

    def discard(self, token_hash: str, roll_number: str | None = None) -> None:
        with self._lock:
            if roll_number:
                self._entries.pop((roll_number.strip().upper(), token_hash), None)
            else:
                for k in [k for k in self._entries if k[1] == token_hash]:
                    self._entries.pop(k, None)

    def discard_for_roll(self, roll_number: str) -> None:
        norm_roll = roll_number.strip().upper()
        with self._lock:
            for k in [k for k in self._entries if k[0] == norm_roll]:
                self._entries.pop(k, None)

    def has(self, token_hash: str, roll_number: str) -> bool:
        return self.get(token_hash, roll_number) is not None

    def _prune_locked(self) -> None:
        now = time.monotonic()
        expired = [k for k, (_pw, exp) in self._entries.items() if now >= exp]
        for k in expired:
            self._entries.pop(k, None)
