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


def _line_starts(text: str, base_offset: int) -> list[int]:
    starts = [base_offset]
    pos = 0
    length = len(text)
    while pos < length:
        nl = text.find("\n", pos)
        cr = text.find("\r", pos)
        if cr >= 0 and (nl < 0 or cr < nl):
            pos = cr + 2 if cr + 1 < length and text[cr + 1] == "\n" else cr + 1
        elif nl >= 0:
            pos = nl + 1
        else:
            pos = length
        starts.append(base_offset + pos)
    return starts


def _is_escaped(text: str, index: int) -> bool:
    slashes = 0
    i = index - 1
    while i >= 0 and text[i] == "\\":
        slashes += 1
        i -= 1
    return slashes % 2 == 1


def _find_unescaped(text: str, needle: str, start: int, end: int) -> int:
    pos = start
    while pos < end:
        idx = text.find(needle, pos, end)
        if idx < 0:
            return -1
        if not _is_escaped(text, idx):
            return idx
        pos = idx + 1
    return -1


def _skip_link_destination_or_ref(text: str, pos: int, limit: int) -> int:
    if pos >= limit:
        return pos
    if text[pos] == "(":
        p = pos + 1
        while p < limit and text[p] in " \t\r\n":
            p += 1
        if p < limit and text[p] == "<":
            p += 1
            while p < limit:
                ch = text[p]
                if ch == "\\":
                    p += 2
                    continue
                if ch == ">":
                    p += 1
                    break
                if ch in "\r\n":
                    return pos
                p += 1
            else:
                return pos
        else:
            paren_depth = 0
            while p < limit:
                ch = text[p]
                if ch == "\\":
                    p += 2
                    continue
                if ch == "(":
                    paren_depth += 1
                    p += 1
                    continue
                if ch == ")":
                    if paren_depth == 0:
                        return p + 1
                    paren_depth -= 1
                    p += 1
                    continue
                if ch in " \t\r\n" and paren_depth == 0:
                    break
                p += 1
        while p < limit and text[p] in " \t\r\n":
            p += 1
        if p < limit and text[p] in "\"'(":
            close_ch = ")" if text[p] == "(" else text[p]
            p += 1
            while p < limit:
                ch = text[p]
                if ch == "\\":
                    p += 2
                    continue
                if ch == close_ch:
                    p += 1
                    break
                p += 1
            else:
                return pos
            while p < limit and text[p] in " \t\r\n":
                p += 1
        if p < limit and text[p] == ")":
            return p + 1
        return pos
    if text[pos] == "[":
        p = pos + 1
        while p < limit:
            ch = text[p]
            if ch == "\\":
                p += 2
                continue
            if ch == "]":
                return p + 1
            if ch == "[":
                return pos
            p += 1
    return pos


def _skip_image_syntax(text: str, pos: int, limit: int) -> tuple[int, int] | None:
    search = pos
    while search < limit:
        start = _find_unescaped(text, "![", search, limit)
        if start < 0:
            return None
        p = start + 2
        depth = 1
        while p < limit and depth > 0:
            ch = text[p]
            if ch == "\\":
                p += 2
                continue
            if ch == "`":
                tick_end = p
                while tick_end < limit and text[tick_end] == "`":
                    tick_end += 1
                ticks = text[p:tick_end]
                close_tick = text.find(ticks, tick_end, limit)
                if close_tick >= 0:
                    p = close_tick + len(ticks)
                    continue
                p = tick_end
                continue
            if ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    end = _skip_link_destination_or_ref(text, p + 1, limit)
                    return start, end
            p += 1
        search = start + 2
    return None


