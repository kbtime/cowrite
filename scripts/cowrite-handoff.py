#!/usr/bin/env python3
"""CoWrite handoff bridge with a manual channel and opt-in synthetic Orca testing."""

import argparse
import fcntl
import getpass
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import warnings
from contextlib import contextmanager
from pathlib import Path

ID = re.compile(r"handoff_[a-f0-9]{32}")
MAX_IO = 2 * 1024 * 1024


class BridgeError(Exception):
    pass


class Offline(BridgeError):
    pass


class LockBusy(BridgeError):
    pass


class Rejected(BridgeError):
    def __init__(self, status):
        self.status = status
        super().__init__(f"站点拒绝操作（HTTP {status}）")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def valid_id(value):
    if not ID.fullmatch(value):
        raise BridgeError("任务编号无效")
    return value


def site_url(value):
    url = urllib.parse.urlsplit(value)
    if (
        url.scheme not in {"http", "https"}
        or not url.hostname
        or url.username is not None
        or url.password is not None
        or url.query
        or url.fragment
        or (url.scheme == "http" and url.hostname not in {"127.0.0.1", "::1"})
        or not re.fullmatch(r"(?:/[A-Za-z0-9_-]+)*/?", url.path)
    ):
        raise BridgeError("站点须使用 HTTPS 或数字回环 HTTP")
    return value.rstrip("/")


