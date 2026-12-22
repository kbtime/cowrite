#!/usr/bin/env python3
"""cowrite - 双写（CoWrite）零依赖单文件 CLI。

兼容 Python 3.9+ 纯标准库，支持 macOS / Windows / Linux。
严禁在任何输出、日志或错误提示中打印 Token 明文。
"""

from __future__ import annotations

import argparse
import datetime as dt
import errno
import json
import os
import re
import stat
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Optional, Tuple

VERSION = "1.4.0"
DEFAULT_BASE_URL = "http://127.0.0.1:8092"
DEFAULT_TIMEOUT = 30
MAX_BYTES = 2 * 1024 * 1024
MAX_TITLE_LEN = 300
MAX_NOTE_LEN = 2000
MAX_TAGS = 8
MAX_TAG_LEN = 30

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
VALID_STATUSES = ("pending_review", "revising", "finalized")
VALID_PAGE_SIZES = (20, 50)

DOC_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
ANN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
UNSAFE_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')

STATUS_LABELS = {
    "pending_review": "待审阅",
    "revising": "修订中",
    "finalized": "已定稿",
}

KIND_LABELS = {
    "modify": "修改",
    "delete": "删除",
    "insert": "插入",
    "full_doc": "全文修订",
}

MARK_LABELS = {
    "red": "标红",
    "yellow": "标黄",
    "green": "标绿",
    "bold": "加粗",
    "italic": "斜体",
    "underline": "下划线",
    "wavyUnderline": "波浪线",
    "strike": "删除线",
}


class CowriteError(Exception):
    """CLI 可预期的业务或输入错误。"""

    def __init__(
        self,
        message: str,
        exit_code: int = 1,
        status: Optional[int] = None,
        code: Optional[str] = None,
    ):
        super().__init__(message)
        self.message = message
        self.exit_code = exit_code
        self.status = status
        self.code = code


def normalize_base_url(raw: str) -> str:
    url = (raw or "").strip().rstrip("/")
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise CowriteError(
            f"无效的服务地址: {raw!r}（请传入 --base-url 或设置 COWRITE_BASE_URL，须以 http:// 或 https:// 开头）",
            exit_code=2,
        )
    return url


def is_loopback_url(base_url: str) -> bool:
    parsed = urllib.parse.urlparse(base_url)
    hostname = (parsed.hostname or "").strip().lower()
    if hostname.startswith("[") and hostname.endswith("]"):
        hostname = hostname[1:-1]
    return hostname in LOOPBACK_HOSTS


def parse_doc_id(raw: str) -> str:
    value = (raw or "").strip()
    if not value:
        raise CowriteError("文档参数不能为空（请提供链接或 doc_id）", exit_code=2)
    if "\x00" in value or "\\" in value or ".." in value:
        raise CowriteError("非法的文档标识（包含不允许的字符）", exit_code=2)

    candidate = value
    if "://" in value:
        parsed = urllib.parse.urlparse(value)
        if parsed.scheme not in ("http", "https"):
            raise CowriteError("仅支持 http/https 文档链接或纯 doc_id", exit_code=2)
        path = urllib.parse.unquote(parsed.path).strip("/")
        parts = [p for p in path.split("/") if p]
        if len(parts) >= 2 and parts[-2] == "doc":
            candidate = parts[-1]
        elif len(parts) >= 3 and parts[-3:-1] == ["api", "docs"]:
            candidate = parts[-1]
        elif (
            parsed.hostname
            and not parsed.params
            and re.fullmatch(r"/coauthor/doc_[A-Za-z0-9_-]+/?", parsed.path)
        ):
            # Legacy review links omit the /doc/ segment.
            candidate = parts[-1]
        else:
            raise CowriteError(f"无法从链接中解析 doc_id: {parsed.path}", exit_code=2)

    if not DOC_ID_RE.match(candidate):
        raise CowriteError(f"非法的 doc_id 格式: {candidate!r}", exit_code=2)
    return candidate


def validate_ann_id(raw: str) -> str:
    value = (raw or "").strip()
    if not ANN_ID_RE.match(value):
        raise CowriteError(f"非法的 annotation_id 格式: {value!r}", exit_code=2)
    return value


