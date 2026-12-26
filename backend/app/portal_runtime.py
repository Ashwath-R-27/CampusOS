"""Async portal runtime controls: connection safety cap, global throttle state,
1-sync-per-student coordination, disconnect/reconnect streaming, and server-restart recovery.

Zero login queue, zero queue position — every login starts immediately with strict safety caps:
- Global safety cap on simultaneous outbound portal HTTP connections (`asyncio.Semaphore`).
- Global portal throttle pause honoring HTTP 429 / Retry-After / portal lockouts.
- Strict 1-active-sync-per-student guard (in-process broadcaster + PostgreSQL lease).
- Persisted `sync_runs` tracking so browser disconnects continue in the background and
  reconnect cleanly to progress or final results, and server restarts recover stuck syncs.
- Per-student in-flight login deduplication (prevents accidental double-clicks hitting portal lockout).
"""

from __future__ import annotations

import asyncio
import logging
import os
import secrets
import socket
import time
import weakref
from collections import OrderedDict
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

from app.db.database import Database

runtime_logger = logging.getLogger("campusos.sync")


class PortalConnectionCapError(Exception):
    """Raised when waiting for a free outbound portal connection slot times out."""


class PortalConnectionCap:
    """Bounded async connection semaphore enforcing a hard safety cap on total outbound portal connections."""

    def __init__(
        self,
        max_connections: int = 20,
        *,
        wait_timeout_seconds: float = 15.0,
    ) -> None:
        self.max_connections = max(1, int(max_connections))
        self.wait_timeout_seconds = max(0.5, float(wait_timeout_seconds))
        self._semaphores: weakref.WeakKeyDictionary[
            asyncio.AbstractEventLoop, asyncio.Semaphore
        ] = weakref.WeakKeyDictionary()
        self.active_connections = 0
        self.peak_connections = 0

    def _get_semaphore(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        sem = self._semaphores.get(loop)
        if sem is None:
            sem = asyncio.Semaphore(self.max_connections)
            self._semaphores[loop] = sem
        return sem

    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[None]:
        sem = self._get_semaphore()
        try:
            await asyncio.wait_for(sem.acquire(), timeout=self.wait_timeout_seconds)
        except asyncio.TimeoutError as exc:
            raise PortalConnectionCapError(
                "The college portal is handling heavy traffic right now. Please try again in a moment."
            ) from exc
        self.active_connections += 1
        if self.active_connections > self.peak_connections:
            self.peak_connections = self.active_connections
        try:
            yield
        finally:
            self.active_connections = max(0, self.active_connections - 1)
            sem.release()


@dataclass
class ActiveSyncStream:
    """In-process fan-out broadcaster so reconnecting tabs attach to the student's single running sync."""

    roll_number: str
    lock_id: str
    run_id: str = field(default_factory=lambda: secrets.token_hex(12))
    mode: str = "full"
    history: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    subscribers: set[asyncio.Queue[tuple[str, dict[str, Any]] | None]] = field(default_factory=set)
    done: bool = False
    finished_at_monotonic: float | None = None

    def publish(self, event: str, payload: dict[str, Any]) -> None:
        item = (event, payload)
        self.history.append(item)
        for q in list(self.subscribers):
            q.put_nowait(item)

    def finish(self) -> None:
        self.done = True
        self.finished_at_monotonic = time.monotonic()
        for q in list(self.subscribers):
            q.put_nowait(None)

    def subscribe(self) -> asyncio.Queue[tuple[str, dict[str, Any]] | None]:
        q: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()
        for item in self.history:
            q.put_nowait(item)
        if self.done:
            q.put_nowait(None)
        else:
            self.subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[tuple[str, dict[str, Any]] | None]) -> None:
        self.subscribers.discard(q)


