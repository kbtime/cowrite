import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from conftest import setup_and_login
from test_model_routes import connection, fake_provider

from app.docs.references import SECTION_BYTES, sections


def make_route(client, headers, url):
    result = client.post(
        "/api/settings/models/connections",
        headers=headers,
        json=connection("Local reading simulation", url, "reading-model", "synthetic-test-credential"),
    )
    assert result.status_code == 201, result.text
    model_id = str(result.json()["models"][0]["id"])
    option = next(m for m in client.get("/api/settings/models").json()["options"] if m["id"] == model_id)
    client.put("/api/settings/models/defaults", headers=headers, json={"draft": model_id})
    return {"model_id": model_id, "model_confirmation": option["confirmation"]}


def create_doc(client, headers, title, content, *, folder=None, tags=(), finalize=True):
    response = client.post(
        "/api/docs",
        headers=headers,
        json={
            "title": title,
            "content_md": content,
            "folder_id": folder,
            "tags": list(tags),
        },
    )
    assert response.status_code == 201, response.text
    doc = response.json()
    if finalize:
        finalized = client.patch(
            f"/api/docs/{doc['id']}/status", headers=headers, json={"status": "finalized", "content_revision": 1}
        )
        assert finalized.status_code == 200, finalized.text
        doc = finalized.json()
    return doc


def select(candidate, purpose="knowledge"):
    return {"doc_id": candidate["doc_id"], "snapshot_id": candidate["snapshot_id"], "purpose": purpose}


def test_51_finalized_references_preflight_missing_section_retry_and_draft(make_client):
    sent = []
    fail_once = True

    def reader(data):
        nonlocal fail_once
        sent.append(data)
        if "sources" in data:
            return json.dumps(
                {"marker": data["end_marker"], "note": "All sources", "conflict": "Check conflicting examples"}
            )
        if "Fail once" == data["title"] and fail_once:
            fail_once = False
            return json.dumps({"marker": "wrong", "note": "Not complete"})
        return json.dumps({"marker": data["end_marker"], "note": f"Verified source note {data['section']}"})

    client = make_client()
    headers = setup_and_login(client)
    with fake_provider(reading_handler=reader) as (url, requests):
        route = make_route(client, headers, url)
        parent = client.post("/api/folders", headers=headers, json={"name": "Parent"}).json()["id"]
        child = client.post("/api/folders", headers=headers, json={"name": "Child", "parent_id": parent}).json()["id"]
        draft_only = create_doc(
            client, headers, "Draft only", "Never send this draft", folder=child, tags=["A"], finalize=False
        )
        resumed = create_doc(client, headers, "Resumed", "Locked finalized body", folder=child, tags=["a", "B", "a"])
        other = create_doc(client, headers, "Outside folder", "Excluded text", tags=["A", "B"])
        changed = client.patch(
            f"/api/docs/{resumed['id']}",
            headers=headers,
            json={
                "content_revision": 1,
                "content_md": "A continued revision should stay private from this request",
            },
        )
        assert changed.status_code == 200 and changed.json()["status"] == "revising"
        for number in range(49):
            tags = ["A", "B"] if number == 0 else ["A"]
            body = f"# Section {number}\n\nSynthetic body"
            if number == 0:
                body += "\n\n## Closing\n\nThe end has a special condition."
            create_doc(client, headers, f"Source {number}", body, folder=child, tags=tags)
        create_doc(client, headers, "Fail once", "This last selected source must be read.", folder=parent, tags=["A"])
        scope = {"folder": parent, "tags": ["A", "B"], "match": "any"}
        query = [("folder", parent), ("tag", "A"), ("tag", "B")]
        first = client.get("/api/references/candidates", params=query).json()
        second = client.get("/api/references/candidates", params=[*query, ("before", first["next_before"])]).json()
        assert len(first["items"]) == 50 and len(second["items"]) == 2 and second["next_before"] is None
        candidates = first["items"] + second["items"]
        assert len({row["doc_id"] for row in candidates}) == 52
        assert next(row for row in candidates if row["doc_id"] == draft_only["id"])["snapshot_id"] is None
        assert other["id"] not in {row["doc_id"] for row in candidates}
        both = client.get("/api/references/candidates", params=[*query, ("match", "all")]).json()["items"]
        assert len(both) == 2
        chosen = [
            select(row, "template" if row["title"] == "Source 0" else "knowledge")
            for row in candidates
            if row["snapshot_id"]
        ]
        titles = {row["doc_id"]: row["title"] for row in candidates}
        chosen.sort(key=lambda row: titles[row["doc_id"]] == "Fail once")
        blocked = client.post(
            "/api/references",
            headers=headers,
            json={
                **route,
                "whole_scope": scope,
                "sources": chosen[:-1],
            },
        )
        assert blocked.status_code == 409 and blocked.json()["error"] == "reference_scope_changed"
        plan = client.post(
            "/api/references",
            headers=headers,
            json={
                **route,
                "whole_scope": scope,
                "sources": chosen + [chosen[0]],
            },
        ).json()
        assert len(plan["sources"]) == 51 and not requests
        draft_start = {**route, "instruction": "Synthesize the approved references", "reference_plan_id": plan["id"]}
        assert (
            client.post("/api/docs/draft", headers=headers, json=draft_start).json()["error"] == "reference_incomplete"
        )
        for _ in range(sum(source["parts"] for source in plan["sources"])):
            progress = client.post(f"/api/references/{plan['id']}/next", headers=headers).json()
        assert len(progress["errors"]) == 1 and progress["state"] == "paused"
        assert (
            client.post("/api/docs/draft", headers=headers, json=draft_start).json()["error"] == "reference_incomplete"
        )
        assert all(not request[2]["stream"] for request in requests)
        assert any(event.get("text") == "Locked finalized body" for event in sent)
        assert all("continued revision" not in event.get("text", "") for event in sent)
        assert any("special condition" in event.get("text", "") for event in sent)
        assert all("Never send" not in event.get("text", "") for event in sent)
        before_retry = len(sent)
        for _ in range(2):
            progress = client.post(f"/api/references/{plan['id']}/next", headers=headers).json()
        assert progress["state"] == "ready"
        assert len(sent) == before_retry + 2 and sent[-2]["title"] == "Fail once" and len(sent[-1]["sources"]) == 51
        assert (
            client.post("/api/docs/draft", headers=headers, json=draft_start).json()["error"] == "reference_conflicts"
        )
        response = client.post(
            "/api/docs/draft", headers=headers, json={**draft_start, "confirm_reference_conflicts": True}
        )
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["id"] != resumed["id"] and result["reference_source_count"] == 51
        assert "Verified source note" not in result["content_md"]
        assert len(client.get(f"/api/docs/{result['id']}/reference-sources").json()["items"]) == 51
        sources = client.get(f"/api/docs/{result['id']}/reference-sources").json()["items"]
        linked = next(row for row in sources if row["doc_id"] == resumed["id"])
        assert linked["parts"] == [{"part": 1, "start": 0, "end": len("Locked finalized body")}]
        preview = client.get(f"/api/docs/{resumed['id']}/finals/{linked['snapshot_id']}/preview").json()
        assert preview["content_md"] == "Locked finalized body"
        assert client.post("/api/docs/draft", headers=headers, json=draft_start).json()["id"] == result["id"]
        assert sum(1 for request in requests if request[2]["stream"]) == 1


