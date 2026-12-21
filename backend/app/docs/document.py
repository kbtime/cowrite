"""Bounded text diffs, exact anchor mapping and structured review marks."""

import copy
import difflib
import re
from html import escape

COLORS = {"#ffe0db": "red", "#ffef9f": "yellow", "#ccf1dd": "green"}
MARKS = {"bold", "italic", "underline", "wavyUnderline", "strike"}


def opcodes(before: str, after: str):
    # Bound expensive character matching for multi-megabyte documents. A large
    # replacement stays a single diff; anchors inside it become reference-only.
    if max(len(before), len(after)) <= 16000:
        return difflib.SequenceMatcher(None, before, after, autojunk=False).get_opcodes()
    prefix = 0
    stop = min(len(before), len(after))
    while prefix < stop and before[prefix] == after[prefix]:
        prefix += 1
    suffix = 0
    while suffix < stop - prefix and before[-suffix - 1] == after[-suffix - 1]:
        suffix += 1
    return [
        ("equal", 0, prefix, 0, prefix),
        ("replace", prefix, len(before) - suffix, prefix, len(after) - suffix),
        ("equal", len(before) - suffix, len(before), len(after) - suffix, len(after)),
    ]


def manual_diffs(before: str, after: str) -> list[dict]:
    return [
        {
            "id": f"{i1}:{i2}:{j1}:{j2}",
            "before": before[i1:i2],
            "after": after[j1:j2],
            "base_start": i1,
            "base_end": i2,
            "start": j1,
            "end": j2,
            "paragraph": after[:j1].count("\n\n") + 1,
        }
        for tag, i1, i2, j1, j2 in opcodes(before, after)
        if tag != "equal"
    ]


def mapped_range(start: int, end: int, codes) -> tuple[int, int] | None:
    for tag, i1, i2, j1, _j2 in codes:
        if tag == "equal" and i1 <= start <= end <= i2:
            return j1 + start - i1, j1 + end - i1
    return None


def semantic_marks(tree: dict | None, markdown: str) -> list[dict]:
    result: list[dict] = []
    cursor = 0
    paragraph = 0

    def walk(node):
        nonlocal cursor, paragraph
        if node.get("type") in {"paragraph", "heading", "codeBlock"}:
            paragraph += 1
        text = node.get("text", "")
        if isinstance(text, str) and text:
            found = markdown.find(text, cursor)
            start = found if found >= 0 else None
            if start is not None:
                cursor = start + len(text)
            for mark in node.get("marks", []):
                kind = mark.get("type")
                if kind == "highlight":
                    kind = COLORS.get(str(mark.get("attrs", {}).get("color", "")).lower())
                if kind in MARKS | {"red", "yellow", "green"}:
                    result.append(
                        {
                            "type": kind,
                            "text": text,
                            "paragraph": paragraph,
                            "start": start,
                            "end": start + len(text) if start is not None else None,
                            "context_before": markdown[max(0, start - 60) : start] if start is not None else "",
                            "context_after": markdown[cursor : cursor + 60] if start is not None else "",
                        }
                    )
        for child in node.get("content", []):
            walk(child)

    if tree:
        walk(tree)
    return result


def replace_json(tree: dict | None, old: str, start: int, end: int, replacement: str) -> dict | None:
    """Replace a plain leaf once, or parse structure and restore unchanged marks.

    Empty text nodes never reach ProseMirror, and structural proposals preserve
    review semantics in storage before any client reloads the document.
    """
    from app.docs.markdown_json import parse

    new = old[:start] + replacement + old[end:]
    unchanged = [
        (start + left, start + right, new_left - left)
        for tag, left, right, new_left, _ in opcodes(old[start:end], replacement)
        if tag == "equal"
    ]
    preserved = []
    for item in semantic_marks(tree, old):
        left, right = item["start"], item["end"]
        if left is None:
            continue
        kind = item["type"]
        mark = (
            {"type": kind}
            if kind in MARKS
            else {"type": "highlight", "attrs": {"color": next(c for c, k in COLORS.items() if k == kind)}}
        )
        segments = [(0, start, 0), (end, len(old), len(replacement) - (end - start))]
        # Review-only styles are absent from Markdown. Keep exact unchanged
        # spans even inside a full-document proposal; standard formatting in
        # that replacement must follow the new Markdown instead.
        if kind not in {"bold", "italic", "strike"}:
            segments += unchanged
        for a, b, shift in segments:
            a, b = max(left, a), min(right, b)
            if a < b:
                preserved.append({"start": a + shift, "end": b + shift, "mark": mark})
    if not tree:
        return parse(new, preserved)
    result = copy.deepcopy(tree)
    cursor = 0
    found = False

    def walk(node):
        nonlocal cursor, found
        text = node.get("text", "")
        if text:
            pos = old.find(text, cursor)
            if pos >= 0:
                cursor = pos + len(text)
                if not found and pos <= start <= end <= cursor:
                    node["text"] = text[: start - pos] + replacement + text[end - pos :]
                    found = True
        for child in node.get("content", []):
            walk(child)
        if "content" in node:
            node["content"] = [child for child in node["content"] if child.get("type") != "text" or child.get("text")]

    walk(result)
    if (
        found
        and not re.search(r"[\n*_~#`|\[<\\]", replacement)
        and (replacement or not re.search(r"[*_~]", old[max(0, start - 2) : end + 2]))
    ):
        return result
    return parse(new, preserved)


def remap_json(tree: dict | None, old: str, new: str) -> dict:
    """Apply exact changed ranges right-to-left, retaining unchanged review marks."""
    current = old
    for tag, left, right, start, end in reversed(opcodes(old, new)):
        if tag != "equal":
            tree = replace_json(tree, current, left, right, new[start:end])
            current = current[:left] + new[start:end] + current[right:]
    if tree is None:
        from app.docs.markdown_json import parse

        tree = parse(new, [])
    return tree


def export_markdown(content: str, tree: dict | None, keep: bool) -> str:
    # Review wrappers only; bold/italic/strike Markdown remains intact.
    if not keep:
        content = re.sub(r"</?(?:span|mark|u)\b[^>]*>", "", content, flags=re.I)
    else:
        groups: dict[tuple[int, int], list[str]] = {}
        for mark in semantic_marks(tree, content):
            if mark["start"] is not None and mark["type"] in {"red", "yellow", "green", "underline", "wavyUnderline"}:
                groups.setdefault((mark["start"], mark["end"]), []).append(mark["type"])
        for (start, end), kinds in sorted(groups.items(), reverse=True):
            styles = []
            for color, kind in COLORS.items():
                if kind in kinds:
                    styles.append(f"background-color:{color}")
            if "underline" in kinds:
                styles.append("text-decoration:underline")
            if "wavyUnderline" in kinds:
                styles.append("text-decoration:underline wavy #ad3434")
            content = (
                content[:start]
                + f'<span style="{escape(";".join(styles), quote=True)}">'
                + content[start:end]
                + "</span>"
                + content[end:]
            )
    return re.sub(r"<!--\s*cowrite[\s\S]*?-->", "", content)