class PortalRuntime:
    """Coordinates portal connection cap, global throttle pause, single-sync-per-student,
    persisted sync run recovery, and login dedup."""

    _THROTTLE_KEY = "global_portal_throttle"
    _RECENT_MAX = 200
    _RECENT_TTL_SECONDS = 600.0

    def __init__(
        self,
        db: Database,
        *,
        max_connections: int = 20,
        connection_wait_timeout_seconds: float = 15.0,
        throttle_base_seconds: int = 30,
        throttle_max_seconds: int = 300,
        stale_sync_timeout_seconds: float = 45.0,
    ) -> None:
        self._db = db
        self.worker_id = f"{socket.gethostname()}:{os.getpid()}:{secrets.token_hex(4)}"
        self._stale_timeout = max(10.0, float(stale_sync_timeout_seconds))
        self.connection_cap = PortalConnectionCap(
            max_connections=max_connections,
            wait_timeout_seconds=connection_wait_timeout_seconds,
        )
        self._throttle_base = max(5, int(throttle_base_seconds))
        self._throttle_max = max(self._throttle_base, int(throttle_max_seconds))

        # Per-process active sync streams, recently finished streams (for fast reconnect), & in-flight logins
        self._active_syncs: dict[str, ActiveSyncStream] = {}
        self._recent_completed: OrderedDict[str, ActiveSyncStream] = OrderedDict()
        self._inflight_logins: set[str] = set()

    # --- Stuck-Sync Recovery (Render / Server Restart & Stale Heartbeats) ---

    def recover_stuck_syncs(self, *, on_startup: bool = False) -> int:
        """
        Recovers sync runs and locks left stuck by a server restart or dead worker.
        Safe to call both at startup (`on_startup=True`) and lazily at runtime (`on_startup=False`).
        """
        try:
            recovered = self._db.recover_stuck_sync_runs(
                stale_seconds=self._stale_timeout,
                recover_all_running=on_startup,
                exclude_worker_id=self.worker_id,
            )
            if recovered > 0:
                runtime_logger.warning(
                    "sync_recovery recovered=%d on_startup=%s",
                    recovered,
                    str(bool(on_startup)).lower(),
                )
            return recovered
        except Exception:
            runtime_logger.warning("sync_recovery failed_check=true")
            return 0

    # --- Global Portal Throttle Pause (never bypasses college portal limits) ---

    def get_global_throttle(self) -> tuple[int, str | None]:
        state = self._db.get_runtime_state(self._THROTTLE_KEY)
        if not state:
            return 0, None
        until = float(state.get("until") or 0.0)
        rem = int(until - time.time() + 0.999)
        if rem <= 0:
            return 0, None
        return rem, state.get("reason")

    def set_global_throttle(self, retry_after_seconds: int, reason: str) -> int:
        clamped = max(self._throttle_base, min(self._throttle_max, int(retry_after_seconds)))
        until = time.time() + clamped
        self._db.set_runtime_state(
            self._THROTTLE_KEY,
            {"until": until, "reason": reason},
        )
        return clamped

    def clear_global_throttle(self) -> None:
        self._db.set_runtime_state(self._THROTTLE_KEY, {"until": 0.0, "reason": None})

    # --- Per-Student In-Flight Login Guard (prevents double-click duplicate logins) ---

    def try_begin_login(self, roll_number: str) -> bool:
        norm = roll_number.strip().upper()
        if norm in self._inflight_logins:
            return False
        self._inflight_logins.add(norm)
        return True

    def end_login(self, roll_number: str) -> None:
        self._inflight_logins.discard(roll_number.strip().upper())

    # --- Strict One Sync Per Student ---

    def _prune_recent(self) -> None:
        now = time.monotonic()
        expired = [
            rid
            for rid, st in self._recent_completed.items()
            if st.finished_at_monotonic is not None
            and (now - st.finished_at_monotonic) > self._RECENT_TTL_SECONDS
        ]
        for rid in expired:
            self._recent_completed.pop(rid, None)
        while len(self._recent_completed) > self._RECENT_MAX:
            self._recent_completed.popitem(last=False)

    def get_active_sync(self, roll_number: str) -> ActiveSyncStream | None:
        stream = self._active_syncs.get(roll_number.strip().upper())
        if stream and not stream.done:
            return stream
        return None

    def get_stream_by_run_id(self, roll_number: str, run_id: str) -> ActiveSyncStream | None:
        """Finds an active or recently-finished in-process stream for `roll_number` + `run_id`."""
        norm = roll_number.strip().upper()
        active = self.get_active_sync(norm)
        if active is not None and active.run_id == run_id:
            return active
        self._prune_recent()
        recent = self._recent_completed.get(run_id)
        if recent is not None and recent.roll_number == norm:
            return recent
        return None

    def is_sync_running(self, roll_number: str) -> bool:
        norm = roll_number.strip().upper()
        if self.get_active_sync(norm) is not None:
            return True
        self.recover_stuck_syncs(on_startup=False)
        return self._db.is_student_sync_locked(norm)

    def try_start_sync(
        self,
        roll_number: str,
        *,
        ttl_seconds: int = 45,
        mode: str = "full",
    ) -> tuple[ActiveSyncStream | None, ActiveSyncStream | None]:
        """
        Attempts to start the single allowed sync for `roll_number`.
        Automatically recovers any stale/stuck sync first.
        Returns `(created_stream, existing_local_stream)`:
        - `(stream, None)` -> caller owns the new sync and must run & call `finish_sync(stream)`.
        - `(None, existing)` -> another tab/connection in this process is already syncing; caller can attach!
        - `(None, None)` -> another worker holds the DB lock; caller should return 409 sync_in_progress.
        """
        norm = roll_number.strip().upper()
        existing = self.get_active_sync(norm)
        if existing is not None:
            return None, existing

        self.recover_stuck_syncs(on_startup=False)

        lock_id = secrets.token_hex(12)
        run_id = secrets.token_hex(12)
        acquired = self._db.acquire_student_sync_lock(norm, lock_id, ttl_seconds=ttl_seconds)
        if not acquired:
            # Double-check local map in case of concurrent coroutine race
            existing2 = self.get_active_sync(norm)
            return None, existing2

        stream = ActiveSyncStream(roll_number=norm, lock_id=lock_id, run_id=run_id, mode=mode)
        self._active_syncs[norm] = stream
        return stream, None

    def renew_sync(self, stream: ActiveSyncStream, *, ttl_seconds: int = 45) -> None:
        self._db.renew_student_sync_lock(
            stream.roll_number, stream.lock_id, ttl_seconds=ttl_seconds
        )
        self._db.heartbeat_sync_run(stream.run_id)

    def finish_sync(self, stream: ActiveSyncStream) -> None:
        try:
            stream.finish()
            self._prune_recent()
            self._recent_completed[stream.run_id] = stream
        finally:
            if self._active_syncs.get(stream.roll_number) is stream:
                self._active_syncs.pop(stream.roll_number, None)
            self._db.release_student_sync_lock(stream.roll_number, stream.lock_id)

    def purge_student(self, roll_number: str, *, release_db_lock: bool = True) -> None:
        norm = roll_number.strip().upper()
        stream = self._active_syncs.pop(norm, None)
        if stream is not None:
            stream.finish()
            if release_db_lock:
                self._db.release_student_sync_lock(norm, stream.lock_id)
        for rid in [k for k, v in self._recent_completed.items() if v.roll_number == norm]:
            self._recent_completed.pop(rid, None)
        self._inflight_logins.discard(norm)

    def stats(self) -> dict[str, Any]:
        throttle_rem, throttle_reason = self.get_global_throttle()
        return {
            "activeConnections": self.connection_cap.active_connections,
            "peakConnections": self.connection_cap.peak_connections,
            "maxConnections": self.connection_cap.max_connections,
            "activeSyncs": sum(1 for s in self._active_syncs.values() if not s.done),
            "throttledForSeconds": throttle_rem,
            "throttleReason": throttle_reason,
        }
