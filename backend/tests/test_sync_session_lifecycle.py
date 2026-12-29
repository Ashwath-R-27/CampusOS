"""End-to-end tests for sync cooldowns, post-login sync, stale-data background sync,
rolling 400-day DB sessions, encrypted password consent & password-changed protection,
server restarts, DB-stored posters, logout / logout-all / account deletion, and cookie domain.
"""

from __future__ import annotations

import io
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest
from cryptography.fernet import Fernet
from PIL import Image
from sqlalchemy import text

from app.cli import create_super_admin_cli
from app.config import Settings
from app.db.database import Database
from app.main import create_app
from app.portal.client import (
    AsyncPortalSessions,
    InvalidCredentialsError,
    PortalConfig,
    PortalSessions,
)
from tests.helpers import (
    CURRENT_PRIVACY_VERSION,
    TEST_POSTGRES_URL,
    CsrfTestClient,
    make_clean_pg_db,
)


def _dummy_sync_sessions(roll: str) -> PortalSessions:
    return PortalSessions(
        roll_number=roll,
        sz1=MagicMock(),
        sz2=MagicMock(),
        sz1_lock=threading.Lock(),
        sz2_lock=threading.Lock(),
        delay_seconds=0.0,
    )


def _dummy_async_cookie_sessions(roll: str, tag: str = "1") -> AsyncPortalSessions:
    cfg = PortalConfig(delay_seconds=0.0, max_retries=1, retry_base_delay_seconds=0.01)
    c1 = httpx.AsyncClient()
    c2 = httpx.AsyncClient()
    c1.cookies.set("ASP.NET_SessionId", f"sz1-{roll}-{tag}", domain="ecampus.psgtech.ac.in")
    c2.cookies.set("ASP.NET_SessionId", f"sz2-{roll}-{tag}", domain="ecampus.psgtech.ac.in")
    return AsyncPortalSessions(roll_number=roll, sz1=c1, sz2=c2, delay_seconds=0.0, config=cfg)


def _make_jpeg_with_exif() -> bytes:
    img = Image.new("RGB", (64, 64), color=(30, 120, 220))
    exif = Image.Exif()
    exif[0x013B] = "Secret Photographer PII"
    exif[0x010E] = "Sensitive GPS Location"
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())
    return buf.getvalue()


def _make_app(
    *,
    db: Database | None = None,
    encryption_key: str | None = None,
    csrf_secret: str = "test-csrf-secret-key-at-least-32-characters-long",
    cookie_secure: bool = False,
    cookie_domain: str = "",
    manual_sync_cooldown_seconds: int = 600,
    failed_retry_cooldown_seconds: int = 60,
    auto_sync_stale_hours: float = 6.0,
    session_ttl_days: int = 400,
    session_roll_interval_seconds: int = 3600,
):
    enc = encryption_key or Fernet.generate_key().decode()
    settings = Settings(
        app_env="test",
        database_url=TEST_POSTGRES_URL,
        frontend_origin="http://localhost:3000",
        encryption_key=enc,
        csrf_secret=csrf_secret,
        cookie_secure=cookie_secure,
        cookie_domain=cookie_domain,
        manual_sync_cooldown_seconds=manual_sync_cooldown_seconds,
        failed_retry_cooldown_seconds=failed_retry_cooldown_seconds,
        auto_sync_stale_hours=auto_sync_stale_hours,
        session_ttl_days=session_ttl_days,
        session_roll_interval_seconds=session_roll_interval_seconds,
        sync_heartbeat_interval_seconds=1.0,
        sync_stale_timeout_seconds=30.0,
    )
    db_inst = db if db is not None else make_clean_pg_db()
    app = create_app(settings_override=settings, db_override=db_inst)
    return app, db_inst, settings


