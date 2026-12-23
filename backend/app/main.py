"""CoWrite FastAPI application factory with single-image runtime BASE_PATH support."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlencode

from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.api import auth, docs, handoffs, tokens
from app.api import settings as settings_api
from app.api.auth import ensure_headless_admin
from app.clock import Clock
from app.config import Settings
from app.core import oidc_client
from app.db import sqlite
from app.deps import local_mode_guard_error, session_user
from app.errors import ApiError

BASE_PLACEHOLDER = "/__COWRITE_BASE__/"


def _render_index_html(dist_dir: Path, settings: Settings) -> str:
    index_path = dist_dir / "index.html"
    if not index_path.is_file():
        return (
            "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'><title>CoWrite</title></head>"
            "<body><p>Frontend build not found. Run <code>npm run build</code> in <code>frontend/</code>.</p>"
            "</body></html>"
        )
    html = index_path.read_text(encoding="utf-8")
    base_prefix = f"{settings.base_path}/" if settings.base_path else "/"
    html = html.replace(BASE_PLACEHOLDER, base_prefix)
    runtime_cfg = {
        "basePath": settings.base_path,
        "publicBaseUrl": settings.effective_public_base_url,
        "authMode": settings.cowrite_auth_mode,
        "oidcEnabled": oidc_client.is_oidc_configured(settings),
        "oidcAutoLogin": oidc_client.is_oidc_auto_login_active(settings),
        "version": __version__,
    }
    serialized = json.dumps(runtime_cfg, ensure_ascii=False).replace("</", "<\\/")
    snippet = f"<script>window.__COWRITE_CONFIG__={serialized};</script>"
    if "</head>" in html:
        return html.replace("</head>", snippet + "</head>", 1)
    return snippet + html


def _maybe_oidc_auto_login(request: Request, settings: Settings, clock: Clock) -> RedirectResponse | None:
    if settings.cowrite_auth_mode == "local":
        return None
    if not oidc_client.is_oidc_auto_login_active(settings):
        return None
    if (
        request.query_params.get("local") == "1"
        or request.query_params.get("logged_out") == "1"
        or request.query_params.get("sso_error")
    ):
        return None
    conn = sqlite.connect(settings.resolved_db_path)
    try:
        user_count = int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])
        if user_count == 0:
            return None
        if session_user(request, conn, clock) is not None:
            return None
    finally:
        conn.close()
    raw_target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    safe_next = auth.safe_next_path(raw_target, settings.base_path)
    login_url = f"{settings.effective_api_base_path}/auth/oidc/login?{urlencode({'next': safe_next})}"
    return RedirectResponse(url=login_url, status_code=302, headers={"Cache-Control": "no-store"})


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or Settings()
    cfg.validate_runtime_security()
    clock = Clock()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        sqlite.init(cfg.resolved_db_path, clock)
        conn = sqlite.connect(cfg.resolved_db_path)
        try:
            ensure_headless_admin(conn, cfg, clock)
        finally:
            conn.close()
        yield

    app = FastAPI(title="CoWrite", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.settings = cfg
    app.state.clock = clock

    @app.middleware("http")
    async def handoff_no_store(request: Request, call_next):
        response = await call_next(request)
        if "handoffs" in request.url.path.split("/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    if cfg.cowrite_auth_mode == "local":

        @app.middleware("http")
        async def enforce_local_security(request: Request, call_next):
            err = local_mode_guard_error(request)
            if err is not None:
                return JSONResponse(status_code=403, content={"error": err[0], "message": err[1]})
            return await call_next(request)

    @app.exception_handler(ApiError)
    async def handle_api_error(_: Request, exc: ApiError):
        payload = {"error": exc.code, "message": exc.message}
        if exc.extra:
            payload.update(exc.extra)
        return JSONResponse(status_code=exc.status, content=payload)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_: Request, exc: RequestValidationError):
        msg = "请求参数格式不正确"
        errs = exc.errors()
        if errs:
            first = errs[0].get("msg")
            if isinstance(first, str) and first:
                msg = first
        return JSONResponse(status_code=422, content={"error": "validation_error", "message": msg})

    @app.get("/api/healthz")
    def healthz():
        return {"status": "ok", "version": __version__}

    bp = cfg.base_path
    if bp:
        sub_health = APIRouter()

        @sub_health.get(f"{bp}/api/healthz")
        def sub_healthz():
            return {"status": "ok", "version": __version__}

        app.include_router(sub_health)

    for sub_router in (auth.router, settings_api.router, tokens.router, handoffs.router, docs.router):
        app.include_router(sub_router, prefix=bp)

    dist_dir = cfg.resolved_frontend_dist
    assets_dir = dist_dir / "assets"
    if assets_dir.is_dir():
        app.mount(f"{bp}/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.api_route(
        f"{bp}/api/{{rest:path}}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
        include_in_schema=False,
    )
    def api_not_found(rest: str):
        return JSONResponse(status_code=404, content={"error": "not_found", "message": f"接口不存在: {rest}"})

    if bp:

        @app.api_route(
            "/api/{rest:path}",
            methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
            include_in_schema=False,
        )
        def root_api_not_found(rest: str):
            return JSONResponse(status_code=404, content={"error": "not_found", "message": f"接口不存在: {rest}"})

        @app.get("/", include_in_schema=False)
        def root_redirect():
            return RedirectResponse(url=f"{bp}/", status_code=302)

        @app.get(bp, include_in_schema=False)
        def base_no_slash(request: Request):
            auto = _maybe_oidc_auto_login(request, cfg, clock)
            if auto is not None:
                return auto
            return HTMLResponse(
                content=_render_index_html(dist_dir, cfg),
                headers={"Cache-Control": "no-store"},
            )

    @app.get(f"{bp}/", include_in_schema=False)
    def spa_index(request: Request):
        auto = _maybe_oidc_auto_login(request, cfg, clock)
        if auto is not None:
            return auto
        return HTMLResponse(
            content=_render_index_html(dist_dir, cfg),
            headers={"Cache-Control": "no-store"},
        )

    @app.get(f"{bp}/{{full_path:path}}", include_in_schema=False)
    def spa_fallback(full_path: str, request: Request):
        if full_path.startswith("api/") or full_path == "api":
            return JSONResponse(status_code=404, content={"error": "not_found", "message": "接口不存在"})
        if full_path.startswith("assets/"):
            return JSONResponse(status_code=404, content={"error": "not_found", "message": "静态资源不存在"})
        if full_path.strip("/") not in {"login", "setup"}:
            auto = _maybe_oidc_auto_login(request, cfg, clock)
            if auto is not None:
                return auto
        return HTMLResponse(
            content=_render_index_html(dist_dir, cfg),
            headers={"Cache-Control": "no-store"},
        )

    return app


app = create_app()