def _check_posix_token_mode(path: Path) -> None:
    if os.name != "posix":
        return
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except OSError:
        return
    if mode & 0o077:
        print(
            f"警告: Token 文件权限过宽 ({oct(mode)})，建议执行 chmod 600 '{path}'",
            file=sys.stderr,
        )


def _read_token_file(path: Path) -> str:
    _check_posix_token_mode(path)
    try:
        content = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise CowriteError(f"读取 Token 文件失败 ({path}): {exc}", exit_code=2) from exc
    if not content:
        raise CowriteError(f"Token 文件为空: {path}", exit_code=2)
    if any(ch.isspace() for ch in content):
        raise CowriteError(f"Token 文件包含空白字符或换行，请只保留单行 Token: {path}", exit_code=2)
    return content


def load_token(token_file_arg: Optional[str] = None, *, allow_anonymous: bool = False) -> Tuple[Optional[str], str]:
    """按优先级加载 Token，返回 (token_value, source_label)。绝不打印明文。"""
    env_token = os.environ.get("COWRITE_TOKEN", "").strip()
    if env_token:
        if any(ch.isspace() for ch in env_token):
            raise CowriteError("环境变量 COWRITE_TOKEN 包含空白字符或换行", exit_code=2)
        return env_token, "env:COWRITE_TOKEN"

    if token_file_arg:
        p = Path(token_file_arg).expanduser()
        return _read_token_file(p), f"file:{p}"

    env_file = os.environ.get("COWRITE_TOKEN_FILE", "").strip()
    if env_file:
        p = Path(env_file).expanduser()
        return _read_token_file(p), f"env_file:{p}"

    default_path = Path.home() / ".config" / "cowrite" / "token"
    if default_path.is_file():
        return _read_token_file(default_path), f"file:{default_path}"

    if allow_anonymous:
        return None, "local:anonymous"

    raise CowriteError(
        "未找到可用 Token。远程服务请设置 COWRITE_TOKEN、传入 --token-file，或写入 ~/.config/cowrite/token (chmod 600)",
        exit_code=2,
    )