def _patch_all_sync_fetchers(
    *,
    fail_holidays: bool = False,
    holiday_name: str = "Pongal",
    call_counter: dict[str, int] | None = None,
):
    """Returns a context-manager stack patching both sync and async fetchers."""
    from contextlib import ExitStack

    def _bump(key: str) -> None:
        if call_counter is not None:
            call_counter[key] = call_counter.get(key, 0) + 1

    def _profile(*args, **kwargs):
        _bump("profile")
        return (
            {
                "status": "ready",
                "data": {
                    "name": "TEST STUDENT",
                    "rollNumber": "25Z001",
                    "programme": "Computer Science and Engineering",
                    "batch": "2025-2029",
                    "semesterNumber": 3,
                    "semesterLabel": "Semester 3",
                },
            },
            None,
        )

    def _grades(*args, **kwargs):
        _bump("grades")
        return ({"status": "ready", "data": {"semesters": [], "cgpa": 9.1}}, "")

    def _courses(*args, **kwargs):
        _bump("courses")
        return (
            {
                "status": "ready",
                "data": {
                    "courses": [{"code": "23Z301", "name": "Linear Algebra", "credits": 4}],
                    "totalCredits": 4,
                    "courseCount": 1,
                },
            }
        )

    def _timetable(*args, **kwargs):
        _bump("timetable")
        return ({"status": "ready", "data": {"periods": [], "courses": {}, "schedule": []}})

    def _internal_marks(*args, **kwargs):
        _bump("internal_marks")
        return ({"status": "ready", "data": {"courses": []}})

    def _ca_timetable(*args, **kwargs):
        _bump("ca_timetable")
        return ({"status": "ready", "data": []})

    def _exam_timetable(*args, **kwargs):
        _bump("exam_timetable")
        return ({"status": "ready", "data": []})

    def _seating(*args, **kwargs):
        _bump("seating")
        return ({"status": "not_published", "data": [], "message": "Yet to be Published"})

    def _attendance(*args, **kwargs):
        _bump("attendance")
        return (
            {
                "status": "ready",
                "data": {
                    "lastSyncedDate": "2026-12-09",
                    "hasPerDayRecords": False,
                    "courses": [
                        {
                            "courseCode": "23Z301",
                            "courseName": "Linear Algebra",
                            "total": 40,
                            "present": 36,
                            "exempted": 0,
                            "absent": 4,
                            "percentage": 90.0,
                        }
                    ],
                },
            }
        )

    def _holidays(*args, **kwargs):
        _bump("holidays")
        if fail_holidays:
            return {"status": "error", "data": None, "message": "Portal timeout"}
        return {
            "status": "ready",
            "data": {
                "holidays": [{"date": "2027-01-14", "name": holiday_name}],
                "lastWorkingDay": "2026-11-30",
            },
        }

    async def _a_profile(*args, **kwargs):
        return _profile(*args, **kwargs)

    async def _a_grades(*args, **kwargs):
        return _grades(*args, **kwargs)

    async def _a_courses(*args, **kwargs):
        return _courses(*args, **kwargs)

    async def _a_timetable(*args, **kwargs):
        return _timetable(*args, **kwargs)

    async def _a_internal_marks(*args, **kwargs):
        return _internal_marks(*args, **kwargs)

    async def _a_ca_timetable(*args, **kwargs):
        return _ca_timetable(*args, **kwargs)

    async def _a_exam_timetable(*args, **kwargs):
        return _exam_timetable(*args, **kwargs)

    async def _a_seating(*args, **kwargs):
        return _seating(*args, **kwargs)

    async def _a_attendance(*args, **kwargs):
        return _attendance(*args, **kwargs)

    async def _a_holidays(*args, **kwargs):
        return _holidays(*args, **kwargs)

    stack = ExitStack()
    patches = [
        ("app.sync_manager.fetch_profile_and_photo", _profile),
        ("app.sync_manager.fetch_grades", _grades),
        ("app.sync_manager.fetch_courses", _courses),
        ("app.sync_manager.fetch_timetable", _timetable),
        ("app.sync_manager.fetch_internal_marks", _internal_marks),
        ("app.sync_manager.fetch_ca_timetable", _ca_timetable),
        ("app.sync_manager.fetch_exam_timetable", _exam_timetable),
        ("app.sync_manager.fetch_seating", _seating),
        ("app.sync_manager.fetch_attendance", _attendance),
        ("app.sync_manager.fetch_holidays", _holidays),
        ("app.sync_manager.async_fetch_profile_and_photo", _a_profile),
        ("app.sync_manager.async_fetch_grades", _a_grades),
        ("app.sync_manager.async_fetch_courses", _a_courses),
        ("app.sync_manager.async_fetch_timetable", _a_timetable),
        ("app.sync_manager.async_fetch_internal_marks", _a_internal_marks),
        ("app.sync_manager.async_fetch_ca_timetable", _a_ca_timetable),
        ("app.sync_manager.async_fetch_exam_timetable", _a_exam_timetable),
        ("app.sync_manager.async_fetch_seating", _a_seating),
        ("app.sync_manager.async_fetch_attendance", _a_attendance),
        ("app.sync_manager.async_fetch_holidays", _a_holidays),
    ]
    for target, fn in patches:
        stack.enter_context(patch(target, side_effect=fn))
    return stack


def _login(
    client: CsrfTestClient,
    roll: str = "25Z001",
    password: str = "pw",
    *,
    store_credential: bool = False,
    use_async_sessions: bool = False,
    tag: str = "1",
):
    factory = (
        (lambda r, *a, **k: _dummy_async_cookie_sessions(r, tag=tag))
        if use_async_sessions
        else (lambda r, *a, **k: _dummy_sync_sessions(r))
    )
    with patch("app.main.async_authenticate_portals", side_effect=factory):
        return client.post(
            "/api/auth/login",
            json={
                "rollNumber": roll,
                "password": password,
                "storeCredentialForResync": store_credential,
                "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
            },
        )


