"""Argon2id password hashing and validation utilities for admin & super-admin accounts."""

from __future__ import annotations

import re

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_HASHER = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=2,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)

# Precomputed dummy hash used to equalize timing when a username does not exist
_DUMMY_HASH = _HASHER.hash("campusos-dummy-timing-shield-not-a-real-password-000")

USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,63}$")


def normalize_admin_username(username: str) -> str:
    norm = (username or "").strip().lower()
    if not USERNAME_RE.fullmatch(norm):
        raise ValueError(
            "Username must be 3–64 characters (lowercase letters, digits, '.', '_', or '-')."
        )
    return norm


def validate_admin_password(password: str) -> None:
    if not isinstance(password, str) or len(password) < 10 or len(password) > 128:
        raise ValueError("Password must be between 10 and 128 characters.")
    has_alpha = any(ch.isalpha() for ch in password)
    has_non_alpha = any(not ch.isalpha() for ch in password)
    if not (has_alpha and has_non_alpha):
        raise ValueError("Password must include both letters and at least one number or symbol.")


def hash_admin_password(password: str) -> str:
    validate_admin_password(password)
    return _HASHER.hash(password)


def verify_admin_password(password_hash: str, password: str) -> bool:
    if not password_hash or not password:
        return False
    try:
        return bool(_HASHER.verify(password_hash, password))
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def dummy_verify_password(password: str) -> None:
    try:
        _HASHER.verify(_DUMMY_HASH, password or "")
    except Exception:
        pass


def needs_rehash(password_hash: str) -> bool:
    try:
        return _HASHER.check_needs_rehash(password_hash)
    except Exception:
        return False
