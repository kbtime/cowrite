"""Rebuild a loadable editor tree and restore only proven unchanged mark ranges."""

import copy
import re

from markdown_it import MarkdownIt


def parse(markdown: str, preserved: list[dict]) -> dict:
    root = {"type": "doc", "content": []}
    stack = [root]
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

    for token in MarkdownIt("commonmark").enable(["table", "strikethrough"]).parse(markdown):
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
    cursor = 0
    unique = {(m["start"], m["end"], m["mark"]["type"], m["mark"].get("attrs", {}).get("color")): m for m in preserved}
    intervals = sorted(unique.values(), key=lambda m: (m["start"], m["end"]))
    interval_index, active = 0, []

    def restore(node):
        nonlocal cursor, interval_index, active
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