def request(site, path, credential, data=None):
    site = site_url(site)
    req = urllib.request.Request(  # noqa: S310 - site_url permits only HTTPS and numeric loopback HTTP
        site + "/api/handoffs/" + path,
        headers={"Authorization": "Bearer " + credential, "Content-Type": "application/json"},
        data=json.dumps(data).encode() if data is not None else None,
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        with opener.open(req, timeout=15) as res:
            raw = res.read(MAX_IO + 1)
    except urllib.error.HTTPError as exc:
        raise Rejected(exc.code) from None
    except (OSError, urllib.error.URLError):
        raise Offline("站点连接失败，可重试同一任务") from None
    if len(raw) > MAX_IO:
        raise BridgeError("站点响应过大")
    return json.loads(raw)


def require_private(path, *, directory=False):
    info = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise BridgeError("交接状态目录和文件必须只允许当前账户访问")


def read_json(path):
    require_private(path)
    with path.open("rb") as stream:
        raw = stream.read(MAX_IO + 1)
    if len(raw) > MAX_IO:
        raise BridgeError("交接文件过大")
    return json.loads(raw)


def save_json(path, value):
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def claim_key(path):
    # Hard-link a complete record so two workers starting together share the retry key.
    if not path.exists():
        fd, temporary = tempfile.mkstemp(dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(uuid.uuid4().hex, stream)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(temporary, path)
            except FileExistsError:
                pass
        finally:
            Path(temporary).unlink()
    return read_json(path)


def pairing_credential(root, prefix):
    if not sys.stdin.isatty():
        raise BridgeError("请在本机终端交互输入配对凭据")
    if (root / "connection.json").exists():
        raise BridgeError("该目录已有固定配对，请为新目标另选目录")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            credential = getpass.getpass("交接配对凭据：")
        except getpass.GetPassWarning:
            raise BridgeError("终端无法隐藏凭据输入") from None
    if not re.fullmatch(prefix + r"[A-Za-z0-9_-]{43}", credential):
        raise BridgeError("配对凭据格式无效")
    return credential


def pair(root, site):
    credential = pairing_credential(root, "hbt_")
    request(site, "inbox", credential)
    save_json(root / "connection.json", {"site": site, "credential": credential})


def notify(site, credential):
    for value in request(site, "inbox", credential)["ids"]:
        handoff_id = valid_id(value)
        print(handoff_id, flush=True)
        try:
            request(site, handoff_id + "/delivered", credential, {})
        except Rejected as exc:
            if exc.status not in {404, 409}:
                raise


def take(root, site, credential, handoff_id):
    task_dir = root / handoff_id
    task_dir.mkdir(mode=0o700, exist_ok=True)
    require_private(task_dir, directory=True)
    if (task_dir / "receipt.json").exists():
        raise BridgeError("本轮已交稿")
    claim_id = claim_key(task_dir / "claim.json")
    claim = request(site, handoff_id + "/claim", credential, {"claim_id": claim_id})
    save_json(task_dir / "lease.json", claim["credential"])
    save_json(task_dir / "material.json", claim["packet"])
    print(handoff_id)


def submit(root, site, handoff_id):
    task_dir = root / handoff_id
    require_private(task_dir, directory=True)
    receipt_path = task_dir / "receipt.json"
    if receipt_path.exists():
        print(read_json(receipt_path)["state"])
        return
    packet = read_json(task_dir / "material.json")
    lease = read_json(task_dir / "lease.json")
    raw = sys.stdin.buffer.read(MAX_IO + 1)
    if len(raw) > MAX_IO:
        raise BridgeError("回稿过大")
    result = json.loads(raw)
    if not isinstance(result, dict) or not result.keys() <= {"items", "model"}:
        raise BridgeError("回稿应为包含 items 和可选 model 的 JSON 对象")
    payload = {**result, "doc_id": packet["doc_id"]}
    submission_id = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    receipt = request(site, handoff_id + "/result", lease, {**payload, "submission_id": submission_id})
    save_json(receipt_path, receipt)
    (task_dir / "lease.json").unlink(missing_ok=True)
    print(receipt["state"])


@contextmanager
def lock(path):
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        require_private(path)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise LockBusy("连接程序已在运行或状态正忙") from None
        yield
    finally:
        os.close(fd)


class Listener:
    """Durable local notices; hand out an explicitly accepted packet once."""

    active = {"waiting", "accepted", "processing", "queued"}

    def __init__(self, root, *, initialize=False, channel="manual"):
        config = read_json(root / "connection.json")
        self.site = site_url(config["site"])
        self.credential = config["credential"]
        if not self.credential.startswith({"orca": "hbo_", "isolated": "hbi_", "manual": "hbt_"}[channel]):
            raise BridgeError("此配对仅限其原通道")
        self.queue = root / "queue"
        binding = root / "listener.json"
        target = hashlib.sha256(json.dumps([self.site, self.credential]).encode()).hexdigest()
        if initialize and not binding.exists():
            self.queue.mkdir(mode=0o700, exist_ok=True)
            require_private(self.queue, directory=True)
            save_json(binding, {"target": target, "generation": uuid.uuid4().hex})
        config = read_json(binding)
        require_private(self.queue, directory=True)
        if config["target"] != target:
            raise BridgeError("配对目标已变更，此队列停止传递")
        self.generation = config["generation"]

    def path(self, task):
        return self.queue / (valid_id(task) + ".json")

    def records(self):
        for path in sorted(self.queue.glob("handoff_*.json")):
            yield valid_id(path.stem), read_json(path)

    def pending(self):
        return {"generation": self.generation, "tasks": {task: row["phase"] for task, row in self.records()}}

    def stop(self, task, phase):
        save_json(self.path(task), {"phase": phase})

    def tick(self, *, recipient=None, before_submit=None):
        try:
            inbox = request(self.site, "inbox", self.credential)
        except Rejected as exc:
            if exc.status in {401, 403}:
                for task, row in self.records():
                    if row["phase"] in self.active:
                        self.stop(task, "blocked")
            raise
        if recipient is not None and inbox.get("recipient") != recipient:
            raise BridgeError("站点配对目标已变更")
        tasks = inbox["ids"]
        for task in tasks:
            path = self.path(task)
            if not path.exists():
                save_json(path, {"phase": "waiting", "ack": False, "deadline": time.time() + 86400})
                print(task, flush=True)
        for task, row in self.records():
            phase = row["phase"]
            if phase not in self.active:
                continue
            if row["deadline"] <= time.time():
                self.stop(task, "unconfirmed" if phase in {"processing", "queued"} else "expired")
                continue
            try:
                if phase == "waiting" and not row["ack"] and recipient is None:
                    self.delivered(task, row)
                elif phase == "queued":
                    if before_submit is not None:
                        before_submit(task, row)
                    receipt = request(self.site, f"{task}/result", row["lease"], row["payload"])
                    if receipt.get("id") != task or receipt.get("state") not in {"returned", "stale"}:
                        raise BridgeError("站点回稿回执不匹配")
                    self.stop(task, receipt["state"])
                    print(task, receipt["state"], flush=True)
            except Rejected as exc:
                if exc.status not in {401, 403, 404, 409, 410, 422}:
                    raise
                self.stop(task, "unconfirmed" if phase == "queued" else "blocked")
                if recipient is not None and phase == "queued":
                    try:
                        request(self.site, f"{task}/issue", self.credential, {"issue": "return_unknown"})
                    except BridgeError:
                        pass
                print(task, "需核对", file=sys.stderr, flush=True)

    def delivered(self, task, row):
        receipt = request(self.site, f"{task}/delivered", self.credential, {})
        if self.credential.startswith("hbi_") and receipt.get("id") != task:
            raise BridgeError("站点送达回执不匹配")
        save_json(self.path(task), row | {"ack": True})

    def task(self, task, generation, phase):
        if generation != self.generation:
            raise BridgeError("本地收件代际已变更，请核对后再操作")
        row = read_json(self.path(task))
        if row["phase"] != phase:
            raise BridgeError("任务状态不允许此操作，请核对收件记录")
        if row["deadline"] <= time.time():
            self.stop(task, "unconfirmed" if phase == "processing" else "expired")
            raise BridgeError("任务处理期限已到，请核对收件记录")
        return row

    def accept(self, task, generation):
        row = self.task(task, generation, "waiting")
        if not row["ack"]:
            raise BridgeError("站点尚未确认送达")
        save_json(self.path(task), row | {"phase": "accepted", "claim_id": uuid.uuid4().hex})

    def packet(self, task, generation):
        row = self.task(task, generation, "accepted")
        if "claim_started" not in row:
            row["claim_started"] = time.time()
            save_json(self.path(task), row)
        try:
            claim = request(self.site, f"{task}/claim", self.credential, {"claim_id": row["claim_id"]})
        except Rejected as exc:
            if exc.status in {401, 403, 404, 409, 410}:
                self.stop(task, "blocked")
            raise
        if claim["id"] != task:
            raise BridgeError("站点返回了错误的任务编号")
        deadline = min(row["deadline"], row["claim_started"] + 1800)
        if deadline <= time.time():
            self.stop(task, "expired")
            raise BridgeError("领取期限已到，请重新交接")
        packet = claim["packet"]
        save_json(
            self.path(task),
            {
                "phase": "processing",
                "deadline": deadline,
                "lease": claim["credential"],
                "doc_id": packet["doc_id"],
                "annotations": [item["annotation_id"] for item in packet["items"]],
            },
        )
        return {"id": task, "packet": packet}

    def result(self, task, generation, result, *, proof=None):
        row = self.task(task, generation, "processing")
        if not isinstance(result, dict) or not result.keys() <= {"id", "items", "model"} or result.get("id") != task:
            raise BridgeError("回稿须带本轮任务编号与结果")
        items = result.get("items")
        if not isinstance(items, list) or not all(
            isinstance(item, dict) and item.keys() == {"annotation_id", "kind", "text"} for item in items
        ):
            raise BridgeError("回稿结果格式无效")
        ids = [item["annotation_id"] for item in items]
        if sorted(ids) != sorted(row["annotations"]):
            raise BridgeError("回稿范围与本轮批注不一致")
        payload = {key: result[key] for key in ("items", "model") if key in result}
        payload.update(doc_id=row["doc_id"], submission_id=uuid.uuid4().hex)
        queued = {"phase": "queued", "deadline": row["deadline"], "lease": row["lease"], "payload": payload}
        if proof is not None:
            queued["proof"] = proof
        if len(json.dumps(queued, ensure_ascii=False).encode()) > MAX_IO:
            raise BridgeError("回稿过大")
        save_json(self.path(task), queued)


def listening(root, once):
    with lock(root / "notifications.lock"):
        while True:
            try:
                with lock(root / "queue.lock"):
                    Listener(root, initialize=True).tick()
            except (Offline, LockBusy) as exc:
                if once:
                    raise
                print(str(exc), file=sys.stderr)
            if once:
                return
            time.sleep(5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("pair").add_argument("site")
    orca_pair = commands.add_parser("orca-pair", help="为隔离合成站配对 Orca 本机测试目标")
    orca_pair.add_argument("site")
    orca_pair.add_argument("--worktree", required=True)
    orca_pair.add_argument("--workspace", type=Path, required=True)
    orca_pair.add_argument("--device", required=True)
    orca_pair.add_argument("--assistant", required=True)
    commands.add_parser("orca-listen", help="前台运行 Orca 合成测试通道").add_argument("--once", action="store_true")
    isolated_pair = commands.add_parser("isolated-pair", help="配对已启用的本机隔离处理端")
    isolated_pair.add_argument("site")
    isolated_pair.add_argument("--runner", choices=("orca", "codex", "dsh"), required=True)
    isolated_pair.add_argument("--device", required=True)
    isolated_pair.add_argument("--assistant", required=True)
    isolated_pair.add_argument("--worktree")
    isolated_pair.add_argument("--workspace", type=Path)
    commands.add_parser("isolated-listen", help="前台运行本机隔离通道").add_argument("--once", action="store_true")
    commands.add_parser("inbox")
    commands.add_parser("watch")
    commands.add_parser("listen", help="显式持续收件，退出终端即停止").add_argument("--once", action="store_true")
    commands.add_parser("pending", help="列出本地收件状态与当前代际")
    for command in ("accept", "packet", "return"):
        ctl = commands.add_parser(command)
        ctl.add_argument("handoff_id")
        ctl.add_argument("--generation", required=True)
    for command in ("claim", "submit"):
        commands.add_parser(command).add_argument("handoff_id")
    args = parser.parse_args()
    try:
        if args.command in {"pair", "orca-pair", "isolated-pair"}:
            args.state.mkdir(mode=0o700, exist_ok=True)
        require_private(args.state, directory=True)
        if args.command in {"isolated-pair", "isolated-listen"}:
            import cowrite_handoff_isolated

            cowrite_handoff_isolated.run(sys.modules[__name__], args)
            return 0
        if args.command in {"orca-pair", "orca-listen"}:
            import cowrite_handoff_orca

            try:
                cowrite_handoff_orca.run(sys.modules[__name__], args)
            except cowrite_handoff_orca.OrcaError as exc:
                raise BridgeError(str(exc)) from None
            return 0
        if args.command == "pair":
            pair(args.state, site_url(args.site))
            return 0
        if args.command == "listen":
            listening(args.state, args.once)
            return 0
        if args.command in {"pending", "accept", "packet", "return"}:
            result = None
            if args.command == "return":
                raw = sys.stdin.buffer.read(MAX_IO + 1)
                if len(raw) > MAX_IO:
                    raise BridgeError("回稿过大")
                result = json.loads(raw)
            with lock(args.state / "queue.lock"):
                listener = Listener(args.state)
                if args.command == "pending":
                    print(json.dumps(listener.pending()))
                elif args.command == "accept":
                    listener.accept(args.handoff_id, args.generation)
                elif args.command == "packet":
                    print(json.dumps(listener.packet(args.handoff_id, args.generation), ensure_ascii=False), flush=True)
                else:
                    listener.result(args.handoff_id, args.generation, result)
                    print("queued")
            return 0
        config = read_json(args.state / "connection.json")
        site, credential = site_url(config["site"]), config["credential"]
        if not credential.startswith("hbt_"):
            raise BridgeError("此配对仅限 Orca 测试通道")
        if args.command in {"inbox", "watch"}:
            with lock(args.state / "notifications.lock"):
                while True:
                    try:
                        notify(site, credential)
                    except Offline as exc:
                        if args.command == "inbox":
                            raise
                        print(str(exc), file=sys.stderr)
                    if args.command == "inbox":
                        break
                    time.sleep(5)
        elif args.command == "claim":
            take(args.state, site, credential, valid_id(args.handoff_id))
        else:
            submit(args.state, site, valid_id(args.handoff_id))
    except KeyboardInterrupt:
        return 130
    except BridgeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        print("交接状态或输入无效", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
