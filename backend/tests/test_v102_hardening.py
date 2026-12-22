"""Regression tests for CoWrite v1.0.2 Codex 6.3 hardening fixes."""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from unittest import mock

import pytest
from conftest import setup_and_login

from app import __version__
from app.clock import Clock
from app.core.llm_config import EffectiveLLMConfig
from app.db import sqlite
from app.docs import document, markdown_json, service
from app.docs.schemas import Proposal


def _parse_sse(raw: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for block in raw.strip().split("\n\n"):
        if not block.strip():
            continue
        event_name = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
        if data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


def _fake_llm_cfg() -> EffectiveLLMConfig:
    return EffectiveLLMConfig(
        base_url="https://llm.example.test/v1",
        api_key="test-key",
        fast_model="fast-model",
        strong_model="strong-model",
        timeout_s=30,
        source="env",
    )


def test_item06_proposal_overwrite_bumps_version_and_blocks_stale_accept(make_client) -> None:
    client = make_client(cowrite_auth_mode="password")
    headers = setup_and_login(client)

    doc = client.post("/api/docs", json={"title": "提案版本", "content_md": "ABCD"}, headers=headers).json()
    doc_id = doc["id"]

    # Create local annotation on 'A'
    ann = client.post(
        f"/api/docs/{doc_id}/annotations",
        json={
            "revision": doc["revision"],
            "content_revision": doc["content_revision"],
            "kind": "modify",
            "quote_text": "A",
            "start": 0,
            "end": 1,
            "instruction": "替换首字",
        },
        headers=headers,
    ).json()
    assert ann["version"] == 1

    # Submit first proposal A -> X (version 1 -> 2)
    p1 = client.post(
        f"/api/docs/{doc_id}/proposals",
        json={
            "revision": doc["revision"],
            "content_revision": doc["content_revision"],
            "model": "bot",
            "proposals": [{"annotation_id": ann["id"], "text": "X", "note": "首版"}],
        },
        headers=headers,
    ).json()
    v1 = next(a["version"] for a in p1["annotations"] if a["id"] == ann["id"])
    assert v1 == 2

    # Overwrite with second proposal A -> Y (version 2 -> 3)
    p2 = client.post(
        f"/api/docs/{doc_id}/proposals",
        json={
            "revision": doc["revision"],
            "content_revision": doc["content_revision"],
            "model": "bot",
            "proposals": [{"annotation_id": ann["id"], "text": "Y", "note": "二版"}],
        },
        headers=headers,
    ).json()
    v2 = next(a["version"] for a in p2["annotations"] if a["id"] == ann["id"])
    assert v2 == 3

    # Single accept with stale version v1 must fail with 409 proposal_stale
    stale_acc = client.patch(
        f"/api/docs/{doc_id}/annotations/{ann['id']}",
        json={
            "revision": p2["revision"],
            "content_revision": p2["content_revision"],
            "action": "accept",
            "expected_version": v1,
        },
        headers=headers,
    )
    assert stale_acc.status_code == 409
    assert stale_acc.json()["error"] == "proposal_stale"
    assert stale_acc.json()["current_version"] == v2
    assert client.get(f"/api/docs/{doc_id}", headers=headers).json()["content_md"] == "ABCD"

    # Single reject with stale version must also fail with 409 proposal_stale
    stale_rej = client.patch(
        f"/api/docs/{doc_id}/annotations/{ann['id']}",
        json={
            "revision": p2["revision"],
            "content_revision": p2["content_revision"],
            "action": "reject",
            "expected_version": v1,
        },
        headers=headers,
    )
    assert stale_rej.status_code == 409
    assert stale_rej.json()["error"] == "proposal_stale"

    # Batch accept with stale expected_versions must fail with 409 proposal_stale
    stale_batch = client.post(
        f"/api/docs/{doc_id}/annotations/batch",
        json={
            "revision": p2["revision"],
            "content_revision": p2["content_revision"],
            "action": "accept",
            "annotation_ids": [ann["id"]],
            "expected_versions": {ann["id"]: v1},
        },
        headers=headers,
    )
    assert stale_batch.status_code == 409
    assert stale_batch.json()["error"] == "proposal_stale"
    assert client.get(f"/api/docs/{doc_id}", headers=headers).json()["content_md"] == "ABCD"

    # Accept with fresh version succeeds and applies Y
    ok_acc = client.patch(
        f"/api/docs/{doc_id}/annotations/{ann['id']}",
        json={
            "revision": p2["revision"],
            "content_revision": p2["content_revision"],
            "action": "accept",
            "expected_version": v2,
        },
        headers=headers,
    )
    assert ok_acc.status_code == 200
    assert ok_acc.json()["content_md"] == "YBCD"

    # Fresh full_doc proposal starts at version 1 (preserving partial-accept UI heuristics)
    cur = ok_acc.json()
    full_doc_res = client.post(
        f"/api/docs/{doc_id}/proposals",
        json={
            "revision": cur["revision"],
            "content_revision": cur["content_revision"],
            "model": "bot",
            "proposals": [{"mode": "full_doc", "text": "ZBCD", "note": "全文"}],
        },
        headers=headers,
    ).json()
    full_ann = next(a for a in full_doc_res["annotations"] if a["kind"] == "full_doc")
    assert full_ann["version"] == 1


def test_item08_semantic_marks_skip_image_alt_link_url_and_fence_info(make_client) -> None:
    # Exact Codex 6.3 reproduction: ![same](pic.png)same -> mark MUST land on [16, 20)
    md = "![same](pic.png)same"
    tree = markdown_json.parse(md, [])
    para = tree["content"][0]
    assert para["content"][0]["type"] == "image"
    para["content"][1]["marks"] = [{"type": "highlight", "attrs": {"color": "#ffe0db"}}]

    marks = document.semantic_marks(tree, md)
    assert len(marks) == 1
    assert marks[0]["start"] == 16
    assert marks[0]["end"] == 20
    assert md[marks[0]["start"] : marks[0]["end"]] == "same"

    exported = document.export_markdown(md, tree, keep=True)
    assert exported.startswith("![same](pic.png)<span ")
    assert "![<span" not in exported

    # Link destination/title & nested linked image must never absorb marks
    md_link = '[click](https://example.com/same "same") same'
    tree_link = markdown_json.parse(md_link, [])
    tree_link["content"][0]["content"][-1]["marks"] = [{"type": "highlight", "attrs": {"color": "#ffe0db"}}]
    link_marks = document.semantic_marks(tree_link, md_link)
    assert len(link_marks) == 1
    assert link_marks[0]["start"] >= md_link.index(")") + 1
    assert md_link[link_marks[0]["start"] : link_marks[0]["end"]] == " same"

    md_nested = "[![same](same.png)](https://same.test)same"
    tree_nested = markdown_json.parse(md_nested, [])
    tree_nested["content"][0]["content"][-1]["marks"] = [{"type": "highlight", "attrs": {"color": "#ffe0db"}}]
    nested_marks = document.semantic_marks(tree_nested, md_nested)
    assert len(nested_marks) == 1
    assert nested_marks[0]["start"] == md_nested.rfind("same")

    # Fence info string must be skipped
    md_fence = "```same\nsame\n```\n\nsame"
    tree_fence = markdown_json.parse(md_fence, [])
    tree_fence["content"][1]["content"][0]["marks"] = [{"type": "highlight", "attrs": {"color": "#ffe0db"}}]
    fence_marks = document.semantic_marks(tree_fence, md_fence)
    assert len(fence_marks) == 1
    assert fence_marks[0]["start"] == md_fence.rfind("same")

    # End-to-end API mark_index proposal replaces ONLY trailing same
    client = make_client(cowrite_auth_mode="password")
    headers = setup_and_login(client)
    created = client.post("/api/docs", json={"title": "图片标记", "content_md": md}, headers=headers).json()
    saved = client.patch(
        f"/api/docs/{created['id']}",
        json={
            "revision": created["revision"],
            "content_revision": created["content_revision"],
            "content_md": md,
            "doc_json": tree,
        },
        headers=headers,
    ).json()
    prop = client.post(
        f"/api/docs/{created['id']}/proposals",
        json={
            "revision": saved["revision"],
            "content_revision": saved["content_revision"],
            "model": "bot",
            "proposals": [{"mark_index": 1, "text": "UPDATED", "note": "仅改正文"}],
        },
        headers=headers,
    ).json()
    ann = prop["annotations"][0]
    assert (ann["start"], ann["end"]) == (16, 20)
    accepted = client.patch(
        f"/api/docs/{created['id']}/annotations/{ann['id']}",
        json={
            "revision": prop["revision"],
            "content_revision": prop["content_revision"],
            "action": "accept",
            "expected_version": ann["version"],
        },
        headers=headers,
    ).json()
    assert accepted["content_md"] == "![same](pic.png)UPDATED"

    # Unprovable mark location (text not inside any valid body span) rejects mark_index with 409
    bad_tree = {
        "type": "doc",
        "content": [
            {
                "type": "paragraph",
                "content": [
                    {
                        "type": "text",
                        "text": "pic.png",
                        "marks": [{"type": "highlight", "attrs": {"color": "#ffe0db"}}],
                    }
                ],
            }
        ],
    }
    bad_marks = document.semantic_marks(bad_tree, md)
    assert len(bad_marks) == 1
    assert bad_marks[0]["start"] is None
    conn = sqlite.connect(client.app.state.settings.resolved_db_path)
    try:
        conn.execute("UPDATE docs SET doc_json=? WHERE id=?", (json.dumps(bad_tree), created["id"]))
        conn.commit()
        with pytest.raises(Exception) as exc_info:
            service.store_proposals(
                conn,
                created["id"],
                accepted["revision"],
                [Proposal(mark_index=1, text="NOPE")],
                "bot",
                client.app.state.settings,
                Clock(),
                content_revision=accepted["content_revision"],
            )
        assert getattr(exc_info.value, "code", None) == "anchor_changed"
    finally:
        conn.close()


def test_item11_unwritable_data_dir_gives_clear_error(tmp_path: Path) -> None:
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("root bypasses POSIX chmod 0555")
    ro_dir = tmp_path / "readonly_data"
    ro_dir.mkdir()
    os.chmod(ro_dir, 0o555)  # noqa: S103 - test read-only directory failure
    try:
        with pytest.raises(PermissionError) as exc_info:
            sqlite.init(ro_dir / "cowrite.db", Clock())
        msg = str(exc_info.value)
        assert "chown 10001:10001 data" in msg
        assert "cowrite_data:/data" in msg
    finally:
        os.chmod(ro_dir, 0o755)  # noqa: S103 - restore temp dir for cleanup


def test_item18_multiline_diff_701_to_723_reconstructs_trailing_char() -> None:
    old = "A" * 350 + "\n" + "B" * 350
    new = "\n" + "C" * 240 + "\n" + "D" * 240 + "\n" + "E" * 239 + "Z"
    assert len(old) == 701
    assert len(new) == 723

    ops = document.opcodes(old, new)
    cur_b = 0
    cur_a = 0
    rebuilt = []
    for tag, i1, i2, j1, j2 in ops:
        assert i1 == cur_b and j1 == cur_a
        if tag == "equal":
            assert old[i1:i2] == new[j1:j2]
        rebuilt.append(new[j1:j2])
        cur_b, cur_a = i2, j2
    assert cur_b == len(old)
    assert cur_a == len(new)
    assert "".join(rebuilt) == new

    tree = document.remap_json(None, old, new)
    flat = "".join(n.get("text", "") for blk in tree["content"] for n in blk.get("content", []))
    assert flat.endswith("Z")


def test_item23_clean_export_preserves_code_frontmatter_and_non_review_html(make_client) -> None:
    sample = (
        "---\n"
        'title: "<span>标题</span>"\n'
        "---\n\n"
        '普通 <span>例</span> 与 <span class="badge">徽章</span> 以及 <!-- normal comment -->。\n\n'
        '审阅 <span style="color:red">标红</span>、<span data-cowrite-mark="true" style="background-color:#ffef9f">黄底</span>、'
        "<mark>高亮</mark>、<u>下划线</u>、<!-- cowrite internal -->。\n\n"
        "行内代码 `<span>例</span>` 和 `<mark>x</mark>`。\n\n"
        "```html\n"
        "<span>例</span>\n"
        '<span style="color:red">代码内红字</span>\n'
        "<!-- cowrite code comment -->\n"
        "```\n"
    )
    cleaned = document.strip_review_marks(sample)
    assert 'title: "<span>标题</span>"' in cleaned
    assert "普通 <span>例</span>" in cleaned
    assert '<span class="badge">徽章</span>' in cleaned
    assert "<!-- normal comment -->" in cleaned
    assert "行内代码 `<span>例</span>` 和 `<mark>x</mark>`" in cleaned
    assert "```html\n<span>例</span>\n" in cleaned
    assert '<span style="color:red">代码内红字</span>' in cleaned
    assert "<!-- cowrite code comment -->" in cleaned
    assert "审阅 标红、黄底、高亮、下划线、。" in cleaned

    # Round-trip keep=True -> strip_review_marks keeps exact prose & code HTML
    tree = markdown_json.parse(sample, [])
    tree["content"][1]["content"][0]["marks"] = [{"type": "highlight", "attrs": {"color": "#ccf1dd"}}]
    kept = document.export_markdown(sample, tree, keep=True)
    assert 'data-cowrite-mark="true"' in kept
    assert "<!-- cowrite code comment -->" in kept
    assert document.strip_review_marks(kept) == cleaned

    # Download endpoint parity
    client = make_client(cowrite_auth_mode="password")
    headers = setup_and_login(client)
    doc = client.post("/api/docs", json={"title": "纯净导出", "content_md": sample}, headers=headers).json()
    dl = client.get(f"/api/docs/{doc['id']}/download?strip_marks=1")
    assert dl.status_code == 200
    assert dl.content.decode("utf-8") == cleaned


def test_item24_remap_json_600_paragraphs_benchmark() -> None:
    paras = [f"段{i}: abcdefghijklmno pqrstuvwxyz" for i in range(600)]
    old = "\n\n".join(paras)
    new = "\n\n".join(p.replace("abc", "xyz", 1) for p in paras)
    tree = markdown_json.parse(old, [])
    # Add a review highlight mark on paragraph 100's untouched suffix so mark retention is verified
    tree["content"][100]["content"][0]["marks"] = [{"type": "highlight", "attrs": {"color": "#ffef9f"}}]

    t0 = time.perf_counter()
    rebuilt = document.remap_json(tree, old, new)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert elapsed_ms < 150.0, f"600-para remap_json took {elapsed_ms:.1f}ms"
    assert len(rebuilt["content"]) == 600
    assert rebuilt["content"][0]["content"][0]["text"] == "段0: xyzdefghijklmno pqrstuvwxyz"
    assert rebuilt["content"][599]["content"][0]["text"] == "段599: xyzdefghijklmno pqrstuvwxyz"
    assert rebuilt["content"][100]["content"][0].get("marks") == [{"type": "highlight", "attrs": {"color": "#ffef9f"}}]

    # Structural edit fallback keeps untouched review marks in single pass
    struct_new = "# 新标题\n\n" + new
    rebuilt_struct = document.remap_json(tree, old, struct_new)
    marks_after = document.semantic_marks(rebuilt_struct, struct_new)
    assert any(m["type"] == "yellow" for m in marks_after)


def test_item27_and_28_sse_revise_contract_and_strict_parsing(make_client) -> None:
    client = make_client(cowrite_auth_mode="password")
    headers = setup_and_login(client)
    doc = client.post(
        "/api/docs", json={"title": "流式修订", "content_md": "第一段原文，第二段待删。"}, headers=headers
    ).json()
    doc_id = doc["id"]
    a1 = client.post(
        f"/api/docs/{doc_id}/annotations",
        json={
            "revision": doc["revision"],
            "content_revision": doc["content_revision"],
            "kind": "modify",
            "quote_text": "第一段原文",
            "start": 0,
            "end": 5,
            "instruction": "润色",
        },
        headers=headers,
    ).json()
    a2 = client.post(
        f"/api/docs/{doc_id}/annotations",
        json={
            "revision": doc["revision"],
            "content_revision": doc["content_revision"],
            "kind": "delete",
            "quote_text": "第二段待删",
            "start": 6,
            "end": 11,
            "instruction": "删除",
        },
        headers=headers,
    ).json()

    async def stream_chunks(chunks: list[str]):
        for c in chunks:
            yield c

    with mock.patch("app.api.docs.resolve_llm_config", return_value=_fake_llm_cfg()):
        # 1. Empty / missing-text output emits error (llm_empty) with NO done event
        with mock.patch(
            "app.api.docs.llm_client.generate",
            return_value=stream_chunks(
                [
                    json.dumps({"annotation_id": a1["id"], "note": "missing text"}) + "\n",
                    json.dumps({"annotation_id": a1["id"], "text": None, "note": "null text"}) + "\n",
                ]
            ),
        ):
            r = client.post(
                f"/api/docs/{doc_id}/revise",
                json={
                    "revision": doc["revision"],
                    "content_revision": doc["content_revision"],
                    "annotation_ids": [a1["id"]],
                    "model": "fast",
                },
                headers=headers,
            )
            assert r.status_code == 200
            evts = _parse_sse(r.text)
            names = [n for n, _ in evts]
            assert "done" not in names
            assert "proposal" not in names
            assert names.count("proposal_error") == 2
            err_evt = next(d for n, d in evts if n == "error")
            assert err_evt["code"] == "llm_empty"
            assert err_evt["status"] == 503

        # 2. Valid modify + explicit empty delete + unexpected ID + duplicate ID
        lines = [
            json.dumps({"annotation_id": "ann_unknown", "text": "x", "note": "bad"}) + "\n",
            json.dumps({"annotation_id": a1["id"], "text": "第一段精修", "note": "更自然"}) + "\n",
            json.dumps({"annotation_id": a1["id"], "text": "第一段重复覆盖", "note": "dup"}) + "\n",
            json.dumps({"annotation_id": a2["id"], "text": "", "note": "确认删除"}) + "\n",
        ]
        with mock.patch("app.api.docs.llm_client.generate", return_value=stream_chunks(lines)):
            r2 = client.post(
                f"/api/docs/{doc_id}/revise",
                json={
                    "revision": doc["revision"],
                    "content_revision": doc["content_revision"],
                    "annotation_ids": [a1["id"], a2["id"]],
                    "model": "fast",
                },
                headers=headers,
            )
            evts2 = _parse_sse(r2.text)
            props = [d for n, d in evts2 if n == "proposal"]
            perrs = [d for n, d in evts2 if n == "proposal_error"]
            assert len(props) == 2
            assert props[0]["annotation"]["id"] == a1["id"]
            assert props[0]["annotation"]["proposal_text"] == "第一段精修"
            assert props[1]["annotation"]["id"] == a2["id"]
            assert props[1]["annotation"]["proposal_text"] == ""
            assert {e["code"] for e in perrs} == {"unexpected_annotation_id", "duplicate_proposal"}
            done_evt = next(d for n, d in evts2 if n == "done")
            assert done_evt["saved"] == 2
            assert done_evt["error_count"] == 2

        # 3. Mid-stream revision_conflict emits error event with status=409 and code=revision_conflict
        def bump_and_yield():
            conn = sqlite.connect(client.app.state.settings.resolved_db_path)
            try:
                conn.execute(
                    "UPDATE docs SET content_revision=content_revision+1, revision=revision+1 WHERE id=?",
                    (doc_id,),
                )
                conn.commit()
            finally:
                conn.close()
            return stream_chunks([json.dumps({"annotation_id": a1["id"], "text": "冲突稿", "note": "n"}) + "\n"])

        with mock.patch("app.api.docs.llm_client.generate", side_effect=lambda *args, **kwargs: bump_and_yield()):
            r3 = client.post(
                f"/api/docs/{doc_id}/revise",
                json={
                    "revision": doc["revision"],
                    "content_revision": doc["content_revision"],
                    "annotation_ids": [a1["id"]],
                    "model": "fast",
                },
                headers=headers,
            )
            evts3 = _parse_sse(r3.text)
            err3 = next(d for n, d in evts3 if n == "error")
            assert err3["code"] == "revision_conflict"
            assert err3["status"] == 409
            assert "done" not in [n for n, _ in evts3]


def test_item33_and_36_version_parity_and_compose_config(make_client) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    target = "1.4.0"
    assert __version__ == target
    client = make_client(cowrite_auth_mode="password")
    assert client.get("/api/healthz").json()["version"] == target

    version_line = rf'^version\s*=\s*"{re.escape(target)}"$'
    assert re.search(version_line, (repo_root / "backend/pyproject.toml").read_text(), re.M)
    assert re.search(version_line, (repo_root / "pyproject.toml").read_text(), re.M)
    assert json.loads((repo_root / "frontend/package.json").read_text())["version"] == target
    assert 'VERSION = "1.4.0"' in (repo_root / "cli/cowrite.py").read_text()
    assert 'VERSION = "1.4.0"' in (repo_root / "backend/app/cli_assets/cowrite.py").read_text()

    compose = (repo_root / "docker-compose.yml").read_text()
    assert f"image: cowrite:{target}" in compose
    assert "cowrite_data:/data" in compose
    assert "volumes:\n  cowrite_data:" in compose
    for env_key in (
        "COWRITE_AUTH_MODE",
        "BASE_PATH",
        "PUBLIC_BASE_URL",
        "COOKIE_SECURE",
        "COWRITE_ADMIN_USER",
        "COWRITE_ADMIN_PASSWORD",
        "APP_SECRET_KEY",
        "OIDC_ENABLED",
        "OIDC_ALLOWED_EMAILS",
    ):
        assert f"${{{env_key}:" in compose, f"missing {env_key} mapping in docker-compose.yml"


def test_rereview_p1_atomic_save_snapshot_before_commit(tmp_path: Path, fake_dist: Path) -> None:
    from app.config import Settings
    from app.docs.schemas import Create, Patch

    settings = Settings(data_dir=tmp_path / "data", frontend_dist_dir=fake_dist, cowrite_auth_mode="password")
    db_path = settings.resolved_db_path
    clock = Clock()
    sqlite.init(db_path, clock)
    conn1 = sqlite.connect(db_path)
    conn2 = sqlite.connect(db_path)
    try:
        created = service.create(conn1, Create(title="并发", content_md="A"), "manual", settings, clock)
        doc_id = created["id"]

        in_tx_seen: list[bool] = []
        orig_detail = service.detail

        def spy_detail(db, d_id, st, *, undo_snapshot_id=None):
            in_tx_seen.append(db.in_transaction)
            return orig_detail(db, d_id, st, undo_snapshot_id=undo_snapshot_id)

        with mock.patch("app.docs.service.detail", side_effect=spy_detail):
            saved_b = service.save(
                conn1,
                doc_id,
                Patch(revision=1, content_revision=1, content_md="B"),
                settings,
                clock,
            )
        # detail() MUST execute while the write transaction is still open (before commit)
        assert in_tx_seen == [True]
        assert saved_b["content_md"] == "B"
        assert saved_b["content_revision"] == 2

        # Another writer committing C/3 afterwards cannot retroactively change saved_b
        saved_c = service.save(
            conn2,
            doc_id,
            Patch(revision=2, content_revision=2, content_md="C"),
            settings,
            clock,
        )
        assert saved_c["content_md"] == "C"
        assert saved_c["content_revision"] == 3
        assert saved_b["content_md"] == "B"
        assert saved_b["content_revision"] == 2
    finally:
        conn1.close()
        conn2.close()


def test_rereview_p1_item08_entity_fake_image_and_task_checkbox(make_client) -> None:
    client = make_client(cowrite_auth_mode="password")
    headers = setup_and_login(client)

    cases = [
        (
            "plain_image",
            "![same](pic.png)same",
            16,
            20,
            "same",
            "![same](pic.png)changed",
            "![same](pic.png)<span ",
        ),
        (
            "entity_and_fake_image",
            "![not] &amp; ![same](pic.png)same",
            29,
            33,
            "same",
            "![not] &amp; ![same](pic.png)changed",
            "![not] &amp; ![same](pic.png)<span ",
        ),
        (
            "task_checkbox",
            "- [x] x",
            6,
            7,
            "x",
            "- [x] changed",
            "- [x] <span ",
        ),
    ]

    for label, md, exp_s, exp_e, exp_text, exp_accepted, exp_export_prefix in cases:
        tree = markdown_json.parse(md, [])

        def mark_last_text(node: dict) -> bool:
            if node.get("type") == "text" and node.get("text"):
                node["marks"] = [{"type": "highlight", "attrs": {"color": "#ffe0db"}}]
                return True
            for child in reversed(node.get("content", [])):
                if mark_last_text(child):
                    return True
            return False

        assert mark_last_text(tree), label
        marks = document.semantic_marks(tree, md)
        assert len(marks) == 1, label
        assert (marks[0]["start"], marks[0]["end"]) == (exp_s, exp_e), (label, marks)
        assert md[exp_s:exp_e] == exp_text, label

        exported = document.export_markdown(md, tree, keep=True)
        assert exported.startswith(exp_export_prefix), (label, exported)

        doc = client.post("/api/docs", json={"title": label, "content_md": md}, headers=headers).json()
        saved = client.patch(
            f"/api/docs/{doc['id']}",
            json={
                "revision": doc["revision"],
                "content_revision": doc["content_revision"],
                "content_md": md,
                "doc_json": tree,
            },
            headers=headers,
        ).json()
        prop = client.post(
            f"/api/docs/{doc['id']}/proposals",
            json={
                "revision": saved["revision"],
                "content_revision": saved["content_revision"],
                "model": "bot",
                "proposals": [{"mark_index": 1, "text": "changed", "note": "fix"}],
            },
            headers=headers,
        ).json()
        ann = prop["annotations"][0]
        assert (ann["start"], ann["end"]) == (exp_s, exp_e), (label, ann)
        accepted = client.patch(
            f"/api/docs/{doc['id']}/annotations/{ann['id']}",
            json={
                "revision": prop["revision"],
                "content_revision": prop["content_revision"],
                "action": "accept",
                "expected_version": ann["version"],
            },
            headers=headers,
        ).json()
        assert accepted["content_md"] == exp_accepted, (label, accepted["content_md"])


def test_rereview_p2_item23_strict_style_indented_code_and_cross_code_stack() -> None:
    sample = (
        '<span style="color:blue">info</span>\n\n    <mark>test</mark>\n\n<span style="color:red">a `code` b</span>\n'
    )
    cleaned = document.strip_review_marks(sample)
    assert '<span style="color:blue">info</span>' in cleaned
    assert "    <mark>test</mark>" in cleaned
    assert cleaned.endswith("a `code` b\n")
    assert cleaned.count("</span>") == 1


def test_rereview_p2_item24_html_heavy_600_paragraphs_fast() -> None:
    paras = [f"段{i}: <span>a</span> <span>b</span> abcdefghijklmno" for i in range(600)]
    old = "\n\n".join(paras)
    new = "\n\n".join(p.replace("abc", "xyz", 1) for p in paras)
    tree = markdown_json.parse(old, [])
    t0 = time.perf_counter()
    rebuilt = document.remap_json(tree, old, new)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert elapsed_ms < 150.0, f"600 HTML-heavy paras remap_json took {elapsed_ms:.1f}ms"
    assert len(rebuilt["content"]) == 600
    assert any("xyzdefghijklmno" in n.get("text", "") for n in rebuilt["content"][599]["content"])


def test_rereview_p2_item27_sse_full_doc_returns_exact_inserted_id(make_client) -> None:
    client = make_client(cowrite_auth_mode="password")
    headers = setup_and_login(client)
    doc = client.post("/api/docs", json={"title": "全文ID", "content_md": "原始全文"}, headers=headers).json()
    doc_id = doc["id"]

    # Force same-second timestamps and reverse alphabetical IDs: ann_z inserted first, ann_a second
    ids_iter = iter(["ann_z", "prop_1", "ann_a", "prop_2"])
    fixed_clock = Clock()
    client.app.state.clock = fixed_clock

    async def stream_chunks(chunks: list[str]):
        for c in chunks:
            yield c

    with (
        mock.patch.object(fixed_clock, "now_iso", return_value="2026-01-01T00:00:00+00:00"),
        mock.patch("app.docs.service.uid", side_effect=lambda prefix: next(ids_iter)),
        mock.patch("app.api.docs.resolve_llm_config", return_value=_fake_llm_cfg()),
    ):
        # Seed first full_doc proposal ann_z with text X
        conn = sqlite.connect(client.app.state.settings.resolved_db_path)
        try:
            service.store_proposals(
                conn,
                doc_id,
                doc["revision"],
                [Proposal(mode="full_doc", text="X", note="first")],
                "bot",
                client.app.state.settings,
                fixed_clock,
                content_revision=doc["content_revision"],
            )
        finally:
            conn.close()

        # SSE full_doc revise inserts ann_a with text Y at the exact same timestamp
        with mock.patch(
            "app.api.docs.llm_client.generate",
            return_value=stream_chunks([json.dumps({"mode": "full_doc", "text": "Y", "note": "second"}) + "\n"]),
        ):
            resp = client.post(
                f"/api/docs/{doc_id}/revise",
                json={
                    "revision": doc["revision"],
                    "content_revision": doc["content_revision"],
                    "mode": "full_doc",
                    "global_instruction": "重写",
                    "model": "fast",
                },
                headers=headers,
            )
            assert resp.status_code == 200
            evts = _parse_sse(resp.text)
            prop_evt = next(d for n, d in evts if n == "proposal")
            assert prop_evt["annotation_id"] == "ann_a"
            assert prop_evt["annotation"]["id"] == "ann_a"
            assert prop_evt["annotation"]["proposal_text"] == "Y"


def test_final_p1_item08_html_entities_atomic_mapping_and_no_split(make_client) -> None:
    client = make_client(cowrite_auth_mode="password")
    headers = setup_and_login(client)
    red = [{"type": "highlight", "attrs": {"color": "#ffe0db"}}]
    yellow = [{"type": "highlight", "attrs": {"color": "#ffef9f"}}]

    # (a) "- [x] &#120; x": marking ONLY the first visible 'x' MUST map to &#120; [6, 12), NOT [13, 14)
    md_task_ent = "- [x] &#120; x"
    tree_first = markdown_json.parse(md_task_ent, [])
    para_first = tree_first["content"][0]["content"][0]["content"][0]
    para_first["content"] = [{"type": "text", "text": "x", "marks": red}, {"type": "text", "text": " x"}]
    marks_first = document.semantic_marks(tree_first, md_task_ent)
    assert len(marks_first) == 1
    assert (marks_first[0]["start"], marks_first[0]["end"]) == (6, 12)
    assert (marks_first[0]["start"], marks_first[0]["end"]) != (13, 14)
    assert md_task_ent[6:12] == "&#120;"

    exp_first = document.export_markdown(md_task_ent, tree_first, keep=True)
    assert "&#120;</span> x" in exp_first and exp_first.startswith("- [x] <span ")

    doc_a = client.post("/api/docs", json={"title": "task_entity", "content_md": md_task_ent}, headers=headers).json()
    saved_a = client.patch(
        f"/api/docs/{doc_a['id']}",
        json={
            "revision": doc_a["revision"],
            "content_revision": doc_a["content_revision"],
            "content_md": md_task_ent,
            "doc_json": tree_first,
        },
        headers=headers,
    ).json()
    prop_a = client.post(
        f"/api/docs/{doc_a['id']}/proposals",
        json={
            "revision": saved_a["revision"],
            "content_revision": saved_a["content_revision"],
            "model": "bot",
            "proposals": [{"mark_index": 1, "text": "changed", "note": "replace entity"}],
        },
        headers=headers,
    ).json()
    ann_a = prop_a["annotations"][0]
    assert (ann_a["start"], ann_a["end"]) == (6, 12)
    accepted_a = client.patch(
        f"/api/docs/{doc_a['id']}/annotations/{ann_a['id']}",
        json={
            "revision": prop_a["revision"],
            "content_revision": prop_a["content_revision"],
            "action": "accept",
            "expected_version": ann_a["version"],
        },
        headers=headers,
    ).json()
    assert accepted_a["content_md"] == "- [x] changed x"
    assert accepted_a["content_md"] != "- [x] &#120; changed"

    # Marking ONLY the second visible 'x' maps cleanly to [13, 14)
    tree_second = markdown_json.parse(md_task_ent, [])
    para_second = tree_second["content"][0]["content"][0]["content"][0]
    para_second["content"] = [{"type": "text", "text": "x "}, {"type": "text", "text": "x", "marks": red}]
    marks_second = document.semantic_marks(tree_second, md_task_ent)
    assert len(marks_second) == 1
    assert (marks_second[0]["start"], marks_second[0]["end"]) == (13, 14)

    # Replacing second 'x' preserves atomic red mark on &#120; without slicing
    tree_both = markdown_json.parse(md_task_ent, [])
    para_both = tree_both["content"][0]["content"][0]["content"][0]
    para_both["content"] = [
        {"type": "text", "text": "x", "marks": red},
        {"type": "text", "text": " "},
        {"type": "text", "text": "x", "marks": yellow},
    ]
    replaced_both = document.replace_json(tree_both, md_task_ent, 13, 14, "y")
    assert replaced_both is not None
    kept_leaves = replaced_both["content"][0]["content"][0]["content"][0]["content"]
    assert kept_leaves[0]["text"] == "x"
    assert kept_leaves[0].get("marks") == red

    # (b) "&amp;" marking '&' MUST map to full [0, 5), NEVER split into [0, 1) -> "changedamp;"
    md_amp = "&amp;"
    tree_amp = markdown_json.parse(md_amp, [])
    tree_amp["content"][0]["content"][0]["marks"] = red
    marks_amp = document.semantic_marks(tree_amp, md_amp)
    assert len(marks_amp) == 1
    assert (marks_amp[0]["start"], marks_amp[0]["end"]) == (0, 5)
    assert (marks_amp[0]["start"], marks_amp[0]["end"]) != (0, 1)

    exp_amp = document.export_markdown(md_amp, tree_amp, keep=True)
    assert "&amp;</span>" in exp_amp and exp_amp.startswith("<span ")

    doc_b = client.post("/api/docs", json={"title": "amp_entity", "content_md": md_amp}, headers=headers).json()
    saved_b = client.patch(
        f"/api/docs/{doc_b['id']}",
        json={
            "revision": doc_b["revision"],
            "content_revision": doc_b["content_revision"],
            "content_md": md_amp,
            "doc_json": tree_amp,
        },
        headers=headers,
    ).json()
    prop_b = client.post(
        f"/api/docs/{doc_b['id']}/proposals",
        json={
            "revision": saved_b["revision"],
            "content_revision": saved_b["content_revision"],
            "model": "bot",
            "proposals": [{"mark_index": 1, "text": "changed", "note": "replace full entity"}],
        },
        headers=headers,
    ).json()
    ann_b = prop_b["annotations"][0]
    assert (ann_b["start"], ann_b["end"]) == (0, 5)
    accepted_b = client.patch(
        f"/api/docs/{doc_b['id']}/annotations/{ann_b['id']}",
        json={
            "revision": prop_b["revision"],
            "content_revision": prop_b["content_revision"],
            "action": "accept",
            "expected_version": ann_b["version"],
        },
        headers=headers,
    ).json()
    assert accepted_b["content_md"] == "changed"
    assert accepted_b["content_md"] != "changedamp;"

    # (c) Multi-char entity partial mark ("- [x] &fjlig; f" with only 'f' marked) refuses mapping
    md_multi = "- [x] &fjlig; f"
    tree_multi = markdown_json.parse(md_multi, [])
    para_multi = tree_multi["content"][0]["content"][0]["content"][0]
    para_multi["content"] = [{"type": "text", "text": "f", "marks": red}, {"type": "text", "text": "j f"}]
    marks_multi = document.semantic_marks(tree_multi, md_multi)
    assert len(marks_multi) == 1
    assert marks_multi[0]["start"] is None
    assert marks_multi[0]["end"] is None

    doc_c = client.post("/api/docs", json={"title": "multi_entity", "content_md": md_multi}, headers=headers).json()
    conn = sqlite.connect(client.app.state.settings.resolved_db_path)
    try:
        conn.execute("UPDATE docs SET doc_json=? WHERE id=?", (json.dumps(tree_multi), doc_c["id"]))
        conn.commit()
        with pytest.raises(Exception) as exc_info:
            service.store_proposals(
                conn,
                doc_c["id"],
                doc_c["revision"],
                [Proposal(mark_index=1, text="NOPE")],
                "bot",
                client.app.state.settings,
                Clock(),
                content_revision=doc_c["content_revision"],
            )
        assert getattr(exc_info.value, "code", None) == "anchor_changed"
    finally:
        conn.close()


def test_final_p1_item08_block_prefixes_backslash_and_remap_no_ghost_mark(make_client) -> None:
    client = make_client(cowrite_auth_mode="password")
    headers = setup_and_login(client)
    red = [{"type": "highlight", "attrs": {"color": "#ffe0db"}}]

    def mark_first_text(node: dict) -> bool:
        if node.get("type") == "text" and node.get("text"):
            node["marks"] = red
            return True
        for child in node.get("content", []):
            if mark_first_text(child):
                return True
        return False

    # 1) Ordered list prefix "1. &#49;" and "1) &#49;", ATX heading "# &#35;", bullet "- &#45;"
    api_cases = [
        ("ordered_dot", "1. &#49;", (3, 8), "&#49;", "1. changed", "changed. &#49;"),
        ("ordered_paren", "1) &#49;", (3, 8), "&#49;", "1) changed", "changed) &#49;"),
        ("heading_hash", "# &#35;", (2, 7), "&#35;", "# changed", "changed &#35;"),
        ("bullet_dash", "- &#45;", (2, 7), "&#45;", "- changed", "changed &#45;"),
        # 2) Blockquote prefix "> &gt;"
        ("blockquote_gt", "> &gt;", (2, 6), "&gt;", "> changed", "changed &gt;"),
        # 3) Double backslash "\\\\" -> single decoded "\" mapped atomically to [0, 2)
        ("double_backslash", "\\\\", (0, 2), "\\\\", "changed", "changed\\"),
    ]
    for label, md, exp_range, exp_raw, exp_accepted, forbidden in api_cases:
        tree = markdown_json.parse(md, [])
        assert mark_first_text(tree), label
        marks = document.semantic_marks(tree, md)
        assert len(marks) == 1, (label, marks)
        assert (marks[0]["start"], marks[0]["end"]) == exp_range, (label, marks)
        assert md[exp_range[0] : exp_range[1]] == exp_raw, label

        doc = client.post("/api/docs", json={"title": label, "content_md": md}, headers=headers).json()
        saved = client.patch(
            f"/api/docs/{doc['id']}",
            json={
                "revision": doc["revision"],
                "content_revision": doc["content_revision"],
                "content_md": md,
                "doc_json": tree,
            },
            headers=headers,
        ).json()
        prop = client.post(
            f"/api/docs/{doc['id']}/proposals",
            json={
                "revision": saved["revision"],
                "content_revision": saved["content_revision"],
                "model": "bot",
                "proposals": [{"mark_index": 1, "text": "changed", "note": label}],
            },
            headers=headers,
        ).json()
        ann = prop["annotations"][0]
        assert (ann["start"], ann["end"]) == exp_range, (label, ann)
        accepted = client.patch(
            f"/api/docs/{doc['id']}/annotations/{ann['id']}",
            json={
                "revision": prop["revision"],
                "content_revision": prop["content_revision"],
                "action": "accept",
                "expected_version": ann["version"],
            },
            headers=headers,
        ).json()
        assert accepted["content_md"] == exp_accepted, (label, accepted["content_md"])
        assert accepted["content_md"] != forbidden, (label, accepted["content_md"])
        assert document.semantic_marks(accepted["doc_json"], accepted["content_md"]) == [], label

    # Nested blockquote "> > &gt;" and multi-line blockquote "> line1\n> &gt;"
    md_nested_bq = "> > &gt;"
    tree_nested = markdown_json.parse(md_nested_bq, [])
    assert mark_first_text(tree_nested)
    marks_nested = document.semantic_marks(tree_nested, md_nested_bq)
    assert len(marks_nested) == 1 and (marks_nested[0]["start"], marks_nested[0]["end"]) == (4, 8)

    md_multi_bq = "> line1\n> &gt;"
    tree_multi_bq = markdown_json.parse(md_multi_bq, [])
    para_bq = tree_multi_bq["content"][0]["content"][0]
    para_bq["content"] = [
        {"type": "text", "text": "line1\n"},
        {"type": "text", "text": ">", "marks": red},
    ]
    marks_multi_bq = document.semantic_marks(tree_multi_bq, md_multi_bq)
    assert len(marks_multi_bq) == 1 and (marks_multi_bq[0]["start"], marks_multi_bq[0]["end"]) == (10, 14)

    # 4) "&amp;" -> "changed" must NOT inherit ghost red mark on 'a' via replace_json, remap_json, or API accept
    md_amp = "&amp;"
    tree_amp = markdown_json.parse(md_amp, [])
    tree_amp["content"][0]["content"][0]["marks"] = red

    replaced_amp = document.replace_json(tree_amp, md_amp, 0, 5, "changed")
    assert replaced_amp is not None
    assert document.semantic_marks(replaced_amp, "changed") == []
    assert replaced_amp["content"][0]["content"] == [{"type": "text", "text": "changed"}]

    remapped_amp = document.remap_json(tree_amp, md_amp, "changed")
    assert document.semantic_marks(remapped_amp, "changed") == []
    assert remapped_amp["content"][0]["content"] == [{"type": "text", "text": "changed"}]

    doc_amp = client.post("/api/docs", json={"title": "amp_no_ghost", "content_md": md_amp}, headers=headers).json()
    saved_amp = client.patch(
        f"/api/docs/{doc_amp['id']}",
        json={
            "revision": doc_amp["revision"],
            "content_revision": doc_amp["content_revision"],
            "content_md": md_amp,
            "doc_json": tree_amp,
        },
        headers=headers,
    ).json()
    prop_amp = client.post(
        f"/api/docs/{doc_amp['id']}/proposals",
        json={
            "revision": saved_amp["revision"],
            "content_revision": saved_amp["content_revision"],
            "model": "bot",
            "proposals": [{"mark_index": 1, "text": "changed", "note": "replace amp"}],
        },
        headers=headers,
    ).json()
    ann_amp = prop_amp["annotations"][0]
    acc_amp = client.patch(
        f"/api/docs/{doc_amp['id']}/annotations/{ann_amp['id']}",
        json={
            "revision": prop_amp["revision"],
            "content_revision": prop_amp["content_revision"],
            "action": "accept",
            "expected_version": ann_amp["version"],
        },
        headers=headers,
    ).json()
    assert acc_amp["content_md"] == "changed"
    assert acc_amp["semantic_marks"] == []

    # Reverse: "a" marked red -> remap to "&amp;" drops partial entity overlap
    tree_a = markdown_json.parse("a", [])
    tree_a["content"][0]["content"][0]["marks"] = red
    rev_remapped = document.remap_json(tree_a, "a", "&amp;")
    assert document.semantic_marks(rev_remapped, "&amp;") == []

    # Unchanged entity retains mark when surrounding text is edited
    md_keep = "x &amp;"
    tree_keep = markdown_json.parse(md_keep, [])
    tree_keep["content"][0]["content"] = [{"type": "text", "text": "x "}, {"type": "text", "text": "&", "marks": red}]
    kept_tree = document.replace_json(tree_keep, md_keep, 0, 1, "y")
    assert kept_tree is not None
    kept_marks = document.semantic_marks(kept_tree, "y &amp;")
    assert len(kept_marks) == 1 and (kept_marks[0]["start"], kept_marks[0]["end"]) == (2, 7)


def test_final_regression_html_leaf_boundary_and_entity_completion_remap(make_client) -> None:
    client = make_client(cowrite_auth_mode="password")
    headers = setup_and_login(client)
    red = [{"type": "highlight", "attrs": {"color": "#ffe0db"}}]

    # P1: "keep<br>hello\n\n&amp;\n\n&gt;" must keep <br> and hello as distinct leaves across restores
    md = "keep<br>hello\n\n&amp;\n\n&gt;"
    tree = markdown_json.parse(md, [])
    tree["content"][0]["content"][0]["marks"] = red
    tree["content"][1]["content"][0]["marks"] = red
    tree["content"][2]["content"][0]["marks"] = red

    doc = client.post("/api/docs", json={"title": "html_leaf_boundary", "content_md": md}, headers=headers).json()
    saved = client.patch(
        f"/api/docs/{doc['id']}",
        json={
            "revision": doc["revision"],
            "content_revision": doc["content_revision"],
            "content_md": md,
            "doc_json": tree,
        },
        headers=headers,
    ).json()
    assert [(m["start"], m["end"]) for m in saved["semantic_marks"]] == [(0, 4), (15, 20), (22, 26)]

    # Accept &amp; -> AMP_OK
    prop1 = client.post(
        f"/api/docs/{doc['id']}/proposals",
        json={
            "revision": saved["revision"],
            "content_revision": saved["content_revision"],
            "model": "bot",
            "proposals": [{"mark_index": 2, "text": "AMP_OK", "note": "amp"}],
        },
        headers=headers,
    ).json()
    ann1 = prop1["annotations"][0]
    acc1 = client.patch(
        f"/api/docs/{doc['id']}/annotations/{ann1['id']}",
        json={
            "revision": prop1["revision"],
            "content_revision": prop1["content_revision"],
            "action": "accept",
            "expected_version": ann1["version"],
        },
        headers=headers,
    ).json()
    p0_leaves = acc1["doc_json"]["content"][0]["content"]
    assert [n["text"] for n in p0_leaves] == ["keep", "<br>", "hello"]
    assert acc1["semantic_marks"][0]["start"] == 0 and acc1["semantic_marks"][0]["end"] == 4

    # Accept &gt; -> GT_OK
    prop2 = client.post(
        f"/api/docs/{doc['id']}/proposals",
        json={
            "revision": acc1["revision"],
            "content_revision": acc1["content_revision"],
            "model": "bot",
            "proposals": [{"mark_index": 2, "text": "GT_OK", "note": "gt"}],
        },
        headers=headers,
    ).json()
    ann2 = next(a for a in prop2["annotations"] if a["status"] == "proposed")
    acc2 = client.patch(
        f"/api/docs/{doc['id']}/annotations/{ann2['id']}",
        json={
            "revision": prop2["revision"],
            "content_revision": prop2["content_revision"],
            "action": "accept",
            "expected_version": ann2["version"],
        },
        headers=headers,
    ).json()
    assert len(acc2["semantic_marks"]) == 1
    assert (acc2["semantic_marks"][0]["start"], acc2["semantic_marks"][0]["end"]) == (0, 4)
    assert acc2["semantic_marks"][0]["text"] == "keep"

    # Continue proposing & accepting keep -> KEEP_OK
    prop3 = client.post(
        f"/api/docs/{doc['id']}/proposals",
        json={
            "revision": acc2["revision"],
            "content_revision": acc2["content_revision"],
            "model": "bot",
            "proposals": [{"mark_index": 1, "text": "KEEP_OK", "note": "keep"}],
        },
        headers=headers,
    ).json()
    ann3 = next(a for a in prop3["annotations"] if a["status"] == "proposed")
    acc3 = client.patch(
        f"/api/docs/{doc['id']}/annotations/{ann3['id']}",
        json={
            "revision": prop3["revision"],
            "content_revision": prop3["content_revision"],
            "action": "accept",
            "expected_version": ann3["version"],
        },
        headers=headers,
    ).json()
    assert acc3["content_md"] == "KEEP_OK<br>hello\n\nAMP_OK\n\nGT_OK"

    # P2: completing or breaking an HTML entity ("&amp x" <-> "&amp; x") forces full parse
    old_incomplete = "&amp x"
    new_complete = "&amp; x"
    tree_inc = markdown_json.parse(old_incomplete, [])
    tree_inc["content"][0]["content"] = [
        {"type": "text", "text": "&amp "},
        {"type": "text", "text": "x", "marks": red},
    ]
    remapped_inc = document.remap_json(tree_inc, old_incomplete, new_complete)
    assert "".join(n.get("text", "") for n in remapped_inc["content"][0]["content"]) == "& x"
    marks_inc = document.semantic_marks(remapped_inc, new_complete)
    assert len(marks_inc) == 1 and (marks_inc[0]["start"], marks_inc[0]["end"]) == (6, 7)
    assert new_complete[6:7] == "x"

    replaced_inc = document.replace_json(tree_inc, old_incomplete, 4, 4, ";")
    assert replaced_inc is not None
    assert "".join(n.get("text", "") for n in replaced_inc["content"][0]["content"]) == "& x"
    marks_rep = document.semantic_marks(replaced_inc, new_complete)
    assert len(marks_rep) == 1 and (marks_rep[0]["start"], marks_rep[0]["end"]) == (6, 7)

    # Reverse: breaking "&amp; x" -> "&amp x"
    tree_cmp = markdown_json.parse(new_complete, [])
    tree_cmp["content"][0]["content"] = [
        {"type": "text", "text": "& "},
        {"type": "text", "text": "x", "marks": red},
    ]
    remapped_cmp = document.remap_json(tree_cmp, new_complete, old_incomplete)
    assert "".join(n.get("text", "") for n in remapped_cmp["content"][0]["content"]) == "&amp x"
    marks_cmp = document.semantic_marks(remapped_cmp, old_incomplete)
    assert len(marks_cmp) == 1 and (marks_cmp[0]["start"], marks_cmp[0]["end"]) == (5, 6)
