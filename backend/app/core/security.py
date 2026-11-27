"""Passwords (argon2id), opaque tokens (only SHA-256 hashes are stored), password policy."""
from __future__ import annotations

import hashlib
import hmac
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_ph = PasswordHasher()  # argon2id, library defaults (RFC 9106 low-memory profile)
# Verified against when the account doesn't exist, so response time doesn't reveal which emails are registered
_DUMMY_HASH = _ph.hash(secrets.token_urlsafe(16))

COMMON = {"password", "password1", "password123", "123456789", "1234567890", "qwertyuiop", "iloveyou",
          "admin12345", "welcome123", "letmein123", "clipforge", "clipforge123", "abcdefghij", "qwerty1234"}


def hash_password(pw: str) -> str:
    return _ph.hash(pw)


def verify_password(stored: str | None, pw: str) -> bool:
    try:
        return _ph.verify(stored or _DUMMY_HASH, pw) and stored is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(stored: str) -> bool:
    return _ph.check_needs_rehash(stored)


def password_problem(pw: str, email: str | None = None) -> str | None:
    if len(pw) < 10:
        return "Password must be at least 10 characters."
    if len(pw) > 128:
        return "Password must be at most 128 characters."
    if pw.lower() in COMMON or len(set(pw)) < 4:
        return "Password is too common."
    if email and email.split("@")[0].lower() in pw.lower() and len(email.split("@")[0]) >= 4:
        return "Password must not contain your email name."
    return None


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())
