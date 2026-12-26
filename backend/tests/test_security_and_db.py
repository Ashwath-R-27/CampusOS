"""Unit tests for security helpers, roll decoding, rate limiting, and PostgreSQL per-student isolation."""

from __future__ import annotations

import logging
from datetime import date

import pytest
from cryptography.fernet import Fernet

from app.db.database import Database, derive_academic_term_key
from app.security import (
    CredentialCipher,
    SlidingWindowRateLimiter,
    clean_portal_programme,
    compute_year_of_study,
    crosscheck_year_of_study,
    decode_roll_number,
    generate_session_token,
    hash_session_token,
)
from tests.helpers import make_clean_pg_db


def test_roll_number_decoder():
    cse = decode_roll_number("25z101", portal_programme="BE COMPUTER SCIENCE & ENGINEERING")
    assert cse.roll_number == "25Z101"
    assert cse.dept_code == "Z"
    assert cse.joining_year == 2025
    assert cse.graduation_year == 2029
    assert cse.batch == "2025-2029"
    assert cse.programme == "Computer Science and Engineering"

    ece = decode_roll_number("25L101")
    assert ece.dept_code == "L"
    assert ece.programme == "Electronics and Communication Engineering"

    other = decode_roll_number("24M042", portal_programme="B.E. Mechanical Engineering - Group G1")
    assert other.dept_code == "M"
    assert other.batch == "2024-2028"
    assert other.programme == "B.E. Mechanical Engineering"
    assert clean_portal_programme("BE MECH Group G2") == "BE MECH"

    other_missing = decode_roll_number("24M042", portal_programme=None)
    assert other_missing.programme == "Not yet published"


def test_fernet_credential_cipher_roundtrip():
    key = Fernet.generate_key().decode()
    cipher = CredentialCipher(key)
    assert cipher.configured is True
    ct = cipher.encrypt("demo-secret-pass")
    assert ct != "demo-secret-pass"
    assert cipher.decrypt(ct) == "demo-secret-pass"

    wrong = CredentialCipher(Fernet.generate_key().decode())
    with pytest.raises(ValueError):
        wrong.decrypt(ct)


def test_sliding_window_rate_limiter():
    limiter = SlidingWindowRateLimiter(max_attempts=3, window_seconds=60)
    for _ in range(3):
        allowed, _ = limiter.check_allowed("ip:127.0.0.1")
        assert allowed is True
        limiter.record("ip:127.0.0.1")

    allowed, retry_after = limiter.check_allowed("ip:127.0.0.1")
    assert allowed is False
    assert retry_after >= 1

    limiter.reset("ip:127.0.0.1")
    assert limiter.check_allowed("ip:127.0.0.1")[0] is True


def test_postgresql_rejects_sqlite_urls():
    with pytest.raises(ValueError, match="PostgreSQL"):
        Database("sqlite:///tmp/not_allowed.db")


def test_postgresql_per_student_isolation_simulations_and_cascade_delete():
    db = make_clean_pg_db()
    db.upsert_student("00X001", full_name="Student One", programme="CSE", batch="2025-2029")
    db.upsert_student("00X002", full_name="Student Two", programme="ECE", batch="2025-2029")

    # Datasets are strictly isolated per roll number
    db.save_dataset("00X001", "grades", "ready", {"cgpa": 9.1})
    db.save_dataset("00X002", "grades", "ready", {"cgpa": 8.4})
    assert db.get_dataset("00X001", "grades")["data"]["cgpa"] == 9.1
    assert db.get_dataset("00X002", "grades")["data"]["cgpa"] == 8.4

    # Sessions & encrypted credentials
    raw_tok = generate_session_token()
    th = hash_session_token(raw_tok)
    db.create_session(th, "00X001", ttl_seconds=3600, remember_me=True, encrypted_password="enc")
    sess = db.get_session(th)
    assert sess is not None and sess["roll_number"] == "00X001"
    db.delete_session(th)
    assert db.get_session(th) is None

    # Attendance simulations + pruning when sync date advances
    db.replace_simulations(
        "00X001",
        [
            {"date": "2026-12-08", "period": 2, "courseCode": "23Z301", "status": "absent"},
            {"date": "2026-12-10", "period": 3, "courseCode": "23Z301", "status": "present"},
        ],
        action="mark",
    )
    assert len(db.get_simulations("00X001")) == 2
    assert db.get_simulations("00X002") == []

    pruned = db.prune_simulations_through("00X001", "2026-12-09")
    assert pruned == 1
    remaining = db.get_simulations("00X001")
    assert len(remaining) == 1 and remaining[0]["date"] == "2026-12-10"
    hist = db.get_simulation_history("00X001")
    assert hist[0]["action"] == "sync_pruned"

    # Attendance history deduplicates identical snapshots
    db.record_attendance_history("00X001", "2026-12-09", 85.0, 88.0, 100, 85, 3, 12, [])
    db.record_attendance_history("00X001", "2026-12-09", 85.0, 88.0, 100, 85, 3, 12, [])
    db.record_attendance_history("00X001", "2026-12-10", 85.71, 88.57, 105, 90, 3, 12, [])
    assert len(db.get_attendance_history("00X001")) == 2

    # Full export & full delete cascade
    exported = db.export_student_data("00X001")
    assert exported["student"]["roll_number"] == "00X001"
    assert "grades" in exported["datasets"]

    db.delete_student_data("00X001")
    assert db.get_student("00X001") is None
    assert db.get_dataset("00X001", "grades") is None
    assert db.get_simulations("00X001") == []
    # Student Two remains completely untouched
    assert db.get_student("00X002") is not None
    assert db.get_dataset("00X002", "grades")["data"]["cgpa"] == 8.4


