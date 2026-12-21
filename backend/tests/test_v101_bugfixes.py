"""Regression tests and 16k performance benchmark for CoWrite v1.0.1 bug fixes."""

from __future__ import annotations

import time

from conftest import setup_and_login

from app.clock import Clock
from app.db import sqlite
from app.docs import document, markdown_json, service


def _build_16k_chinese_doc() -> str:
    para = (
        "在实际的企业级项目交付和研发协同管理中，我们经常需要处理超过一万五千字的长篇技术方案、"
        "行业研究报告以及课程教学大纲。每当作者在文档的开头、中间或末尾进行文字润色、语句增删、"
        "案例补充或者结构调整时，双写系统都需要快速计算出当前版本与基准版本之间的所有手工修改差异，"
        "同时将所有未验收的审阅批注锚点精准重映射到新正文位置。如果底层的差异计算直接对整篇一万六千字"
        "全文执行无过滤的字符级最长公共子序列匹配，随着字符重复度增加，时间复杂度将迅速恶化。"
    )
    header = "---\ntitle: 长文协同性能基准文档\nauthor: 开发团队\ntags:\n- 性能\n- 协同\n---\n\n"
    chunks = [header]
    for i in range(1, 70):
        chunks.append(
            f"## 第 {i} 节 架构与实践详述\n\n"
            f"{para}（第 {i} 节补充说明，版本号 v1.{i}）\n\n"
            f"| 维度 | 基线 | 目标 |\n"
            f"| --- | --- | --- |\n"
            f"| 延迟 | 1800ms | 50ms |\n\n"
            f'- 保留相对路径图片 ![示意图{i}](./images/fig-{i}.png "图 {i}")\n\n'
        )
    return "".join(chunks)[:15990]


def test_bug1_annotation_overlap_uses_dedicated_409_code(make_client) -> None:
    client = make_client(cowrite_auth_mode="password")
    headers = setup_and_login(client)

    content = "第一句话包含需要修改的关键内容，第二句话保持原样不变。"
    doc = client.post("/api/docs", json={"title": "重叠批注测试", "content_md": content}, headers=headers).json()
    doc_id = doc["id"]

    start = content.index("需要修改的关键内容")
    end = start + len("需要修改的关键内容")
    first = client.post(
        f"/api/docs/{doc_id}/annotations",
        json={
            "revision": doc["revision"],
            "content_revision": doc["content_revision"],
            "kind": "modify",
            "quote_text": "需要修改的关键内容",
            "start": start,
            "end": end,
            "instruction": "润色表达",
        },
        headers=headers,
    )
    assert first.status_code == 201
    ann1_id = first.json()["id"]

    # Overlapping create without any concurrency must return 409 annotation_overlap (not revision_conflict)
    ov_start = content.index("修改的关键")
    ov_end = ov_start + len("修改的关键")
    overlap_create = client.post(
        f"/api/docs/{doc_id}/annotations",
        json={
            "revision": doc["revision"],
            "content_revision": doc["content_revision"],
            "kind": "modify",
            "quote_text": "修改的关键",
            "start": ov_start,
            "end": ov_end,
            "instruction": "再改一次",
        },
        headers=headers,
    )
    assert overlap_create.status_code == 409
    assert overlap_create.json()["error"] == "annotation_overlap"
    assert "重叠" in overlap_create.json()["message"]

    # Non-overlapping annotation can still be created, then reanchoring onto ann1 returns annotation_overlap
    s2 = content.index("第二句话")
    e2 = s2 + len("第二句话")
    second = client.post(
        f"/api/docs/{doc_id}/annotations",
        json={
            "revision": doc["revision"],
            "content_revision": doc["content_revision"],
            "kind": "modify",
            "quote_text": "第二句话",
            "start": s2,
            "end": e2,
            "instruction": "调整结尾",
        },
        headers=headers,
    )
    assert second.status_code == 201
    ann2_id = second.json()["id"]

    overlap_reanchor = client.patch(
        f"/api/docs/{doc_id}/annotations/{ann2_id}",
        json={
            "revision": doc["revision"],
            "content_revision": doc["content_revision"],
            "quote_text": "修改的关键",
            "start": ov_start,
            "end": ov_end,
        },
        headers=headers,
    )
    assert overlap_reanchor.status_code == 409
    assert overlap_reanchor.json()["error"] == "annotation_overlap"

    # Overlapping quote proposal returns 409 annotation_overlap
    overlap_prop = client.post(
        f"/api/docs/{doc_id}/proposals",
        json={
            "revision": doc["revision"],
            "content_revision": doc["content_revision"],
            "model": "agent-cli",
            "proposals": [{"quote_text": "需要修改", "text": "应调整"}],
        },
        headers=headers,
    )
    assert overlap_prop.status_code == 409
    assert overlap_prop.json()["error"] == "annotation_overlap"

    # Stale revision still strictly returns 409 revision_conflict
    stale = client.patch(
        f"/api/docs/{doc_id}",
        json={"revision": 99, "content_revision": 99, "content_md": "新正文"},
        headers=headers,
    )
    assert stale.status_code == 409
    assert stale.json()["error"] == "revision_conflict"
    assert stale.json()["content_revision"] == doc["content_revision"]

    # Document remains fully editable and savable
    updated = client.patch(
        f"/api/docs/{doc_id}",
        json={
            "revision": doc["revision"],
            "content_revision": doc["content_revision"],
            "content_md": content + "追加一段。",
        },
        headers=headers,
    )
    assert updated.status_code == 200
    assert ann1_id in {a["id"] for a in updated.json()["annotations"]}


