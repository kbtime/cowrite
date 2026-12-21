"""Tests for local mode, fail-closed loopback guard, setup, login, logout, rate limits, headless init, and OIDC."""

from __future__ import annotations

import base64
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app import cli_server
from app.config import Settings
from app.core import oidc_client
from app.core.security import verify_password


def test_local_mode_loopback_guard_and_passwordless_flow(make_client) -> None:
    # Fail-closed when binding non-loopback host in local mode
    with pytest.raises(ValueError, match="仅允许绑定本机回环地址"):
        Settings(cowrite_auth_mode="local", host="0.0.0.0")
    with pytest.raises(ValueError, match="仅允许绑定本机回环地址"):
        Settings(cowrite_auth_mode="local", host="192.168.1.20")

    # Loopback hosts succeed
    for loopback in ("127.0.0.1", "localhost", "::1"):
        cfg = Settings(cowrite_auth_mode="local", host=loopback)
        assert cfg.cowrite_auth_mode == "local"

    # CLI server rejects 0.0.0.0 with exit code 2 in local mode
    rc = cli_server.main(["--host", "0.0.0.0", "--auth-mode", "local"])
    assert rc == 2

    client = make_client(cowrite_auth_mode="local", host="127.0.0.1")
    sess = client.get("/api/auth/session").json()
    assert sess["auth_mode"] == "local"
    assert sess["initialized"] is True
    assert sess["authenticated"] is True
    assert sess["oidc_enabled"] is False
    assert sess["oidc_auto_login"] is False
    assert sess["user"]["username"] == "local"

    # setup / login return 409 local_mode_active
    headers = {"X-Requested-With": "cowrite"}
    assert (
        client.post(
            "/api/auth/setup", json={"username": "admin", "password": "Password123"}, headers=headers
        ).status_code
        == 409
    )
    assert (
        client.post(
            "/api/auth/login", json={"username": "admin", "password": "Password123"}, headers=headers
        ).status_code
        == 409
    )

    # Anonymous CLI push works in local mode and marks bot_push / pending_review
    pushed = client.post(
        "/api/docs",
        json={"title": "Local CLI Doc", "content_md": "本机模式无 Token 推送测试正文。"},
        headers={"X-Requested-With": "cowrite", "X-Cowrite-Client": "cli"},
    )
    assert pushed.status_code == 201
    assert pushed.json()["source_type"] == "bot_push"
    assert pushed.json()["status"] == "pending_review"

    # Missing CSRF rejected on mutating request in local mode
    nocsrf = client.post("/api/docs", json={"title": "Bad", "content_md": "x"})
    assert nocsrf.status_code == 403

    # Valid Bearer token still works; invalid Bearer token is rejected; Agent token cannot touch admin routes
    tok_res = client.post(
        "/api/tokens",
        json={"name": "LocalBot", "agent_name": "local-bot", "scopes": ["docs:read", "docs:write"]},
        headers=headers,
    )
    assert tok_res.status_code == 201
    bot_headers = {"Authorization": f"Bearer {tok_res.json()['plaintext']}"}
    assert client.get("/api/docs", headers=bot_headers).status_code == 200
    assert client.get("/api/docs", headers={"Authorization": "Bearer cw_invalid"}).status_code == 401
    assert client.get("/api/settings/llm", headers=bot_headers).status_code == 403
    assert client.get("/api/tokens", headers=bot_headers).status_code == 403
    assert client.post("/api/folders", json={"name": "No"}, headers=bot_headers).status_code == 403


