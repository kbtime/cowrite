#!/usr/bin/env python3
"""Restricted manual handoff bridge. Run with an owner-only state directory."""

import argparse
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
from pathlib import Path

ID = re.compile(r"handoff_[a-f0-9]{32}")
MAX_IO = 2 * 1024 * 1024


class BridgeError(Exception):
    pass


class Offline(BridgeError):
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


def pair(root, site):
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
    if not re.fullmatch(r"hbt_[A-Za-z0-9_-]{43}", credential):
        raise BridgeError("配对凭据格式无效")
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("pair").add_argument("site")
    commands.add_parser("inbox")
    commands.add_parser("watch")
    for command in ("claim", "submit"):
        commands.add_parser(command).add_argument("handoff_id")
    args = parser.parse_args()
    try:
        if args.command == "pair":
            args.state.mkdir(mode=0o700, exist_ok=True)
        require_private(args.state, directory=True)
        if args.command == "pair":
            pair(args.state, site_url(args.site))
            return 0
        config = read_json(args.state / "connection.json")
        site, credential = site_url(config["site"]), config["credential"]
        if args.command in {"inbox", "watch"}:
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
    except (OSError, ValueError, KeyError, TypeError):
        print("交接状态或输入无效", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
