"""Auth endpoints: session, one-time setup, login/logout, and optional OIDC SSO."""

from __future__ import annotations

import re
import secrets
import sqlite3
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from app.clock import Clock, parse_iso
from app.config import Settings
from app.core import oidc_client
from app.core.llm_config import resolve_llm_config
from app.core.security import hash_password, new_session_token, password_error, sha256_hex, verify_password
from app.deps import (
    LOCAL_ADMIN_USER,
    SESSION_COOKIE_NAME,
    client_ip,
    get_clock,
    get_db,
    get_settings,
    session_user,
    verify_cookie_csrf,
)
from app.errors import ApiError

router = APIRouter(prefix="/api/auth", tags=["auth"])

LOGIN_WINDOW_MINUTES = 15
LOGIN_MAX_FAILURES = 10


def _user_public(row: sqlite3.Row) -> dict:
    return {
        "id": int(row["id"]),
        "username": row["username"],
        "display_name": row["display_name"],
        "role": row["role"],
    }


def _issue_session(
    response: Response,
    db: sqlite3.Connection,
    settings: Settings,
    clock: Clock,
    request: Request,
    user_id: int,
) -> None:
    raw_token = new_session_token()
    now = clock.now_iso()
    expires_at = clock.after_days(settings.session_ttl_days)
    db.execute(
        "INSERT INTO sessions(token_hash, user_id, created_at, last_seen_at, expires_at, ip, user_agent) "
        "VALUES(?, ?, ?, ?, ?, ?, ?)",
        (
            sha256_hex(raw_token),
            user_id,
            now,
            now,
            expires_at,
            client_ip(request),
            (request.headers.get("user-agent") or "")[:300],
        ),
    )
    db.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (now, user_id))
    db.commit()
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=raw_token,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path=settings.cookie_path,
        max_age=settings.session_ttl_days * 86400,
    )


def ensure_headless_admin(db: sqlite3.Connection, settings: Settings, clock: Clock) -> bool:
    """Create the initial admin from environment variables if the DB has no users yet."""
    if settings.cowrite_auth_mode == "local":
        return False
    username = settings.cowrite_admin_user.strip().lower()
    raw_pw = settings.cowrite_admin_password.get_secret_value() if settings.cowrite_admin_password else ""
    if not username or not raw_pw:
        return False
    count = int(db.execute("SELECT COUNT(*) FROM users").fetchone()[0])
    if count > 0:
        return False
    err = password_error(raw_pw, username)
    if err:
        raise ValueError(f"COWRITE_ADMIN_PASSWORD invalid: {err[1]}")
    now = clock.now_iso()
    display_name = settings.cowrite_admin_display_name.strip() or username
    db.execute(
        "INSERT INTO users(username, display_name, password_hash, role, is_active, created_at, updated_at) "
        "VALUES(?, ?, ?, 'admin', 1, ?, ?)",
        (username, display_name, hash_password(raw_pw), now, now),
    )
    db.commit()
    return True


class SetupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=2, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    display_name: str = Field(default="管理员", min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=64)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=64)


@router.get("/session")
def get_session(
    request: Request,
    db: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_settings),
    clock: Clock = Depends(get_clock),
) -> dict:
    llm_cfg = resolve_llm_config(db, settings)
    if settings.cowrite_auth_mode == "local":
        return {
            "auth_mode": "local",
            "initialized": True,
            "authenticated": True,
            "user": {
                "id": LOCAL_ADMIN_USER.id,
                "username": LOCAL_ADMIN_USER.username,
                "display_name": LOCAL_ADMIN_USER.display_name,
                "role": LOCAL_ADMIN_USER.role,
            },
            "oidc_enabled": False,
            "oidc_auto_login": False,
            "oidc_button_label": settings.oidc_button_label.strip() or "使用 SSO 登录",
            "llm_configured": llm_cfg.configured,
        }
    user_count = int(db.execute("SELECT COUNT(*) FROM users").fetchone()[0])
    user = session_user(request, db, clock)
    return {
        "auth_mode": "password",
        "initialized": user_count > 0,
        "authenticated": user is not None,
        "user": (
            {
                "id": user.id,
                "username": user.username,
                "display_name": user.display_name,
                "role": user.role,
            }
            if user
            else None
        ),
        "oidc_enabled": oidc_client.is_oidc_configured(settings),
        "oidc_auto_login": oidc_client.is_oidc_auto_login_active(settings),
        "oidc_button_label": settings.oidc_button_label.strip() or "使用 SSO 登录",
        "llm_configured": llm_cfg.configured,
    }


