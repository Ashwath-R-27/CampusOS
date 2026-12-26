"""Comprehensive tests for Part 5: roles, one-time CLI super admin, Argon2, rate limits, audit logs, posters & event audience isolation."""

from __future__ import annotations

import io
import json
import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

from cryptography.fernet import Fernet
from PIL import Image

from app.cli import create_super_admin_cli
from app.config import Settings
from app.db.database import Database
from app.main import create_app
from app.portal.client import PortalSessions
from tests.helpers import (
    CURRENT_PRIVACY_VERSION,
    TEST_POSTGRES_URL,
    CsrfTestClient as TestClient,
    make_clean_pg_db,
)


def _dummy_sessions(roll: str) -> PortalSessions:
    return PortalSessions(
        roll_number=roll,
        sz1=MagicMock(),
        sz2=MagicMock(),
        sz1_lock=threading.Lock(),
        sz2_lock=threading.Lock(),
        delay_seconds=0.0,
    )


def _make_jpeg_with_exif() -> bytes:
    img = Image.new("RGB", (64, 64), color=(30, 120, 220))
    exif = Image.Exif()
    exif[0x013B] = "Secret Photographer PII"  # Artist tag
    exif[0x010E] = "Sensitive GPS Location"  # ImageDescription
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())
    return buf.getvalue()