def test_bug3_dual_track_versions_status_meta_and_content(make_client) -> None:
    client = make_client(cowrite_auth_mode="password")
    headers = setup_and_login(client)

    folder = client.post("/api/folders", json={"name": "评审库"}, headers=headers).json()
    doc = client.post(
        "/api/docs", json={"title": "双轨版本", "content_md": "初始正文内容超过二十个字符以便测试。"}, headers=headers
    ).json()
    doc_id = doc["id"]
    base_rev = doc["revision"]
    base_content_rev = doc["content_revision"]
    sync_ver = doc["sync_version"]

    # 1. Dedicated PATCH /api/docs/{id}/status bumps sync_version ONLY
    st_res = client.patch(f"/api/docs/{doc_id}/status", json={"status": "finalized"}, headers=headers)
    assert st_res.status_code == 200
    st_doc = st_res.json()
    assert st_doc["status"] == "finalized"
    assert st_doc["content_revision"] == base_content_rev
    assert st_doc["revision"] == base_rev
    assert st_doc["sync_version"] == sync_ver + 1
    sync_ver = st_doc["sync_version"]

    # Verify /sync reports content_changed=False, meta_changed=True
    sync_payload = client.get(
        f"/api/docs/{doc_id}/sync",
        params={"since_content_rev": base_content_rev, "since_sync_ver": sync_ver - 1},
        headers=headers,
    ).json()
    assert sync_payload["changed"] is True
    assert sync_payload["content_changed"] is False
    assert sync_payload["meta_changed"] is True
    assert sync_payload["status"] == "finalized"

    # 2. Compatibility PATCH /api/docs/{id} with status only bumps sync_version ONLY
    st2 = client.patch(
        f"/api/docs/{doc_id}",
        json={"revision": base_rev, "content_revision": base_content_rev, "status": "pending_review"},
        headers=headers,
    ).json()
    assert st2["status"] == "pending_review"
    assert st2["content_revision"] == base_content_rev
    assert st2["revision"] == base_rev
    assert st2["sync_version"] == sync_ver + 1
    sync_ver = st2["sync_version"]

    # 3. PATCH /api/docs/{id} with folder/tags only bumps sync_version ONLY
    meta_via_patch = client.patch(
        f"/api/docs/{doc_id}",
        json={
            "revision": base_rev,
            "content_revision": base_content_rev,
            "folder_id": folder["id"],
            "tags": ["重要"],
        },
        headers=headers,
    ).json()
    assert meta_via_patch["content_revision"] == base_content_rev
    assert meta_via_patch["sync_version"] == sync_ver + 1
    sync_ver = meta_via_patch["sync_version"]

    # 4. PATCH /api/docs/{id}/meta bumps sync_version ONLY
    meta_res = client.patch(f"/api/docs/{doc_id}/meta", json={"tags": ["重要", "版本"]}, headers=headers).json()
    assert meta_res["content_revision"] == base_content_rev
    assert meta_res["sync_version"] == sync_ver + 1
    sync_ver = meta_res["sync_version"]

    # 5. Adding annotation & submitting proposal & rejecting proposal bump sync_version ONLY
    ann = client.post(
        f"/api/docs/{doc_id}/annotations",
        json={
            "revision": base_rev,
            "content_revision": base_content_rev,
            "kind": "modify",
            "quote_text": "初始正文",
            "start": 0,
            "end": 4,
            "instruction": "优化",
        },
        headers=headers,
    ).json()
    after_ann = client.get(f"/api/docs/{doc_id}", headers=headers).json()
    assert after_ann["content_revision"] == base_content_rev
    assert after_ann["sync_version"] == sync_ver + 1
    sync_ver = after_ann["sync_version"]

    prop = client.post(
        f"/api/docs/{doc_id}/proposals",
        json={
            "revision": base_rev,
            "content_revision": base_content_rev,
            "model": "agent-cli",
            "proposals": [{"annotation_id": ann["id"], "text": "新版正文"}],
        },
        headers=headers,
    ).json()
    assert prop["content_revision"] == base_content_rev
    assert prop["sync_version"] == sync_ver + 1
    sync_ver = prop["sync_version"]

    # Empty batch accept bumps sync_version ONLY
    empty_batch = client.post(
        f"/api/docs/{doc_id}/annotations/batch",
        json={
            "revision": base_rev,
            "content_revision": base_content_rev,
            "annotation_ids": [ann["id"]],
            "action": "reject",
        },
        headers=headers,
    ).json()
    assert empty_batch["content_revision"] == base_content_rev
    assert empty_batch["sync_version"] == sync_ver + 1
    sync_ver = empty_batch["sync_version"]

    # 6. Auto-tag bumps sync_version ONLY
    db_path = client.app.state.settings.resolved_db_path
    conn = sqlite.connect(db_path)
    try:
        conn.execute("UPDATE docs SET tags_json='[]' WHERE id=?", (doc_id,))
        conn.commit()
        auto = service.apply_auto_tags(conn, doc_id, ["自动标签"], Clock(), mode="if_empty")
        assert auto is not None
        assert auto["content_revision"] == base_content_rev
        assert auto["sync_version"] == sync_ver + 1
        sync_ver = auto["sync_version"]
    finally:
        conn.close()

    # 7. Real content edit bumps content_revision & revision
    edited = client.patch(
        f"/api/docs/{doc_id}",
        json={
            "revision": base_rev,
            "content_revision": base_content_rev,
            "content_md": "已更新的正文内容超过二十个字符。",
        },
        headers=headers,
    ).json()
    assert edited["content_revision"] == base_content_rev + 1
    assert edited["revision"] == base_rev + 1
    assert edited["sync_version"] == sync_ver + 1

    # 8. Real title edit bumps content_revision & revision
    retitled = client.patch(
        f"/api/docs/{doc_id}",
        json={
            "revision": edited["revision"],
            "content_revision": edited["content_revision"],
            "title": "新标题",
        },
        headers=headers,
    ).json()
    assert retitled["content_revision"] == edited["content_revision"] + 1
    assert retitled["revision"] == edited["revision"] + 1

    # 9. Invalid status returns 422
    bad_status = client.patch(f"/api/docs/{doc_id}/status", json={"status": "unknown"}, headers=headers)
    assert bad_status.status_code == 422


