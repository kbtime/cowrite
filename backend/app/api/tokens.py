"""Agent token management endpoints (admin web only, SHA-256 hashed at rest)."""

from __future__ import annotations

import json
import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from app.clock import Clock
from app.core.security import new_agent_token, sha256_hex
from app.deps import CurrentUser, get_clock, get_db, require_admin_web
from app.errors import not_found

router = APIRouter(prefix="/api/tokens", tags=["tokens"])

Scope = Literal["docs:read", "docs:write"]


def _token_view(row: sqlite3.Row) -> dict:
    return {
        "id": int(row["id"]),
        "name": row["name"],
        "agent_name": row["agent_name"],
        "token_prefix": row["token_prefix"],
        "scopes": json.loads(row["scopes"]),
        "is_active": bool(row["is_active"]),
        "created_at": row["created_at"],
        "last_used_at": row["last_used_at"],
        "revoked_at": row["revoked_at"],
    }


class TokenCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    agent_name: str = Field(min_length=1, max_length=100)
    scopes: list[Scope] = Field(min_length=1, max_length=4)


class TokenPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_active: bool = Field(strict=True)


VALID_TOKEN_PAGE_SIZES = frozenset({10, 20, 50})


@router.get("")
def list_tokens(
    q: str = Query(default="", max_length=100),
    status: Literal["all", "active", "inactive"] = Query(default="all"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10),
    _: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
) -> dict:
    if page_size not in VALID_TOKEN_PAGE_SIZES:
        from app.errors import ApiError

        raise ApiError(422, "invalid_page_size", "每页条数仅支持 10、20 或 50")
    needle = q.strip().lower()
    where_sql = ""
    params: list[object] = []
    if needle:
        like = f"%{needle}%"
        where_sql = " WHERE (lower(name) LIKE ? OR lower(agent_name) LIKE ? OR lower(token_prefix) LIKE ?)"
        params = [like, like, like]

    count_rows = db.execute(f"SELECT is_active, COUNT(*) AS n FROM agent_tokens{where_sql} GROUP BY is_active", params)
    active_count = 0
    inactive_count = 0
    for r in count_rows:
        if r["is_active"]:
            active_count = int(r["n"])
        else:
            inactive_count = int(r["n"])
    all_count = active_count + inactive_count

    filtered_where = where_sql
    filtered_params = list(params)
    if status == "active":
        filtered_where = (filtered_where + " AND is_active = 1") if filtered_where else " WHERE is_active = 1"
        total = active_count
    elif status == "inactive":
        filtered_where = (filtered_where + " AND is_active = 0") if filtered_where else " WHERE is_active = 0"
        total = inactive_count
    else:
        total = all_count

    max_page = max(1, (total + page_size - 1) // page_size)
    effective_page = min(page, max_page)
    offset = (effective_page - 1) * page_size
    rows = db.execute(
        f"SELECT * FROM agent_tokens{filtered_where} ORDER BY id DESC LIMIT ? OFFSET ?",
        [*filtered_params, page_size, offset],
    ).fetchall()
    return {
        "items": [_token_view(r) for r in rows],
        "total": total,
        "page": effective_page,
        "page_size": page_size,
        "counts": {"all": all_count, "active": active_count, "inactive": inactive_count},
    }


@router.post("", status_code=201)
def create_token(
    body: TokenCreate,
    admin: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
    clock: Clock = Depends(get_clock),
) -> dict:
    plaintext = new_agent_token()
    prefix = plaintext[:10]
    dedup_scopes = list(dict.fromkeys(body.scopes))
    now = clock.now_iso()
    cur = db.execute(
        "INSERT INTO agent_tokens("
        "name, agent_name, token_prefix, token_hash, scopes, is_active, created_by, created_at"
        ") VALUES(?, ?, ?, ?, ?, 1, ?, ?)",
        (
            body.name.strip(),
            body.agent_name.strip(),
            prefix,
            sha256_hex(plaintext),
            json.dumps(dedup_scopes),
            admin.id if admin.id > 0 else None,
            now,
        ),
    )
    db.commit()
    row = db.execute("SELECT * FROM agent_tokens WHERE id = ?", (cur.lastrowid,)).fetchone()
    return {"token": _token_view(row), "plaintext": plaintext}


@router.patch("/{token_id}")
def patch_token(
    token_id: int,
    body: TokenPatch,
    _: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
    clock: Clock = Depends(get_clock),
) -> dict:
    existing = db.execute("SELECT id FROM agent_tokens WHERE id = ?", (token_id,)).fetchone()
    if not existing:
        raise not_found("Token 不存在")
    revoked_at = None if body.is_active else clock.now_iso()
    db.execute(
        "UPDATE agent_tokens SET is_active = ?, revoked_at = ? WHERE id = ?",
        (1 if body.is_active else 0, revoked_at, token_id),
    )
    db.commit()
    row = db.execute("SELECT * FROM agent_tokens WHERE id = ?", (token_id,)).fetchone()
    return _token_view(row)


@router.delete("/{token_id}", status_code=204)
def delete_token(
    token_id: int,
    _: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
) -> Response:
    cur = db.execute("DELETE FROM agent_tokens WHERE id = ?", (token_id,))
    if cur.rowcount == 0:
        raise not_found("Token 不存在")
    db.commit()
    return Response(status_code=204)
