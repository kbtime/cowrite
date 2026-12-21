"""Authenticated symmetric encryption (Fernet) for secrets persisted in SQLite."""

from __future__ import annotations

import base64
import hashlib
import os
import secrets
from pathlib import Path
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken

from app.config import Settings

_SECRET_FILENAME = ".secret_key"  # noqa: S105 - filename constant, not a secret


def _load_or_create_master_bytes(settings: Settings) -> bytes:
    configured = settings.app_secret_key.get_secret_value().strip() if settings.app_secret_key else ""
    if configured:
        return configured.encode("utf-8")

    settings.data_dir.mkdir(parents=True, exist_ok=True)
    secret_path = settings.data_dir / _SECRET_FILENAME
    if secret_path.is_file():
        return secret_path.read_bytes().strip()

    raw = secrets.token_bytes(32)
    encoded = base64.urlsafe_b64encode(raw)
    tmp_path: Path = secret_path.with_name(f".secret_key.{uuid4().hex}.tmp")
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(encoded)
            out.flush()
            os.fsync(out.fileno())
        try:
            os.link(tmp_path, secret_path)
        except FileExistsError:
            return secret_path.read_bytes().strip()
    finally:
        try:
            os.unlink(tmp_path)
        except FileNotFoundError:
            pass
    return encoded


def _fernet(settings: Settings) -> Fernet:
    master = _load_or_create_master_bytes(settings)
    key = base64.urlsafe_b64encode(hashlib.sha256(master).digest())
    return Fernet(key)


def encrypt_secret(settings: Settings, plaintext: str) -> str:
    return _fernet(settings).encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt_secret(settings: Settings, token: str) -> str:
    try:
        return _fernet(settings).decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError, TypeError) as exc:
        raise ValueError("Failed to decrypt stored secret") from exc


def mask_secret(plaintext: str) -> str:
    if not plaintext:
        return ""
    if len(plaintext) <= 6:
        return "****"
    return "****" + plaintext[-4:]
