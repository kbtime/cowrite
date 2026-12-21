"""Rebuild a loadable editor tree and restore only proven unchanged mark ranges."""

import copy
import html
import re

from markdown_it import MarkdownIt

_SAFE_DATA_IMAGE_RE = re.compile(r"^data:image/(?:png|jpeg|jpg|gif|webp);base64,[A-Za-z0-9+/=\s]+$", re.IGNORECASE)
_CTRL_WS_RE = re.compile(r"[\x00-\x1f\x7f\s]+")
_FRONTMATTER_RE = re.compile(
    r"^(?:\ufeff)?(?:[ \t]*\r?\n)*---[ \t]*\r?\n(?:([\s\S]*?)\r?\n)?(---|(?:\.\.\.))[ \t]*(?:\r?\n|$)"
)
_YAML_KEY_RE = re.compile(
    r"""^(?:[A-Za-z0-9_.\u4e00-\u9fff\u00a0-\uffff][^:\r\n]*?|"(?:[^"\\]|\\.)+"|'(?:[^']|'')+')[ \t]*:(?:[ \t]|$)"""
)


def _is_safe_image_src(trimmed: str) -> bool:
    if not trimmed:
        return False
    compact = _CTRL_WS_RE.sub("", trimmed)
    if not compact or compact.startswith("//"):
        return False
    if compact.lower().startswith(("http://", "https://")):
        return bool(re.match(r"^https?://", trimmed, re.IGNORECASE) and not re.search(r"[\x00-\x1f\x7f]", trimmed))
    if _SAFE_DATA_IMAGE_RE.match(trimmed) and not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", trimmed):
        return True
    if re.match(r"^(?:/(?!\/)|\./|\.\./)", trimmed):
        return not re.search(r"[\x00-\x1f\x7f]", trimmed)
    m = re.search(r"[:/?#]", compact)
    if m is None or compact[m.start()] != ":":
        return not re.search(r"[\x00-\x1f\x7f]", trimmed)
    return False


def sanitize_image_src(raw: str | None) -> str:
    """Allow http(s), safe raster base64 data URIs, and relative paths; block XSS schemes."""
    if not isinstance(raw, str):
        return ""
    trimmed = raw.strip()
    if not trimmed:
        return ""
    unescaped = html.unescape(trimmed).strip()
    if not _is_safe_image_src(trimmed) or not _is_safe_image_src(unescaped):
        return ""
    return trimmed


def _advance_flow_depth(text: str, depth: int) -> int:
    in_single = False
    in_double = False
    prev = ""
    for ch in text:
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single and prev != "\\":
            in_double = not in_double
        elif not in_single and not in_double:
            if ch in "[{":
                depth += 1
            elif ch in "]}":
                depth = max(0, depth - 1)
        prev = ch
    return depth


def looks_like_yaml_frontmatter(body: str | None) -> bool:
    if body is None or not body.strip():
        return True
    has_key = False
    in_block_scalar = False
    block_indent = 0
    flow_depth = 0
    for line in body.splitlines():
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" \t"))
        if in_block_scalar:
            if indent > block_indent:
                continue
            in_block_scalar = False
        if flow_depth > 0:
            flow_depth = _advance_flow_depth(line, flow_depth)
            continue
        if line.lstrip(" \t").startswith("#"):
            continue
        if indent > 0:
            continue
        if re.match(r"^-[ \t]*(?:$|.+)", line):
            if not has_key:
                return False
            continue
        m = _YAML_KEY_RE.match(line)
        if m:
            has_key = True
            rest = line[m.end() :].strip()
            if re.match(r"^[|>][+-]?\d*[+-]?(?:\s+#.*)?$", rest):
                in_block_scalar = True
                block_indent = indent
            else:
                flow_depth = _advance_flow_depth(rest, 0)
            continue
        return False
    return has_key


def extract_frontmatter(markdown: str) -> tuple[dict | None, str]:
    match = _FRONTMATTER_RE.match(markdown)
    if not match or not looks_like_yaml_frontmatter(match.group(1)):
        return None, markdown
    raw_body = match.group(1)
    closing = match.group(2) or "---"
    body_lf = (raw_body or "").replace("\r\n", "\n")
    return (
        {
            "text": body_lf,
            "closing": closing,
            "empty": raw_body is None,
            "raw": match.group(0),
            "end_offset": match.end(),
        },
        markdown[match.end() :],
    )


def canonical_equivalence_key(markdown: str) -> tuple[str | None, str]:
    fm, rest = extract_frontmatter(markdown)
    fm_key = None if fm is None else f"{fm['text']}\u0000{fm['closing']}\u0000{int(fm['empty'])}"
    parser = MarkdownIt("commonmark").enable(["table", "strikethrough"])
    return fm_key, parser.render(rest)


