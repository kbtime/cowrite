"""FastAPI dependencies for DB connections, cookie sessions, local mode, and dual Bearer/Cookie auth."""

from __future__ import annotations

import hmac
import json
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

from fastapi import Depends, Request

from app.clock import Clock, parse_iso
from app.config import Settings, parse_loopback_host_header
from app.core.security import has_scope, sha256_hex
from app.db import sqlite
from app.errors import ApiError

SESSION_COOKIE_NAME = "cowrite_session"
CSRF_HEADER_NAME = "x-requested-with"
CSRF_HEADER_VALUE = "cowrite"
CLIENT_HEADER_NAME = "x-cowrite-client"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


@dataclass(frozen=True)
class CurrentUser:
    id: int
    username: str
    display_name: str
    role: str


LOCAL_ADMIN_USER = CurrentUser(id=0, username="local", display_name="本机用户", role="admin")


@dataclass(frozen=True)
class AgentTokenInfo:
    id: int
    name: str
    agent_name: str
    scopes: frozenset[str]


@dataclass(frozen=True)
class ActorContext:
    role: Literal["bot", "admin"]
    token_id: int | None = None
    token_name: str = ""
    token_agent_name: str = ""
    user: CurrentUser | None = None


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_clock(request: Request) -> Clock:
    return request.app.state.clock


def get_db(settings: Settings = Depends(get_settings)) -> Iterator[sqlite3.Connection]:
    conn = sqlite.connect(settings.resolved_db_path)
    try:
        yield conn
    finally:
        conn.close()


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "").strip()
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    return request.client.host if request.client else "unknown"


def _has_forbidden_uri_chars(value: str) -> bool:
    return any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _same_origin_header(request: Request, *, trust_forwarded: bool = True) -> bool:
    origin = request.headers.get("origin") or request.headers.get("referer")
    if not origin:
        return False
    parsed = urlsplit(origin)
    if not parsed.netloc:
        return False
    host = (request.headers.get("x-forwarded-host") if trust_forwarded else None) or request.headers.get("host") or ""
    return bool(host and parsed.netloc.lower() == host.split(",")[0].strip().lower())


def local_mode_guard_error(request: Request) -> tuple[str, str] | None:
    """Strict loopback Host + cross-site write guard for COWRITE_AUTH_MODE=local."""
    hosts = request.headers.getlist("host")
    if len(hosts) != 1:
        return "forbidden_host", "本机模式仅允许通过回环地址访问"
    normalized_host = parse_loopback_host_header(hosts[0])
    if normalized_host is None:
        return "forbidden_host", "本机模式仅允许通过回环地址（127.0.0.1 / localhost / [::1]）访问"

    if request.method in SAFE_METHODS:
        return None

    sfs_values = request.headers.getlist("sec-fetch-site")
    if sfs_values:
        if len(sfs_values) != 1 or sfs_values[0].strip().lower() not in {"same-origin", "none"}:
            return "csrf_failed", "已拦截跨站写请求（Sec-Fetch-Site 校验未通过）"

    origins = request.headers.getlist("origin")
    if origins:
        if len(origins) != 1:
            return "csrf_failed", "已拦截跨站写请求（Origin 校验未通过）"
        origin = origins[0]
        if not origin or origin.lower() == "null" or _has_forbidden_uri_chars(origin):
            return "csrf_failed", "已拦截跨站写请求（Origin 校验未通过）"
        parsed = urlsplit(origin)
        if (
            parsed.scheme.lower() not in {"http", "https"}
            or parsed.path != ""
            or parsed.query != ""
            or parsed.fragment != ""
            or parsed.username is not None
            or parsed.password is not None
            or parse_loopback_host_header(parsed.netloc) != normalized_host
        ):
            return "csrf_failed", "已拦截跨站写请求（Origin 校验未通过）"
        return None

    referers = request.headers.getlist("referer")
    if referers:
        if len(referers) != 1:
            return "csrf_failed", "已拦截跨站写请求（Referer 校验未通过）"
        referer = referers[0]
        if not referer or _has_forbidden_uri_chars(referer):
            return "csrf_failed", "已拦截跨站写请求（Referer 校验未通过）"
        parsed = urlsplit(referer)
        if (
            parsed.scheme.lower() not in {"http", "https"}
            or parsed.username is not None
            or parsed.password is not None
            or parse_loopback_host_header(parsed.netloc) != normalized_host
        ):
            return "csrf_failed", "已拦截跨站写请求（Referer 校验未通过）"
    return None


def verify_cookie_csrf(request: Request) -> None:
    if request.method in SAFE_METHODS:
        return
    is_local = getattr(request.app.state.settings, "cowrite_auth_mode", "password") == "local"
    header = (request.headers.get(CSRF_HEADER_NAME) or "").strip().lower()
    if hmac.compare_digest(header, CSRF_HEADER_VALUE):
        return
    if _same_origin_header(request, trust_forwarded=not is_local):
        return
    raise ApiError(403, "csrf_failed", "请求校验未通过，请刷新页面后重试")


