"""Tests for verified course plan PDF checks and robust, PII-free profile photo fetching."""

from __future__ import annotations

import base64
import io
import logging
import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests
from cryptography.fernet import Fernet
from PIL import Image

from tests.helpers import (
    CURRENT_PRIVACY_VERSION,
    TEST_POSTGRES_URL,
    CsrfTestClient as TestClient,
    make_clean_pg_db,
)

from app.config import Settings
from app.db.database import Database
from app.main import create_app
from app.parsers.profile import (
    decode_inline_photo,
    parse_studzone2_profile,
    parse_studzone_profile,
)
from app.portal.client import (
    PortalSessions,
    URLS,
    fetch_courses,
    fetch_profile_and_photo,
    resolve_portal_image_url,
    sanitize_photo_url_pattern,
    verify_course_plan_pdf,
)


def _make_synthetic_image(fmt: str = "JPEG", color: tuple[int, int, int] = (30, 120, 200)) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (6, 6), color=color)
    img.save(buf, format=fmt)
    return buf.getvalue()


def _mock_response(
    *,
    status_code: int = 200,
    content: bytes = b"",
    text: str | None = None,
    content_type: str = "text/html; charset=utf-8",
    url: str = "https://ecampus.psgtech.ac.in/studzone/Home/Profile",
) -> MagicMock:
    resp = MagicMock(spec=requests.Response)
    resp.status_code = status_code
    if text is not None and not content:
        content = text.encode("utf-8")
    resp.content = content
    resp.text = text if text is not None else content.decode("utf-8", errors="ignore")
    resp.headers = {"Content-Type": content_type} if content_type else {}
    resp.url = url
    resp.iter_content.side_effect = lambda chunk_size=4096: iter(
        [content[i : i + chunk_size] for i in range(0, len(content), chunk_size)]
    )
    resp.close = MagicMock()
    resp.raise_for_status = MagicMock()
    if status_code >= 400:
        resp.raise_for_status.side_effect = requests.HTTPError(f"HTTP {status_code}")
    return resp


def _sessions(roll: str = "25Z999") -> PortalSessions:
    return PortalSessions(
        roll_number=roll,
        sz1=MagicMock(spec=requests.Session),
        sz2=MagicMock(spec=requests.Session),
        sz1_lock=threading.Lock(),
        sz2_lock=threading.Lock(),
        delay_seconds=0.0,
    )


# ---------------------------------------------------------------------------
# Course Plan PDF verification tests
# ---------------------------------------------------------------------------


def test_verify_course_plan_pdf_distinguishes_valid_missing_and_errors():
    sess = _sessions()

    # 1. Valid PDF (200 + application/pdf + %PDF header) -> available
    sess.sz1.post.return_value = _mock_response(
        status_code=200,
        content=b"%PDF-1.4\n%fake synthetic pdf body\n%%EOF",
        content_type="application/pdf",
        url=URLS["sz1_courseplan_report"],
    )
    assert verify_course_plan_pdf(sess, "23Z301") == "available"

    # 2. HTTP 200 HTML error page (even though portal had a form button) -> missing
    sess.sz1.post.return_value = _mock_response(
        status_code=200,
        text="<html><body><div>Course plan not uploaded yet</div></body></html>",
        content_type="text/html; charset=utf-8",
        url=URLS["sz1_courseplan_report"],
    )
    assert verify_course_plan_pdf(sess, "23Z302") == "missing"

    # 3. Spoofed application/pdf header with HTML body (no %PDF magic bytes) -> missing
    sess.sz1.post.return_value = _mock_response(
        status_code=200,
        text="<html><body>Error</body></html>",
        content_type="application/pdf",
        url=URLS["sz1_courseplan_report"],
    )
    assert verify_course_plan_pdf(sess, "23Z303") == "missing"

    # 4. HTTP 404 -> missing
    sess.sz1.post.return_value = _mock_response(
        status_code=404,
        text="Not Found",
        content_type="text/plain",
        url=URLS["sz1_courseplan_report"],
    )
    assert verify_course_plan_pdf(sess, "23Z304") == "missing"

    # 5. Network timeout -> check_failed (NOT mistaken for missing)
    sess.sz1.post.side_effect = requests.Timeout("timed out")
    assert verify_course_plan_pdf(sess, "23Z305") == "check_failed"
    sess.sz1.post.side_effect = None

    # 6. HTTP 500 server error -> check_failed
    sess.sz1.post.return_value = _mock_response(
        status_code=500,
        text="Internal Server Error",
        content_type="text/html",
        url=URLS["sz1_courseplan_report"],
    )
    assert verify_course_plan_pdf(sess, "23Z306") == "check_failed"

    # 7. Session expired (redirected to studzone1 login form) -> check_failed
    sess.sz1.post.return_value = _mock_response(
        status_code=200,
        text='<form><input name="rollno" /><input name="password" type="password" /></form>',
        content_type="text/html",
        url=URLS["sz1_login"],
    )
    assert verify_course_plan_pdf(sess, "23Z307") == "check_failed"


