"""Admin LLM and review mark semantics settings endpoints."""

from __future__ import annotations

import sqlite3
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.clock import Clock
from app.config import Settings
from app.core import model_routes, model_usage
from app.core.llm_config import public_llm_view, resolve_llm_config, save_llm_config
from app.core.mark_semantics import (
    MARK_KEY_SET,
    MARK_KEYS,
    reset_mark_semantics,
    resolve_mark_semantics,
    save_mark_semantics,
    validate_mark_instruction,
    validate_mark_label,
)
from app.deps import CurrentUser, dual_actor, get_clock, get_db, get_settings, require_admin_web
from app.docs import llm_client
from app.errors import ApiError

router = APIRouter(prefix="/api/settings", tags=["settings"])
read_actor = dual_actor("docs:read")


class LLMSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_url: str = Field(default="", max_length=300)
    api_key: str | None = Field(default=None, max_length=500)
    clear_api_key: bool = False
    fast_model: str = Field(default="gpt-4o-mini", min_length=1, max_length=120)
    strong_model: str = Field(default="gpt-4o", min_length=1, max_length=120)
    timeout_s: int = Field(default=90, ge=5, le=300)

    @field_validator("base_url")
    @classmethod
    def check_url(cls, value: str) -> str:
        cleaned = value.strip().rstrip("/")
        return model_routes.validate_endpoint(cleaned) if cleaned else ""


class LLMTestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_url: str | None = Field(default=None, max_length=300)
    api_key: str | None = Field(default=None, max_length=500)
    model: str | None = Field(default=None, max_length=120)


class MarkSemanticInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str
    label: str
    instruction: str = ""

    @field_validator("key")
    @classmethod
    def check_key(cls, value: str) -> str:
        if value not in MARK_KEY_SET:
            raise ValueError(f"不支持的审阅标记类型: {value}")
        return value

    @field_validator("label")
    @classmethod
    def check_label(cls, value: str) -> str:
        return validate_mark_label(value)

    @field_validator("instruction")
    @classmethod
    def check_instruction(cls, value: str) -> str:
        return validate_mark_instruction(value)


class MarkSemanticsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[MarkSemanticInput] = Field(min_length=1, max_length=len(MARK_KEYS))

    @field_validator("items")
    @classmethod
    def check_unique_keys(cls, value: list[MarkSemanticInput]) -> list[MarkSemanticInput]:
        seen: set[str] = set()
        for item in value:
            if item.key in seen:
                raise ValueError(f"重复的审阅标记类型: {item.key}")
            seen.add(item.key)
        return value


@router.get("/llm")
def get_llm_settings(
    _: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    return public_llm_view(resolve_llm_config(db, settings))


@router.put("/llm")
def update_llm_settings(
    body: LLMSettingsUpdate,
    _: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_settings),
    clock: Clock = Depends(get_clock),
) -> dict:
    cfg = save_llm_config(
        db,
        settings,
        clock,
        base_url=body.base_url,
        api_key=body.api_key,
        clear_api_key=body.clear_api_key,
        fast_model=body.fast_model,
        strong_model=body.strong_model,
        timeout_s=body.timeout_s,
    )
    return public_llm_view(cfg)


