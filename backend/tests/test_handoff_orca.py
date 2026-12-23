import importlib.util
import json
from pathlib import Path

import pytest
from conftest import setup_and_login
from fastapi.testclient import TestClient
from test_handoffs import API, WEB, pair, post, preview_round, samples

from app.config import Settings
from app.main import create_app

ROOT = Path(__file__).resolve().parents[2]
SESSION = "11111111-1111-1111-1111-111111111111"
EPOCH = "22222222-2222-2222-2222-222222222222"
SELECTOR = "identity:wt2:local:synthetic"
TARGET = {"device": "Synthetic local", "assistant": "Synthetic assistant", "channel": "orca", "consent": True}


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / path)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


@pytest.fixture
def site(tmp_path):
    app = create_app(Settings(data_dir=tmp_path / "db", cowrite_orca_test_enabled=True))
    with TestClient(app, base_url="http://127.0.0.1:8092", client=("127.0.0.1", 44022)) as client:
        setup_and_login(client)
        yield client


def test_test_channel_needs_password_loopback_and_consent(site, make_client):
    disabled = make_client(cowrite_auth_mode="local")
    post(disabled, API + "/targets", TARGET, status=403)
    post(site, API + "/targets", {**TARGET, "consent": False}, status=422)
    post(site, API + "/targets", {**TARGET, "session": "fake-platform-session"}, status=422)
    for headers in ({"Host": "example.test"}, {"X-Forwarded-For": "127.0.0.1"}):
        post(site, API + "/targets", TARGET, headers=WEB | headers, status=403)
    with pytest.raises(ValueError, match="Orca"):
        Settings(host="0.0.0.0", cowrite_orca_test_enabled=True)
    with pytest.raises(ValueError, match="Orca"):
        Settings(cowrite_auth_mode="local", cowrite_orca_test_enabled=True)
    with pytest.raises(ValueError, match="Orca"):
        Settings(public_base_url="https://example.test", cowrite_orca_test_enabled=True)


