"""Regression tests for CoWrite v1.0.3 agent source name auto-fill (Issue #3)."""

from __future__ import annotations

from conftest import setup_and_login


def _create_token(
    client, admin_headers: dict[str, str], name: str, agent_name: str = "writer-agent"
) -> tuple[int, str]:
    res = client.post(
        "/api/tokens",
        json={"name": name, "agent_name": agent_name, "scopes": ["docs:read", "docs:write"]},
        headers=admin_headers,
    )
    assert res.status_code == 201, res.text
    payload = res.json()
    return int(payload["token"]["id"]), payload["plaintext"]


def test_bot_push_autofills_token_name_and_persists_after_delete(make_client) -> None:
    client = make_client(cowrite_auth_mode="password")
    admin_headers = setup_and_login(client)
    token_id, plaintext = _create_token(client, admin_headers, name="写作助手")
    bot_headers = {"Authorization": f"Bearer {plaintext}"}

    created = client.post(
        "/api/docs",
        json={"title": "草稿 A", "content_md": "# 草稿 A\n\n正文内容"},
        headers=bot_headers,
    )
    assert created.status_code == 201, created.text
    doc = created.json()
    assert doc["source_type"] == "bot_push"
    assert doc["source_meta"]["agent"] == "写作助手"
    assert doc["source_meta"]["token_name"] == "写作助手"

    # Deleting the token must not erase the historical source name on the document.
    deleted = client.delete(f"/api/tokens/{token_id}", headers=admin_headers)
    assert deleted.status_code == 204
    fetched = client.get(f"/api/docs/{doc['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["source_meta"]["agent"] == "写作助手"
    assert fetched.json()["source_meta"]["token_name"] == "写作助手"


def test_bot_push_explicit_agent_wins_and_is_sanitized(make_client) -> None:
    client = make_client(cowrite_auth_mode="password")
    admin_headers = setup_and_login(client)
    _, plaintext = _create_token(client, admin_headers, name="写作助手")
    bot_headers = {"Authorization": f"Bearer {plaintext}"}

    explicit = client.post(
        "/api/docs",
        json={
            "title": "草稿 B",
            "content_md": "hello",
            "source_meta": {"agent": "Claude Code", "token_name": "伪造名称"},
        },
        headers=bot_headers,
    )
    assert explicit.status_code == 201, explicit.text
    meta = explicit.json()["source_meta"]
    assert meta["agent"] == "Claude Code"
    assert meta["token_name"] == "写作助手"

    noisy = client.post(
        "/api/docs",
        json={
            "title": "草稿 C",
            "content_md": "hello",
            "source_meta": {"agent": "  Claude\n\tCode\x07\x9b\x85Bot  " + "X" * 60},
        },
        headers=bot_headers,
    )
    assert noisy.status_code == 201, noisy.text
    sanitized_agent = noisy.json()["source_meta"]["agent"]
    assert "\n" not in sanitized_agent
    assert "\t" not in sanitized_agent
    assert "\x07" not in sanitized_agent
    assert "\x85" not in sanitized_agent
    assert "\x9b" not in sanitized_agent
    assert sanitized_agent.startswith("Claude Code Bot ")
    assert len(sanitized_agent) == 40

    via_source_agent = client.post(
        "/api/docs",
        json={
            "title": "草稿 D",
            "content_md": "hello",
            "source_meta": {"source_agent": "Research Bot", "agent": " \n\t\x00 "},
        },
        headers=bot_headers,
    )
    assert via_source_agent.status_code == 201, via_source_agent.text
    meta_d = via_source_agent.json()["source_meta"]
    assert "agent" not in meta_d
    assert meta_d["source_agent"] == "Research Bot"
    assert meta_d["token_name"] == "写作助手"

    blank_agent = client.post(
        "/api/docs",
        json={
            "title": "草稿 E",
            "content_md": "hello",
            "source_meta": {"agent": "  \r\n\t\x07  "},
        },
        headers=bot_headers,
    )
    assert blank_agent.status_code == 201, blank_agent.text
    meta_e = blank_agent.json()["source_meta"]
    assert meta_e["agent"] == "写作助手"
    assert meta_e["token_name"] == "写作助手"


def test_local_mode_anonymous_cli_push_allows_empty_agent(make_client) -> None:
    client = make_client(cowrite_auth_mode="local", host="127.0.0.1")
    created = client.post(
        "/api/docs",
        json={"title": "匿名草稿", "content_md": "hello local"},
        headers={"X-CoWrite-Client": "cli", "X-Requested-With": "cowrite", "Host": "127.0.0.1:8092"},
    )
    assert created.status_code == 201, created.text
    doc = created.json()
    assert doc["source_type"] == "bot_push"
    assert doc["source_meta"] == {}


def test_proposals_backfill_token_name_for_generic_model(make_client) -> None:
    client = make_client(cowrite_auth_mode="password")
    admin_headers = setup_and_login(client)
    _, plaintext = _create_token(client, admin_headers, name="写作助手")
    bot_headers = {"Authorization": f"Bearer {plaintext}"}

    created = client.post(
        "/api/docs",
        json={"title": "提案测试", "content_md": "第一段内容。"},
        headers=bot_headers,
    )
    assert created.status_code == 201
    doc = created.json()

    default_prop = client.post(
        f"/api/docs/{doc['id']}/proposals",
        json={
            "revision": doc["revision"],
            "content_revision": doc["content_revision"],
            "model": "agent-cli",
            "proposals": [{"mode": "full_doc", "text": "修改后的内容。", "note": "润色"}],
        },
        headers=bot_headers,
    )
    assert default_prop.status_code == 201, default_prop.text
    ann = default_prop.json()["annotations"][0]
    assert ann["proposal_model"] == "写作助手"

    explicit_prop = client.post(
        f"/api/docs/{doc['id']}/proposals",
        json={
            "revision": default_prop.json()["revision"],
            "content_revision": default_prop.json()["content_revision"],
            "model": "Claude Code",
            "proposals": [{"mode": "full_doc", "text": "再次修改的内容。", "note": "二次润色"}],
        },
        headers=bot_headers,
    )
    assert explicit_prop.status_code == 201, explicit_prop.text
    anns = explicit_prop.json()["annotations"]
    new_anns = [item for item in anns if item["id"] != ann["id"]]
    assert len(new_anns) == 1
    assert new_anns[0]["proposal_note"] == "二次润色"
    assert new_anns[0]["proposal_model"] == "Claude Code"
