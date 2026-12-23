import json
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from threading import Thread

import pytest
import uvicorn
from conftest import setup_and_login

from app.db import sqlite

WEB = {"X-Requested-With": "cowrite"}
API = "/api/handoffs"


def post(client, path, data, headers=WEB, status=200):
    response = client.post(path, json=data, headers=headers)
    assert response.status_code == status, response.text
    return response.json()


def samples(client):
    content = "one\n\nprivate-two\n\nthree\n\nprivate-four\n\nfive\n"
    docs = [post(client, "/api/docs", {"title": "同名", "content_md": content}, status=201) for _ in range(2)]
    path = f"/api/docs/{docs[0]['id']}"
    annotations = []
    for part in content.strip().split("\n\n"):
        start = content.index(part)
        annotations.append(
            post(
                client,
                path + "/annotations",
                {
                    "revision": docs[0]["revision"],
                    "start": start,
                    "end": start + len(part),
                    "quote_text": part,
                    "instruction": f"instruction-{part}",
                },
                status=201,
            )["id"]
        )
    return docs, path, annotations


def pair(client, label="one"):
    result = post(
        client,
        API + "/targets",
        {
            "device": f"device-{label}",
            "assistant": f"assistant-{label}",
            "session": f"fixed-{label}",
        },
        status=201,
    )
    bridge = {"Authorization": "Bearer " + result["credential"]}
    assert client.get(API + "/inbox", headers=bridge).json() == {"ids": []}
    return result, bridge


def preview_round(client, path, ids, target):
    return post(
        client,
        path + "/handoffs/preview",
        {
            "annotation_ids": ids,
            "target_id": target["id"],
            "instruction": "保留开头的口语感",
        },
        status=201,
    )


def claim_round(client, task, bridge, claim_id="claimer"):
    response = post(client, task + "/claim", {"claim_id": claim_id}, bridge)
    return {"Authorization": "Bearer " + response["credential"]}


@pytest.mark.parametrize("auth_mode", ["local", "password"])
def test_selected_round_trip(make_client, auth_mode):
    client = make_client(cowrite_auth_mode=auth_mode)
    if auth_mode == "password":
        setup_and_login(client)
    docs, path, ids = samples(client)
    target = post(
        client,
        API + "/targets",
        {
            "device": "synthetic-device",
            "assistant": "synthetic-assistant",
            "session": "synthetic-fixed",
        },
        status=201,
    )
    bridge = {"Authorization": "Bearer " + target["credential"]}
    assert client.get(API + "/inbox", headers=bridge).json() == {"ids": []}
    selected = ids[::2]
    preview = post(
        client,
        path + "/handoffs/preview",
        {
            "annotation_ids": selected,
            "target_id": target["id"],
            "instruction": "保留开头的口语感",
        },
        status=201,
    )
    pending = post(client, API + "/" + preview["id"] + "/confirm", {})
    assert pending["state"] == "waiting"
    assert client.get(API + "/inbox", headers=bridge).json() == {"ids": [preview["id"]]}
    task = API + "/" + preview["id"]
    post(client, task + "/delivered", {}, bridge)
    claim = post(client, task + "/claim", {"claim_id": "claimer"}, bridge)
    assert claim["packet"] == preview["packet"]
    assert "private-" not in str(claim)
    lease = {"Authorization": "Bearer " + claim["credential"]}
    entries = [
        {"annotation_id": selected[0], "kind": "suggestion", "text": "ONE"},
        {"annotation_id": selected[1], "kind": "suggestion", "text": "THREE"},
        {"annotation_id": selected[2], "kind": "question", "text": "缺多少数字？"},
    ]
    payload = {"doc_id": docs[0]["id"], "submission_id": "submission", "items": entries}
    post(client, task + "/result", {**payload, "items": entries[:2]}, lease, status=422)
    receipt = post(client, task + "/result", payload, lease)
    assert post(client, task + "/result", payload, lease) == receipt
    assert client.get(path).json()["content_md"] == docs[0]["content_md"]
    restored = client.get(path + "/handoffs").json()["items"][0]
    assert restored["state"] == "returned"
    assert restored["items"][-1]["kind"] == "question"
    assert client.get(API + "/summary").json()["items"] == {
        docs[0]["id"]: {"id": preview["id"], "state": "returned", "delivered_at": restored["delivered_at"]}
    }
    assert client.patch(path + "/meta", json={"tags": ["tag-only"]}, headers=WEB).status_code == 200
    decisions = [{"id": item["id"], "action": "accept"} for item in restored["items"][:2]]
    post(client, task + "/decide", {"items": decisions})
    reply = post(client, task + "/reply", {"annotation_id": selected[2], "text": "42"}, status=201)
    child = post(client, API + "/" + reply["id"] + "/claim", {"claim_id": "followup"}, bridge)
    assert child["packet"]["items"] == [
        {"annotation_id": selected[2], "kind": "modify", "question": "缺多少数字？", "reply": "42"}
    ]
    updated = client.get(path).json()
    assert updated["content_md"] == "ONE\n\nprivate-two\n\nTHREE\n\nprivate-four\n\nfive\n"
    assert [item["status"] for item in updated["annotations"] if item["id"] in ids[1::2] + ids[4:]] == ["open"] * 3
    assert client.get(f"/api/docs/{docs[1]['id']}").json() == docs[1]