def _wait_for_sync_idle(client: CsrfTestClient, timeout_s: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout_s
    last = {}
    while time.monotonic() < deadline:
        r = client.get("/api/sync/status")
        assert r.status_code == 200
        last = r.json()
        if not last.get("isRunning"):
            return last
        time.sleep(0.05)
    raise AssertionError(f"Sync did not finish in {timeout_s}s; last={last}")


# ---------------------------------------------------------------------------
# 1. Manual Sync 10-Minute Cooldown Across Refresh & Second Device
# ---------------------------------------------------------------------------


def test_manual_sync_cooldown_10_min_enforced_across_refresh_and_second_device():
    app, db, _ = _make_app(manual_sync_cooldown_seconds=600, failed_retry_cooldown_seconds=60)
    dev1 = CsrfTestClient(app)
    dev2 = CsrfTestClient(app)

    assert _login(dev1, "25Z001", tag="d1").status_code == 200
    assert _login(dev2, "25Z001", tag="d2").status_code == 200

    calls: dict[str, int] = {}
    with _patch_all_sync_fetchers(call_counter=calls):
        # Complete initial post-login sync on both devices
        r_login1 = dev1.get("/api/sync/stream")
        assert r_login1.status_code == 200
        assert '"syncOutcome": "success"' in r_login1.text

        r_login2 = dev2.get("/api/sync/stream")
        assert r_login2.status_code == 200
        assert '"syncOutcome": "success"' in r_login2.text

        # Post-login sync does NOT trigger the 10-minute manual sync cooldown
        me_before = dev1.get("/api/auth/me").json()
        assert me_before["loginSyncPending"] is False
        assert me_before["manualSyncCooldownSeconds"] == 0

        # 1st manual sync succeeds and activates the 10-minute cooldown
        r_manual = dev1.get("/api/sync/stream")
        assert r_manual.status_code == 200
        assert '"syncOutcome": "success"' in r_manual.text

        me_after = dev1.get("/api/auth/me").json()
        assert 550 <= me_after["manualSyncCooldownSeconds"] <= 600
        assert me_after["manualSyncCooldownUntil"] is not None

        # Refreshing / retrying immediately on Device 1 is blocked with 429 sync_cooldown
        calls_before_block = dict(calls)
        r_blocked_1 = dev1.get("/api/sync/stream")
        assert r_blocked_1.status_code == 429
        detail1 = r_blocked_1.json()["detail"]
        assert detail1["code"] == "sync_cooldown"
        assert 550 <= detail1["retryAfter"] <= 600
        assert detail1["cooldownUntil"] is not None

        # Second device (different browser/session) is ALSO blocked by server-enforced DB cooldown
        me_dev2 = dev2.get("/api/auth/me").json()
        assert 550 <= me_dev2["manualSyncCooldownSeconds"] <= 600
        r_blocked_2 = dev2.get("/api/sync/stream")
        assert r_blocked_2.status_code == 429
        assert r_blocked_2.json()["detail"]["code"] == "sync_cooldown"

        # Zero portal fetches occurred during blocked requests
        assert calls == calls_before_block

        # Backdate last_manual_sync_at > 10 minutes -> cooldown expires and manual sync works again
        eleven_min_ago = (datetime.now(timezone.utc) - timedelta(minutes=11)).isoformat()
        with db.engine.begin() as conn:
            conn.execute(
                text("UPDATE students SET last_manual_sync_at = :ts WHERE roll_number = '25Z001'"),
                {"ts": eleven_min_ago},
            )

        assert dev2.get("/api/auth/me").json()["manualSyncCooldownSeconds"] == 0
        r_allowed = dev2.get("/api/sync/stream")
        assert r_allowed.status_code == 200
        assert '"syncOutcome": "success"' in r_allowed.text


# ---------------------------------------------------------------------------
# 2. Failed Items Retry Cooldown (1 Minute)
# ---------------------------------------------------------------------------


def test_failed_items_can_be_retried_after_1_minute_cooldown():
    app, db, _ = _make_app(manual_sync_cooldown_seconds=600, failed_retry_cooldown_seconds=60)
    client = CsrfTestClient(app)
    assert _login(client, "25Z001").status_code == 200

    calls: dict[str, int] = {}
    with _patch_all_sync_fetchers(fail_holidays=True, call_counter=calls):
        r1 = client.get("/api/sync/stream")
        assert r1.status_code == 200
        assert '"syncOutcome": "partly_synced"' in r1.text

    status1 = client.get("/api/sync/status").json()
    assert status1["failedSteps"] == ["holidays"]
    assert 1 <= status1["failedRetryCooldownSeconds"] <= 60
    assert status1["manualSyncCooldownSeconds"] == 0

    # Immediate retry attempts across all retry endpoints are blocked for 1 minute
    calls_before = dict(calls)
    with _patch_all_sync_fetchers(fail_holidays=False, call_counter=calls):
        r_retry_post = client.post("/api/sync/retry-failed")
        assert r_retry_post.status_code == 429
        assert r_retry_post.json()["detail"]["code"] == "retry_cooldown"
        assert 1 <= r_retry_post.json()["detail"]["retryAfter"] <= 60

        r_retry_step = client.post("/api/sync/retry/holidays")
        assert r_retry_step.status_code == 429
        assert r_retry_step.json()["detail"]["code"] == "retry_cooldown"

        r_retry_sse = client.get("/api/sync/stream?mode=retry_failed")
        assert r_retry_sse.status_code == 429
        assert r_retry_sse.json()["detail"]["code"] == "retry_cooldown"

        assert calls == calls_before

        # Backdate last_failed_sync_at > 60s -> retrying failed items succeeds!
        over_one_min_ago = (datetime.now(timezone.utc) - timedelta(seconds=65)).isoformat()
        with db.engine.begin() as conn:
            conn.execute(
                text("UPDATE students SET last_failed_sync_at = :ts WHERE roll_number = '25Z001'"),
                {"ts": over_one_min_ago},
            )

        r_retry_ok = client.get("/api/sync/stream?mode=retry_failed")
        assert r_retry_ok.status_code == 200
        assert '"syncOutcome": "success"' in r_retry_ok.text

    status2 = client.get("/api/sync/status").json()
    assert status2["failedSteps"] == []
    assert status2["failedRetryCooldownSeconds"] == 0


# ---------------------------------------------------------------------------
# 3. Every Login After Logout Runs Full Sync Regardless of Cooldown (One-Time)
# ---------------------------------------------------------------------------


def test_login_after_logout_runs_full_sync_regardless_of_active_cooldown_and_bypass_is_one_time():
    app, _, _ = _make_app(manual_sync_cooldown_seconds=600, failed_retry_cooldown_seconds=60)
    client = CsrfTestClient(app)

    assert _login(client, "25Z001").status_code == 200
    with _patch_all_sync_fetchers():
        assert client.get("/api/sync/stream").status_code == 200  # post-login sync
        assert client.get("/api/sync/stream").status_code == 200  # manual sync -> activates 10m cooldown
        assert client.get("/api/sync/stream").status_code == 429  # cooldown active!

    # Logout, then login again
    assert client.post("/api/auth/logout").status_code == 200
    relogin = _login(client, "25Z001")
    assert relogin.status_code == 200
    body = relogin.json()
    assert body["loginSyncPending"] is True
    assert body["manualSyncCooldownSeconds"] > 500

    with _patch_all_sync_fetchers():
        # Post-login full sync succeeds immediately despite active 10-minute cooldown
        r_post_login = client.get("/api/sync/stream")
        assert r_post_login.status_code == 200
        assert '"syncOutcome": "success"' in r_post_login.text

        # Bypass is strictly one-time: loginSyncPending is now False and manual cooldown still applies
        me = client.get("/api/auth/me").json()
        assert me["loginSyncPending"] is False
        assert me["manualSyncCooldownSeconds"] > 500

        r_second = client.get("/api/sync/stream")
        assert r_second.status_code == 429
        assert r_second.json()["detail"]["code"] == "sync_cooldown"


# ---------------------------------------------------------------------------
# 4. Stale-Data Background Sync (> Configurable Hours) Serving Saved Data
# ---------------------------------------------------------------------------


def test_stale_data_background_sync_respects_configurable_threshold_and_serves_saved_data():
    app, db, _ = _make_app(
        auto_sync_stale_hours=2.0,
        manual_sync_cooldown_seconds=600,
    )
    with CsrfTestClient(app) as client:
        assert _login(client, "25Z001", store_credential=True, use_async_sessions=True).status_code == 200
        with _patch_all_sync_fetchers(holiday_name="Initial Holiday"):
            assert client.get("/api/sync/stream").status_code == 200

        # Fresh data: auto sync does not trigger and reports configured 2h threshold
        me_fresh = client.get("/api/auth/me").json()
        assert me_fresh["staleSyncThresholdHours"] == 2.0
        assert me_fresh["isDataStale"] is False

        calls_fresh: dict[str, int] = {}
        with _patch_all_sync_fetchers(call_counter=calls_fresh):
            r_fresh = client.post("/api/sync/auto")
            assert r_fresh.status_code == 200
            assert r_fresh.json()["started"] is False
            assert r_fresh.json()["reason"] == "fresh"
            assert calls_fresh == {}

        # Backdate last_successful_sync_at > 2 hours AND expire portal cookies (tab left open)
        stale_ts = (datetime.now(timezone.utc) - timedelta(hours=2, minutes=30)).isoformat()
        with db.engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE students SET last_successful_sync_at = :ts, last_synced_at = :ts "
                    "WHERE roll_number = '25Z001'"
                ),
                {"ts": stale_ts},
            )
            conn.execute(text("DELETE FROM portal_sessions WHERE roll_number = '25Z001'"))

        # Saved data remains immediately readable & student stays logged in
        assert client.get("/api/auth/me").json()["isDataStale"] is True
        saved_holidays = client.get("/api/student/holidays")
        assert saved_holidays.status_code == 200
        assert any(
            h["name"] == "Initial Holiday" for h in saved_holidays.json()["data"]["holidays"]
        )

        # Trigger background stale sync -> 202 Accepted, re-auths once via consented encrypted password
        auth_calls = 0

        def _reauth_portal(roll, pw, *a, **k):
            nonlocal auth_calls
            auth_calls += 1
            assert pw == "pw"
            return _dummy_async_cookie_sessions(roll, tag="auto")

        with (
            patch("app.main.async_authenticate_portals", side_effect=_reauth_portal),
            _patch_all_sync_fetchers(holiday_name="Updated Holiday"),
        ):
            r_auto = client.post("/api/sync/auto")
            assert r_auto.status_code == 202
            auto_body = r_auto.json()
            assert auto_body["started"] is True
            assert auto_body["runId"]

            # Attach via SSE until completion
            r_attach = client.get(f"/api/sync/stream?mode=attach&run_id={auto_body['runId']}")
            assert r_attach.status_code == 200
            assert '"syncOutcome": "success"' in r_attach.text

            final_status = _wait_for_sync_idle(client)
            assert final_status["isDataStale"] is False
            assert final_status["manualSyncCooldownSeconds"] == 0

        assert auth_calls == 1
        refreshed = client.get("/api/student/holidays").json()
        assert any(h["name"] == "Updated Holiday" for h in refreshed["data"]["holidays"])