def test_bug4_image_sanitization_and_yaml_frontmatter_backend(make_client) -> None:
    # Safe image URLs preserved
    assert markdown_json.sanitize_image_src("https://example.com/a.png") == "https://example.com/a.png"
    assert markdown_json.sanitize_image_src("http://example.com/b.jpg") == "http://example.com/b.jpg"
    assert markdown_json.sanitize_image_src("/images/c.webp") == "/images/c.webp"
    assert markdown_json.sanitize_image_src("./img/d.gif") == "./img/d.gif"
    assert markdown_json.sanitize_image_src("../assets/e.jpeg") == "../assets/e.jpeg"
    assert markdown_json.sanitize_image_src("assets/f.png") == "assets/f.png"
    data_url = "data:image/png;base64,iVBORw0KGgo="
    assert markdown_json.sanitize_image_src(data_url) == data_url

    # Unsafe image schemes (including case, whitespace, control chars, and HTML entity obfuscation) blocked
    for bad in (
        "javascript:alert(1)",
        "JaVaScRiPt:alert(1)",
        "  JAVASCRIPT:alert(1)  ",
        "java\tscript:alert(1)",
        "java\nscript:alert(1)",
        "java\x00script:alert(1)",
        "j a v a s c r i p t : alert(1)",
        "vbscript:msgbox(1)",
        "VbScRiPt:msgbox(1)",
        "vb\tscript:msgbox(1)",
        "data:text/html,<script>alert(1)</script>",
        "DATA:TEXT/HTML;base64,PHNjcmlwdD4=",
        "data:image/svg+xml,<svg onload=alert(1)>",
        "data:image/svg+xml;base64,PHN2Zz4=",
        "DATA:IMAGE/SVG+XML;base64,PHN2Zz4=",
        "&#106;avascript:alert(1)",
        "&#x6a;avascript:alert(1)",
        "javascript&colon;alert(1)",
        "//evil.example.com/x.png",
        "file:///etc/passwd",
    ):
        assert markdown_json.sanitize_image_src(bad) == "", f"should block {bad!r}"

    # Complex old-article YAML frontmatter + images + mid-doc HR
    raw_md = (
        "\ufeff\r\n---\r\n"
        "# YAML comment should not become title\r\n"
        'title: "老文章：架构演进"\r\n'
        "url: https://example.com:8080/a\r\n"
        "tags:\r\n"
        "- 架构\r\n"
        "- 协同\r\n"
        "description: |\r\n"
        "  多行说明\r\n"
        "  https://example.com/doc\r\n"
        "...\r\n\r\n"
        "# 真正正文标题\r\n\r\n"
        '![示意图](https://example.com/a.png "架构图")\r\n\r\n'
        "![相对图](./images/b.jpg)\r\n\r\n"
        "![危险图](javascript:alert(1))\r\n\r\n"
        "---\r\n\r\n"
        "最后一段\r\n"
    )
    tree = markdown_json.parse(raw_md, [])
    assert tree["content"][0]["type"] == "frontmatter"
    assert tree["content"][0]["attrs"]["closing"] == "..."
    assert "url: https://example.com:8080/a" in tree["content"][0]["content"][0]["text"]

    images = []

    def walk(node: dict) -> None:
        if node.get("type") == "image":
            images.append(node["attrs"])
        for child in node.get("content", []):
            walk(child)

    walk(tree)
    assert images == [
        {"src": "https://example.com/a.png", "alt": "示意图", "title": "架构图"},
        {"src": "./images/b.jpg", "alt": "相对图", "title": None},
    ]
    # Unsafe javascript: image is never emitted as an image node with a dangerous src
    assert all("javascript:" not in img["src"].lower() for img in images)

    # Empty frontmatter supported; prose between two HRs is NOT frontmatter
    empty_fm, empty_rest = markdown_json.extract_frontmatter("---\n---\n\n正文")
    assert empty_fm is not None and empty_fm["empty"] is True
    assert empty_rest.strip() == "正文"

    prose_fm, _ = markdown_json.extract_frontmatter("---\n\n这是普通正文\n\n---\n\n第二段")
    assert prose_fm is None

    # Creating doc without explicit title extracts body H1, ignoring YAML comment
    client = make_client(cowrite_auth_mode="password")
    headers = setup_and_login(client)
    created = client.post("/api/docs", json={"content_md": raw_md}, headers=headers)
    assert created.status_code == 201
    assert created.json()["title"] == "真正正文标题"

    # canonical_base_md equivalence accepts BOM/CRLF normalized frontmatter
    lf_md = raw_md.lstrip("\ufeff\r\n").replace("\r\n", "\n")
    norm_save = client.patch(
        f"/api/docs/{created.json()['id']}",
        json={
            "revision": created.json()["revision"],
            "content_revision": created.json()["content_revision"],
            "canonical_base_md": lf_md,
            "content_md": raw_md.replace("最后一段", "最后一段已更新"),
        },
        headers=headers,
    )
    assert norm_save.status_code == 200
    assert "./images/b.jpg" in norm_save.json()["content_md"]
    assert "url: https://example.com:8080/a" in norm_save.json()["content_md"]


