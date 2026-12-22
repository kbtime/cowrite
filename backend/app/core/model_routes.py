"""Connections, per-purpose model defaults, and immutable routing decisions."""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.crypto import decrypt_secret, encrypt_secret
from app.core.llm_config import EffectiveLLMConfig, resolve_llm_config
from app.errors import ApiError, not_found

Purpose = Literal["draft", "revise", "organize"]
PURPOSES = ("draft", "revise", "organize")
LEGACY_IDS = ("legacy:fast", "legacy:reasoning")
SETTING_KEY = "llm_model_defaults"


def validate_endpoint(value: str) -> str:
    cleaned = value.strip().rstrip("/")
    parsed = urlsplit(cleaned)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in cleaned)
    ):
        raise ValueError("请填写不含凭据、查询参数或片段的 HTTP(S) Base URL")
    return cleaned


class ModelInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    provider_model: str = Field(min_length=1, max_length=120)
    label: str = Field(min_length=1, max_length=120)
    currency: str | None = Field(default=None, pattern="^[A-Z]{3}$")
    input_price: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=8)
    output_price: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=8)

    @model_validator(mode="after")
    def prices_need_currency(self):
        if (self.input_price is not None or self.output_price is not None) and not self.currency:
            raise ValueError("填写单价时须填写币种")
        return self


class ConnectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=120)
    base_url: str = Field(min_length=1, max_length=300)
    api_key: str | None = Field(default=None, max_length=500, repr=False)
    clear_api_key: bool = False
    timeout_s: int = Field(default=90, ge=5, le=300)
    include_stream_usage: bool = False
    version: int | None = Field(default=None, ge=1)
    models: list[ModelInput] = Field(default_factory=list, max_length=40)

    @field_validator("base_url")
    @classmethod
    def valid_endpoint(cls, value: str) -> str:
        return validate_endpoint(value)


class DefaultsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    draft: str = Field(default=LEGACY_IDS[0], max_length=40)
    revise: str = Field(default=LEGACY_IDS[0], max_length=40)
    organize: str = Field(default=LEGACY_IDS[0], max_length=40)
    suggest_organization: bool = False


@dataclass(frozen=True)
class Route:
    purpose: str
    model_id: str
    model: str
    connection_id: int | None
    connection_name: str
    config: EffectiveLLMConfig
    one_time: bool = False
    include_stream_usage: bool = False
    currency: str | None = None
    input_price: Decimal | None = None
    output_price: Decimal | None = None
    version: int = 0

    @property
    def confirmation(self) -> str:
        value = json.dumps([self.model_id, self.model, self.config.base_url, self.version])
        return sha256(value.encode()).hexdigest()


def get_defaults(db) -> dict:
    row = db.execute("SELECT value_json FROM app_settings WHERE key=?", (SETTING_KEY,)).fetchone()
    return DefaultsInput.model_validate_json(row["value_json"]).model_dump() if row else DefaultsInput().model_dump()


def _connection(db, connection_id):
    row = db.execute("SELECT * FROM llm_connections WHERE id=?", (connection_id,)).fetchone()
    if row is None:
        raise not_found()
    return row


def _secret(settings, encrypted):
    try:
        return decrypt_secret(settings, encrypted) if encrypted else ""
    except ValueError:
        return ""


def _read_models(db, connection_id):
    return db.execute(
        "SELECT id,provider_model,label,currency,input_price,output_price FROM llm_models"
        " WHERE connection_id=? ORDER BY id",
        (connection_id,),
    ).fetchall()


def connection_view(db, settings, row):
    configured = bool(_secret(settings, row["key_encrypted"]))
    return {
        "id": row["id"],
        "name": row["name"],
        "base_url": row["base_url"],
        "configured": configured,
        "api_key_configured": configured,
        "api_key_masked": "••••••••" if configured else "",
        "timeout_s": row["timeout_s"],
        "include_stream_usage": bool(row["include_stream_usage"]),
        "version": row["version"],
        "tested_at": row["tested_at"],
        "test_ok": bool(row["test_ok"]) if row["test_ok"] is not None else None,
        "models": [dict(model) for model in _read_models(db, row["id"])],
    }


def selected_route(
    db,
    settings,
    purpose: str,
    *,
    model_id: str | None = None,
    legacy_choice: str | None = None,
    legacy_config=None,
    confirmation: str | None = None,
) -> Route:
    defaults = get_defaults(db)
    default = defaults.get(purpose, LEGACY_IDS[0])
    selected = model_id or (LEGACY_IDS[1] if legacy_choice == "reasoning" else default)
    one_time = selected != default
    if selected in LEGACY_IDS:
        cfg = legacy_config or resolve_llm_config(db, settings)
        model = cfg.model_for(selected.rsplit(":", 1)[1])
        result = Route(purpose, selected, model, None, "兼容配置", cfg, one_time)
    else:
        row = db.execute(
            "SELECT c.*,m.provider_model,m.currency,m.input_price,m.output_price FROM llm_models m"
            " JOIN llm_connections c ON c.id=m.connection_id WHERE m.id=?",
            (selected,),
        ).fetchone()
        if row is None:
            raise ApiError(422, "model_not_found", "所选模型已移除，请重新选择")
        model = row["provider_model"]
        cfg = EffectiveLLMConfig(
            row["base_url"], _secret(settings, row["key_encrypted"]), model, model, row["timeout_s"], "db"
        )
        result = Route(
            purpose,
            selected,
            model,
            row["id"],
            row["name"],
            cfg,
            one_time,
            bool(row["include_stream_usage"]),
            row["currency"],
            Decimal(row["input_price"]) if row["input_price"] is not None else None,
            Decimal(row["output_price"]) if row["output_price"] is not None else None,
            row["version"],
        )
    if confirmation is not None and result.confirmation != confirmation:
        raise ApiError(409, "model_route_changed", "模型或接收服务已变更，请重新确认")
    return result