def test_local_mode_dns_rebinding_and_csrf_guards(make_client) -> None:
    client = make_client(cowrite_auth_mode="local", host="127.0.0.1")

    # 1. Non-loopback Host headers (including testserver!) are blocked for GET and POST
    for bad_host in ("evil.com:8092", "127.0.0.1.evil.com:8092", "localhost.:8092", "testserver", "127.0.0.1:99999"):
        r_docs = client.get("/api/docs", headers={"Host": bad_host})
        assert r_docs.status_code == 403, f"expected 403 for Host={bad_host}"
        assert r_docs.json()["error"] == "forbidden_host"

    r_health = client.get("/api/healthz", headers={"Host": "evil.com:8092"})
    assert r_health.status_code == 403
    assert r_health.json()["error"] == "forbidden_host"

    r_root = client.get("/", headers={"Host": "evil.com:8092"})
    assert r_root.status_code == 403
    assert r_root.json()["error"] == "forbidden_host"

    r_post_host = client.post(
        "/api/docs",
        json={"title": "Rebind", "content_md": "blocked"},
        headers={"Host": "evil.com:8092", "X-Requested-With": "cowrite"},
    )
    assert r_post_host.status_code == 403
    assert r_post_host.json()["error"] == "forbidden_host"

    # 2. Valid loopback Host headers succeed on GET
    for good_host in ("127.0.0.1:8092", "localhost:8092", "[::1]:8092", "127.0.0.1"):
        r_ok = client.get("/api/docs", headers={"Host": good_host})
        assert r_ok.status_code == 200, f"expected 200 for Host={good_host}"

    # 3. Cross-site Origin / Sec-Fetch-Site / Referer are blocked even with X-Requested-With
    for bad_headers in (
        {"Origin": "https://evil.com", "X-Requested-With": "cowrite"},
        {"Origin": "http://evil.com:8092", "X-Requested-With": "cowrite"},
        {"Origin": "http://localhost:8092", "X-Requested-With": "cowrite"},
        {"Origin": "null", "X-Requested-With": "cowrite"},
        {"Origin": "http://127.0.0.1:8092/extra", "X-Requested-With": "cowrite"},
        {"Sec-Fetch-Site": "cross-site", "X-Requested-With": "cowrite"},
        {"Sec-Fetch-Site": "same-site", "X-Requested-With": "cowrite"},
        {"Referer": "https://evil.com/attack", "X-Requested-With": "cowrite"},
        {"Referer": "http://localhost:8092/doc/1", "X-Requested-With": "cowrite"},
    ):
        resp = client.post("/api/docs", json={"title": "CSRF", "content_md": "blocked"}, headers=bad_headers)
        assert resp.status_code == 403, f"expected 403 for {bad_headers}"
        assert resp.json()["error"] == "csrf_failed"

    # 4. Same-origin browser requests succeed
    r_browser = client.post(
        "/api/docs",
        json={"title": "Browser Doc", "content_md": "ok"},
        headers={
            "Host": "127.0.0.1:8092",
            "Origin": "http://127.0.0.1:8092",
            "Sec-Fetch-Site": "same-origin",
            "X-Requested-With": "cowrite",
        },
    )
    assert r_browser.status_code == 201
    assert r_browser.json()["source_type"] == "manual"

    # 5. Same-origin Referer + Sec-Fetch-Site: none succeeds
    r_referer = client.post(
        "/api/docs",
        json={"title": "Referer Doc", "content_md": "ok"},
        headers={
            "Host": "127.0.0.1:8092",
            "Referer": "http://127.0.0.1:8092/doc/doc_1",
            "Sec-Fetch-Site": "none",
            "X-Requested-With": "cowrite",
        },
    )
    assert r_referer.status_code == 201

    # 6. Anonymous local CLI (no Origin / Referer / Sec-Fetch-Site) continues to work
    r_cli = client.post(
        "/api/docs",
        json={"title": "CLI Doc", "content_md": "ok"},
        headers={"Host": "127.0.0.1:8092", "X-Requested-With": "cowrite", "X-Cowrite-Client": "cli"},
    )
    assert r_cli.status_code == 201
    assert r_cli.json()["source_type"] == "bot_push"