# ---------------------------------------------------------------------------
# 5. Stay Logged In: Rolling 400-Day HttpOnly Secure Cookie, Expired Portal Never Logs Out, No-Consent Prompt
# ---------------------------------------------------------------------------


def test_stay_logged_in_rolling_400d_cookie_expired_portal_no_logout_and_no_consent():
    app, db, _ = _make_app(
        cookie_secure=True,
        session_ttl_days=400,
        session_roll_interval_seconds=0,
        auto_sync_stale_hours=6.0,
    )
    # HTTPS base_url so TestClient sends back Secure cookies automatically
    client = CsrfTestClient(app, base_url="https://testserver")

    login_resp = _login(client, "25Z001", store_credential=False, use_async_sessions=True)
    assert login_resp.status_code == 200
    assert login_resp.json()["hasStoredCredential"] is False

    set_cookies = login_resp.headers.get_list("set-cookie")
    session_cookie_hdr = next(c for c in set_cookies if c.startswith("ecampus_session="))
    lower_hdr = session_cookie_hdr.lower()
    assert "httponly" in lower_hdr
    assert "secure" in lower_hdr
    assert "max-age=34560000" in lower_hdr

    # Verify DB stores NO encrypted password and expires ~400 days ahead
    with db.engine.connect() as conn:
        row = conn.execute(
            text("SELECT encrypted_password, expires_at FROM sessions WHERE roll_number = '25Z001'")
        ).mappings().first()
    assert row is not None
    assert row["encrypted_password"] is None
    initial_exp = datetime.fromisoformat(row["expires_at"])
    assert (initial_exp - datetime.now(timezone.utc)).days >= 399

    # Run initial post-login sync so ephemeral password is discarded
    with _patch_all_sync_fetchers():
        assert client.get("/api/sync/stream").status_code == 200

    # Delete portal_sessions (expired college portal session) and backdate DB session expiry by 10 days
    older_exp = (datetime.now(timezone.utc) + timedelta(days=390)).isoformat()
    older_seen = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
    with db.engine.begin() as conn:
        conn.execute(text("DELETE FROM portal_sessions WHERE roll_number = '25Z001'"))
        conn.execute(
            text(
                "UPDATE sessions SET expires_at = :exp, last_seen_at = :seen "
                "WHERE roll_number = '25Z001'"
            ),
            {"exp": older_exp, "seen": older_seen},
        )

    # Expired portal session MUST NOT log the student out of CampusOS, and rolling cookie refreshes expiry
    me_resp = client.get("/api/auth/me")
    assert me_resp.status_code == 200
    assert me_resp.json()["authenticated"] is True
    assert me_resp.json()["hasLivePortalSession"] is False
    rolled_cookies = me_resp.headers.get_list("set-cookie")
    assert any(
        c.startswith("ecampus_session=") and "max-age=34560000" in c.lower()
        for c in rolled_cookies
    )
    with db.engine.connect() as conn:
        new_exp_str = conn.execute(
            text("SELECT expires_at FROM sessions WHERE roll_number = '25Z001'")
        ).scalar()
    assert datetime.fromisoformat(new_exp_str) > datetime.fromisoformat(older_exp)
    assert client.get("/api/student/profile").status_code == 200

    # Make data stale (> 6h) without stored password consent -> auto-sync asks for password, 0 portal calls
    stale_ts = (datetime.now(timezone.utc) - timedelta(hours=7)).isoformat()
    with db.engine.begin() as conn:
        conn.execute(
            text("UPDATE students SET last_successful_sync_at = :ts WHERE roll_number = '25Z001'"),
            {"ts": stale_ts},
        )

    portal_auth_calls = 0

    def _portal_auth_spy(roll, pw, *a, **k):
        nonlocal portal_auth_calls
        portal_auth_calls += 1
        return _dummy_async_cookie_sessions(roll, tag="reauth")

    with patch("app.main.async_authenticate_portals", side_effect=_portal_auth_spy):
        auto_no_consent = client.post("/api/sync/auto")
        assert auto_no_consent.status_code == 200
        assert auto_no_consent.json()["started"] is False
        assert auto_no_consent.json()["reason"] == "reauth_required"
        assert auto_no_consent.json()["reauthRequired"] is True
        assert portal_auth_calls == 0
        # Still logged in to CampusOS!
        assert client.get("/api/auth/me").status_code == 200

        # Student enters password only when sync is needed (without saving it)
        reauth_r = client.post(
            "/api/auth/reauth",
            json={"password": "pw", "storeCredentialForResync": False},
        )
        assert reauth_r.status_code == 200
        assert reauth_r.json()["hasStoredCredential"] is False
        assert portal_auth_calls == 1

    with db.engine.connect() as conn:
        assert (
            conn.execute(
                text("SELECT encrypted_password FROM sessions WHERE roll_number = '25Z001'")
            ).scalar()
            is None
        )