def test_fetch_courses_rechecks_pdfs_on_every_sync():
    courseplan_html = """
    <html><body>
      <div class="courseplan-card">
        <h5 class="coursecode">23Z301</h5>
        <h6 class="coursename">LINEAR ALGEBRA</h6>
        <form action="/studzone/Attendance/Reports" method="post">
          <input name="coursecode" type="hidden" value="23Z301"/>
        </form>
      </div>
      <div class="courseplan-card">
        <h5 class="coursecode">23Z302</h5>
        <h6 class="coursename">COA</h6>
        <form action="/studzone/Attendance/Reports" method="post">
          <input name="coursecode" type="hidden" value="23Z302"/>
        </form>
      </div>
      <div class="courseplan-card">
        <h5 class="coursecode">23Z303</h5>
        <h6 class="coursename">DATA STRUCTURES</h6>
        <form action="/studzone/Attendance/Reports" method="post">
          <input name="coursecode" type="hidden" value="23Z303"/>
        </form>
      </div>
    </body></html>
    """
    sess = _sessions()
    sess.sz1.get.return_value = _mock_response(
        text=courseplan_html, url=URLS["sz1_courseplan"]
    )
    sess.sz2.get.return_value = _mock_response(text="<html></html>", url=URLS["sz2_grades"])

    # First sync: 23Z301 has PDF, 23Z302 returns HTML error page, 23Z303 times out
    def sync1_post(url, **kwargs):
        code = kwargs["data"]["coursecode"]
        if code == "23Z301":
            return _mock_response(
                content=b"%PDF-1.5\ncontent", content_type="application/pdf", url=url
            )
        if code == "23Z302":
            return _mock_response(text="<html>No plan uploaded</html>", url=url)
        raise requests.ConnectionError("transient network drop")

    sess.sz1.post.side_effect = sync1_post
    res1 = fetch_courses(sess)
    by_code_1 = {c["code"]: c for c in res1["data"]["courses"]}
    assert by_code_1["23Z301"]["coursePlanStatus"] == "available"
    assert by_code_1["23Z301"]["hasCoursePlanPdf"] is True
    assert by_code_1["23Z302"]["coursePlanStatus"] == "missing"
    assert by_code_1["23Z302"]["hasCoursePlanPdf"] is False
    assert by_code_1["23Z303"]["coursePlanStatus"] == "check_failed"
    assert by_code_1["23Z303"]["hasCoursePlanPdf"] is False

    # Second sync: faculty uploaded 23Z302 & 23Z303 now succeeds -> re-checked cleanly
    def sync2_post(url, **kwargs):
        return _mock_response(
            content=b"%PDF-1.7\nuploaded", content_type="application/pdf", url=url
        )

    sess.sz1.post.side_effect = sync2_post
    res2 = fetch_courses(sess)
    by_code_2 = {c["code"]: c for c in res2["data"]["courses"]}
    assert by_code_2["23Z302"]["coursePlanStatus"] == "available"
    assert by_code_2["23Z302"]["hasCoursePlanPdf"] is True
    assert by_code_2["23Z303"]["coursePlanStatus"] == "available"