def _make_png_bytes() -> bytes:
    img = Image.new("RGBA", (48, 48), color=(45, 212, 191, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_env(tmp_path: Path, *, rate_limit: int = 5, max_poster_bytes: int = 5 * 1024 * 1024):
    settings = Settings(
        app_env="test",
        database_url=TEST_POSTGRES_URL,
        posters_dir=str(tmp_path / "posters"),
        frontend_origin="http://localhost:3000",
        encryption_key=Fernet.generate_key().decode(),
        cookie_secure=False,
        admin_user_max_failures=rate_limit,
        login_roll_max_failures=rate_limit,
        login_rate_limit_window_seconds=60,
        poster_max_bytes=max_poster_bytes,
    )
    db = make_clean_pg_db()
    app = create_app(settings_override=settings, db_override=db)
    return app, db, settings


def _login_student(app, db: Database, roll: str, sem: int, dept_code: str | None = None) -> TestClient:
    client = TestClient(app)
    with patch("app.main.async_authenticate_portals", side_effect=lambda r, *a, **k: _dummy_sessions(r)):
        r = client.post(
            "/api/auth/login",
            json={"rollNumber": roll, "password": "pw", "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION},
        )
        assert r.status_code == 200
    year = (sem + 1) // 2
    db.upsert_student(
        roll,
        department_code=dept_code,
        current_semester=sem,
        year_of_study=year,
    )
    return client


def test_cli_one_time_super_admin_argon2_rate_limit_and_roles(tmp_path: Path):
    app, db, _ = _make_env(tmp_path, rate_limit=3)

    # Weak password rejected
    assert create_super_admin_cli(db, username="rootadmin", display_name="Root", password="short") == 1
    assert db.has_super_admin() is False

    # First super admin created via CLI
    assert (
        create_super_admin_cli(
            db, username="rootadmin", display_name="Super Admin", password="StrongPassword!2026"
        )
        == 0
    )
    assert db.has_super_admin() is True

    # Argon2id hash verified in DB
    auth_rec = db.get_admin_auth_record("rootadmin")
    assert auth_rec is not None
    assert auth_rec["password_hash"].startswith("$argon2id$")

    # Second CLI run refused (true one-time bootstrap)
    assert (
        create_super_admin_cli(
            db, username="root2", display_name="Another", password="AnotherStrong!2026"
        )
        == 1
    )

    # Unauthenticated calls to admin routes return 401
    anon = TestClient(app)
    for path in ("/api/admin/auth/me", "/api/admin/events", "/api/admin/users", "/api/admin/audit-logs"):
        assert anon.get(path).status_code == 401

    # Rate limit on admin login (both per-IP and per-username)
    rl_client = TestClient(app)
    for _ in range(3):
        assert (
            rl_client.post(
                "/api/admin/auth/login",
                json={"username": "brute_target", "password": "wrongpassword1"},
                headers={"x-forwarded-for": "10.0.0.99"},
            ).status_code
            == 401
        )
    assert (
        rl_client.post(
            "/api/admin/auth/login",
            json={"username": "brute_target", "password": "wrongpassword1"},
            headers={"x-forwarded-for": "10.0.0.99"},
        ).status_code
        == 429
    )

    # Fresh IP / super admin login succeeds
    sa_client = TestClient(app)
    sa_login = sa_client.post(
        "/api/admin/auth/login",
        json={"username": "rootadmin", "password": "StrongPassword!2026"},
        headers={"x-forwarded-for": "10.0.0.1"},
    )
    assert sa_login.status_code == 200
    assert sa_login.json()["role"] == "super_admin"

    # Admin cookie does NOT grant access to student routes
    assert sa_client.get("/api/student/events").status_code == 401

    # Super admin creates a regular admin
    c_resp = sa_client.post(
        "/api/admin/users",
        json={
            "username": "coord1",
            "displayName": "Events Coord",
            "password": "CoordPassword!99",
            "role": "admin",
        },
    )
    assert c_resp.status_code == 201
    admin_id = c_resp.json()["user"]["id"]

    # Regular admin logs in
    admin_client = TestClient(app)
    a_login = admin_client.post(
        "/api/admin/auth/login",
        json={"username": "coord1", "password": "CoordPassword!99"},
        headers={"x-forwarded-for": "10.0.0.2"},
    )
    assert a_login.status_code == 200
    assert a_login.json()["role"] == "admin"

    # Regular admin CANNOT access super-admin-only routes (403)
    assert admin_client.get("/api/admin/users").status_code == 403
    assert (
        admin_client.post(
            "/api/admin/users",
            json={"username": "sneaky", "displayName": "S", "password": "SneakyPassword!99"},
        ).status_code
        == 403
    )
    assert admin_client.patch("/api/admin/departments/Z", json={"name": "Hacked"}).status_code == 403

    # Regular admin CAN read departments, add new department codes, & read events
    assert admin_client.get("/api/admin/departments").status_code == 200
    assert admin_client.get("/api/admin/events").status_code == 200
    add_dept = admin_client.post(
        "/api/admin/departments",
        json={"code": "m", "name": "Mechanical Engineering"},
    )
    assert add_dept.status_code == 201
    assert add_dept.json()["department"]["code"] == "M"
    # Duplicate or invalid code rejected
    assert (
        admin_client.post(
            "/api/admin/departments", json={"code": "M", "name": "Duplicate Mech"}
        ).status_code
        == 409
    )
    assert (
        admin_client.post(
            "/api/admin/departments", json={"code": "123", "name": "Bad Code"}
        ).status_code
        == 400
    )

    # Authenticated student is blocked (403) from all admin routes
    stud_client = _login_student(app, db, "25Z209", sem=3, dept_code="Z")
    assert stud_client.get("/api/admin/events").status_code == 403
    assert stud_client.get("/api/admin/users").status_code == 403
    assert stud_client.get("/api/admin/audit-logs").status_code == 403

    # Super admin disables admin -> existing admin session is immediately invalidated
    assert sa_client.patch(f"/api/admin/users/{admin_id}/status", json={"isActive": False}).status_code == 200
    assert admin_client.get("/api/admin/events").status_code == 401
    assert (
        admin_client.post(
            "/api/admin/auth/login",
            json={"username": "coord1", "password": "CoordPassword!99"},
            headers={"x-forwarded-for": "10.0.0.3"},
        ).status_code
        == 403
    )

    # Super admin re-enables and resets password
    assert sa_client.patch(f"/api/admin/users/{admin_id}/status", json={"isActive": True}).status_code == 200
    assert (
        sa_client.post(
            f"/api/admin/users/{admin_id}/reset-password",
            json={"newPassword": "ResetPassword!2027"},
        ).status_code
        == 200
    )
    # Old password fails, new password works
    assert (
        admin_client.post(
            "/api/admin/auth/login",
            json={"username": "coord1", "password": "CoordPassword!99"},
            headers={"x-forwarded-for": "10.0.0.4"},
        ).status_code
        == 401
    )
    assert (
        admin_client.post(
            "/api/admin/auth/login",
            json={"username": "coord1", "password": "ResetPassword!2027"},
            headers={"x-forwarded-for": "10.0.0.5"},
        ).status_code
        == 200
    )

    # Audit log captured all actions and contains zero passwords
    logs = sa_client.get("/api/admin/audit-logs").json()["logs"]
    actions = {l["action"] for l in logs}
    assert {"super_admin.bootstrap", "admin.login", "admin.create", "admin.disable", "admin.reset_password", "department.create"} <= actions
    raw_logs_str = json.dumps(logs)
    for secret in ("StrongPassword!2026", "CoordPassword!99", "ResetPassword!2027"):
        assert secret not in raw_logs_str


def test_events_poster_exif_stripping_url_validation_and_audience_isolation(tmp_path: Path):
    app, db, _ = _make_env(tmp_path, max_poster_bytes=512 * 1024)
    assert (
        create_super_admin_cli(
            db, username="super1", display_name="Super", password="SuperPassword!2026"
        )
        == 0
    )

    sa = TestClient(app)
    assert (
        sa.post("/api/admin/auth/login", json={"username": "super1", "password": "SuperPassword!2026"}).status_code
        == 200
    )

    # Validation: reject http:// registration link
    bad_url = sa.post(
        "/api/admin/events",
        data={
            "title": "Bad Link Event",
            "description": "Desc",
            "eventDate": "2026-12-28",
            "eventTime": "10:00",
            "registrationUrl": "http://insecure.example.com/register",
            "openToAll": "true",
            "departments": "[]",
            "years": "[]",
        },
    )
    assert bad_url.status_code == 400

    # Validation: reject non-image file disguised as .jpg
    bad_img = sa.post(
        "/api/admin/events",
        data={
            "title": "Bad Poster",
            "description": "Desc",
            "eventDate": "2026-12-28",
            "eventTime": "10:00",
            "openToAll": "true",
            "departments": "[]",
            "years": "[]",
        },
        files={"poster": ("evil.jpg", b"<svg><script>alert(1)</script></svg>", "image/jpeg")},
    )
    assert bad_img.status_code == 400

    # Validation: reject oversized file (> 512KB limit in test config)
    huge_img = sa.post(
        "/api/admin/events",
        data={
            "title": "Oversized Poster",
            "description": "Desc",
            "eventDate": "2026-12-28",
            "eventTime": "10:00",
            "openToAll": "true",
            "departments": "[]",
            "years": "[]",
        },
        files={"poster": ("big.png", b"\x89PNG" + b"0" * (600 * 1024), "image/png")},
    )
    assert huge_img.status_code == 413

    def create_ev(title: str, open_to_all: bool, depts: list[str], years: list[int], jpeg_exif: bool = False) -> int:
        poster_bytes = _make_jpeg_with_exif() if jpeg_exif else _make_png_bytes()
        fname = "poster.jpg" if jpeg_exif else "poster.png"
        ctype = "image/jpeg" if jpeg_exif else "image/png"
        resp = sa.post(
            "/api/admin/events",
            data={
                "title": title,
                "description": f"Details for {title}",
                "eventDate": "2026-12-29",
                "eventTime": "14:00",
                "venue": "Main Auditorium",
                "registrationUrl": "https://events.psgtech.ac.in/register",
                "openToAll": "true" if open_to_all else "false",
                "departments": json.dumps(depts),
                "years": json.dumps(years),
            },
            files={"poster": (fname, poster_bytes, ctype)},
        )
        assert resp.status_code == 201, resp.text
        return resp.json()["event"]["id"]

    # Create full matrix of events
    ev_open = create_ev("Campus Open Fest", True, [], [], jpeg_exif=True)
    ev_cse_all = create_ev("CSE Department Talk", False, ["Z"], [])
    ev_yr2_all = create_ev("Second Year Workshop", False, [], [2])
    ev_cse_yr2 = create_ev("CSE 2nd Year Hackathon", False, ["Z"], [2])
    ev_ece_yr2 = create_ev("ECE 2nd Year VLSI Lab", False, ["L"], [2])
    ev_cse_yr3 = create_ev("CSE 3rd Year Placement Prep", False, ["Z"], [3])

    # Verify EXIF metadata was completely stripped from stored & served JPEG poster
    admin_poster = sa.get(f"/api/admin/events/{ev_open}/poster")
    assert admin_poster.status_code == 200
    assert b"Secret Photographer PII" not in admin_poster.content
    assert b"Sensitive GPS Location" not in admin_poster.content
    with Image.open(io.BytesIO(admin_poster.content)) as cleaned:
        assert len(cleaned.getexif()) == 0

    # Three distinct students: CSE 2nd-year, ECE 2nd-year, CSE 3rd-year
    cse_y2 = _login_student(app, db, "25Z209", sem=3, dept_code="Z")
    ece_y2 = _login_student(app, db, "25L101", sem=3, dept_code="L")
    cse_y3 = _login_student(app, db, "24Z205", sem=5, dept_code="Z")

    all_ids = {ev_open, ev_cse_all, ev_yr2_all, ev_cse_yr2, ev_ece_yr2, ev_cse_yr3}
    expected_visibility = [
        (cse_y2, {ev_open, ev_cse_all, ev_yr2_all, ev_cse_yr2}),
        (ece_y2, {ev_open, ev_yr2_all, ev_ece_yr2}),
        (cse_y3, {ev_open, ev_cse_all, ev_cse_yr3}),
    ]

    for client, allowed_ids in expected_visibility:
        listed = {ev["id"] for ev in client.get("/api/student/events").json()["data"]}
        assert listed == allowed_ids

        # Direct URL protection for BOTH event detail AND poster URL!
        for eid in all_ids:
            detail_r = client.get(f"/api/student/events/{eid}")
            poster_r = client.get(f"/api/student/events/{eid}/poster")
            if eid in allowed_ids:
                assert detail_r.status_code == 200
                assert poster_r.status_code == 200
            else:
                assert detail_r.status_code == 404
                assert poster_r.status_code == 404

    # Unauthenticated direct poster access is also blocked (401)
    assert TestClient(app).get(f"/api/student/events/{ev_cse_yr2}/poster").status_code == 401

    # Edit & Delete flow works cleanly
    upd = sa.put(
        f"/api/admin/events/{ev_cse_yr2}",
        data={
            "title": "CSE 2nd Year Hackathon (Updated)",
            "description": "Updated description",
            "eventDate": "2026-12-30",
            "eventTime": "15:30",
            "venue": "F Block",
            "registrationUrl": "",
            "openToAll": "false",
            "departments": json.dumps(["Z"]),
            "years": json.dumps([2]),
            "removePoster": "true",
        },
    )
    assert upd.status_code == 200
    assert upd.json()["event"]["hasPoster"] is False
    assert cse_y2.get(f"/api/student/events/{ev_cse_yr2}/poster").status_code == 404

    assert sa.delete(f"/api/admin/events/{ev_cse_yr2}").status_code == 200
    assert cse_y2.get(f"/api/student/events/{ev_cse_yr2}").status_code == 404
