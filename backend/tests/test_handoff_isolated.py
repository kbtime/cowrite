import json
import sys
from types import SimpleNamespace

import pytest
from conftest import setup_and_login
from fastapi.testclient import TestClient
from test_handoff_orca import ROOT, SELECTOR, FakeCLI, module
from test_handoffs import API, WEB, pair, post, preview_round, samples

from app.config import Settings
from app.main import create_app

LABELS = {"device": "Synthetic local", "assistant": "Synthetic assistant"}


@pytest.fixture
def isolated_site(tmp_path, monkeypatch):
    monkeypatch.setenv("COWRITE_ISOLATED_RUNNERS", "orca, codex")
    settings = Settings(data_dir=tmp_path / "db", cowrite_orca_test_enabled=True)
    with TestClient(create_app(settings), base_url="http://127.0.0.1:8092", client=("127.0.0.1", 44022)) as client:
        setup_and_login(client)
        yield client, settings


def register(site, runner):
    target = post(site, f"{API}/targets", LABELS | {"channel": "orca", "runner": runner, "consent": True}, status=201)
    return target, {"Authorization": "Bearer " + target["credential"]}


def test_isolated_guards_and_follow_up(isolated_site):
    site, cfg = isolated_site
    target, headers = register(site, "codex")
    assert target["credential"].startswith("hbi_")
    assert site.get(API + "/targets").json()["isolated_runners"] == {"orca": "gpt-6.2-sol", "codex": "gpt-6.2-sol"}
    form = LABELS | {"runner": "codex", "model": "gpt-6.2-sol"}
    assert site.get(API + "/inbox", headers=headers).status_code == 409
    post(site, API + "/inbox", form | {"runner": "orca"}, headers, status=409)
    for proxy in ({"Host": "example.test"}, {"Forwarded": "for=127.0.0.1"}, {"X-Forwarded-Proto": "http"}):
        post(site, API + "/inbox", form, headers | proxy, status=403)
    assert site.get(API + "/inbox", headers=headers).status_code == 409
    synthetic = post(site, API + "/targets", LABELS | {"channel": "orca", "consent": True}, status=201)
    old = {"Authorization": "Bearer " + synthetic["credential"]}
    post(site, API + "/inbox", form, old, status=409)
    _, manual = pair(site)
    assert post(site, API + "/inbox", form, headers)["recipient"]["runner"] == "codex"

    docs, path, ids = samples(site)
    draft = preview_round(site, path, ids[:1], target)
    task = f"{API}/{draft['id']}"
    consent = {"target_id": target["id"], "runner": "codex", "model": "gpt-6.2-sol", "consent": True}
    post(site, task + "/confirm", {}, status=409)
    post(site, task + "/confirm", {"isolated": consent | {"runner": "orca"}}, status=409)
    post(site, task + "/confirm", {"isolated": consent})
    for wrong in (manual, old):
        post(site, task + "/claim", {"claim_id": "local"}, wrong, status=404)
    cfg.cowrite_isolated_runners = "orca"
    post(site, task + "/claim", {"claim_id": "local"}, headers, status=403)
    cfg.cowrite_isolated_runners = "orca,codex"
    claim = post(site, task + "/claim", {"claim_id": "local"}, headers)
    assert claim == post(site, task + "/claim", {"claim_id": "local"}, headers)
    assert claim["credential"].startswith("hli_")
    lease = {"Authorization": "Bearer " + claim["credential"]}
    result = {
        "doc_id": docs[0]["id"],
        "submission_id": "result",
        "items": [{"annotation_id": ids[0], "kind": "question", "text": "What next?"}],
    }
    post(site, task + "/result", result | {"model": "other"}, lease, status=422)
    post(site, task + "/result", result | {"model": "gpt-6.2-sol"}, lease)
    reply = {"annotation_id": ids[0], "text": "Synthetic follow-up"}
    post(site, task + "/reply", reply, status=409)
    child = post(site, task + "/reply", reply | {"isolated": consent}, status=201)
    assert child["packet"]["recipient"] == draft["packet"]["recipient"]
    assert child["packet"]["items"][0]["reply"] == "Synthetic follow-up"


@pytest.mark.parametrize("bad", ["*", "orca,,codex", '["codex"]', "codex:other", "agy"])
def test_isolated_allowlist_rejects_non_csv_or_unknown_values(bad):
    with pytest.raises(ValueError, match="COWRITE_ISOLATED_RUNNERS"):
        Settings(cowrite_isolated_runners=bad)


