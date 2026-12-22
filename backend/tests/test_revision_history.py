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