@pytest.mark.parametrize("edit", ["none", "editor_shape", "mark", "body", "annotation"])
def test_question_after_accepting_in_document_with_four_newlines(make_client, edit):
    client = make_client(cowrite_auth_mode="local")
    content = "one\n\n\n\nfive"
    doc = post(client, "/api/docs", {"title": "Synthetic", "content_md": content}, status=201)
    path = f"/api/docs/{doc['id']}"
    ids = [
        post(
            client,
            path + "/annotations",
            {
                "revision": doc["revision"],
                "start": content.index(text),
                "end": content.index(text) + len(text),
                "quote_text": text,
                "instruction": "Synthetic",
            },
            status=201,
        )["id"]
        for text in ("one", "five")
    ]
    target, bridge = pair(client)
    task = API + "/" + preview_round(client, path, ids, target)["id"]
    post(client, task + "/confirm", {})
    lease = claim_round(client, task, bridge)
    post(
        client,
        task + "/result",
        {
            "doc_id": doc["id"],
            "submission_id": "result",
            "items": [
                {"annotation_id": ids[0], "kind": "suggestion", "text": "ONE"},
                {"annotation_id": ids[1], "kind": "question", "text": "How many?"},
            ],
        },
        lease,
    )
    round_items = client.get(path + "/handoffs").json()["items"][0]["items"]
    post(client, task + "/decide", {"items": [{"id": round_items[0]["id"], "action": "accept"}]})
    accepted = client.get(path).json()
    assert accepted["content_md"] == "ONE\n\n\n\nfive"
    assert accepted["content_revision"] == 2
    assert [node["type"] for node in accepted["doc_json"]["content"]] == ["paragraph", "paragraph"]
    body = {"revision": 2, "content_revision": 2}
    if edit == "editor_shape":
        tree = accepted["doc_json"]
        tree["content"].insert(1, {"type": "paragraph"})
        assert (
            client.patch(
                path, json={**body, "content_md": accepted["content_md"], "doc_json": tree}, headers=WEB
            ).json()["content_revision"]
            == 3
        )
        event = client.get(path + "/revision-events").json()["items"][0]
        evidence = client.get(path + f"/revision-events/{event['id']}").json()["items"][0]["detail"]
        assert evidence == {"changes": [], "editor_state_changed": True}
    elif edit == "mark":
        tree = accepted["doc_json"]
        tree["content"][1]["content"][0]["marks"] = [{"type": "highlight", "attrs": {"color": "#ffe0db"}}]
        assert (
            client.patch(
                path, json={**body, "content_md": accepted["content_md"], "doc_json": tree}, headers=WEB
            ).json()["content_revision"]
            == 3
        )
        assert client.get(path).json()["semantic_marks"]
    elif edit == "body":
        assert (
            client.patch(path, json={**body, "content_md": accepted["content_md"] + "!"}, headers=WEB).json()[
                "content_revision"
            ]
            == 3
        )
    elif edit == "annotation":
        changed = client.patch(path + "/annotations/" + ids[1], json={**body, "instruction": "Changed"}, headers=WEB)
        assert changed.status_code == 200 and changed.json()["content_revision"] == 2
    reply = post(
        client, task + "/reply", {"annotation_id": ids[1], "text": "42"}, status=201 if edit == "none" else 409
    )
    if edit != "none":
        assert reply["error"] == "handoff_question_stale"