def parse(markdown: str, preserved: list[dict]) -> dict:
    root = {"type": "doc", "content": []}
    stack = [root]
    fm, body_md = extract_frontmatter(markdown)
    body_offset = len(markdown) - len(body_md)
    if fm is not None:
        fm_node: dict = {
            "type": "frontmatter",
            "attrs": {"closing": fm["closing"], "empty": fm["empty"]},
            "content": [{"type": "text", "text": fm["text"]}] if fm["text"] else [],
        }
        root["content"].append(fm_node)

    names = {
        "paragraph": "paragraph",
        "heading": "heading",
        "blockquote": "blockquote",
        "bullet_list": "bulletList",
        "ordered_list": "orderedList",
        "list_item": "listItem",
        "table": "table",
        "tr": "tableRow",
        "th": "tableHeader",
        "td": "tableCell",
    }

    def inline(tokens):
        content, marks = [], []
        mark_names = {"strong": "bold", "em": "italic", "s": "strike", "link": "link"}
        for token in tokens:
            base = token.type.removesuffix("_open").removesuffix("_close")
            if base in mark_names and token.nesting:
                if token.nesting == 1:
                    mark = {"type": mark_names[base]}
                    if base == "link":
                        mark["attrs"] = {"href": token.attrGet("href"), "title": token.attrGet("title")}
                    marks.append(mark)
                else:
                    marks.pop()
            elif token.type == "image":
                src = sanitize_image_src(token.attrGet("src"))
                alt = token.content or "".join(c.content for c in (token.children or []) if c.content)
                title = token.attrGet("title") or None
                content.append({"type": "image", "attrs": {"src": src, "alt": alt, "title": title}})
            elif token.type in {"text", "code_inline", "softbreak", "html_inline"}:
                text = "\n" if token.type == "softbreak" else token.content
                if text:
                    current = copy.deepcopy(marks)
                    if token.type == "code_inline":
                        current = [{"type": "code"}]
                    node = {"type": "text", "text": text}
                    if current:
                        node["marks"] = current
                    content.append(node)
            elif token.type == "hardbreak":
                content.append({"type": "hardBreak"})
        return content

    for token in MarkdownIt("commonmark").enable(["table", "strikethrough"]).parse(body_md):
        base = token.type.removesuffix("_open").removesuffix("_close")
        if base in names and token.nesting:
            if token.nesting == 1:
                node = {"type": names[base], "content": []}
                if base == "heading":
                    node["attrs"] = {"level": int(token.tag[1:])}
                elif base == "ordered_list":
                    node["attrs"] = {"start": int(token.attrGet("start") or 1)}
                stack[-1]["content"].append(node)
                stack.append(node)
            else:
                if base in {"th", "td"}:
                    stack[-1]["content"] = [{"type": "paragraph", "content": stack[-1]["content"]}]
                stack.pop()
        elif token.type == "inline":
            stack[-1]["content"].extend(inline(token.children or []))
        elif token.type in {"fence", "code_block"}:
            node = {"type": "codeBlock", "attrs": {"language": token.info.strip() or None}, "content": []}
            if token.content.removesuffix("\n"):
                node["content"] = [{"type": "text", "text": token.content.removesuffix("\n")}]
            stack[-1]["content"].append(node)
        elif token.type == "hr":
            stack[-1]["content"].append({"type": "horizontalRule"})

    def tasks(node):
        if node["type"] in {"listItem", "blockquote"} and not node.get("content"):
            node["content"] = [{"type": "paragraph", "content": []}]
        children = []
        for child in node.get("content", []):
            tasks(child)
            if child["type"] != "bulletList":
                children.append(child)
                continue
            groups = []
            for item in child["content"]:
                paragraph = (item.get("content") or [{}])[0]
                leaves = paragraph.get("content", [])
                marker = re.match(r"^\[([ xX])\]\s+", leaves[0].get("text", "")) if leaves else None
                kind = "taskList" if marker else "bulletList"
                if marker:
                    item["type"] = "taskItem"
                    item["attrs"] = {"checked": marker[1].lower() == "x"}
                    leaves[0]["text"] = leaves[0]["text"][marker.end() :]
                    if not leaves[0]["text"]:
                        leaves.pop(0)
                if not groups or groups[-1]["type"] != kind:
                    groups.append({"type": kind, "content": []})
                groups[-1]["content"].append(item)
            children.extend(groups)
        if "content" in node:
            node["content"] = children

    tasks(root)
    cursor = body_offset
    unique = {(m["start"], m["end"], m["mark"]["type"], m["mark"].get("attrs", {}).get("color")): m for m in preserved}
    intervals = sorted(unique.values(), key=lambda m: (m["start"], m["end"]))
    interval_index, active = 0, []

    def restore(node):
        nonlocal cursor, interval_index, active
        if node.get("type") == "frontmatter":
            return
        children = []
        for child in node.get("content", []):
            if child.get("type") != "text":
                restore(child)
                children.append(child)
                continue
            text = child["text"]
            start = markdown.find(text, cursor)
            if start < 0:
                children.append(child)
                continue
            end = start + len(text)
            cursor = end
            active = [m for m in active if m["end"] > start]
            while interval_index < len(intervals) and intervals[interval_index]["start"] < end:
                candidate = intervals[interval_index]
                if candidate["end"] > start:
                    active.append(candidate)
                interval_index += 1
            events, definitions = {start: [], end: []}, {}
            for mark in active:
                key = (mark["mark"]["type"], mark["mark"].get("attrs", {}).get("color"))
                definitions[key] = mark["mark"]
                events.setdefault(max(start, mark["start"]), []).append((key, 1))
                events.setdefault(min(end, mark["end"]), []).append((key, -1))
            boundaries, counts = sorted(events), {}
            for left, right in zip(boundaries, boundaries[1:], strict=False):
                for key, delta in events[left]:
                    counts[key] = counts.get(key, 0) + delta
                part = {"type": "text", "text": text[left - start : right - start]}
                marks = copy.deepcopy(child.get("marks", []))
                for key, count in counts.items():
                    if count > 0 and definitions[key] not in marks:
                        marks.append(copy.deepcopy(definitions[key]))
                if marks:
                    part["marks"] = marks
                children.append(part)
        node["content"] = children

    restore(root)
    if not root["content"]:
        root["content"] = [{"type": "paragraph", "content": []}]
    return root