@router.post("/setup", status_code=201)
def setup_admin(
    body: SetupRequest,
    request: Request,
    response: Response,
    db: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_settings),
    clock: Clock = Depends(get_clock),
) -> dict:
    if settings.cowrite_auth_mode == "local":
        raise ApiError(409, "local_mode_active", "当前为本机免登模式，无需初始化管理员")
    verify_cookie_csrf(request)
    username = body.username.strip().lower()
    err = password_error(body.password, username)
    if err:
        raise ApiError(422, *err)
    now = clock.now_iso()
    db.execute("BEGIN IMMEDIATE")
    try:
        existing = int(db.execute("SELECT COUNT(*) FROM users").fetchone()[0])
        if existing > 0:
            db.execute("ROLLBACK")
            raise ApiError(409, "already_initialized", "系统已完成初始化，请直接登录")
        cur = db.execute(
            "INSERT INTO users(username, display_name, password_hash, role, is_active, created_at, updated_at) "
            "VALUES(?, ?, ?, 'admin', 1, ?, ?)",
            (username, body.display_name.strip(), hash_password(body.password), now, now),
        )
        user_id = int(cur.lastrowid)
        db.commit()
    except ApiError:
        raise
    except Exception:
        db.rollback()
        raise
    _issue_session(response, db, settings, clock, request, user_id)
    row = db.execute("SELECT id, username, display_name, role FROM users WHERE id = ?", (user_id,)).fetchone()
    return {"user": _user_public(row)}


@router.post("/login")
def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_settings),
    clock: Clock = Depends(get_clock),
) -> dict:
    if settings.cowrite_auth_mode == "local":
        raise ApiError(409, "local_mode_active", "当前为本机免登模式，无需登录")
    verify_cookie_csrf(request)
    username = body.username.strip().lower()
    ip = client_ip(request)
    cutoff = clock.after_seconds(-LOGIN_WINDOW_MINUTES * 60)
    db.execute("DELETE FROM login_failures WHERE created_at < ?", (cutoff,))
    failures = int(
        db.execute(
            "SELECT COUNT(*) FROM login_failures WHERE (username = ? OR ip = ?) AND created_at >= ?",
            (username, ip, cutoff),
        ).fetchone()[0]
    )
    if failures >= LOGIN_MAX_FAILURES:
        db.commit()
        raise ApiError(429, "too_many_attempts", "登录失败次数过多，请 15 分钟后再试")

    row = db.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    pw_hash = row["password_hash"] if row else None
    valid = verify_password(pw_hash, body.password)
    if not valid or not row or not row["is_active"]:
        db.execute(
            "INSERT INTO login_failures(username, ip, created_at) VALUES(?, ?, ?)",
            (username, ip, clock.now_iso()),
        )
        db.commit()
        raise ApiError(401, "invalid_credentials", "用户名或密码不正确")

    db.execute("DELETE FROM login_failures WHERE username = ? AND ip = ?", (username, ip))
    _issue_session(response, db, settings, clock, request, int(row["id"]))
    return {"user": _user_public(row)}