def test_stopping_inflight_read_and_final_drift_block_writing(make_client):
    entered, resume = Event(), Event()

    def reader(data):
        entered.set()
        assert resume.wait(timeout=5)
        return json.dumps({"marker": data["end_marker"], "note": "Read synthetic source"})

    client = make_client()
    headers = setup_and_login(client)
    with fake_provider(reading_handler=reader) as (url, requests), ThreadPoolExecutor() as pool:
        route = make_route(client, headers, url)
        doc = create_doc(client, headers, "Source", "Initial synthetic finalized text")
        selected = select(client.get("/api/references/candidates").json()["items"][0])
        plan = client.post("/api/references", headers=headers, json={**route, "sources": [selected]}).json()
        path = "/api/references/" + plan["id"]
        job = pool.submit(client.post, path + "/next", headers=headers)
        assert entered.wait(timeout=5)
        assert client.post(path + "/stop", headers=headers).json()["state"] == "paused"
        resume.set()
        assert job.result(timeout=5).json()["sources"][0]["completed"] == 0
        assert client.post(path + "/next", headers=headers).json()["state"] == "ready"
        assert (
            client.patch(
                f"/api/docs/{doc['id']}",
                headers=headers,
                json={
                    "content_revision": 1,
                    "content_md": "Later finalized text",
                },
            ).status_code
            == 200
        )
        assert (
            client.patch(
                f"/api/docs/{doc['id']}/status",
                headers=headers,
                json={
                    "content_revision": 2,
                    "status": "finalized",
                },
            ).status_code
            == 200
        )
        attempt = client.post(
            "/api/docs/draft",
            headers=headers,
            json={
                **route,
                "instruction": "Write from approved references",
                "reference_plan_id": plan["id"],
            },
        )
        assert attempt.status_code == 409 and attempt.json()["error"] == "reference_changed"
        allowed = client.post(
            "/api/docs/draft", headers=headers, json={**route, "instruction": "Write without sources"}
        )
        assert allowed.status_code == 200
        assert "reference_notes" not in requests[-1][2]["messages"][-1]["content"]


def test_sections_preserve_full_unicode_documents_and_heading_boundaries():
    body = "# Heading\n\n" + ("完整内容\n" * 4000) + "\n## Last section\n\nLast condition.\n"
    pieces = [body[start:end] for start, end in sections(body)]
    assert "".join(pieces) == body
    assert all(len(piece.encode()) <= SECTION_BYTES for piece in pieces)
    assert pieces[-1].startswith("## Last section") and pieces[-1].endswith("Last condition.\n")