def test_isolation_scope_and_claim_race(make_client):
    client = make_client(cowrite_auth_mode="local")
    docs, path, ids = samples(client)
    first, bridge = pair(client)
    post(
        client,
        API + "/targets",
        {
            "device": "device-one",
            "assistant": "assistant-one",
            "session": "fixed-one",
        },
        status=409,
    )
    for channel in ("orca", "codex", "antigravity", "workbuddy"):
        post(
            client,
            API + "/targets",
            {
                "device": "device-one",
                "assistant": "assistant-one",
                "session": "fixed-one",
                "channel": channel,
            },
            status=422,
        )
    _, other = pair(client, "other")
    draft = preview_round(client, path, ids[::2], first)
    task = API + "/" + draft["id"]
    assert client.get(API + "/inbox", headers=bridge).json()["ids"] == []
    post(client, task + "/claim", {"claim_id": "early"}, bridge, status=409)
    post(client, task + "/confirm", {})
    post(client, task + "/claim", {"claim_id": "wrong"}, other, status=404)
    post(client, task + "/claim", {"claim_id": "admin"}, status=401)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(
            pool.map(
                lambda name: client.post(task + "/claim", json={"claim_id": name}, headers=bridge), ["first", "second"]
            )
        )
    assert sorted(response.status_code for response in responses) == [200, 409]
    index = next(i for i, response in enumerate(responses) if response.status_code == 200)
    lease = claim_round(client, task, bridge, ["first", "second"][index])
    assert lease["Authorization"].endswith(responses[index].json()["credential"])
    for credentials in (lease, bridge):
        assert client.get(path, headers=credentials).status_code == 401
        assert client.get(API + "/targets", headers=credentials).status_code == 401
    assert client.get(API + "/inbox", headers=lease).status_code == 401
    items = [{"annotation_id": ann, "kind": "no_change", "text": "无需修改"} for ann in ids[::2]]
    payload = {"doc_id": docs[0]["id"], "submission_id": "answer", "items": items}
    post(client, task + "/result", payload, bridge, status=401)
    for invalid in (
        {**payload, "doc_id": docs[1]["id"]},
        {**payload, "items": [items[0], items[0], items[2]]},
        {**payload, "items": [{**items[0], "annotation_id": ids[1]}, *items[1:]]},
    ):
        post(client, task + "/result", invalid, lease, status=422)
    assert client.get(path + "/handoffs").json()["items"][0]["items"] == []
    with ThreadPoolExecutor(max_workers=2) as pool:
        receipts = list(pool.map(lambda _: post(client, task + "/result", payload, lease), range(2)))
    assert receipts[0] == receipts[1]
    assert len(client.get(path + "/handoffs").json()["items"][0]["items"]) == 3
    post(client, task + "/result", {**payload, "submission_id": "other"}, lease, status=409)