def test_course_plan_retry_endpoint_updates_cached_course():
    settings = Settings(
        app_env="test",
        database_url=TEST_POSTGRES_URL,
        frontend_origin="http://localhost:3000",
        encryption_key=Fernet.generate_key().decode(),
        cookie_secure=False,
    )
    db = make_clean_pg_db()
    app = create_app(settings_override=settings, db_override=db)
    client = TestClient(app)
    live_sess = _sessions("25Z101")

    with patch("app.main.async_authenticate_portals", return_value=live_sess):
        assert (
            client.post(
                "/api/auth/login",
                json={"rollNumber": "25Z101", "password": "pw", "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION},
            ).status_code
            == 200
        )

    db.save_dataset(
        "25Z101",
        "courses",
        "ready",
        {
            "totalCredits": 4,
            "courseCount": 1,
            "courses": [
                {
                    "code": "23Z301",
                    "name": "Linear Algebra",
                    "categoryCode": "PC",
                    "semester": 3,
                    "courseOption": "Regular",
                    "credits": 4,
                    "kind": "theory",
                    "hasCoursePlanPdf": False,
                    "coursePlanStatus": "check_failed",
                }
            ],
        },
    )

    live_sess.sz1.post.return_value = _mock_response(
        content=b"%PDF-1.4\nverified",
        content_type="application/pdf",
        url=URLS["sz1_courseplan_report"],
    )

    retry_resp = client.post("/api/student/courses/23Z301/plan/check")
    assert retry_resp.status_code == 200
    assert retry_resp.json() == {
        "courseCode": "23Z301",
        "coursePlanStatus": "available",
        "hasCoursePlanPdf": True,
    }

    courses_after = client.get("/api/student/courses").json()["data"]["courses"]
    assert courses_after[0]["coursePlanStatus"] == "available"
    assert courses_after[0]["hasCoursePlanPdf"] is True

    # GET /plan rejects HTML error page with 404
    live_sess.sz1.post.return_value = _mock_response(
        text="<html>Not uploaded</html>",
        content_type="text/html",
        url=URLS["sz1_courseplan_report"],
    )
    plan_resp = client.get("/api/student/courses/23Z301/plan")
    assert plan_resp.status_code == 404


# ---------------------------------------------------------------------------
# Profile photo parsing, fetching, PII-free logging & isolation tests
# ---------------------------------------------------------------------------


def test_profile_photo_url_resolution_and_sanitized_logging():
    resolved = resolve_portal_image_url(
        r"..\Photos\2025 Batch\25Z999.JPG",
        "https://ecampus.psgtech.ac.in/studzone/Home/Profile",
        "https://ecampus.psgtech.ac.in/studzone/",
    )
    assert resolved == "https://ecampus.psgtech.ac.in/studzone/Photos/2025%20Batch/25Z999.JPG"

    # Sanitized pattern must keep .JPG casing & structure while NEVER containing roll number
    pattern = sanitize_photo_url_pattern(resolved)
    assert "25Z999" not in pattern
    assert pattern.endswith("/<file>.JPG")

    # External hosts are blocked
    assert (
        resolve_portal_image_url(
            "https://evil.example.com/photo.jpg",
            URLS["sz1_profile"],
            "https://ecampus.psgtech.ac.in/studzone/",
        )
        is None
    )


def test_inline_base64_handles_case_whitespace_and_missing_padding():
    jpeg = _make_synthetic_image("JPEG")
    raw_b64 = base64.b64encode(jpeg).decode("ascii").rstrip("=")
    # Split across lines with uppercase DATA:IMAGE/JPG scheme
    messy_uri = f"  DATA:IMAGE/JPG;BASE64, {raw_b64[:12]}\n{raw_b64[12:]}  "
    decoded = decode_inline_photo(messy_uri)
    assert decoded is not None
    assert decoded[1] == "image/jpeg"
    assert decoded[0] == jpeg


def test_sz1_relative_url_with_spaces_uppercase_ext_and_referer(caplog):
    jpeg = _make_synthetic_image("JPEG")
    sz1_html = """
    <html><body><div class="profile-card">
      <div class="profile-picture">
        <img alt="Profile Picture" src="../Student Photos/25Z999.JPG" />
      </div>
      <h2 class="profile-name">JUNIOR STUDENT</h2>
      <p class="profile-role">BE COMPUTER SCIENCE</p>
      <ul class="profile-info">
        <li><strong>Roll No</strong><span>25Z999</span></li>
        <li><strong>Sem No</strong><span>1</span></li>
      </ul>
    </div></body></html>
    """
    sess = _sessions("25Z999")

    def sz1_get(url, **kwargs):
        if url == URLS["sz1_profile"]:
            return _mock_response(text=sz1_html, url=URLS["sz1_profile"])
        assert url == "https://ecampus.psgtech.ac.in/studzone/Student%20Photos/25Z999.JPG"
        assert kwargs["headers"]["Referer"] == URLS["sz1_profile"]
        assert "image/" in kwargs["headers"]["Accept"]
        # Even if IIS serves application/octet-stream for .JPG, magic-byte validation accepts it
        return _mock_response(
            status_code=200,
            content=jpeg,
            content_type="application/octet-stream",
            url=url,
        )

    sess.sz1.get.side_effect = sz1_get
    sess.sz2.get.return_value = _mock_response(text="<html></html>", url=URLS["sz2_profile"])

    with caplog.at_level(logging.INFO, logger="campusos.photo"):
        profile, photo = fetch_profile_and_photo(sess)

    assert photo is not None
    assert photo[1] == "image/jpeg"
    assert photo[0] == jpeg
    assert profile["data"]["hasPhoto"] is True

    # Log verification: status, content_type, size, url_pattern present; NEVER roll no or image
    assert len(caplog.records) >= 1
    combined_logs = "\n".join(r.getMessage() for r in caplog.records)
    assert "status=200" in combined_logs
    assert "content_type=image/jpeg" in combined_logs
    assert f"size={len(jpeg)}" in combined_logs
    assert ".JPG" in combined_logs
    assert "25Z999" not in combined_logs


def test_sz1_placeholder_falls_back_to_sz2_aspx_with_misleading_text_html_content_type():
    png = _make_synthetic_image("PNG")
    sz1_html = """
    <html><body><div class="profile-card">
      <div class="profile-picture">
        <img src="/studzone/assets/images/user_profile.png" />
      </div>
      <h2 class="profile-name">JUNIOR STUDENT</h2>
      <ul class="profile-info"><li><strong>Roll No</strong><span>25M888</span></li></ul>
    </div></body></html>
    """
    sz2_html = """
    <html><body>
      <img id="Title1_Image1" src="Images/PSG.png" />
      <img id="ctl00_ContentPlaceHolder1_ImgStud" src="WfAttStudPhoto.aspx" />
      <table id="ItStud"><tr><td>Name</td><td>:</td><td>JUNIOR STUDENT</td></tr></table>
    </body></html>
    """
    sess = _sessions("25M888")
    sess.sz1.get.return_value = _mock_response(text=sz1_html, url=URLS["sz1_profile"])

    def sz2_get(url, **kwargs):
        if url == URLS["sz2_profile"]:
            return _mock_response(text=sz2_html, url=URLS["sz2_profile"])
        assert url == URLS["sz2_photo"]
        assert kwargs["headers"]["Referer"] == URLS["sz2_profile"]
        # Classic ASP.NET .aspx bug: returns valid PNG bytes with text/html Content-Type
        return _mock_response(
            status_code=200,
            content=png,
            content_type="text/html; charset=utf-8",
            url=url,
        )

    sess.sz2.get.side_effect = sz2_get

    profile, photo = fetch_profile_and_photo(sess)
    assert photo is not None
    assert photo[1] == "image/png"
    assert photo[0] == png
    assert profile["data"]["hasPhoto"] is True


def test_sz2_inline_data_uri_and_missing_photo_handling():
    # Inline data URI on studzone2 is decoded cleanly instead of throwing InvalidSchema
    png = _make_synthetic_image("PNG")
    b64 = base64.b64encode(png).decode("ascii")
    sz2_html = f'<form><img id="ImgStud" src="data:image/png;base64,{b64}" /></form>'
    sess = _sessions("25Z777")
    sess.sz1.get.return_value = _mock_response(text="<html></html>", url=URLS["sz1_profile"])
    sess.sz2.get.return_value = _mock_response(text=sz2_html, url=URLS["sz2_profile"])

    profile, photo = fetch_profile_and_photo(sess)
    assert photo is not None
    assert photo[1] == "image/png"
    assert profile["data"]["hasPhoto"] is True

    # Portal genuinely has no photo (only HTML error page) -> hasPhoto is False
    sz2_empty = '<form><img id="ImgStud" src="WfAttStudPhoto.aspx" /></form>'
    sess2 = _sessions("25Z778")
    sess2.sz1.get.return_value = _mock_response(text="<html></html>", url=URLS["sz1_profile"])
    sess2.sz2.get.side_effect = lambda url, **kw: (
        _mock_response(text=sz2_empty, url=URLS["sz2_profile"])
        if url == URLS["sz2_profile"]
        else _mock_response(status_code=200, text="<html>No photo</html>", url=url)
    )
    profile_none, photo_none = fetch_profile_and_photo(sess2)
    assert photo_none is None
    assert profile_none["data"]["hasPhoto"] is False


def test_photo_endpoint_serves_only_to_owner_and_sets_private_headers():
    settings = Settings(
        app_env="test",
        database_url=TEST_POSTGRES_URL,
        frontend_origin="http://localhost:3000",
        encryption_key=Fernet.generate_key().decode(),
        cookie_secure=False,
    )
    db = make_clean_pg_db()
    app = create_app(settings_override=settings, db_override=db)

    c1 = TestClient(app)
    c2 = TestClient(app)
    anon = TestClient(app)

    with patch("app.main.async_authenticate_portals", side_effect=lambda roll, *a, **k: _sessions(roll)):
        assert (
            c1.post(
                "/api/auth/login",
                json={"rollNumber": "25Z001", "password": "pw1", "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION},
            ).status_code
            == 200
        )
        assert (
            c2.post(
                "/api/auth/login",
                json={"rollNumber": "25Z002", "password": "pw2", "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION},
            ).status_code
            == 200
        )

    photo_a = _make_synthetic_image("JPEG", color=(200, 10, 10))
    db.set_student_photo("25Z001", photo_a, "image/jpeg")

    # Owner gets their exact photo with strict privacy/no-store headers
    r1 = c1.get("/api/student/photo")
    assert r1.status_code == 200
    assert r1.content == photo_a
    assert r1.headers["content-type"] == "image/jpeg"
    assert "private" in r1.headers["cache-control"]
    assert "no-store" in r1.headers["cache-control"]
    assert "Cookie" in r1.headers["vary"]
    assert r1.headers["x-content-type-options"] == "nosniff"

    # Other logged-in student with no photo gets 404 (never sees student 1's photo)
    assert c2.get("/api/student/photo").status_code == 404
    assert c2.get("/api/auth/me").json()["hasPhoto"] is False

    # Unauthenticated caller gets 401
    assert anon.get("/api/student/photo").status_code == 401

    # Re-sync when portal genuinely has no photo clears stale cached photo
    with patch(
        "app.sync_manager.fetch_profile_and_photo",
        return_value=(
            {
                "status": "ready",
                "data": {
                    "rollNumber": "25Z001",
                    "name": "STUDENT ONE",
                    "programme": "Computer Science and Engineering",
                    "batch": "2025-2029",
                    "hasPhoto": False,
                    "photoUrl": None,
                    "groups": [],
                },
            },
            None,
        ),
    ):
        assert c1.post("/api/sync/retry/profile").status_code == 200

    assert c1.get("/api/student/photo").status_code == 404
    assert c1.get("/api/student/profile").json()["data"]["hasPhoto"] is False
