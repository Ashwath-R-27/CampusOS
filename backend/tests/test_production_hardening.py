"""Comprehensive production-hardening tests: PostgreSQL-only storage, failed-only rate limits,
trusted proxy IP, immediate async login without queue, portal connection safety cap,
1-sync-per-student, throttle pause, slow/down portal cached fallback, encrypted PostgreSQL
portal cookie isolation, CSRF, PII scrubbing, first-login privacy consent, and health checks.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest
import requests
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.db.models import portal_sessions_table
from app.logging_config import PIIRedactionFilter, redact_pii
from app.main import create_app
from app.portal.client import (
    AsyncPortalSessions,
    CaptchaRequiredError,
    InvalidCredentialsError,
    PortalChangedError,
    PortalConfig,
    PortalSessions,
    PortalThrottledError,
    PortalTimeoutError,
    PortalUnavailableError,
    login_studzone1,
)
from app.portal_runtime import PortalConnectionCap
from app.portal_session_store import PortalSessionStore
from app.security import CredentialCipher, extract_client_ip, parse_trusted_proxies
from app.sync_manager import execute_full_sync
from tests.helpers import (
    CURRENT_PRIVACY_VERSION,
    TEST_POSTGRES_URL,
    CsrfTestClient,
    make_clean_pg_db,
)


def _real_cookie_sessions(roll: str, cookie_val: str) -> PortalSessions:
    s1 = requests.Session()
    s2 = requests.Session()
    s1.cookies.set("ASP.NET_SessionId", f"sz1-{cookie_val}", domain="ecampus.psgtech.ac.in")
    s2.cookies.set("ASP.NET_SessionId", f"sz2-{cookie_val}", domain="ecampus.psgtech.ac.in")
    return PortalSessions(
        roll_number=roll,
        sz1=s1,
        sz2=s2,
        sz1_lock=threading.Lock(),
        sz2_lock=threading.Lock(),
        delay_seconds=0.0,
    )


def _real_async_cookie_sessions(roll: str, cookie_val: str) -> AsyncPortalSessions:
    c1 = httpx.AsyncClient()
    c2 = httpx.AsyncClient()
    c1.cookies.set("ASP.NET_SessionId", f"sz1-{cookie_val}", domain="ecampus.psgtech.ac.in")
    c2.cookies.set("ASP.NET_SessionId", f"sz2-{cookie_val}", domain="ecampus.psgtech.ac.in")
    return AsyncPortalSessions(
        roll_number=roll,
        sz1=c1,
        sz2=c2,
        delay_seconds=0.0,
    )


def _make_prod_test_app(
    tmp_path: Path,
    *,
    roll_max: int = 4,
    ip_max: int = 30,
    max_connections: int = 5,
    trusted_proxies: str = "127.0.0.1/32,10.0.0.0/8",
):
    key = Fernet.generate_key().decode()
    settings = Settings(
        app_env="test",
        database_url=TEST_POSTGRES_URL,
        posters_dir=str(tmp_path / "posters"),
        frontend_origin="http://localhost:3000",
        encryption_key=key,
        csrf_secret="test-csrf-secret-key-at-least-32-characters-long",
        cookie_secure=False,
        login_roll_max_failures=roll_max,
        login_ip_max_failures=ip_max,
        login_rate_limit_window_seconds=300,
        portal_max_connections=max_connections,
        trusted_proxy_cidrs=trusted_proxies,
    )
    db = make_clean_pg_db()
    app = create_app(settings_override=settings, db_override=db)
    return app, db, settings


# ---------------------------------------------------------------------------
# 1. Rate Limiter: Failed-Only, Shared Campus Wi-Fi Friendly, Trusted Proxy IP
# ---------------------------------------------------------------------------


def test_successful_logins_and_network_errors_never_trigger_rate_limit_on_shared_wifi(tmp_path: Path):
    app, _db, _ = _make_prod_test_app(tmp_path, roll_max=4, ip_max=6)
    wifi_headers = {"X-Real-IP": "203.0.113.50"}

    # 10 different students logging in successfully from the SAME college Wi-Fi IP -> ALL succeed immediately (200, no queue)!
    with patch(
        "app.main.async_authenticate_portals",
        side_effect=lambda r, *a, **k: _real_async_cookie_sessions(r, r),
    ):
        for i in range(10):
            c = CsrfTestClient(app)
            r = c.post(
                "/api/auth/login",
                json={
                    "rollNumber": f"25Z{100 + i}",
                    "password": "good-password",
                    "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
                },
                headers=wifi_headers,
            )
            assert r.status_code == 200, f"Shared Wi-Fi student {i} was falsely blocked: {r.text}"
            body = r.json()
            assert body["authenticated"] is True
            assert "queued" not in body
            assert "queuePosition" not in body

    # 8 transient portal outages + 6 slow timeouts -> NEVER burn failed-login attempts!
    with patch(
        "app.main.async_authenticate_portals",
        side_effect=PortalUnavailableError("Portal down"),
    ):
        c = CsrfTestClient(app)
        for _ in range(8):
            r = c.post(
                "/api/auth/login",
                json={
                    "rollNumber": "25Z500",
                    "password": "any",
                    "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
                },
                headers=wifi_headers,
            )
            assert r.status_code == 503
            assert r.json()["detail"]["code"] == "portal_unavailable"

    with patch(
        "app.main.async_authenticate_portals",
        side_effect=PortalTimeoutError("Portal timed out"),
    ):
        c = CsrfTestClient(app)
        for _ in range(6):
            r = c.post(
                "/api/auth/login",
                json={
                    "rollNumber": "25Z500",
                    "password": "any",
                    "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
                },
                headers=wifi_headers,
            )
            assert r.status_code == 504
            assert r.json()["detail"]["code"] == "portal_slow"

    # 6 CAPTCHA challenges -> NEVER burn login attempts!
    with patch(
        "app.main.async_authenticate_portals",
        side_effect=CaptchaRequiredError("CAPTCHA active"),
    ):
        c = CsrfTestClient(app)
        for _ in range(6):
            r = c.post(
                "/api/auth/login",
                json={
                    "rollNumber": "25Z500",
                    "password": "any",
                    "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
                },
                headers=wifi_headers,
            )
            assert r.status_code == 428

    # After all those outages, timeouts & CAPTCHAs, valid login still works immediately
    with patch(
        "app.main.async_authenticate_portals",
        side_effect=lambda r, *a, **k: _real_async_cookie_sessions(r, r),
    ):
        r_ok = CsrfTestClient(app).post(
            "/api/auth/login",
            json={
                "rollNumber": "25Z500",
                "password": "good-password",
                "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
            },
            headers=wifi_headers,
        )
        assert r_ok.status_code == 200


def test_per_roll_strict_limit_and_looser_per_ip_limit(tmp_path: Path):
    app, _db, _ = _make_prod_test_app(tmp_path, roll_max=3, ip_max=6)

    with patch(
        "app.main.async_authenticate_portals",
        side_effect=InvalidCredentialsError("Bad password"),
    ):
        c = CsrfTestClient(app)
        for _ in range(3):
            r = c.post(
                "/api/auth/login",
                json={
                    "rollNumber": "25Z111",
                    "password": "wrong",
                    "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
                },
            )
            assert r.status_code == 401
        r_blocked = c.post(
            "/api/auth/login",
            json={
                "rollNumber": "25Z111",
                "password": "wrong",
                "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
            },
        )
        assert r_blocked.status_code == 429
        assert r_blocked.json()["detail"]["scope"] == "roll"

    # Meanwhile Student B on the SAME IP can still log in cleanly (looser IP limit = 6)
    with patch(
        "app.main.async_authenticate_portals",
        side_effect=lambda r, *a, **k: _real_async_cookie_sessions(r, r),
    ):
        r_b = CsrfTestClient(app).post(
            "/api/auth/login",
            json={
                "rollNumber": "25Z222",
                "password": "correct",
                "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
            },
        )
        assert r_b.status_code == 200


def test_trusted_proxy_ip_extraction_blocks_spoofing():
    nets = parse_trusted_proxies(["127.0.0.1/32", "172.16.0.0/12"])

    def _fake_req(peer: str, headers: dict[str, str]):
        req = MagicMock()
        req.client = MagicMock()
        req.client.host = peer
        req.headers = {k.lower(): v for k, v in headers.items()}
        return req

    spoofed = _fake_req("198.51.100.7", {"x-forwarded-for": "1.2.3.4", "x-real-ip": "5.6.7.8"})
    assert extract_client_ip(spoofed, nets) == "198.51.100.7"

    via_proxy = _fake_req("172.18.0.2", {"x-real-ip": "203.0.113.42", "x-forwarded-for": "203.0.113.42"})
    assert extract_client_ip(via_proxy, nets) == "203.0.113.42"

    xff_chain = _fake_req("172.18.0.2", {"x-forwarded-for": "9.9.9.9, 203.0.113.99, 172.18.0.5"})
    assert extract_client_ip(xff_chain, nets) == "203.0.113.99"


# ---------------------------------------------------------------------------
# 2. Portal Throttle Pause, Encrypted PostgreSQL Cookies, Safety Cap & 1 Sync/Student
# ---------------------------------------------------------------------------


def test_portal_429_triggers_throttle_error_and_global_pause(tmp_path: Path):
    r_429 = MagicMock(spec=requests.Response)
    r_429.status_code = 429
    r_429.headers = {"Retry-After": "45"}
    r_429.text = "Too many requests"
    with patch("app.portal.client.requests.Session") as mock_cls:
        sess = mock_cls.return_value
        sess.headers = {}
        sess.get.return_value = r_429
        with pytest.raises(PortalThrottledError) as exc_info:
            login_studzone1("25Z001", "pw", delay_seconds=0.0)
        assert exc_info.value.retry_after == 45
        assert sess.get.call_count == 1
        assert sess.post.call_count == 0

    app, _db, _ = _make_prod_test_app(tmp_path)
    with patch(
        "app.main.async_authenticate_portals",
        side_effect=PortalThrottledError("Portal busy", retry_after=40, scope="global"),
    ):
        r1 = CsrfTestClient(app).post(
            "/api/auth/login",
            json={
                "rollNumber": "25Z001",
                "password": "pw",
                "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
            },
        )
        assert r1.status_code == 429
        assert r1.json()["detail"]["code"] == "portal_throttled"
        assert r1.json()["detail"]["retryAfter"] >= 30

    # Subsequent student is immediately paused without hitting portal at all!
    with patch("app.main.async_authenticate_portals") as mock_auth:
        r2 = CsrfTestClient(app).post(
            "/api/auth/login",
            json={
                "rollNumber": "25Z002",
                "password": "pw",
                "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
            },
        )
        assert r2.status_code == 429
        assert r2.json()["detail"]["code"] == "portal_throttled"
        mock_auth.assert_not_called()


def test_encrypted_postgres_portal_cookies_reused_and_isolated_per_student():
    db = make_clean_pg_db()
    db.upsert_student("25Z001")
    db.upsert_student("25Z002")
    db.create_session("tok_a", "25Z001", 3600, False)
    db.create_session("tok_b", "25Z002", 3600, False)

    cipher = CredentialCipher(Fernet.generate_key().decode())
    store = PortalSessionStore(db, cipher, ttl_seconds=600)

    s_a = _real_async_cookie_sessions("25Z001", "ALPHA")
    s_b = _real_async_cookie_sessions("25Z002", "BETA")
    store.put("tok_a", s_a)
    store.put("tok_b", s_b)

    # Verify stored rows in PostgreSQL are Fernet-encrypted (zero plaintext cookies or roll in ciphertext)
    with db.connect() as conn:
        rows = conn.execute(select(portal_sessions_table.c.encrypted_cookies)).scalars().all()
    assert len(rows) == 2
    for ct in rows:
        assert "ALPHA" not in ct and "BETA" not in ct and "25Z001" not in ct

    restored_a = store.get_async("tok_a", roll_number="25Z001", portal_config=PortalConfig())
    restored_b = store.get_async("tok_b", roll_number="25Z002", portal_config=PortalConfig())
    assert restored_a is not None and restored_b is not None
    assert restored_a.sz1.cookies.get("ASP.NET_SessionId") == "sz1-ALPHA"
    assert restored_b.sz1.cookies.get("ASP.NET_SessionId") == "sz1-BETA"
    assert restored_a.sz1 is not restored_b.sz1

    # Cross-student lookup with wrong roll MUST fail closed
    assert store.get_async("tok_a", roll_number="25Z002", portal_config=PortalConfig()) is None

    asyncio.run(restored_a.aclose())
    asyncio.run(restored_b.aclose())
    asyncio.run(s_a.aclose())
    asyncio.run(s_b.aclose())


def test_immediate_async_login_connection_cap_and_single_sync_per_student(tmp_path: Path):
    # 1. Verify PortalConnectionCap enforces hard safety cap under 12 concurrent async callers
    async def _run_cap_check():
        cap = PortalConnectionCap(max_connections=3, wait_timeout_seconds=5.0)
        active = 0
        peak = 0

        async def worker():
            nonlocal active, peak
            async with cap.acquire():
                active += 1
                peak = max(peak, active)
                await asyncio.sleep(0.03)
                active -= 1

        await asyncio.gather(*(worker() for _ in range(12)))
        assert peak == 3
        assert cap.peak_connections == 3
        assert cap.active_connections == 0

    asyncio.run(_run_cap_check())

    # 2. Verify concurrent immediate logins return 200 directly (NO queue, NO 202) and respect safety cap
    app, db, _ = _make_prod_test_app(tmp_path, max_connections=2)

    async def _run_concurrent_logins():
        peak_conn = 0
        active_conn = 0

        async def fake_async_auth(roll, password, *, portal_config=None, connection_cap=None):
            nonlocal active_conn, peak_conn
            assert connection_cap is not None
            async with connection_cap.acquire():
                active_conn += 1
                peak_conn = max(peak_conn, active_conn)
                await asyncio.sleep(0.04)
                active_conn -= 1
            return _real_async_cookie_sessions(roll, roll)

        transport = httpx.ASGITransport(app=app)
        with patch("app.main.async_authenticate_portals", side_effect=fake_async_auth):
            async def login_one(i: int):
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    r = await client.post(
                        "/api/auth/login",
                        json={
                            "rollNumber": f"25Z30{i}",
                            "password": "pw",
                            "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
                        },
                    )
                    return r.status_code, r.json(), client.cookies.get("ecampus_session")

            results = await asyncio.gather(*(login_one(i) for i in range(6)))

        for status_code, body, cookie in results:
            assert status_code == 200
            assert body["authenticated"] is True
            assert "queued" not in body
            assert "queuePosition" not in body
            assert cookie
        assert peak_conn <= 2, f"Portal connection safety cap exceeded: peak={peak_conn}"

    asyncio.run(_run_concurrent_logins())

    # 3. Verify strict 1-sync-per-student guard:
    # While a student's sync lock is active, retry step returns 409 sync_in_progress
    c_sync = CsrfTestClient(app)
    with patch(
        "app.main.async_authenticate_portals",
        return_value=_real_async_cookie_sessions("25Z399", "399"),
    ):
        assert (
            c_sync.post(
                "/api/auth/login",
                json={
                    "rollNumber": "25Z399",
                    "password": "pw",
                    "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
                },
            ).status_code
            == 200
        )

    assert db.acquire_student_sync_lock("25Z399", "other-worker-lock", ttl_seconds=60) is True
    try:
        r_retry = c_sync.post("/api/sync/retry/attendance")
        assert r_retry.status_code == 409
        assert r_retry.json()["detail"]["code"] == "sync_in_progress"

        r_stream = c_sync.get("/api/sync/stream")
        assert r_stream.status_code == 409
        assert r_stream.json()["detail"]["code"] == "sync_in_progress"
    finally:
        db.release_student_sync_lock("25Z399", "other-worker-lock")


# ---------------------------------------------------------------------------
# 3. Cached Data Preservation & Serving Cached Data When Portal Is Down
# ---------------------------------------------------------------------------


def test_all_datasets_preserved_and_cached_data_served_when_portal_fails(tmp_path: Path):
    app, db, _ = _make_prod_test_app(tmp_path)
    roll = "25Z701"
    c = CsrfTestClient(app)
    with patch(
        "app.main.async_authenticate_portals",
        return_value=_real_async_cookie_sessions(roll, "701"),
    ):
        assert (
            c.post(
                "/api/auth/login",
                json={
                    "rollNumber": roll,
                    "password": "pw",
                    "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
                },
            ).status_code
            == 200
        )

    db.upsert_student(roll, full_name="CACHED STUDENT", programme="CSE", batch="2025-2029")
    db.save_dataset(roll, "profile", "ready", {"name": "CACHED STUDENT", "rollNumber": roll})
    db.save_dataset(roll, "grades", "ready", {"cgpa": 9.15, "semesters": []})
    db.save_dataset(roll, "courses", "ready", {"totalCredits": 20, "courses": [{"code": "23Z301", "name": "LA", "credits": 4}]})
    db.save_dataset(roll, "timetable", "ready", {"periods": [], "schedule": [{"day": 1}]})
    db.save_dataset(roll, "internal_marks", "ready", {"courses": [{"courseCode": "23Z301"}]})
    db.save_dataset(roll, "ca_timetable", "ready", [{"courseCode": "23Z301"}])
    db.save_dataset(roll, "exam_timetable", "ready", [{"courseCode": "23Z301"}])
    db.save_dataset(roll, "seating", "ready", [{"hall": "F201"}])
    db.save_dataset(
        roll,
        "attendance",
        "ready",
        {
            "lastSyncedDate": "2026-12-09",
            "courses": [{"courseCode": "23Z301", "total": 20, "present": 18, "exempted": 0, "absent": 2}],
        },
    )
    db.save_dataset(roll, "holidays", "ready", {"holidays": [{"date": "2026-12-25", "name": "Christmas"}]})

    sessions = _real_cookie_sessions(roll, "broken")
    events: list[tuple[str, dict]] = []

    err = {"status": "error", "data": None, "message": "Portal timeout"}
    with (
        patch("app.sync_manager.fetch_profile_and_photo", return_value=(err, None)),
        patch("app.sync_manager.fetch_grades", return_value=(err, None)),
        patch("app.sync_manager.fetch_courses", return_value=err),
        patch("app.sync_manager.fetch_timetable", return_value=err),
        patch("app.sync_manager.fetch_internal_marks", return_value=err),
        patch("app.sync_manager.fetch_ca_timetable", return_value=err),
        patch("app.sync_manager.fetch_exam_timetable", return_value=err),
        patch("app.sync_manager.fetch_seating", return_value=err),
        patch("app.sync_manager.fetch_attendance", return_value=err),
        patch("app.sync_manager.fetch_holidays", return_value=err),
    ):
        execute_full_sync(db, sessions, roll, emit=lambda ev, d: events.append((ev, d)))

    # Every single one of the 10 cached datasets remains intact AND student still reads cached data via API!
    assert c.get("/api/student/profile").json()["data"]["name"] == "CACHED STUDENT"
    assert c.get("/api/student/results").json()["data"]["cgpa"] == 9.15
    assert c.get("/api/student/courses").json()["data"]["totalCredits"] == 20
    assert len(c.get("/api/student/timetable").json()["data"]["schedule"]) == 1
    assert c.get("/api/student/internal-marks").json()["data"]["courses"][0]["courseCode"] == "23Z301"
    assert c.get("/api/student/seating").json()["data"][0]["hall"] == "F201"
    assert c.get("/api/student/attendance").json()["data"]["courses"][0]["present"] == 18
    assert c.get("/api/auth/me").json()["lastSyncStatus"] == "portal_unavailable"


# ---------------------------------------------------------------------------
# 4. CSRF, Security Headers, Consent, Delete Account, PII Redaction, Fail-Fast
# ---------------------------------------------------------------------------


def test_csrf_origin_consent_headers_and_account_delete(tmp_path: Path):
    app, db, _ = _make_prod_test_app(tmp_path)

    raw_client = TestClient(app)
    r_no_consent = raw_client.post(
        "/api/auth/login",
        json={"rollNumber": "25Z801", "password": "pw"},
    )
    assert r_no_consent.status_code == 400
    assert r_no_consent.json()["detail"]["code"] == "consent_required"

    with patch(
        "app.main.async_authenticate_portals",
        return_value=_real_async_cookie_sessions("25Z801", "801"),
    ):
        r_ok = raw_client.post(
            "/api/auth/login",
            json={
                "rollNumber": "25Z801",
                "password": "pw",
                "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
            },
        )
        assert r_ok.status_code == 200
        assert raw_client.cookies.get("ecampus_session")
        csrf_tok = raw_client.cookies.get("campusos_csrf")
        assert csrf_tok

    me = raw_client.get("/api/auth/me")
    assert me.status_code == 200
    assert "private" in me.headers["cache-control"]
    assert "no-store" in me.headers["cache-control"]
    assert "Cookie" in me.headers["vary"]
    assert me.headers["x-content-type-options"] == "nosniff"
    assert me.headers["x-frame-options"] == "DENY"
    assert me.headers["permissions-policy"]
    assert me.headers["x-request-id"]

    raw_client2 = TestClient(app)
    with patch(
        "app.main.async_authenticate_portals",
        return_value=_real_async_cookie_sessions("25Z801", "801b"),
    ):
        r_ret = raw_client2.post("/api/auth/login", json={"rollNumber": "25Z801", "password": "pw"})
        assert r_ret.status_code == 200

    r_no_csrf = raw_client.put("/api/student/settings", json={"minAttendancePercent": 80})
    assert r_no_csrf.status_code == 403
    assert r_no_csrf.json()["detail"]["code"] == "csrf_failed"

    r_bad_origin = raw_client.put(
        "/api/student/settings",
        json={"minAttendancePercent": 80},
        headers={"Origin": "https://evil.example", "X-CSRF-Token": csrf_tok},
    )
    assert r_bad_origin.status_code == 403
    assert r_bad_origin.json()["detail"]["code"] == "csrf_origin_mismatch"

    r_good_csrf = raw_client.put(
        "/api/student/settings",
        json={"minAttendancePercent": 80},
        headers={"Origin": "http://localhost:3000", "X-CSRF-Token": csrf_tok},
    )
    assert r_good_csrf.status_code == 200

    r_del = raw_client.delete(
        "/api/student/account",
        headers={"Origin": "http://localhost:3000", "X-CSRF-Token": csrf_tok},
    )
    assert r_del.status_code == 200
    assert db.get_student("25Z801") is None
    assert raw_client.get("/api/auth/me").status_code == 401


def test_pii_redaction_and_production_startup_validation():
    sample = "Failed for 25Z209 email=student@psgtech.ac.in phone=+91 9876543210 password=MySecret123 cookie=abc123"
    scrubbed = redact_pii(sample)
    for leaked in ("25Z209", "student@psgtech.ac.in", "9876543210", "MySecret123", "abc123"):
        assert leaked not in scrubbed

    rec = logging.LogRecord("test", logging.INFO, __file__, 1, "User %s logged in", ("25Z209",), None)
    assert PIIRedactionFilter().filter(rec) is True
    assert "25Z209" not in rec.getMessage()

    bad_prod = Settings(
        app_env="production",
        database_url="",
        encryption_key="",
        csrf_secret="short",
        cookie_secure=False,
        frontend_origin="*",
    )
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        bad_prod.validate_for_runtime()

    good_prod = Settings(
        app_env="production",
        database_url="postgresql://user:pass@ep-example-pooler.us-east-2.aws.neon.tech/neondb?sslmode=require",
        encryption_key=Fernet.generate_key().decode(),
        csrf_secret="a" * 40,
        cookie_secure=True,
        frontend_origin="https://campusos.example.edu",
    )
    good_prod.validate_for_runtime()


def test_health_endpoints(tmp_path: Path):
    app, _db, _ = _make_prod_test_app(tmp_path)
    c = TestClient(app)
    assert c.get("/api/health/live").status_code == 200
    ready = c.get("/api/health/ready")
    assert ready.status_code == 200
    body = ready.json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"
    assert "queue" not in body
    assert body["portal"]["maxConnections"] == 5


def test_login_returns_distinct_errors_for_all_five_failure_categories(tmp_path: Path):
    app, _db, _ = _make_prod_test_app(tmp_path, roll_max=4, ip_max=20)
    c = CsrfTestClient(app)

    cases = [
        (InvalidCredentialsError("Incorrect roll number or password."), 401, "invalid_credentials"),
        (PortalTimeoutError("Studzone timed out."), 504, "portal_slow"),
        (PortalUnavailableError("Studzone is down."), 503, "portal_unavailable"),
        (PortalChangedError("Studzone login form changed."), 502, "portal_changed"),
        (RuntimeError("unexpected internal bug"), 500, "internal_error"),
    ]
    seen_messages: set[str] = set()
    for exc, expected_status, expected_code in cases:
        with patch("app.main.async_authenticate_portals", side_effect=exc):
            r = c.post(
                "/api/auth/login",
                json={
                    "rollNumber": "25Z650",
                    "password": "pw",
                    "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
                },
            )
            assert r.status_code == expected_status, f"For {type(exc).__name__}: got {r.status_code} {r.text}"
            detail = r.json()["detail"]
            assert detail["code"] == expected_code
            assert detail["message"] not in seen_messages
            seen_messages.add(detail["message"])


def test_account_deletion_removes_all_student_rows_atomically_and_preserves_shared_and_other_students(
    tmp_path: Path, capsys
):
    from sqlalchemy import text

    app, db, _settings = _make_prod_test_app(tmp_path)
    roll_a = "25Z911"
    roll_b = "25Z912"

    # Seed shared admin/event data and two full student accounts across EVERY student table
    db.create_event(
        title="Shared Campus Talk",
        description="Open to all students",
        event_date="2026-12-30",
        event_time="10:00",
        venue="Auditorium",
        registration_url=None,
        poster_filename=None,
        poster_content_type=None,
        open_to_all=True,
        departments=[],
        years=[],
        actor_id=None,
    )

    c_a = TestClient(app)
    c_b = TestClient(app)
    with patch(
        "app.main.async_authenticate_portals",
        side_effect=lambda r, *a, **k: _real_async_cookie_sessions(r, r),
    ):
        for cli, roll in ((c_a, roll_a), (c_b, roll_b)):
            r_login = cli.post(
                "/api/auth/login",
                json={
                    "rollNumber": roll,
                    "password": f"SecretPass-{roll}",
                    "rememberMe": True,
                    "storeCredentialForResync": True,
                    "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
                },
            )
            assert r_login.status_code == 200
            db.set_student_photo(roll, b"\x89PNG\r\n\x1a\nphoto", "image/png")
            db.save_dataset(roll, "profile", "ready", {"name": f"STUDENT {roll}"})
            db.save_dataset(roll, "attendance", "ready", {"lastSyncedDate": "2026-12-09", "courses": []})
            db.save_dataset(roll, "internal_marks", "ready", {"courses": []})
            db.record_attendance_history(roll, "2026-12-09", 88.0, 90.0, 20, 17, 1, 2, [])
            db.replace_simulations(
                roll,
                [{"date": "2026-12-10", "period": 1, "courseCode": "23Z301", "status": "present"}],
            )
            db.save_user_settings(roll, {"themeMode": "dark"})
            db.acquire_student_sync_lock(roll, f"lock-{roll}", ttl_seconds=60)
            app.state.rate_limiter.record_student_failure(roll, "198.51.100.10")

    csrf_a = c_a.cookies.get("campusos_csrf")
    assert csrf_a

    capsys.readouterr()  # clear login logs
    r_del = c_a.delete(
        "/api/student/account",
        headers={"Origin": "http://localhost:3000", "X-CSRF-Token": csrf_a},
    )
    assert r_del.status_code == 200
    assert r_del.json() == {"deleted": True}
    delete_logs = capsys.readouterr().out

    # Both auth and CSRF cookies must be cleared
    set_cookies = "\n".join(r_del.headers.get_list("set-cookie"))
    assert "ecampus_session=" in set_cookies
    assert "campusos_csrf=" in set_cookies

    # Verify ZERO rows remain for roll_a across ALL student-owned tables, while roll_b & shared tables remain intact
    import hashlib

    rl_hash_a = hashlib.sha256(roll_a.encode("utf-8")).hexdigest()[:32]
    rl_hash_b = hashlib.sha256(roll_b.encode("utf-8")).hexdigest()[:32]
    with db.engine.connect() as conn:
        for tbl in (
            "students",
            "sessions",
            "portal_sessions",
            "dataset_snapshots",
            "attendance_history",
            "attendance_simulations",
            "simulation_history",
            "user_settings",
            "student_sync_locks",
        ):
            cnt_a = conn.execute(
                text(f"SELECT COUNT(*) FROM {tbl} WHERE roll_number = :r"), {"r": roll_a}
            ).scalar_one()
            cnt_b = conn.execute(
                text(f"SELECT COUNT(*) FROM {tbl} WHERE roll_number = :r"), {"r": roll_b}
            ).scalar_one()
            assert cnt_a == 0, f"Expected 0 remaining rows for deleted student in {tbl}, got {cnt_a}"
            assert cnt_b >= 1, f"Other student's rows in {tbl} must stay intact"

        rl_a = conn.execute(
            text("SELECT COUNT(*) FROM auth_rate_limit_failures WHERE scope = 'student_roll' AND key_hash = :h"),
            {"h": rl_hash_a},
        ).scalar_one()
        rl_b = conn.execute(
            text("SELECT COUNT(*) FROM auth_rate_limit_failures WHERE scope = 'student_roll' AND key_hash = :h"),
            {"h": rl_hash_b},
        ).scalar_one()
        assert rl_a == 0
        assert rl_b == 1

        # Shared data intact
        assert conn.execute(text("SELECT COUNT(*) FROM departments")).scalar_one() >= 2
        assert conn.execute(text("SELECT COUNT(*) FROM events")).scalar_one() == 1

    # Deleted student's logs must never contain personal details
    assert "student_account_deleted status=ok" in delete_logs
    assert roll_a not in delete_logs
    assert f"SecretPass-{roll_a}" not in delete_logs

    # Student B still works normally; Student A is unauthenticated
    assert c_a.get("/api/auth/me").status_code == 401
    assert c_b.get("/api/auth/me").status_code == 200


def test_dev_csrf_secret_fallback_stays_stable_across_reloads():
    s = Settings(app_env="development", database_url=TEST_POSTGRES_URL, csrf_secret="")
    sec1 = s.effective_csrf_secret()
    sec2 = s.effective_csrf_secret()
    assert len(sec1) == 64
    assert sec1 == sec2