def test_bug5_backend_16k_diff_performance_and_accuracy() -> None:
    doc = _build_16k_chinese_doc()
    assert 15000 <= len(doc) <= 16000
    mid = len(doc) // 2
    cases = [
        ("single edit start", doc, doc[:60] + "新" + doc[61:]),
        ("single edit mid", doc, doc[:mid] + "【局部优化】" + doc[mid + 4 :]),
        ("global two-word replace", doc, doc.replace("系统", "平台").replace("方案", "设计")),
        ("head and tail edit", doc, doc[:120] + "头部改" + doc[123:-120] + "尾部改" + doc[-117:]),
    ]

    for label, before, after in cases:
        t0 = time.perf_counter()
        ops = document.opcodes(before, after)
        elapsed_ms = (time.perf_counter() - t0) * 1000
        assert elapsed_ms < 150.0, f"{label} took {elapsed_ms:.1f} ms"
        # Exact opcode reconstruction invariant
        cur_b = 0
        cur_a = 0
        rebuilt = []
        for tag, i1, i2, j1, j2 in ops:
            assert i1 == cur_b and j1 == cur_a
            if tag == "equal":
                assert before[i1:i2] == after[j1:j2]
            rebuilt.append(after[j1:j2])
            cur_b, cur_a = i2, j2
        assert cur_b == len(before) and cur_a == len(after) and "".join(rebuilt) == after

    # Documents over 16,000 chars still produce targeted diffs (no whole-doc collapse)
    big = doc + "\n\n" + doc
    big_after = big.replace("版本号 v1.10", "版本号 v2.10", 1).replace("版本号 v1.30", "版本号 v2.30", 1)
    diffs = document.manual_diffs(big, big_after)
    assert len(diffs) == 2