@router.post("/logout", status_code=204)
def logout(
    request: Request,
    response: Response,
    db: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    verify_cookie_csrf(request)
    raw = request.cookies.get(SESSION_COOKIE_NAME)
    if raw:
        db.execute("DELETE FROM sessions WHERE token_hash = ?", (sha256_hex(raw),))
        db.commit()
    response.delete_cookie(key=SESSION_COOKIE_NAME, path=settings.cookie_path)
    return Response(status_code=204, headers=response.headers)


_SSO_ERROR_RE = re.compile(r"[^A-Za-z0-9_.-]")


def _oidc_error_redirect(settings: Settings, reason: str) -> RedirectResponse:
    cleaned = _SSO_ERROR_RE.sub("_", (reason or "").strip())[:64].strip("_.") or "sso_failed"
    login_url = f"{settings.base_path}/login"
    return RedirectResponse(
        f"{login_url}?{urlencode({'sso_error': cleaned})}",
        status_code=302,
        headers={"Cache-Control": "no-store"},
    )


def safe_next_path(raw: str | None, base_path: str) -> str:
    default = f"{base_path}/" if base_path else "/"
    if not raw or not raw.startswith("/") or raw.startswith("//") or "\\" in raw:
        return default
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        return default
    parsed = urlsplit(raw)
    if parsed.scheme or parsed.netloc:
        return default
    if ".." in parsed.path.split("/"):
        return default
    if not base_path:
        return raw
    if raw == "/" or raw == base_path:
        return f"{base_path}/"
    if raw.startswith(f"{base_path}/") or raw.startswith(f"{base_path}?"):
        return raw
    return f"{base_path}{raw}"


@router.get("/oidc/login")
async def oidc_login(
    next_path: str = Query(default="/", alias="next"),
    db: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_settings),
    clock: Clock = Depends(get_clock),
):
    if not oidc_client.is_oidc_configured(settings):
        raise ApiError(404, "oidc_disabled", "OIDC SSO 尚未开启")
    if not oidc_client.oidc_allowlist_configured(settings):
        raise ApiError(503, "oidc_allowlist_missing", "OIDC 白名单未配置，已拒绝登录")
    try:
        discovery = await oidc_client.fetch_discovery(settings)
    except ApiError as exc:
        return _oidc_error_redirect(settings, exc.code)
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(24)
    verifier, challenge = oidc_client.generate_pkce()
    now = clock.now_iso()
    expires = clock.after_seconds(600)
    db.execute("DELETE FROM oidc_states WHERE expires_at < ?", (now,))
    db.execute(
        "INSERT INTO oidc_states(state, nonce, code_verifier, next_path, expires_at, created_at) "
        "VALUES(?, ?, ?, ?, ?, ?)",
        (state, nonce, verifier, safe_next_path(next_path, settings.base_path), expires, now),
    )
    db.commit()
    url = oidc_client.build_authorize_url(settings, discovery, state=state, nonce=nonce, challenge=challenge)
    return RedirectResponse(url=url, status_code=302, headers={"Cache-Control": "no-store"})


@router.get("/oidc/callback")
async def oidc_callback(
    request: Request,
    code: str = Query(default=""),
    state: str = Query(default=""),
    error: str = Query(default=""),
    db: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_settings),
    clock: Clock = Depends(get_clock),
):
    if not oidc_client.is_oidc_configured(settings):
        raise ApiError(404, "oidc_disabled", "OIDC SSO 尚未开启")
    if error:
        return _oidc_error_redirect(settings, error)
    if not code or not state:
        return _oidc_error_redirect(settings, "oidc_invalid_callback")

    db.execute("BEGIN IMMEDIATE")
    row = db.execute("SELECT * FROM oidc_states WHERE state = ?", (state,)).fetchone()
    if row:
        db.execute("DELETE FROM oidc_states WHERE state = ?", (state,))
    db.commit()
    if not row or parse_iso(row["expires_at"]) <= clock.now():
        return _oidc_error_redirect(settings, "oidc_state_invalid")

    try:
        discovery = await oidc_client.fetch_discovery(settings)
        token_data = await oidc_client.exchange_code(settings, discovery, code=code, code_verifier=row["code_verifier"])
        jwks_uri = discovery.get("jwks_uri")
        if not jwks_uri:
            return _oidc_error_redirect(settings, "oidc_jwks_missing")
        jwks = await oidc_client.fetch_jwks(jwks_uri)
        claims = oidc_client.verify_id_token(
            token_data["id_token"],
            jwks=jwks,
            issuer=settings.oidc_issuer,
            audience=settings.oidc_client_id,
            expected_nonce=row["nonce"],
        )
    except ApiError as exc:
        return _oidc_error_redirect(settings, exc.code)

    sub = str(claims.get("sub") or "")
    email = str(claims.get("email") or "") or None
    if not oidc_client.is_claim_allowed(settings, sub=sub, email=email):
        return _oidc_error_redirect(settings, "oidc_forbidden")

    admin_row = db.execute("SELECT * FROM users WHERE role = 'admin' AND is_active = 1 ORDER BY id LIMIT 1").fetchone()
    if not admin_row:
        return _oidc_error_redirect(settings, "not_initialized")

    redirect = RedirectResponse(
        url=safe_next_path(row["next_path"], settings.base_path),
        status_code=302,
        headers={"Cache-Control": "no-store"},
    )
    _issue_session(redirect, db, settings, clock, request, int(admin_row["id"]))
    return redirect
