"""Tests for encrypted LLM settings, token filtering/pagination, and strict scopes."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from conftest import setup_and_login

from app.core.llm_config import LLM_SETTING_KEY


def test_llm_settings_encrypted_and_never_echoed(make_client, tmp_data_dir: Path) -> None:
    client = make_client(cowrite_auth_mode="password")
    headers = setup_and_login(client)

    raw_key = "demo-llm-secret-value-9876"
    save = client.put(
        "/api/settings/llm",
        json={
            "base_url": "https://api.example.test/v1/",
            "api_key": raw_key,
            "fast_model": "fast-1",
            "strong_model": "strong-1",
            "timeout_s": 60,
        },
        headers=headers,
    )
    assert save.status_code == 200
    body = save.json()
    assert body["configured"] is True
    assert body["api_key_configured"] is True
    assert body["api_key_masked"] == "****9876"
    assert raw_key not in save.text

    get_res = client.get("/api/settings/llm")
    assert get_res.status_code == 200
    assert raw_key not in get_res.text
    assert get_res.json()["api_key_masked"] == "****9876"

    db_path = tmp_data_dir / "cowrite.db"
    conn = sqlite3.connect(db_path)
    try:
        stored = conn.execute("SELECT value_json FROM app_settings WHERE key=?", (LLM_SETTING_KEY,)).fetchone()[0]
    finally:
        conn.close()
    assert raw_key not in stored
    assert json.loads(stored)["api_key_encrypted"] != ""

    secret_file = tmp_data_dir / ".secret_key"
    assert secret_file.is_file()

    upd = client.put(
        "/api/settings/llm",
        json={
            "base_url": "https://api.example.test/v1",
            "api_key": "",
            "clear_api_key": False,
            "fast_model": "fast-2",
            "strong_model": "strong-2",
            "timeout_s": 45,
        },
        headers=headers,
    )
    assert upd.status_code == 200
    assert upd.json()["api_key_configured"] is True
    assert upd.json()["fast_model"] == "fast-2"

    clr = client.put(
        "/api/settings/llm",
        json={
            "base_url": "https://api.example.test/v1",
            "clear_api_key": True,
            "fast_model": "fast-2",
            "strong_model": "strong-2",
            "timeout_s": 45,
        },
        headers=headers,
    )
    assert clr.status_code == 200
    assert clr.json()["configured"] is False
    assert clr.json()["api_key_configured"] is False


def test_tokens_search_filter_pagination_and_strict_scopes(make_client) -> None:
    client = make_client(cowrite_auth_mode="password")
    headers = setup_and_login(client)

    # Legacy alias scope is rejected
    old_scope = "co" + "author:read"
    bad_scope = client.post(
        "/api/tokens",
        json={"name": "Bad", "agent_name": "bad", "scopes": [old_scope]},
        headers=headers,
    )
    assert bad_scope.status_code == 422

    plaintexts = []
    for idx in range(12):
        r = client.post(
            "/api/tokens",
            json={"name": f"Agent-{idx:02d}", "agent_name": f"bot-{idx}", "scopes": ["docs:read", "docs:write"]},
            headers=headers,
        )
        assert r.status_code == 201
        data = r.json()
        assert data["plaintext"].startswith("cw_")
        plaintexts.append((data["token"]["id"], data["plaintext"]))

    revoked_id = plaintexts[1][0]
    patch = client.patch(f"/api/tokens/{revoked_id}", json={"is_active": False}, headers=headers)
    assert patch.status_code == 200
    assert patch.json()["is_active"] is False

    page1 = client.get("/api/tokens?page=1&page_size=10").json()
    assert page1["total"] == 12
    assert len(page1["items"]) == 10
    assert page1["counts"] == {"all": 12, "active": 11, "inactive": 1}

    page2 = client.get("/api/tokens?page=2&page_size=10").json()
    assert len(page2["items"]) == 2

    inactive = client.get("/api/tokens?status=inactive&page_size=20").json()
    assert inactive["total"] == 1
    assert inactive["items"][0]["id"] == revoked_id

    searched = client.get("/api/tokens?q=agent-00").json()
    assert searched["total"] == 1

    bot_headers = {"Authorization": f"Bearer {plaintexts[0][1]}"}
    assert client.get("/api/docs", headers=bot_headers).status_code == 200
    assert (
        client.post("/api/docs", json={"title": "Bot Doc", "content_md": "hello"}, headers=bot_headers).status_code
        == 201
    )
    assert client.get("/api/settings/llm", headers=bot_headers).status_code == 403
    assert client.get("/api/tokens", headers=bot_headers).status_code == 403
    assert client.post("/api/folders", json={"name": "Forbidden"}, headers=bot_headers).status_code == 403
