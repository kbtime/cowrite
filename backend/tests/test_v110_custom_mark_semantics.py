"""Regression tests for CoWrite v1.1.0 custom 8 review mark semantics (Issue #5)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from unittest import mock

from conftest import setup_and_login

from app.core.mark_semantics import (
    DEFAULT_MARK_SEMANTICS,
    EMPTY_INSTRUCTION_PROMPT_FALLBACK,
    MARK_KEYS,
    MARK_SEMANTICS_SETTING_KEY,
)
from app.docs import llm_client
from app.docs.schemas import Revise


def _create_token(
    client,
    admin_headers: dict[str, str],
    name: str,
    scopes: list[str],
) -> str:
    res = client.post(
        "/api/tokens",
        json={"name": name, "agent_name": "writer-agent", "scopes": scopes},
        headers=admin_headers,
    )
    assert res.status_code == 201, res.text
    return res.json()["plaintext"]


def test_mark_semantics_default_update_persist_and_reset(make_client, tmp_data_dir: Path) -> None:
    client = make_client(cowrite_auth_mode="password")
    headers = setup_and_login(client)

    default_res = client.get("/api/settings/marks")
    assert default_res.status_code == 200, default_res.text
    default_body = default_res.json()
    assert default_body["is_default"] is True
    assert [item["key"] for item in default_body["items"]] == list(MARK_KEYS)
    assert len(default_body["items"]) == 8
    for item, spec in zip(default_body["items"], DEFAULT_MARK_SEMANTICS, strict=True):
        assert item["label"] == spec.label
        assert item["instruction"] == spec.instruction
        assert item["default_label"] == spec.label
        assert item["default_instruction"] == spec.instruction

    # Update subset + clear green instruction to visual emphasis only
    update_res = client.put(
        "/api/settings/marks",
        json={
            "items": [
                {"key": "red", "label": "红标", "instruction": "全面改写"},
                {"key": "yellow", "label": "标黄", "instruction": "再细化"},
                {"key": "strike", "label": "删除线", "instruction": "直接删除"},
                {"key": "green", "label": "标绿", "instruction": ""},
            ]
        },
        headers=headers,
    )
    assert update_res.status_code == 200, update_res.text
    updated = update_res.json()
    assert updated["is_default"] is False
    by_key = {item["key"]: item for item in updated["items"]}
    assert by_key["red"]["label"] == "红标"
    assert by_key["red"]["instruction"] == "全面改写"
    assert by_key["red"]["default_label"] == "标红"
    assert by_key["yellow"]["instruction"] == "再细化"
    assert by_key["strike"]["instruction"] == "直接删除"
    assert by_key["green"]["instruction"] == ""
    assert by_key["bold"]["label"] == "加粗"

    # Confirm persisted in existing app_settings table
    conn = sqlite3.connect(tmp_data_dir / "cowrite.db")
    try:
        row = conn.execute("SELECT value_json FROM app_settings WHERE key=?", (MARK_SEMANTICS_SETTING_KEY,)).fetchone()
        assert row is not None
        stored = json.loads(row[0])
        assert stored["items"]["red"] == {"label": "红标", "instruction": "全面改写"}
    finally:
        conn.close()

    # Reset restores defaults and clears DB row
    reset_res = client.post("/api/settings/marks/reset", headers=headers)
    assert reset_res.status_code == 200, reset_res.text
    reset_body = reset_res.json()
    assert reset_body["is_default"] is True
    assert all(
        item["label"] == item["default_label"] and item["instruction"] == item["default_instruction"]
        for item in reset_body["items"]
    )

    conn = sqlite3.connect(tmp_data_dir / "cowrite.db")
    try:
        row = conn.execute("SELECT value_json FROM app_settings WHERE key=?", (MARK_SEMANTICS_SETTING_KEY,)).fetchone()
        assert row is None
    finally:
        conn.close()


def test_mark_semantics_validation_and_sanitization(make_client, tmp_data_dir: Path) -> None:
    client = make_client(cowrite_auth_mode="password")
    headers = setup_and_login(client)

    # Unknown mark key -> 422
    bad_key = client.put(
        "/api/settings/marks",
        json={"items": [{"key": "purple", "label": "紫标", "instruction": "改写"}]},
        headers=headers,
    )
    assert bad_key.status_code == 422

    # Duplicate mark key -> 422
    dup_key = client.put(
        "/api/settings/marks",
        json={
            "items": [
                {"key": "red", "label": "红1", "instruction": ""},
                {"key": "red", "label": "红2", "instruction": ""},
            ]
        },
        headers=headers,
    )
    assert dup_key.status_code == 422

    # Empty items list -> 422
    empty_items = client.put("/api/settings/marks", json={"items": []}, headers=headers)
    assert empty_items.status_code == 422

    # Control-char-only / blank label -> 422
    blank_label = client.put(
        "/api/settings/marks",
        json={"items": [{"key": "red", "label": " \n\t\x00\x07\x1b ", "instruction": "ok"}]},
        headers=headers,
    )
    assert blank_label.status_code == 422

    # Overlong label (>20) and instruction (>160) -> 422
    long_label = client.put(
        "/api/settings/marks",
        json={"items": [{"key": "red", "label": "标" * 21, "instruction": ""}]},
        headers=headers,
    )
    assert long_label.status_code == 422

    long_inst = client.put(
        "/api/settings/marks",
        json={"items": [{"key": "red", "label": "标红", "instruction": "字" * 161}]},
        headers=headers,
    )
    assert long_inst.status_code == 422

    # Unicode Cc control chars filtered cleanly on PUT
    noisy = client.put(
        "/api/settings/marks",
        json={
            "items": [
                {
                    "key": "red",
                    "label": "  重\n\t写\x00\x07\x1b\x85\x9b签  ",
                    "instruction": "  全\x00面\x07改\n\t写\x1b\x85\x9b  ",
                }
            ]
        },
        headers=headers,
    )
    assert noisy.status_code == 200, noisy.text
    red_item = next(item for item in noisy.json()["items"] if item["key"] == "red")
    assert red_item["label"] == "重 写 签"
    assert red_item["instruction"] == "全面改 写"
    for bad_ch in ("\x00", "\x07", "\x1b", "\x85", "\x9b", "\n", "\t"):
        assert bad_ch not in red_item["label"]
        assert bad_ch not in red_item["instruction"]

    # Corrupt / overlong DB row sanitized & truncated defensively without 500
    conn = sqlite3.connect(tmp_data_dir / "cowrite.db")
    try:
        corrupt = {
            "items": {
                "red": {"label": "长" * 40 + "\x07", "instruction": "令" * 220 + "\x00"},
                "yellow": {"label": "\x00\x07  ", "instruction": 123},
                "unknown": {"label": "忽略", "instruction": "忽略"},
            }
        }
        conn.execute(
            "INSERT OR REPLACE INTO app_settings(key, value_json, updated_at) VALUES(?, ?, ?)",
            (MARK_SEMANTICS_SETTING_KEY, json.dumps(corrupt, ensure_ascii=False), "2026-01-01T00:00:00+00:00"),
        )
        conn.commit()
    finally:
        conn.close()

    sanitized_res = client.get("/api/settings/marks")
    assert sanitized_res.status_code == 200
    s_by_key = {item["key"]: item for item in sanitized_res.json()["items"]}
    assert s_by_key["red"]["label"] == "长" * 20
    assert s_by_key["red"]["instruction"] == "令" * 160
    assert s_by_key["yellow"]["label"] == "标黄"
    assert s_by_key["yellow"]["instruction"] == s_by_key["yellow"]["default_instruction"]
    assert "unknown" not in s_by_key


def test_mark_semantics_auth_and_agent_token_permissions(make_client) -> None:
    client = make_client(cowrite_auth_mode="password")

    # Unauthenticated password mode -> 401
    assert client.get("/api/settings/marks").status_code == 401
    assert (
        client.put(
            "/api/settings/marks", json={"items": [{"key": "red", "label": "红", "instruction": ""}]}
        ).status_code
        == 401
    )
    assert client.post("/api/settings/marks/reset").status_code == 401

    admin_headers = setup_and_login(client)
    read_tok = _create_token(client, admin_headers, "ReadBot", ["docs:read"])
    write_only_tok = _create_token(client, admin_headers, "WriteOnlyBot", ["docs:write"])
    rw_tok = _create_token(client, admin_headers, "RWBot", ["docs:read", "docs:write"])

    # Invalid bearer token -> 401
    assert client.get("/api/settings/marks", headers={"Authorization": "Bearer cw_invalid"}).status_code == 401

    # Fresh unauthenticated test client without cookies
    bot_client = make_client(cowrite_auth_mode="password")
    assert bot_client.get("/api/settings/marks", headers={"Authorization": f"Bearer {read_tok}"}).status_code == 200
    assert (
        bot_client.get("/api/settings/marks", headers={"Authorization": f"Bearer {write_only_tok}"}).status_code == 403
    )

    rw_headers = {"Authorization": f"Bearer {rw_tok}"}
    assert bot_client.get("/api/settings/marks", headers=rw_headers).status_code == 200
    assert (
        bot_client.put(
            "/api/settings/marks",
            json={"items": [{"key": "red", "label": "越权", "instruction": "禁止"}]},
            headers=rw_headers,
        ).status_code
        == 403
    )
    assert bot_client.post("/api/settings/marks/reset", headers=rw_headers).status_code == 403


def test_local_mode_mark_semantics_crud(make_client) -> None:
    client = make_client(cowrite_auth_mode="local", host="127.0.0.1")
    csrf = {"X-Requested-With": "cowrite", "Host": "127.0.0.1:8092"}
    assert client.get("/api/settings/marks", headers=csrf).status_code == 200
    upd = client.put(
        "/api/settings/marks",
        json={"items": [{"key": "red", "label": "标红", "instruction": "全面改写"}]},
        headers=csrf,
    )
    assert upd.status_code == 200
    assert upd.json()["is_default"] is False
    rst = client.post("/api/settings/marks/reset", headers=csrf)
    assert rst.status_code == 200
    assert rst.json()["is_default"] is True


def test_doc_detail_proposals_and_revise_prompt_reflect_custom_marks(make_client) -> None:
    client = make_client(cowrite_auth_mode="password")
    headers = setup_and_login(client)

    # Configure LLM so /revise can execute with mocked stream
    llm_save = client.put(
        "/api/settings/llm",
        json={
            "base_url": "https://api.example.test/v1",
            "api_key": "demo-key-1234",
            "fast_model": "fast-model",
            "strong_model": "strong-model",
            "timeout_s": 60,
        },
        headers=headers,
    )
    assert llm_save.status_code == 200

    # Set custom mark semantics
    upd = client.put(
        "/api/settings/marks",
        json={
            "items": [
                {"key": "red", "label": "标红", "instruction": "全面改写"},
                {"key": "yellow", "label": "标黄", "instruction": "再细化"},
                {"key": "strike", "label": "删除线", "instruction": "直接删除"},
                {"key": "bold", "label": "加粗", "instruction": ""},
            ]
        },
        headers=headers,
    )
    assert upd.status_code == 200

    content = "这是红标片段和黄标片段以及删掉片段。"
    doc_json = {
        "type": "doc",
        "content": [
            {
                "type": "paragraph",
                "content": [
                    {"type": "text", "text": "这是"},
                    {
                        "type": "text",
                        "text": "红标片段",
                        "marks": [{"type": "highlight", "attrs": {"color": "#ffe0db"}}],
                    },
                    {"type": "text", "text": "和"},
                    {
                        "type": "text",
                        "text": "黄标片段",
                        "marks": [{"type": "highlight", "attrs": {"color": "#ffef9f"}}],
                    },
                    {"type": "text", "text": "以及"},
                    {"type": "text", "text": "删掉片段", "marks": [{"type": "strike"}]},
                    {"type": "text", "text": "。"},
                ],
            }
        ],
    }
    created = client.post("/api/docs", json={"title": "自定义标记测试", "content_md": content}, headers=headers).json()
    saved = client.patch(
        f"/api/docs/{created['id']}",
        json={
            "revision": created["revision"],
            "content_revision": created["content_revision"],
            "content_md": content,
            "doc_json": doc_json,
        },
        headers=headers,
    ).json()

    assert saved["mark_semantics"]["red"] == {"label": "标红", "instruction": "全面改写"}
    assert saved["mark_semantics"]["yellow"] == {"label": "标黄", "instruction": "再细化"}
    assert saved["mark_semantics"]["strike"] == {"label": "删除线", "instruction": "直接删除"}
    assert saved["mark_semantics"]["bold"] == {"label": "加粗", "instruction": ""}
    assert len(saved["semantic_marks"]) == 3
    m0, m1, m2 = saved["semantic_marks"]
    assert m0["type"] == "red" and m0["label"] == "标红" and m0["instruction"] == "全面改写"
    assert m0["text"] == "红标片段" and m0["paragraph"] == 1
    assert m1["type"] == "yellow" and m1["label"] == "标黄" and m1["instruction"] == "再细化"
    assert m2["type"] == "strike" and m2["label"] == "删除线" and m2["instruction"] == "直接删除"

    # mark_index proposal includes custom instruction label
    prop = client.post(
        f"/api/docs/{created['id']}/proposals",
        json={
            "revision": saved["revision"],
            "content_revision": saved["content_revision"],
            "model": "agent-cli",
            "proposals": [{"mark_index": 1, "text": "全新表达", "note": "重写"}],
        },
        headers=headers,
    )
    assert prop.status_code == 201
    assert "全面改写" in prop.json()["annotations"][0]["instruction"]

    # Add open annotation so /revise executes
    ann = client.post(
        f"/api/docs/{created['id']}/annotations",
        json={
            "revision": prop.json()["revision"],
            "content_revision": prop.json()["content_revision"],
            "kind": "modify",
            "start": 0,
            "end": 2,
            "quote_text": "这是",
            "instruction": "按标记规则修订",
        },
        headers=headers,
    )
    assert ann.status_code == 201
    ann_id = ann.json()["id"]

    captured: list[dict] = []

    async def fake_generate(_cfg, payload):
        captured.append(payload)
        yield json.dumps({"annotation_id": ann_id, "text": "此段", "note": "ok"}, ensure_ascii=False) + "\n"

    with mock.patch("app.docs.llm_client.generate", side_effect=fake_generate):
        rev_res = client.post(
            f"/api/docs/{created['id']}/revise",
            json={
                "revision": prop.json()["revision"],
                "content_revision": prop.json()["content_revision"],
                "mode": "annotations",
                "annotation_ids": [ann_id],
                "model": "fast",
            },
            headers=headers,
        )
    assert rev_res.status_code == 200
    assert len(captured) == 1
    sys_prompt = captured[0]["messages"][0]["content"]
    user_ctx = json.loads(captured[0]["messages"][1]["content"])
    assert "red（标红）：全面改写" in sys_prompt
    assert "yellow（标黄）：再细化" in sys_prompt
    assert "strike（删除线）：直接删除" in sys_prompt
    assert f"bold（加粗）：{EMPTY_INSTRUCTION_PROMPT_FALLBACK}" in sys_prompt
    assert user_ctx["mark_semantics"]["red"]["instruction"] == "全面改写"

    # Also verify full_doc mode prompt includes custom mark semantics
    full_body = Revise(
        revision=prop.json()["revision"],
        content_revision=prop.json()["content_revision"],
        mode="full_doc",
        global_instruction="全文润色",
        model="fast",
    )
    full_payload = llm_client.revision_payload(
        mock.MagicMock(model_for=lambda _c: "fast-model"),
        saved,
        [],
        full_body,
    )
    full_sys = full_payload["messages"][0]["content"]
    assert "red（标红）：全面改写" in full_sys
    assert "strike（删除线）：直接删除" in full_sys

    # Reset immediately updates GET /api/docs/{id}
    assert client.post("/api/settings/marks/reset", headers=headers).status_code == 200
    refreshed = client.get(f"/api/docs/{created['id']}").json()
    assert refreshed["semantic_marks"][0]["instruction"] == DEFAULT_MARK_SEMANTICS[0].instruction
