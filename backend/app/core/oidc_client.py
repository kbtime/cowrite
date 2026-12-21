"""Optional OIDC Relying Party (Client) with PKCE, Discovery, JWKS verification, and fail-closed allowlist."""

from __future__ import annotations

import base64
import hashlib
import secrets
import time
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt

from app.config import Settings
from app.errors import ApiError

_DISCOVERY_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_JWKS_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CACHE_TTL_S = 300.0


def _csv_set(raw: str, *, lower: bool = False) -> set[str]:
    items = set()
    for part in (raw or "").split(","):
        cleaned = part.strip()
        if lower:
            cleaned = cleaned.lower()
        if cleaned:
            items.add(cleaned)
    return items


def effective_oidc_redirect_uri(settings: Settings) -> str:
    explicit = settings.oidc_redirect_uri.strip()
    if explicit:
        return explicit
    pub = settings.effective_public_base_url
    if pub:
        return f"{pub}/api/auth/oidc/callback"
    return ""


def is_oidc_configured(settings: Settings) -> bool:
    if settings.cowrite_auth_mode == "local":
        return False
    return bool(
        settings.oidc_enabled
        and settings.oidc_issuer.strip()
        and settings.oidc_client_id.strip()
        and effective_oidc_redirect_uri(settings)
    )


def oidc_allowlist_configured(settings: Settings) -> bool:
    return bool(_csv_set(settings.oidc_allowed_subs) or _csv_set(settings.oidc_allowed_emails, lower=True))


def is_oidc_auto_login_active(settings: Settings) -> bool:
    return bool(settings.oidc_auto_login and is_oidc_configured(settings) and oidc_allowlist_configured(settings))


def is_claim_allowed(settings: Settings, *, sub: str, email: str | None) -> bool:
    allowed_subs = _csv_set(settings.oidc_allowed_subs)
    allowed_emails = _csv_set(settings.oidc_allowed_emails, lower=True)
    # Fail-closed: refuse everyone when both allowlists are empty.
    if not allowed_subs and not allowed_emails:
        return False
    if sub and sub in allowed_subs:
        return True
    if email and email.strip().lower() in allowed_emails:
        return True
    return False


def generate_pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    return verifier, challenge


async def fetch_discovery(settings: Settings) -> dict[str, Any]:
    issuer = settings.oidc_issuer.strip().rstrip("/")
    now = time.monotonic()
    cached = _DISCOVERY_CACHE.get(issuer)
    if cached and cached[0] > now:
        return cached[1]
    url = f"{issuer}/.well-known/openid-configuration"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            doc = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ApiError(502, "oidc_discovery_failed", "无法获取 OIDC Discovery 配置") from exc
    if not isinstance(doc, dict) or not doc.get("authorization_endpoint") or not doc.get("token_endpoint"):
        raise ApiError(502, "oidc_discovery_invalid", "OIDC Discovery 配置缺少必要端点")
    _DISCOVERY_CACHE[issuer] = (now + _CACHE_TTL_S, doc)
    return doc


async def fetch_jwks(jwks_uri: str) -> dict[str, Any]:
    now = time.monotonic()
    cached = _JWKS_CACHE.get(jwks_uri)
    if cached and cached[0] > now:
        return cached[1]
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(jwks_uri)
            resp.raise_for_status()
            jwks = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ApiError(502, "oidc_jwks_failed", "无法获取 OIDC JWKS 公钥") from exc
    if not isinstance(jwks, dict) or not isinstance(jwks.get("keys"), list):
        raise ApiError(502, "oidc_jwks_invalid", "OIDC JWKS 格式无效")
    _JWKS_CACHE[jwks_uri] = (now + _CACHE_TTL_S, jwks)
    return jwks


def build_authorize_url(
    settings: Settings, discovery: dict[str, Any], *, state: str, nonce: str, challenge: str
) -> str:
    params = {
        "response_type": "code",
        "client_id": settings.oidc_client_id.strip(),
        "redirect_uri": effective_oidc_redirect_uri(settings),
        "scope": settings.oidc_scopes.strip() or "openid profile email",
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    sep = "&" if "?" in discovery["authorization_endpoint"] else "?"
    return f"{discovery['authorization_endpoint']}{sep}{urlencode(params)}"


async def exchange_code(settings: Settings, discovery: dict[str, Any], *, code: str, code_verifier: str) -> dict:
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": effective_oidc_redirect_uri(settings),
        "client_id": settings.oidc_client_id.strip(),
        "code_verifier": code_verifier,
    }
    if settings.oidc_client_secret and settings.oidc_client_secret.get_secret_value():
        data["client_secret"] = settings.oidc_client_secret.get_secret_value()
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(discovery["token_endpoint"], data=data)
            resp.raise_for_status()
            token_data = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ApiError(502, "oidc_token_failed", "OIDC 令牌换取失败") from exc
    if not isinstance(token_data, dict) or not token_data.get("id_token"):
        raise ApiError(502, "oidc_token_invalid", "OIDC 响应缺少 id_token")
    return token_data


def verify_id_token(
    id_token: str,
    *,
    jwks: dict[str, Any],
    issuer: str,
    audience: str,
    expected_nonce: str,
) -> dict[str, Any]:
    try:
        header = jwt.get_unverified_header(id_token)
    except jwt.PyJWTError as exc:
        raise ApiError(401, "oidc_id_token_invalid", "OIDC id_token 头解析失败") from exc
    kid = header.get("kid")
    alg = header.get("alg") or "RS256"
    if alg not in {"RS256", "RS384", "RS512", "ES256", "ES384", "ES512"}:
        raise ApiError(401, "oidc_id_token_alg", "不支持的 OIDC 签名算法")
    key_dict = None
    for candidate in jwks.get("keys", []):
        if not kid or candidate.get("kid") == kid:
            key_dict = candidate
            break
    if not key_dict:
        raise ApiError(401, "oidc_key_not_found", "未找到匹配的 OIDC 签名公钥")
    try:
        public_key = jwt.PyJWK.from_dict(key_dict).key
        claims = jwt.decode(
            id_token,
            public_key,
            algorithms=[alg],
            audience=audience,
            issuer=issuer.rstrip("/"),
            options={"require": ["exp", "sub", "iss", "aud"]},
        )
    except jwt.PyJWTError as exc:
        raise ApiError(401, "oidc_id_token_verify_failed", "OIDC id_token 验签失败") from exc
    if claims.get("nonce") != expected_nonce:
        raise ApiError(401, "oidc_nonce_mismatch", "OIDC nonce 校验失败")
    return claims


def clear_caches() -> None:
    _DISCOVERY_CACHE.clear()
    _JWKS_CACHE.clear()