@pytest.mark.parametrize("fault", [None, "binding", "runner", "scope", "claim", "orca", "orca_tool", "orca_receipt"])
def test_isolated_listener_mock(isolated_site, monkeypatch, tmp_path, capsys, fault):
    site, _ = isolated_site
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    bridge = module("isolated_bridge_test", "cowrite-handoff.py")
    isolated = module("isolated_transport_test", "cowrite_handoff_isolated.py")
    runner = "orca" if fault and fault.startswith("orca") else "codex"
    target, _ = register(site, runner)
    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    docs, path, ids = samples(site)
    binding = {"installation": "synthetic"}
    calls = []
    requests = []
    orca_provider = []

    def runner_binding(selected):
        assert selected == runner
        calls.append("binding")
        return {"installation": "changed"} if fault == "binding" and "claim" in requests else binding.copy()

    def model_run(selected, material, pinned):
        assert selected == runner and pinned == binding
        assert set(material) == {"id", "instruction", "items"}
        assert [item["quote"] for item in material["items"]] == ["one", "three"]
        assert all("version" not in item for item in material["items"])
        assert requests.count("claim") == 2
        assert not list(workspace.iterdir())
        calls.append("run")
        if fault == "runner":
            print("runner private diagnostic", file=sys.stderr)
            raise RuntimeError("runner private exception")
        return {
            "id": "wrong" if fault == "scope" else material["id"],
            "items": [{"annotation_id": ann, "kind": "no_change", "text": "Synthetic result"} for ann in ids[::2][:2]],
        }

    def request(_site, endpoint, credential, data=None):
        action = endpoint.split("/")[-1]
        if endpoint == "inbox" and data is not None:
            assert calls == ["binding"]
        requests.append(action)
        if action == "claim" and fault == "claim" and requests.count("claim") == 2:
            raise bridge.Rejected(409)
        headers = {"Authorization": "Bearer " + credential}
        response = site.request("GET" if data is None else "POST", f"{API}/{endpoint}", headers=headers, json=data)
        if response.status_code != 200:
            raise bridge.Rejected(response.status_code)
        return response.json()

    def native(args, *, timeout=20):
        # Pairing checks identity before a task exists. The fake identifies
        # the selected synthetic task only once it receives the numbered notice.
        cli = orca_provider[0]
        if args[:2] == ["agent", "wait"] and cli.output:
            old = cli.output[:]
            result = cli(args, timeout=timeout)
            cli.output = old
            return result
        result = cli(args, timeout=timeout)
        if args[:2] == ["agent", "read"]:
            envelope = json.loads(result)
            entries = envelope["result"]["entries"]
            if fault == "orca_tool":
                entries.insert(1, {"kind": "tool"})
            elif fault == "orca_receipt" and "run" in calls:
                entries[-1]["text"] += " "
            return json.dumps(envelope)
        return result

    if runner == "orca":
        orca_provider.append(FakeCLI(workspace, "", None, None))
        monkeypatch.setattr(isolated, "native_call", native)
        monkeypatch.setattr(isolated, "snapshot", lambda adapter: adapter.binding)
    monkeypatch.setitem(sys.modules, "cowrite_isolated", SimpleNamespace(binding=runner_binding, run=model_run))
    monkeypatch.setattr(bridge, "pairing_credential", lambda root, prefix: target["credential"])
    monkeypatch.setattr(bridge, "request", request)
    pair_args = SimpleNamespace(
        state=state,
        command="isolated-pair",
        runner=runner,
        site="http://127.0.0.1:8092",
        worktree=SELECTOR if runner == "orca" else None,
        workspace=workspace if runner == "orca" else None,
        **LABELS,
    )
    isolated.run(bridge, pair_args)
    with pytest.raises(bridge.BridgeError, match="原通道"):
        bridge.Listener(state, initialize=True, channel="orca")
    draft = preview_round(site, path, ids[::2][:2], target)
    task = draft["id"]
    if orca_provider:
        orca_provider[0].job = task
    post(
        site,
        f"{API}/{task}/confirm",
        {
            "isolated": {
                "target_id": target["id"],
                "runner": runner,
                "model": "gpt-6.2-sol",
                "consent": True,
            }
        },
    )
    listen = SimpleNamespace(state=state, command="isolated-listen", once=True)
    if fault in {None, "orca"}:
        isolated.run(bridge, listen)
    else:
        with pytest.raises(bridge.BridgeError, match="已停止"):
            isolated.run(bridge, listen)
    isolated.run(bridge, listen)
    round_ = site.get(path + "/handoffs", headers=WEB).json()["items"][0]
    if fault in {None, "orca"}:
        assert round_["state"] == "returned" and round_["model"] == "gpt-6.2-sol"
        assert requests.count("result") == 1
    else:
        assert round_["bridge_issue"] == ("return_unknown" if "run" in calls else "connection")
        assert "result" not in requests
    assert calls.count("run") == int(fault not in {"binding", "claim", "orca_tool"})
    assert "private" not in capsys.readouterr().err
    if orca_provider:
        assert orca_provider[0].launches == 1 and len(orca_provider[0].prompts) == 1
    assert round_["doc_id"] == docs[0]["id"]