class FakeCLI:
    def __init__(self, workspace, job, expected, fault):
        self.workspace, self.job, self.expected, self.fault = workspace, job, expected, fault
        self.prompts = []
        self.receipts = []
        self.output = []
        self.launches = 0
        self.released = False
        self.runtime = "synthetic-runtime"
        self.provider = "synthetic-system-account"

    def __call__(self, args, *, timeout=20):
        if args == ["--version"]:
            return "1.4.319\n"
        if args[:2] == ["account", "list"]:
            assert args == ["account", "list", "--agent", "codex", "--json"]
            provider = "synthetic-replaced" if self.fault == "account" and self.prompts else self.provider
            return json.dumps(
                {
                    "ok": True,
                    "result": {
                        "activeAccountId": None,
                        "systemDefault": {"providerAccountId": provider, "hasAuth": True},
                    },
                }
            )
        assert args[-3:] == ["--environment", "local", "--json"]
        family, action, *params = args[:-3]
        if family == "worktree":
            assert (action, params) == ("show", ["--worktree", SELECTOR])
            result = {
                "worktree": {
                    "id": "synthetic",
                    "instanceId": "instance",
                    "path": str(self.workspace),
                    "identity": {"key": "wt2:local:synthetic"},
                    "hostId": "local",
                }
            }
        elif action == "launch":
            assert family == "agent" and params == [
                "--agent",
                "codex",
                "--surface",
                "chat",
                "--model",
                "gpt-6.2-sol",
                "--effort",
                "low",
                "--worktree",
                SELECTOR,
            ]
            self.launches += 1
            result = {
                "outcome": {"kind": "structured", "sessionId": SESSION},
                "worktreeId": "synthetic",
                "receipt": {"mode": "structured"},
                "operationId": "launch",
            }
        elif action == "show":
            assert params == ["orca_session_id:" + SESSION]
            places = (
                []
                if not self.prompts or self.fault == "closed"
                else [
                    {
                        "kind": "chat",
                        "orcaSessionId": SESSION,
                        "agent": "codex",
                        "hostId": "local",
                        "paneKey": "pane",
                        "worktreeId": "synthetic",
                        "state": "done",
                    },
                ]
            )
            result = {"kind": "chat", "orcaSessionId": SESSION, "places": places}
        elif action == "send":
            assert params[0] == "orca_session_id:" + SESSION
            prompt = params[1]
            assert self.job in prompt and len(prompt.splitlines()) <= 4
            assert "Authorization" not in prompt and "private-" not in prompt and "口语感" not in prompt
            self.prompts.append(prompt)
            if len(self.prompts) == 2:
                assert not list(self.workspace.glob(".cowrite-orca-*/material.json"))
            receipt = f"request-{len(self.prompts)}"
            self.receipts.append(receipt)
            result = {
                "status": "accepted",
                "receipt": {
                    "kind": "chat",
                    "orcaSessionId": SESSION,
                    "requestId": receipt,
                    "chat": {
                        "sessionId": SESSION,
                        "epoch": EPOCH,
                        "fence": 2 if self.fault == "epoch" and len(self.prompts) == 2 else 1,
                        "operationId": "send",
                    },
                },
                "mutation": {"requestId": receipt, "replayed": False},
            }
        elif action == "wait":
            assert params == [self.receipts[-1], "--timeout", "100"]
            if len(self.prompts) == 2:
                (path,) = self.workspace.glob(".cowrite-orca-*/material.json")
                assert path.stat().st_mode & 0o777 == 0o600 and path.parent.stat().st_mode & 0o777 == 0o700
                material = json.loads(path.read_text())
                assert material["id"] == self.job
                assert material["instruction"] == self.expected["instruction"]
                assert [row["quote"] for row in material["items"]] == ["one", "three", "five"]
                assert "private-" not in str(material) and "doc_id" not in material and "recipient" not in material
                self.released = True
                self.output.append(
                    {
                        "id": "incorrect" if self.fault == "result_id" else self.job,
                        "items": [
                            {"annotation_id": row["annotation_id"], "kind": "suggestion", "text": row["quote"].upper()}
                            for row in material["items"]
                        ],
                    }
                )
            else:
                assert not list(self.workspace.iterdir())
                self.output.append({"id": self.job, "status": "accepted"})
            result = {
                "requestId": params[0],
                "orcaSessionId": SESSION,
                "status": "done",
                "turn": "shared" if self.fault == "shared" else "own",
                "outcome": "success",
            }
        else:
            assert action == "read" and params == ["orca_session_id:" + SESSION, "--limit", "40"]
            entries = []
            for i, (prompt, value) in enumerate(zip(self.prompts, self.output, strict=True)):
                entries.append({"kind": "message", "role": "user", "text": prompt})
                if i == 1:
                    entries += [{"kind": "message", "role": "assistant", "text": "Progress"}, {"kind": "tool"}]
                entries.append({"kind": "message", "role": "assistant", "text": json.dumps(value)})
            if self.fault == "extra_user":
                entries += [{"kind": "message", "role": "user", "text": "Unrelated"}]
            result = {
                "kind": "chat",
                "agent": "codex",
                "orcaSessionId": SESSION,
                "source": "chat",
                "limited": False,
                "state": "done",
                "entries": entries,
            }
        return json.dumps({"ok": True, "result": result, "_meta": {"runtimeId": self.runtime}})


