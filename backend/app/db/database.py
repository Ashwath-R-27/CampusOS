"""PostgreSQL (Neon-compatible) SQLAlchemy Core repository."""

from __future__ import annotations

import hashlib
import json
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

from sqlalchemy import (
    Connection,
    Engine,
    Table,
    and_,
    create_engine,
    delete,
    desc,
    func,
    or_,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.config import normalize_database_url
from app.db.models import (
    academic_term_settings_table,
    admin_sessions_table,
    admin_users_table,
    attendance_history_table,
    attendance_simulations_table,
    audit_logs_table,
    auth_rate_limit_failures_table,
    dataset_snapshots_table,
    department_sync_content_table,
    departments_table,
    events_table,
    holiday_overrides_table,
    metadata,
    portal_runtime_state_table,
    portal_sessions_table,
    sessions_table,
    simulation_history_table,
    student_sync_locks_table,
    students_table,
    sync_runs_table,
    user_settings_table,
    year_academic_settings_table,
)
from app.security import SEEDED_DEPARTMENTS, clean_portal_programme, decode_roll_number

SEEDED_ACADEMIC_TERMS: list[tuple[str, str, str]] = [
    ("2025-odd", "2025-26 Odd Semester", "2ca"),
    ("2025-even", "2025-26 Even Semester", "2ca"),
    ("2026-odd", "2026-27 Odd Semester", "2ca"),
    ("2026-even", "2026-27 Even Semester", "3ca"),
    ("2027-odd", "2027-28 Odd Semester", "3ca"),
    ("2027-even", "2027-28 Even Semester", "3ca"),
]


def _term_sort_tuple(term_key: str) -> tuple[int, int]:
    parts = term_key.strip().lower().split("-")
    if len(parts) == 2 and parts[0].isdigit() and parts[1] in ("odd", "even"):
        return (int(parts[0]), 0 if parts[1] == "odd" else 1)
    return (0, 0)


def derive_academic_term_key(
    joining_year: int | None = None,
    semester_number: int | None = None,
    reference_date: str | None = None,
) -> str:
    """
    Determines canonical academic term key (e.g., '2026-odd', '2026-even').
    Uses (joining_year, semester_number) when available so each semester maps
    deterministically to its exact academic term; falls back to calendar date.
    """
    if joining_year and semester_number and semester_number >= 1:
        acad_start = joining_year + (semester_number - 1) // 2
        parity = "odd" if semester_number % 2 == 1 else "even"
        return f"{acad_start}-{parity}"

    if reference_date:
        try:
            ref_dt = datetime.strptime(reference_date[:10], "%Y-%m-%d")
        except ValueError:
            ref_dt = datetime.now(timezone.utc)
    else:
        ref_dt = datetime.now(timezone.utc)

    if ref_dt.month >= 6:
        return f"{ref_dt.year}-odd"
    return f"{ref_dt.year - 1}-even"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _resolve_engine_url(db_url: str) -> str:
    """Validates and normalizes a PostgreSQL connection string for SQLAlchemy + psycopg3."""
    norm = normalize_database_url(str(db_url or ""))
    if not norm or not norm.startswith("postgresql"):
        raise ValueError(
            "Only PostgreSQL database URLs are supported "
            "(e.g. postgresql://user:pass@host/dbname?sslmode=require)."
        )
    return norm


class Database:
    """PostgreSQL-only SQLAlchemy repository (Neon & local PostgreSQL compatible)."""

    def __init__(
        self,
        db_url: str,
        *,
        pool_size: int = 10,
        max_overflow: int = 20,
        pool_timeout: int = 30,
        auto_create_schema: bool = True,
    ) -> None:
        self.db_url = _resolve_engine_url(db_url)
        self.engine: Engine = create_engine(
            self.db_url,
            pool_size=max(2, pool_size),
            max_overflow=max(0, max_overflow),
            pool_timeout=max(5, pool_timeout),
            pool_pre_ping=True,
            pool_recycle=300,
            connect_args={"prepare_threshold": None},
            future=True,
        )

        if auto_create_schema:
            self.init_schema()
        else:
            self.ensure_seeded()

    def dispose(self) -> None:
        self.engine.dispose()

    def _upsert(self, table: Table):
        return pg_insert(table)

    @contextmanager
    def connect(self) -> Iterator[Connection]:
        with self.engine.begin() as conn:
            yield conn

    def ping(self) -> bool:
        try:
            with self.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return True
        except Exception:
            return False

    def init_schema(self) -> None:
        metadata.create_all(self.engine)
        self.ensure_seeded()

    def ensure_seeded(self) -> None:
        """Idempotently inserts seeded departments, academic terms, and backfills student codes."""
        now = utc_now_iso()
        with self.connect() as conn:
            for dept_code, dept_name in SEEDED_DEPARTMENTS.items():
                stmt = (
                    self._upsert(departments_table)
                    .values(
                        code=dept_code,
                        name=dept_name,
                        is_seeded=1,
                        merged_into=None,
                        created_at=now,
                        updated_at=now,
                    )
                    .on_conflict_do_nothing(index_elements=["code"])
                )
                conn.execute(stmt)

            for term_key, label, ca_pattern in SEEDED_ACADEMIC_TERMS:
                stmt = (
                    self._upsert(academic_term_settings_table)
                    .values(
                        term_key=term_key,
                        label=label,
                        ca_pattern=ca_pattern,
                        updated_by="system",
                        created_at=now,
                        updated_at=now,
                    )
                    .on_conflict_do_nothing(index_elements=["term_key"])
                )
                conn.execute(stmt)

            rows = conn.execute(
                select(
                    students_table.c.roll_number,
                    students_table.c.department_code,
                    students_table.c.joining_year,
                ).where(
                    or_(
                        students_table.c.department_code.is_(None),
                        students_table.c.joining_year.is_(None),
                    )
                )
            ).mappings().all()
            for r in rows:
                decoded = decode_roll_number(r["roll_number"])
                conn.execute(
                    update(students_table)
                    .where(students_table.c.roll_number == r["roll_number"])
                    .values(
                        department_code=r["department_code"] or decoded.dept_code,
                        joining_year=r["joining_year"] if r["joining_year"] is not None else decoded.joining_year,
                    )
                )

    # --- Departments ---

    def resolve_department(self, code: str | None) -> dict[str, Any] | None:
        """Resolves a department code (following any super-admin merge chain) to its canonical entry."""
        if not code:
            return None
        current = code.strip().upper()
        if not current:
            return None
        with self.connect() as conn:
            visited: set[str] = set()
            row = None
            while current and current not in visited:
                visited.add(current)
                row = conn.execute(
                    select(departments_table).where(departments_table.c.code == current)
                ).mappings().first()
                if not row:
                    return None
                if row["merged_into"]:
                    current = row["merged_into"]
                else:
                    break
            if not row or row["merged_into"]:
                return None
            aliases = [
                r["code"]
                for r in conn.execute(
                    select(departments_table.c.code)
                    .where(departments_table.c.merged_into == row["code"])
                    .order_by(departments_table.c.code.asc())
                ).mappings().all()
            ]
            return {
                "code": row["code"],
                "name": row["name"],
                "isSeeded": bool(row["is_seeded"]),
                "mergedInto": row["merged_into"],
                "aliases": aliases,
                "createdAt": row["created_at"],
                "updatedAt": row["updated_at"],
            }

    def list_departments(self, include_merged: bool = False) -> list[dict[str, Any]]:
        with self.connect() as conn:
            stmt = select(departments_table).order_by(departments_table.c.code.asc())
            if not include_merged:
                stmt = stmt.where(departments_table.c.merged_into.is_(None))
            rows = conn.execute(stmt).mappings().all()

            alias_rows = conn.execute(
                select(departments_table.c.code, departments_table.c.merged_into)
                .where(departments_table.c.merged_into.is_not(None))
                .order_by(departments_table.c.code.asc())
            ).mappings().all()
            aliases_by_target: dict[str, list[str]] = {}
            for a in alias_rows:
                aliases_by_target.setdefault(a["merged_into"], []).append(a["code"])

            count_rows = conn.execute(
                select(
                    students_table.c.department_code,
                    func.count().label("cnt"),
                )
                .where(students_table.c.department_code.is_not(None))
                .group_by(students_table.c.department_code)
            ).mappings().all()
            counts = {c["department_code"]: int(c["cnt"]) for c in count_rows}

            return [
                {
                    "code": r["code"],
                    "name": r["name"],
                    "isSeeded": bool(r["is_seeded"]),
                    "mergedInto": r["merged_into"],
                    "aliases": aliases_by_target.get(r["code"], []),
                    "studentCount": counts.get(r["code"], 0),
                    "createdAt": r["created_at"],
                    "updatedAt": r["updated_at"],
                }
                for r in rows
            ]

    def register_department_if_new(
        self,
        code: str | None,
        portal_programme: str | None,
    ) -> dict[str, Any] | None:
        """
        Returns the canonical department if `code` is already known (seeded, saved, or merged).
        If `code` is new, saves it ONLY using the real programme name from the portal profile.
        """
        if not code:
            return None
        norm_code = code.strip().upper()
        if not norm_code:
            return None

        existing = self.resolve_department(norm_code)
        if existing:
            return existing

        cleaned_name = clean_portal_programme(portal_programme)
        if not cleaned_name:
            return None

        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                self._upsert(departments_table)
                .values(
                    code=norm_code,
                    name=cleaned_name,
                    is_seeded=0,
                    merged_into=None,
                    created_at=now,
                    updated_at=now,
                )
                .on_conflict_do_nothing(index_elements=["code"])
            )
        return self.resolve_department(norm_code)

    def create_department(self, code: str, name: str) -> dict[str, Any]:
        norm_code = (code or "").strip().upper()
        cleaned_name = " ".join((name or "").split()).strip()
        if not norm_code or not norm_code.isalpha() or len(norm_code) > 10:
            raise ValueError("Department code must be 1–10 letters (e.g. Z, L, M, MX).")
        if len(cleaned_name) < 2 or len(cleaned_name) > 160:
            raise ValueError("Department name must be 2–160 characters.")
        now = utc_now_iso()
        with self.connect() as conn:
            exists = conn.execute(
                select(departments_table.c.code, departments_table.c.merged_into).where(
                    departments_table.c.code == norm_code
                )
            ).mappings().first()
            if exists:
                if exists["merged_into"]:
                    raise FileExistsError(
                        f"Department code '{norm_code}' is already merged into '{exists['merged_into']}'."
                    )
                raise FileExistsError(f"Department code '{norm_code}' already exists.")
            conn.execute(
                departments_table.insert().values(
                    code=norm_code,
                    name=cleaned_name,
                    is_seeded=0,
                    merged_into=None,
                    created_at=now,
                    updated_at=now,
                )
            )
        return self.resolve_department(norm_code)  # type: ignore[return-value]

    def update_department_name(self, code: str, new_name: str) -> dict[str, Any]:
        norm_code = code.strip().upper()
        cleaned = " ".join(new_name.split()).strip()
        if not cleaned:
            raise ValueError("Department name cannot be empty.")
        canonical = self.resolve_department(norm_code)
        if not canonical:
            raise KeyError(f"Department '{norm_code}' not found.")
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                update(departments_table)
                .where(departments_table.c.code == canonical["code"])
                .values(name=cleaned, updated_at=now)
            )
            conn.execute(
                update(students_table)
                .where(students_table.c.department_code == canonical["code"])
                .values(programme=cleaned, updated_at=now)
            )
        return self.resolve_department(canonical["code"])  # type: ignore[return-value]

    def merge_department(self, source_code: str, target_code: str) -> dict[str, Any]:
        src = source_code.strip().upper()
        tgt = target_code.strip().upper()
        if not src or not tgt or src == tgt:
            raise ValueError("Source and target department codes must be different.")
        src_entry = self.resolve_department(src)
        tgt_entry = self.resolve_department(tgt)
        if not src_entry:
            raise KeyError(f"Source department '{src}' not found.")
        if not tgt_entry:
            raise KeyError(f"Target department '{tgt}' not found.")
        if src_entry["code"] == tgt_entry["code"]:
            raise ValueError("Source and target already resolve to the same department.")

        now = utc_now_iso()
        src_canon = src_entry["code"]
        tgt_canon = tgt_entry["code"]
        tgt_name = tgt_entry["name"]

        with self.connect() as conn:
            conn.execute(
                update(departments_table)
                .where(
                    or_(
                        departments_table.c.code == src_canon,
                        departments_table.c.merged_into == src_canon,
                    )
                )
                .values(merged_into=tgt_canon, updated_at=now)
            )
            conn.execute(
                update(students_table)
                .where(students_table.c.department_code == src_canon)
                .values(department_code=tgt_canon, programme=tgt_name, updated_at=now)
            )
            ev_rows = conn.execute(
                select(events_table.c.id, events_table.c.audience_departments_json)
            ).mappings().all()
            for ev in ev_rows:
                depts = json.loads(ev["audience_departments_json"] or "[]")
                if src_canon in depts:
                    remapped = sorted({tgt_canon if d == src_canon else d for d in depts})
                    conn.execute(
                        update(events_table)
                        .where(events_table.c.id == ev["id"])
                        .values(audience_departments_json=json.dumps(remapped), updated_at=now)
                    )

        return self.resolve_department(tgt_canon)  # type: ignore[return-value]

    # --- Students ---

    def upsert_student(
        self,
        roll_number: str,
        full_name: str | None = None,
        programme: str | None = None,
        batch: str | None = None,
        department_code: str | None = None,
        joining_year: int | None = None,
        current_semester: int | None = None,
        year_of_study: int | None = None,
        privacy_consent_version: str | None = None,
        privacy_consented_at: str | None = None,
    ) -> None:
        now = utc_now_iso()
        resolved_code = department_code.strip().upper() if department_code else None
        resolved_programme = programme
        if resolved_code:
            dept = self.resolve_department(resolved_code)
            if dept:
                resolved_code = dept["code"]
                if not resolved_programme or resolved_programme.lower() == "not yet published":
                    resolved_programme = dept["name"]

        stmt = self._upsert(students_table).values(
            roll_number=roll_number,
            full_name=full_name,
            programme=resolved_programme,
            batch=batch,
            department_code=resolved_code,
            joining_year=joining_year,
            current_semester=current_semester,
            year_of_study=year_of_study,
            privacy_consent_version=privacy_consent_version,
            privacy_consented_at=privacy_consented_at,
            created_at=now,
            updated_at=now,
        )
        excluded = stmt.excluded
        stmt = stmt.on_conflict_do_update(
            index_elements=["roll_number"],
            set_={
                "full_name": func.coalesce(excluded.full_name, students_table.c.full_name),
                "programme": func.coalesce(excluded.programme, students_table.c.programme),
                "batch": func.coalesce(excluded.batch, students_table.c.batch),
                "department_code": func.coalesce(
                    excluded.department_code, students_table.c.department_code
                ),
                "joining_year": func.coalesce(excluded.joining_year, students_table.c.joining_year),
                "current_semester": func.coalesce(
                    excluded.current_semester, students_table.c.current_semester
                ),
                "year_of_study": func.coalesce(
                    excluded.year_of_study, students_table.c.year_of_study
                ),
                "privacy_consent_version": func.coalesce(
                    excluded.privacy_consent_version, students_table.c.privacy_consent_version
                ),
                "privacy_consented_at": func.coalesce(
                    excluded.privacy_consented_at, students_table.c.privacy_consented_at
                ),
                "updated_at": excluded.updated_at,
            },
        )
        with self.connect() as conn:
            conn.execute(stmt)

    def record_privacy_consent(self, roll_number: str, version: str) -> str:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                update(students_table)
                .where(students_table.c.roll_number == roll_number)
                .values(
                    privacy_consent_version=version,
                    privacy_consented_at=now,
                    updated_at=now,
                )
            )
        return now

    def set_sync_attempt_status(
        self,
        roll_number: str,
        sync_status: str,
        error_message: str | None = None,
        *,
        mark_failed: bool = False,
    ) -> str:
        now = utc_now_iso()
        values: dict[str, Any] = {
            "last_sync_status": sync_status,
            "last_sync_error": error_message,
            "last_sync_attempted_at": now,
            "updated_at": now,
        }
        if mark_failed:
            values["last_failed_sync_at"] = now
        with self.connect() as conn:
            conn.execute(
                update(students_table)
                .where(students_table.c.roll_number == roll_number)
                .values(**values)
            )
        return now

    def clear_last_failed_sync(self, roll_number: str) -> None:
        with self.connect() as conn:
            conn.execute(
                update(students_table)
                .where(students_table.c.roll_number == roll_number.strip().upper())
                .values(last_failed_sync_at=None)
            )

    def set_student_photo(self, roll_number: str, photo_bytes: bytes, content_type: str) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                update(students_table)
                .where(students_table.c.roll_number == roll_number)
                .values(photo_bytes=photo_bytes, photo_content_type=content_type, updated_at=now)
            )

    def clear_student_photo(self, roll_number: str) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                update(students_table)
                .where(students_table.c.roll_number == roll_number)
                .values(photo_bytes=None, photo_content_type=None, updated_at=now)
            )

    def get_student_photo(self, roll_number: str) -> tuple[bytes, str] | None:
        with self.connect() as conn:
            row = conn.execute(
                select(students_table.c.photo_bytes, students_table.c.photo_content_type).where(
                    students_table.c.roll_number == roll_number
                )
            ).mappings().first()
            if not row or not row["photo_bytes"]:
                return None
            return bytes(row["photo_bytes"]), row["photo_content_type"] or "image/jpeg"

    def set_last_synced(
        self,
        roll_number: str,
        synced_at: str | None = None,
        *,
        sync_status: str = "ok",
        sync_error: str | None = None,
        mark_successful: bool | None = None,
        mark_manual_success: bool = False,
        mark_failed: bool = False,
        clear_failed: bool | None = None,
    ) -> str:
        ts = synced_at or utc_now_iso()
        effective_success = (sync_status == "ok") if mark_successful is None else mark_successful
        effective_clear_failed = effective_success if clear_failed is None else clear_failed
        values: dict[str, Any] = {
            "last_synced_at": ts,
            "last_sync_status": sync_status,
            "last_sync_error": sync_error,
            "last_sync_attempted_at": ts,
            "updated_at": ts,
        }
        if effective_success:
            values["last_successful_sync_at"] = ts
        if mark_manual_success:
            values["last_manual_sync_at"] = ts
        if mark_failed:
            values["last_failed_sync_at"] = ts
        elif effective_clear_failed:
            values["last_failed_sync_at"] = None
        with self.connect() as conn:
            conn.execute(
                update(students_table)
                .where(students_table.c.roll_number == roll_number)
                .values(**values)
            )
        return ts

    def get_student(self, roll_number: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                select(
                    students_table.c.roll_number,
                    students_table.c.full_name,
                    students_table.c.programme,
                    students_table.c.batch,
                    students_table.c.department_code,
                    students_table.c.joining_year,
                    students_table.c.current_semester,
                    students_table.c.year_of_study,
                    students_table.c.photo_bytes.is_not(None).label("has_photo"),
                    students_table.c.last_synced_at,
                    students_table.c.last_successful_sync_at,
                    students_table.c.last_manual_sync_at,
                    students_table.c.last_failed_sync_at,
                    students_table.c.last_sync_status,
                    students_table.c.last_sync_error,
                    students_table.c.last_sync_attempted_at,
                    students_table.c.privacy_consent_version,
                    students_table.c.privacy_consented_at,
                    students_table.c.created_at,
                    students_table.c.updated_at,
                ).where(students_table.c.roll_number == roll_number)
            ).mappings().first()
            return dict(row) if row else None

    # --- Sessions ---

    def create_session(
        self,
        token_hash: str,
        roll_number: str,
        ttl_seconds: int,
        remember_me: bool = True,
        encrypted_password: str | None = None,
        *,
        login_sync_pending: bool = False,
    ) -> str:
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()
        expires_at = (now_dt + timedelta(seconds=ttl_seconds)).isoformat()
        with self.connect() as conn:
            conn.execute(
                sessions_table.insert().values(
                    token_hash=token_hash,
                    roll_number=roll_number,
                    remember_me=1 if remember_me else 0,
                    encrypted_password=encrypted_password,
                    login_sync_pending=1 if login_sync_pending else 0,
                    password_invalidated=0,
                    last_seen_at=now_iso,
                    created_at=now_iso,
                    expires_at=expires_at,
                )
            )
        return expires_at

    def get_session(self, token_hash: str) -> dict[str, Any] | None:
        now = utc_now_iso()
        with self.connect() as conn:
            row = conn.execute(
                select(sessions_table).where(sessions_table.c.token_hash == token_hash)
            ).mappings().first()
            if not row:
                return None
            if row["expires_at"] <= now:
                conn.execute(
                    delete(sessions_table).where(sessions_table.c.token_hash == token_hash)
                )
                return None
            return dict(row)

    def touch_session(self, token_hash: str, ttl_seconds: int) -> str:
        """Extends a rolling student session's expiry and last_seen_at in PostgreSQL."""
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()
        expires_at = (now_dt + timedelta(seconds=ttl_seconds)).isoformat()
        with self.connect() as conn:
            conn.execute(
                update(sessions_table)
                .where(sessions_table.c.token_hash == token_hash)
                .values(last_seen_at=now_iso, expires_at=expires_at)
            )
        return expires_at

    def consume_session_login_sync_pending(self, token_hash: str) -> bool:
        """Atomically consumes the one-time post-login full-sync flag on a session."""
        with self.connect() as conn:
            res = conn.execute(
                update(sessions_table)
                .where(
                    and_(
                        sessions_table.c.token_hash == token_hash,
                        sessions_table.c.login_sync_pending == 1,
                    )
                )
                .values(login_sync_pending=0)
                .returning(sessions_table.c.token_hash)
            )
            return res.first() is not None

    def invalidate_stored_password_for_roll(
        self,
        roll_number: str,
        *,
        token_hash: str | None = None,
    ) -> int:
        """
        Immediately clears stored encrypted portal passwords and marks `password_invalidated=1`
        when the student's PSG Tech portal password has changed (never retries old password,
        never logs the student out of CampusOS).
        """
        norm_roll = roll_number.strip().upper()
        cond = and_(
            sessions_table.c.roll_number == norm_roll,
            sessions_table.c.encrypted_password.is_not(None),
        )
        if token_hash:
            cond = or_(cond, sessions_table.c.token_hash == token_hash)
        with self.connect() as conn:
            res = conn.execute(
                update(sessions_table)
                .where(cond)
                .values(encrypted_password=None, password_invalidated=1)
            )
            return int(res.rowcount or 0)

    def update_session_stored_password(
        self,
        token_hash: str,
        encrypted_password: str | None,
    ) -> None:
        """Updates/clears stored encrypted password on a session and clears password_invalidated."""
        with self.connect() as conn:
            conn.execute(
                update(sessions_table)
                .where(sessions_table.c.token_hash == token_hash)
                .values(encrypted_password=encrypted_password, password_invalidated=0)
            )

    def clear_session_password_invalidated(self, token_hash: str) -> None:
        with self.connect() as conn:
            conn.execute(
                update(sessions_table)
                .where(sessions_table.c.token_hash == token_hash)
                .values(password_invalidated=0)
            )

    def delete_session(self, token_hash: str) -> None:
        with self.connect() as conn:
            conn.execute(
                delete(portal_sessions_table).where(
                    portal_sessions_table.c.token_hash == token_hash
                )
            )
            conn.execute(delete(sessions_table).where(sessions_table.c.token_hash == token_hash))

    def delete_all_sessions_for_student(self, roll_number: str) -> int:
        """Atomically deletes ALL sessions (including stored passwords) and portal cookie jars for a student."""
        norm_roll = roll_number.strip().upper()
        with self.connect() as conn:
            token_hashes = list(
                conn.execute(
                    select(sessions_table.c.token_hash).where(
                        sessions_table.c.roll_number == norm_roll
                    )
                ).scalars().all()
            )
            portal_cond = portal_sessions_table.c.roll_number == norm_roll
            if token_hashes:
                portal_cond = or_(
                    portal_cond,
                    portal_sessions_table.c.token_hash.in_(token_hashes),
                )
            conn.execute(delete(portal_sessions_table).where(portal_cond))
            res = conn.execute(
                delete(sessions_table).where(sessions_table.c.roll_number == norm_roll)
            )
            return int(res.rowcount or 0)

    def list_session_hashes_for_student(self, roll_number: str) -> list[str]:
        with self.connect() as conn:
            rows = conn.execute(
                select(sessions_table.c.token_hash).where(
                    sessions_table.c.roll_number == roll_number
                )
            ).mappings().all()
            return [r["token_hash"] for r in rows]

    # --- Dataset snapshots ---

    def save_dataset(
        self,
        roll_number: str,
        dataset_key: str,
        status: str,
        payload: Any,
        message: str | None = None,
    ) -> str:
        now = utc_now_iso()
        stmt = self._upsert(dataset_snapshots_table).values(
            roll_number=roll_number,
            dataset_key=dataset_key,
            status=status,
            payload_json=json.dumps(payload),
            message=message,
            fetched_at=now,
        )
        excluded = stmt.excluded
        stmt = stmt.on_conflict_do_update(
            index_elements=["roll_number", "dataset_key"],
            set_={
                "status": excluded.status,
                "payload_json": excluded.payload_json,
                "message": excluded.message,
                "fetched_at": excluded.fetched_at,
            },
        )
        with self.connect() as conn:
            conn.execute(stmt)
        return now

    def save_profile_dataset_atomic(
        self,
        roll_number: str,
        *,
        status: str,
        payload: dict[str, Any],
        message: str | None = None,
        dept_code: str | None = None,
        portal_programme: str | None = None,
        full_name: str | None = None,
        batch: str | None = None,
        joining_year: int | None = None,
        current_semester: int | None = None,
        year_of_study: int | None = None,
        photo: tuple[bytes, str] | None = None,
        clear_photo: bool = False,
    ) -> tuple[str, dict[str, Any]]:
        """
        Atomically saves department registration, student metadata, student photo,
        and the `profile` dataset snapshot inside ONE PostgreSQL transaction.
        """
        now = utc_now_iso()
        norm_roll = roll_number.strip().upper()
        norm_dept = dept_code.strip().upper() if dept_code else None
        out_payload = dict(payload)

        with self.connect() as conn:
            canonical_code = norm_dept
            canonical_name: str | None = None

            if norm_dept:
                # Follow merge chain inside the same transaction
                visited: set[str] = set()
                cur = norm_dept
                dept_row = None
                while cur and cur not in visited:
                    visited.add(cur)
                    dept_row = conn.execute(
                        select(departments_table).where(departments_table.c.code == cur)
                    ).mappings().first()
                    if not dept_row:
                        break
                    if dept_row["merged_into"]:
                        cur = dept_row["merged_into"]
                    else:
                        break

                if dept_row and not dept_row["merged_into"]:
                    canonical_code = dept_row["code"]
                    canonical_name = dept_row["name"]
                else:
                    cleaned_name = clean_portal_programme(portal_programme)
                    if cleaned_name:
                        conn.execute(
                            self._upsert(departments_table)
                            .values(
                                code=norm_dept,
                                name=cleaned_name,
                                is_seeded=0,
                                merged_into=None,
                                created_at=now,
                                updated_at=now,
                            )
                            .on_conflict_do_nothing(index_elements=["code"])
                        )
                        re_row = conn.execute(
                            select(departments_table).where(departments_table.c.code == norm_dept)
                        ).mappings().first()
                        if re_row and not re_row["merged_into"]:
                            canonical_code = re_row["code"]
                            canonical_name = re_row["name"]

            if not canonical_name:
                prog_val = out_payload.get("programme")
                if isinstance(prog_val, str) and prog_val.lower() != "not yet published":
                    canonical_name = prog_val

            out_payload["departmentCode"] = canonical_code
            out_payload["departmentName"] = canonical_name
            if canonical_name:
                out_payload["programme"] = canonical_name
            for grp in out_payload.get("groups") or []:
                if isinstance(grp, dict) and grp.get("id") == "academic":
                    for fld in grp.get("fields") or []:
                        if isinstance(fld, dict) and fld.get("label") == "Programme" and canonical_name:
                            fld["value"] = canonical_name

            # Preserve existing photo state if photo wasn't fetched AND we aren't clearing it
            if photo is None and not clear_photo:
                existing_photo_row = conn.execute(
                    select(students_table.c.photo_bytes.is_not(None).label("has_photo")).where(
                        students_table.c.roll_number == norm_roll
                    )
                ).mappings().first()
                if existing_photo_row and existing_photo_row["has_photo"]:
                    out_payload["hasPhoto"] = True
                    out_payload["photoUrl"] = "/api/student/photo"

            stu_stmt = self._upsert(students_table).values(
                roll_number=norm_roll,
                full_name=full_name,
                programme=canonical_name,
                batch=batch,
                department_code=canonical_code,
                joining_year=joining_year,
                current_semester=current_semester,
                year_of_study=year_of_study,
                created_at=now,
                updated_at=now,
            )
            stu_ex = stu_stmt.excluded
            stu_stmt = stu_stmt.on_conflict_do_update(
                index_elements=["roll_number"],
                set_={
                    "full_name": func.coalesce(stu_ex.full_name, students_table.c.full_name),
                    "programme": func.coalesce(stu_ex.programme, students_table.c.programme),
                    "batch": func.coalesce(stu_ex.batch, students_table.c.batch),
                    "department_code": func.coalesce(
                        stu_ex.department_code, students_table.c.department_code
                    ),
                    "joining_year": func.coalesce(
                        stu_ex.joining_year, students_table.c.joining_year
                    ),
                    "current_semester": func.coalesce(
                        stu_ex.current_semester, students_table.c.current_semester
                    ),
                    "year_of_study": func.coalesce(
                        stu_ex.year_of_study, students_table.c.year_of_study
                    ),
                    "updated_at": stu_ex.updated_at,
                },
            )
            conn.execute(stu_stmt)

            if photo is not None:
                conn.execute(
                    update(students_table)
                    .where(students_table.c.roll_number == norm_roll)
                    .values(
                        photo_bytes=photo[0],
                        photo_content_type=photo[1],
                        updated_at=now,
                    )
                )
            elif clear_photo:
                conn.execute(
                    update(students_table)
                    .where(students_table.c.roll_number == norm_roll)
                    .values(photo_bytes=None, photo_content_type=None, updated_at=now)
                )

            ds_stmt = self._upsert(dataset_snapshots_table).values(
                roll_number=norm_roll,
                dataset_key="profile",
                status=status,
                payload_json=json.dumps(out_payload),
                message=message,
                fetched_at=now,
            )
            ds_ex = ds_stmt.excluded
            ds_stmt = ds_stmt.on_conflict_do_update(
                index_elements=["roll_number", "dataset_key"],
                set_={
                    "status": ds_ex.status,
                    "payload_json": ds_ex.payload_json,
                    "message": ds_ex.message,
                    "fetched_at": ds_ex.fetched_at,
                },
            )
            conn.execute(ds_stmt)

        return now, out_payload

    def save_attendance_dataset_atomic(
        self,
        roll_number: str,
        *,
        status: str,
        payload: dict[str, Any],
        message: str | None = None,
        history_entry: dict[str, Any] | None = None,
        course_lock_dates: dict[str, str] | None = None,
        fallback_up_to: str | None = None,
        preserve_fetched_at: bool = False,
    ) -> tuple[str, int]:
        """
        Atomically saves the `attendance` dataset snapshot, deduplicated `attendance_history`,
        and simulation pruning inside ONE PostgreSQL transaction.
        """
        now = utc_now_iso()
        pruned = 0
        with self.connect() as conn:
            fetched_at_to_use = now
            if preserve_fetched_at:
                existing_row = conn.execute(
                    select(dataset_snapshots_table.c.fetched_at).where(
                        and_(
                            dataset_snapshots_table.c.roll_number == roll_number,
                            dataset_snapshots_table.c.dataset_key == "attendance",
                        )
                    )
                ).mappings().first()
                if existing_row and existing_row["fetched_at"]:
                    fetched_at_to_use = str(existing_row["fetched_at"])

            ds_stmt = self._upsert(dataset_snapshots_table).values(
                roll_number=roll_number,
                dataset_key="attendance",
                status=status,
                payload_json=json.dumps(payload),
                message=message,
                fetched_at=fetched_at_to_use,
            )
            ds_ex = ds_stmt.excluded
            ds_stmt = ds_stmt.on_conflict_do_update(
                index_elements=["roll_number", "dataset_key"],
                set_={
                    "status": ds_ex.status,
                    "payload_json": ds_ex.payload_json,
                    "message": ds_ex.message,
                    "fetched_at": ds_ex.fetched_at,
                },
            )
            conn.execute(ds_stmt)

            if history_entry is not None:
                last = conn.execute(
                    select(
                        attendance_history_table.c.updated_up_to,
                        attendance_history_table.c.total_hours,
                        attendance_history_table.c.present_hours,
                        attendance_history_table.c.exemption_hours,
                        attendance_history_table.c.absent_hours,
                    )
                    .where(attendance_history_table.c.roll_number == roll_number)
                    .order_by(desc(attendance_history_table.c.id))
                    .limit(1)
                ).mappings().first()
                if not (
                    last
                    and last["updated_up_to"] == history_entry["updated_up_to"]
                    and last["total_hours"] == history_entry["total_hours"]
                    and last["present_hours"] == history_entry["present_hours"]
                    and last["exemption_hours"] == history_entry["exemption_hours"]
                    and last["absent_hours"] == history_entry["absent_hours"]
                ):
                    conn.execute(
                        attendance_history_table.insert().values(
                            roll_number=roll_number,
                            recorded_at=now,
                            updated_up_to=history_entry["updated_up_to"],
                            overall_percentage=history_entry["overall_pct"],
                            overall_with_exemption_percentage=history_entry["overall_with_exemp_pct"],
                            total_hours=history_entry["total_hours"],
                            present_hours=history_entry["present_hours"],
                            exemption_hours=history_entry["exemption_hours"],
                            absent_hours=history_entry["absent_hours"],
                            courses_json=json.dumps(history_entry["courses_summary"]),
                        )
                    )

            if course_lock_dates or fallback_up_to:
                norm_map = {
                    str(code).strip().upper(): str(lock_date).strip()[:10]
                    for code, lock_date in (course_lock_dates or {}).items()
                    if str(code).strip() and str(lock_date or "").strip()
                }
                existing_sims = conn.execute(
                    select(
                        attendance_simulations_table.c.date_key,
                        attendance_simulations_table.c.period,
                        attendance_simulations_table.c.course_code,
                    ).where(attendance_simulations_table.c.roll_number == roll_number)
                ).mappings().all()
                for row in existing_sims:
                    code = str(row["course_code"] or "").strip().upper()
                    lock_until = norm_map.get(code) or (fallback_up_to or "")
                    if lock_until and str(row["date_key"]) <= lock_until:
                        res = conn.execute(
                            delete(attendance_simulations_table).where(
                                and_(
                                    attendance_simulations_table.c.roll_number == roll_number,
                                    attendance_simulations_table.c.date_key == row["date_key"],
                                    attendance_simulations_table.c.period == row["period"],
                                )
                            )
                        )
                        pruned += int(res.rowcount or 0)
                if pruned > 0:
                    conn.execute(
                        simulation_history_table.insert().values(
                            roll_number=roll_number,
                            action="sync_pruned",
                            detail_json=json.dumps(
                                {
                                    "prunedCount": pruned,
                                    "updatedUpTo": fallback_up_to,
                                    "perCourseLocks": len(norm_map),
                                }
                            ),
                            created_at=now,
                        )
                    )

        return fetched_at_to_use, pruned

    def save_internal_marks_dataset_atomic(
        self,
        roll_number: str,
        *,
        status: str,
        payload: Any,
        message: str | None = None,
        term_key: str | None = None,
        term_label: str | None = None,
        term_ca_pattern: str | None = None,
        term_has_t3: bool = False,
    ) -> str:
        """
        Atomically saves academic term CA-pattern auto-detection and `internal_marks`
        snapshot inside ONE PostgreSQL transaction.
        """
        now = utc_now_iso()
        with self.connect() as conn:
            if term_key and term_ca_pattern in ("2ca", "3ca"):
                existing_term = conn.execute(
                    select(academic_term_settings_table.c.ca_pattern).where(
                        academic_term_settings_table.c.term_key == term_key
                    )
                ).mappings().first()
                if existing_term is None or (
                    term_has_t3 and existing_term["ca_pattern"] != "3ca"
                ):
                    pattern_to_save = "3ca" if term_has_t3 else term_ca_pattern
                    t_stmt = self._upsert(academic_term_settings_table).values(
                        term_key=term_key,
                        label=term_label or term_key,
                        ca_pattern=pattern_to_save,
                        updated_by="portal_auto",
                        created_at=now,
                        updated_at=now,
                    )
                    t_ex = t_stmt.excluded
                    t_stmt = t_stmt.on_conflict_do_update(
                        index_elements=["term_key"],
                        set_={
                            "label": t_ex.label,
                            "ca_pattern": t_ex.ca_pattern,
                            "updated_by": t_ex.updated_by,
                            "updated_at": t_ex.updated_at,
                        },
                    )
                    conn.execute(t_stmt)

            ds_stmt = self._upsert(dataset_snapshots_table).values(
                roll_number=roll_number,
                dataset_key="internal_marks",
                status=status,
                payload_json=json.dumps(payload),
                message=message,
                fetched_at=now,
            )
            ds_ex = ds_stmt.excluded
            ds_stmt = ds_stmt.on_conflict_do_update(
                index_elements=["roll_number", "dataset_key"],
                set_={
                    "status": ds_ex.status,
                    "payload_json": ds_ex.payload_json,
                    "message": ds_ex.message,
                    "fetched_at": ds_ex.fetched_at,
                },
            )
            conn.execute(ds_stmt)
        return now

    def get_dataset(self, roll_number: str, dataset_key: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                select(
                    dataset_snapshots_table.c.status,
                    dataset_snapshots_table.c.payload_json,
                    dataset_snapshots_table.c.message,
                    dataset_snapshots_table.c.fetched_at,
                ).where(
                    and_(
                        dataset_snapshots_table.c.roll_number == roll_number,
                        dataset_snapshots_table.c.dataset_key == dataset_key,
                    )
                )
            ).mappings().first()
            if not row:
                return None
            return {
                "status": row["status"],
                "data": json.loads(row["payload_json"]),
                "message": row["message"],
                "updatedAt": row["fetched_at"],
            }

    def get_all_datasets(self, roll_number: str) -> dict[str, dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                select(
                    dataset_snapshots_table.c.dataset_key,
                    dataset_snapshots_table.c.status,
                    dataset_snapshots_table.c.payload_json,
                    dataset_snapshots_table.c.message,
                    dataset_snapshots_table.c.fetched_at,
                ).where(dataset_snapshots_table.c.roll_number == roll_number)
            ).mappings().all()
            return {
                r["dataset_key"]: {
                    "status": r["status"],
                    "data": json.loads(r["payload_json"]),
                    "message": r["message"],
                    "updatedAt": r["fetched_at"],
                }
                for r in rows
            }

    # --- Attendance history ---

    def record_attendance_history(
        self,
        roll_number: str,
        updated_up_to: str | None,
        overall_pct: float,
        overall_with_exemp_pct: float,
        total_hours: int,
        present_hours: int,
        exemption_hours: int,
        absent_hours: int,
        courses_summary: list[dict[str, Any]],
    ) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            last = conn.execute(
                select(
                    attendance_history_table.c.updated_up_to,
                    attendance_history_table.c.total_hours,
                    attendance_history_table.c.present_hours,
                    attendance_history_table.c.exemption_hours,
                    attendance_history_table.c.absent_hours,
                )
                .where(attendance_history_table.c.roll_number == roll_number)
                .order_by(desc(attendance_history_table.c.id))
                .limit(1)
            ).mappings().first()
            if (
                last
                and last["updated_up_to"] == updated_up_to
                and last["total_hours"] == total_hours
                and last["present_hours"] == present_hours
                and last["exemption_hours"] == exemption_hours
                and last["absent_hours"] == absent_hours
            ):
                return

            conn.execute(
                attendance_history_table.insert().values(
                    roll_number=roll_number,
                    recorded_at=now,
                    updated_up_to=updated_up_to,
                    overall_percentage=overall_pct,
                    overall_with_exemption_percentage=overall_with_exemp_pct,
                    total_hours=total_hours,
                    present_hours=present_hours,
                    exemption_hours=exemption_hours,
                    absent_hours=absent_hours,
                    courses_json=json.dumps(courses_summary),
                )
            )

    def get_attendance_history(self, roll_number: str, limit: int = 60) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                select(attendance_history_table)
                .where(attendance_history_table.c.roll_number == roll_number)
                .order_by(attendance_history_table.c.id.asc())
                .limit(limit)
            ).mappings().all()
            return [
                {
                    "recordedAt": r["recorded_at"],
                    "updatedUpTo": r["updated_up_to"],
                    "overallPercentage": r["overall_percentage"],
                    "overallWithExemptionPercentage": r["overall_with_exemption_percentage"],
                    "totalHours": r["total_hours"],
                    "presentHours": r["present_hours"],
                    "exemptionHours": r["exemption_hours"],
                    "absentHours": r["absent_hours"],
                    "courses": json.loads(r["courses_json"]),
                }
                for r in rows
            ]

    # --- Attendance simulations & history ---

    def get_simulations(self, roll_number: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                select(attendance_simulations_table)
                .where(attendance_simulations_table.c.roll_number == roll_number)
                .order_by(
                    attendance_simulations_table.c.date_key.asc(),
                    attendance_simulations_table.c.period.asc(),
                )
            ).mappings().all()
            return [
                {
                    "date": r["date_key"],
                    "period": r["period"],
                    "courseCode": r["course_code"],
                    "status": r["status"],
                    "updatedAt": r["updated_at"],
                }
                for r in rows
            ]

    def replace_simulations(
        self,
        roll_number: str,
        marks: list[dict[str, Any]],
        action: str = "update",
        detail: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                delete(attendance_simulations_table).where(
                    attendance_simulations_table.c.roll_number == roll_number
                )
            )
            for m in marks:
                conn.execute(
                    attendance_simulations_table.insert().values(
                        roll_number=roll_number,
                        date_key=m["date"],
                        period=int(m["period"]),
                        course_code=m["courseCode"],
                        status=m["status"],
                        updated_at=m.get("updatedAt") or now,
                    )
                )
            conn.execute(
                simulation_history_table.insert().values(
                    roll_number=roll_number,
                    action=action,
                    detail_json=json.dumps(detail or {"count": len(marks)}),
                    created_at=now,
                )
            )
        return self.get_simulations(roll_number)

    def prune_simulations_through(self, roll_number: str, updated_up_to: str) -> int:
        if not updated_up_to:
            return 0
        now = utc_now_iso()
        with self.connect() as conn:
            res = conn.execute(
                delete(attendance_simulations_table).where(
                    and_(
                        attendance_simulations_table.c.roll_number == roll_number,
                        attendance_simulations_table.c.date_key <= updated_up_to,
                    )
                )
            )
            removed = int(res.rowcount or 0)
            if removed > 0:
                conn.execute(
                    simulation_history_table.insert().values(
                        roll_number=roll_number,
                        action="sync_pruned",
                        detail_json=json.dumps({"prunedCount": removed, "updatedUpTo": updated_up_to}),
                        created_at=now,
                    )
                )
            return removed

    def prune_simulations_by_course(
        self,
        roll_number: str,
        course_lock_dates: dict[str, str],
        *,
        fallback_up_to: str | None = None,
    ) -> int:
        """
        Prunes simulated marks per subject through each subject's own `attendanceTo` date
        (covering `from` through `to` and anything earlier).
        Marks for courses not in `course_lock_dates` fall back to `fallback_up_to` if provided.
        """
        if not course_lock_dates and not fallback_up_to:
            return 0
        now = utc_now_iso()
        removed = 0
        norm_map = {
            str(code).strip().upper(): str(lock_date).strip()[:10]
            for code, lock_date in course_lock_dates.items()
            if str(code).strip() and str(lock_date or "").strip()
        }
        with self.connect() as conn:
            existing_rows = conn.execute(
                select(
                    attendance_simulations_table.c.date_key,
                    attendance_simulations_table.c.period,
                    attendance_simulations_table.c.course_code,
                ).where(attendance_simulations_table.c.roll_number == roll_number)
            ).mappings().all()

            for row in existing_rows:
                code = str(row["course_code"] or "").strip().upper()
                lock_until = norm_map.get(code) or (fallback_up_to or "")
                if lock_until and str(row["date_key"]) <= lock_until:
                    res = conn.execute(
                        delete(attendance_simulations_table).where(
                            and_(
                                attendance_simulations_table.c.roll_number == roll_number,
                                attendance_simulations_table.c.date_key == row["date_key"],
                                attendance_simulations_table.c.period == row["period"],
                            )
                        )
                    )
                    removed += int(res.rowcount or 0)

            if removed > 0:
                conn.execute(
                    simulation_history_table.insert().values(
                        roll_number=roll_number,
                        action="sync_pruned",
                        detail_json=json.dumps(
                            {
                                "prunedCount": removed,
                                "courseLockDates": norm_map,
                                "updatedUpTo": fallback_up_to,
                            }
                        ),
                        created_at=now,
                    )
                )
            return removed

    def get_simulation_history(self, roll_number: str, limit: int = 30) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                select(simulation_history_table)
                .where(simulation_history_table.c.roll_number == roll_number)
                .order_by(desc(simulation_history_table.c.id))
                .limit(limit)
            ).mappings().all()
            return [
                {
                    "id": r["id"],
                    "action": r["action"],
                    "detail": json.loads(r["detail_json"]),
                    "createdAt": r["created_at"],
                }
                for r in rows
            ]

    # --- Academic term settings (2-CA vs 3-CA pattern) ---

    def list_academic_terms(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(select(academic_term_settings_table)).mappings().all()
            items = [
                {
                    "termKey": r["term_key"],
                    "label": r["label"],
                    "caPattern": r["ca_pattern"],
                    "updatedBy": r["updated_by"],
                    "createdAt": r["created_at"],
                    "updatedAt": r["updated_at"],
                }
                for r in rows
            ]
            items.sort(key=lambda x: _term_sort_tuple(x["termKey"]))
            return items

    def get_academic_term(self, term_key: str) -> dict[str, Any] | None:
        norm = term_key.strip().lower()
        with self.connect() as conn:
            row = conn.execute(
                select(academic_term_settings_table).where(
                    academic_term_settings_table.c.term_key == norm
                )
            ).mappings().first()
            if not row:
                return None
            return {
                "termKey": row["term_key"],
                "label": row["label"],
                "caPattern": row["ca_pattern"],
                "updatedBy": row["updated_by"],
                "createdAt": row["created_at"],
                "updatedAt": row["updated_at"],
            }

    def upsert_academic_term(
        self,
        term_key: str,
        label: str,
        ca_pattern: str,
        updated_by: str | None = None,
    ) -> dict[str, Any]:
        norm = term_key.strip().lower()
        if ca_pattern not in ("2ca", "3ca"):
            raise ValueError("ca_pattern must be '2ca' or '3ca'")
        now = utc_now_iso()
        stmt = self._upsert(academic_term_settings_table).values(
            term_key=norm,
            label=label.strip() or norm,
            ca_pattern=ca_pattern,
            updated_by=updated_by,
            created_at=now,
            updated_at=now,
        )
        excluded = stmt.excluded
        stmt = stmt.on_conflict_do_update(
            index_elements=["term_key"],
            set_={
                "label": excluded.label,
                "ca_pattern": excluded.ca_pattern,
                "updated_by": excluded.updated_by,
                "updated_at": excluded.updated_at,
            },
        )
        with self.connect() as conn:
            conn.execute(stmt)
        return self.get_academic_term(norm) or {
            "termKey": norm,
            "label": label,
            "caPattern": ca_pattern,
            "updatedBy": updated_by,
        }

    def resolve_ca_pattern_for_term(self, term_key: str) -> str:
        existing = self.get_academic_term(term_key)
        if existing:
            return existing["caPattern"]
        return "3ca" if _term_sort_tuple(term_key) >= (2026, 1) else "2ca"

    # --- Admin Users & Sessions ---

    def has_super_admin(self) -> bool:
        with self.connect() as conn:
            row = conn.execute(
                select(admin_users_table.c.id)
                .where(admin_users_table.c.role == "super_admin")
                .limit(1)
            ).first()
            return row is not None

    def _serialize_admin(self, row: Any) -> dict[str, Any]:
        return {
            "id": row["id"],
            "username": row["username"],
            "displayName": row["display_name"],
            "role": row["role"],
            "isActive": bool(row["is_active"]),
            "createdBy": row["created_by"],
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
            "lastLoginAt": row["last_login_at"],
        }

    def create_admin_user(
        self,
        username: str,
        display_name: str,
        role: str,
        password_hash: str,
        created_by: int | None = None,
    ) -> dict[str, Any]:
        if role not in ("admin", "super_admin"):
            raise ValueError("Invalid admin role.")
        now = utc_now_iso()
        with self.connect() as conn:
            res = conn.execute(
                admin_users_table.insert()
                .values(
                    username=username,
                    display_name=display_name,
                    role=role,
                    password_hash=password_hash,
                    is_active=1,
                    created_by=created_by,
                    created_at=now,
                    updated_at=now,
                )
                .returning(admin_users_table)
            )
            row = res.mappings().first()
            return self._serialize_admin(row)

    def get_admin_auth_record(self, username: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                select(admin_users_table).where(
                    admin_users_table.c.username == username.strip().lower()
                )
            ).mappings().first()
            return dict(row) if row else None

    def get_admin_by_id(self, admin_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                select(admin_users_table).where(admin_users_table.c.id == admin_id)
            ).mappings().first()
            return self._serialize_admin(row) if row else None

    def list_admin_users(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                select(admin_users_table).order_by(
                    desc(admin_users_table.c.role), admin_users_table.c.username.asc()
                )
            ).mappings().all()
            return [self._serialize_admin(r) for r in rows]

    def set_admin_active(self, admin_id: int, is_active: bool) -> dict[str, Any] | None:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                update(admin_users_table)
                .where(admin_users_table.c.id == admin_id)
                .values(is_active=1 if is_active else 0, updated_at=now)
            )
            if not is_active:
                conn.execute(
                    delete(admin_sessions_table).where(admin_sessions_table.c.admin_id == admin_id)
                )
            row = conn.execute(
                select(admin_users_table).where(admin_users_table.c.id == admin_id)
            ).mappings().first()
            return self._serialize_admin(row) if row else None

    def set_admin_password(
        self,
        admin_id: int,
        password_hash: str,
        *,
        revoke_sessions: bool = True,
        keep_token_hash: str | None = None,
    ) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                update(admin_users_table)
                .where(admin_users_table.c.id == admin_id)
                .values(password_hash=password_hash, updated_at=now)
            )
            if revoke_sessions:
                if keep_token_hash:
                    conn.execute(
                        delete(admin_sessions_table).where(
                            and_(
                                admin_sessions_table.c.admin_id == admin_id,
                                admin_sessions_table.c.token_hash != keep_token_hash,
                            )
                        )
                    )
                else:
                    conn.execute(
                        delete(admin_sessions_table).where(
                            admin_sessions_table.c.admin_id == admin_id
                        )
                    )

    def touch_admin_last_login(self, admin_id: int) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                update(admin_users_table)
                .where(admin_users_table.c.id == admin_id)
                .values(last_login_at=now, updated_at=now)
            )

    def create_admin_session(self, token_hash: str, admin_id: int, ttl_seconds: int) -> str:
        now_dt = datetime.now(timezone.utc)
        expires_at = (now_dt + timedelta(seconds=ttl_seconds)).isoformat()
        with self.connect() as conn:
            conn.execute(
                admin_sessions_table.insert().values(
                    token_hash=token_hash,
                    admin_id=admin_id,
                    created_at=now_dt.isoformat(),
                    expires_at=expires_at,
                )
            )
        return expires_at

    def get_admin_session(self, token_hash: str) -> dict[str, Any] | None:
        now = utc_now_iso()
        with self.connect() as conn:
            j = admin_sessions_table.join(
                admin_users_table, admin_sessions_table.c.admin_id == admin_users_table.c.id
            )
            row = conn.execute(
                select(
                    admin_sessions_table.c.token_hash,
                    admin_sessions_table.c.admin_id,
                    admin_sessions_table.c.expires_at,
                    admin_users_table.c.username,
                    admin_users_table.c.display_name,
                    admin_users_table.c.role,
                    admin_users_table.c.is_active,
                )
                .select_from(j)
                .where(admin_sessions_table.c.token_hash == token_hash)
            ).mappings().first()
            if not row:
                return None
            if row["expires_at"] <= now or not row["is_active"]:
                conn.execute(
                    delete(admin_sessions_table).where(
                        admin_sessions_table.c.token_hash == token_hash
                    )
                )
                return None
            return {
                "tokenHash": row["token_hash"],
                "id": row["admin_id"],
                "username": row["username"],
                "displayName": row["display_name"],
                "role": row["role"],
                "isActive": bool(row["is_active"]),
                "expiresAt": row["expires_at"],
            }

    def delete_admin_session(self, token_hash: str) -> None:
        with self.connect() as conn:
            conn.execute(
                delete(admin_sessions_table).where(admin_sessions_table.c.token_hash == token_hash)
            )

    # --- Audit Logs ---

    def add_audit_log(
        self,
        *,
        actor_id: int | None,
        actor_username: str,
        actor_role: str,
        action: str,
        entity_type: str,
        entity_id: str | None = None,
        details: dict[str, Any] | None = None,
        ip_address: str | None = None,
    ) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                audit_logs_table.insert().values(
                    actor_id=actor_id,
                    actor_username=actor_username,
                    actor_role=actor_role,
                    action=action,
                    entity_type=entity_type,
                    entity_id=entity_id,
                    details_json=json.dumps(details or {}),
                    ip_address=ip_address,
                    created_at=now,
                )
            )

    def list_audit_logs(
        self, limit: int = 100, action_prefix: str | None = None
    ) -> list[dict[str, Any]]:
        safe_limit = max(1, min(500, limit))
        with self.connect() as conn:
            stmt = select(audit_logs_table).order_by(desc(audit_logs_table.c.id)).limit(safe_limit)
            if action_prefix:
                stmt = stmt.where(audit_logs_table.c.action.like(f"{action_prefix}%"))
            rows = conn.execute(stmt).mappings().all()
            return [
                {
                    "id": r["id"],
                    "actorId": r["actor_id"],
                    "actorUsername": r["actor_username"],
                    "actorRole": r["actor_role"],
                    "action": r["action"],
                    "entityType": r["entity_type"],
                    "entityId": r["entity_id"],
                    "details": json.loads(r["details_json"] or "{}"),
                    "ipAddress": r["ip_address"],
                    "createdAt": r["created_at"],
                }
                for r in rows
            ]

    # --- Events ---

    @staticmethod
    def _event_meta_columns():
        return (
            events_table.c.id,
            events_table.c.title,
            events_table.c.description,
            events_table.c.event_date,
            events_table.c.event_time,
            events_table.c.venue,
            events_table.c.registration_url,
            events_table.c.poster_filename,
            events_table.c.poster_content_type,
            events_table.c.poster_bytes.is_not(None).label("has_poster_bytes"),
            events_table.c.audience_open_to_all,
            events_table.c.audience_departments_json,
            events_table.c.audience_years_json,
            events_table.c.created_by,
            events_table.c.updated_by,
            events_table.c.created_at,
            events_table.c.updated_at,
        )

    def _serialize_event(self, row: Any, *, for_admin: bool = False) -> dict[str, Any]:
        ev_id = row["id"]
        has_poster = bool(row["has_poster_bytes"]) if "has_poster_bytes" in row else bool(row.get("poster_bytes"))
        poster_url = (
            f"/api/admin/events/{ev_id}/poster"
            if (has_poster and for_admin)
            else (f"/api/student/events/{ev_id}/poster" if has_poster else None)
        )
        out: dict[str, Any] = {
            "id": ev_id,
            "title": row["title"],
            "description": row["description"],
            "eventDate": row["event_date"],
            "eventTime": row["event_time"],
            "venue": row["venue"],
            "registrationUrl": row["registration_url"],
            "hasPoster": has_poster,
            "posterUrl": poster_url,
            "openToAll": bool(row["audience_open_to_all"]),
            "departments": json.loads(row["audience_departments_json"] or "[]"),
            "years": json.loads(row["audience_years_json"] or "[]"),
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }
        if for_admin:
            out["posterFilename"] = row["poster_filename"]
            out["posterContentType"] = row["poster_content_type"]
            out["createdBy"] = row["created_by"]
            out["updatedBy"] = row["updated_by"]
        return out

    @staticmethod
    def event_matches_student(
        event: dict[str, Any],
        student_dept_code: str | None,
        student_year_of_study: int | None,
    ) -> bool:
        if event.get("openToAll"):
            return True
        depts = [str(d).strip().upper() for d in (event.get("departments") or []) if str(d).strip()]
        years = [int(y) for y in (event.get("years") or [])]
        if not depts and not years:
            return False
        if depts:
            if not student_dept_code or student_dept_code.strip().upper() not in depts:
                return False
        if years:
            if student_year_of_study is None or int(student_year_of_study) not in years:
                return False
        return True

    def create_event(
        self,
        *,
        title: str,
        description: str,
        event_date: str,
        event_time: str,
        venue: str | None,
        registration_url: str | None,
        poster_filename: str | None = None,
        poster_content_type: str | None = None,
        poster_bytes: bytes | None = None,
        open_to_all: bool,
        departments: list[str],
        years: list[int],
        actor_id: int | None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self.connect() as conn:
            res = conn.execute(
                events_table.insert()
                .values(
                    title=title,
                    description=description,
                    event_date=event_date,
                    event_time=event_time,
                    venue=venue,
                    registration_url=registration_url,
                    poster_filename=poster_filename,
                    poster_bytes=poster_bytes,
                    poster_content_type=poster_content_type if poster_bytes else None,
                    audience_open_to_all=1 if open_to_all else 0,
                    audience_departments_json=json.dumps([] if open_to_all else departments),
                    audience_years_json=json.dumps([] if open_to_all else years),
                    created_by=actor_id,
                    updated_by=actor_id,
                    created_at=now,
                    updated_at=now,
                )
                .returning(*self._event_meta_columns())
            )
            row = res.mappings().first()
            return self._serialize_event(row, for_admin=True)

    def update_event(
        self,
        event_id: int,
        *,
        title: str,
        description: str,
        event_date: str,
        event_time: str,
        venue: str | None,
        registration_url: str | None,
        poster_filename: str | None = None,
        poster_content_type: str | None = None,
        poster_bytes: bytes | None = None,
        replace_poster: bool = False,
        remove_poster: bool = False,
        open_to_all: bool,
        departments: list[str],
        years: list[int],
        actor_id: int | None,
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        values: dict[str, Any] = {
            "title": title,
            "description": description,
            "event_date": event_date,
            "event_time": event_time,
            "venue": venue,
            "registration_url": registration_url,
            "audience_open_to_all": 1 if open_to_all else 0,
            "audience_departments_json": json.dumps([] if open_to_all else departments),
            "audience_years_json": json.dumps([] if open_to_all else years),
            "updated_by": actor_id,
            "updated_at": now,
        }
        if replace_poster:
            values["poster_filename"] = poster_filename
            values["poster_bytes"] = poster_bytes
            values["poster_content_type"] = poster_content_type
        elif remove_poster:
            values["poster_filename"] = None
            values["poster_bytes"] = None
            values["poster_content_type"] = None
        with self.connect() as conn:
            res = conn.execute(
                update(events_table)
                .where(events_table.c.id == event_id)
                .values(**values)
            )
            if (res.rowcount or 0) == 0:
                return None
            row = conn.execute(
                select(*self._event_meta_columns()).where(events_table.c.id == event_id)
            ).mappings().first()
            return self._serialize_event(row, for_admin=True) if row else None

    def get_event(self, event_id: int, *, for_admin: bool = False) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                select(*self._event_meta_columns()).where(events_table.c.id == event_id)
            ).mappings().first()
            return self._serialize_event(row, for_admin=for_admin) if row else None

    def get_event_poster_bytes(self, event_id: int) -> tuple[bytes, str] | None:
        """Returns sanitized `(poster_bytes, content_type)` directly from PostgreSQL."""
        with self.connect() as conn:
            row = conn.execute(
                select(events_table.c.poster_bytes, events_table.c.poster_content_type).where(
                    events_table.c.id == event_id
                )
            ).mappings().first()
            if not row or not row["poster_bytes"]:
                return None
            return bytes(row["poster_bytes"]), row["poster_content_type"] or "image/jpeg"

    def list_all_events(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                select(*self._event_meta_columns()).order_by(
                    events_table.c.event_date.asc(),
                    events_table.c.event_time.asc(),
                    desc(events_table.c.id),
                )
            ).mappings().all()
            return [self._serialize_event(r, for_admin=True) for r in rows]

    def delete_event(self, event_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                select(*self._event_meta_columns()).where(events_table.c.id == event_id)
            ).mappings().first()
            if not row:
                return None
            serialized = self._serialize_event(row, for_admin=True)
            conn.execute(delete(events_table).where(events_table.c.id == event_id))
            return serialized

    def _student_audience_context(self, roll_number: str) -> tuple[str | None, int | None]:
        student = self.get_student(roll_number) or {}
        raw_code = student.get("department_code") or decode_roll_number(roll_number).dept_code
        resolved = self.resolve_department(raw_code)
        canonical_code = resolved["code"] if resolved else (raw_code.upper() if raw_code else None)
        year_of_study = student.get("year_of_study")
        return canonical_code, (int(year_of_study) if year_of_study is not None else None)

    def list_events_for_student(self, roll_number: str) -> list[dict[str, Any]]:
        dept_code, year_of_study = self._student_audience_context(roll_number)
        with self.connect() as conn:
            rows = conn.execute(
                select(*self._event_meta_columns()).order_by(
                    events_table.c.event_date.asc(),
                    events_table.c.event_time.asc(),
                    desc(events_table.c.id),
                )
            ).mappings().all()
            matched: list[dict[str, Any]] = []
            for r in rows:
                ev = self._serialize_event(r, for_admin=False)
                if self.event_matches_student(ev, dept_code, year_of_study):
                    matched.append(ev)
            return matched

    def get_event_for_student(self, roll_number: str, event_id: int) -> dict[str, Any] | None:
        dept_code, year_of_study = self._student_audience_context(roll_number)
        ev = self.get_event(event_id, for_admin=False)
        if not ev:
            return None
        if not self.event_matches_student(ev, dept_code, year_of_study):
            return None
        return ev

    # --- Holiday Overrides (Admin & Super Admin) ---

    def _serialize_holiday_override(self, row: Any) -> dict[str, Any]:
        return {
            "date": row["date"],
            "name": row["name"],
            "effectType": row["effect_type"],
            "isHidden": bool(row["is_hidden"]),
            "createdBy": row["created_by"],
            "updatedBy": row["updated_by"],
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }

    def list_holiday_overrides(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                select(holiday_overrides_table).order_by(holiday_overrides_table.c.date.asc())
            ).mappings().all()
            return [self._serialize_holiday_override(r) for r in rows]

    def get_holiday_override(self, date_iso: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                select(holiday_overrides_table).where(holiday_overrides_table.c.date == date_iso)
            ).mappings().first()
            return self._serialize_holiday_override(row) if row else None

    def upsert_holiday_override(
        self,
        *,
        date_iso: str,
        name: str | None,
        effect_type: str | None,
        is_hidden: bool,
        actor_id: int | None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        stmt = self._upsert(holiday_overrides_table).values(
            date=date_iso,
            name=name,
            effect_type=effect_type,
            is_hidden=1 if is_hidden else 0,
            created_by=actor_id,
            updated_by=actor_id,
            created_at=now,
            updated_at=now,
        )
        excluded = stmt.excluded
        stmt = stmt.on_conflict_do_update(
            index_elements=["date"],
            set_={
                "name": excluded.name,
                "effect_type": excluded.effect_type,
                "is_hidden": excluded.is_hidden,
                "updated_by": excluded.updated_by,
                "updated_at": excluded.updated_at,
            },
        )
        with self.connect() as conn:
            conn.execute(stmt)
            row = conn.execute(
                select(holiday_overrides_table).where(holiday_overrides_table.c.date == date_iso)
            ).mappings().first()
            return self._serialize_holiday_override(row)

    def delete_holiday_override(self, date_iso: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                select(holiday_overrides_table).where(holiday_overrides_table.c.date == date_iso)
            ).mappings().first()
            if not row:
                return None
            out = self._serialize_holiday_override(row)
            conn.execute(
                delete(holiday_overrides_table).where(holiday_overrides_table.c.date == date_iso)
            )
            return out

    def get_latest_portal_holidays(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute(
                select(dataset_snapshots_table.c.payload_json)
                .where(
                    and_(
                        dataset_snapshots_table.c.dataset_key == "holidays",
                        dataset_snapshots_table.c.status == "ready",
                    )
                )
                .order_by(desc(dataset_snapshots_table.c.fetched_at))
                .limit(1)
            ).mappings().first()
            if not row:
                return []
            try:
                payload = json.loads(row["payload_json"])
                return list(payload.get("holidays") or [])
            except Exception:
                return []

    # --- Department Sync Content Cache ---

    def get_department_sync_content(self, department_key: str) -> dict[str, Any] | None:
        key = (department_key or "").strip().lower()
        if not key:
            return None
        with self.connect() as conn:
            row = conn.execute(
                select(department_sync_content_table).where(
                    department_sync_content_table.c.department_key == key
                )
            ).mappings().first()
            if not row:
                return None
            try:
                payload = json.loads(row["payload_json"])
            except Exception:
                return None
            return {
                "departmentKey": row["department_key"],
                "departmentName": row["department_name"],
                "content": payload,
                "source": row["source"],
                "model": row["model"],
                "generatedAt": row["generated_at"],
            }

    def save_department_sync_content(
        self,
        *,
        department_key: str,
        department_name: str,
        payload: dict[str, Any],
        source: str,
        model: str | None = None,
    ) -> dict[str, Any]:
        key = (department_key or "").strip().lower()
        now = utc_now_iso()
        stmt = self._upsert(department_sync_content_table).values(
            department_key=key,
            department_name=department_name.strip(),
            payload_json=json.dumps(payload),
            source=source,
            model=model,
            generated_at=now,
        )
        excluded = stmt.excluded
        stmt = stmt.on_conflict_do_update(
            index_elements=["department_key"],
            set_={
                "department_name": excluded.department_name,
                "payload_json": excluded.payload_json,
                "source": excluded.source,
                "model": excluded.model,
                "generated_at": excluded.generated_at,
            },
        )
        with self.connect() as conn:
            conn.execute(stmt)
        return {
            "departmentKey": key,
            "departmentName": department_name.strip(),
            "content": payload,
            "source": source,
            "model": model,
            "generatedAt": now,
        }

    # --- Settings ---

    def get_user_settings(self, roll_number: str) -> dict[str, Any]:
        with self.connect() as conn:
            row = conn.execute(
                select(user_settings_table.c.settings_json).where(
                    user_settings_table.c.roll_number == roll_number
                )
            ).mappings().first()
            return json.loads(row["settings_json"]) if row else {}

    def save_user_settings(self, roll_number: str, settings: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        stmt = self._upsert(user_settings_table).values(
            roll_number=roll_number,
            settings_json=json.dumps(settings),
            updated_at=now,
        )
        excluded = stmt.excluded
        stmt = stmt.on_conflict_do_update(
            index_elements=["roll_number"],
            set_={"settings_json": excluded.settings_json, "updated_at": excluded.updated_at},
        )
        with self.connect() as conn:
            conn.execute(stmt)
        return settings

    # --- Full Export & Full Delete ---

    def export_student_data(self, roll_number: str) -> dict[str, Any]:
        return {
            "exportedAt": utc_now_iso(),
            "student": self.get_student(roll_number),
            "datasets": self.get_all_datasets(roll_number),
            "attendanceHistory": self.get_attendance_history(roll_number, limit=500),
            "attendanceSimulations": self.get_simulations(roll_number),
            "simulationHistory": self.get_simulation_history(roll_number, limit=100),
            "settings": self.get_user_settings(roll_number),
        }

    def delete_student_data(self, roll_number: str) -> dict[str, int]:
        """
        Atomically deletes every database record owned by `roll_number` inside ONE
        transaction: profile + photo, cached datasets (attendance/marks/etc.),
        attendance history, simulations + simulation history, settings, sessions +
        stored encrypted portal password, encrypted portal cookies, sync locks,
        and per-roll failed-login rate-limit hashes.

        Never touches shared tables (departments, events, holidays, admin users,
        academic terms, runtime throttle state) or any other student's data.
        """
        norm_roll = roll_number.strip().upper()
        roll_rl_hash = hashlib.sha256(norm_roll.encode("utf-8")).hexdigest()[:32]
        deleted_counts: dict[str, int] = {}

        with self.connect() as conn:
            token_hashes = list(
                conn.execute(
                    select(sessions_table.c.token_hash).where(
                        sessions_table.c.roll_number == norm_roll
                    )
                ).scalars().all()
            )
            portal_cond = portal_sessions_table.c.roll_number == norm_roll
            if token_hashes:
                portal_cond = or_(
                    portal_cond,
                    portal_sessions_table.c.token_hash.in_(token_hashes),
                )

            deleted_counts["portal_sessions"] = int(
                conn.execute(delete(portal_sessions_table).where(portal_cond)).rowcount or 0
            )
            deleted_counts["sessions"] = int(
                conn.execute(
                    delete(sessions_table).where(sessions_table.c.roll_number == norm_roll)
                ).rowcount
                or 0
            )
            deleted_counts["attendance_simulations"] = int(
                conn.execute(
                    delete(attendance_simulations_table).where(
                        attendance_simulations_table.c.roll_number == norm_roll
                    )
                ).rowcount
                or 0
            )
            deleted_counts["simulation_history"] = int(
                conn.execute(
                    delete(simulation_history_table).where(
                        simulation_history_table.c.roll_number == norm_roll
                    )
                ).rowcount
                or 0
            )
            deleted_counts["attendance_history"] = int(
                conn.execute(
                    delete(attendance_history_table).where(
                        attendance_history_table.c.roll_number == norm_roll
                    )
                ).rowcount
                or 0
            )
            deleted_counts["dataset_snapshots"] = int(
                conn.execute(
                    delete(dataset_snapshots_table).where(
                        dataset_snapshots_table.c.roll_number == norm_roll
                    )
                ).rowcount
                or 0
            )
            deleted_counts["user_settings"] = int(
                conn.execute(
                    delete(user_settings_table).where(
                        user_settings_table.c.roll_number == norm_roll
                    )
                ).rowcount
                or 0
            )
            deleted_counts["sync_runs"] = int(
                conn.execute(
                    delete(sync_runs_table).where(
                        sync_runs_table.c.roll_number == norm_roll
                    )
                ).rowcount
                or 0
            )
            deleted_counts["student_sync_locks"] = int(
                conn.execute(
                    delete(student_sync_locks_table).where(
                        student_sync_locks_table.c.roll_number == norm_roll
                    )
                ).rowcount
                or 0
            )
            deleted_counts["auth_rate_limit_failures"] = int(
                conn.execute(
                    delete(auth_rate_limit_failures_table).where(
                        and_(
                            auth_rate_limit_failures_table.c.scope == "student_roll",
                            auth_rate_limit_failures_table.c.key_hash == roll_rl_hash,
                        )
                    )
                ).rowcount
                or 0
            )
            deleted_counts["students"] = int(
                conn.execute(
                    delete(students_table).where(students_table.c.roll_number == norm_roll)
                ).rowcount
                or 0
            )

        return deleted_counts

    # --- Encrypted Per-Student Portal Sessions (PostgreSQL) ---

    def save_portal_session(
        self,
        *,
        token_hash: str,
        roll_number: str,
        encrypted_cookies: str,
        ttl_seconds: int,
    ) -> str:
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()
        expires_at = (now_dt + timedelta(seconds=max(60, ttl_seconds))).isoformat()
        stmt = self._upsert(portal_sessions_table).values(
            token_hash=token_hash,
            roll_number=roll_number.strip().upper(),
            encrypted_cookies=encrypted_cookies,
            expires_at=expires_at,
            updated_at=now_iso,
        )
        excluded = stmt.excluded
        stmt = stmt.on_conflict_do_update(
            index_elements=["token_hash"],
            set_={
                "roll_number": excluded.roll_number,
                "encrypted_cookies": excluded.encrypted_cookies,
                "expires_at": excluded.expires_at,
                "updated_at": excluded.updated_at,
            },
        )
        with self.connect() as conn:
            conn.execute(stmt)
        return expires_at

    def get_portal_session(
        self,
        token_hash: str,
        *,
        roll_number: str | None = None,
        sliding_ttl_seconds: int | None = None,
    ) -> dict[str, Any] | None:
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()
        with self.connect() as conn:
            stmt = select(portal_sessions_table).where(
                portal_sessions_table.c.token_hash == token_hash
            )
            if roll_number:
                stmt = stmt.where(
                    portal_sessions_table.c.roll_number == roll_number.strip().upper()
                )
            row = conn.execute(stmt).mappings().first()
            if not row:
                return None
            if row["expires_at"] <= now_iso:
                conn.execute(
                    delete(portal_sessions_table).where(
                        portal_sessions_table.c.token_hash == token_hash
                    )
                )
                return None
            if sliding_ttl_seconds and sliding_ttl_seconds > 0:
                new_exp = (now_dt + timedelta(seconds=sliding_ttl_seconds)).isoformat()
                conn.execute(
                    update(portal_sessions_table)
                    .where(portal_sessions_table.c.token_hash == token_hash)
                    .values(expires_at=new_exp, updated_at=now_iso)
                )
            return dict(row)

    def portal_session_exists(self, token_hash: str, *, roll_number: str) -> bool:
        now_iso = utc_now_iso()
        with self.connect() as conn:
            row = conn.execute(
                select(portal_sessions_table.c.token_hash).where(
                    and_(
                        portal_sessions_table.c.token_hash == token_hash,
                        portal_sessions_table.c.roll_number == roll_number.strip().upper(),
                        portal_sessions_table.c.expires_at > now_iso,
                    )
                )
            ).first()
            return row is not None

    def delete_portal_session(self, token_hash: str) -> None:
        with self.connect() as conn:
            conn.execute(
                delete(portal_sessions_table).where(
                    portal_sessions_table.c.token_hash == token_hash
                )
            )

    def delete_portal_sessions_for_roll(self, roll_number: str) -> None:
        with self.connect() as conn:
            conn.execute(
                delete(portal_sessions_table).where(
                    portal_sessions_table.c.roll_number == roll_number.strip().upper()
                )
            )

    # --- Admin Last Working Day Settings (per year_of_study, 0 = default/all years) ---

    def list_year_academic_settings(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                select(year_academic_settings_table).order_by(
                    year_academic_settings_table.c.year_of_study.asc()
                )
            ).mappings().all()
            return [
                {
                    "yearOfStudy": int(r["year_of_study"]),
                    "lastWorkingDay": r["last_working_day"],
                    "updatedBy": r["updated_by"],
                    "createdAt": r["created_at"],
                    "updatedAt": r["updated_at"],
                }
                for r in rows
            ]

    def get_admin_last_working_day(self, year_of_study: int | None = None) -> str | None:
        """
        Resolves admin-configured last working day:
        1. Exact match for student's `year_of_study` (1..5), if set and non-empty.
        2. Fallback to default (`year_of_study = 0`, All Years), if set and non-empty.
        3. Otherwise None.
        """
        with self.connect() as conn:
            if year_of_study is not None and 1 <= int(year_of_study) <= 5:
                row = conn.execute(
                    select(year_academic_settings_table.c.last_working_day).where(
                        year_academic_settings_table.c.year_of_study == int(year_of_study)
                    )
                ).mappings().first()
                if row and (row["last_working_day"] or "").strip():
                    return str(row["last_working_day"]).strip()

            default_row = conn.execute(
                select(year_academic_settings_table.c.last_working_day).where(
                    year_academic_settings_table.c.year_of_study == 0
                )
            ).mappings().first()
            if default_row and (default_row["last_working_day"] or "").strip():
                return str(default_row["last_working_day"]).strip()
            return None

    def upsert_year_academic_setting(
        self,
        year_of_study: int,
        last_working_day: str | None,
        *,
        actor_id: int | None = None,
    ) -> dict[str, Any]:
        year_int = int(year_of_study)
        if year_int < 0 or year_int > 5:
            raise ValueError("year_of_study must be between 0 (default) and 5.")
        cleaned_lwd = (last_working_day or "").strip() or None
        now = utc_now_iso()
        stmt = self._upsert(year_academic_settings_table).values(
            year_of_study=year_int,
            last_working_day=cleaned_lwd,
            updated_by=actor_id,
            created_at=now,
            updated_at=now,
        )
        excluded = stmt.excluded
        stmt = stmt.on_conflict_do_update(
            index_elements=["year_of_study"],
            set_={
                "last_working_day": excluded.last_working_day,
                "updated_by": excluded.updated_by,
                "updated_at": excluded.updated_at,
            },
        )
        with self.connect() as conn:
            conn.execute(stmt)
            row = conn.execute(
                select(year_academic_settings_table).where(
                    year_academic_settings_table.c.year_of_study == year_int
                )
            ).mappings().first()
            return {
                "yearOfStudy": int(row["year_of_study"]),
                "lastWorkingDay": row["last_working_day"],
                "updatedBy": row["updated_by"],
                "createdAt": row["created_at"],
                "updatedAt": row["updated_at"],
            }

    def delete_year_academic_setting(self, year_of_study: int) -> bool:
        with self.connect() as conn:
            res = conn.execute(
                delete(year_academic_settings_table).where(
                    year_academic_settings_table.c.year_of_study == int(year_of_study)
                )
            )
            return (res.rowcount or 0) > 0

    # --- Failed-Login Rate Limit Storage (PostgreSQL) ---

    def check_rate_limit_failures(
        self,
        scope: str,
        key_hash: str,
        *,
        window_seconds: int,
        max_failures: int,
        now_ts: float | None = None,
    ) -> tuple[bool, int]:
        now = float(now_ts if now_ts is not None else time.time())
        cutoff = now - max(1, int(window_seconds))
        with self.connect() as conn:
            conn.execute(
                delete(auth_rate_limit_failures_table).where(
                    and_(
                        auth_rate_limit_failures_table.c.scope == scope,
                        auth_rate_limit_failures_table.c.key_hash == key_hash,
                        auth_rate_limit_failures_table.c.created_at <= cutoff,
                    )
                )
            )
            rows = conn.execute(
                select(auth_rate_limit_failures_table.c.created_at)
                .where(
                    and_(
                        auth_rate_limit_failures_table.c.scope == scope,
                        auth_rate_limit_failures_table.c.key_hash == key_hash,
                    )
                )
                .order_by(auth_rate_limit_failures_table.c.created_at.asc())
            ).scalars().all()
            if len(rows) >= max_failures:
                oldest = float(rows[0])
                retry_after = max(1, int((oldest + window_seconds) - now + 0.999))
                return False, retry_after
            return True, 0

    def record_rate_limit_failure(
        self,
        scope: str,
        key_hash: str,
        *,
        window_seconds: int,
        now_ts: float | None = None,
    ) -> int:
        now = float(now_ts if now_ts is not None else time.time())
        cutoff = now - max(1, int(window_seconds))
        with self.connect() as conn:
            conn.execute(
                delete(auth_rate_limit_failures_table).where(
                    and_(
                        auth_rate_limit_failures_table.c.scope == scope,
                        auth_rate_limit_failures_table.c.key_hash == key_hash,
                        auth_rate_limit_failures_table.c.created_at <= cutoff,
                    )
                )
            )
            conn.execute(
                auth_rate_limit_failures_table.insert().values(
                    scope=scope,
                    key_hash=key_hash,
                    created_at=now,
                )
            )
            cnt = conn.execute(
                select(func.count())
                .select_from(auth_rate_limit_failures_table)
                .where(
                    and_(
                        auth_rate_limit_failures_table.c.scope == scope,
                        auth_rate_limit_failures_table.c.key_hash == key_hash,
                    )
                )
            ).scalar_one()
            return int(cnt)

    def clear_rate_limit_failures(self, scope: str, key_hash: str) -> None:
        with self.connect() as conn:
            conn.execute(
                delete(auth_rate_limit_failures_table).where(
                    and_(
                        auth_rate_limit_failures_table.c.scope == scope,
                        auth_rate_limit_failures_table.c.key_hash == key_hash,
                    )
                )
            )

    # --- Per-Student Single-Sync Locks (PostgreSQL, multi-worker safe) ---

    def acquire_student_sync_lock(
        self,
        roll_number: str,
        lock_id: str,
        *,
        ttl_seconds: int = 180,
    ) -> bool:
        norm_roll = roll_number.strip().upper()
        now = time.time()
        expires_at = now + max(10, int(ttl_seconds))
        now_iso = utc_now_iso()
        with self.connect() as conn:
            # Prune expired lock for this roll first
            conn.execute(
                delete(student_sync_locks_table).where(
                    and_(
                        student_sync_locks_table.c.roll_number == norm_roll,
                        student_sync_locks_table.c.expires_at <= now,
                    )
                )
            )
            res = conn.execute(
                pg_insert(student_sync_locks_table)
                .values(
                    roll_number=norm_roll,
                    lock_id=lock_id,
                    expires_at=expires_at,
                    updated_at=now_iso,
                )
                .on_conflict_do_nothing(index_elements=["roll_number"])
                .returning(student_sync_locks_table.c.lock_id)
            )
            return res.first() is not None

    def renew_student_sync_lock(
        self,
        roll_number: str,
        lock_id: str,
        *,
        ttl_seconds: int = 180,
    ) -> None:
        norm_roll = roll_number.strip().upper()
        with self.connect() as conn:
            conn.execute(
                update(student_sync_locks_table)
                .where(
                    and_(
                        student_sync_locks_table.c.roll_number == norm_roll,
                        student_sync_locks_table.c.lock_id == lock_id,
                    )
                )
                .values(
                    expires_at=time.time() + max(10, int(ttl_seconds)),
                    updated_at=utc_now_iso(),
                )
            )

    def release_student_sync_lock(self, roll_number: str, lock_id: str) -> None:
        norm_roll = roll_number.strip().upper()
        with self.connect() as conn:
            conn.execute(
                delete(student_sync_locks_table).where(
                    and_(
                        student_sync_locks_table.c.roll_number == norm_roll,
                        student_sync_locks_table.c.lock_id == lock_id,
                    )
                )
            )

    def is_student_sync_locked(self, roll_number: str) -> bool:
        norm_roll = roll_number.strip().upper()
        with self.connect() as conn:
            row = conn.execute(
                select(student_sync_locks_table.c.lock_id).where(
                    and_(
                        student_sync_locks_table.c.roll_number == norm_roll,
                        student_sync_locks_table.c.expires_at > time.time(),
                    )
                )
            ).first()
            return row is not None

    # --- Shared Portal Runtime State (e.g. Global Throttle Pause) ---

    def get_runtime_state(self, key: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                select(portal_runtime_state_table.c.value_json).where(
                    portal_runtime_state_table.c.key == key
                )
            ).mappings().first()
            if not row:
                return None
            try:
                return json.loads(row["value_json"])
            except Exception:
                return None

    def set_runtime_state(self, key: str, value: dict[str, Any]) -> None:
        now = utc_now_iso()
        stmt = self._upsert(portal_runtime_state_table).values(
            key=key,
            value_json=json.dumps(value),
            updated_at=now,
        )
        excluded = stmt.excluded
        stmt = stmt.on_conflict_do_update(
            index_elements=["key"],
            set_={"value_json": excluded.value_json, "updated_at": excluded.updated_at},
        )
        with self.connect() as conn:
            conn.execute(stmt)

    # --- Persisted Sync Runs & Stuck-Sync Recovery (Disconnect / Restart Resilient) ---

    @staticmethod
    def _serialize_sync_run(row: Any) -> dict[str, Any]:
        return {
            "runId": row["run_id"],
            "rollNumber": row["roll_number"],
            "mode": row["mode"],
            "status": row["status"],
            "workerId": row["worker_id"],
            "targetSteps": json.loads(row["target_steps_json"] or "[]"),
            "steps": json.loads(row["steps_json"] or "{}"),
            "failedSteps": json.loads(row["failed_steps_json"] or "[]"),
            "errorCode": row["error_code"],
            "errorMessage": row["error_message"],
            "prunedSimulationsCount": int(row["pruned_simulations_count"] or 0),
            "startedAt": row["started_at"],
            "heartbeatAt": float(row["heartbeat_at"] or 0.0),
            "finishedAt": row["finished_at"],
        }

    def create_sync_run(
        self,
        *,
        run_id: str,
        roll_number: str,
        mode: str,
        worker_id: str,
        target_steps: list[str],
        steps: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        norm_roll = roll_number.strip().upper()
        now_iso = utc_now_iso()
        now_ts = time.time()
        with self.connect() as conn:
            conn.execute(
                sync_runs_table.insert().values(
                    run_id=run_id,
                    roll_number=norm_roll,
                    mode=mode,
                    status="running",
                    worker_id=worker_id,
                    target_steps_json=json.dumps(target_steps),
                    steps_json=json.dumps(steps),
                    failed_steps_json="[]",
                    error_code=None,
                    error_message=None,
                    pruned_simulations_count=0,
                    started_at=now_iso,
                    heartbeat_at=now_ts,
                    finished_at=None,
                )
            )
            row = conn.execute(
                select(sync_runs_table).where(sync_runs_table.c.run_id == run_id)
            ).mappings().first()
            return self._serialize_sync_run(row)

    def update_sync_run_progress(
        self,
        run_id: str,
        *,
        steps: dict[str, dict[str, Any]],
        failed_steps: list[str],
        heartbeat_at: float | None = None,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                update(sync_runs_table)
                .where(sync_runs_table.c.run_id == run_id)
                .values(
                    steps_json=json.dumps(steps),
                    failed_steps_json=json.dumps(failed_steps),
                    heartbeat_at=float(heartbeat_at if heartbeat_at is not None else time.time()),
                )
            )

    def heartbeat_sync_run(self, run_id: str) -> None:
        with self.connect() as conn:
            conn.execute(
                update(sync_runs_table)
                .where(
                    and_(
                        sync_runs_table.c.run_id == run_id,
                        sync_runs_table.c.status == "running",
                    )
                )
                .values(heartbeat_at=time.time())
            )

    def finish_sync_run(
        self,
        run_id: str,
        *,
        status: str,
        steps: dict[str, dict[str, Any]],
        failed_steps: list[str],
        error_code: str | None = None,
        error_message: str | None = None,
        pruned_simulations_count: int = 0,
    ) -> None:
        now_iso = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                update(sync_runs_table)
                .where(sync_runs_table.c.run_id == run_id)
                .values(
                    status=status,
                    steps_json=json.dumps(steps),
                    failed_steps_json=json.dumps(failed_steps),
                    error_code=error_code,
                    error_message=error_message,
                    pruned_simulations_count=int(pruned_simulations_count or 0),
                    heartbeat_at=time.time(),
                    finished_at=now_iso,
                )
            )

    def get_sync_run(
        self, run_id: str, *, roll_number: str | None = None
    ) -> dict[str, Any] | None:
        with self.connect() as conn:
            stmt = select(sync_runs_table).where(sync_runs_table.c.run_id == run_id)
            if roll_number:
                stmt = stmt.where(sync_runs_table.c.roll_number == roll_number.strip().upper())
            row = conn.execute(stmt).mappings().first()
            return self._serialize_sync_run(row) if row else None

    def get_latest_sync_run(self, roll_number: str) -> dict[str, Any] | None:
        norm_roll = roll_number.strip().upper()
        with self.connect() as conn:
            row = conn.execute(
                select(sync_runs_table)
                .where(sync_runs_table.c.roll_number == norm_roll)
                .order_by(desc(sync_runs_table.c.started_at))
                .limit(1)
            ).mappings().first()
            return self._serialize_sync_run(row) if row else None

    def recover_stuck_sync_runs(
        self,
        *,
        stale_seconds: float = 45.0,
        recover_all_running: bool = False,
        exclude_worker_id: str | None = None,
    ) -> int:
        """
        Recovers sync runs and sync locks left stuck by a server restart or worker crash.
        - When `recover_all_running=True` (used on single-instance server startup), recovers every
          previously running sync from any prior worker and clears orphaned `student_sync_locks`.
        - Otherwise recovers runs whose heartbeat is older than `stale_seconds` and expired locks.
        """
        now_ts = time.time()
        cutoff = now_ts - max(5.0, float(stale_seconds))
        now_iso = utc_now_iso()
        recovered = 0

        with self.connect() as conn:
            conds = [sync_runs_table.c.status == "running"]
            if recover_all_running:
                if exclude_worker_id:
                    conds.append(sync_runs_table.c.worker_id != exclude_worker_id)
            else:
                conds.append(sync_runs_table.c.heartbeat_at <= cutoff)

            stuck_rows = conn.execute(
                select(sync_runs_table).where(and_(*conds))
            ).mappings().all()

            for row in stuck_rows:
                steps: dict[str, dict[str, Any]] = json.loads(row["steps_json"] or "{}")
                target_steps: list[str] = json.loads(row["target_steps_json"] or "[]")
                succeeded_count = 0
                failed_keys: list[str] = []

                for k, st in steps.items():
                    if not isinstance(st, dict):
                        continue
                    cur_state = st.get("state")
                    if cur_state in ("pending", "running"):
                        st["state"] = "error"
                        st["status"] = "error"
                        st["errorType"] = "server_restarted"
                        st["message"] = "Sync interrupted by a server restart. Retry to refresh."
                        failed_keys.append(k)
                    elif cur_state == "error":
                        failed_keys.append(k)
                    elif cur_state in ("done", "not_published"):
                        succeeded_count += 1

                # Ensure every targeted step not in steps is marked failed
                for k in target_steps:
                    if k not in steps:
                        steps[k] = {
                            "key": k,
                            "state": "error",
                            "status": "error",
                            "errorType": "server_restarted",
                            "message": "Sync interrupted by a server restart. Retry to refresh.",
                        }
                        failed_keys.append(k)

                final_outcome = "partly_synced" if succeeded_count > 0 else "failed"
                legacy_status = "partial" if succeeded_count > 0 else "portal_unavailable"
                err_msg = (
                    "Previous sync was interrupted by a server restart. "
                    "Completed datasets were saved; retry the remaining items."
                )

                conn.execute(
                    update(sync_runs_table)
                    .where(sync_runs_table.c.run_id == row["run_id"])
                    .values(
                        status=final_outcome,
                        steps_json=json.dumps(steps),
                        failed_steps_json=json.dumps(sorted(set(failed_keys))),
                        error_code="server_restarted",
                        error_message=err_msg,
                        finished_at=now_iso,
                    )
                )
                conn.execute(
                    delete(student_sync_locks_table).where(
                        student_sync_locks_table.c.roll_number == row["roll_number"]
                    )
                )
                conn.execute(
                    update(students_table)
                    .where(students_table.c.roll_number == row["roll_number"])
                    .values(
                        last_sync_status=legacy_status,
                        last_sync_error=err_msg,
                        last_sync_attempted_at=now_iso,
                        updated_at=now_iso,
                    )
                )
                recovered += 1

            # Also clear orphaned or expired sync locks
            if recover_all_running:
                res = conn.execute(delete(student_sync_locks_table))
                if not recovered and (res.rowcount or 0) > 0:
                    recovered += int(res.rowcount or 0)
            else:
                conn.execute(
                    delete(student_sync_locks_table).where(
                        student_sync_locks_table.c.expires_at <= now_ts
                    )
                )

        return recovered