# ---------------------------------------------------------------------------
# 6. Portal Password Changed: Wipe Stored Password, Ask New One, Never Retry
# ---------------------------------------------------------------------------


def test_changed_portal_password_wipes_stored_password_asks_new_one_and_never_retries():
    app, db, _ = _make_app(auto_sync_stale_hours=6.0)
    with CsrfTestClient(app) as client:
        assert _login(client, "25Z001", password="old-pw", store_credential=True, use_async_sessions=True).status_code == 200
        with _patch_all_sync_fetchers():
            assert client.get("/api/sync/stream").status_code == 200

        # Confirm encrypted password is stored in DB
        with db.engine.connect() as conn:
            row0 = conn.execute(
                text("SELECT encrypted_password, password_invalidated FROM sessions WHERE roll_number = '25Z001'")
            ).mappings().first()
        assert row0 is not None
        assert row0["encrypted_password"] is not None
        assert row0["password_invalidated"] == 0

        # Expire portal cookies and mark data stale
        stale_ts = (datetime.now(timezone.utc) - timedelta(hours=7)).isoformat()
        with db.engine.begin() as conn:
            conn.execute(text("DELETE FROM portal_sessions WHERE roll_number = '25Z001'"))
            conn.execute(
                text("UPDATE students SET last_successful_sync_at = :ts WHERE roll_number = '25Z001'"),
                {"ts": stale_ts},
            )

        auth_attempts = 0

        def _reject_old_pw(roll, pw, *a, **k):
            nonlocal auth_attempts
            auth_attempts += 1
            if pw != "new-pw":
                raise InvalidCredentialsError("Invalid credentials")
            return _dummy_async_cookie_sessions(roll, tag="new")

        with patch("app.main.async_authenticate_portals", side_effect=_reject_old_pw):
            # First stale sync detects changed password -> tries ONCE, wipes stored pw, sets flag
            r1 = client.post("/api/sync/auto")
            assert r1.status_code == 200
            assert r1.json()["started"] is False
            assert r1.json()["reason"] == "password_changed"
            assert r1.json()["passwordChangedRequired"] is True
            assert auth_attempts == 1

            # DB password wiped and password_invalidated = 1; student stays logged in!
            with db.engine.connect() as conn:
                row1 = conn.execute(
                    text("SELECT encrypted_password, password_invalidated FROM sessions WHERE roll_number = '25Z001'")
                ).mappings().first()
            assert row1["encrypted_password"] is None
            assert row1["password_invalidated"] == 1

            me = client.get("/api/auth/me").json()
            assert me["authenticated"] is True
            assert me["hasStoredCredential"] is False
            assert me["passwordChangedRequired"] is True

            # Repeated auto-sync and manual sync NEVER retry the old password (0 more portal auth calls!)
            r2 = client.post("/api/sync/auto")
            assert r2.status_code == 200
            assert r2.json()["reason"] == "password_changed"
            assert auth_attempts == 1

            r_stream = client.get("/api/sync/stream")
            assert r_stream.status_code == 401
            assert r_stream.json()["detail"]["code"] == "password_changed"
            assert auth_attempts == 1

            # Student enters new password via /api/auth/reauth with consent -> recovers cleanly
            r_reauth = client.post(
                "/api/auth/reauth",
                json={"password": "new-pw", "storeCredentialForResync": True},
            )
            assert r_reauth.status_code == 200
            assert r_reauth.json()["hasStoredCredential"] is True
            assert r_reauth.json()["passwordChangedRequired"] is False
            assert auth_attempts == 2

        with db.engine.connect() as conn:
            row2 = conn.execute(
                text("SELECT encrypted_password, password_invalidated FROM sessions WHERE roll_number = '25Z001'")
            ).mappings().first()
        assert row2["encrypted_password"] is not None
        assert row2["password_invalidated"] == 0

        with _patch_all_sync_fetchers():
            r_auto_ok = client.post("/api/sync/auto")
            assert r_auto_ok.status_code == 202
            _wait_for_sync_idle(client)
            assert client.get("/api/auth/me").json()["isDataStale"] is False


