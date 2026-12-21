"""Password hashing (stdlib scrypt), session tokens, and SHA-256 agent tokens."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32

AGENT_TOKEN_PREFIX = "cw_"  # noqa: S105 - public token prefix
MIN_PASSWORD_LEN = 8
MAX_PASSWORD_LEN = 64
WEAK_PASSWORD_MSG = "密码至少 8 位，需同时包含字母和数字"  # noqa: S105 - message

VALID_SCOPES = ("docs:read", "docs:write")


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
    )
    salt_b64 = base64.b64encode(salt).decode("ascii")
    digest_b64 = base64.b64encode(digest).decode("ascii")
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt_b64}${digest_b64}"


_DUMMY_HASH = hash_password("cowrite-dummy-timing-guard-123")


def verify_password(password_hash: str | None, password: str) -> bool:
    target = password_hash if password_hash else _DUMMY_HASH
    try:
        scheme, n_s, r_s, p_s, salt_b64, digest_b64 = target.split("$")
        if scheme != "scrypt":
            return False
        n, r, p = int(n_s), int(r_s), int(p_s)
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            dklen=len(expected),
        )
        matched = hmac.compare_digest(actual, expected)
        return matched and password_hash is not None
    except (ValueError, TypeError):
        return False


def is_weak_password(password: str) -> bool:
    if not (MIN_PASSWORD_LEN <= len(password) <= MAX_PASSWORD_LEN):
        return True
    has_alpha = any(c.isascii() and c.isalpha() for c in password)
    has_digit = any(c.isdigit() for c in password)
    return not (has_alpha and has_digit)


def password_error(password: str, username: str) -> tuple[str, str] | None:
    if password.lower() == username.lower():
        return "same_as_username", "密码不能与用户名相同"
    if is_weak_password(password):
        return "weak_password", WEAK_PASSWORD_MSG
    return None


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def new_agent_token() -> str:
    return AGENT_TOKEN_PREFIX + secrets.token_urlsafe(32)


def has_scope(token_scopes: list[str] | set[str] | frozenset[str], required: str) -> bool:
    return required in token_scopes
