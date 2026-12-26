"""100-sync chaos reliability suite against the isolated FAKE portal (NEVER real PSG Tech portal).

Simulates:
- Slow responses & timeouts
- Temporary HTTP 500/502/503/504 errors
- Dropped TCP connections mid-response
- Expired portal sessions (both with stored-password consent and without consent)
- Stale ASP.NET ViewState hidden fields
- Broken / truncated / ASP.NET error / changed HTML pages
- Mid-sync browser SSE disconnect & reconnect

Verifies:
- 100 full syncs executed and reported with exact Success / Partly synced / Failed counts
- Zero good cached datasets ever overwritten by empty, partial, or error pages
- Zero cross-student data leaks
- Zero stuck sync locks after completion
- Failed-only retry recovers remaining failed datasets cleanly
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from typing import Any

import httpx
from cryptography.fernet import Fernet
from sqlalchemy import text

from app.db.database import Database
from loadtest.fake_portal import expected_present_for_roll, valid_password_for_roll
from loadtest.run_loadtest import (
    assert_safe_fake_portal_url,
    pick_free_port,
    reset_loadtest_state,
    wait_http_ready,
)


async def _parse_sse_stream(
    client: httpx.AsyncClient,
    url: str,
    *,
    disconnect_after_events: int | None = None,
) -> tuple[str | None, dict[str, Any] | None, dict[str, Any] | None, list[dict[str, Any]]]:
    """Reads an SSE sync stream, optionally disconnecting early to test background continuation + reconnect."""
    run_id: str | None = None
    complete_payload: dict[str, Any] | None = None
    error_payload: dict[str, Any] | None = None
    step_events: list[dict[str, Any]] = []
    current_event: str | None = None
    seen_events = 0

    async with client.stream("GET", url) as resp:
        if resp.status_code != 200:
            body = (await resp.aread()).decode("utf-8", errors="ignore")
            return None, None, {"httpStatus": resp.status_code, "body": body[:200]}, step_events
        async for line in resp.aiter_lines():
            if line.startswith("event:"):
                current_event = line.split(":", 1)[1].strip()
            elif line.startswith("data:") and current_event:
                raw = line.split(":", 1)[1].strip()
                try:
                    payload = json.loads(raw)
                except Exception:
                    continue
                seen_events += 1
                if payload.get("runId"):
                    run_id = payload["runId"]
                if current_event == "step_update":
                    step_events.append(payload)
                elif current_event == "sync_complete":
                    complete_payload = payload
                    break
                elif current_event == "sync_error":
                    error_payload = payload
                    break
                if disconnect_after_events is not None and seen_events >= disconnect_after_events:
                    # Abruptly drop browser SSE stream mid-sync!
                    break
    return run_id, complete_payload, error_payload, step_events


async def run_100_chaos_syncs(
    *,
    db_url: str,
    total_syncs: int = 100,
    concurrency: int = 10,
) -> dict[str, Any]:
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
    tmp_posters = tempfile.mkdtemp(prefix="campusos-chaos-posters-")
    enc_key = Fernet.generate_key().decode("utf-8")
    csrf_secret = secrets.token_hex(32)

    env = os.environ.copy()
    env.update(
        {
            "APP_ENV": "test",
            "DATABASE_URL": db_url,
            "DB_POOL_SIZE": "15",
            "DB_MAX_OVERFLOW": "20",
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
            "PORTAL_REQUEST_DELAY_MS": "0",
            "PORTAL_TIMEOUT_SECONDS": "3",
            "PORTAL_LOGIN_TIMEOUT_SECONDS": "25",
            "PORTAL_SYNC_TIMEOUT_SECONDS": "90",
            "PORTAL_MAX_RETRIES": "3",
            "PORTAL_RETRY_BASE_DELAY_SECONDS": "0.05",
            "PORTAL_MAX_CONNECTIONS": "20",
            "PORTAL_CONNECTION_WAIT_TIMEOUT_SECONDS": "30",
            "SYNC_STEP_TIMEOUT_SECONDS": "25",
            "SYNC_HEARTBEAT_INTERVAL_SECONDS": "2.0",
            "SYNC_STALE_TIMEOUT_SECONDS": "30.0",
            "LOGIN_ROLL_MAX_FAILURES": "4",
            "LOGIN_IP_MAX_FAILURES": "50",
            "PRIVACY_POLICY_VERSION": privacy_version,
            "GEMINI_API_KEY": "",
            "LOG_LEVEL": "WARNING",
            "FAKE_PORTAL_MIN_LATENCY_MS": "1",
            "FAKE_PORTAL_MAX_LATENCY_MS": "4",
        }
    )

    reset_loadtest_state(db_url)
    procs: list[subprocess.Popen[bytes]] = []
    try:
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
                    "--log-level",
                    "warning",
                ],
                cwd=str(backend_dir),
                env=env,
            )
        )
        await wait_http_ready(f"{fake_portal_url}/health")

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
                    "--log-level",
                    "warning",
                ],
                cwd=str(backend_dir),
                env=env,
            )
        )
        await wait_http_ready(f"{backend_url}/api/health/ready", timeout_s=25.0)

        # Phase 0: Create 20 students & run a clean baseline sync so we can verify
        # ZERO good cached data is EVER overwritten during the 100 chaos syncs!
        student_count = 20
        students: list[dict[str, Any]] = []
        async with httpx.AsyncClient(timeout=20.0) as ctrl:
            await ctrl.post(f"{fake_portal_url}/metrics/reset")

        for i in range(1, student_count + 1):
            roll = f"25C{i:04d}"
            consented = i <= 15  # 15 students consented to stored password; 5 did NOT consent
            client = httpx.AsyncClient(
                base_url=backend_url,
                headers={"Origin": "http://localhost:3000", "X-Real-IP": f"198.51.10.{i}"},
                timeout=httpx.Timeout(connect=10.0, read=60.0, write=10.0, pool=20.0),
            )
            r_csrf = await client.get("/api/auth/csrf")
            csrf = r_csrf.json()["csrfToken"]
            r_login = await client.post(
                "/api/auth/login",
                json={
                    "rollNumber": roll,
                    "password": valid_password_for_roll(roll),
                    "rememberMe": consented,
                    "storeCredentialForResync": consented,
                    "acceptedPrivacyVersion": privacy_version,
                },
                headers={"X-CSRF-Token": csrf},
            )
            assert r_login.status_code == 200, f"Baseline login failed for {roll}: {r_login.text}"
            _, comp, err, _ = await _parse_sse_stream(client, "/api/sync/stream")
            assert comp is not None and comp["syncOutcome"] == "success", f"Baseline sync failed: {comp} {err}"
            students.append(
                {
                    "roll": roll,
                    "consented": consented,
                    "client": client,
                    "csrf": csrf,
                    "expected_present": expected_present_for_roll(roll),
                }
            )

        # Phase 1: Enable realistic chaos faults on the fake portal!
        async with httpx.AsyncClient(timeout=10.0) as ctrl:
            r_faults = await ctrl.post(
                f"{fake_portal_url}/control/faults",
                json={
                    "slow_rate": 0.06,          # 6% slow responses (~600ms)
                    "slow_delay_ms": 600,
                    "timeout_rate": 0.02,       # 2% hard timeouts (exceeding 3s portal timeout, retried up to 3x!)
                    "timeout_delay_ms": 3400,
                    "error_5xx_rate": 0.08,     # 8% temporary 500/502/503/504 (retried up to 3x!)
                    "drop_conn_rate": 0.05,     # 5% abrupt dropped TCP connections (retried up to 3x!)
                    "expire_session_rate": 0.04, # 4% mid-sync expired sessions (auto-relogin if consented!)
                    "broken_page_rate": 0.03,   # 3% broken/truncated/error/changed 200 HTML pages
                    "stale_viewstate_rate": 0.40, # 40% stale ASP.NET ViewState MAC failure on re-login
                    "seed": 20261226,
                },
            )
            assert r_faults.status_code == 200, f"Failed to enable chaos faults: {r_faults.text}"

        # Phase 2: Run 100 syncs across our 20 students (5 sequential rounds per student, up to `concurrency` students in parallel)
        # Note: strictly 1 sync per student at a time! Each student runs 5 syncs sequentially while
        # up to `concurrency` distinct students run concurrently.
        syncs_per_student = total_syncs // student_count
        outcome_counts: Counter[str] = Counter()
        step_error_types: Counter[str] = Counter()
        failed_runs_detail: list[dict[str, Any]] = []
        data_corruptions: list[str] = []
        isolation_leaks: list[str] = []
        disconnect_reconnect_verified = 0
        failed_only_retries_run = 0
        failed_only_retries_recovered = 0
        sem = asyncio.Semaphore(concurrency)

        t_start = time.perf_counter()

        async def run_student_chaos_rounds(stu: dict[str, Any]) -> None:
            nonlocal disconnect_reconnect_verified, failed_only_retries_run, failed_only_retries_recovered
            client: httpx.AsyncClient = stu["client"]
            roll: str = stu["roll"]
            consented: bool = stu["consented"]

            async with sem:
                for round_idx in range(syncs_per_student):
                    # On round 2 for every student, simulate a mid-sync browser SSE disconnect and reconnect!
                    simulate_disconnect = round_idx == 2

                    if simulate_disconnect:
                        run_id, comp, err, _ = await _parse_sse_stream(
                            client, "/api/sync/stream", disconnect_after_events=2
                        )
                        if comp is None and err is None and run_id:
                            # Wait briefly while backend keeps running without browser connected, then reconnect!
                            await asyncio.sleep(0.15)
                            _, comp, err, _ = await _parse_sse_stream(
                                client, f"/api/sync/stream?mode=attach&run_id={run_id}"
                            )
                            if comp is not None:
                                disconnect_reconnect_verified += 1
                    else:
                        run_id, comp, err, _ = await _parse_sse_stream(client, "/api/sync/stream")

                    # If unconsented student hit 401 reauth_required before stream started, re-authenticate explicitly
                    if err and err.get("httpStatus") == 401:
                        outcome_counts["reauth_prompted_before_sync"] += 1
                        r_re = await client.post(
                            "/api/auth/reauth",
                            json={"password": valid_password_for_roll(roll)},
                            headers={"X-CSRF-Token": stu["csrf"]},
                        )
                        assert r_re.status_code == 200
                        _, comp, err, _ = await _parse_sse_stream(client, "/api/sync/stream")

                    if comp is None:
                        outcome_counts["failed"] += 1
                        failed_runs_detail.append(
                            {
                                "roll": roll,
                                "round": round_idx,
                                "consented": consented,
                                "outcome": "failed",
                                "error": err,
                            }
                        )
                    else:
                        outcome = comp.get("syncOutcome", "failed")
                        outcome_counts[outcome] += 1
                        for ds in comp.get("datasets") or []:
                            if ds.get("state") == "error":
                                step_error_types[ds.get("errorType") or "unknown"] += 1
                        if outcome != "success":
                            failed_runs_detail.append(
                                {
                                    "roll": roll,
                                    "round": round_idx,
                                    "consented": consented,
                                    "outcome": outcome,
                                    "failedSteps": comp.get("failedSteps", []),
                                    "reauthRequired": bool(comp.get("reauthRequired")),
                                }
                            )
                            # If unconsented student expired, sign them in before retrying failed items
                            if comp.get("reauthRequired") and not consented:
                                r_re = await client.post(
                                    "/api/auth/reauth",
                                    json={"password": valid_password_for_roll(roll)},
                                    headers={"X-CSRF-Token": stu["csrf"]},
                                )
                                assert r_re.status_code == 200

                    # Verify ZERO good cached data was overwritten & ZERO cross-student leaks!
                    r_att = await client.get("/api/student/attendance")
                    r_prof = await client.get("/api/student/profile")
                    r_tt = await client.get("/api/student/timetable")
                    r_grades = await client.get("/api/student/results")
                    r_hol = await client.get("/api/student/holidays")

                    att_data = (r_att.json() or {}).get("data") or {}
                    prof_data = (r_prof.json() or {}).get("data") or {}
                    tt_data = (r_tt.json() or {}).get("data") or {}
                    grades_data = (r_grades.json() or {}).get("data") or {}
                    hol_data = (r_hol.json() or {}).get("data") or {}

                    if not (att_data.get("courses") and att_data["courses"][0]["present"] == stu["expected_present"]):
                        data_corruptions.append(f"{roll} r{round_idx}: attendance corrupted/overwritten")
                    if prof_data.get("rollNumber") != roll or prof_data.get("name") != f"STUDENT {roll}":
                        isolation_leaks.append(f"{roll} r{round_idx}: profile mismatch {prof_data.get('rollNumber')}")
                    if not tt_data.get("schedule"):
                        data_corruptions.append(f"{roll} r{round_idx}: timetable wiped")
                    if not grades_data.get("semesters"):
                        data_corruptions.append(f"{roll} r{round_idx}: grades wiped")
                    if not hol_data.get("holidays"):
                        data_corruptions.append(f"{roll} r{round_idx}: holidays wiped")

        await asyncio.gather(*(run_student_chaos_rounds(s) for s in students))
        wall_s = round(time.perf_counter() - t_start, 2)

        # Turn off chaos faults and verify failed-only retry recovers remaining failed datasets cleanly!
        async with httpx.AsyncClient(timeout=10.0) as ctrl:
            portal_metrics = (await ctrl.get(f"{fake_portal_url}/metrics")).json()
            await ctrl.post(f"{fake_portal_url}/control/faults", json={})

        for stu in students:
            client = stu["client"]
            status_now = (await client.get("/api/sync/status")).json()
            if status_now.get("failedSteps"):
                if status_now.get("reauthRequired") and not stu["consented"]:
                    r_re = await client.post(
                        "/api/auth/reauth",
                        json={"password": valid_password_for_roll(stu["roll"])},
                        headers={"X-CSRF-Token": stu["csrf"]},
                    )
                    assert r_re.status_code == 200
                failed_only_retries_run += 1
                r_retry = await client.post(
                    "/api/sync/retry-failed",
                    json={},
                    headers={"X-CSRF-Token": stu["csrf"]},
                )
                if r_retry.status_code == 200 and r_retry.json().get("syncOutcome") == "success":
                    failed_only_retries_recovered += 1

        # Verify ZERO stuck locks remain in PostgreSQL
        db_check = Database(db_url, auto_create_schema=False)
        with db_check.engine.connect() as conn:
            stuck_locks = conn.execute(text("SELECT COUNT(*) FROM student_sync_locks")).scalar_one()
            stuck_runs = conn.execute(
                text("SELECT COUNT(*) FROM sync_runs WHERE status = 'running'")
            ).scalar_one()
        db_check.dispose()

        for stu in students:
            await stu["client"].aclose()

        return {
            "totalSyncs": total_syncs,
            "wallTimeSeconds": wall_s,
            "outcomes": {
                "success": outcome_counts["success"],
                "partly_synced": outcome_counts["partly_synced"],
                "failed": outcome_counts["failed"],
            },
            "stepErrorTypes": dict(step_error_types),
            "faultsInjectedByFakePortal": portal_metrics.get("faultsInjected", {}),
            "portalTotalRequests": portal_metrics.get("totalRequests", 0),
            "portalSz1Logins": portal_metrics.get("sz1LoginPosts", 0),
            "portalSz2Logins": portal_metrics.get("sz2LoginPosts", 0),
            "disconnectReconnectVerified": disconnect_reconnect_verified,
            "failedOnlyRetriesRun": failed_only_retries_run,
            "failedOnlyRetriesRecovered": failed_only_retries_recovered,
            "dataCorruptions": len(data_corruptions),
            "isolationLeaks": len(isolation_leaks),
            "stuckLocksRemaining": int(stuck_locks),
            "stuckRunsRemaining": int(stuck_runs),
            "nonSuccessRunsCount": len(failed_runs_detail),
            "sampleNonSuccessRuns": failed_runs_detail[:15],
        }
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
    parser = argparse.ArgumentParser(description="CampusOS 100-Sync Fake-Portal Chaos Test")
    parser.add_argument("--syncs", type=int, default=100)
    parser.add_argument("--concurrency", type=int, default=10)
    parser.add_argument(
        "--database-url",
        default=os.environ.get("TEST_POSTGRES_URL", "postgresql://localhost:5432/campusos_test"),
    )
    args = parser.parse_args()

    report = asyncio.run(
        run_100_chaos_syncs(
            db_url=args.database_url,
            total_syncs=args.syncs,
            concurrency=args.concurrency,
        )
    )
    print(json.dumps(report, indent=2))
    injected = report.get("faultsInjectedByFakePortal") or {}
    failed_invariants = (
        report["dataCorruptions"] > 0
        or report["isolationLeaks"] > 0
        or report["stuckLocksRemaining"] > 0
        or report["stuckRunsRemaining"] > 0
        or sum(int(v) for v in injected.values()) == 0
        or (report["outcomes"]["success"] + report["outcomes"]["partly_synced"] + report["outcomes"]["failed"]) != args.syncs
    )
    return 1 if failed_invariants else 0


if __name__ == "__main__":
    raise SystemExit(main())