def test_review_hardening_diff_edge_cases() -> None:
    def apply_ops(before: str, after: str, ops: list[tuple[str, int, int, int, int]]) -> str:
        cur_b = 0
        cur_a = 0
        out: list[str] = []
        for tag, i1, i2, j1, j2 in ops:
            assert i1 == cur_b and j1 == cur_a
            if tag == "equal":
                assert before[i1:i2] == after[j1:j2]
                out.append(before[i1:i2])
            else:
                out.append(after[j1:j2])
            cur_b, cur_a = i2, j2
        assert cur_b == len(before) and cur_a == len(after)
        return "".join(out)

    # a) Repeated identical paragraphs (short & >2000 chars)
    rep = "段落A\n\n段落A\n\n段落A"
    for b, a, expected_non_eq in [
        (rep, "段落A\n\n段落B\n\n段落A", 1),
        (rep, "段落A\n\n新增段\n\n段落A\n\n段落A", 1),
        (
            ("段落A" * 150 + "\n\n") * 5,
            ("段落X" + "段落A" * 149 + "\n\n") + ("段落A" * 150 + "\n\n") * 3 + ("段落A" * 149 + "段落Y\n\n"),
            2,
        ),
    ]:
        ops = document.opcodes(b, a)
        assert apply_ops(b, a, ops) == a
        assert sum(1 for op in ops if op[0] != "equal") == expected_non_eq

    # b) Single 6,000-char line without newlines, 2 chars modified in middle (<20ms, exact 2-char diff)
    big_line = "甲乙丙丁戊己庚辛壬癸" * 600
    big_line_after = big_line[:3000] + "新改" + big_line[3002:]
    t0 = time.perf_counter()
    ops_single = document.opcodes(big_line, big_line_after)
    elapsed_single = (time.perf_counter() - t0) * 1000
    assert elapsed_single < 20.0, f"6k single line took {elapsed_single:.2f}ms"
    assert apply_ops(big_line, big_line_after, ops_single) == big_line_after
    assert [o for o in ops_single if o[0] != "equal"] == [("replace", 3000, 3002, 3000, 3002)]

    # Mixed edit: adjacent short line modified + 6,000-char line mid 2 chars modified
    b_mix = "标题行旧\n" + big_line
    a_mix = "标题行新\n" + big_line_after
    t0 = time.perf_counter()
    ops_mix = document.opcodes(b_mix, a_mix)
    elapsed_mix = (time.perf_counter() - t0) * 1000
    assert elapsed_mix < 20.0, f"6k mixed line took {elapsed_mix:.2f}ms"
    assert apply_ops(b_mix, a_mix, ops_mix) == a_mix
    mix_non_eq = [o for o in ops_mix if o[0] != "equal"]
    assert len(mix_non_eq) == 2
    assert mix_non_eq[-1] == ("replace", 3005, 3007, 3005, 3007)

    # Mixed edit: short line inserted before 6,000-char line mid 2 chars modified
    a_ins = "新增短行\n" + big_line_after
    t0 = time.perf_counter()
    ops_ins = document.opcodes(big_line, a_ins)
    elapsed_ins = (time.perf_counter() - t0) * 1000
    assert elapsed_ins < 20.0, f"6k insert+edit took {elapsed_ins:.2f}ms"
    assert apply_ops(big_line, a_ins, ops_ins) == a_ins
    ins_non_eq = [o for o in ops_ins if o[0] != "equal"]
    assert len(ins_non_eq) == 2
    assert ins_non_eq[-1] == ("replace", 3000, 3002, 3005, 3007)

    # c) Empty, full delete, full insert, and CRLF paragraph counting
    assert document.opcodes("", "") == []
    assert document.manual_diffs("", "") == []
    full_ins = document.manual_diffs("", "新增全部\r\n\r\n第二段")
    assert len(full_ins) == 1 and full_ins[0]["after"] == "新增全部\r\n\r\n第二段"
    full_del = document.manual_diffs("原有全部\r\n\r\n第二段", "")
    assert len(full_del) == 1 and full_del[0]["before"] == "原有全部\r\n\r\n第二段"
    crlf_diffs = document.manual_diffs(
        "第一段\r\n\r\n第二段原文\r\n\r\n第三段", "第一段\r\n\r\n第二段改写\r\n\r\n第三段"
    )
    assert len(crlf_diffs) == 1
    assert crlf_diffs[0]["before"] == "原文"
    assert crlf_diffs[0]["after"] == "改写"
    assert crlf_diffs[0]["paragraph"] == 2


