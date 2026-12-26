"""Load test runner for 50, 200, and 500 concurrent virtual students against the FAKE portal.

SAFETY GUARD:
- Strictly refuses to run if ANY portal URL targets `psgtech.ac.in` or a non-loopback host.
- Spins up an isolated Fake Portal + FastAPI async API against real PostgreSQL (NO queue, NO worker, NO Redis).
- Exercises the FULL queue-free async stack:
  1. CSRF token acquisition
  2. Immediate async login (`POST /api/auth/login` -> HTTP 200 directly, ZERO 202 / queue / queuePosition!)
  3. Full 10-step async SSE sync (`GET /api/sync/stream`) reusing encrypted PostgreSQL portal cookies (ZERO re-logins!)
  4. Concurrent cached dashboard reads (6 endpoints per student from PostgreSQL, including bunk calculator)
  5. Strict cross-student isolation verification on every student's profile + attendance + session
  6. Shared college Wi-Fi cohort (50% of students sharing a single proxy IP) -> zero false rate-limit lockouts
  7. Global portal connection safety cap check (`fakePortalPeakConcurrentRequests <= PORTAL_MAX_CONNECTIONS`)
  8. Portal outage & slowdown check (clear 503/504 on login + cached 200 dashboard reads for signed-in students)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from cryptography.fernet import Fernet
from sqlalchemy import text

from app.db.database import Database
from loadtest.fake_portal import expected_present_for_roll, valid_password_for_roll

SAFE_FAKE_HOSTS = {"127.0.0.1", "localhost", "::1", "fake-portal"}
SHARED_WIFI_IP = "203.0.113.50"


def assert_safe_fake_portal_url(label: str, url: str) -> None:
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    if "psgtech" in host or host not in SAFE_FAKE_HOSTS:
        raise RuntimeError(
            f"SAFETY ABORT: {label}='{url}' does not point to a local fake portal host "
            f"({sorted(SAFE_FAKE_HOSTS)}). Load tests must NEVER hit the real college portal!"
        )


def pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil((p / 100.0) * len(ordered)) - 1))
    return round(ordered[idx], 1)


def summarize_ms(values: list[float]) -> dict[str, float]:
    if not values:
        return {"count": 0, "p50_ms": 0.0, "p95_ms": 0.0, "p99_ms": 0.0, "max_ms": 0.0}
    return {
        "count": len(values),
        "p50_ms": percentile(values, 50),
        "p95_ms": percentile(values, 95),
        "p99_ms": percentile(values, 99),
        "max_ms": round(max(values), 1),
    }


@dataclass
class StudentRunResult:
    roll: str
    ok: bool = False
    failed_phase: str | None = None
    failure_detail: str | None = None
    login_ms: float = 0.0
    sync_ms: float = 0.0
    cached_read_ms: list[float] = field(default_factory=list)
    isolation_leak: str | None = None


async def run_virtual_student(
    idx: int,
    tier: int,
    base_url: str,
    privacy_version: str,
    start_barrier: asyncio.Event,
    stagger_max_s: float,
) -> StudentRunResult:
    roll = f"25L{tier:03d}{idx:04d}"[:12]
    password = valid_password_for_roll(roll)
    res = StudentRunResult(roll=roll)

    # Half the students share one college Wi-Fi IP; half have distinct client IPs
    client_ip = (
        SHARED_WIFI_IP
        if (idx % 2 == 0)
        else f"198.51.{(idx // 250) + 1}.{(idx % 250) + 1}"
    )

    limits = httpx.Limits(max_connections=4, max_keepalive_connections=2)
    timeout = httpx.Timeout(connect=20.0, read=90.0, write=15.0, pool=30.0)
    async with httpx.AsyncClient(
        base_url=base_url,
        headers={
            "X-Real-IP": client_ip,
            "Origin": "http://localhost:3000",
        },
        limits=limits,
        timeout=timeout,
    ) as client:
        await start_barrier.wait()
        if stagger_max_s > 0:
            await asyncio.sleep((idx / max(1, tier)) * stagger_max_s)

        # 1. Fetch CSRF cookie + token
        try:
            r_csrf = await client.get("/api/auth/csrf")
            if r_csrf.status_code != 200:
                res.failed_phase = "csrf"
                res.failure_detail = f"HTTP {r_csrf.status_code}"
                return res
            csrf_token = r_csrf.json().get("csrfToken") or client.cookies.get("campusos_csrf", "")
        except Exception as exc:
            res.failed_phase = "csrf"
            res.failure_detail = type(exc).__name__
            return res

        # 2. Immediate Async Login (MUST return 200 directly — NO 202 / queue!)
        t_login_start = time.perf_counter()
        try:
            r_login = await client.post(
                "/api/auth/login",
                json={
                    "rollNumber": roll,
                    "password": password,
                    "rememberMe": False,
                    "storeCredentialForResync": False,
                    "acceptedPrivacyVersion": privacy_version,
                },
                headers={"X-CSRF-Token": csrf_token},
            )
            res.login_ms = (time.perf_counter() - t_login_start) * 1000.0
        except Exception as exc:
            res.failed_phase = "login_post"
            res.failure_detail = type(exc).__name__
            return res

        if r_login.status_code != 200:
            res.failed_phase = "login_post"
            res.failure_detail = f"HTTP {r_login.status_code}: {r_login.text[:120]}"
            return res

        login_payload = r_login.json()
        if "queued" in login_payload or "queuePosition" in login_payload:
            res.failed_phase = "queue_present"
            res.failure_detail = "Login unexpectedly returned queue fields"
            return res

        if login_payload.get("rollNumber") != roll:
            res.isolation_leak = f"login returned {login_payload.get('rollNumber')} instead of {roll}"
            res.failed_phase = "isolation"
            res.failure_detail = res.isolation_leak
            return res

        # 3. Direct Async SSE Sync (reuses encrypted PostgreSQL portal cookies — ZERO re-logins!)
        t_sync_start = time.perf_counter()
        saw_complete = False
        try:
            async with client.stream("GET", "/api/sync/stream") as stream_resp:
                if stream_resp.status_code != 200:
                    body = (await stream_resp.aread()).decode("utf-8", errors="ignore")
                    res.failed_phase = "sync_stream"
                    res.failure_detail = f"HTTP {stream_resp.status_code}: {body[:120]}"
                    return res
                async for line in stream_resp.aiter_lines():
                    if line.startswith("event: queue_position"):
                        res.failed_phase = "queue_present"
                        res.failure_detail = "Sync stream unexpectedly emitted queue_position"
                        return res
                    if line.startswith("event: sync_complete"):
                        saw_complete = True
                    elif line.startswith("event: sync_error"):
                        res.failed_phase = "sync_error"
                        res.failure_detail = "SSE emitted sync_error"
                        return res
        except Exception as exc:
            res.failed_phase = "sync_stream"
            res.failure_detail = type(exc).__name__
            return res

        if not saw_complete:
            res.failed_phase = "sync_incomplete"
            res.failure_detail = "Stream closed before sync_complete"
            return res
        res.sync_ms = (time.perf_counter() - t_sync_start) * 1000.0

        # 4. Cached dashboard reads (PostgreSQL only — zero portal calls!) + strict isolation check
        read_endpoints = [
            "/api/auth/me",
            "/api/student/profile",
            "/api/student/attendance",
            "/api/student/attendance/bunk",
            "/api/student/timetable",
            "/api/student/results",
        ]
        payloads: dict[str, Any] = {}
        for ep in read_endpoints:
            t0 = time.perf_counter()
            try:
                r_ep = await client.get(ep)
            except Exception as exc:
                res.failed_phase = f"read:{ep}"
                res.failure_detail = type(exc).__name__
                return res
            res.cached_read_ms.append((time.perf_counter() - t0) * 1000.0)
            if r_ep.status_code != 200:
                res.failed_phase = f"read:{ep}"
                res.failure_detail = f"HTTP {r_ep.status_code}"
                return res
            payloads[ep] = r_ep.json()

        # Verify zero cross-student data leaks across session, profile, and personalized attendance!
        me = payloads["/api/auth/me"]
        prof = (payloads["/api/student/profile"] or {}).get("data") or {}
        att = (payloads["/api/student/attendance"] or {}).get("data") or {}
        courses = att.get("courses") or []
        first_present = courses[0].get("present") if courses else None
        want_present = expected_present_for_roll(roll)

        if me.get("rollNumber") != roll:
            res.isolation_leak = f"/api/auth/me returned {me.get('rollNumber')} != {roll}"
        elif prof.get("rollNumber") != roll or prof.get("name") != f"STUDENT {roll}":
            res.isolation_leak = (
                f"profile returned {prof.get('rollNumber')}/{prof.get('name')} != {roll}"
            )
        elif prof.get("email") is not None:
            res.isolation_leak = f"sensitive PII email unexpectedly persisted: {prof.get('email')}"
        elif att.get("rollNumber") != roll or first_present != want_present:
            res.isolation_leak = (
                f"attendance roll={att.get('rollNumber')} present={first_present} "
                f"!= expected {roll}/{want_present}"
            )

        if res.isolation_leak:
            res.failed_phase = "isolation"
            res.failure_detail = res.isolation_leak
            return res

        res.ok = True
        return res


async def wait_http_ready(url: str, timeout_s: float = 20.0) -> None:
    deadline = time.time() + timeout_s
    async with httpx.AsyncClient(timeout=2.0) as client:
        while time.time() < deadline:
            try:
                r = await client.get(url)
                if r.status_code == 200:
                    return
            except Exception:
                pass
            await asyncio.sleep(0.15)
    raise RuntimeError(f"Service did not become ready at {url} within {timeout_s}s")


def reset_loadtest_state(db_url: str) -> None:
    db = Database(db_url, auto_create_schema=True)
    with db.engine.begin() as conn:
        for tbl in (
            "portal_runtime_state",
            "student_sync_locks",
            "auth_rate_limit_failures",
            "portal_sessions",
            "dataset_snapshots",
            "attendance_history",
            "attendance_simulations",
            "simulation_history",
            "user_settings",
            "sessions",
            "students",
        ):
            conn.execute(text(f"DELETE FROM {tbl}"))
    db.engine.dispose()


async def run_tier(
    *,
    tier: int,
    backend_url: str,
    fake_portal_url: str,
    db_url: str,
    privacy_version: str,
    max_connections: int,
) -> dict[str, Any]:
    reset_loadtest_state(db_url)
    async with httpx.AsyncClient(timeout=10.0) as client:
        await client.post(f"{fake_portal_url}/metrics/reset")

    barrier = asyncio.Event()
    stagger = 2.5 if tier >= 500 else (0.5 if tier >= 200 else 0.1)
    tasks = [
        asyncio.create_task(
            run_virtual_student(i, tier, backend_url, privacy_version, barrier, stagger)
        )
        for i in range(1, tier + 1)
    ]
    await asyncio.sleep(0.1)
    t_wall_start = time.perf_counter()
    barrier.set()
    results = await asyncio.gather(*tasks)
    wall_s = round(time.perf_counter() - t_wall_start, 2)

    async with httpx.AsyncClient(timeout=10.0) as client:
        portal_metrics = (await client.get(f"{fake_portal_url}/metrics")).json()

    succeeded = [r for r in results if r.ok]
    failed = [r for r in results if not r.ok]
    leaks = [r.isolation_leak for r in results if r.isolation_leak]
    failure_breakdown = Counter(f"{r.failed_phase} ({r.failure_detail})" for r in failed)

    all_cached_reads = [ms for r in succeeded for ms in r.cached_read_ms]

    return {
        "users": tier,
        "wallTimeSeconds": wall_s,
        "succeeded": len(succeeded),
        "failed": len(failed),
        "failureBreakdown": dict(failure_breakdown),
        "isolationLeaks": len(leaks),
        "configuredMaxPortalConnections": max_connections,
        "fakePortalPeakConcurrentRequests": portal_metrics["peakActiveRequests"],
        "connectionCapRespected": portal_metrics["peakActiveRequests"] <= max_connections,
        "fakePortalSz1Logins": portal_metrics["sz1LoginPosts"],
        "fakePortalSz2Logins": portal_metrics["sz2LoginPosts"],
        "fakePortalDatasetRequests": portal_metrics["datasetRequests"],
        "sessionReusedWithoutRelogin": (
            portal_metrics["sz1LoginPosts"] == len(succeeded)
            and portal_metrics["sz2LoginPosts"] == len(succeeded)
        ),
        "loginMs": summarize_ms([r.login_ms for r in succeeded]),
        "fullSyncMs": summarize_ms([r.sync_ms for r in succeeded]),
        "cachedDashboardReadMs": summarize_ms(all_cached_reads),
    }


async def run_outage_and_slowdown_check(
    *,
    backend_url: str,
    fake_portal_url: str,
    privacy_version: str,
) -> dict[str, Any]:
    """Verifies clear error messages when fake portal is down/slow while signed-in students read cached data."""
    roll_signed = "25L9990001"
    roll_new = "25L9990002"

    async with httpx.AsyncClient(
        base_url=backend_url,
        headers={"Origin": "http://localhost:3000"},
        timeout=httpx.Timeout(15.0),
    ) as signed_client, httpx.AsyncClient(timeout=10.0) as ctrl:
        await ctrl.post(f"{fake_portal_url}/metrics/reset")

        # Sign in and sync one student while portal is healthy
        r_login = await signed_client.post(
            "/api/auth/login",
            json={
                "rollNumber": roll_signed,
                "password": valid_password_for_roll(roll_signed),
                "acceptedPrivacyVersion": privacy_version,
            },
        )
        assert r_login.status_code == 200
        async with signed_client.stream("GET", "/api/sync/stream") as s:
            assert s.status_code == 200
            async for _ in s.aiter_lines():
                pass

        # 1. Simulate portal DOWN (503)
        await ctrl.post(f"{fake_portal_url}/control/mode", params={"down": "true"})
        async with httpx.AsyncClient(
            base_url=backend_url, headers={"Origin": "http://localhost:3000"}, timeout=15.0
        ) as fresh_client:
            r_down = await fresh_client.post(
                "/api/auth/login",
                json={
                    "rollNumber": roll_new,
                    "password": valid_password_for_roll(roll_new),
                    "acceptedPrivacyVersion": privacy_version,
                },
            )
        r_cached_down = await signed_client.get("/api/student/attendance")

        # 2. Simulate portal SLOW (exceeds PORTAL_TIMEOUT_SECONDS=5 -> 504 portal_slow)
        await ctrl.post(
            f"{fake_portal_url}/control/mode",
            params={"down": "false", "extra_delay_ms": 6000},
        )
        async with httpx.AsyncClient(
            base_url=backend_url, headers={"Origin": "http://localhost:3000"}, timeout=15.0
        ) as slow_client:
            r_slow = await slow_client.post(
                "/api/auth/login",
                json={
                    "rollNumber": "25L9990003",
                    "password": valid_password_for_roll("25L9990003"),
                    "acceptedPrivacyVersion": privacy_version,
                },
            )
        r_cached_slow = await signed_client.get("/api/student/attendance")

        await ctrl.post(
            f"{fake_portal_url}/control/mode",
            params={"down": "false", "extra_delay_ms": 0},
        )
        return {
            "portalDownLoginStatus": r_down.status_code,
            "portalDownLoginCode": (r_down.json().get("detail") or {}).get("code"),
            "portalDownLoginMessage": (r_down.json().get("detail") or {}).get("message"),
            "signedInCachedReadStatusDuringOutage": r_cached_down.status_code,
            "signedInCachedDataIntact": len(
                ((r_cached_down.json().get("data") or {}).get("courses") or [])
            )
            > 0,
            "portalSlowLoginStatus": r_slow.status_code,
            "portalSlowLoginCode": (r_slow.json().get("detail") or {}).get("code"),
            "portalSlowLoginMessage": (r_slow.json().get("detail") or {}).get("message"),
            "signedInCachedReadStatusDuringSlowdown": r_cached_slow.status_code,
        }


async def run_all(args: argparse.Namespace) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    tiers = [int(x.strip()) for x in args.tiers.split(",") if x.strip()]
    db_url = args.database_url
    privacy_version = "2026-12-26"

    fake_port = pick_free_port()
    backend_port = pick_free_port()
    fake_portal_url = f"http://127.0.0.1:{fake_port}"
    backend_url = f"http://127.0.0.1:{backend_port}"

    sz1_url = f"{fake_portal_url}/studzone"
    sz2_url = f"{fake_portal_url}/studzone2/"
    sched_url = f"{fake_portal_url}/api/calendar/"

    assert_safe_fake_portal_url("PORTAL_SZ1_BASE_URL", sz1_url)
    assert_safe_fake_portal_url("PORTAL_SZ2_BASE_URL", sz2_url)
    assert_safe_fake_portal_url("PORTAL_SCHEDULE_URL", sched_url)

    backend_dir = Path(__file__).resolve().parents[1]
    py = sys.executable

    tmp_posters = tempfile.mkdtemp(prefix="campusos-lt-posters-")
    enc_key = Fernet.generate_key().decode("utf-8")
    csrf_secret = secrets.token_hex(32)

    base_env = os.environ.copy()
    base_env.update(
        {
            "APP_ENV": "test",
            "DATABASE_URL": db_url,
            "DB_POOL_SIZE": "15",
            "DB_MAX_OVERFLOW": "25",
            "DB_POOL_TIMEOUT": "30",
            "POSTERS_DIR": tmp_posters,
            "FRONTEND_ORIGIN": "http://localhost:3000",
            "ENCRYPTION_KEY": enc_key,
            "CSRF_SECRET": csrf_secret,
            "COOKIE_SECURE": "false",
            "TRUSTED_PROXY_CIDRS": "127.0.0.1/32,::1/128",
            "PORTAL_SZ1_BASE_URL": sz1_url,
            "PORTAL_SZ2_BASE_URL": sz2_url,
            "PORTAL_SCHEDULE_URL": sched_url,
            "PORTAL_VERIFY_TLS": "false",
            "PORTAL_REQUEST_DELAY_MS": str(args.portal_delay_ms),
            "PORTAL_TIMEOUT_SECONDS": "5",
            "PORTAL_LOGIN_TIMEOUT_SECONDS": "60",
            "PORTAL_SYNC_TIMEOUT_SECONDS": "180",
            "PORTAL_MAX_CONNECTIONS": str(args.max_connections),
            "PORTAL_CONNECTION_WAIT_TIMEOUT_SECONDS": "45",
            "LOGIN_ROLL_MAX_FAILURES": "4",
            "LOGIN_IP_MAX_FAILURES": "30",
            "PRIVACY_POLICY_VERSION": privacy_version,
            "GEMINI_API_KEY": "",
            "LOG_LEVEL": "WARNING",
            "FAKE_PORTAL_MIN_LATENCY_MS": str(args.fake_min_ms),
            "FAKE_PORTAL_MAX_LATENCY_MS": str(args.fake_max_ms),
        }
    )

    procs: list[subprocess.Popen[bytes]] = []
    try:
        # 1. Start isolated FAKE portal (NEVER hits real portal)
        procs.append(
            subprocess.Popen(
                [
                    py,
                    "-m",
                    "uvicorn",
                    "loadtest.fake_portal:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(fake_port),
                    "--backlog",
                    "2048",
                    "--log-level",
                    "warning",
                ],
                cwd=str(backend_dir),
                env=base_env,
            )
        )
        await wait_http_ready(f"{fake_portal_url}/health")

        # 2. Start async FastAPI backend (NO queue, NO worker, NO Redis)
        procs.append(
            subprocess.Popen(
                [
                    py,
                    "-m",
                    "uvicorn",
                    "app.main:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(backend_port),
                    "--backlog",
                    "2048",
                    "--log-level",
                    "warning",
                ],
                cwd=str(backend_dir),
                env=base_env,
            )
        )
        await wait_http_ready(f"{backend_url}/api/health/ready", timeout_s=25.0)

        reports: list[dict[str, Any]] = []
        for tier in tiers:
            print(
                f"\n=== Running {tier}-user queue-free async load test against FAKE portal ({fake_portal_url}) ===",
                flush=True,
            )
            rep = await run_tier(
                tier=tier,
                backend_url=backend_url,
                fake_portal_url=fake_portal_url,
                db_url=db_url,
                privacy_version=privacy_version,
                max_connections=args.max_connections,
            )
            reports.append(rep)
            print(json.dumps(rep, indent=2), flush=True)

        outage_report = await run_outage_and_slowdown_check(
            backend_url=backend_url,
            fake_portal_url=fake_portal_url,
            privacy_version=privacy_version,
        )
        print("\n=== Fake Portal Outage & Cached Fallback Check ===", flush=True)
        print(json.dumps(outage_report, indent=2), flush=True)

        return reports, outage_report
    finally:
        for p in procs:
            try:
                p.terminate()
            except Exception:
                pass
        for p in procs:
            try:
                p.wait(timeout=5)
            except Exception:
                p.kill()
        shutil.rmtree(tmp_posters, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="CampusOS Queue-Free Async Fake-Portal Load Tester")
    parser.add_argument("--tiers", default="50,200,500", help="Comma-separated user counts")
    parser.add_argument(
        "--database-url",
        default=os.environ.get("TEST_POSTGRES_URL", "postgresql://localhost:5432/campusos_test"),
    )
    parser.add_argument("--max-connections", type=int, default=20)
    parser.add_argument("--portal-delay-ms", type=int, default=2)
    parser.add_argument("--fake-min-ms", type=int, default=3)
    parser.add_argument("--fake-max-ms", type=int, default=10)
    args = parser.parse_args()

    reports, outage_report = asyncio.run(run_all(args))

    print("\n================ QUEUE-FREE LOAD TEST SUMMARY ================")
    print(
        f"{'Users':>5} | {'Pass':>4} | {'Fail':>4} | {'Leaks':>5} | "
        f"{'PeakPortal':>10} | {'CapOK':>5} | {'Login p50':>10} | {'Login p95':>10} | "
        f"{'Sync p95':>10} | {'CacheRead p95':>13} | {'Wall(s)':>7}"
    )
    print("-" * 124)
    for r in reports:
        print(
            f"{r['users']:>5} | {r['succeeded']:>4} | {r['failed']:>4} | {r['isolationLeaks']:>5} | "
            f"{r['fakePortalPeakConcurrentRequests']:>10} | {str(r['connectionCapRespected']):>5} | "
            f"{r['loginMs']['p50_ms']:>7.1f} ms | {r['loginMs']['p95_ms']:>7.1f} ms | "
            f"{r['fullSyncMs']['p95_ms']:>7.1f} ms | {r['cachedDashboardReadMs']['p95_ms']:>10.1f} ms | "
            f"{r['wallTimeSeconds']:>7.2f}"
        )

    any_failed = (
        any(
            r["failed"] > 0
            or r["isolationLeaks"] > 0
            or not r["connectionCapRespected"]
            or not r["sessionReusedWithoutRelogin"]
            for r in reports
        )
        or outage_report["portalDownLoginStatus"] != 503
        or outage_report["signedInCachedReadStatusDuringOutage"] != 200
        or outage_report["portalSlowLoginStatus"] != 504
        or outage_report["signedInCachedReadStatusDuringSlowdown"] != 200
        or not outage_report["signedInCachedDataIntact"]
    )
    return 1 if any_failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