def _find_code_inline_span(text: str, markup: str, pos: int, limit: int) -> tuple[int, int, int] | None:
    n = len(markup)
    if n == 0:
        return None
    search = pos
    while search < limit:
        open_idx = text.find(markup, search, limit)
        if open_idx < 0:
            return None
        if _is_escaped(text, open_idx) or (open_idx + n < limit and text[open_idx + n] == "`"):
            search = open_idx + 1
            while search < limit and text[search] == "`":
                search += 1
            continue
        inner_start = open_idx + n
        close_search = inner_start
        while close_search < limit:
            close_idx = text.find(markup, close_search, limit)
            if close_idx < 0:
                break
            before_ok = close_idx == inner_start or text[close_idx - 1] != "`"
            after_ok = close_idx + n >= limit or text[close_idx + n] != "`"
            if before_ok and after_ok:
                return inner_start, close_idx, close_idx + n
            close_search = close_idx + 1
            while close_search < limit and text[close_search] == "`":
                close_search += 1
        search = inner_start
    return None


def _advance_escaped_literal(text: str, literal: str, pos: int, limit: int) -> int | None:
    if not literal or len(literal) > 256:
        return None
    pattern = r"\\?".join(re.escape(ch) for ch in literal)
    m = re.search(pattern, text[pos:limit])
    return pos + m.end() if m else None


def body_text_spans(markdown: str) -> tuple[list[tuple[int, int, str]], list[tuple[int, int]]]:
    """Map Markdown tokens to exact body character spans, excluding syntax regions.

    Excludes frontmatter, fence info strings, image alt/src/title, link destinations/titles,
    and inline HTML tags so mark/leaf resolution can never match syntax metadata.
    """
    fm, body_md = extract_frontmatter(markdown)
    body_offset = int(fm["end_offset"]) if fm is not None else 0
    if not body_md:
        return [], []
    starts = _line_starts(body_md, body_offset)
    max_idx = len(starts) - 1
    spans: list[tuple[int, int, str]] = []
    image_spans: list[tuple[int, int]] = []
    scan_cursor = body_offset

    def emit(start: int, end: int, kind: str) -> None:
        if start >= end:
            return
        if spans and spans[-1][1] == start and spans[-1][2] == kind:
            spans[-1] = (spans[-1][0], end, kind)
        else:
            spans.append((start, end, kind))

    tokens = MarkdownIt("commonmark").enable(["table", "strikethrough"]).parse(body_md)
    for token in tokens:
        if token.type == "fence" and token.map:
            m0, m1 = token.map
            f_start = starts[min(m0, max_idx)]
            f_end = starts[min(m1, max_idx)]
            inner_start = starts[min(m0 + 1, max_idx)]
            inner_end = f_end
            if m1 - 1 > m0:
                last_line_start = starts[min(m1 - 1, max_idx)]
                last_line = markdown[last_line_start:f_end].rstrip("\r\n")
                fence_char = token.markup[0] if token.markup else "`"
                fence_len = max(3, len(token.markup))
                if re.match(rf"^ {{0,3}}{re.escape(fence_char)}{{{fence_len},}}[ \t]*$", last_line):
                    inner_end = last_line_start
            if inner_start < inner_end:
                emit(inner_start, inner_end, "code_block")
            scan_cursor = max(scan_cursor, f_end, f_start)
            continue

        if token.type == "code_block" and token.map:
            m0, m1 = token.map
            cb_start = starts[min(m0, max_idx)]
            cb_end = starts[min(m1, max_idx)]
            emit(max(scan_cursor, cb_start), cb_end, "code_block")
            scan_cursor = max(scan_cursor, cb_end)
            continue

        if token.type == "inline" and token.children:
            if token.map:
                m0, m1 = token.map
                line_start = starts[min(m0, max_idx)]
                line_end = starts[min(m1, max_idx)]
            else:
                line_start = scan_cursor
                line_end = len(markdown)
            p = max(scan_cursor, line_start)
            limit = max(p, line_end)
            for child in token.children:
                ctype = child.type
                if ctype == "image":
                    found_img = _skip_image_syntax(markdown, p, limit)
                    if found_img is not None:
                        image_spans.append(found_img)
                        p = found_img[1]
                    continue
                if ctype == "link_open":
                    delim = "<" if child.markup == "autolink" else "["
                    idx = _find_unescaped(markdown, delim, p, limit)
                    if idx >= 0:
                        p = idx + 1
                    continue
                if ctype == "link_close":
                    if child.markup == "autolink":
                        idx = markdown.find(">", p, limit)
                        if idx >= 0:
                            p = idx + 1
                    else:
                        idx = _find_unescaped(markdown, "]", p, limit)
                        if idx >= 0:
                            p = _skip_link_destination_or_ref(markdown, idx + 1, limit)
                    continue
                if ctype == "code_inline":
                    found_code = _find_code_inline_span(markdown, child.markup, p, limit)
                    if found_code is not None:
                        inner_s, inner_e, after_e = found_code
                        emit(inner_s, inner_e, "code_inline")
                        p = after_e
                    continue
                if ctype == "html_inline":
                    idx = markdown.find(child.content, p, limit)
                    if idx >= 0:
                        p = idx + len(child.content)
                    continue
                if ctype in {"strong_open", "strong_close", "em_open", "em_close", "s_open", "s_close"}:
                    if child.markup:
                        idx = _find_unescaped(markdown, child.markup, p, limit)
                        if idx >= 0:
                            p = idx + len(child.markup)
                    continue
                if ctype in {"softbreak", "hardbreak"}:
                    nl = markdown.find("\n", p, limit)
                    if nl >= 0:
                        if ctype == "softbreak":
                            emit(nl, nl + 1, "text")
                        p = nl + 1
                    continue
                if ctype == "text" and child.content:
                    idx = markdown.find(child.content, p, limit)
                    if idx >= 0:
                        end = idx + len(child.content)
                        emit(idx, end, "text")
                        p = end
                    else:
                        adv = _advance_escaped_literal(markdown, child.content, p, limit)
                        if adv is not None:
                            p = adv
            scan_cursor = max(scan_cursor, p)

    return spans, image_spans


