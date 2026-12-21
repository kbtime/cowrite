"""Admin LLM and review mark semantics settings endpoints."""

from __future__ import annotations

import sqlite3
import time

import httpx
from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.clock import Clock
from app.config import Settings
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
        if cleaned and not (cleaned.startswith("http://") or cleaned.startswith("https://")):
            raise ValueError("base_url 须以 http:// 或 https:// 开头")
        if any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in cleaned):
            raise ValueError("base_url 不能包含空白或控制字符")
        return cleaned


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
) -> dict:
    effective = resolve_llm_config(db, settings)
    base_url = (body.base_url.strip().rstrip("/") if body and body.base_url is not None else effective.base_url).strip()
    api_key = (body.api_key.strip() if body and body.api_key and body.api_key.strip() else effective.api_key).strip()
    model_name = (body.model.strip() if body and body.model and body.model.strip() else effective.fast_model).strip()
    if not base_url or not api_key:
        raise ApiError(422, "llm_unconfigured", "请先填写 OpenAI 兼容 Base URL 与 API Key")
    if not (base_url.startswith("http://") or base_url.startswith("https://")):
        raise ApiError(422, "invalid_base_url", "Base URL 须以 http:// 或 https:// 开头")

    started = time.monotonic()
    try:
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
    except httpx.HTTPError:
        return {
            "ok": False,
            "model": model_name,
            "latency_ms": int((time.monotonic() - started) * 1000),
            "message": "无法连接到模型服务，请检查 Base URL 与网络连通性",
        }

    latency_ms = int((time.monotonic() - started) * 1000)
    if resp.status_code >= 400:
        return {
            "ok": False,
            "model": model_name,
            "latency_ms": latency_ms,
            "message": f"模型服务返回 HTTP {resp.status_code}，请核对 API Key 与模型名称",
        }
    return {
        "ok": True,
        "model": model_name,
        "latency_ms": latency_ms,
        "message": "连通测试成功",
    }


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
