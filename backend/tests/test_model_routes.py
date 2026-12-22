import json
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

from conftest import setup_and_login

from app.db import sqlite


@contextmanager
def fake_provider(*, status=200, cost=None, reading_handler=None):
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["content-length"])))
            received.append((self.path, self.headers.get("authorization"), request))
            output = {
                "model": request["model"] + "-resolved",
                "usage": {"prompt_tokens": 120, "completion_tokens": 30},
            }
            if cost:
                output["usage"]["cost"] = cost
            self.send_response(status)
            if request.get("stream", False):
                text = (
                    '{"mode":"full_doc","text":"Polished synthetic paragraphs.","note":"Synthetic change"}\n'
                    if request["model"] == "polish-model"
                    else "# Synthetic draft\n\nSynthetic body for checks."
                )
                output["choices"] = [{"delta": {"content": text}}]
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(("data: " + json.dumps(output) + "\n\ndata: [DONE]\n\n").encode())
            else:
                content = (
                    reading_handler(json.loads(request["messages"][-1]["content"]))
                    if reading_handler
                    else '{"tags":["Suggested"],"folder_id":"invented"}'
                )
                output["choices"] = [{"message": {"content": content}}]
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(output).encode())

        def log_message(self, *_args):
            return

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", received
        finally:
            server.shutdown()
            worker.join()


def connection(name, url, model, key):
    return {
        "name": name,
        "base_url": url,
        "api_key": key,
        "include_stream_usage": True,
        "models": [
            {"provider_model": model, "label": name, "currency": "CNY", "input_price": "2", "output_price": "4"}
        ],
    }


def test_model_routing_usage_and_revisions(make_client, tmp_data_dir):
    client = make_client(base_path="/tools")
    prefix = "/tools/api"
    headers = setup_and_login(client, "/tools")
    connections = prefix + "/settings/models/connections"
    models = prefix + "/settings/models"
    with (
        fake_provider() as (draft_url, draft_calls),
        fake_provider(cost={"amount": "0.004", "currency": "USD"}) as (other_url, other_calls),
        fake_provider(status=500) as (fail_url, fail_calls),
    ):
        configs = [
            connection("Writing", draft_url, "draft-model", "synthetic-writing-secret"),
            connection("Polishing", other_url, "polish-model", "synthetic-polishing-secret"),
            connection("Offline", fail_url, "offline-model", "synthetic-offline-secret"),
        ]
        saved = [client.post(connections, json=cfg, headers=headers) for cfg in configs]
        assert [response.status_code for response in saved] == [201, 201, 201]
        draft_id, polish_id, fail_id = [str(response.json()["models"][0]["id"]) for response in saved]
        assert (
            client.put(
                models + "/defaults",
                headers=headers,
                json={
                    "draft": draft_id,
                    "revise": polish_id,
                    "organize": polish_id,
                    "suggest_organization": True,
                },
            ).status_code
            == 200
        )
        catalog = client.get(models).json()
        options = {item["id"]: item for item in catalog["options"]}
        assert "synthetic-writing-secret" not in json.dumps(catalog)
        assert catalog["connections"][0]["configured"] and catalog["connections"][0]["test_ok"] is None
        instruction = "Private synthetic draft input"
        start = {"instruction": instruction, "model_confirmation": options[draft_id]["confirmation"]}
        drafted = client.post(prefix + "/docs/draft", headers=headers, json=start)
        assert drafted.status_code == 200, drafted.text
        assert drafted.json()["source_meta"]["model"] == "draft-model-resolved"
        assert draft_calls[0][2]["stream_options"] == {"include_usage": True}
        assert other_calls == []
        changed = client.post(
            prefix + "/docs/draft",
            headers=headers,
            json={
                "instruction": instruction,
                "model_id": polish_id,
                "model_confirmation": options[polish_id]["confirmation"],
                "suggest_organization": True,
                "organize_confirmation": options[polish_id]["confirmation"],
                "tags": ["Existing"],
            },
        )
        assert changed.status_code == 200, changed.text
        assert changed.json()["tags"] == ["Existing"]
        assert changed.json()["organization_suggestion"] == {
            "tags": ["Suggested"],
            "folder_id": None,
            "folder_path": None,
        }
        assert len(other_calls) == 2 and [entry[2]["stream"] for entry in other_calls] == [True, False]
        assert all(entry[1] == "Bearer synthetic-polishing-secret" for entry in other_calls)
        assert client.get(models).json()["defaults"]["draft"] == draft_id
        failed = client.post(
            prefix + "/docs/draft", headers=headers, json={"instruction": instruction, "model_id": fail_id}
        )
        assert failed.status_code == 503 and len(fail_calls) == 1 and len(draft_calls) == 1
        doc_path = prefix + "/docs/" + drafted.json()["id"]
        stream = client.post(
            doc_path + "/revise",
            headers=headers,
            json={
                "revision": 1,
                "mode": "full_doc",
                "global_instruction": "Polish the synthetic document",
                "model_confirmation": options[polish_id]["confirmation"],
            },
        )
        assert "event: done" in stream.text
        ann = client.get(doc_path).json()["annotations"][0]
        assert ann["recorded_model"] == "polish-model-resolved"
        assert (
            client.patch(
                doc_path + "/annotations/" + ann["id"],
                headers=headers,
                json={
                    "revision": 1,
                    "action": "accept",
                    "expected_version": ann["version"],
                },
            ).status_code
            == 200
        )
        usage = client.get(
            models + "/usage",
            params={
                "since": "2020-01-01T00:00:00Z",
                "until": "2020-01-02T00:00:00Z",
            },
        ).json()
        assert usage["totals"]["calls"] == 0 and usage["totals"]["input_tokens"] is None
        from datetime import UTC, datetime, timedelta

        now = datetime.now(UTC)
        usage = client.get(
            models + "/usage",
            params={
                "since": (now - timedelta(hours=1)).isoformat(),
                "until": (now + timedelta(hours=1)).isoformat(),
            },
        ).json()
        assert usage["totals"] == {
            "calls": 5,
            "input_tokens": 480,
            "output_tokens": 120,
            "unknown_usage": 1,
            "unknown_cost": 1,
        }
        assert usage["acceptance"] == {"submitted": 1, "accepted": 1}
        assert {(item["kind"], item["currency"], item["amount"]) for item in usage["costs"]} == {
            ("actual", "USD", "0.012"),
            ("estimated", "CNY", "0.00036"),
        }
        assert [item["status"] for item in usage["items"]].count("failed") == 1
        assert sum(item["one_time"] for item in usage["items"]) == 2
        assert instruction not in json.dumps(usage) and "synthetic-writing-secret" not in json.dumps(usage)
        assert "synthetic-writing-secret" not in (tmp_data_dir / "cowrite.db").read_bytes().decode(errors="ignore")

        old = saved[0].json()
        update = {**configs[0], "api_key": None, "base_url": other_url, "version": old["version"]}
        updated = client.put(connections + "/" + str(old["id"]), json=update, headers=headers)
        assert updated.status_code == 200 and not updated.json()["api_key_configured"]
        stale = client.post(prefix + "/docs/draft", headers=headers, json=start)
        assert stale.status_code == 409 and len(other_calls) == 3
        with sqlite.connect(tmp_data_dir / "cowrite.db") as db:
            assert db.execute("SELECT key_encrypted FROM llm_connections WHERE id=?", (old["id"],)).fetchone()[0] == ""