def test_cancel_replace_expire_and_revoke(make_client):
    client = make_client(cowrite_auth_mode="local")
    docs, path, ids = samples(client)
    recipient, bridge = pair(client)
    replacement, next_bridge = pair(client, "next")
    old = API + "/" + preview_round(client, path, [ids[0]], recipient)["id"]
    post(client, old + "/confirm", {})
    lease = claim_round(client, old, bridge)
    fresh = API + "/" + preview_round(client, path, [ids[0]], replacement)["id"]
    post(client, fresh + "/confirm", {"replaces": old.rsplit("/", 1)[1]})
    payload = {
        "doc_id": docs[0]["id"],
        "submission_id": "late",
        "items": [{"annotation_id": ids[0], "kind": "suggestion", "text": "ONE"}],
    }
    post(client, old + "/result", payload, lease, status=409)
    post(client, fresh + "/claim", {"claim_id": "old"}, bridge, status=404)
    new_lease = claim_round(client, fresh, next_bridge)
    post(client, fresh + "/cancel", {})
    post(client, fresh + "/result", payload, new_lease, status=409)
    expiring = API + "/" + preview_round(client, path, [ids[0]], replacement)["id"]
    post(client, expiring + "/confirm", {})
    expired_lease = claim_round(client, expiring, next_bridge)
    clock = client.app.state.clock
    clock.now = lambda previous=clock.now(): previous + timedelta(minutes=31)
    post(client, expiring + "/result", payload, expired_lease, status=409)
    assert client.get(path + "/handoffs").json()["items"][0]["state"] == "expired"
    assert client.delete(API + "/targets/" + replacement["id"], headers=WEB).status_code == 204
    assert client.get(API + "/inbox", headers=next_bridge).status_code == 401


def test_local_pair_does_not_survive_auth_mode_change(make_client):
    local = make_client(cowrite_auth_mode="local")
    docs, path, ids = samples(local)
    recipient, bridge = pair(local)
    task = API + "/" + preview_round(local, path, [ids[0]], recipient)["id"]
    post(local, task + "/confirm", {})
    lease = claim_round(local, task, bridge)
    protected = make_client(cowrite_auth_mode="password")
    assert protected.get(API + "/inbox", headers=bridge).status_code == 401
    post(
        protected,
        task + "/result",
        {
            "doc_id": docs[0]["id"],
            "submission_id": "answer",
            "items": [{"annotation_id": ids[0], "kind": "suggestion", "text": "ONE"}],
        },
        lease,
        status=401,
    )


def test_snapshot_restore_cannot_reopen_handoff_as_ordinary_proposal(make_client):
    client = make_client(cowrite_auth_mode="local")
    docs, path, ids = samples(client)
    recipient, bridge = pair(client)
    task = API + "/" + preview_round(client, path, ids[:1], recipient)["id"]
    post(client, task + "/confirm", {})
    lease = claim_round(client, task, bridge)
    post(
        client,
        task + "/result",
        {
            "doc_id": docs[0]["id"],
            "submission_id": "answer",
            "items": [{"annotation_id": ids[0], "kind": "suggestion", "text": "ONE"}],
        },
        lease,
    )
    result = client.get(path + "/handoffs").json()["items"][0]["items"][0]
    post(client, task + "/decide", {"items": [{"id": result["id"], "action": "accept"}]})
    snapshot = next(
        item for item in client.get(path + "/snapshots").json()["items"] if item["trigger"] == "before_batch_accept"
    )
    current = client.get(path).json()
    restored = post(
        client,
        path + "/snapshots/" + snapshot["id"] + "/restore",
        {
            "revision": current["revision"],
            "reopen_annotation_ids": [ids[0]],
        },
    )
    assert restored["content_md"] == docs[0]["content_md"]
    annotation = next(item for item in restored["annotations"] if item["id"] == ids[0])
    assert annotation["status"] != "proposed"
    assert annotation["proposal_text"] is None


