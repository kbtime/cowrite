"""Effective LLM configuration backed by Fernet-encrypted SQLite app_settings."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass

from app.clock import Clock
from app.config import Settings
from app.core.crypto import decrypt_secret, encrypt_secret, mask_secret

LLM_SETTING_KEY = "llm_config"


@dataclass(frozen=True)
class EffectiveLLMConfig:
    base_url: str
    api_key: str
    fast_model: str
    strong_model: str
    timeout_s: int
    source: str  # "db" | "env" | "none"

    @property
    def configured(self) -> bool:
        return bool(self.base_url.strip() and self.api_key.strip())

    def model_for(self, choice: str) -> str:
        if choice in {"reasoning", "strong"}:
            return self.strong_model or self.fast_model
        return self.fast_model or self.strong_model


def _load_stored(db: sqlite3.Connection) -> dict | None:
    row = db.execute("SELECT value_json FROM app_settings WHERE key=?", (LLM_SETTING_KEY,)).fetchone()
    if not row:
        return None
    try:
        data = json.loads(row["value_json"])
        return data if isinstance(data, dict) else None
    except ValueError:
        return None


def resolve_llm_config(db: sqlite3.Connection, settings: Settings) -> EffectiveLLMConfig:
    stored = _load_stored(db)
    if stored is not None:
        base_url = str(stored.get("base_url") or "").strip().rstrip("/")
        enc_key = str(stored.get("api_key_encrypted") or "").strip()
        api_key = ""
        if enc_key:
            try:
                api_key = decrypt_secret(settings, enc_key)
            except ValueError:
                api_key = ""
        fast_model = str(stored.get("fast_model") or settings.llm_fast_model or "gpt-4o-mini").strip()
        strong_model = str(stored.get("strong_model") or settings.llm_strong_model or fast_model).strip()
        timeout_s = int(stored.get("timeout_s") or settings.llm_timeout_s)
        return EffectiveLLMConfig(
            base_url=base_url,
            api_key=api_key,
            fast_model=fast_model,
            strong_model=strong_model,
            timeout_s=max(5, min(300, timeout_s)),
            source="db",
        )

    env_url = settings.llm_base_url.strip().rstrip("/")
    env_key = settings.llm_api_key.get_secret_value().strip() if settings.llm_api_key else ""
    if env_url or env_key:
        return EffectiveLLMConfig(
            base_url=env_url,
            api_key=env_key,
            fast_model=settings.llm_fast_model.strip() or "gpt-4o-mini",
            strong_model=settings.llm_strong_model.strip() or "gpt-4o",
            timeout_s=settings.llm_timeout_s,
            source="env",
        )

    return EffectiveLLMConfig(
        base_url="",
        api_key="",
        fast_model=settings.llm_fast_model.strip() or "gpt-4o-mini",
        strong_model=settings.llm_strong_model.strip() or "gpt-4o",
        timeout_s=settings.llm_timeout_s,
        source="none",
    )


def public_llm_view(cfg: EffectiveLLMConfig) -> dict:
    return {
        "configured": cfg.configured,
        "source": cfg.source,
        "base_url": cfg.base_url,
        "api_key_configured": bool(cfg.api_key),
        "api_key_masked": mask_secret(cfg.api_key),
        "fast_model": cfg.fast_model,
        "strong_model": cfg.strong_model,
        "timeout_s": cfg.timeout_s,
    }


def save_llm_config(
    db: sqlite3.Connection,
    settings: Settings,
    clock: Clock,
    *,
    base_url: str,
    api_key: str | None,
    clear_api_key: bool,
    fast_model: str,
    strong_model: str,
    timeout_s: int,
) -> EffectiveLLMConfig:
    existing = _load_stored(db)
    normalized_url = base_url.strip().rstrip("/")
    previous_url = (
        str(existing.get("base_url") or "").strip().rstrip("/")
        if existing
        else (settings.llm_base_url.strip().rstrip("/"))
    )
    enc_key = (
        str(existing.get("api_key_encrypted") or "").strip() if existing and previous_url == normalized_url else ""
    )
    if clear_api_key:
        enc_key = ""
    elif api_key is not None and api_key.strip():
        enc_key = encrypt_secret(settings, api_key.strip())
    elif not existing and previous_url == normalized_url and settings.llm_api_key:
        enc_key = encrypt_secret(settings, settings.llm_api_key.get_secret_value().strip())

    payload = {
        "base_url": normalized_url,
        "api_key_encrypted": enc_key,
        "fast_model": fast_model.strip() or "gpt-4o-mini",
        "strong_model": strong_model.strip() or fast_model.strip() or "gpt-4o",
        "timeout_s": max(5, min(300, int(timeout_s))),
    }
    now = clock.now_iso()
    db.execute(
        "INSERT INTO app_settings(key, value_json, updated_at) VALUES(?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
        (LLM_SETTING_KEY, json.dumps(payload, ensure_ascii=False), now),
    )
    db.commit()
    return resolve_llm_config(db, settings)