def locate_in_spans(
    markdown: str,
    text: str,
    spans: list[tuple[int, int, str]],
    cursor: int,
    allowed_kinds: frozenset[str],
    state: list[int] | None = None,
) -> tuple[int, int] | None:
    """Locate text strictly inside an allowed body span at or after cursor."""
    if not text:
        return None
    idx = state[0] if state is not None else 0
    n = len(spans)
    while idx < n and spans[idx][1] <= cursor:
        idx += 1
    if state is not None:
        state[0] = idx
    while idx < n:
        s_start, s_end, kind = spans[idx]
        if kind in allowed_kinds:
            search_from = cursor if cursor > s_start else s_start
            if s_end - search_from >= len(text):
                found = markdown.find(text, search_from, s_end)
                if found >= 0:
                    return found, found + len(text)
        idx += 1
    return None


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
    spans, image_spans = body_text_spans(markdown)
    span_state = [0]
    img_idx = 0
    cursor = body_offset
    unique = {(m["start"], m["end"], m["mark"]["type"], m["mark"].get("attrs", {}).get("color")): m for m in preserved}
    intervals = sorted(unique.values(), key=lambda m: (m["start"], m["end"]))
    interval_index, active = 0, []

    def restore(node, in_code_block: bool = False):
        nonlocal cursor, interval_index, active, img_idx
        if node.get("type") == "frontmatter":
            return
        next_code_block = in_code_block or node.get("type") == "codeBlock"
        children = []
        for child in node.get("content", []):
            if child.get("type") == "image":
                if img_idx < len(image_spans):
                    cursor = max(cursor, image_spans[img_idx][1])
                    img_idx += 1
                children.append(child)
                continue
            if child.get("type") != "text":
                restore(child, next_code_block)
                children.append(child)
                continue
            text = child["text"]
            has_code_mark = any(m.get("type") == "code" for m in child.get("marks", []))
            allowed = (
                frozenset({"code_block"})
                if next_code_block
                else (frozenset({"code_inline"}) if has_code_mark else frozenset({"text"}))
            )
            loc = locate_in_spans(markdown, text, spans, cursor, allowed, span_state)
            if loc is None:
                children.append(child)
                continue
            start, end = loc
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
