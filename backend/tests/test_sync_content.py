"""Tests for Part 7: department-based sync screen, Gemini validation/caching, privacy guard, and non-blocking sync."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

from cryptography.fernet import Fernet

from app.config import Settings
from app.db.database import Database
from app.main import create_app
from app.portal.client import PortalSessions
from app.sync_content import BUILTIN_GENERAL_CONTENT, request_gemini_department_content
from app.sync_manager import stream_full_sync
from tests.helpers import (
    CURRENT_PRIVACY_VERSION,
    TEST_POSTGRES_URL,
    CsrfTestClient as TestClient,
    make_clean_pg_db,
)


VALID_ECE_CONTENT = {
    "memorySymbols": [
        {"id": "vlsi", "label": "VLSI", "emoji": "🔌"},
        {"id": "dsp", "label": "DSP", "emoji": "📡"},
        {"id": "opamp", "label": "OPAMP", "emoji": "⚡"},
        {"id": "rf", "label": "RF", "emoji": "📶"},
        {"id": "fft", "label": "FFT", "emoji": "🌊"},
        {"id": "adc", "label": "ADC", "emoji": "🎛️"},
    ],
    "typingSnippets": [
        "Nyquist sampling theorem requires sampling rate strictly above twice the highest signal frequency.",
        "CMOS inverters dissipate negligible static power while switching rapidly between rail voltages.",
        "An ideal operational amplifier has infinite open-loop gain and zero input bias current.",
        "Fourier transforms map time-domain signals into frequency-domain magnitude and phase spectra.",
    ],
    "quiz": [
        {
            "q": "According to the Nyquist-Shannon theorem, the minimum sampling rate to avoid aliasing is:",
            "options": ["f_max", "2 * f_max", "f_max / 2", "4 * f_max"],
            "answer": 1,
            "explanation": "Sampling at least twice the highest frequency component prevents spectral overlap.",
        },
        {
            "q": "Which semiconductor device is primarily controlled by an electric field at its gate?",
            "options": ["BJT", "MOSFET", "Zener diode", "SCR"],
            "answer": 1,
            "explanation": "A MOSFET modulates channel conductivity via the gate-to-source electric field.",
        },
        {
            "q": "What is the phase shift of an ideal inverting amplifier in mid-band operation?",
            "options": ["0 degrees", "90 degrees", "180 degrees", "270 degrees"],
            "answer": 2,
            "explanation": "An inverting amplifier multiplies the input by a negative gain, giving a 180-degree phase shift.",
        },
        {
            "q": "Which modulation scheme varies the carrier frequency in proportion to the message signal?",
            "options": ["AM", "FM", "ASK", "OOK"],
            "answer": 1,
            "explanation": "Frequency Modulation (FM) encodes instantaneous amplitude into carrier frequency deviation.",
        },
    ],
    "tips": [
        "Always check biasing points and DC operating regions before running small-signal AC analysis.",
        "Sketch pole-zero plots early when designing filters to verify stability and roll-off.",
        "Verify oscilloscope probe attenuation settings (1x vs 10x) before recording lab waveforms.",
        "Practice converting cleanly between dB, linear power ratios, and voltage ratios.",
    ],
}


def _dummy_sessions(roll: str) -> PortalSessions:
    return PortalSessions(
        roll_number=roll,
        sz1=MagicMock(),
        sz2=MagicMock(),
        sz1_lock=threading.Lock(),
        sz2_lock=threading.Lock(),
        delay_seconds=0.0,
    )


def _make_env(tmp_path: Path, *, gemini_key: str = "", gemini_model: str = "gemini-3.5-flash-lite"):
    settings = Settings(
        app_env="test",
        database_url=TEST_POSTGRES_URL,
        posters_dir=str(tmp_path / "posters"),
        frontend_origin="http://localhost:3000",
        encryption_key=Fernet.generate_key().decode(),
        cookie_secure=False,
        gemini_api_key=gemini_key,
        gemini_model=gemini_model,
    )
    db = make_clean_pg_db()
    app = create_app(settings_override=settings, db_override=db)
    return app, db, settings


def _login_student(app, db: Database, roll: str, dept_code: str, dept_name: str, full_name: str) -> TestClient:
    client = TestClient(app)
    with patch("app.main.async_authenticate_portals", side_effect=lambda r, *a, **k: _dummy_sessions(r)):
        r = client.post(
            "/api/auth/login",
            json={
                "rollNumber": roll,
                "password": "SuperSecretPassword!",
                "acceptedPrivacyVersion": CURRENT_PRIVACY_VERSION,
            },
        )
        assert r.status_code == 200
    db.register_department_if_new(dept_code, dept_name)
    db.upsert_student(
        roll,
        full_name=full_name,
        programme=dept_name,
        department_code=dept_code,
        current_semester=3,
        year_of_study=2,
    )
    return client


def test_sync_content_requires_auth_and_uses_builtin_without_key(tmp_path: Path):
    app, db, _ = _make_env(tmp_path, gemini_key="")
    anon = TestClient(app)
    assert anon.get("/api/student/sync-content").status_code == 401

    ece_student = _login_student(
        app, db, "25L104", "L", "Electronics and Communication Engineering", "PRIYA KUMAR"
    )
    with patch("app.sync_content.requests.post") as mock_post:
        res = ece_student.get("/api/student/sync-content")
        assert res.status_code == 200
        body = res.json()
        assert body["departmentCode"] == "L"
        assert body["departmentName"] == "Electronics and Communication Engineering"
        assert body["source"] == "builtin"
        assert body["cacheStatus"] == "fallback"
        assert body["content"] == BUILTIN_GENERAL_CONTENT
        mock_post.assert_not_called()


def test_gemini_sends_only_department_name_caches_and_reuses_per_department(tmp_path: Path):
    app, db, _ = _make_env(tmp_path, gemini_key="fake-secret-gemini-key")

    ece_1 = _login_student(
        app, db, "25L104", "L", "Electronics and Communication Engineering", "PRIYA KUMAR"
    )
    ece_2 = _login_student(
        app, db, "25L209", "L", "Electronics and Communication Engineering", "ARJUN RAO"
    )

    captured_calls: list[dict] = []
    finished = threading.Event()

    def fake_post(url, headers=None, json=None, timeout=None):
        captured_calls.append({"url": url, "headers": headers or {}, "json": json})
        resp = MagicMock()
        resp.raise_for_status = MagicMock()
        resp.json.return_value = {
            "candidates": [
                {
                    "content": {
                        "parts": [{"text": __import__("json").dumps(VALID_ECE_CONTENT)}]
                    }
                }
            ]
        }
        finished.set()
        return resp

    with patch("app.sync_content.requests.post", side_effect=fake_post):
        # First call returns built-in immediately (non-blocking) and launches background generation
        r1 = ece_1.get("/api/student/sync-content")
        assert r1.status_code == 200
        b1 = r1.json()
        assert b1["source"] == "builtin"
        assert b1["cacheStatus"] == "generating"

        assert finished.wait(timeout=3.0), "Background Gemini thread did not complete"
        # Wait briefly for SQLite write to commit
        deadline = time.monotonic() + 2.0
        cached = None
        while time.monotonic() < deadline:
            cached = db.get_department_sync_content("dept:l")
            if cached:
                break
            time.sleep(0.02)
        assert cached is not None

        # Verify ONLY department name was sent — zero PII, zero API key in URL
        assert len(captured_calls) == 1
        call = captured_calls[0]
        assert "fake-secret-gemini-key" not in call["url"]
        assert call["headers"].get("x-goog-api-key") == "fake-secret-gemini-key"
        serialized_body = json.dumps(call["json"])
        assert "Electronics and Communication Engineering" in serialized_body
        for forbidden in ("25L104", "PRIYA KUMAR", "SuperSecretPassword!", "25L209", "ARJUN RAO"):
            assert forbidden not in serialized_body

        # Second student in ECE gets cached Gemini content immediately with NO second HTTP call
        r2 = ece_2.get("/api/student/sync-content")
        assert r2.status_code == 200
        b2 = r2.json()
        assert b2["source"] == "gemini"
        assert b2["cacheStatus"] == "hit"
        assert b2["content"]["memorySymbols"][0]["label"] == "VLSI"
        assert len(captured_calls) == 1


def test_invalid_gemini_json_is_rejected_and_falls_back_cleanly(tmp_path: Path):
    app, db, _ = _make_env(tmp_path, gemini_key="fake-key")
    student = _login_student(app, db, "25M012", "M", "Mechanical Engineering", "ROHIT SHARMA")

    done_event = threading.Event()

    def bad_gemini(*args, **kwargs):
        resp = MagicMock()
        resp.raise_for_status = MagicMock()
        # Invalid schema: only 1 memory symbol, answer out of range
        resp.json.return_value = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "text": json.dumps(
                                    {
                                        "memorySymbols": [{"id": "a", "label": "A", "emoji": "⚙️"}],
                                        "typingSnippets": ["too short"],
                                        "quiz": [{"q": "x", "options": ["1"], "answer": 9, "explanation": "y"}],
                                        "tips": ["no"],
                                    }
                                )
                            }
                        ]
                    }
                }
            ]
        }
        done_event.set()
        return resp

    with patch("app.sync_content.requests.post", side_effect=bad_gemini):
        r1 = student.get("/api/student/sync-content")
        assert r1.status_code == 200
        assert done_event.wait(timeout=3.0)
        time.sleep(0.05)

    # Malformed output MUST NOT be saved to cache, and student still gets clean built-in fallback
    assert db.get_department_sync_content("dept:m") is None
    r2 = student.get("/api/student/sync-content")
    assert r2.status_code == 200
    assert r2.json()["source"] == "builtin"
    assert r2.json()["content"] == BUILTIN_GENERAL_CONTENT


def test_stream_full_sync_never_waits_for_slow_gemini():
    db = make_clean_pg_db()
    db.upsert_student("25L104", department_code="L")
    sessions = _dummy_sessions("25L104")

    gemini_started = threading.Event()
    release_gemini = threading.Event()

    def slow_background_trigger(code, name):
        def _bg():
            gemini_started.set()
            release_gemini.wait(timeout=5.0)
        threading.Thread(target=_bg, daemon=True).start()

    profile_res = (
        {
            "status": "ready",
            "data": {
                "rollNumber": "25L104",
                "name": "PRIYA KUMAR",
                "programme": "Electronics and Communication Engineering",
                "portalProgramme": "B.E. Electronics and Communication Engineering",
                "semesterNumber": 3,
                "semesterLabel": "Semester 3",
                "batch": "2025-2029",
                "groups": [],
            },
        },
        None,
    )

    t0 = time.monotonic()
    with (
        patch("app.sync_manager.fetch_profile_and_photo", return_value=profile_res),
        patch("app.sync_manager.fetch_grades", return_value=({"status": "not_published", "data": {}}, None)),
        patch("app.sync_manager.fetch_courses", return_value={"status": "not_published", "data": {"courses": []}}),
        patch("app.sync_manager.fetch_timetable", return_value={"status": "not_published", "data": {}}),
        patch("app.sync_manager.fetch_internal_marks", return_value={"status": "not_published", "data": {"courses": []}}),
        patch("app.sync_manager.fetch_ca_timetable", return_value={"status": "not_published", "data": []}),
        patch("app.sync_manager.fetch_exam_timetable", return_value={"status": "not_published", "data": []}),
        patch("app.sync_manager.fetch_seating", return_value={"status": "not_published", "data": []}),
        patch("app.sync_manager.fetch_attendance", return_value={"status": "not_published", "data": {"courses": []}}),
        patch("app.sync_manager.fetch_holidays", return_value={"status": "not_published", "data": {"holidays": []}}),
    ):
        chunks = list(
            stream_full_sync(db, sessions, "25L104", on_profile_ready=slow_background_trigger)
        )
    elapsed = time.monotonic() - t0
    release_gemini.set()

    # Sync finished in well under 2 seconds even though Gemini was blocked for 5 seconds
    assert elapsed < 2.0
    assert gemini_started.is_set()
    joined = "".join(chunks)
    assert "event: sync_complete" in joined
    assert '"departmentCode": "L"' in joined
    assert '"departmentName": "Electronics and Communication Engineering"' in joined