@pytest.mark.parametrize(
    ("stage", "change", "expected"),
    [
        ("waiting", "annotation", "stale"),
        ("claimed", "timeout", "expired"),
        ("returned", "content", "stale"),
        ("returned", "annotation", "stale"),
        ("returned", "finalized", "stale"),
        ("returned", "tags", "returned"),
        ("returned", "timeout", "returned"),
    ],
)
def test_summary_matches_detail_and_only_lists_actionable_rounds(make_client, stage, change, expected):
    client = make_client(cowrite_auth_mode="local")
    docs, path, ids = samples(client)
    recipient, bridge = pair(client)
    draft = preview_round(client, path, ids[:1], recipient)
    task = API + "/" + draft["id"]
    post(client, task + "/confirm", {})
    if stage != "waiting":
        lease = claim_round(client, task, bridge)
    if stage == "returned":
        post(
            client,
            task + "/result",
            {
                "doc_id": docs[0]["id"],
                "submission_id": "answer",
                "items": [{"annotation_id": ids[0], "kind": "suggestion", "text": "ONE"}],
            },
            lease,
        )
    doc = client.get(path).json()
    revision = doc["content_revision"]
    if change == "timeout":
        clock = client.app.state.clock
        clock.now = lambda previous=clock.now(): previous + timedelta(days=2)
    else:
        url, values = {
            "content": (path, {"content_md": doc["content_md"] + "\nUpdated"}),
            "annotation": (path + "/annotations/" + ids[0], {"instruction": "Changed"}),
            "finalized": (
                path + "/status",
                {"status": "finalized", "confirm_pending": True, "sync_version": doc["sync_version"]},
            ),
            "tags": (path + "/meta", {"tags": ["one"]}),
        }[change]
        if change != "tags":
            values.update(revision=revision, content_revision=revision)
        response = client.patch(url, json=values, headers=WEB)
        assert response.status_code == 200, response.text
    detail = client.get(path + "/handoffs").json()["items"][0]
    assert detail["state"] == expected
    summary = client.get(API + "/summary").json()["items"]
    if stage == "returned":
        assert summary[doc["id"]]["state"] == expected
    else:
        assert doc["id"] not in summary
    if change == "finalized":
        reopened = client.patch(path + "/status", json={"status": "revising"}, headers=WEB)
        assert reopened.status_code == 200
        assert client.get(path + "/handoffs").json()["items"][0]["state"] == "stale"


def test_handoff_history_filters_by_assistant_and_preserves_distinct_times(make_client):
    client = make_client(cowrite_auth_mode="local")
    docs, path, ids = samples(client)
    recipient, bridge = pair(client)
    task = API + "/" + preview_round(client, path, ids[:1], recipient)["id"]
    post(client, task + "/confirm", {})
    lease = claim_round(client, task, bridge)
    post(
        client,
        task + "/result",
        {
            "doc_id": docs[0]["id"],
            "submission_id": "answer",
            "items": [{"annotation_id": ids[0], "kind": "suggestion", "text": "ONE"}],
        },
        lease,
    )
    received = client.get(path + "/handoffs").json()["items"][0]
    clock = client.app.state.clock
    clock.now = lambda previous=clock.now(): previous + timedelta(minutes=2)
    post(client, task + "/decide", {"items": [{"id": received["items"][0]["id"], "action": "accept"}]})
    assert docs[0]["id"] not in client.get(API + "/summary").json()["items"]
    events = client.get(path + "/revision-events", params={"actor": "assistant-one", "processed": True}).json()["items"]
    assert len(events) == 1
    event = events[0]
    assert event["action"] == "handoff_decide"
    detail = client.get(path + "/revision-events/" + str(event["id"])).json()["items"][0]["detail"]
    assert detail["handoff_assistant"] == "assistant-one"
    assert detail["handoff_submitted_at"] == received["submitted_at"] < event["created_at"]
    assert event["actor_label"] != detail["handoff_assistant"]
    assert not client.get(
        path + "/revision-events", params={"actor": "assistant", "processed": True, "q": "invalid"}
    ).json()["items"]