# ---------------------------------------------------------------------------
# 7. Server Restart Preserves Sessions, Cooldowns, and DB-Stored Event Posters
# ---------------------------------------------------------------------------


def test_server_restart_preserves_sessions_cooldowns_and_db_event_posters(tmp_path: Path):
    shared_enc_key = Fernet.generate_key().decode()
    shared_csrf = "shared-restart-csrf-secret-at-least-32-chars"

    # --- Boot Instance 1 ---
    app1, db1, _ = _make_app(
        encryption_key=shared_enc_key,
        csrf_secret=shared_csrf,
        manual_sync_cooldown_seconds=600,
    )
    student1 = CsrfTestClient(app1)
    assert _login(student1, "25Z001", store_credential=True, use_async_sessions=True).status_code == 200
    with _patch_all_sync_fetchers():
        assert student1.get("/api/sync/stream").status_code == 200  # post-login sync
        assert student1.get("/api/sync/stream").status_code == 200  # manual sync -> 10-min cooldown

    # Create super admin & upload event with EXIF-tagged JPEG poster stored in PostgreSQL
    assert (
        create_super_admin_cli(
            db1,
            username="rootadmin",
            display_name="Root Admin",
            password="StrongPassword!2026",
        )
        == 0
    )
    admin1 = CsrfTestClient(app1)
    assert (
        admin1.post(
            "/api/admin/auth/login",
            json={"username": "rootadmin", "password": "StrongPassword!2026"},
        ).status_code
        == 200
    )
    ev_resp = admin1.post(
        "/api/admin/events",
        data={
            "title": "Restart Persistence Expo",
            "description": "Stored in Neon PostgreSQL",
            "eventDate": "2026-12-31",
            "eventTime": "10:00",
            "openToAll": "true",
            "departments": "[]",
            "years": "[]",
        },
        files={"poster": ("poster.jpg", _make_jpeg_with_exif(), "image/jpeg")},
    )
    assert ev_resp.status_code == 201
    event_id = ev_resp.json()["event"]["id"]

    # Confirm poster bytes live in PostgreSQL and NOTHING was written to tmp_path
    with db1.engine.connect() as conn:
        poster_len = conn.execute(
            text("SELECT octet_length(poster_bytes) FROM events WHERE id = :id"),
            {"id": event_id},
        ).scalar()
    assert poster_len and poster_len > 0
    assert list(tmp_path.iterdir()) == []

    # Save browser cookies before simulating full backend restart
    saved_student_cookies = dict(student1.cookies)
    saved_admin_cookies = dict(admin1.cookies)

    # --- Simulate Full Render Instance Restart (brand-new DB handle & empty in-memory state) ---
    db2 = Database(TEST_POSTGRES_URL, pool_size=4, max_overflow=6, auto_create_schema=False)
    app2, _, _ = _make_app(
        db=db2,
        encryption_key=shared_enc_key,
        csrf_secret=shared_csrf,
        manual_sync_cooldown_seconds=600,
    )

    student2 = CsrfTestClient(app2)
    for k, v in saved_student_cookies.items():
        student2.cookies.set(k, v)

    # Student remains logged in with live DB portal cookies and active 10-min cooldown!
    me2 = student2.get("/api/auth/me")
    assert me2.status_code == 200
    me2_json = me2.json()
    assert me2_json["authenticated"] is True
    assert me2_json["rollNumber"] == "25Z001"
    assert me2_json["hasLivePortalSession"] is True
    assert 550 <= me2_json["manualSyncCooldownSeconds"] <= 600

    blocked_after_restart = student2.get("/api/sync/stream")
    assert blocked_after_restart.status_code == 429
    assert blocked_after_restart.json()["detail"]["code"] == "sync_cooldown"

    # Event poster served directly from PostgreSQL with EXIF stripped
    poster_resp = student2.get(f"/api/student/events/{event_id}/poster")
    assert poster_resp.status_code == 200
    assert poster_resp.headers["content-type"].startswith("image/jpeg")
    assert b"Secret Photographer PII" not in poster_resp.content
    assert b"Sensitive GPS Location" not in poster_resp.content

    # Admin session also survived restart
    admin2 = CsrfTestClient(app2)
    for k, v in saved_admin_cookies.items():
        admin2.cookies.set(k, v)
    assert admin2.get("/api/admin/auth/me").status_code == 200


