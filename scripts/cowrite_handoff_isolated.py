"""Local opt-in handoff transport for system-isolated runners."""

import json
import os
import sys
import time
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from cowrite_handoff_orca import (
    NativeOrca,
    OrcaError,
    digest,
    flush_problem,
    loopback,
    material_for,
    native_call,
    receipt_json,
    require,
    snapshot,
    validate_result,
)

MODELS = {
    "orca": "gpt-6.2-sol",
    "codex": "gpt-6.2-sol",
    "dsh": "deepseek-v4-flash",
}


def runner_call(method, *args):
    try:
        with open(os.devnull, "w") as sink, redirect_stdout(sink), redirect_stderr(sink):
            import cowrite_isolated

            result = getattr(cowrite_isolated, method)(*args)
            if not isinstance(result, dict):
                raise RuntimeError
            return json.loads(json.dumps(result, allow_nan=False, sort_keys=True))
    except (Exception, SystemExit):
        raise OrcaError("本机隔离处理端不可用") from None


def orca_prompt(task):
    return (
        f"双写本机隔离任务编号 {task}。这是纯编号通知，未提供材料。\n"
        f'请独占接单，仅回复 JSON {{"id":"{task}","status":"accepted"}}。\n'
        "不要读写文件、查询双写或调用任何工具。"
    )


def verify_acceptance(adapter, task, proof):
    session = proof["session"]
    lines, _ = adapter.wait_read(session, proof["receipt"], [orca_prompt(task)], allow_tools=False)
    require(len(lines) == 1 and receipt_json(lines) == {"id": task, "status": "accepted"}, "接单回执不匹配")
    require(adapter.panes[session] == proof["pane"] and digest(lines[0]) == proof["ack"], "原接单回执或会话有变")


def accept_in_orca(bridge, listener, adapter, task):
    session = adapter.launch()
    used = listener.queue / ("session-" + digest(session) + ".json")
    require(not used.exists(), "Orca 未提供新的独立对话")
    bridge.save_json(used, {"id": task})
    receipt = adapter.send(session, orca_prompt(task))
    require(receipt[1][1] == 1, "Orca 新对话已换代")
    lines, _ = adapter.wait_read(session, receipt, [orca_prompt(task)], allow_tools=False)
    require(len(lines) == 1 and receipt_json(lines) == {"id": task, "status": "accepted"}, "接单回执不匹配")
    return {"session": session, "receipt": receipt, "pane": adapter.panes[session], "ack": digest(lines[0])}


def verify_binding(config, adapter):
    if adapter is not None:
        adapter.verify()
        require(snapshot(adapter) == config["orca_binding"], "Orca 本机绑定有变")
    require(runner_call("binding", config["recipient"]["runner"]) == config["binding"], "本机隔离绑定有变")


def process(bridge, listener, adapter, config, task, row):
    recipient = config["recipient"]
    runner = recipient["runner"]
    verify_binding(config, adapter)
    proof = accept_in_orca(bridge, listener, adapter, task) if adapter is not None else None
    listener.delivered(task, row)
    listener.accept(task, listener.generation)
    claim_id = listener.task(task, listener.generation, "accepted")["claim_id"]
    claimed = listener.packet(task, listener.generation)["packet"]
    require(claimed.get("recipient") == recipient, "隔离确认包目标不匹配")
    material = material_for(task, claimed)

    verify_binding(config, adapter)
    pending = listener.task(task, listener.generation, "processing")
    fresh = bridge.request(listener.site, f"{task}/claim", listener.credential, {"claim_id": claim_id})
    require(
        fresh["id"] == task and fresh["packet"] == claimed and fresh["credential"] == pending["lease"],
        "隔离材料交付前任务已失效",
    )
    bridge.save_json(listener.path(task), pending | {"released": True})
    # Give the runner its own copy so result validation uses the original scope.
    result = runner_call("run", runner, json.loads(json.dumps(material)), json.loads(json.dumps(config["binding"])))
    validate_result(task, result, material)
    listener.result(task, listener.generation, result | {"model": MODELS[runner]}, proof=proof)


def mark_problem(bridge, listener, task, row):
    issue = "return_unknown" if row.get("released") or row["phase"] == "queued" else "connection"
    bridge.save_json(listener.path(task), {"phase": "unconfirmed", "issue": issue})
    flush_problem(bridge, listener, task, issue)
    print(task, "本机隔离交接已暂停", file=sys.stderr, flush=True)


