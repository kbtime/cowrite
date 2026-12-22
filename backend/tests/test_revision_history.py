import json

from conftest import setup_and_login

from app.db import sqlite


def test_mixed_actor_history_and_atomic_batch(make_client, tmp_data_dir):
    client = make_client()
    headers = setup_and_login(client)
    token = client.post(
        "/api/tokens",
        headers=headers,
        json={"name": "Review Agent", "agent_name": "Synthetic reviewer", "scopes": ["docs:read", "docs:write"]},
    ).json()
    agent = {"Authorization": "Bearer " + token["plaintext"]}
    draft = client.post(
        "/api/docs",
        headers=agent,
        json={"title": "Sample", "content_md": "First. Second.", "source_meta": {"agent": "Original"}},
    ).json()
    path = f"/api/docs/{draft['id']}"
    body = {
        "content_revision": 1,
        "revision": 1,
        "model": "External model",
        "proposals": [
            {"quote_text": "First.", "text": "One."},
            {"quote_text": "Second.", "text": "Two."},
        ],
    }
    proposed = client.post(path + "/proposals", headers=agent, json=body)
    assert proposed.status_code == 201, proposed.text
    replay = client.post(path + "/proposals", headers=agent, json=body)
    assert replay.status_code == 201
    assert replay.json()["sync_version"] == proposed.json()["sync_version"]
    assert [a["proposer_label"] for a in replay.json()["annotations"]] == [None, None]
    assert [a["proposer_label"] for a in client.get(path).json()["annotations"]] == ["Review Agent"] * 2
    annotations = proposed.json()["annotations"]
    versions = {a["id"]: a["version"] for a in annotations}
    decision = {
        "content_revision": 1,
        "revision": 1,
        "action": "accept",
        "annotation_ids": list(versions),
        "expected_versions": versions,
    }
    with sqlite.connect(tmp_data_dir / "cowrite.db") as db:
        db.execute(
            "CREATE TRIGGER fail_history BEFORE INSERT ON doc_revision_items"
            " WHEN NEW.action='accept' BEGIN SELECT RAISE(ABORT,'synthetic failure'); END"
        )
    # The TestClient transport owns the exception flag.
    client._transport.raise_server_exceptions = False
    assert client.post(path + "/annotations/batch", headers=headers, json=decision).status_code == 500
    assert client.get(path).json()["content_md"] == draft["content_md"]
    assert len(client.get(path + "/revision-events").json()["items"]) == 2
    with sqlite.connect(tmp_data_dir / "cowrite.db") as db:
        db.execute("DROP TRIGGER fail_history")
    accepted = client.post(path + "/annotations/batch", headers=headers, json=decision)
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["content_md"] == "One. Two."
    assert accepted.json()["source_meta"]["agent"] == "Original"
    assert client.post(path + "/annotations/batch", headers=headers, json=decision).status_code == 409
    assert client.get(path + "/revision-events", headers=agent).status_code == 403

    page = client.get(path + "/revision-events?limit=1").json()
    assert page["record_count"] == 3
    event = page["items"][0]
    assert (event["action"], event["actor_kind"], event["content_before"], event["content_after"]) == (
        "batch_accept",
        "user",
        1,
        2,
    )
    for actor in ("Review Agent", "管理员"):
        filtered = client.get(path + "/revision-events", params={"actor": actor, "processed": True}).json()
        assert [item["id"] for item in filtered["items"]] == [event["id"]]
    for term in ("after", "range", "true", "anchor_valid"):
        assert client.get(path + "/revision-events", params={"q": term}).json()["record_count"] == 0
    assert client.get(path + "/revision-events", params={"q": "Two.", "processed": True}).json()["record_count"] == 1
    older = client.get(path + f"/revision-events?before={page['next_before']}").json()
    assert [row["action"] for row in older["items"]] == ["propose", "create"]
    first = client.get(path + f"/revision-events/{event['id']}?limit=1").json()
    second = client.get(path + f"/revision-events/{event['id']}?after={first['next_after']}").json()
    for item in first["items"] + second["items"]:
        assert item["contributes"] and item["proposer_label"] == "Review Agent"
        assert item["proposal_model"] == "External model"
        assert item["proposal_model_source"] == "declared"
    assert token["plaintext"] not in json.dumps([page, first, second])

    undo = client.post(
        path + f"/snapshots/{accepted.json()['undo_snapshot_id']}/restore",
        headers=headers,
        json={"revision": 2, "content_revision": 2, "reopen_annotation_ids": list(versions)},
    )
    assert undo.status_code == 200, undo.text
    assert undo.json()["content_md"] == "First. Second."
    assert {a["proposer_label"] for a in undo.json()["annotations"]} == {"Review Agent"}
    assert client.get(path + "/revision-events?processed=true").json()["items"][0]["action"] == "undo"
    trace = client.get(path + "/revision-events", params={"annotation_id": annotations[0]["id"]}).json()
    assert trace["complete_trace"]
    assert [row["action"] for row in trace["items"]] == ["undo", "batch_accept", "propose"]


def test_manual_history_keeps_old_authorship_unknown(make_client, tmp_data_dir):
    client = make_client()
    headers = setup_and_login(client)
    with sqlite.connect(tmp_data_dir / "cowrite.db") as db:
        db.execute(
            "INSERT INTO docs(id,title,content_md,base_content_md,status,source_type,"
            "revision,content_revision,sync_version,created_at,updated_at)"
            " VALUES('doc_legacy','Old','Old paragraph','Old paragraph','revising','manual',7,7,9,?,?)",
            ("2025-01-01T00:00:00+00:00", "2025-01-01T00:00:00+00:00"),
        )
    path = "/api/docs/doc_legacy"
    assert client.get(path + "/revision-events").json()["record_count"] == 0
    for revision, body in ((7, "New paragraph"), (8, "New paragraph!")):
        saved = client.patch(path, headers=headers, json={"content_revision": revision, "content_md": body})
        assert saved.status_code == 200, saved.text
    events = client.get(path + "/revision-events?action=manual_edit").json()["items"]
    assert [(e["content_before"], e["content_after"]) for e in events] == [(8, 9), (7, 8)]
    detail = client.get(path + f"/revision-events/{events[0]['id']}").json()["items"][0]
    assert detail["detail"]["changes"] == [
        {"before_range": [13, 13], "after_range": [13, 14], "before": "", "after": "!"}
    ]