# ---------------------------------------------------------------------------
# 8. Logout (Single Device), Log Out of All Devices, and Delete My Account
# ---------------------------------------------------------------------------


def test_logout_single_device_logout_all_devices_and_delete_account():
    app, db, _ = _make_app()
    c1 = CsrfTestClient(app)
    c2 = CsrfTestClient(app)
    c3 = CsrfTestClient(app)

    assert _login(c1, "25Z001", store_credential=True, use_async_sessions=True, tag="1").status_code == 200
    assert _login(c2, "25Z001", store_credential=True, use_async_sessions=True, tag="2").status_code == 200
    assert _login(c3, "25Z001", store_credential=True, use_async_sessions=True, tag="3").status_code == 200

    with _patch_all_sync_fetchers():
        assert c1.get("/api/sync/stream").status_code == 200

    with db.engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM sessions WHERE roll_number = '25Z001'")).scalar() == 3
        assert conn.execute(text("SELECT COUNT(*) FROM portal_sessions WHERE roll_number = '25Z001'")).scalar() == 3

    # Single-device logout deletes ONLY Device 1's session, stored password, and portal cookies
    r_out1 = c1.post("/api/auth/logout")
    assert r_out1.status_code == 200
    assert c1.get("/api/auth/me").status_code == 401
    assert c2.get("/api/auth/me").status_code == 200
    assert c3.get("/api/auth/me").status_code == 200

    with db.engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM sessions WHERE roll_number = '25Z001'")).scalar() == 2
        assert conn.execute(text("SELECT COUNT(*) FROM portal_sessions WHERE roll_number = '25Z001'")).scalar() == 2

    # Log out of all devices revokes Device 2 and Device 3 and wipes all stored passwords
    r_all = c2.post("/api/auth/logout-all")
    assert r_all.status_code == 200
    assert r_all.json()["revokedSessions"] == 2
    assert c2.get("/api/auth/me").status_code == 401
    assert c3.get("/api/auth/me").status_code == 401

    with db.engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM sessions WHERE roll_number = '25Z001'")).scalar() == 0
        assert conn.execute(text("SELECT COUNT(*) FROM portal_sessions WHERE roll_number = '25Z001'")).scalar() == 0
        # Cached student datasets remain intact after logout-all
        assert conn.execute(text("SELECT COUNT(*) FROM dataset_snapshots WHERE roll_number = '25Z001'")).scalar() > 0

    # Delete My Account atomically removes student row, datasets, and sessions
    c4 = CsrfTestClient(app)
    assert _login(c4, "25Z001", store_credential=True, use_async_sessions=True, tag="4").status_code == 200
    del_resp = c4.delete("/api/student/account")
    assert del_resp.status_code == 200
    assert c4.get("/api/auth/me").status_code == 401

    with db.engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM students WHERE roll_number = '25Z001'")).scalar() == 0
        assert conn.execute(text("SELECT COUNT(*) FROM dataset_snapshots WHERE roll_number = '25Z001'")).scalar() == 0
        assert conn.execute(text("SELECT COUNT(*) FROM sessions WHERE roll_number = '25Z001'")).scalar() == 0


