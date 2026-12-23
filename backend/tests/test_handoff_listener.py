import importlib.util
import json
import socket
import subprocess
import sys
import time
from pathlib import Path
from threading import Thread

import pytest
import uvicorn
from conftest import setup_and_login
from test_handoffs import API, pair, post, preview_round, samples

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "cowrite-handoff.py"


@pytest.fixture
def bridge():
    spec = importlib.util.spec_from_file_location("handoff_bridge", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def receiver(make_client, tmp_path, bridge):
    client = make_client(cowrite_auth_mode="password")
    setup_and_login(client)
    target, _ = pair(client)
    docs, path, ids = samples(client)
    preview = preview_round(client, path, ids[::2], target)
    post(client, f"{API}/{preview['id']}/confirm", {})
    other, _ = pair(client, "other")
    other_docs, other_path, other_ids = samples(client)
    other_preview = preview_round(client, other_path, other_ids[:1], other)
    post(client, f"{API}/{other_preview['id']}/confirm", {})
    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    app_server = uvicorn.Server(uvicorn.Config(client.app, lifespan="off", access_log=False, log_level="critical"))
    with socket.socket() as address:
        address.bind(("127.0.0.1", 0))
        site = f"http://127.0.0.1:{address.getsockname()[1]}"
        bridge.save_json(state / "connection.json", {"site": site, "credential": target["credential"]})
        thread = Thread(target=app_server.run, kwargs={"sockets": [address]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not app_server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.01)
            assert app_server.started
            yield client, state, site, target, docs[0], preview, other_path, other_docs[0]
        finally:
            app_server.should_exit = True
            thread.join(timeout=5)
            assert not thread.is_alive()


def command(state, *args, data=None, code=0):
    result = subprocess.run(  # noqa: S603 - known interpreter and checked-in test subject
        [sys.executable, str(SCRIPT), "--state", str(state), *args],
        input=data,
        text=True,
        capture_output=True,
        timeout=5,
        check=False,
    )
    assert result.returncode == code, result.stderr
    return result.stdout


def test_listener_recovers_notice_explicit_accept_and_return(receiver, tmp_path):
    client, state, _, _, doc, preview, other_path, other_doc = receiver
    job = preview["id"]
    assert command(state, "listen", "--once").strip() == job
    assert command(state, "listen", "--once") == ""
    pending = json.loads(command(state, "pending"))
    generation = pending["generation"]
    args = ("--generation", generation)
    assert pending["tasks"] == {job: "waiting"}
    assert command(state, "packet", job, *args, code=1) == ""
    assert command(state, "accept", job, "--generation", "wrong", code=1) == ""
    command(state, "accept", job, *args)
    packet = command(state, "packet", job, *args)
    assert json.loads(packet) == {"id": job, "packet": preview["packet"]}
    assert "private-" not in packet
    assert command(state, "packet", job, *args, code=1) == ""

    # A synthetic stdio processor sees the packet and emits only ID-bound results.
    processor = """import json, os, sys
from pathlib import Path
assert not list(Path.cwd().iterdir())
assert set(os.environ) <= {'LANG', 'LC_CTYPE', '__CF_USER_TEXT_ENCODING'}
payload = json.load(sys.stdin)
assert set(payload) == {'id', 'packet'}
assert [entry['quote'] for entry in payload['packet']['items']] == ['one', 'three', 'five']
print(json.dumps({'id': payload['id'], 'items': [
    {'annotation_id': entry['annotation_id'], 'kind': 'suggestion', 'text': entry['quote'].upper()}
    for entry in payload['packet']['items']
]}))
"""
    work = tmp_path / "receiver"
    work.mkdir(mode=0o700)
    output = subprocess.run(  # noqa: S603 - deterministic synthetic receiver with credential-free environment
        [sys.executable, "-I", "-c", processor],
        input=packet,
        text=True,
        capture_output=True,
        check=True,
        timeout=5,
        cwd=work,
        env={"LANG": "C"},
        close_fds=True,
    ).stdout
    assert command(state, "return", job, *args, data=output).strip() == "queued"
    assert command(state, "listen", "--once").strip() == f"{job} returned"
    assert command(state, "listen", "--once") == ""
    entry = client.get(f"/api/docs/{doc['id']}/handoffs").json()["items"][0]
    assert entry["state"] == "returned" and len(entry["items"]) == 3
    assert client.get(f"/api/docs/{doc['id']}").json()["content_md"] == doc["content_md"]
    assert client.get(other_path).json()["content_md"] == other_doc["content_md"]
    assert client.get(other_path + "/handoffs").json()["items"][0]["state"] == "waiting"


def test_durable_replay_after_http_receipts_are_lost(receiver, bridge, monkeypatch, capsys):
    client, state, _, _, doc, preview, _, _ = receiver
    job = preview["id"]
    miss = {"delivered", "claim", "result"}
    real_request = bridge.request
    sent = {}

    def lose_receipt(site, path, credential, data=None):
        action = path.rsplit("/", 1)[-1]
        if action != "inbox":
            sent.setdefault(action, []).append(data)
        response = real_request(site, path, credential, data)
        if action in miss:
            miss.remove(action)
            raise bridge.Offline("synthetic lost receipt")
        return response

    monkeypatch.setattr(bridge, "request", lose_receipt)
    make = lambda: bridge.Listener(state, initialize=True)  # noqa: E731 - simulate a fresh listener
    with pytest.raises(bridge.Offline):
        make().tick()
    assert capsys.readouterr().out.strip() == job
    make().tick()
    assert capsys.readouterr().out == ""
    generation = make().generation
    make().accept(job, generation)
    with pytest.raises(bridge.Offline):
        make().packet(job, generation)
    packet = make().packet(job, generation)
    with pytest.raises(bridge.BridgeError):
        make().packet(job, generation)
    make().result(
        job,
        generation,
        {
            "id": job,
            "items": [
                {"annotation_id": entry["annotation_id"], "kind": "suggestion", "text": entry["quote"].upper()}
                for entry in packet["packet"]["items"]
            ],
        },
    )
    with pytest.raises(bridge.Offline):
        make().tick()
    path = f"/api/docs/{doc['id']}/handoffs"
    returned = client.get(path).json()
    make().tick()
    make().tick()
    assert client.get(path).json() == returned
    assert sent["claim"][0] == sent["claim"][1]
    assert sent["result"][0] == sent["result"][1]
    assert len(sent["result"]) == 2
    assert bridge.read_json(make().path(job)) == {"phase": "returned"}


def test_listener_lock_generation_and_cancel(receiver, bridge):
    client, state, site, target, _, preview, _, _ = receiver
    with bridge.lock(state / "notifications.lock"):
        assert command(state, "listen", "--once", code=1) == ""
    listener = bridge.Listener(state, initialize=True)
    listener.tick()
    job = preview["id"]
    listener.accept(job, listener.generation)
    replacement, _ = pair(client, "replacement")
    switch = state / "connection.json"
    bridge.save_json(switch, {"site": site, "credential": replacement["credential"]})
    assert command(state, "packet", job, "--generation", listener.generation, code=1) == ""
    bridge.save_json(switch, {"site": site, "credential": target["credential"]})
    post(client, f"{API}/{job}/cancel", {})
    assert command(state, "packet", job, "--generation", listener.generation, code=1) == ""
    assert bridge.read_json(listener.path(job)) == {"phase": "blocked"}