def tick(bridge, listener, config, get_adapter):
    for task, row in listener.records():
        if row["phase"] in {"accepted", "processing"} or (row["phase"] == "waiting" and row.get("automatic")):
            mark_problem(bridge, listener, task, row)
        elif row["phase"] == "unconfirmed" and row.get("issue"):
            flush_problem(bridge, listener, task, row["issue"])

    def before_submit(task, row):
        try:
            adapter = get_adapter()
            verify_binding(config, adapter)
            if adapter is not None:
                verify_acceptance(adapter, task, row["proof"])
        except (Exception, KeyboardInterrupt) as exc:
            mark_problem(bridge, listener, task, row)
            if isinstance(exc, KeyboardInterrupt):
                raise
            raise OrcaError("回稿前隔离状态无法核实，已停止") from None

    listener.tick(recipient=config["recipient"], before_submit=before_submit)
    for task, row in listener.records():
        if row["phase"] != "waiting":
            continue
        row = row | {"automatic": True}
        bridge.save_json(listener.path(task), row)
        try:
            process(bridge, listener, get_adapter(), config, task, row)
        except (Exception, KeyboardInterrupt) as exc:
            mark_problem(bridge, listener, task, bridge.read_json(listener.path(task)))
            if isinstance(exc, KeyboardInterrupt):
                raise
            raise OrcaError("本轮隔离交接待核对，已停止以免重发") from None
        listener.tick(recipient=config["recipient"], before_submit=before_submit)


def pair(bridge, args, state):
    site = loopback(bridge, args.site)
    config = {}
    if args.runner == "orca":
        require(args.worktree and args.workspace, "Orca 隔离需要 --worktree 和 --workspace")
        workspace = args.workspace.resolve(strict=True)
        require(
            not workspace.is_relative_to(state) and not state.is_relative_to(workspace),
            "连接状态目录必须与接收工作区分离",
        )
        adapter = NativeOrca(native_call, args.worktree, workspace)
        config.update(selector=args.worktree, workspace=str(workspace), orca_binding=snapshot(adapter))
    else:
        require(args.worktree is None and args.workspace is None, "只有 Orca 隔离支持工作区参数")
    credential = bridge.pairing_credential(state, "hbi_")
    config["binding"] = runner_call("binding", args.runner)
    if args.runner == "orca":
        adapter.verify()
        require(snapshot(adapter) == config["orca_binding"], "Orca 本机绑定有变")
    expected = {
        "runner": args.runner,
        "model": MODELS[args.runner],
        "device": args.device,
        "assistant": args.assistant,
    }
    recipient = bridge.request(site, "inbox", credential, expected)["recipient"]
    require(
        recipient == expected | {"id": recipient["id"], "channel": "orca"},
        "隔离站点配对目标不匹配",
    )
    bridge.save_json(state / "isolated.json", config | {"recipient": recipient})
    bridge.save_json(state / "connection.json", {"site": site, "credential": credential})


def run(bridge, args):
    try:
        state = args.state.resolve()
        with bridge.lock(state / "notifications.lock"):
            if args.command == "isolated-pair":
                pair(bridge, args, state)
                return
            config = bridge.read_json(state / "isolated.json")
            conn = bridge.read_json(state / "connection.json")
            loopback(bridge, conn["site"])
            runner = config["recipient"]["runner"]
            require(config["recipient"]["model"] == MODELS[runner], "配对模型与固定隔离模型不匹配")
            adapter = None

            def get_adapter():
                nonlocal adapter
                if adapter is None and runner == "orca":
                    adapter = NativeOrca(native_call, config["selector"], Path(config["workspace"]))
                return adapter

            while True:
                try:
                    with bridge.lock(state / "queue.lock"):
                        listener = bridge.Listener(state, initialize=True, channel="isolated")
                        tick(bridge, listener, config, get_adapter)
                except (bridge.Offline, bridge.LockBusy):
                    if args.once:
                        raise
                    print("本机隔离连接暂时不可用，等待站点恢复", file=sys.stderr, flush=True)
                if args.once:
                    return
                time.sleep(5)
    except OrcaError as exc:
        raise bridge.BridgeError(str(exc)) from None