# ---------------------------------------------------------------------------
# 9. Cookie Domain (Same-Site Subdomains) & Production Validation
# ---------------------------------------------------------------------------


def test_cookie_domain_and_production_validation():
    app, _, _ = _make_app(cookie_domain=".campusos.example", cookie_secure=False)
    client = CsrfTestClient(app, base_url="http://api.campusos.example")

    login_r = _login(client, "25Z001")
    assert login_r.status_code == 200
    set_cookies = login_r.headers.get_list("set-cookie")
    assert any(
        c.startswith("ecampus_session=")
        and ("domain=.campusos.example" in c.lower() or "domain=campusos.example" in c.lower())
        for c in set_cookies
    )

    logout_r = client.post("/api/auth/logout")
    assert logout_r.status_code == 200
    del_cookies = logout_r.headers.get_list("set-cookie")
    assert any(
        c.startswith("ecampus_session=")
        and ("domain=.campusos.example" in c.lower() or "domain=campusos.example" in c.lower())
        and "max-age=0" in c.lower()
        for c in del_cookies
    )

    base_prod_kwargs = dict(
        app_env="production",
        database_url="postgresql://user:pass@ep-demo.neon.tech/campusos?sslmode=require",
        frontend_origin="https://app.campusos.example",
        encryption_key=Fernet.generate_key().decode(),
        csrf_secret="a-very-long-production-csrf-secret-value-123456",
        cookie_secure=True,
        portal_verify_tls=True,
        demo_mode="NO",
    )

    # Valid production settings with subdomain cookie_domain pass cleanly
    Settings(**base_prod_kwargs, cookie_domain=".campusos.example").validate_for_runtime()

    # Invalid cookie_domain formats are rejected
    for bad_domain in ("https://campusos.example", "campusos.example/api", "localhost", "bad domain"):
        with pytest.raises(RuntimeError, match="COOKIE_DOMAIN"):
            Settings(**base_prod_kwargs, cookie_domain=bad_domain).validate_for_runtime()

    # Non-positive AUTO_SYNC_STALE_HOURS is rejected
    with pytest.raises(RuntimeError, match="AUTO_SYNC_STALE_HOURS"):
        Settings(**base_prod_kwargs, auto_sync_stale_hours=0).validate_for_runtime()
