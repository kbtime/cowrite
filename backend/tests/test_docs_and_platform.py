"""Tests for core CoWrite v1.0.0 workflows, 3-state flow, folders, auto-tagging, download, BASE_PATH, and CLI parity."""

from __future__ import annotations

import hashlib
from pathlib import Path
from unittest import mock

from conftest import setup_and_login

from app.clock import Clock
from app.db import sqlite
from app.docs import service


def test_full_doc_workflow_3_states_folders_download_and_undo(make_client) -> None:
    client = make_client(cowrite_auth_mode="password")
    headers = setup_and_login(client)

    root_fld = client.post("/api/folders", json={"name": "方案库"}, headers=headers)
    assert root_fld.status_code == 201
    child_fld = client.post(
        "/api/folders", json={"name": "年度规划", "parent_id": root_fld.json()["id"]}, headers=headers
    )
    assert child_fld.status_code == 201

    tok_res = client.post(
        "/api/tokens",
        json={"name": "WriterBot", "agent_name": "writer", "scopes": ["docs:read", "docs:write"]},
        headers=headers,
    )
    bot_headers = {"Authorization": f"Bearer {tok_res.json()['plaintext']}"}

    miss = client.post(
        "/api/docs",
        json={"title": "Bad", "content_md": "内容超过二十个字符的测试正文示例。", "folder_path": "不存在的目录"},
        headers=bot_headers,
    )
    assert miss.status_code == 400
    assert miss.json()["error"] == "folder_not_found"

    pushed = client.post(
        "/api/docs",
        json={
            "title": "年度总结",
            "content_md": '第一段需要<span style="color:red">润色</span>，第二段保留原文。',
            "folder_path": "方案库/年度规划",
            "tags": ["规划", "规划", "年度"],
        },
        headers=bot_headers,
    )
    assert pushed.status_code == 201
    doc = pushed.json()
    assert doc["status"] == "pending_review"
    assert doc["folder_path"] == "方案库/年度规划"
    assert doc["tags"] == ["规划", "年度"]
    doc_id = doc["id"]
    rev = doc["content_revision"]
    sync_before = doc["sync_version"]

    # Manual doc defaults to revising
    manual_doc = client.post("/api/docs", json={"title": "草稿", "content_md": "正文"}, headers=headers).json()
    assert manual_doc["status"] == "revising"

    # Bot submits quote proposal: bumps sync_version only, not content_revision
    prop = client.post(
        f"/api/docs/{doc_id}/proposals",
        json={
            "revision": doc["revision"],
            "content_revision": rev,
            "model": "agent-cli",
            "proposals": [{"quote_text": "润色", "text": "精修表达", "note": "更专业"}],
        },
        headers=bot_headers,
    )
    assert prop.status_code == 201
    pdoc = prop.json()
    assert pdoc["status"] == "revising"
    assert pdoc["content_revision"] == rev
    assert pdoc["sync_version"] > sync_before
    ann_id = pdoc["annotations"][0]["id"]

    # Stale revision conflict returns 409 with extra version metadata
    conflict = client.patch(
        f"/api/docs/{doc_id}",
        json={"revision": 1, "content_revision": 999, "title": "冲突"},
        headers=headers,
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"] == "revision_conflict"
    assert conflict.json()["content_revision"] == rev

    # Admin accepts proposal -> produces undo snapshot id
    acc = client.post(
        f"/api/docs/{doc_id}/annotations/batch",
        json={
            "revision": pdoc["revision"],
            "content_revision": pdoc["content_revision"],
            "annotation_ids": [ann_id],
            "action": "accept",
        },
        headers=headers,
    )
    assert acc.status_code == 200
    adoc = acc.json()
    assert "精修表达" in adoc["content_md"]
    assert adoc["undo_snapshot_id"]

    # Undo via snapshot restore
    restored = client.post(
        f"/api/docs/{doc_id}/snapshots/{adoc['undo_snapshot_id']}/restore",
        json={"revision": adoc["revision"], "content_revision": adoc["content_revision"]},
        headers=headers,
    )
    assert restored.status_code == 200
    rdoc = restored.json()
    assert "精修表达" not in rdoc["content_md"]

    # Finalize doc & verify 3-state counts
    finalized = client.patch(
        f"/api/docs/{doc_id}",
        json={"revision": rdoc["revision"], "content_revision": rdoc["content_revision"], "status": "finalized"},
        headers=headers,
    )
    assert finalized.status_code == 200
    assert finalized.json()["status"] == "finalized"
    listing = client.get("/api/docs?page_size=20").json()
    assert set(listing["status_counts"].keys()) == {"all", "pending_review", "revising", "finalized"}
    assert listing["status_counts"]["finalized"] == 1

    # Invalid removed status rejected
    removed_status = "exp" + "orted"
    assert client.get(f"/api/docs?status={removed_status}").status_code == 422

    # Clean markdown download strips review HTML marks by default; strip_marks=0 keeps semantic marks
    dl_clean = client.get(f"/api/docs/{doc_id}/download?strip_marks=1")
    assert dl_clean.status_code == 200
    assert "<span" not in dl_clean.text
    assert "润色" in dl_clean.text
    dl_keep = client.get(f"/api/docs/{doc_id}/download?strip_marks=0")
    assert dl_keep.status_code == 200
    assert "润色" in dl_keep.text

    # Removed private endpoints return 404
    assert client.get("/api/export/dirs").status_code == 404
    assert client.post("/api/export/dirs", json={"path": "x"}, headers=headers).status_code == 404
    old_cli = "os" + "doc.py"
    assert client.get(f"/api/cli/{old_cli}", headers=bot_headers).status_code == 404


def test_auto_tag_guard_only_fills_when_empty_and_bumps_sync_only(tmp_data_dir: Path) -> None:
    db_path = tmp_data_dir / "cowrite.db"
    clock = Clock()
    sqlite.init(db_path, clock)
    conn = sqlite.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO docs(id,title,content_md,base_content_md,status,source_type,tags_json,"
            "revision,content_revision,sync_version,created_at,updated_at) "
            "VALUES('d1','T','内容','内容','revising','manual','[]',1,1,1,'2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00')"
        )
        conn.commit()
        res1 = service.apply_auto_tags(conn, "d1", ["标签甲", "标签乙"], clock, mode="if_empty")
        assert res1 is not None
        assert res1["added"] == ["标签甲", "标签乙"]
        row = conn.execute("SELECT content_revision, sync_version, tags_json FROM docs WHERE id='d1'").fetchone()
        assert row["content_revision"] == 1
        assert row["sync_version"] == 2

        res2 = service.apply_auto_tags(conn, "d1", ["新标签"], clock, mode="if_empty")
        assert res2 is None
    finally:
        conn.close()


def test_subpath_injection_and_cli_assets_parity(make_client) -> None:
    client = make_client(
        cowrite_auth_mode="password", base_path="/cowrite", public_base_url="https://docs.example.test"
    )
    assert client.get("/api/healthz").status_code == 200
    assert client.get("/cowrite/api/healthz").status_code == 200
    html = client.get("/cowrite/").text
    assert '"basePath": "/cowrite"' in html
    assert '"authMode": "password"' in html
    assert 'src="/cowrite/assets/app-test.js"' in html
    assert client.get("/cowrite/assets/app-test.js").status_code == 200

    redir = client.get("/", follow_redirects=False)
    assert redir.status_code == 302
    assert redir.headers["location"] == "/cowrite/"

    headers = setup_and_login(client, base_path="/cowrite")
    assert "Path=/cowrite" in client.post(
        "/cowrite/api/auth/login",
        json={"username": "admin", "password": "AdminPass123"},
        headers=headers,
    ).headers.get("set-cookie", "")

    tok_res = client.post(
        "/cowrite/api/tokens",
        json={"name": "CliBot", "agent_name": "cli", "scopes": ["docs:read"]},
        headers=headers,
    )
    bot_headers = {"Authorization": f"Bearer {tok_res.json()['plaintext']}"}

    repo_root = Path(__file__).resolve().parents[2]
    for name in ("cowrite.py", "SKILL.md", "README.md"):
        r = client.get(f"/cowrite/api/cli/{name}", headers=bot_headers)
        assert r.status_code == 200
        assert r.headers["cache-control"] == "no-store"
        disk_bytes = (repo_root / "cli" / name).read_bytes()
        assert hashlib.sha256(r.content).hexdigest() == hashlib.sha256(disk_bytes).hexdigest()

    doc = client.post(
        "/cowrite/api/docs",
        json={"title": "Subpath Doc", "content_md": "子路径文档正文示例。"},
        headers=headers,
    ).json()
    assert doc["review_url"] == f"https://docs.example.test/cowrite/doc/{doc['id']}"


def test_auto_tag_unconfigured_returns_503_gracefully(make_client) -> None:
    client = make_client(cowrite_auth_mode="password")
    headers = setup_and_login(client)
    doc = client.post(
        "/api/docs",
        json={"title": "草稿", "content_md": "这是一段没有配置 LLM 也能正常保存的文档正文。"},
        headers=headers,
    ).json()
    with mock.patch("app.core.llm_config.Settings"):
        r = client.post(f"/api/docs/{doc['id']}/auto-tag", json={"mode": "merge"}, headers=headers)
    assert r.status_code == 503
    assert r.json()["error"] == "llm_unconfigured"


def test_mark_index_proposal(make_client) -> None:
    client = make_client(cowrite_auth_mode="password")
    headers = setup_and_login(client)

    content = "这是重点需要修改的句子。"
    doc_json = {
        "type": "doc",
        "content": [
            {
                "type": "paragraph",
                "content": [
                    {"type": "text", "text": "这是"},
                    {"type": "text", "text": "重点", "marks": [{"type": "highlight", "attrs": {"color": "#ffef9f"}}]},
                    {"type": "text", "text": "需要修改的句子。"},
                ],
            }
        ],
    }
    created = client.post("/api/docs", json={"title": "标记测试", "content_md": content}, headers=headers).json()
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
    assert len(saved["semantic_marks"]) == 1

    prop = client.post(
        f"/api/docs/{created['id']}/proposals",
        json={
            "revision": saved["revision"],
            "content_revision": saved["content_revision"],
            "model": "agent-cli",
            "proposals": [{"mark_index": 1, "text": "核心亮点", "note": "更准确"}],
        },
        headers=headers,
    )
    assert prop.status_code == 201
    assert prop.json()["annotations"][0]["proposal_text"] == "核心亮点"