def test_academic_term_ca_pattern_settings_preserve_old_semesters():
    db = make_clean_pg_db()
    # Current and older terms keep 2ca; next semester onwards defaults to 3ca
    assert derive_academic_term_key(2025, 1) == "2025-odd"
    assert derive_academic_term_key(2025, 2) == "2025-even"
    assert derive_academic_term_key(2025, 3) == "2026-odd"
    assert derive_academic_term_key(2025, 4) == "2026-even"
    assert derive_academic_term_key(2024, 5) == "2026-odd"
    assert derive_academic_term_key(2024, 6) == "2026-even"

    assert db.resolve_ca_pattern_for_term("2025-odd") == "2ca"
    assert db.resolve_ca_pattern_for_term("2026-odd") == "2ca"
    assert db.resolve_ca_pattern_for_term("2026-even") == "3ca"
    assert db.resolve_ca_pattern_for_term("2028-odd") == "3ca"

    # Updating a future term never alters old terms
    db.upsert_academic_term("2026-even", "2026-27 Even Semester", "3ca", updated_by="superadmin")
    assert db.resolve_ca_pattern_for_term("2026-odd") == "2ca"
    assert db.resolve_ca_pattern_for_term("2026-even") == "3ca"


def test_departments_seeding_discovery_no_guessing_edit_and_merge():
    db = make_clean_pg_db()

    # Seeded Z and L exist out of the box
    seeded = {d["code"]: d["name"] for d in db.list_departments()}
    assert seeded["Z"] == "Computer Science and Engineering"
    assert seeded["L"] == "Electronics and Communication Engineering"

    # Never guess when portal programme is blank
    assert db.register_department_if_new("M", None) is None
    assert db.register_department_if_new("M", "") is None
    assert db.register_department_if_new("M", "Not yet published") is None
    assert db.resolve_department("M") is None

    # Save new code with real programme name from portal profile
    mech = db.register_department_if_new("M", "BE MECHANICAL ENGINEERING  Group G1")
    assert mech is not None
    assert mech["code"] == "M"
    assert mech["name"] == "BE MECHANICAL ENGINEERING"

    # Existing seeded name is not overwritten by auto-registration
    z_again = db.register_department_if_new("Z", "BE COMPUTER SCIENCE & ENGINEERING")
    assert z_again is not None and z_again["name"] == "Computer Science and Engineering"

    # Super admin can correct department name and propagate to students
    db.upsert_student("25M101", department_code="M", programme="BE MECHANICAL ENGINEERING")
    updated = db.update_department_name("M", "Mechanical Engineering")
    assert updated["name"] == "Mechanical Engineering"
    assert db.get_student("25M101")["programme"] == "Mechanical Engineering"

    # Super admin can merge duplicate/alias code into canonical department
    db.register_department_if_new("CS", "B.E. CSE (Self Supporting)")
    db.upsert_student("25CS01", department_code="CS")
    merged = db.merge_department("CS", "Z")
    assert merged["code"] == "Z"
    assert "CS" in merged["aliases"]
    assert db.get_student("25CS01")["department_code"] == "Z"
    assert db.get_student("25CS01")["programme"] == "Computer Science and Engineering"
    # Future logins with CS resolve to canonical Z
    assert db.resolve_department("CS")["code"] == "Z"


def test_year_of_study_calculation_and_joining_year_mismatch_logging(caplog):
    assert [compute_year_of_study(s) for s in range(1, 9)] == [1, 1, 2, 2, 3, 3, 4, 4]
    assert compute_year_of_study(None) is None

    # Matching case: 25Z209 in Dec 2026 (2026-27 academic year -> expected Year 2), Sem 3 -> Year 2
    with caplog.at_level(logging.WARNING):
        ok = crosscheck_year_of_study("25Z209", semester_number=3, joining_year=2025, reference_date=date(2026, 12, 25))
    assert ok == {"yearOfStudy": 2, "expectedYear": 2, "mismatch": False}
    assert caplog.records == []

    # Mismatch case: 25Z209 with portal Sem 5 -> Year 3 != expected Year 2 -> logs PII-free warning
    with caplog.at_level(logging.WARNING):
        bad = crosscheck_year_of_study("25Z209", semester_number=5, joining_year=2025, reference_date=date(2026, 12, 25))
    assert bad == {"yearOfStudy": 3, "expectedYear": 2, "mismatch": True}
    assert any("Year-of-study mismatch" in r.message for r in caplog.records)
    assert all("25Z209" not in r.message for r in caplog.records)
