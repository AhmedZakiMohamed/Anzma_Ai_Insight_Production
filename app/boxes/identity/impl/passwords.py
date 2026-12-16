"""Password hashing and policy for local accounts (migration 017 users.password_hash).

Standard library only (hashlib.scrypt), so there is no new dependency. The stored value is self-describing:
    scrypt$<N>$<r>$<p>$<salt b64>$<hash b64>
so the parameters can be raised later and old hashes still verify (see needs_rehash).
Never log or print a password or a hash.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
import unicodedata

SCHEME = "scrypt"
N = 2 ** 15
R = 8
P = 1
DKLEN = 32
SALT_BYTES = 16

MIN_LENGTH = 12
MAX_LENGTH = 256

# Bounds applied to parameters read back from a stored hash, so a corrupted or hostile value cannot make
# verification allocate unbounded memory or time.
_N_MIN, _N_MAX = 2 ** 14, 2 ** 20
_R_MAX, _P_MAX = 16, 4


class PasswordPolicyError(ValueError):
    """The password does not meet the policy. The message is safe to show to the person."""


def validate_password(password: str, *, email: str | None = None) -> None:
    if not isinstance(password, str) or not password.strip():
        raise PasswordPolicyError("Password must not be empty.")
    if len(password) < MIN_LENGTH:
        raise PasswordPolicyError(f"Password must be at least {MIN_LENGTH} characters.")
    if len(password) > MAX_LENGTH:
        raise PasswordPolicyError(f"Password must be at most {MAX_LENGTH} characters.")
    if email and password.strip().lower() == email.strip().lower():
        raise PasswordPolicyError("Password must not be the same as the email address.")


def _material(password: str) -> bytes:
    return unicodedata.normalize("NFKC", password).encode("utf-8")


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int, dklen: int) -> bytes:
    maxmem = 2 * 128 * n * r + (1 << 20)
    return hashlib.scrypt(_material(password), salt=salt, n=n, r=r, p=p, dklen=dklen, maxmem=maxmem)


def hash_password(password: str) -> str:
    salt = os.urandom(SALT_BYTES)
    digest = _scrypt(password, salt, N, R, P, DKLEN)
    return "$".join([SCHEME, str(N), str(R), str(P),
                     base64.b64encode(salt).decode("ascii"), base64.b64encode(digest).decode("ascii")])


def _parse(stored: str):
    parts = stored.split("$")
    if len(parts) != 6 or parts[0] != SCHEME:
        return None
    try:
        n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
        salt = base64.b64decode(parts[4], validate=True)
        digest = base64.b64decode(parts[5], validate=True)
    except (ValueError, binascii.Error):
        return None
    if not (_N_MIN <= n <= _N_MAX and n & (n - 1) == 0 and 1 <= r <= _R_MAX and 1 <= p <= _P_MAX):
        return None
    if not salt or not digest:
        return None
    return n, r, p, salt, digest


def verify_password(password: str, stored: str | None) -> bool:
    """True only if the password matches. Malformed or missing hashes (e.g. SSO-only users) return False."""
    if not stored or not isinstance(password, str):
        return False
    parsed = _parse(stored)
    if parsed is None:
        return False
    n, r, p, salt, digest = parsed
    candidate = _scrypt(password, salt, n, r, p, len(digest))
    return hmac.compare_digest(candidate, digest)


def same_password(a: str, b: str) -> bool:
    """True when both passwords are the same secret after the normalisation hashing applies (constant-time)."""
    return isinstance(a, str) and isinstance(b, str) and hmac.compare_digest(_material(a), _material(b))


def needs_rehash(stored: str) -> bool:
    """True if the stored hash uses weaker parameters than the current ones (rehash after a successful login)."""
    parsed = _parse(stored)
    if parsed is None:
        return True
    n, r, p, _salt, digest = parsed
    return (n, r, p, len(digest)) != (N, R, P, DKLEN)
