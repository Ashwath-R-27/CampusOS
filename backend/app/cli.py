"""One-time CLI commands for CampusOS administration (e.g., creating the first super admin)."""

from __future__ import annotations

import argparse
import getpass
import sys

from app.admin_security import (
    hash_admin_password,
    normalize_admin_username,
    validate_admin_password,
)
from app.config import get_settings
from app.db.database import Database


def create_super_admin_cli(
    db: Database,
    *,
    username: str | None = None,
    display_name: str | None = None,
    password: str | None = None,
) -> int:
    """
    One-time bootstrap command to create the first super admin.
    Refuses to run if a super admin already exists. Never uses a default password.
    """
    if db.has_super_admin():
        print(
            "Error: A super admin account already exists. One-time bootstrap cannot run again.",
            file=sys.stderr,
        )
        return 1

    raw_username = username if username is not None else input("Super admin username: ")
    try:
        clean_username = normalize_admin_username(raw_username)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    raw_display = (
        display_name
        if display_name is not None
        else (input("Display name [Super Admin]: ").strip() or "Super Admin")
    )

    if password is None:
        pw1 = getpass.getpass("Password (min 10 chars, letters + number/symbol): ")
        pw2 = getpass.getpass("Confirm password: ")
        if pw1 != pw2:
            print("Error: Passwords do not match.", file=sys.stderr)
            return 1
        raw_password = pw1
    else:
        raw_password = password

    try:
        validate_admin_password(raw_password)
        pw_hash = hash_admin_password(raw_password)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    created = db.create_admin_user(
        username=clean_username,
        display_name=raw_display.strip() or "Super Admin",
        role="super_admin",
        password_hash=pw_hash,
        created_by=None,
    )
    db.add_audit_log(
        actor_id=created["id"],
        actor_username=created["username"],
        actor_role="super_admin",
        action="super_admin.bootstrap",
        entity_type="admin_user",
        entity_id=str(created["id"]),
        details={"username": created["username"]},
        ip_address="cli",
    )
    print(f"Super admin '{created['username']}' created successfully.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="CampusOS Admin CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_create = sub.add_parser(
        "create-super-admin",
        help="One-time command to create the first super admin account (no default password).",
    )
    p_create.add_argument("--username", default=None, help="Super admin username")
    p_create.add_argument("--display-name", default=None, help="Super admin display name")

    args = parser.parse_args(argv)
    settings = get_settings()
    db = Database(settings.resolved_database_url(), auto_create_schema=not settings.is_production)

    if args.command == "create-super-admin":
        return create_super_admin_cli(
            db,
            username=args.username,
            display_name=args.display_name,
        )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
