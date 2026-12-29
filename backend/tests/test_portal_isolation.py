"""Unit tests for PortalClient safety guarantees: no login retries, CAPTCHA stop, per-page error isolation."""

from __future__ import annotations

import threading
from unittest.mock import MagicMock, patch

import pytest
import requests

from app.portal.client import (
    CaptchaRequiredError,
    InvalidCredentialsError,
    PortalChangedError,
    PortalConfig,
    PortalSessions,
    PortalTimeoutError,
    PortalUnavailableError,
    async_login_studzone1,
    async_login_studzone2,
    build_portal_ssl_context,
    fetch_exam_timetable,
    fetch_seating,
    login_studzone1,
    login_studzone2,
)


def _mock_resp(text: str, url: str = "https://ecampus.psgtech.ac.in/studzone", status: int = 200):
    r = MagicMock(spec=requests.Response)
    r.text = text
    r.url = url
    r.status_code = status
    r.raise_for_status = MagicMock()
    return r


def test_studzone1_login_never_retries_on_invalid_credentials():
    login_page = """
    <form action="/studzone" method="post">
      <input name="rollno" /><input name="password" type="password" />
      <input type="hidden" name="__RequestVerificationToken" value="tok" />
    </form>
    """
    failed_page = login_page + '<script>var msg = {"message":"Invalid password"};</script>'

    with patch("app.portal.client.requests.Session") as mock_cls:
        sess = mock_cls.return_value
        sess.headers = {}
        sess.get.return_value = _mock_resp(login_page)
        sess.post.return_value = _mock_resp(failed_page)

        with pytest.raises(InvalidCredentialsError, match="Invalid password"):
            login_studzone1("00X000", "wrong", delay_seconds=0.0)

        # Strictly single attempt — NEVER auto-retry (prevents 5-attempt lockout)
        assert sess.post.call_count == 1
        assert sess.post.call_args.kwargs["verify"] is True


def test_studzone2_login_stops_on_active_captcha():
    captcha_page = """
    <form action="./" method="post">
      <input name="txtusercheck" /><input name="txtpwdcheck" type="password" />
      <div class="g-recaptcha" data-sitekey="abc"></div>
    </form>
    """
    with patch("app.portal.client.requests.Session") as mock_cls:
        sess = mock_cls.return_value
        sess.headers = {}
        sess.get.return_value = _mock_resp(captcha_page, "https://ecampus.psgtech.ac.in/studzone2/")

        with pytest.raises(CaptchaRequiredError):
            login_studzone2("00X000", "demo", delay_seconds=0.0)

        assert sess.post.call_count == 0


def test_per_page_failure_does_not_break_other_pages():
    sz1 = MagicMock(spec=requests.Session)
    sz2 = MagicMock(spec=requests.Session)

    def side_effect(url, **kwargs):
        assert kwargs.get("verify") is True
        if "EpsWfSeating.aspx" in url:
            raise requests.Timeout("simulated timeout on seating")
        return _mock_resp(
            """
            <span id="LblExamName">SEM EXAMS</span>
            <table id="DgResult">
              <tr><th>Sem</th><th>Course</th><th>Title</th><th>Date</th><th>Slot</th></tr>
              <tr><td>3</td><td>23Z301</td><td>LINEAR ALGEBRA</td><td>16/12/2026</td><td>AFTERNOON</td></tr>
            </table>
            """,
            url=url,
        )

    sz2.get.side_effect = side_effect
    sessions = PortalSessions(
        roll_number="00X000",
        sz1=sz1,
        sz2=sz2,
        sz1_lock=threading.Lock(),
        sz2_lock=threading.Lock(),
        delay_seconds=0.0,
    )

    seating = fetch_seating(sessions)
    exams = fetch_exam_timetable(sessions)

    assert seating["status"] == "error"
    assert exams["status"] == "ready"
    assert len(exams["data"]) == 1
    assert exams["data"][0]["courseCode"] == "23Z301"


def test_portal_ssl_context_enforces_strict_verification_even_with_stale_ssl_cert_file(monkeypatch):
    import ssl

    monkeypatch.setenv("SSL_CERT_FILE", "/nonexistent/stale-ca.pem")
    ctx = build_portal_ssl_context(True)
    assert isinstance(ctx, ssl.SSLContext)
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.check_hostname is True
    assert ctx.cert_store_stats()["x509_ca"] >= 50


def test_async_login_detects_portal_changed_and_logs_without_pii(caplog):
    import asyncio
    import logging
    import httpx
    from app.logging_config import PIIRedactionFilter

    # 1. Missing expected login inputs -> PortalChangedError
    def changed_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text="<html><body><form action='/new-sso'><input name='sso_ticket'/></form></body></html>",
            headers={"Set-Cookie": "ASP.NET_SessionId=SUPERSECRETCOOKIE"},
        )

    transport = httpx.MockTransport(changed_handler)
    real_client = httpx.AsyncClient(transport=transport, follow_redirects=True)

    portal_logger = logging.getLogger("campusos.portal")
    pii_filter = PIIRedactionFilter()
    portal_logger.addFilter(pii_filter)
    try:
        with (
            caplog.at_level(logging.INFO, logger="campusos.portal"),
            patch("app.portal.client._new_async_http_client", return_value=real_client),
        ):
            with pytest.raises(PortalChangedError):
                asyncio.run(async_login_studzone1("25Z209", "SuperSecretPass99!"))

        # 2. HTTP 404 on studzone2 -> PortalChangedError
        transport_404 = httpx.MockTransport(lambda req: httpx.Response(404, text="Not Found"))
        client_404 = httpx.AsyncClient(transport=transport_404, follow_redirects=True)
        with (
            caplog.at_level(logging.INFO, logger="campusos.portal"),
            patch("app.portal.client._new_async_http_client", return_value=client_404),
        ):
            with pytest.raises(PortalChangedError):
                asyncio.run(async_login_studzone2("25Z209", "SuperSecretPass99!"))

        # 3. ConnectError (e.g. TLS or network outage) -> PortalUnavailableError + logs exception & timing
        def fail_connect(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("TLS handshake failed: unable to get local issuer certificate")

        client_err = httpx.AsyncClient(transport=httpx.MockTransport(fail_connect), follow_redirects=True)
        with (
            caplog.at_level(logging.INFO, logger="campusos.portal"),
            patch("app.portal.client._new_async_http_client", return_value=client_err),
        ):
            with pytest.raises(PortalUnavailableError):
                asyncio.run(async_login_studzone1("25Z209", "SuperSecretPass99!"))

        # 4. Timeout -> PortalTimeoutError
        def fail_timeout(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("read timed out")

        client_to = httpx.AsyncClient(transport=httpx.MockTransport(fail_timeout), follow_redirects=True)
        with (
            caplog.at_level(logging.INFO, logger="campusos.portal"),
            patch("app.portal.client._new_async_http_client", return_value=client_to),
        ):
            with pytest.raises(PortalTimeoutError):
                asyncio.run(async_login_studzone1("25Z209", "SuperSecretPass99!"))

        combined_logs = "\n".join(rec.getMessage() for rec in caplog.records)
        assert "elapsed_ms=" in combined_logs
        assert "redirect_path=" in combined_logs
        assert "status=200" in combined_logs
        assert "status=404" in combined_logs
        assert "ConnectError" in combined_logs
        assert "ReadTimeout" in combined_logs
        # Strict PII check: never log roll number, password, or cookie
        assert "25Z209" not in combined_logs
        assert "SuperSecretPass99!" not in combined_logs
        assert "SUPERSECRETCOOKIE" not in combined_logs
    finally:
        portal_logger.removeFilter(pii_filter)