def test_blank_modify_rejects_entire_submission_but_delete_still_accepts_empty(make_client):
    client = make_client(cowrite_auth_mode="local")
    doc = post(client, "/api/docs", {"title": "synthetic", "content_md": "modify\n\ndelete\n"}, status=201)
    path = "/api/docs/" + doc["id"]
    ids = []
    for kind, start, end in (("modify", 0, 6), ("delete", 8, 14)):
        ids.append(
            post(
                client,
                path + "/annotations",
                {
                    "revision": doc["revision"],
                    "kind": kind,
                    "start": start,
                    "end": end,
                    "quote_text": doc["content_md"][start:end],
                    "instruction": kind,
                },
                status=201,
            )["id"]
        )
    target, bridge = pair(client)
    task = API + "/" + preview_round(client, path, ids, target)["id"]
    post(client, task + "/confirm", {})
    lease = claim_round(client, task, bridge)
    items = [
        {"annotation_id": ids[0], "kind": "suggestion", "text": " \t\n"},
        {"annotation_id": ids[1], "kind": "suggestion", "text": ""},
    ]
    payload = {"doc_id": doc["id"], "submission_id": "answer", "items": items}
    post(client, task + "/result", payload, lease, status=422)
    restored = client.get(path + "/handoffs").json()["items"][0]
    assert not restored["items"] and restored["state"] == "claimed"
    items[0]["text"] = "MODIFY"
    assert post(client, task + "/result", payload, lease)["state"] == "returned"
    round_items = client.get(path + "/handoffs").json()["items"][0]["items"]
    db = sqlite.connect(client.app.state.settings.resolved_db_path)
    try:
        with db:
            db.execute("UPDATE handoff_results SET text=? WHERE id=?", (" \t", round_items[0]["id"]))
    finally:
        db.close()
    post(
        client,
        task + "/decide",
        {"items": [{"id": item["id"], "action": "accept"} for item in reversed(round_items)]},
        status=422,
    )
    assert client.get(path).json()["content_md"] == doc["content_md"]
    assert all(item["decision"] is None for item in client.get(path + "/handoffs").json()["items"][0]["items"])


@pytest.mark.parametrize("changed", ["content", "annotation"])
@pytest.mark.parametrize("when", ["before_confirm", "before_submit", "before_accept"])
def test_stale_cannot_be_accepted(make_client, changed, when):
    client = make_client(cowrite_auth_mode="local")
    docs, path, ids = samples(client)
    recipient, bridge = pair(client)
    task = API + "/" + preview_round(client, path, ids[::2][:2], recipient)["id"]
    if when != "before_confirm":
        post(client, task + "/confirm", {})
        lease = claim_round(client, task, bridge)
    payload = {
        "doc_id": docs[0]["id"],
        "submission_id": "answer",
        "items": [
            {"annotation_id": ids[0], "kind": "suggestion", "text": "ONE"},
            {"annotation_id": ids[2], "kind": "suggestion", "text": "THREE"},
        ],
    }
    if when == "before_accept":
        post(client, task + "/result", payload, lease)
    detail = client.get(path).json()
    revision = detail["content_revision"]
    if changed == "content":
        update = client.patch(
            path,
            json={"content_revision": revision, "content_md": detail["content_md"] + "\nNew paragraph."},
            headers=WEB,
        )
    else:
        update = client.patch(
            path + "/annotations/" + ids[0],
            json={"revision": revision, "content_revision": revision, "instruction": "updated"},
            headers=WEB,
        )
    assert update.status_code == 200, update.text
    if when == "before_confirm":
        post(client, task + "/confirm", {}, status=409)
        return
    if when == "before_submit":
        assert post(client, task + "/result", payload, lease)["state"] == "stale"
    restored = client.get(path + "/handoffs").json()["items"][0]
    assert restored["stale"]
    decision = {"id": restored["items"][0]["id"], "action": "accept"}
    post(client, task + "/decide", {"items": [decision]}, status=409)
    post(
        client,
        task + "/decide",
        {"items": [{"id": item["id"], "action": "accept"} for item in restored["items"]]},
        status=409,
    )
    post(client, task + "/decide", {"items": [decision, decision]}, status=422)
    current = client.get(path).json()
    normal = client.patch(
        path + "/annotations/" + ids[0],
        json={
            "revision": current["content_revision"],
            "content_revision": current["content_revision"],
            "action": "accept",
        },
        headers=WEB,
    )
    assert normal.status_code == 409
    post(
        client,
        path + "/annotations/batch",
        {
            "revision": current["content_revision"],
            "content_revision": current["content_revision"],
            "action": "accept",
            "annotation_ids": [ids[0]],
        },
    )
    assert client.get(path).json()["content_md"] == current["content_md"]