@router.post("/llm/test")
async def test_llm_settings(
    body: LLMTestRequest | None = None,
    _: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_settings),
    clock: Clock = Depends(get_clock),
) -> dict:
    effective = resolve_llm_config(db, settings)
    base_url = (body.base_url.strip().rstrip("/") if body and body.base_url is not None else effective.base_url).strip()
    api_key = (
        body.api_key.strip()
        if body and body.api_key and body.api_key.strip()
        else (effective.api_key if base_url == effective.base_url else "")
    )
    model_name = (body.model.strip() if body and body.model and body.model.strip() else effective.fast_model).strip()
    if not base_url or not api_key:
        raise ApiError(422, "llm_unconfigured", "请先填写 OpenAI 兼容 Base URL 与 API Key")
    try:
        model_routes.validate_endpoint(base_url)
    except ValueError as exc:
        raise ApiError(422, "invalid_base_url", str(exc)) from None

    started = time.monotonic()
    route = model_routes.Route(
        "test",
        "legacy:fast",
        model_name,
        None,
        "兼容配置",
        replace(effective, base_url=base_url, api_key=api_key),
    )
    try:
        with model_usage.record(settings, clock, route):
            async with httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=8.0)) as client:
                resp = await client.post(
                    f"{base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={
                        "model": model_name,
                        "messages": [{"role": "user", "content": "ping"}],
                        "max_tokens": 8,
                        "stream": False,
                    },
                )
                if resp.status_code >= 400:
                    resp.raise_for_status()
                try:
                    model_usage.capture_usage(resp.json())
                except ValueError:
                    pass
    except httpx.HTTPStatusError as exc:
        return {
            "ok": False,
            "model": model_name,
            "latency_ms": int((time.monotonic() - started) * 1000),
            "message": f"模型服务返回 HTTP {exc.response.status_code}，请核对 API Key 与模型名称",
        }
    except httpx.HTTPError:
        return {
            "ok": False,
            "model": model_name,
            "latency_ms": int((time.monotonic() - started) * 1000),
            "message": "无法连接到模型服务，请检查 Base URL 与网络连通性",
        }

    latency_ms = int((time.monotonic() - started) * 1000)
    return {
        "ok": True,
        "model": model_name,
        "latency_ms": latency_ms,
        "message": "连通测试成功",
    }


@router.get("/models")
def get_models(
    _: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    return model_routes.catalog(db, settings)


@router.post("/models/connections", status_code=201)
def add_connection(
    body: model_routes.ConnectionInput,
    _: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    return model_routes.save_connection(db, settings, body)


@router.put("/models/connections/{connection_id}")
def update_connection(
    connection_id: int,
    body: model_routes.ConnectionInput,
    _: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    return model_routes.save_connection(db, settings, body, connection_id)


@router.post("/models/connections/{connection_id}/test/{model_id}")
async def test_connection(
    connection_id: int,
    model_id: int,
    _: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_settings),
    clock: Clock = Depends(get_clock),
) -> dict:
    route = model_routes.selected_route(db, settings, "test", model_id=str(model_id))
    if route.connection_id != connection_id:
        raise ApiError(404, "not_found", "连接中不存在该模型")
    route = replace(route, config=replace(route.config, timeout_s=min(route.config.timeout_s, 15)), one_time=False)
    try:
        with model_usage.record(settings, clock, route):
            await llm_client.complete(
                route.config, {"model": route.model, "messages": [{"role": "user", "content": "ping"}], "max_tokens": 8}
            )
        ok = True
    except ApiError:
        ok = False
    with db:
        db.execute(
            "UPDATE llm_connections SET tested_at=?,test_ok=? WHERE id=? AND version=?",
            (clock.now_iso(), ok, connection_id, route.version),
        )
    return {"ok": ok}


@router.put("/models/defaults")
def update_defaults(
    body: model_routes.DefaultsInput,
    _: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
    clock: Clock = Depends(get_clock),
) -> dict:
    return model_routes.save_defaults(db, clock, body)


@router.get("/models/usage")
def usage(
    since: datetime,
    until: datetime,
    purpose: str = Query("", max_length=40),
    model_id: str = Query("", max_length=40),
    before: int | None = Query(None, ge=1),
    limit: int = Query(30, ge=1, le=100),
    _: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
) -> dict:
    if since.utcoffset() is None or until.utcoffset() is None or not timedelta() < until - since <= timedelta(days=366):
        raise ApiError(422, "invalid_period", "请选择带时区且不超过一年的日期范围")
    return model_usage.listing(
        db,
        since.astimezone(UTC).isoformat(timespec="seconds"),
        until.astimezone(UTC).isoformat(timespec="seconds"),
        purpose,
        model_id,
        before,
        limit,
    )


@router.get("/marks")
def get_mark_settings(
    _: str = Depends(read_actor),
    db: sqlite3.Connection = Depends(get_db),
) -> dict:
    return resolve_mark_semantics(db)


@router.put("/marks")
def update_mark_settings(
    body: MarkSemanticsUpdate,
    _: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
    clock: Clock = Depends(get_clock),
) -> dict:
    return save_mark_semantics(db, clock, [item.model_dump() for item in body.items])


@router.post("/marks/reset")
def reset_mark_settings(
    _: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
) -> dict:
    return reset_mark_semantics(db)