def test_review_hardening_frontmatter_offsets_and_marks() -> None:
    for closing in ("---", "..."):
        for gap_count in (0, 1, 2):
            gap = "\r\n" * gap_count
            md = (
                f"\ufeff---\r\n"
                f"title: 架构演进\r\n"
                f"author: 测试\r\n"
                f"{closing}\r\n"
                f"{gap}"
                f"# 架构演进\r\n\r\n"
                f"正文讨论架构演进细节。\r\n"
            )
            fm, rest = markdown_json.extract_frontmatter(md)
            assert fm is not None
            assert fm["closing"] == closing
            assert fm["raw"].startswith("\ufeff---\r\n")
            assert fm["raw"].endswith(f"{closing}\r\n")
            assert md[fm["end_offset"] :] == rest
            assert rest.startswith(gap + "# 架构演进")

            tree = markdown_json.parse(md, [])
            assert tree["content"][0]["type"] == "frontmatter"
            assert tree["content"][0]["attrs"]["closing"] == closing
            # Put highlight mark on body heading '架构演进' (which duplicates YAML title!)
            tree["content"][1]["content"][0]["marks"] = [{"type": "highlight", "attrs": {"color": "#ffef9f"}}]
            marks = document.semantic_marks(tree, md)
            expected_start = md.index("# 架构演进") + 2
            assert len(marks) == 1
            assert marks[0]["start"] == expected_start
            assert marks[0]["end"] == expected_start + len("架构演进")

            exported = document.export_markdown(md, tree, keep=True)
            assert exported.startswith(fm["raw"] + gap + "# <span ")
            assert "title: 架构演进" in exported[: fm["end_offset"]]

            # replace_json on duplicated word in body must NOT mutate YAML frontmatter
            body_word_pos = md.index("正文讨论架构演进") + 4
            rebuilt = document.replace_json(tree, md, body_word_pos, body_word_pos + 4, "系统升级")
            assert rebuilt is not None
            assert rebuilt["content"][0]["content"][0]["text"] == "title: 架构演进\nauthor: 测试"
            assert rebuilt["content"][1]["content"][0]["text"] == "架构演进"
            assert rebuilt["content"][2]["content"][0]["text"] == "正文讨论系统升级细节。"