@pytest.mark.parametrize(
    "fault", [None, "epoch", "account", "closed", "shared", "extra_user", "result_id", "submit_lost"]
)
def test_orca_automatic_loop(site, tmp_path, monkeypatch, fault):
    bridge = module("manual_bridge", "cowrite-handoff.py")
    orca = module("orca_bridge", "cowrite_handoff_orca.py")
    config = post(site, API + "/targets", TARGET, status=201)
    cred = config["credential"]
    auth = {"Authorization": "Bearer " + cred}
    recipient = site.get(API + "/inbox", headers=auth).json()["recipient"]
    docs, path, ids = samples(site)
    draft = preview_round(site, path, ids[::2], config)
    task = draft["id"]
    assert draft["target"]["session"] is None and draft["packet"]["recipient"] == recipient
    post(site, f"{API}/{task}/confirm", {})
    _, manual = pair(site)
    post(site, f"{API}/{task}/claim", {"claim_id": "manual"}, manual, status=404)

    submissions = []

    def transport(_site, route, credential, data=None):
        headers = {"Authorization": f"Bearer {credential}"}
        req = (
            site.get(f"{API}/{route}", headers=headers)
            if data is None
            else site.post(
                f"{API}/{route}",
                json=data,
                headers=headers,
            )
        )
        if req.status_code != 200:
            raise bridge.Rejected(req.status_code)
        if route.endswith("/result"):
            submissions.append(data)
            if fault == "submit_lost" and len(submissions) == 1:
                raise bridge.Offline("synthetic lost submit receipt")
        return req.json()

    monkeypatch.setattr(bridge, "request", transport)
    state, workspace = tmp_path / "state", tmp_path / "workspace"
    state.mkdir(mode=0o700)
    workspace.mkdir(mode=0o700)
    bridge.save_json(state / "connection.json", {"site": "http://127.0.0.1:8092", "credential": cred})
    with pytest.raises(bridge.BridgeError):
        bridge.Listener(state, initialize=True)
    listener = bridge.Listener(state, initialize=True, channel="orca")
    fake = FakeCLI(workspace, task, draft["packet"], fault)
    adapter = orca.NativeOrca(fake, SELECTOR, workspace)
    if fault in {None, "submit_lost"}:
        if fault == "submit_lost":
            with pytest.raises(bridge.Offline):
                orca.tick(bridge, listener, adapter, workspace, recipient)
            assert listener.pending()["tasks"][task] == "queued"
            orca.tick(bridge, bridge.Listener(state, channel="orca"), adapter, workspace, recipient)
            assert len(submissions) == 2 and submissions[0] == submissions[1]
        else:
            orca.tick(bridge, listener, adapter, workspace, recipient)
        assert listener.pending()["tasks"][task] == "returned"
        result = site.get(path + "/handoffs").json()["items"][0]
        assert result["model"] == "gpt-6.2-sol" and len(result["items"]) == 3 and fake.released
        assert site.get(path).json()["content_md"] == docs[0]["content_md"]
    else:
        with pytest.raises(orca.OrcaError, match="待核对"):
            orca.tick(bridge, listener, adapter, workspace, recipient)
        assert listener.pending()["tasks"][task] == "unconfirmed"
        result = site.get(path + "/handoffs").json()["items"][0]
        assert not result["items"]
        assert result["bridge_issue"] == ("return_unknown" if fault == "result_id" else "connection")
        assert fake.released == (fault == "result_id")
    before = len(fake.prompts)
    orca.tick(bridge, listener, adapter, workspace, recipient)
    assert fake.launches == 1 and len(fake.prompts) == before
    assert not list(workspace.iterdir())


def test_followup_adapter_packet_excludes_original_body(site):
    orca = module("orca_bridge", "cowrite_handoff_orca.py")
    target = post(site, API + "/targets", TARGET, status=201)
    headers = {"Authorization": "Bearer " + target["credential"]}
    site.get(API + "/inbox", headers=headers)
    docs, path, ids = samples(site)
    round_id = preview_round(site, path, ids[:1], target)["id"]
    post(site, f"{API}/{round_id}/confirm", {})
    lease = post(site, f"{API}/{round_id}/claim", {"claim_id": "original"}, headers)["credential"]
    post(
        site,
        f"{API}/{round_id}/result",
        {
            "doc_id": docs[0]["id"],
            "submission_id": "original",
            "items": [
                {"annotation_id": ids[0], "kind": "question", "text": "How many?"},
            ],
        },
        {"Authorization": "Bearer " + lease},
    )
    child = post(site, f"{API}/{round_id}/reply", {"annotation_id": ids[0], "text": "42"}, status=201)
    packet = post(site, f"{API}/{child['id']}/claim", {"claim_id": "child"}, headers)["packet"]
    assert orca.material_for(child["id"], packet) == {
        "id": child["id"],
        "instruction": "",
        "items": [
            {"annotation_id": ids[0], "kind": "modify", "question": "How many?", "reply": "42"},
        ],
    }