def test_setup_once_login_logout_and_csrf(make_client) -> None:
    client = make_client(cowrite_auth_mode="password")
    sess = client.get("/api/auth/session").json()
    assert sess["auth_mode"] == "password"
    assert sess["initialized"] is False
    assert sess["authenticated"] is False
    assert sess["oidc_enabled"] is False
    assert set(sess.keys()) == {
        "auth_mode",
        "initialized",
        "authenticated",
        "user",
        "oidc_enabled",
        "oidc_auto_login",
        "oidc_button_label",
        "llm_configured",
    }

    # Weak password rejected
    bad = client.post(
        "/api/auth/setup",
        json={"username": "admin", "password": "short"},
        headers={"X-Requested-With": "cowrite"},
    )
    assert bad.status_code == 422

    # Missing CSRF rejected
    nocsrf = client.post("/api/auth/setup", json={"username": "admin", "password": "Password123"})
    assert nocsrf.status_code == 403

    ok = client.post(
        "/api/auth/setup",
        json={"username": "admin", "display_name": "Owner", "password": "Password123"},
        headers={"X-Requested-With": "cowrite"},
    )
    assert ok.status_code == 201
    assert ok.json()["user"]["username"] == "admin"

    # Second setup fails with 409
    again = client.post(
        "/api/auth/setup",
        json={"username": "other", "password": "Password456"},
        headers={"X-Requested-With": "cowrite"},
    )
    assert again.status_code == 409
    assert again.json()["error"] == "already_initialized"

    # Authenticated session
    sess = client.get("/api/auth/session").json()
    assert sess["initialized"] is True
    assert sess["authenticated"] is True

    # Logout & re-login
    out = client.post("/api/auth/logout", headers={"X-Requested-With": "cowrite"})
    assert out.status_code == 204
    assert client.get("/api/auth/session").json()["authenticated"] is False

    wrong = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "WrongPassword9"},
        headers={"X-Requested-With": "cowrite"},
    )
    assert wrong.status_code == 401

    login = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "Password123"},
        headers={"X-Requested-With": "cowrite"},
    )
    assert login.status_code == 200
    assert client.get("/api/auth/session").json()["authenticated"] is True


def test_login_rate_limit(make_client) -> None:
    client = make_client(cowrite_auth_mode="password")
    client.post(
        "/api/auth/setup",
        json={"username": "admin", "password": "Password123"},
        headers={"X-Requested-With": "cowrite"},
    )
    client.post("/api/auth/logout", headers={"X-Requested-With": "cowrite"})
    for _ in range(10):
        r = client.post(
            "/api/auth/login",
            json={"username": "admin", "password": "BadPassword1"},
            headers={"X-Requested-With": "cowrite"},
        )
        assert r.status_code == 401
    blocked = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "Password123"},
        headers={"X-Requested-With": "cowrite"},
    )
    assert blocked.status_code == 429


def test_headless_admin_init_and_scrypt_guard(make_client) -> None:
    client = make_client(
        cowrite_auth_mode="password", cowrite_admin_user="boss", cowrite_admin_password="BossPassword99"
    )
    sess = client.get("/api/auth/session").json()
    assert sess["initialized"] is True
    assert sess["authenticated"] is False
    resp = client.post(
        "/api/auth/login",
        json={"username": "boss", "password": "BossPassword99"},
        headers={"X-Requested-With": "cowrite"},
    )
    assert resp.status_code == 200
    assert verify_password(None, "anything") is False


