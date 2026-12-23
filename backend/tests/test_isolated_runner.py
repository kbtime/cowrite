"""The offline tests never read the operator's login or start an actual model."""

import importlib
import json
import socket
import sys
import tempfile
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


@pytest.fixture
def runner(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    isolated = importlib.import_module("cowrite_isolated")
    monkeypatch.setattr(isolated, "HOME", tmp_path.resolve())
    return isolated


@pytest.fixture
def packet():
    return {
        "id": "order",
        "instruction": "",
        "items": [
            {
                "annotation_id": "A",
                "kind": "modify",
                "quote": "测试段落",
                "instruction": "精简",
                "mark_instructions": [],
            }
        ],
    }


@pytest.mark.parametrize(("key", "client"), [("dsh", "dsh"), ("codex", "codex"), ("orca", "codex")])
def test_cold_environment_scoped_to_one_provider(runner, monkeypatch, tmp_path, key, client):
    monkeypatch.setenv("COWRITE_CANARY", "synthetic")
    monkeypatch.setenv("NO_PROXY", "*")
    monkeypatch.setenv("HOME", "/unused")
    monkeypatch.setenv("COWRITE_TOKEN", "fixture")
    assert runner.client_for(key) == client
    root = tmp_path / "worker"
    root.mkdir()
    exe, args, env, policy = runner.settings(client, root, 42123)
    assert str(root) == env["HOME"] and not {"COWRITE_CANARY", "COWRITE_TOKEN", "NO_PROXY"} & env.keys()
    assert env["HTTPS_PROXY"] == "http://127.0.0.1:42123" and args[-1] == "-"
    assert "read-only" in args
    assert str(exe) in policy and "(deny default)" in policy and "(deny process-fork)" in policy
    assert ("auth.json" in policy) == (client == "codex")
    assert (".credentials.yaml" in policy) == (client == "dsh")
    if client == "dsh":
        patch = (root / "local.yml").read_text()
        assert "allow: []" in patch and "deepseek-v4-flash" in patch
    else:
        assert {"--ignore-user-config", "--ephemeral", "shell_tool", "code_mode_host"} <= set(args)


def test_gate_rejects_cross_provider_and_local_connections(runner, monkeypatch):
    with runner.gate("dsh") as server:

        def blocked(*_args, **_kwargs):
            pytest.fail("An unapproved target reached DNS")

        monkeypatch.setattr(socket, "getaddrinfo", blocked)
        for endpoint in (
            "chatgpt.com:443",
            "127.0.0.1:8100",
            "api.deepseek.com:444",
            "api.deepseek.com.example.invalid:443",
        ):
            with socket.socket() as conn:
                conn.settimeout(2)
                conn.connect(server.server_address)
                conn.sendall(f"CONNECT {endpoint} HTTP/1.1\r\n\r\n".encode())
                assert b"403 Forbidden" in conn.recv(512)
        assert not server.used.is_set()


def test_invalid_client_and_outdated_binding_never_launch(runner, monkeypatch, packet):
    with pytest.raises(RuntimeError):
        runner.client_for("agy")
    monkeypatch.setattr(runner, "identity", lambda key: {"runtime": "other"})
    monkeypatch.setattr(runner, "invoke", lambda *_args: pytest.fail("incorrect binding"))
    with pytest.raises(RuntimeError):
        runner.run("orca", packet, {"runtime": "stale"})


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS system sandbox")
def test_real_os_enforces_workspace_network_and_process_boundaries(runner, monkeypatch):
    monkeypatch.setenv("COWRITE_CANARY", "forbidden")
    with tempfile.TemporaryDirectory(dir="/private/tmp") as tmp, runner.gate("codex") as server:
        root = Path(tmp)
        port = server.server_address[1]
        binary, _, _, sb = runner.settings("codex", root, port)
        runner.preflight(sb, binary, root, port)
        assert not (root / "control").exists()
        assert not server.used.is_set()


def test_preflight_failure_prevents_packet_release(runner, monkeypatch, packet):
    monkeypatch.setattr(runner, "identity", lambda _key: {"runtime": "test"})

    def failed(*_args):
        raise RuntimeError("sensitive dummy")

    monkeypatch.setattr(runner, "preflight", failed)
    monkeypatch.setattr(runner, "invoke", lambda *_args: pytest.fail("must stop"))
    with pytest.raises(RuntimeError, match="隔离处理失败") as exc:
        runner.run("codex", packet, {"runtime": "test"})
    assert "sensitive dummy" not in str(exc.value)


def test_question_is_minimal_and_unselected_context_is_rejected(runner, packet):
    packet["items"] = [{"annotation_id": "A", "kind": "modify", "question": "日期？", "reply": "周六"}]
    assert json.loads(runner.prompt(packet).splitlines()[-1]) == packet
    packet["items"][0]["quote"] = "unselected"
    with pytest.raises(RuntimeError):
        runner.prompt(packet)
    with pytest.raises(RuntimeError):
        runner.prompt(packet | {"recipient": "not a field"})


@pytest.mark.parametrize("client", ["codex", "dsh"])
def test_strict_one_turn_and_no_tool_result(runner, client):
    answer = {"id": "order", "items": [{"annotation_id": "A", "kind": "suggestion", "text": "精简稿"}]}
    msg = json.dumps(answer)
    if client == "codex":
        rows = [
            {"type": "thread.started"},
            {"type": "turn.started"},
            {"type": "item.completed", "item": {"type": "agent_message", "phase": "final_answer", "text": msg}},
            {"type": "turn.completed"},
        ]
    else:
        rows = [
            {"type": "session", "sessionId": "new"},
            {"type": "status", "turn": 1, "phase": "turn_start"},
            {"type": "final", "reason": {"kind": "completed"}, "text": msg, "sessionId": "new"},
        ]

    def decode():
        return runner.decode(client, b"\n".join(json.dumps(row).encode() for row in rows))

    assert decode() == answer
    rows.insert(2, {"type": "tool"})
    with pytest.raises(RuntimeError):
        decode()