def _request_headers(token: Optional[str], accept: str) -> dict[str, str]:
    headers = {
        "Accept": accept,
        "User-Agent": f"cowrite-cli/{VERSION}",
        "X-Requested-With": "cowrite",
        "X-Cowrite-Client": "cli",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _handle_http_error(exc: urllib.error.HTTPError, token: Optional[str]) -> CowriteError:
    raw = b""
    try:
        raw = exc.read()
    except Exception:
        pass
    code = None
    msg = f"HTTP {exc.code}"
    if raw:
        try:
            parsed = json.loads(raw.decode("utf-8"))
            code = parsed.get("error")
            msg = parsed.get("message") or msg
        except Exception:
            pass
    if exc.code == 401 and token is None:
        msg = "当前服务处于密码模式，请先配置 COWRITE_TOKEN 或 ~/.config/cowrite/token"
    elif code == "folder_not_found":
        msg = f"{msg}（请先由管理员在网页端创建该文件夹，CLI 不会自动建目录）"
    return CowriteError(msg, exit_code=1, status=exc.code, code=code)


def _api_request(
    base_url: str,
    token: Optional[str],
    method: str,
    path: str,
    *,
    query: Optional[dict[str, Any]] = None,
    body: Optional[dict[str, Any]] = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> Any:
    url = f"{base_url}{path}"
    if query:
        filtered = {k: str(v) for k, v in query.items() if v is not None and v != ""}
        if filtered:
            url = f"{url}?{urllib.parse.urlencode(filtered)}"

    headers = _request_headers(token, "application/json")
    data_bytes = None
    if body is not None:
        data_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"

    req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            if not raw:
                return None
            return json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise _handle_http_error(exc, token) from exc
    except urllib.error.URLError as exc:
        raise CowriteError(f"无法连接服务 ({base_url}): {exc.reason}", exit_code=1) from exc
    except (TimeoutError, OSError) as exc:
        raise CowriteError(f"请求超时或网络异常: {exc}", exit_code=1) from exc


def _extract_download_filename(content_disposition: str, doc_id: str) -> str:
    candidate = ""
    if content_disposition:
        star_match = re.search(r"filename\*\s*=\s*(?:UTF-8''|utf-8'')([^;\r\n]+)", content_disposition)
        if star_match:
            candidate = urllib.parse.unquote(star_match.group(1).strip().strip('"'))
        else:
            plain_match = re.search(r'filename\s*=\s*"([^"]+)"|filename\s*=\s*([^;\r\n]+)', content_disposition)
            if plain_match:
                candidate = (plain_match.group(1) or plain_match.group(2) or "").strip()
    candidate = candidate.replace("\\", "/")
    candidate = Path(candidate).name if candidate else ""
    candidate = UNSAFE_FILENAME_RE.sub("-", candidate).strip(" .")
    if candidate in ("", ".", ".."):
        return f"{doc_id}.md"
    if not candidate.lower().endswith(".md"):
        candidate = f"{candidate[:120]}.md"
    return candidate


def _api_download(
    base_url: str,
    token: Optional[str],
    path: str,
    *,
    query: Optional[dict[str, Any]] = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> Tuple[bytes, str]:
    url = f"{base_url}{path}"
    if query:
        filtered = {k: str(v) for k, v in query.items() if v is not None and v != ""}
        if filtered:
            url = f"{url}?{urllib.parse.urlencode(filtered)}"

    headers = _request_headers(token, "text/markdown, text/plain, */*")
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            disposition = resp.headers.get("Content-Disposition") or ""
            return raw, disposition
    except urllib.error.HTTPError as exc:
        raise _handle_http_error(exc, token) from exc
    except urllib.error.URLError as exc:
        raise CowriteError(f"无法连接服务 ({base_url}): {exc.reason}", exit_code=1) from exc
    except (TimeoutError, OSError) as exc:
        raise CowriteError(f"请求超时或网络异常: {exc}", exit_code=1) from exc


def _split_tags(raw_values: Optional[list[str]]) -> Optional[list[str]]:
    if not raw_values:
        return None
    out: list[str] = []
    seen = set()
    for raw in raw_values:
        for piece in raw.replace("，", ",").split(","):
            tag = piece.strip()
            if not tag:
                continue
            if len(tag) > MAX_TAG_LEN:
                raise CowriteError(f"标签过长（最多 {MAX_TAG_LEN} 字符）: {tag}", exit_code=2)
            key = tag.casefold()
            if key not in seen:
                seen.add(key)
                out.append(tag)
    if len(out) > MAX_TAGS:
        raise CowriteError(f"每篇文档最多设置 {MAX_TAGS} 个标签", exit_code=2)
    return out


def _read_text_input(
    file_arg: Optional[str], text_arg: Optional[str], use_stdin: bool
) -> Tuple[str, Optional[str]]:
    chosen = sum(1 for x in (file_arg is not None, text_arg is not None, bool(use_stdin)) if x)
    if chosen != 1:
        raise CowriteError("请在 --file / --text / --stdin 中严格三选一", exit_code=2)
    if file_arg is not None:
        p = Path(file_arg).expanduser()
        if not p.is_file():
            raise CowriteError(f"文件不存在: {p}", exit_code=2)
        raw = p.read_bytes()
        if len(raw) > MAX_BYTES:
            raise CowriteError("内容超过 2 MiB 限制", exit_code=2)
        return raw.decode("utf-8"), p.stem
    if text_arg is not None:
        if len(text_arg.encode("utf-8")) > MAX_BYTES:
            raise CowriteError("内容超过 2 MiB 限制", exit_code=2)
        return text_arg, None
    data = sys.stdin.buffer.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise CowriteError("标准输入超过 2 MiB 限制", exit_code=2)
    return data.decode("utf-8"), None


def _output(data: Any, as_json: bool, text_lines: list[str]) -> int:
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        for line in text_lines:
            print(line)
    return 0


def cmd_check(args: argparse.Namespace, base_url: str, token: Optional[str], token_src: str) -> int:
    result = _api_request(base_url, token, "GET", "/api/docs", query={"page_size": 20}, timeout=args.timeout)
    total = int(result.get("total_count", result.get("total", 0)))
    payload = {
        "ok": True,
        "base_url": base_url,
        "token_source": token_src,
        "doc_count": total,
        "cli_version": VERSION,
    }
    return _output(
        payload,
        args.json,
        [f"连接就绪：{base_url}", f"凭据来源：{token_src}", f"可访问文档数：{total}"],
    )


def cmd_list(args: argparse.Namespace, base_url: str, token: Optional[str]) -> int:
    query = {
        "q": args.q,
        "status": args.status,
        "folder_id": args.folder_id,
        "tag": args.tag,
        "page": args.page,
        "page_size": args.page_size,
    }
    result = _api_request(base_url, token, "GET", "/api/docs", query=query, timeout=args.timeout)
    items = result.get("items") or []
    lines = [f"共 {result.get('total', 0)} 篇文档（第 {result.get('page', 1)} 页）"]
    for item in items:
        label = STATUS_LABELS.get(item.get("status", ""), item.get("status", ""))
        folder = item.get("folder_path") or "未归档"
        tags = ",".join(item.get("tags") or [])
        tag_part = f" [{tags}]" if tags else ""
        lines.append(
            f"- {item.get('id')} | {label} | {folder}{tag_part} | rev={item.get('content_revision')} | {item.get('title')}"
        )
    return _output(result, args.json, lines)


def cmd_push(args: argparse.Namespace, base_url: str, token: Optional[str]) -> int:
    content, stem = _read_text_input(args.file, args.text, args.stdin)
    title = (args.title or stem or "").strip()[:MAX_TITLE_LEN]
    if not title:
        for line in content.splitlines():
            stripped = line.lstrip("#").strip()
            if stripped:
                title = stripped[:MAX_TITLE_LEN]
                break
    title = title or f"未命名文档-{dt.date.today().isoformat()}"

    payload: dict[str, Any] = {"title": title, "content_md": content}
    meta: dict[str, str] = {}
    if args.agent:
        meta["agent"] = args.agent.strip()[:80]
    if args.summary:
        meta["summary"] = args.summary.strip()[:300]
    if meta:
        payload["source_meta"] = meta
    if args.folder:
        payload["folder_path"] = args.folder.strip()
    tags = _split_tags(args.tag)
    if tags:
        payload["tags"] = tags

    doc = _api_request(base_url, token, "POST", "/api/docs", body=payload, timeout=args.timeout)
    review_url = doc.get("review_url") or f"{base_url}/doc/{doc.get('id')}"
    lines = [
        f"推送成功：{doc.get('id')}",
        f"标题：{doc.get('title')}",
        f"版本：rev={doc.get('content_revision')} / sync={doc.get('sync_version')}",
        f"链接：{review_url}",
    ]
    return _output(doc, args.json, lines)


def cmd_meta(args: argparse.Namespace, base_url: str, token: Optional[str]) -> int:
    doc_id = parse_doc_id(args.target)
    body: dict[str, Any] = {}
    if args.unfiled and args.folder:
        raise CowriteError("--folder 与 --unfiled 不能同时指定", exit_code=2)
    if args.clear_tags and args.tag:
        raise CowriteError("--tag 与 --clear-tags 不能同时指定", exit_code=2)
    if args.unfiled:
        body["folder_id"] = ""
    elif args.folder:
        body["folder_path"] = args.folder.strip()
    if args.clear_tags:
        body["tags"] = []
    elif args.tag:
        body["tags"] = _split_tags(args.tag)
    if not body:
        raise CowriteError("请至少指定一项修改：--folder / --unfiled / --tag / --clear-tags", exit_code=2)
    doc = _api_request(base_url, token, "PATCH", f"/api/docs/{urllib.parse.quote(doc_id)}/meta", body=body, timeout=args.timeout)
    lines = [
        f"已更新元信息：{doc.get('id')}",
        f"文件夹：{doc.get('folder_path') or '未归档'}",
        f"标签：{', '.join(doc.get('tags') or []) or '无'}",
    ]
    return _output(doc, args.json, lines)


def cmd_read(args: argparse.Namespace, base_url: str, token: Optional[str]) -> int:
    doc_id = parse_doc_id(args.target)
    doc = _api_request(base_url, token, "GET", f"/api/docs/{urllib.parse.quote(doc_id)}", timeout=args.timeout)
    if args.save_md:
        target = Path(args.save_md).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".cowrite-", dir=str(target.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(doc.get("content_md") or "")
            os.replace(tmp_name, target)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)

    marks = doc.get("semantic_marks") or []
    anns = doc.get("annotations") or []
    latest_final = doc.get("latest_final_version")
    final_part = f" | latest_final=v{latest_final}" if isinstance(latest_final, int) and latest_final >= 1 else ""
    lines = [
        f"文档：{doc.get('id')} — {doc.get('title')}",
        f"状态：{STATUS_LABELS.get(doc.get('status', ''), doc.get('status', ''))} | rev={doc.get('content_revision')} | sync={doc.get('sync_version')}{final_part}",
        f"文件夹：{doc.get('folder_path') or '未归档'} | 标签：{', '.join(doc.get('tags') or []) or '无'}",
    ]
    if marks:
        mark_semantics = doc.get("mark_semantics") if isinstance(doc.get("mark_semantics"), dict) else {}
        lines.append(f"语义标记（{len(marks)} 处）：")
        for idx, mark in enumerate(marks, 1):
            mtype = str(mark.get("type") or "")
            spec = mark_semantics.get(mtype) if isinstance(mark_semantics.get(mtype), dict) else {}
            label = str(mark.get("label") or spec.get("label") or MARK_LABELS.get(mtype, mtype))
            raw_inst = (
                mark.get("instruction")
                if "instruction" in mark and mark.get("instruction") is not None
                else spec.get("instruction", "")
            )
            instruction = str(raw_inst or "").strip()
            if instruction:
                lines.append(f"  #{idx} [{label}] {mark.get('text', '')!r} -> 指令：{instruction}")
            else:
                lines.append(f"  #{idx} [{label}] {mark.get('text', '')!r}")
    if anns:
        lines.append(f"批注（{len(anns)} 条）：")
        for ann in anns:
            kind = KIND_LABELS.get(ann.get("kind", ""), ann.get("kind", ""))
            lines.append(
                f"  - {ann.get('id')} [{kind}/{ann.get('status')}] {ann.get('instruction', '')} | 引文={ann.get('quote_text', '')!r}"
            )
    if not args.no_body:
        lines.append("--- 正文 ---")
        lines.append(doc.get("content_md") or "")
    return _output(doc, args.json, lines)


def cmd_propose(args: argparse.Namespace, base_url: str, token: Optional[str]) -> int:
    doc_id = parse_doc_id(args.target)
    modes = sum(1 for x in (args.ann is not None, args.mark is not None, args.quote is not None, args.full) if x)
    if modes != 1:
        raise CowriteError("请在 --ann / --mark / --quote / --full 中严格四选一", exit_code=2)
    text, _ = _read_text_input(args.file, args.text, args.stdin)

    revision = args.revision
    if revision is None:
        current = _api_request(base_url, token, "GET", f"/api/docs/{urllib.parse.quote(doc_id)}", timeout=args.timeout)
        revision = int(current["content_revision"])

    item: dict[str, Any] = {"text": text, "note": (args.note or "")[:MAX_NOTE_LEN]}
    if args.full:
        item["mode"] = "full_doc"
    elif args.mark is not None:
        if args.mark < 1:
            raise CowriteError("--mark 序号须 >= 1", exit_code=2)
        item["mark_index"] = args.mark
    elif args.quote is not None:
        item["quote_text"] = args.quote
        if args.context_before:
            item["context_before"] = args.context_before
        if args.context_after:
            item["context_after"] = args.context_after
    else:
        item["annotation_id"] = validate_ann_id(args.ann)

    payload = {
        "revision": revision,
        "content_revision": revision,
        "model": (args.model or "agent-cli")[:100],
        "proposals": [item],
    }
    doc = _api_request(
        base_url,
        token,
        "POST",
        f"/api/docs/{urllib.parse.quote(doc_id)}/proposals",
        body=payload,
        timeout=args.timeout,
    )
    lines = [
        f"提案已提交：{doc.get('id')}",
        f"状态：{STATUS_LABELS.get(doc.get('status', ''), doc.get('status', ''))} | rev={doc.get('content_revision')} | sync={doc.get('sync_version')}",
    ]
    return _output(doc, args.json, lines)


def cmd_pull(args: argparse.Namespace, base_url: str, token: Optional[str]) -> int:
    if args.output and args.stdout:
        raise CowriteError("-o/--output 与 --stdout 不能同时指定", exit_code=2)
    doc_id = parse_doc_id(args.target)
    strip_marks = 0 if args.keep_marks else 1
    download_path = (
        f"/api/docs/{urllib.parse.quote(doc_id)}/finals/latest/download"
        if args.final
        else f"/api/docs/{urllib.parse.quote(doc_id)}/download"
    )
    raw, disposition = _api_download(
        base_url,
        token,
        download_path,
        query={"strip_marks": strip_marks},
        timeout=args.timeout,
    )
    if args.stdout:
        sys.stdout.write(raw.decode("utf-8"))
        return 0

    safe_name = _extract_download_filename(disposition, doc_id)
    if args.output:
        out_path = Path(args.output).expanduser()
        if out_path.is_dir():
            target = out_path / safe_name
        else:
            target = out_path
    else:
        target = Path.cwd() / safe_name

    target.parent.mkdir(parents=True, exist_ok=True)
    if not args.force and (target.exists() or target.is_symlink()):
        raise CowriteError(
            f"目标文件已存在，已拒绝覆盖: {target}（如需覆盖请加 --force，或用 -o 指定新路径）",
            exit_code=1,
            code="file_exists",
        )
    try:
        if args.force:
            fd, tmp_name = tempfile.mkstemp(prefix=".cowrite-", dir=str(target.parent))
            try:
                with os.fdopen(fd, "wb") as fh:
                    fh.write(raw)
                os.replace(tmp_name, target)
            finally:
                if os.path.exists(tmp_name):
                    os.unlink(tmp_name)
        else:
            fd, tmp_name = tempfile.mkstemp(prefix=".cowrite-", dir=str(target.parent))
            try:
                with os.fdopen(fd, "wb") as fh:
                    fh.write(raw)
                try:
                    os.link(tmp_name, target)
                except FileExistsError as exc:
                    raise CowriteError(
                        f"目标文件已存在，已拒绝覆盖: {target}（如需覆盖请加 --force，或用 -o 指定新路径）",
                        exit_code=1,
                        code="file_exists",
                    ) from exc
                except OSError as exc:
                    if exc.errno in (errno.EPERM, errno.EACCES, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EXDEV):
                        try:
                            excl_fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
                        except FileExistsError as exists_exc:
                            raise CowriteError(
                                f"目标文件已存在，已拒绝覆盖: {target}（如需覆盖请加 --force，或用 -o 指定新路径）",
                                exit_code=1,
                                code="file_exists",
                            ) from exists_exc
                        with os.fdopen(excl_fd, "wb") as out_fh:
                            out_fh.write(raw)
                    else:
                        raise
            finally:
                if os.path.exists(tmp_name):
                    os.unlink(tmp_name)
    except CowriteError:
        raise
    except OSError as exc:
        raise CowriteError(f"写入文件失败 ({target}): {exc}", exit_code=1, code="write_error") from exc

    payload = {
        "ok": True,
        "doc_id": doc_id,
        "output": str(target),
        "bytes": len(raw),
        "strip_marks": bool(strip_marks),
        "final": bool(args.final),
    }
    mode_label = "纯净 Markdown" if strip_marks else "保留审阅标记"
    scope_label = "最近定稿" if args.final else "当前稿"
    return _output(
        payload,
        args.json,
        [f"已拉取{scope_label}（{mode_label}）：{target} ({len(raw)} 字节)"],
    )


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--base-url",
        default=argparse.SUPPRESS,
        help="CoWrite 服务地址（默认 http://127.0.0.1:8092，含可选子路径如 http://127.0.0.1:8092/cowrite）",
    )
    common.add_argument("--token-file", default=argparse.SUPPRESS, help="Token 文件路径（建议 chmod 600）")
    common.add_argument("--timeout", type=int, default=argparse.SUPPRESS, help="HTTP 超时秒数")
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="输出 JSON")

    parser = argparse.ArgumentParser(prog="cowrite", description="双写（CoWrite）零依赖文档协同 CLI", parents=[common])
    parser.add_argument("--version", action="version", version=f"cowrite-cli {VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("check", parents=[common], help="验证服务连通性与访问凭据")

    p_list = sub.add_parser("list", parents=[common], help="列出文档")
    p_list.add_argument("--q", default="")
    p_list.add_argument("--status", choices=VALID_STATUSES, default=None)
    p_list.add_argument("--folder-id", default="")
    p_list.add_argument("--tag", default="")
    p_list.add_argument("--page", type=int, default=1)
    p_list.add_argument("--page-size", type=int, choices=VALID_PAGE_SIZES, default=20)

    p_push = sub.add_parser("push", parents=[common], help="推送新文档草稿")
    p_push.add_argument("--title", default=None)
    p_push.add_argument("--file", default=None)
    p_push.add_argument("--text", default=None)
    p_push.add_argument("--stdin", action="store_true")
    p_push.add_argument("--folder", default=None, help="已有文件夹路径（最多 2 级，不存在则返回 400）")
    p_push.add_argument("--tag", action="append", default=None, help="逗号分隔或重复传入，最多 8 个")
    p_push.add_argument("--agent", default=None)
    p_push.add_argument("--summary", default=None)

    p_meta = sub.add_parser("meta", parents=[common], help="更新文档文件夹与标签")
    p_meta.add_argument("target")
    p_meta.add_argument("--folder", default=None)
    p_meta.add_argument("--unfiled", action="store_true")
    p_meta.add_argument("--tag", action="append", default=None)
    p_meta.add_argument("--clear-tags", action="store_true")

    p_read = sub.add_parser("read", parents=[common], help="读取文档详情、标记与批注")
    p_read.add_argument("target")
    p_read.add_argument("--save-md", default=None)
    p_read.add_argument("--no-body", action="store_true")

    p_prop = sub.add_parser("propose", parents=[common], help="提交局部或全文修订提案")
    p_prop.add_argument("target")
    p_prop.add_argument("--ann", default=None)
    p_prop.add_argument("--mark", type=int, default=None)
    p_prop.add_argument("--quote", default=None)
    p_prop.add_argument("--context-before", default=None)
    p_prop.add_argument("--context-after", default=None)
    p_prop.add_argument("--full", action="store_true")
    p_prop.add_argument("--file", default=None)
    p_prop.add_argument("--text", default=None)
    p_prop.add_argument("--stdin", action="store_true")
    p_prop.add_argument("--note", default="")
    p_prop.add_argument("--model", default="agent-cli")
    p_prop.add_argument("--revision", type=int, default=None)

    p_pull = sub.add_parser("pull", parents=[common], help="拉取纯净（或保留标记）的 Markdown 到本地")
    p_pull.add_argument("target")
    p_pull.add_argument("--final", action="store_true", help="显式拉取最近一次定稿版本（无定稿时直接报错，不回退工作稿）")
    p_pull.add_argument("-o", "--output", default=None, help="目标文件路径或目录（默认保存为当前目录 <标题>.md）")
    p_pull.add_argument("-f", "--force", action="store_true", help="显式允许覆盖已存在的目标文件")
    p_pull.add_argument("--keep-marks", action="store_true", help="保留审阅 HTML 标记（默认剥离为纯净 Markdown）")
    p_pull.add_argument("--stdout", action="store_true", help="直接输出 Markdown 到标准输出")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "base_url"):
        args.base_url = None
    if not hasattr(args, "token_file"):
        args.token_file = None
    if not hasattr(args, "timeout"):
        args.timeout = DEFAULT_TIMEOUT
    if not hasattr(args, "json"):
        args.json = False
    try:
        if args.base_url is not None:
            raw_url = args.base_url
        else:
            raw_url = os.environ.get("COWRITE_BASE_URL")
            if raw_url is None:
                raw_url = DEFAULT_BASE_URL
        base_url = normalize_base_url(raw_url)
        token, token_src = load_token(args.token_file, allow_anonymous=is_loopback_url(base_url))
        if args.command == "check":
            return cmd_check(args, base_url, token, token_src)
        if args.command == "list":
            return cmd_list(args, base_url, token)
        if args.command == "push":
            return cmd_push(args, base_url, token)
        if args.command == "meta":
            return cmd_meta(args, base_url, token)
        if args.command == "read":
            return cmd_read(args, base_url, token)
        if args.command == "propose":
            return cmd_propose(args, base_url, token)
        if args.command == "pull":
            return cmd_pull(args, base_url, token)
        raise CowriteError(f"未知命令: {args.command}", exit_code=2)
    except CowriteError as exc:
        if args.json:
            print(
                json.dumps(
                    {"ok": False, "error": exc.code or "cli_error", "message": exc.message, "status": exc.status},
                    ensure_ascii=False,
                )
            )
        else:
            print(f"错误: {exc.message}", file=sys.stderr)
        return exc.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