def test_oidc_fail_closed_and_id_token_verification(make_client) -> None:
    client = make_client(
        cowrite_auth_mode="password",
        oidc_enabled=True,
        oidc_issuer="https://idp.example.test",
        oidc_client_id="cowrite",
        oidc_redirect_uri="http://testserver/api/auth/oidc/callback",
    )
    r = client.get("/api/auth/oidc/login", follow_redirects=False)
    assert r.status_code == 503

    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub_nums = priv.public_key().public_numbers()

    def b64u(val: int) -> str:
        length = max(1, (val.bit_length() + 7) // 8)
        return base64.urlsafe_b64encode(val.to_bytes(length, "big")).rstrip(b"=").decode("ascii")

    jwks = {
        "keys": [
            {"kty": "RSA", "use": "sig", "alg": "RS256", "kid": "k1", "n": b64u(pub_nums.n), "e": b64u(pub_nums.e)}
        ]
    }
    token = jwt.encode(
        {
            "iss": "https://idp.example.test",
            "aud": "cowrite",
            "sub": "user-1",
            "email": "owner@example.test",
            "nonce": "n-123",
            "exp": int(time.time()) + 300,
        },
        priv,
        algorithm="RS256",
        headers={"kid": "k1"},
    )
    claims = oidc_client.verify_id_token(
        token,
        jwks=jwks,
        issuer="https://idp.example.test",
        audience="cowrite",
        expected_nonce="n-123",
    )
    assert claims["sub"] == "user-1"

    empty_settings = Settings(oidc_enabled=True)
    assert oidc_client.is_claim_allowed(empty_settings, sub="user-1", email="owner@example.test") is False
    allowed_settings = Settings(oidc_enabled=True, oidc_allowed_emails="owner@example.test")
    assert oidc_client.is_claim_allowed(allowed_settings, sub="other", email="Owner@example.test") is True
    assert oidc_client.is_claim_allowed(allowed_settings, sub="other", email="stranger@example.test") is False


def test_oidc_auto_login_subpath_guards_and_full_callback_roundtrip(make_client, monkeypatch) -> None:
    from urllib.parse import parse_qs, urlsplit

    base_kw = dict(
        cowrite_auth_mode="password",
        base_path="/cowrite",
        public_base_url="https://docs.example.test/cowrite",
        oidc_enabled=True,
        oidc_auto_login=True,
        oidc_issuer="https://idp.example.test/api/oidc",
        oidc_client_id="cowrite",
        oidc_client_secret="secret-value",
        oidc_allowed_emails="owner@example.test",
    )

    assert (
        oidc_client.effective_oidc_redirect_uri(Settings(**base_kw))
        == "https://docs.example.test/cowrite/api/auth/oidc/callback"
    )

    client = make_client(**base_kw)
    assert client.get("/cowrite", follow_redirects=False).status_code == 200
    assert client.get("/cowrite/", follow_redirects=False).status_code == 200

    client.post(
        "/cowrite/api/auth/setup",
        json={"username": "admin", "password": "Password123"},
        headers={"X-Requested-With": "cowrite"},
    )
    client.post("/cowrite/api/auth/logout", headers={"X-Requested-With": "cowrite"})

    r_root = client.get("/cowrite", follow_redirects=False)
    assert r_root.status_code == 302
    assert r_root.headers["cache-control"] == "no-store"
    assert r_root.headers["location"] == "/cowrite/api/auth/oidc/login?next=%2Fcowrite%2F"

    r_deep = client.get("/cowrite/doc/doc_abc123?tab=rev", follow_redirects=False)
    assert r_deep.status_code == 302
    assert r_deep.headers["location"] == "/cowrite/api/auth/oidc/login?next=%2Fcowrite%2Fdoc%2Fdoc_abc123%3Ftab%3Drev"

    for bypass in (
        "/cowrite/login?local=1",
        "/cowrite/login?sso_error=access_denied",
        "/cowrite/login?logged_out=1",
        "/cowrite/?local=1",
        "/cowrite/?logged_out=1",
    ):
        resp = client.get(bypass, follow_redirects=False)
        assert resp.status_code == 200, f"expected 200 for {bypass}, got {resp.status_code}"

    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub_nums = priv.public_key().public_numbers()

    def b64u(val: int) -> str:
        length = max(1, (val.bit_length() + 7) // 8)
        return base64.urlsafe_b64encode(val.to_bytes(length, "big")).rstrip(b"=").decode("ascii")

    jwks = {
        "keys": [
            {"kty": "RSA", "use": "sig", "alg": "RS256", "kid": "k1", "n": b64u(pub_nums.n), "e": b64u(pub_nums.e)}
        ]
    }
    discovery = {
        "issuer": "https://idp.example.test/api/oidc",
        "authorization_endpoint": "https://idp.example.test/api/oidc/authorize",
        "token_endpoint": "https://idp.example.test/api/oidc/token",
        "jwks_uri": "https://idp.example.test/api/oidc/jwks.json",
    }
    captured: dict[str, str] = {}

    async def fake_discovery(_settings):
        return discovery

    async def fake_jwks(_uri):
        return jwks

    async def fake_exchange(settings, disc, *, code, code_verifier):
        captured["redirect_uri"] = oidc_client.effective_oidc_redirect_uri(settings)
        captured["code"] = code
        captured["code_verifier"] = code_verifier
        id_token = jwt.encode(
            {
                "iss": "https://idp.example.test/api/oidc",
                "aud": "cowrite",
                "sub": "idp:1",
                "email": "owner@example.test",
                "nonce": captured["nonce"],
                "exp": int(time.time()) + 300,
            },
            priv,
            algorithm="RS256",
            headers={"kid": "k1"},
        )
        return {"id_token": id_token, "access_token": "tok-1"}

    monkeypatch.setattr(oidc_client, "fetch_discovery", fake_discovery)
    monkeypatch.setattr(oidc_client, "fetch_jwks", fake_jwks)
    monkeypatch.setattr(oidc_client, "exchange_code", fake_exchange)

    for requested_next, expected_dest in (
        ("/", "/cowrite/"),
        ("/doc/doc_abc123", "/cowrite/doc/doc_abc123"),
        ("/cowrite/doc/doc_xyz?tab=1", "/cowrite/doc/doc_xyz?tab=1"),
    ):
        login_resp = client.get("/cowrite/api/auth/oidc/login", params={"next": requested_next}, follow_redirects=False)
        assert login_resp.status_code == 302
        authz_qs = parse_qs(urlsplit(login_resp.headers["location"]).query)
        assert authz_qs["redirect_uri"] == ["https://docs.example.test/cowrite/api/auth/oidc/callback"]
        assert authz_qs["code_challenge_method"] == ["S256"]
        captured["nonce"] = authz_qs["nonce"][0]

        cb_resp = client.get(
            "/cowrite/api/auth/oidc/callback",
            params={"code": "code-123", "state": authz_qs["state"][0]},
            follow_redirects=False,
        )
        assert cb_resp.status_code == 302
        assert cb_resp.headers["location"] == expected_dest
        assert len(captured["code_verifier"]) >= 43

    assert client.get("/cowrite", follow_redirects=False).status_code == 200


def test_oidc_auto_login_misconfigured_allowlist_fails_safe(make_client) -> None:
    client = make_client(
        cowrite_auth_mode="password",
        base_path="/cowrite",
        public_base_url="https://docs.example.test/cowrite",
        oidc_enabled=True,
        oidc_auto_login=True,
        oidc_issuer="https://idp.example.test/api/oidc",
        oidc_client_id="cowrite",
    )
    client.post(
        "/cowrite/api/auth/setup",
        json={"username": "admin", "password": "Password123"},
        headers={"X-Requested-With": "cowrite"},
    )
    client.post("/cowrite/api/auth/logout", headers={"X-Requested-With": "cowrite"})
    assert client.get("/cowrite", follow_redirects=False).status_code == 200
    assert client.get("/cowrite/api/auth/session").json()["oidc_auto_login"] is False


def test_safe_next_path_blocks_open_redirects_and_traversal() -> None:
    from app.api.auth import safe_next_path

    evil_inputs = (
        None,
        "",
        "//evil.com",
        "//evil.com/x",
        "https://evil.com",
        "http://evil.com/path",
        "javascript:alert(1)",
        "/\\evil.com",
        "/cowrite\\evil",
        "/cowrite/../evil",
        "/../secret",
        "/cowrite\r\nX-Test: 1",
        "/cowrite\x00",
    )
    for raw in evil_inputs:
        assert safe_next_path(raw, "") == "/", f"failed root guard for {raw!r}"
        assert safe_next_path(raw, "/cowrite") == "/cowrite/", f"failed subpath guard for {raw!r}"

    assert safe_next_path("/doc/doc_123", "") == "/doc/doc_123"
    assert safe_next_path("/", "/cowrite") == "/cowrite/"
    assert safe_next_path("/cowrite", "/cowrite") == "/cowrite/"
    assert safe_next_path("/doc/doc_123", "/cowrite") == "/cowrite/doc/doc_123"
    assert safe_next_path("/cowrite/doc/doc_123?tab=1", "/cowrite") == "/cowrite/doc/doc_123?tab=1"


def test_oidc_callback_and_login_errors_redirect_with_sso_error(make_client, monkeypatch) -> None:
    from urllib.parse import parse_qs, urlsplit

    from app.errors import ApiError

    client = make_client(
        cowrite_auth_mode="password",
        base_path="/cowrite",
        public_base_url="https://docs.example.test/cowrite",
        oidc_enabled=True,
        oidc_auto_login=True,
        oidc_issuer="https://idp.example.test/api/oidc",
        oidc_client_id="cowrite",
        oidc_client_secret="secret-value",
        oidc_allowed_emails="owner@example.test",
    )
    client.post(
        "/cowrite/api/auth/setup",
        json={"username": "admin", "password": "Password123"},
        headers={"X-Requested-With": "cowrite"},
    )
    client.post("/cowrite/api/auth/logout", headers={"X-Requested-With": "cowrite"})

    def assert_sso_error_redirect(resp, expected_reason: str) -> None:
        assert resp.status_code == 302
        assert resp.headers["cache-control"] == "no-store"
        assert "cowrite_session=" not in resp.headers.get("set-cookie", "")
        parsed = urlsplit(resp.headers["location"])
        assert parsed.path == "/cowrite/login"
        assert parse_qs(parsed.query)["sso_error"] == [expected_reason]

    assert_sso_error_redirect(
        client.get("/cowrite/api/auth/oidc/callback", params={"error": "access_denied"}, follow_redirects=False),
        "access_denied",
    )
    assert_sso_error_redirect(
        client.get("/cowrite/api/auth/oidc/callback", follow_redirects=False),
        "oidc_invalid_callback",
    )
    assert_sso_error_redirect(
        client.get(
            "/cowrite/api/auth/oidc/callback", params={"code": "c1", "state": "missing"}, follow_redirects=False
        ),
        "oidc_state_invalid",
    )

    async def failing_discovery(_settings):
        raise ApiError(502, "oidc_discovery_failed", "down")

    monkeypatch.setattr(oidc_client, "fetch_discovery", failing_discovery)
    assert_sso_error_redirect(
        client.get("/cowrite/api/auth/oidc/login", follow_redirects=False),
        "oidc_discovery_failed",
    )

    discovery = {
        "issuer": "https://idp.example.test/api/oidc",
        "authorization_endpoint": "https://idp.example.test/api/oidc/authorize",
        "token_endpoint": "https://idp.example.test/api/oidc/token",
        "jwks_uri": "https://idp.example.test/api/oidc/jwks.json",
    }

    async def ok_discovery(_settings):
        return discovery

    async def ok_jwks(_uri):
        return {"keys": []}

    def start_state() -> str:
        r = client.get("/cowrite/api/auth/oidc/login", follow_redirects=False)
        assert r.status_code == 302
        return parse_qs(urlsplit(r.headers["location"]).query)["state"][0]

    monkeypatch.setattr(oidc_client, "fetch_discovery", ok_discovery)
    monkeypatch.setattr(oidc_client, "fetch_jwks", ok_jwks)

    async def failing_exchange(*_args, **_kwargs):
        raise ApiError(502, "oidc_token_failed", "exchange failed")

    monkeypatch.setattr(oidc_client, "exchange_code", failing_exchange)
    assert_sso_error_redirect(
        client.get(
            "/cowrite/api/auth/oidc/callback", params={"code": "c1", "state": start_state()}, follow_redirects=False
        ),
        "oidc_token_failed",
    )

    async def ok_exchange(*_args, **_kwargs):
        return {"id_token": "fake.jwt.token"}

    def bad_verify(*_args, **_kwargs):
        raise ApiError(401, "oidc_nonce_mismatch", "bad nonce")

    monkeypatch.setattr(oidc_client, "exchange_code", ok_exchange)
    monkeypatch.setattr(oidc_client, "verify_id_token", bad_verify)
    assert_sso_error_redirect(
        client.get(
            "/cowrite/api/auth/oidc/callback", params={"code": "c1", "state": start_state()}, follow_redirects=False
        ),
        "oidc_nonce_mismatch",
    )

    def stranger_verify(*_args, **_kwargs):
        return {"sub": "idp:999", "email": "stranger@example.test"}

    monkeypatch.setattr(oidc_client, "verify_id_token", stranger_verify)
    assert_sso_error_redirect(
        client.get(
            "/cowrite/api/auth/oidc/callback", params={"code": "c1", "state": start_state()}, follow_redirects=False
        ),
        "oidc_forbidden",
    )