def session_user(request: Request, db: sqlite3.Connection, clock: Clock) -> CurrentUser | None:
    raw = request.cookies.get(SESSION_COOKIE_NAME)
    if not raw:
        return None
    token_hash = sha256_hex(raw)
    row = db.execute(
        "SELECT s.id AS sid, s.expires_at, u.id, u.username, u.display_name, u.role, u.is_active "
        "FROM sessions s JOIN users u ON u.id = s.user_id "
        "WHERE s.token_hash = ?",
        (token_hash,),
    ).fetchone()
    if not row or not row["is_active"]:
        return None
    if parse_iso(row["expires_at"]) <= clock.now():
        db.execute("DELETE FROM sessions WHERE id = ?", (row["sid"],))
        db.commit()
        return None
    db.execute("UPDATE sessions SET last_seen_at = ? WHERE id = ?", (clock.now_iso(), row["sid"]))
    db.commit()
    return CurrentUser(
        id=int(row["id"]),
        username=row["username"],
        display_name=row["display_name"],
        role=row["role"],
    )


def require_admin_web(
    request: Request,
    db: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_settings),
    clock: Clock = Depends(get_clock),
) -> CurrentUser:
    # Explicitly reject Bot Bearer tokens on admin-only web routes (even in local mode).
    if request.headers.get("authorization") is not None:
        resolve_agent_token(db, request.headers.get("authorization", ""))
        raise ApiError(403, "forbidden", "该操作仅限管理员网页端执行，Agent Token 无权操作")
    if settings.cowrite_auth_mode == "local":
        verify_cookie_csrf(request)
        return LOCAL_ADMIN_USER
    user = session_user(request, db, clock)
    if user is None:
        raise ApiError(401, "unauthorized", "请先登录")
    if user.role != "admin":
        raise ApiError(403, "forbidden", "仅管理员可执行此操作")
    verify_cookie_csrf(request)
    return user


def resolve_agent_token(db: sqlite3.Connection, auth_header: str) -> AgentTokenInfo:
    parts = auth_header.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise ApiError(401, "invalid_token", "认证头格式须为 Authorization: Bearer <token>")
    raw = parts[1].strip()
    token_hash = sha256_hex(raw)
    row = db.execute(
        "SELECT id, name, agent_name, scopes, is_active FROM agent_tokens WHERE token_hash = ?",
        (token_hash,),
    ).fetchone()
    if not row or not row["is_active"]:
        raise ApiError(401, "invalid_token", "Agent Token 无效或已吊销")
    try:
        scopes_raw = json.loads(row["scopes"])
        scopes = frozenset(str(s) for s in scopes_raw if isinstance(s, str))
    except ValueError as exc:
        raise ApiError(401, "invalid_token", "Token 权限配置异常") from exc
    return AgentTokenInfo(id=int(row["id"]), name=row["name"], agent_name=row["agent_name"], scopes=scopes)


def touch_agent_token(db: sqlite3.Connection, token_id: int, clock: Clock) -> None:
    db.execute("UPDATE agent_tokens SET last_used_at = ? WHERE id = ?", (clock.now_iso(), token_id))
    db.commit()


def dual_actor_context(required_scope: str):
    def actor(
        request: Request,
        db: sqlite3.Connection = Depends(get_db),
        settings: Settings = Depends(get_settings),
        clock: Clock = Depends(get_clock),
    ) -> ActorContext:
        header = request.headers.get("authorization")
        if header is not None:
            token = resolve_agent_token(db, header)
            if not has_scope(token.scopes, required_scope):
                raise ApiError(403, "forbidden", f"Token 缺少所需权限 ({required_scope})")
            touch_agent_token(db, token.id, clock)
            return ActorContext(
                role="bot",
                token_id=token.id,
                token_name=token.name,
                token_agent_name=token.agent_name,
            )
        if settings.cowrite_auth_mode == "local":
            verify_cookie_csrf(request)
            if (request.headers.get(CLIENT_HEADER_NAME) or "").strip().lower() == "cli":
                return ActorContext(role="bot")
            return ActorContext(role="admin", user=LOCAL_ADMIN_USER)
        user = session_user(request, db, clock)
        if user is None:
            raise ApiError(401, "unauthorized", "请先登录")
        if user.role != "admin":
            raise ApiError(403, "forbidden", "仅管理员可执行此操作")
        verify_cookie_csrf(request)
        return ActorContext(role="admin", user=user)

    return actor


def dual_actor(required_scope: str):
    actor_ctx = dual_actor_context(required_scope)

    def actor(ctx: ActorContext = Depends(actor_ctx)) -> str:
        return ctx.role

    return actor
