"""Tests for Studzone2 Semester Exam Timetable & Seating sync reliability using sanitized HTML fixtures.

Covers all 5 required scenarios:
1. Published timetable (semester, course code, title, DD/MM/YYYY date, slot, FN/AN timings)
2. Unpublished timetable ("Yet to be Published" — never an error)
3. Notice / "Ok" interstitial page before the table (read-only ASP.NET hidden fields postback)
4. Redirect to login:
   - 4a: Single-page redirect while Studzone2 login is still valid -> NEVER logs student out,
         NEVER asks for password again, NEVER blocks Exam Hall Seating, allows single-item Retry
   - 4b: Confirmed portal login expiry -> one automatic re-login recovers; only prompts Sign In Again
         if that single automatic re-login fails
5. Server error (HTTP 500 / IIS Runtime Error) -> treated as server error (never session_expired),
   NEVER logs student out, NEVER blocks Exam Hall Seating, allows single-item Retry
Also verifies PII-free telemetry logs ONLY status, redirect_path, and sanitized page_title.
"""

from __future__ import annotations

import asyncio
import json
import logging
import socket
import threading
import time
from pathlib import Path

import httpx
import pytest
from cryptography.fernet import Fernet

from app.config import Settings
from app.logging_config import PIIRedactionFilter, configure_logging
from app.main import create_app
from app.parsers.exam_timetable import parse_semester_exam_timetable
from app.portal.client import (
    AsyncPortalSessions,
    PortalConfig,
    PortalSessionExpiredError,
    async_fetch_exam_timetable,
    async_fetch_seating,
)
from tests.helpers import CURRENT_PRIVACY_VERSION, TEST_POSTGRES_URL, make_clean_pg_db

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _start_fake_portal():
    import uvicorn
    from loadtest.fake_portal import create_fake_portal_app

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    fp_app = create_fake_portal_app()
    config = uvicorn.Config(fp_app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    base = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        try:
            if httpx.get(f"{base}/health", timeout=0.5).status_code == 200:
                return base, server, thread
        except Exception:
            time.sleep(0.05)
    raise RuntimeError("Fake portal failed to start")


def _make_backend(tmp_path: Path, fp_base: str):
    settings = Settings(
        app_env="test",
        database_url=TEST_POSTGRES_URL,
        posters_dir=str(tmp_path / "posters"),
        frontend_origin="http://localhost:3000",
        encryption_key=Fernet.generate_key().decode(),
        csrf_secret="test-csrf-secret-key-at-least-32-characters-long",
        cookie_secure=False,
        portal_sz1_base_url=f"{fp_base}/studzone",
        portal_sz2_base_url=f"{fp_base}/studzone2/",
        portal_schedule_url=f"{fp_base}/api/calendar/",
        portal_verify_tls=False,
        portal_request_delay_ms=0,
        portal_max_retries=1,
        portal_retry_base_delay_seconds=0.01,
        sync_heartbeat_interval_seconds=2.0,
        sync_stale_timeout_seconds=30.0,
        manual_sync_cooldown_seconds=0,
        failed_retry_cooldown_seconds=0,
    )
    db = make_clean_pg_db()
    app = create_app(settings_override=settings, db_override=db)
    return app, db, settings


# ---------------------------------------------------------------------------
# 1. Parser tests on sanitized HTML (published, custom timings, unpublished)
# ---------------------------------------------------------------------------


def test_exam_timetable_parser_published_dates_slots_and_timings():
    parsed = parse_semester_exam_timetable(_fixture("sz2_exam_timetable.html"))
    assert parsed["status"] == "ready"
    rows = parsed["data"]
    assert len(rows) == 5

    # Sem carried forward across blank cells, DD/MM/YYYY -> ISO, AN timings from #lblnote5
    assert rows[0]["semester"] == 3
    assert rows[0]["courseCode"] == "23Z301"
    assert rows[0]["courseName"] == "Linear Algebra"
    assert rows[0]["date"] == "2026-12-16"
    assert rows[0]["slot"] == "AN"
    assert rows[0]["startTime"] == "13:55"
    assert rows[0]["endTime"] == "17:05"
    assert rows[0]["displayTime"] == "1:55 – 5:05 PM"
    assert rows[0]["forenoonTiming"] == "8:55 AM – 12:05 PM"
    assert rows[0]["afternoonTiming"] == "1:55 – 5:05 PM"
    assert all(r["semester"] == 3 for r in rows)

    # Custom forenoon/afternoon timings and FN + AN slots with DD/MM/YYYY dates
    custom_html = """
    <html><head><title>Exam TimeTable</title></head><body>
      <span id="LblExamName">END SEMESTER EXAMINATIONS MAY 2027</span>
      <table id="DgResult">
        <tr><td>Sem</td><td>Course</td><td>Title</td><td>Date</td><td>Slot</td></tr>
        <tr><td>4</td><td>23L401</td><td>SIGNAL PROCESSING</td><td>05/05/2027</td><td>FORENOON</td></tr>
        <tr><td> </td><td>23L402</td><td>CONTROL SYSTEMS</td><td>08/05/2027</td><td>AFTERNOON</td></tr>
      </table>
      <span id="lblnote5">Exam Timing : FORENOON : 09:30 AM to 12:30 PM , AFTERNOON : 02:00 PM to 05:00 PM.</span>
    </body></html>
    """
    custom = parse_semester_exam_timetable(custom_html)
    assert custom["status"] == "ready"
    assert len(custom["data"]) == 2
    fn_row, an_row = custom["data"]
    assert fn_row["semester"] == 4
    assert fn_row["date"] == "2027-05-05"
    assert fn_row["slot"] == "FN"
    assert fn_row["startTime"] == "09:30"
    assert fn_row["endTime"] == "12:30"
    assert fn_row["displayTime"] == "9:30 AM – 12:30 PM"
    assert fn_row["forenoonTiming"] == "9:30 AM – 12:30 PM"
    assert fn_row["afternoonTiming"] == "2:00 – 5:00 PM"

    assert an_row["semester"] == 4
    assert an_row["date"] == "2027-05-08"
    assert an_row["slot"] == "AN"
    assert an_row["startTime"] == "14:00"
    assert an_row["endTime"] == "17:00"
    assert an_row["displayTime"] == "2:00 – 5:00 PM"


def test_exam_timetable_parser_unpublished_returns_yet_to_be_published():
    parsed = parse_semester_exam_timetable(_fixture("sz2_exam_timetable_unpublished.html"))
    assert parsed["status"] == "not_published"
    assert parsed["data"] == []
    assert parsed["message"] == "Yet to be Published"


# ---------------------------------------------------------------------------
# 2. Direct async client tests on all 5 sanitized HTML cases + PII-free title logging
# ---------------------------------------------------------------------------


def test_async_fetch_exam_timetable_all_five_html_cases_and_safe_logging(capsys):
    published_html = _fixture("sz2_exam_timetable.html")
    unpublished_html = _fixture("sz2_exam_timetable_unpublished.html")
    notice_html = _fixture("sz2_exam_timetable_notice.html")
    login_html = _fixture("sz2_login_redirect.html")
    error_html = _fixture("sz2_server_error.html")
    menu_html = _fixture("sz2_menu.html")
    seating_html = _fixture("sz2_seating_populated.html")

    configure_logging(Settings(log_level="INFO"))
    portal_logger = logging.getLogger("campusos.portal")
    pii_filter = PIIRedactionFilter()
    portal_logger.addFilter(pii_filter)

    async def _run():
        cfg = PortalConfig(delay_seconds=0.0, max_retries=1, retry_base_delay_seconds=0.01)

        # Case 1: Published (verifies menu visited first & Referer sent)
        seen_headers: list[tuple[str, str]] = []

        def h_published(req: httpx.Request) -> httpx.Response:
            seen_headers.append((req.url.path, req.headers.get("referer") or ""))
            if req.url.path.endswith("AttWfStudMenu.aspx"):
                return httpx.Response(200, text=menu_html, headers={"content-type": "text/html"})
            return httpx.Response(200, text=published_html, headers={"content-type": "text/html"})

        c1 = httpx.AsyncClient(transport=httpx.MockTransport(h_published), follow_redirects=True)
        s1 = AsyncPortalSessions(roll_number="25L201", sz1=c1, sz2=c1, delay_seconds=0.0, config=cfg)
        try:
            r1 = await async_fetch_exam_timetable(s1)
            assert r1["status"] == "ready"
            assert len(r1["data"]) == 5
            assert seen_headers[0][0].endswith("/AttWfStudMenu.aspx")
            assert seen_headers[1][0].endswith("/FrmEpsTimetable.aspx")
            assert "AttWfStudMenu.aspx" in seen_headers[1][1]
        finally:
            await s1.aclose()

        # Case 2: Unpublished
        def h_unpub(req: httpx.Request) -> httpx.Response:
            if req.url.path.endswith("AttWfStudMenu.aspx"):
                return httpx.Response(200, text=menu_html, headers={"content-type": "text/html"})
            return httpx.Response(200, text=unpublished_html, headers={"content-type": "text/html"})

        c2 = httpx.AsyncClient(transport=httpx.MockTransport(h_unpub), follow_redirects=True)
        s2 = AsyncPortalSessions(roll_number="25L201", sz1=c2, sz2=c2, delay_seconds=0.0, config=cfg)
        try:
            r2 = await async_fetch_exam_timetable(s2)
            assert r2["status"] == "not_published"
            assert r2["data"] == []
            assert r2["message"] == "Yet to be Published"
        finally:
            await s2.aclose()

        # Case 3: Notice / "Ok" page before the table (submits fresh ASP.NET hidden fields + Button1=Ok)
        notice_posts: list[str] = []

        def h_notice(req: httpx.Request) -> httpx.Response:
            if req.url.path.endswith("AttWfStudMenu.aspx"):
                return httpx.Response(200, text=menu_html, headers={"content-type": "text/html"})
            if req.method == "GET":
                return httpx.Response(200, text=notice_html, headers={"content-type": "text/html"})
            body = req.content.decode("utf-8", errors="ignore")
            notice_posts.append(body)
            assert "NOTICE_VIEWSTATE_TOKEN" in body
            assert "NOTICE_EVENTVAL_TOKEN" in body
            assert "Button1=Ok" in body
            assert "FrmEpsTimetable.aspx" in (req.headers.get("referer") or "")
            return httpx.Response(200, text=published_html, headers={"content-type": "text/html"})

        c3 = httpx.AsyncClient(transport=httpx.MockTransport(h_notice), follow_redirects=True)
        s3 = AsyncPortalSessions(roll_number="25L201", sz1=c3, sz2=c3, delay_seconds=0.0, config=cfg)
        try:
            r3 = await async_fetch_exam_timetable(s3)
            assert r3["status"] == "ready"
            assert len(r3["data"]) == 5
            assert len(notice_posts) == 1
        finally:
            await s3.aclose()

        # Case 4a: Redirect to login ONLY on FrmEpsTimetable.aspx while Studzone2 menu & seating work
        def h_single_page_redirect(req: httpx.Request) -> httpx.Response:
            if req.url.path.endswith("AttWfStudMenu.aspx"):
                return httpx.Response(200, text=menu_html, headers={"content-type": "text/html"})
            if req.url.path.endswith("EpsWfSeating.aspx"):
                return httpx.Response(200, text=seating_html, headers={"content-type": "text/html"})
            if req.url.path.endswith("AttWfLoginPage.aspx"):
                return httpx.Response(200, text=login_html, headers={"content-type": "text/html"})
            return httpx.Response(
                302,
                headers={"Location": "/studzone2/AttWfLoginPage.aspx"},
                text="<html><head><title>Object moved</title></head></html>",
            )

        c4a = httpx.AsyncClient(transport=httpx.MockTransport(h_single_page_redirect), follow_redirects=True)
        s4a = AsyncPortalSessions(roll_number="25L201", sz1=c4a, sz2=c4a, delay_seconds=0.0, config=cfg)
        try:
            r4a = await async_fetch_exam_timetable(s4a)
            # Must NOT raise PortalSessionExpiredError because menu probe proved session is alive!
            assert r4a["status"] == "error"
            assert r4a["errorType"] == "page_redirect"
            # Seating STILL works cleanly on the exact same session!
            seat4a = await async_fetch_seating(s4a)
            assert seat4a["status"] == "ready"
            assert len(seat4a["data"]) == 2
        finally:
            await s4a.aclose()

        # Case 4b: Confirmed portal session expiry (both timetable AND menu redirect to login)
        def h_confirmed_expiry(req: httpx.Request) -> httpx.Response:
            if req.url.path.endswith("AttWfLoginPage.aspx"):
                return httpx.Response(200, text=login_html, headers={"content-type": "text/html"})
            return httpx.Response(
                302,
                headers={"Location": "/studzone2/AttWfLoginPage.aspx"},
                text="<html><head><title>Object moved</title></head></html>",
            )

        c4b = httpx.AsyncClient(transport=httpx.MockTransport(h_confirmed_expiry), follow_redirects=True)
        s4b = AsyncPortalSessions(roll_number="25L201", sz1=c4b, sz2=c4b, delay_seconds=0.0, config=cfg)
        try:
            with pytest.raises(PortalSessionExpiredError) as exc_info:
                await async_fetch_exam_timetable(s4b)
            assert exc_info.value.portal == "sz2"
            assert exc_info.value.confirmed is True
        finally:
            await s4b.aclose()

        # Case 5: Server error (HTTP 500 Runtime Error) -> server_error, NOT session_expired
        def h_server_err(req: httpx.Request) -> httpx.Response:
            if req.url.path.endswith("AttWfStudMenu.aspx"):
                return httpx.Response(200, text=menu_html, headers={"content-type": "text/html"})
            if req.url.path.endswith("EpsWfSeating.aspx"):
                return httpx.Response(200, text=seating_html, headers={"content-type": "text/html"})
            return httpx.Response(500, text=error_html, headers={"content-type": "text/html"})

        c5 = httpx.AsyncClient(transport=httpx.MockTransport(h_server_err), follow_redirects=True)
        s5 = AsyncPortalSessions(roll_number="25L201", sz1=c5, sz2=c5, delay_seconds=0.0, config=cfg)
        try:
            r5 = await async_fetch_exam_timetable(s5)
            assert r5["status"] == "error"
            assert r5["errorType"] == "server_error"
            seat5 = await async_fetch_seating(s5)
            assert seat5["status"] == "ready"
        finally:
            await s5.aclose()

    try:
        asyncio.run(_run())
        logs = capsys.readouterr().out
        assert "page=/studzone2/FrmEpsTimetable.aspx" in logs
        assert "redirect_path=302:/studzone2/AttWfLoginPage.aspx" in logs
        assert "page_title='Student Zone-Login'" in logs
        assert "page_title='Runtime Error'" in logs
        assert "page_title='Examination Instructions'" in logs
        # Strict PII check
        assert "25L201" not in logs
        assert "DEMO STUDENT" not in logs
    finally:
        portal_logger.removeFilter(pii_filter)


# ---------------------------------------------------------------------------
# 3. End-to-end Fake Portal + FastAPI Sync tests covering:
#    - Menu + Referer enforcement
#    - Notice / "Ok" page end-to-end
#    - Unpublished -> "Yet to be Published"
#    - Single-page redirect -> does NOT log student out, Seating STILL succeeds, single-item Retry works
#    - Server error -> does NOT log student out, Seating STILL succeeds, single-item Retry works
# ---------------------------------------------------------------------------


def test_fake_portal_end_to_end_exam_timetable_and_seating_isolation(tmp_path: Path):
    from loadtest.fake_portal import valid_password_for_roll

    fp_base, fp_server, fp_thread = _start_fake_portal()
    try:
        app, db, _ = _make_backend(tmp_path, fp_base)

        async def _run():
            transport = httpx.ASGITransport(app=app)

            async def _csrf_post(cli: httpx.AsyncClient, path: str, payload: dict | None = None):
                csrf = cli.cookies.get("campusos_csrf")
                if not csrf:
                    await cli.get("/api/auth/csrf")
                    csrf = cli.cookies.get("campusos_csrf")
                kwargs = {"headers": {"X-CSRF-Token": csrf or ""}}
                if payload is not None:
                    kwargs["json"] = payload
                return await cli.post(path, **kwargs)

            async def _parse_sync_complete(text: str) -> dict:
                last = {}
                cur = None
                for line in text.splitlines():
                    if line.startswith("event:"):
                        cur = line.split(":", 1)[1].strip()
                    elif line.startswith("data:") and cur == "sync_complete":
                        last = json.loads(line.split(":", 1)[1])
                return last

            roll = "25L301"
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as cli:
                r_login = await _csrf_post(
                    cli,
                    "/api/auth/login",
                    {
                        "rollNumber": roll,
                        "password": valid_password_for_roll(roll),
                        "rememberMe": False,
                        "storeCredentialForResync": False,
                        "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
                    },
                )
                assert r_login.status_code == 200

                # 1. Menu + Referer strictly required by fake portal -> succeeds automatically!
                httpx.post(
                    f"{fp_base}/control/exam-timetable-mode",
                    json={"mode": "require_menu_referer"},
                ).raise_for_status()
                r_sync1 = await cli.get("/api/sync/stream")
                comp1 = await _parse_sync_complete(r_sync1.text)
                assert comp1["syncOutcome"] == "success"
                assert comp1["reauthRequired"] is False
                m1 = httpx.get(f"{fp_base}/metrics").json()
                assert "/studzone2/" in (m1["examTimetableLastReferer"] or "").lower()

                # 2. Notice / "Ok" interstitial page before table -> submits Ok & succeeds!
                httpx.post(
                    f"{fp_base}/control/exam-timetable-mode",
                    json={"mode": "notice"},
                ).raise_for_status()
                r_retry_notice = await _csrf_post(cli, "/api/sync/retry/exam_timetable")
                assert r_retry_notice.status_code == 200
                body_notice = r_retry_notice.json()
                assert body_notice["state"] == "done"
                assert body_notice["status"] == "ready"
                m_notice = httpx.get(f"{fp_base}/metrics").json()
                assert m_notice["examTimetableNoticePostCount"] == 1

                # 3. Single-page redirect on FrmEpsTimetable.aspx while Studzone2 session stays alive:
                #    - exam_timetable fails with page_redirect
                #    - seating STILL succeeds (never aborted!)
                #    - student is NOT logged out & reauthRequired is False!
                #    - single-item Retry succeeds once page recovers, without re-entering password!
                httpx.post(
                    f"{fp_base}/control/exam-timetable-mode",
                    json={"mode": "page_redirect"},
                ).raise_for_status()
                r_sync_redir = await cli.get("/api/sync/stream")
                comp_redir = await _parse_sync_complete(r_sync_redir.text)
                assert comp_redir["syncOutcome"] == "partly_synced"
                assert comp_redir["reauthRequired"] is False
                assert comp_redir["failedSteps"] == ["exam_timetable"]
                by_key = {d["key"]: d for d in comp_redir["datasets"]}
                assert by_key["exam_timetable"]["state"] == "error"
                assert by_key["exam_timetable"]["errorType"] == "page_redirect"
                assert by_key["seating"]["state"] == "done"
                # Student's live portal session was NOT wiped!
                me_after_redir = (await cli.get("/api/auth/me")).json()
                assert me_after_redir["hasLivePortalSession"] is True
                # /api/student/exams surfaces semesterStatus="error" for single-item Retry UI
                exams_after_redir = (await cli.get("/api/student/exams")).json()
                assert exams_after_redir["semesterStatus"] == "error"

                # Recover FrmEpsTimetable.aspx and click single-item Retry (NO reauth needed!)
                httpx.post(
                    f"{fp_base}/control/exam-timetable-mode",
                    json={"mode": "published"},
                ).raise_for_status()
                r_retry_ok = await _csrf_post(cli, "/api/sync/retry/exam_timetable")
                assert r_retry_ok.status_code == 200
                assert r_retry_ok.json()["state"] == "done"
                assert r_retry_ok.json()["syncOutcome"] == "success"
                exams_recovered = (await cli.get("/api/student/exams")).json()
                assert exams_recovered["semesterStatus"] == "ready"

                # 4. Server error (HTTP 500) on FrmEpsTimetable.aspx -> NOT session_expired,
                #    seating STILL succeeds, student NOT logged out!
                httpx.post(
                    f"{fp_base}/control/exam-timetable-mode",
                    json={"mode": "server_error"},
                ).raise_for_status()
                r_sync_500 = await cli.get("/api/sync/stream")
                comp_500 = await _parse_sync_complete(r_sync_500.text)
                assert comp_500["reauthRequired"] is False
                assert comp_500["failedSteps"] == ["exam_timetable"]
                by_key_500 = {d["key"]: d for d in comp_500["datasets"]}
                assert by_key_500["exam_timetable"]["errorType"] == "server_error"
                assert by_key_500["seating"]["state"] == "done"
                assert (await cli.get("/api/auth/me")).json()["hasLivePortalSession"] is True

            # 5. Fresh student with unpublished exam timetable -> "Yet to be Published", outcome="success"
            roll_unpub = "25L302"
            httpx.post(
                f"{fp_base}/control/exam-timetable-mode",
                json={"mode": "unpublished"},
            ).raise_for_status()
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as cli2:
                r_l2 = await _csrf_post(
                    cli2,
                    "/api/auth/login",
                    {
                        "rollNumber": roll_unpub,
                        "password": valid_password_for_roll(roll_unpub),
                        "rememberMe": False,
                        "storeCredentialForResync": False,
                        "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
                    },
                )
                assert r_l2.status_code == 200
                r_s2 = await cli2.get("/api/sync/stream")
                comp_u = await _parse_sync_complete(r_s2.text)
                assert comp_u["syncOutcome"] == "success"
                assert comp_u["failedSteps"] == []
                assert comp_u["reauthRequired"] is False
                by_key_u = {d["key"]: d for d in comp_u["datasets"]}
                assert by_key_u["exam_timetable"]["state"] == "not_published"
                assert by_key_u["exam_timetable"]["message"] == "Yet to be Published"
                exams_u = (await cli2.get("/api/student/exams")).json()
                assert exams_u["semesterStatus"] == "not_published"
                assert exams_u["semesterMessage"] == "Yet to be Published"

        asyncio.run(_run())
    finally:
        fp_server.should_exit = True
        fp_thread.join(timeout=5.0)