def test_migration_from_6_preserves_data(tmp_data_dir, monkeypatch):
    path = tmp_data_dir / "cowrite.db"
    original = sqlite.list_migrations
    monkeypatch.setattr(
        sqlite, "list_migrations", lambda: [(version, sql) for version, sql in original() if version <= 6]
    )
    assert sqlite.init(path)[-1] == 6
    db = sqlite.connect(path)
    try:
        with db:
            db.execute(
                "INSERT INTO docs(id,title,content_md,base_content_md,status,source_type,revision,content_revision,"
                "sync_version,created_at,updated_at) VALUES('doc_legacy','旧稿','旧正文','旧正文','revising','manual',3,3,5,?,?)",
                ("2025-01-01T00:00:00+00:00", "2025-01-01T00:00:00+00:00"),
            )
        before = db.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
        monkeypatch.setattr(sqlite, "list_migrations", original)
        assert sqlite.init(path) == [7, 8, 9]
        assert sqlite.init(path) == []
        assert db.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0] == before + 3
        assert tuple(
            db.execute("SELECT content_md, content_revision, sync_version FROM docs WHERE id='doc_legacy'").fetchone()
        ) == ("旧正文", 3, 5)
    finally:
        db.close()


def test_bridge_loopback_end_to_end(make_client, tmp_path):
    client = make_client(cowrite_auth_mode="local")
    _, path, ids = samples(client)
    recipient, _ = pair(client)
    preview = preview_round(client, path, ids[::2], recipient)
    handoff_id = preview["id"]
    post(client, API + "/" + handoff_id + "/confirm", {})
    script = Path(__file__).resolve().parents[2] / "scripts" / "cowrite-handoff.py"
    state = tmp_path / "bridge"
    state.mkdir(mode=0o700)
    server = uvicorn.Server(uvicorn.Config(client.app, lifespan="off", access_log=False, log_level="critical"))
    with socket.socket() as address:
        address.bind(("127.0.0.1", 0))
        site = f"http://127.0.0.1:{address.getsockname()[1]}"
        fd = (state / "connection.json").open("w")
        with fd:
            (state / "connection.json").chmod(0o600)
            json.dump({"site": site, "credential": recipient["credential"]}, fd)
        thread = Thread(target=server.run, kwargs={"sockets": [address]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and time.monotonic() < deadline and thread.is_alive():
                time.sleep(0.01)
            assert server.started
            command = [sys.executable, str(script), "--state", str(state)]

            def run(*args, payload=None):
                return subprocess.run(  # noqa: S603 - known Python interpreter and fixture-local script
                    [*command, *args], input=payload, text=True, capture_output=True, check=True, timeout=8
                ).stdout.strip()

            assert run("inbox") == handoff_id
            assert run("inbox") == ""
            assert run("claim", handoff_id) == handoff_id
            task = state / handoff_id
            assert (task / "material.json").stat().st_mode & 0o777 == 0o600
            assert json.loads((task / "material.json").read_text()) == preview["packet"]
            assert (
                run(
                    "submit",
                    handoff_id,
                    payload=json.dumps(
                        {"items": [{"annotation_id": item, "kind": "no_change", "text": "充分"} for item in ids[::2]]}
                    ),
                )
                == "returned"
            )
            assert not (task / "lease.json").exists()
        finally:
            server.should_exit = True
            thread.join(timeout=5)