def catalog(db, settings):
    defaults = get_defaults(db)
    legacy = resolve_llm_config(db, settings)
    connections = [
        connection_view(db, settings, row) for row in db.execute("SELECT * FROM llm_connections ORDER BY id")
    ]
    options = []
    for model_id, label in zip(LEGACY_IDS, ("兼容快模型", "兼容强模型"), strict=True):
        route = selected_route(db, settings, "draft", model_id=model_id, legacy_config=legacy)
        options.append(_option(route, route.model if legacy.configured else label))
    for conn in connections:
        for model in conn["models"]:
            route = selected_route(db, settings, "draft", model_id=str(model["id"]))
            options.append(_option(route, model["label"]))
    return {"connections": connections, "options": options, "defaults": defaults}


def _option(route, label):
    return {
        "id": route.model_id,
        "label": label,
        "model": route.model,
        "connection_name": route.connection_name,
        "base_url": route.config.base_url,
        "configured": route.config.configured,
        "confirmation": route.confirmation,
        "currency": route.currency,
        "input_price": str(route.input_price) if route.input_price is not None else None,
        "output_price": str(route.output_price) if route.output_price is not None else None,
    }


def save_defaults(db, clock, body):
    payload = body.model_dump()
    with db:
        db.execute("BEGIN IMMEDIATE")
        for key in PURPOSES:
            selected = payload[key]
            if (
                selected not in LEGACY_IDS
                and not db.execute("SELECT 1 FROM llm_models WHERE id=?", (selected,)).fetchone()
            ):
                raise ApiError(422, "model_not_found", "默认模型不存在，请重新选择")
        db.execute(
            "INSERT INTO app_settings(key,value_json,updated_at) VALUES(?,?,?)"
            " ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at",
            (SETTING_KEY, json.dumps(payload), clock.now_iso()),
        )
    return payload


def save_connection(db, settings, body: ConnectionInput, connection_id: int | None = None):
    provider_models = {entry.provider_model for entry in body.models}
    if len(provider_models) != len(body.models):
        raise ApiError(422, "duplicate_model", "同一连接中模型 ID 不能重复")
    with db:
        db.execute("BEGIN IMMEDIATE")
        previous = _connection(db, connection_id) if connection_id is not None else None
        if previous is not None and previous["version"] != body.version:
            raise ApiError(409, "connection_changed", "连接已更新，请刷新后重新编辑")
        same_address = previous is not None and previous["base_url"] == body.base_url
        key = previous["key_encrypted"] if same_address else ""
        if body.clear_api_key:
            key = ""
        elif body.api_key:
            key = encrypt_secret(settings, body.api_key)
        values = (body.name, body.base_url, key, body.timeout_s, body.include_stream_usage)
        if previous is None:
            connection_id = db.execute(
                "INSERT INTO llm_connections(name,base_url,key_encrypted,timeout_s,include_stream_usage)"
                " VALUES(?,?,?,?,?)",
                values,
            ).lastrowid
        else:
            db.execute(
                "UPDATE llm_connections SET name=?,base_url=?,key_encrypted=?,timeout_s=?,include_stream_usage=?,"
                " version=version+1,tested_at=NULL,test_ok=NULL WHERE id=?",
                (*values, connection_id),
            )
        old_models = _read_models(db, connection_id)
        defaults = get_defaults(db)
        for model in old_models:
            if model["provider_model"] not in provider_models:
                if str(model["id"]) in (defaults[key] for key in PURPOSES):
                    raise ApiError(409, "model_in_use", "先更换使用该模型的默认用途")
                db.execute("DELETE FROM llm_models WHERE id=?", (model["id"],))
        for model in body.models:
            db.execute(
                "INSERT INTO llm_models(connection_id,provider_model,label,currency,input_price,output_price)"
                " VALUES(?,?,?,?,?,?) ON CONFLICT(connection_id,provider_model) DO UPDATE"
                " SET label=excluded.label,currency=excluded.currency,input_price=excluded.input_price,"
                " output_price=excluded.output_price",
                (
                    connection_id,
                    model.provider_model,
                    model.label,
                    model.currency,
                    str(model.input_price) if model.input_price is not None else None,
                    str(model.output_price) if model.output_price is not None else None,
                ),
            )
        result = connection_view(db, settings, _connection(db, connection_id))
    return result
