"""Tests for CoWrite finalized snapshot retention, guards, migration backfill, and explicit final downloads."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock
from urllib.parse import unquote

import pytest
from conftest import setup_and_login

from app.clock import Clock, parse_iso
from app.db import sqlite


def _create_doc(
    client,
    headers: dict,
    title: str = "定稿文档",
    content_md: str = "第一段原始内容，足够长以便测试。",
    base_path: str = "",
    **extra,
) -> dict:
    resp = client.post(
        f"{base_path}/api/docs", json={"title": title, "content_md": content_md, **extra}, headers=headers
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _patch_doc(client, headers: dict, doc: dict, base_path: str = "", **fields):
    body = {
        "revision": doc["revision"],
        "content_revision": doc["content_revision"],
        **fields,
    }
    return client.patch(f"{base_path}/api/docs/{doc['id']}", json=body, headers=headers)


def _patch_status(client, headers: dict, doc_id: str, base_path: str = "", **body):
    return client.patch(f"{base_path}/api/docs/{doc_id}/status", json=body, headers=headers)


def _finalize(
    client,
    headers: dict,
    doc: dict,
    *,
    via: str = "status",
    include_versions: bool = True,
    confirm_pending: bool = False,
    base_path: str = "",
    **extra,
):
    payload: dict = {"status": "finalized", **extra}
    if confirm_pending:
        payload["confirm_pending"] = True
    if via == "patch":
        if include_versions:
            payload.setdefault("sync_version", doc["sync_version"])
        return _patch_doc(client, headers, doc, base_path=base_path, **payload)
    if include_versions:
        payload.setdefault("revision", doc["revision"])
        payload.setdefault("content_revision", doc["content_revision"])
        payload.setdefault("sync_version", doc["sync_version"])
    return _patch_status(client, headers, doc["id"], base_path=base_path, **payload)


def _get_snapshots(client, headers: dict, doc_id: str, base_path: str = "") -> list[dict]:
    resp = client.get(f"{base_path}/api/docs/{doc_id}/snapshots", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()["items"]


def _add_annotation(client, headers: dict, doc: dict, quote_text: str, start: int, end: int, instruction: str) -> dict:
    resp = client.post(
        f"/api/docs/{doc['id']}/annotations",
        json={
            "revision": doc["revision"],
            "content_revision": doc["content_revision"],
            "kind": "modify",
            "quote_text": quote_text,
            "start": start,
            "end": end,
            "instruction": instruction,
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _submit_proposal(client, headers: dict, doc: dict, proposals: list[dict]) -> dict:
    resp = client.post(
        f"/api/docs/{doc['id']}/proposals",
        json={
            "revision": doc["revision"],
            "content_revision": doc["content_revision"],
            "model": "agent-cli",
            "proposals": proposals,
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _make_highlight_doc_json(before: str, marked: str, after: str) -> dict:
    return {
        "type": "doc",
        "content": [
            {
                "type": "paragraph",
                "content": [
                    {"type": "text", "text": before},
                    {"type": "text", "text": marked, "marks": [{"type": "highlight", "attrs": {"color": "#ffef9f"}}]},
                    {"type": "text", "text": after},
                ],
            }
        ],
    }


def _create_bot_token(client, headers: dict, name: str, scopes: list[str], base_path: str = "") -> dict[str, str]:
    resp = client.post(
        f"{base_path}/api/tokens",
        json={"name": name, "agent_name": name.lower(), "scopes": scopes},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return {"Authorization": f"Bearer {resp.json()['plaintext']}"}


def _seed_v1_db(db_path: Path) -> None:
    init_sql = (Path(__file__).resolve().parents[1] / "migrations" / "0001_init.sql").read_text(encoding="utf-8")
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("CREATE TABLE schema_version (version INTEGER PRIMARY KEY, applied_at TEXT)")
        conn.executescript(
            "BEGIN;\n"
            + init_sql
            + "\nINSERT INTO schema_version(version, applied_at) VALUES (1, '2025-01-01T00:00:00+00:00');"
            + "\nCOMMIT;"
        )
    finally:
        conn.close()


@pytest.mark.parametrize("via", ["status", "patch"])
def test_finalize_preserves_baseline_and_sync_semantics(make_client, via: str) -> None:
    client = make_client(cowrite_auth_mode="password")
    headers = setup_and_login(client)

    doc = _create_doc(client, headers, title="定稿验证稿", content_md="原始基准正文，用于验证手改基准保留。")
    edited = _patch_doc(client, headers, doc, content_md="人工修改后的正文，与基准存在差异。").json()
    assert len(edited["manual_diffs"]) >= 1

    fin_res = _finalize(client, headers, edited, via=via)
    assert fin_res.status_code == 200, fin_res.text
    fdoc = fin_res.json()
    assert fdoc["status"] == "finalized"
    assert fdoc["revision"] == edited["revision"]
    assert fdoc["content_revision"] == edited["content_revision"]
    assert fdoc["sync_version"] == edited["sync_version"] + 1
    assert fdoc["base_content_md"] == edited["base_content_md"]
    assert fdoc["manual_diffs"] == edited["manual_diffs"]
    assert fdoc["latest_final_version"] == 2

    snaps = _get_snapshots(client, headers, doc["id"])
    assert [s["version_no"] for s in snaps] == [2, 1]
    assert snaps[0]["trigger"] == "finalized"
    assert snaps[0]["summary"] == "确认定稿"
    assert snaps[0]["title"] == "定稿验证稿"
    assert snaps[0]["content_md"] == "人工修改后的正文，与基准存在差异。"


def test_patch_content_and_finalize_saves_new_result_atomically(make_client) -> None:
    client = make_client(cowrite_auth_mode="password")
    headers = setup_and_login(client)
    doc = _create_doc(client, headers, title="旧标题", content_md="提交前的旧正文内容。")
    new_md = "提交后的新重点正文内容。"
    new_json = _make_highlight_doc_json("提交后的新", "重点", "正文内容。")

    fin = _finalize(client, headers, doc, via="patch", title="新定稿标题", content_md=new_md, doc_json=new_json)
    assert fin.status_code == 200, fin.text
    fdoc = fin.json()
    assert fdoc["status"] == "finalized"
    assert fdoc["content_revision"] == doc["content_revision"] + 1
    assert fdoc["sync_version"] == doc["sync_version"] + 1
    assert fdoc["latest_final_version"] == 2

    snap = _get_snapshots(client, headers, doc["id"])[0]
    assert snap["trigger"] == "finalized"
    assert snap["title"] == "新定稿标题"
    assert snap["content_md"] == new_md
    assert snap["doc_json"] == new_json


@pytest.mark.parametrize("via", ["status", "patch"])
def test_finalize_rolls_back_on_snapshot_failure(make_client, via: str) -> None:
    client = make_client(cowrite_auth_mode="password")
    headers = setup_and_login(client)
    doc = _create_doc(client, headers, title="原子性文档", content_md="回滚前原始正文内容。")
    extra = {"title": "不应落库的新标题", "content_md": "不应落库的新正文。"} if via == "patch" else {}

    with mock.patch("app.docs.service.snapshot", side_effect=RuntimeError("snapshot disk fail")):
        with pytest.raises(RuntimeError, match="snapshot disk fail"):
            _finalize(client, headers, doc, via=via, **extra)

    after = client.get(f"/api/docs/{doc['id']}", headers=headers).json()
    assert after["status"] == "revising"
    assert after["title"] == "原子性文档"
    assert after["content_md"] == "回滚前原始正文内容。"
    assert after["content_revision"] == doc["content_revision"]
    assert after["sync_version"] == doc["sync_version"]
    assert after["latest_final_version"] is None
    assert len(_get_snapshots(client, headers, doc["id"])) == 1


def test_finalize_pending_items_and_version_conflict_guards(make_client) -> None:
    client = make_client(cowrite_auth_mode="password")
    headers = setup_and_login(client)
    doc = _create_doc(client, headers, title="防错文档", content_md="需要核对的第一段，以及第二段内容。")
    ann = _add_annotation(client, headers, doc, "第一段", 5, 8, "再精炼一点")
    cur = client.get(f"/api/docs/{doc['id']}", headers=headers).json()
    assert cur["pending_count"] == 1

    # Both write paths & legacy versionless call reject without confirm_pending
    for resp in (
        _finalize(client, headers, cur, via="status"),
        _finalize(client, headers, cur, via="patch"),
        _finalize(client, headers, cur, via="status", include_versions=False),
    ):
        assert resp.status_code == 409
        payload = resp.json()
        assert payload["error"] == "pending_review_items"
        assert payload["pending_count"] == 1
        assert payload["open_count"] == 1
        assert payload["proposed_count"] == 0
        assert payload["content_revision"] == cur["content_revision"]
        assert payload["sync_version"] == cur["sync_version"]
        assert payload["latest_final_version"] is None

    # confirm_pending=true requires both content_revision and sync_version
    for resp in (
        _patch_status(
            client,
            headers,
            doc["id"],
            status="finalized",
            confirm_pending=True,
            content_revision=cur["content_revision"],
        ),
        _patch_doc(client, headers, cur, status="finalized", confirm_pending=True),
    ):
        assert resp.status_code == 422
        assert resp.json()["error"] == "version_required"

    # Full-doc proposal bumps sync_version -> stale confirmation fails with sync_conflict
    after_prop = _submit_proposal(
        client, headers, cur, [{"mode": "full_doc", "text": "全文修订建议", "note": "整体优化"}]
    )
    assert after_prop["pending_count"] == 2
    assert after_prop["sync_version"] > cur["sync_version"]

    stale_sync = _finalize(client, headers, cur, via="status", confirm_pending=True)
    assert stale_sync.status_code == 409
    assert stale_sync.json()["error"] == "sync_conflict"
    assert stale_sync.json()["proposed_count"] == 1

    # Fresh confirmation succeeds without mutating annotations
    fdoc = _finalize(client, headers, after_prop, via="status", confirm_pending=True).json()
    assert fdoc["status"] == "finalized"
    assert fdoc["latest_final_version"] == 2
    assert fdoc["pending_count"] == 2
    by_id = {a["id"]: a for a in fdoc["annotations"]}
    assert by_id[ann["id"]]["status"] == "open"
    assert any(a["kind"] == "full_doc" and a["status"] == "proposed" for a in fdoc["annotations"])

    # Other transitions skip confirm_pending, still enforce revision/sync conflict checks
    assert (
        _patch_status(
            client,
            headers,
            doc["id"],
            status="revising",
            content_revision=fdoc["content_revision"],
            sync_version=fdoc["sync_version"] - 1,
        ).json()["error"]
        == "sync_conflict"
    )
    assert (
        _patch_status(
            client,
            headers,
            doc["id"],
            status="revising",
            content_revision=fdoc["content_revision"] + 5,
            sync_version=fdoc["sync_version"],
        ).json()["error"]
        == "revision_conflict"
    )
    pending = _patch_status(
        client,
        headers,
        doc["id"],
        status="pending_review",
        content_revision=fdoc["content_revision"],
        sync_version=fdoc["sync_version"],
    )
    assert pending.status_code == 200
    assert pending.json()["status"] == "pending_review"
    assert pending.json()["latest_final_version"] == 2

    # Legacy versionless status=finalized still works when no pending items exist
    clean_doc = _create_doc(client, headers, title="无待处理旧式", content_md="干净文档正文。")
    r_clean = _finalize(client, headers, clean_doc, via="status", include_versions=False)
    assert r_clean.status_code == 200
    assert r_clean.json()["latest_final_version"] == 2


def test_finalize_idempotent_retry_and_stale_retry_rejected(make_client) -> None:
    client = make_client(cowrite_auth_mode="password")
    headers = setup_and_login(client)
    doc = _create_doc(client, headers, title="幂等文档", content_md="固定正文内容。")

    f1 = _finalize(client, headers, doc, via="status").json()
    assert (f1["snapshot_count"], f1["latest_final_version"], f1["sync_version"]) == (2, 2, doc["sync_version"] + 1)

    # Pre-finalize sync_version rejected
    stale = _finalize(client, headers, doc, via="status")
    assert stale.status_code == 409
    assert stale.json()["error"] == "sync_conflict"

    # Retries (both paths & versionless) create no duplicate snapshot or sync bump
    for resp in (
        _finalize(client, headers, f1, via="status"),
        _finalize(client, headers, f1, via="status", include_versions=False),
        _finalize(client, headers, f1, via="patch"),
    ):
        assert resp.status_code == 200
        body = resp.json()
        assert (body["snapshot_count"], body["latest_final_version"], body["sync_version"]) == (
            2,
            2,
            f1["sync_version"],
        )

    # Reopen without edits and re-finalize => still no duplicate finalized snapshot
    reopened = _patch_status(
        client,
        headers,
        doc["id"],
        status="revising",
        content_revision=f1["content_revision"],
        sync_version=f1["sync_version"],
    ).json()
    assert reopened["status"] == "revising"
    assert reopened["latest_final_version"] == 2
    refinal = _finalize(client, headers, reopened, via="status").json()
    assert (refinal["status"], refinal["snapshot_count"], refinal["latest_final_version"]) == ("finalized", 2, 2)


def test_resume_revising_draft_isolation_second_final_and_restore(make_client) -> None:
    client = make_client(cowrite_auth_mode="password")
    headers = setup_and_login(client)
    fld = client.post("/api/folders", json={"name": "专题"}, headers=headers).json()

    v1_md = "第一版定稿重点内容。"
    v1_json = _make_highlight_doc_json("第一版定稿", "重点", "内容。")
    doc = _create_doc(client, headers, title="演进标题V1", content_md=v1_md)
    doc_id = doc["id"]
    with_marks = _patch_doc(client, headers, doc, doc_json=v1_json).json()
    fin1 = _finalize(client, headers, with_marks, via="status").json()
    v1_ver = fin1["latest_final_version"]
    v1_snap_id = _get_snapshots(client, headers, doc_id)[0]["id"]

    # Folder/tag metadata edits preserve finalized status
    meta1 = client.patch(
        f"/api/docs/{doc_id}/meta", json={"folder_id": fld["id"], "tags": ["定稿"]}, headers=headers
    ).json()
    assert meta1["status"] == "finalized"
    meta2 = _patch_doc(client, headers, meta1, tags=["定稿", "留存"]).json()
    assert meta2["status"] == "finalized"

    # Title/content edits flip finalized -> revising while keeping v1 final isolated
    title_edit = _patch_doc(client, headers, meta2, title="草稿标题V2").json()
    assert title_edit["status"] == "revising"
    draft_md = "第二版草稿内容，尚未定稿。"
    draft_edit = _patch_doc(client, headers, title_edit, content_md=draft_md).json()
    assert draft_edit["latest_final_version"] == v1_ver

    assert draft_md in client.get(f"/api/docs/{doc_id}/download?strip_marks=1", headers=headers).text
    dl_v1 = client.get(f"/api/docs/{doc_id}/finals/latest/download?strip_marks=1", headers=headers)
    assert dl_v1.status_code == 200
    assert dl_v1.text == v1_md
    assert "演进标题V1.md" in unquote(dl_v1.headers["content-disposition"])
    assert dl_v1.headers["x-cowrite-final-version"] == str(v1_ver)

    dl_v1_marks = client.get(f"/api/docs/{doc_id}/finals/latest/download?strip_marks=0", headers=headers)
    assert dl_v1_marks.status_code == 200
    assert "background-color:#ffef9f" in dl_v1_marks.text or "<mark" in dl_v1_marks.text

    # Second final leaves v1 snapshot downloadable
    fin2 = _finalize(client, headers, draft_edit, via="status").json()
    v2_ver = fin2["latest_final_version"]
    assert v2_ver > v1_ver
    dl_v2 = client.get(f"/api/docs/{doc_id}/finals/latest/download", headers=headers)
    assert dl_v2.text == draft_md
    assert dl_v2.headers["x-cowrite-final-version"] == str(v2_ver)
    assert client.get(f"/api/docs/{doc_id}/finals/{v1_snap_id}/download", headers=headers).text == v1_md

    # Restore v1 final backs up as before_restore and flips back to revising
    restored = client.post(
        f"/api/docs/{doc_id}/snapshots/{v1_snap_id}/restore",
        json={"revision": fin2["revision"], "content_revision": fin2["content_revision"]},
        headers=headers,
    ).json()
    assert (restored["status"], restored["content_md"], restored["latest_final_version"]) == ("revising", v1_md, v2_ver)
    snaps = _get_snapshots(client, headers, doc_id)
    assert snaps[0]["trigger"] == "before_restore"
    assert any(s["id"] == v1_snap_id and s["trigger"] == "finalized" for s in snaps)

    # Listing and /sync expose latest_final_version
    listed = next(item for item in client.get("/api/docs", headers=headers).json()["items"] if item["id"] == doc_id)
    assert listed["latest_final_version"] == v2_ver
    sync_info = client.get(
        f"/api/docs/{doc_id}/sync",
        params={"since_content_rev": restored["content_revision"], "since_sync_ver": restored["sync_version"] - 1},
        headers=headers,
    ).json()
    assert sync_info["latest_final_version"] == v2_ver

    # doc_json edit, annotation, and proposal each flip finalized -> revising
    re_fin = _finalize(client, headers, restored, via="status").json()
    alt_json = {
        "type": "doc",
        "content": [{"type": "paragraph", "content": [{"type": "text", "text": v1_md, "marks": [{"type": "bold"}]}]}],
    }
    json_edit = _patch_doc(client, headers, re_fin, doc_json=alt_json).json()
    assert json_edit["status"] == "revising"

    re_fin2 = _finalize(client, headers, json_edit, via="status").json()
    _add_annotation(client, headers, re_fin2, "第一版", 0, 3, "核对")
    cur_after_ann = client.get(f"/api/docs/{doc_id}", headers=headers).json()
    assert cur_after_ann["status"] == "revising"

    re_fin3 = _finalize(client, headers, cur_after_ann, via="status", confirm_pending=True).json()
    _submit_proposal(client, headers, re_fin3, [{"quote_text": "重点", "text": "核心", "note": "修订"}])
    assert client.get(f"/api/docs/{doc_id}", headers=headers).json()["status"] == "revising"


def test_final_download_permissions_anti_spoofing_filename_and_subpath(make_client) -> None:
    bp = "/cowrite"
    client = make_client(cowrite_auth_mode="password", base_path=bp)
    headers = setup_and_login(client, base_path=bp)
    read_headers = _create_bot_token(client, headers, "ReaderBot", ["docs:read"], base_path=bp)
    write_headers = _create_bot_token(client, headers, "WriterOnly", ["docs:write"], base_path=bp)
    both_headers = _create_bot_token(client, headers, "FullBot", ["docs:read", "docs:write"], base_path=bp)

    # Unfinalized doc with initial/manual snapshots cannot spoof finalized downloads
    draft = _create_doc(client, headers, title="未定稿", content_md="只有草稿和手动快照。", base_path=bp)
    assert draft["latest_final_version"] is None
    client.post(
        f"{bp}/api/docs/{draft['id']}/snapshots",
        json={"revision": draft["revision"], "content_revision": draft["content_revision"]},
        headers=headers,
    )
    draft_snaps = _get_snapshots(client, headers, draft["id"], base_path=bp)
    for url in (
        f"{bp}/api/docs/{draft['id']}/finals/latest/download",
        *(f"{bp}/api/docs/{draft['id']}/finals/{s['id']}/download" for s in draft_snaps),
    ):
        resp = client.get(url, headers=headers)
        assert resp.status_code == 404
        assert resp.json()["error"] == "final_not_found"

    # Unsafe title sanitization + cross-doc snapshot rejection + auth matrix
    other = _create_doc(client, headers, title="../foo:bar?.md", content_md="安全文件名测试正文。", base_path=bp)
    _finalize(client, headers, other, via="status", base_path=bp)
    other_final_id = _get_snapshots(client, headers, other["id"], base_path=bp)[0]["id"]

    cross = client.get(f"{bp}/api/docs/{draft['id']}/finals/{other_final_id}/download", headers=headers)
    assert cross.status_code == 404
    assert cross.json()["error"] == "final_not_found"

    latest_resp = client.get(f"{bp}/api/docs/{other['id']}/finals/latest/download", headers=headers)
    assert latest_resp.status_code == 200
    assert latest_resp.text == "安全文件名测试正文。"
    disp = unquote(latest_resp.headers["content-disposition"])
    assert ".." not in disp and "?" not in disp and ":" not in disp
    assert "/" not in disp.split("filename=")[-1].split(";")[0]

    assert (
        client.get(f"{bp}/api/docs/{other['id']}/finals/{other_final_id}/download", headers=headers).status_code == 200
    )
    assert client.get(f"{bp}/api/docs/{other['id']}/finals/latest/download", headers=read_headers).status_code == 200
    assert client.get(f"{bp}/api/docs/{other['id']}/finals/latest/download", headers=write_headers).status_code == 403
    assert (
        client.get(f"{bp}/api/docs/{other['id']}/finals/{other_final_id}/download", headers=both_headers).status_code
        == 403
    )

    anon = make_client(cowrite_auth_mode="password", base_path=bp, data_dir=client.app.state.settings.data_dir)
    assert anon.get(f"{bp}/api/docs/{other['id']}/finals/latest/download").status_code == 401
    assert anon.get(f"{bp}/api/docs/{other['id']}/finals/{other_final_id}/download").status_code == 401


def test_local_mode_rejects_bot_token_on_historical_final_download(make_client) -> None:
    client = make_client(cowrite_auth_mode="local")
    headers = {"X-Requested-With": "cowrite"}
    doc = _create_doc(client, headers, title="本机模式定稿", content_md="本机模式正文内容。")
    _finalize(client, headers, doc, via="status")
    snap_id = _get_snapshots(client, headers, doc["id"])[0]["id"]
    bot_headers = _create_bot_token(client, headers, "LocalBot", ["docs:read", "docs:write"])

    assert client.get(f"/api/docs/{doc['id']}/finals/latest/download", headers=bot_headers).status_code == 200
    assert client.get(f"/api/docs/{doc['id']}/finals/{snap_id}/download", headers=bot_headers).status_code == 403
    assert client.get(f"/api/docs/{doc['id']}/finals/{snap_id}/download").status_code == 200


def test_migration_0002_legacy_finalized_retention_and_idempotency(tmp_data_dir: Path) -> None:
    db_path = tmp_data_dir / "legacy.db"
    _seed_v1_db(db_path)

    past_ts = "2025-01-01T00:00:00+00:00"
    legacy_json = json.dumps(_make_highlight_doc_json("旧版", "定稿", "正文。"), ensure_ascii=False)
    conn = sqlite.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO docs(id,title,content_md,base_content_md,doc_json,status,source_type,"
            "revision,content_revision,sync_version,created_at,updated_at) "
            "VALUES('doc_leg','旧版定稿标题','旧版定稿正文。','旧版基准。',?,'finalized','manual',3,3,5,?,?)",
            (legacy_json, past_ts, past_ts),
        )
        conn.execute(
            "INSERT INTO doc_snapshots(id,doc_id,version_no,trigger,title,content_md,base_content_md,doc_json,meta_json,created_at) "
            "VALUES('snap_init_1','doc_leg',1,'initial','旧版初稿','旧版初稿正文','旧版初稿正文',NULL,NULL,?)",
            (past_ts,),
        )
        conn.execute(
            "INSERT INTO docs(id,title,content_md,base_content_md,doc_json,status,source_type,"
            "revision,content_revision,sync_version,created_at,updated_at) "
            "VALUES('doc_rev','普通草稿','草稿内容','草稿内容',NULL,'revising','manual',1,1,1,?,?)",
            (past_ts, past_ts),
        )
        conn.commit()
    finally:
        conn.close()

    before = datetime.now(UTC) - timedelta(seconds=2)
    assert sqlite.init(db_path, Clock()) == [2, 3, 4, 5, 6, 7, 8, 9]
    after = datetime.now(UTC) + timedelta(seconds=2)

    conn = sqlite.connect(db_path)
    try:
        doc_row = conn.execute("SELECT * FROM docs WHERE id='doc_leg'").fetchone()
        assert (
            doc_row["title"],
            doc_row["content_md"],
            doc_row["base_content_md"],
            doc_row["revision"],
            doc_row["content_revision"],
            doc_row["sync_version"],
            doc_row["updated_at"],
        ) == ("旧版定稿标题", "旧版定稿正文。", "旧版基准。", 3, 3, 5, past_ts)

        fin_snaps = conn.execute(
            "SELECT * FROM doc_snapshots WHERE doc_id='doc_leg' AND trigger='finalized'"
        ).fetchall()
        assert len(fin_snaps) == 1
        snap = fin_snaps[0]
        assert (snap["version_no"], snap["title"], snap["content_md"], snap["base_content_md"], snap["doc_json"]) == (
            2,
            "旧版定稿标题",
            "旧版定稿正文。",
            "旧版基准。",
            legacy_json,
        )
        assert json.loads(snap["meta_json"])["summary"] == "旧版定稿留存"
        assert snap["created_at"] != past_ts
        assert before <= parse_iso(snap["created_at"]) <= after

        assert (
            conn.execute("SELECT * FROM doc_snapshots WHERE doc_id='doc_rev' AND trigger='finalized'").fetchall() == []
        )

        # Re-running the migration SQL directly must stay idempotent
        mig_sql = (Path(__file__).resolve().parents[1] / "migrations" / "0002_finalize_snapshots.sql").read_text(
            encoding="utf-8"
        )
        conn.executescript(mig_sql)
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM doc_snapshots WHERE doc_id='doc_leg' AND trigger='finalized'"
            ).fetchone()[0]
            == 1
        )
    finally:
        conn.close()