def test_partial_accept_keeps_attribution_across_shifted_coordinates(make_client):
    client = make_client()
    headers = setup_and_login(client)
    original = "Alpha\n\nMiddle\n\nOmega"
    proposal = "Alpha extended\n\nMiddle\n\nOmega revised"
    draft = client.post("/api/docs", headers=headers, json={"content_md": original}).json()
    path = "/api/docs/" + draft["id"]
    for selected, remaining, verified in (
        ("Alpha\n\nMiddle\n\nOmega revised", proposal, True),
        ("Alpha extended\n\nMiddle\n\nOmega", proposal, True),
        ("Alpha\n\nMiddle\n\nUser rewrite", "Alpha extended\n\nMiddle\n\nUser rewrite", False),
    ):
        if client.get(path).json()["content_md"] != original:
            current = client.get(path).json()
            client.patch(
                path, headers=headers, json={"content_revision": current["content_revision"], "content_md": original}
            )
        current = client.get(path).json()
        revision = current["content_revision"]
        previous_ids = {a["id"] for a in current["annotations"]}
        response = client.post(
            path + "/proposals",
            headers=headers,
            json={
                "revision": revision,
                "model": "Synthetic origin",
                "proposals": [{"mode": "full_doc", "text": proposal}],
            },
        )
        assert response.status_code == 201, response.text
        annotation = next(a for a in response.json()["annotations"] if a["id"] not in previous_ids)
        partial = client.patch(
            path + "/annotations/" + annotation["id"],
            headers=headers,
            json={
                "revision": revision,
                "action": "accept",
                "partial_text": selected,
                "remaining_proposal_text": remaining,
                "expected_version": annotation["version"],
            },
        )
        assert partial.status_code == 200, partial.text
        event = client.get(path + "/revision-events?limit=1").json()["items"][0]
        item = client.get(path + f"/revision-events/{event['id']}").json()["items"][0]
        assert item["proposal_item_id"] and item["detail"]["proposal_match_verified"] is verified
        next_annotation = next(a for a in partial.json()["annotations"] if a["id"] == annotation["id"])
        completed = client.patch(
            path + "/annotations/" + annotation["id"],
            headers=headers,
            json={
                "revision": partial.json()["revision"],
                "action": "accept",
                "expected_version": next_annotation["version"],
            },
        )
        assert completed.status_code == 200, completed.text
        event = client.get(path + "/revision-events?limit=1").json()["items"][0]
        final_item = client.get(path + f"/revision-events/{event['id']}").json()["items"][0]
        assert final_item["proposal_item_id"] == item["proposal_item_id"]
        assert final_item["detail"].get("proposal_match_verified", True) is verified


def test_paragraph_excludes_invalid_ranges_and_snapshot_has_one_item(make_client):
    client = make_client()
    headers = setup_and_login(client)
    original = "First paragraph.\n\nIndependent paragraph."
    doc = client.post("/api/docs", headers=headers, json={"content_md": original}).json()
    path = "/api/docs/" + doc["id"]
    first = client.post(
        path + "/proposals",
        headers=headers,
        json={
            "revision": 1,
            "proposals": [{"quote_text": "First paragraph.", "text": "Earlier suggestion"}],
        },
    ).json()["annotations"][0]
    client.patch(
        path, headers=headers, json={"revision": 1, "content_md": "Other paragraph.\n\nIndependent paragraph."}
    )
    assert not client.get(path).json()["annotations"][0]["anchor_valid"]
    removed = client.delete(path + "/annotations/" + first["id"], headers=headers)
    assert removed.status_code == 200
    annotation = client.post(
        path + "/annotations",
        headers=headers,
        json={
            "revision": 2,
            "kind": "modify",
            "start": 0,
            "end": 16,
            "quote_text": "Other paragraph.",
            "instruction": "New instruction",
        },
    ).json()
    result = client.get(path + "/revision-events", params={"annotation_id": annotation["id"]}).json()
    assert "comment_delete" not in [event["action"] for event in result["items"]]
    own = client.get(path + "/revision-events", params={"annotation_id": first["id"]}).json()
    assert any(event["action"] == "comment_delete" for event in own["items"])
    assert client.post(path + "/snapshots", headers=headers, json={"revision": 2}).status_code == 201
    snapshots = client.get(path + "/revision-events?action=snapshot").json()
    assert snapshots["item_count"] == snapshots["items"][0]["item_count"] == 1
    finalized = client.patch(
        path,
        headers=headers,
        json={
            "revision": 2,
            "content_revision": 2,
            "sync_version": client.get(path).json()["sync_version"],
            "content_md": "Other paragraph.\n\nIndependent paragraph updated.",
            "status": "finalized",
            "confirm_pending": True,
        },
    )
    assert finalized.status_code == 200, finalized.text
    event = client.get(path + "/revision-events?limit=1").json()["items"][0]
    assert event["action"] == "finalize"
    assert event["item_count"] == 2
    details = client.get(path + f"/revision-events/{event['id']}").json()
    assert [item["action"] for item in details["items"]] == ["manual_edit", "finalize"]
