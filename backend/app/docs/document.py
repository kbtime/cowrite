"""Bounded text diffs, exact anchor mapping and structured review marks."""

import copy
import difflib
import re
from html import escape

COLORS = {"#ffe0db": "red", "#ffef9f": "yellow", "#ccf1dd": "green"}
MARKS = {"bold", "italic", "underline", "wavyUnderline", "strike"}
_FINE_CHAR_LIMIT = 2000
_FINE_AREA_LIMIT = 400_000
_FINE_BUDGET_CHARS = 60_000
_SENTENCE_RE = re.compile(r"[^，。！？；,.!?;:\n]+[，。！？；,.!?;:\n]*|.")


def _trim_common(before: str, after: str) -> tuple[int, int]:
    limit = min(len(before), len(after))
    prefix = 0
    while prefix < limit and before[prefix] == after[prefix]:
        prefix += 1
    suffix = 0
    rem = limit - prefix
    b_len = len(before)
    a_len = len(after)
    while suffix < rem and before[b_len - 1 - suffix] == after[a_len - 1 - suffix]:
        suffix += 1
    return prefix, suffix


def _merge_opcodes(ops: list[tuple[str, int, int, int, int]]) -> list[tuple[str, int, int, int, int]]:
    merged: list[tuple[str, int, int, int, int]] = []
    for tag, i1, i2, j1, j2 in ops:
        if i1 == i2 and j1 == j2:
            continue
        if merged and merged[-1][2] == i1 and merged[-1][4] == j1:
            pt, pi1, _, pj1, _ = merged[-1]
            if pt == tag:
                merged[-1] = (pt, pi1, i2, pj1, j2)
                continue
            if pt != "equal" and tag != "equal":
                merged[-1] = ("replace", pi1, i2, pj1, j2)
                continue
        merged.append((tag, i1, i2, j1, j2))
    return merged


def _is_similar_line(a: str, b: str) -> bool:
    if not a or not b:
        return False
    p, s = _trim_common(a, b)
    shared = p + s
    return shared >= 32 or shared * 4 >= min(len(a), len(b))


def _refine_line_hunk(
    a_lines: list[str],
    b_lines: list[str],
    a_off: int,
    b_off: int,
    budget: list[int],
) -> list[tuple[str, int, int, int, int]]:
    if len(a_lines) == 1 and len(b_lines) == 1:
        return _fine_diff(a_lines[0], b_lines[0], a_off, b_off, budget)
    if len(a_lines) == len(b_lines) and len(a_lines) > 1:
        out: list[tuple[str, int, int, int, int]] = []
        ac, bc = a_off, b_off
        for al, bl in zip(a_lines, b_lines, strict=True):
            out.extend(_fine_diff(al, bl, ac, bc, budget))
            ac += len(al)
            bc += len(bl)
        return out
    a_total = sum(len(x) for x in a_lines)
    b_total = sum(len(x) for x in b_lines)
    if max(a_total, b_total) <= _FINE_CHAR_LIMIT:
        return _fine_diff("".join(a_lines), "".join(b_lines), a_off, b_off, budget)
    a_start, a_end = 0, len(a_lines)
    b_start, b_end = 0, len(b_lines)
    head_ops: list[tuple[str, int, int, int, int]] = []
    ac, bc = a_off, b_off
    while a_start < a_end and b_start < b_end and _is_similar_line(a_lines[a_start], b_lines[b_start]):
        al, bl = a_lines[a_start], b_lines[b_start]
        head_ops.extend(_fine_diff(al, bl, ac, bc, budget))
        ac += len(al)
        bc += len(bl)
        a_start += 1
        b_start += 1
    tail_pairs: list[tuple[str, str]] = []
    while a_start < a_end and b_start < b_end and _is_similar_line(a_lines[a_end - 1], b_lines[b_end - 1]):
        tail_pairs.append((a_lines[a_end - 1], b_lines[b_end - 1]))
        a_end -= 1
        b_end -= 1
    tail_pairs.reverse()
    mid_a = "".join(a_lines[a_start:a_end])
    mid_b = "".join(b_lines[b_start:b_end])
    mid_ops: list[tuple[str, int, int, int, int]] = []
    if mid_a and mid_b:
        mid_ops.extend(_fine_diff(mid_a, mid_b, ac, bc, budget))
    elif mid_a:
        mid_ops.append(("delete", ac, ac + len(mid_a), bc, bc))
    elif mid_b:
        mid_ops.append(("insert", ac, ac, bc, bc + len(mid_b)))
    ac += len(mid_a)
    bc += len(mid_b)
    tail_ops: list[tuple[str, int, int, int, int]] = []
    for al, bl in tail_pairs:
        tail_ops.extend(_fine_diff(al, bl, ac, bc, budget))
        ac += len(al)
        bc += len(bl)
    return head_ops + mid_ops + tail_ops


def _seq_units(
    a_units: list[str],
    b_units: list[str],
    a_off: int,
    b_off: int,
    refine_fn=None,
    refine_hunk_fn=None,
) -> list[tuple[str, int, int, int, int]]:
    a_pos = [a_off]
    for u in a_units:
        a_pos.append(a_pos[-1] + len(u))
    b_pos = [b_off]
    for u in b_units:
        b_pos.append(b_pos[-1] + len(u))
    autojunk = max(len(a_units), len(b_units)) > 2000
    sm = difflib.SequenceMatcher(None, a_units, b_units, autojunk=autojunk)
    out: list[tuple[str, int, int, int, int]] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        ai1, ai2 = a_pos[i1], a_pos[i2]
        bj1, bj2 = b_pos[j1], b_pos[j2]
        if tag == "replace" and refine_hunk_fn is not None:
            out.extend(refine_hunk_fn(a_units[i1:i2], b_units[j1:j2], ai1, bj1))
        elif tag == "replace" and refine_fn is not None:
            out.extend(refine_fn("".join(a_units[i1:i2]), "".join(b_units[j1:j2]), ai1, bj1))
        else:
            out.append((tag, ai1, ai2, bj1, bj2))
    return out


def _fine_diff(
    a: str,
    b: str,
    a_off: int,
    b_off: int,
    budget: list[int],
) -> list[tuple[str, int, int, int, int]]:
    if a == b:
        return [("equal", a_off, a_off + len(a), b_off, b_off + len(b))] if a else []
    prefix, suffix = _trim_common(a, b)
    a_end, b_end = len(a) - suffix, len(b) - suffix
    core_a, core_b = a[prefix:a_end], b[prefix:b_end]
    out: list[tuple[str, int, int, int, int]] = []
    if prefix:
        out.append(("equal", a_off, a_off + prefix, b_off, b_off + prefix))
    if not core_a:
        out.append(("insert", a_off + prefix, a_off + prefix, b_off + prefix, b_off + b_end))
    elif not core_b:
        out.append(("delete", a_off + prefix, a_off + a_end, b_off + prefix, b_off + prefix))
    elif (
        max(len(core_a), len(core_b)) <= _FINE_CHAR_LIMIT
        and len(core_a) * len(core_b) <= _FINE_AREA_LIMIT
        and budget[0] >= max(len(core_a), len(core_b))
    ):
        budget[0] -= max(len(core_a), len(core_b))
        sm = difflib.SequenceMatcher(None, core_a, core_b, autojunk=False)
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            out.append((tag, a_off + prefix + i1, a_off + prefix + i2, b_off + prefix + j1, b_off + prefix + j2))
    elif budget[0] > 0:
        sa = _SENTENCE_RE.findall(core_a)
        sb = _SENTENCE_RE.findall(core_b)
        if len(sa) > 1 and len(sb) > 1 and max(len(sa), len(sb)) <= 2000:

            def refine_sentence(xa: str, xb: str, xo: int, yo: int):
                p2, s2 = _trim_common(xa, xb)
                ca, cb = xa[p2 : len(xa) - s2], xb[p2 : len(xb) - s2]
                res: list[tuple[str, int, int, int, int]] = []
                if p2:
                    res.append(("equal", xo, xo + p2, yo, yo + p2))
                if not ca:
                    res.append(("insert", xo + p2, xo + p2, yo + p2, yo + len(xb) - s2))
                elif not cb:
                    res.append(("delete", xo + p2, xo + len(xa) - s2, yo + p2, yo + p2))
                elif (
                    max(len(ca), len(cb)) <= _FINE_CHAR_LIMIT
                    and len(ca) * len(cb) <= _FINE_AREA_LIMIT
                    and budget[0] >= max(len(ca), len(cb))
                ):
                    budget[0] -= max(len(ca), len(cb))
                    for t, i1, i2, j1, j2 in difflib.SequenceMatcher(None, ca, cb, autojunk=False).get_opcodes():
                        res.append((t, xo + p2 + i1, xo + p2 + i2, yo + p2 + j1, yo + p2 + j2))
                else:
                    res.append(("replace", xo + p2, xo + len(xa) - s2, yo + p2, yo + len(xb) - s2))
                if s2:
                    res.append(("equal", xo + len(xa) - s2, xo + len(xa), yo + len(xb) - s2, yo + len(xb)))
                return res

            out.extend(_seq_units(sa, sb, a_off + prefix, b_off + prefix, refine_fn=refine_sentence))
        else:
            out.append(("replace", a_off + prefix, a_off + a_end, b_off + prefix, b_off + b_end))
    else:
        out.append(("replace", a_off + prefix, a_off + a_end, b_off + prefix, b_off + b_end))
    if suffix:
        out.append(("equal", a_off + a_end, a_off + len(a), b_off + b_end, b_off + len(b)))
    return out


def opcodes(before: str, after: str) -> list[tuple[str, int, int, int, int]]:
    """Two-level hierarchical diff with O(N) common prefix/suffix trim and fine-diff budget."""
    if before == after:
        return [("equal", 0, len(before), 0, len(after))] if before else []
    prefix, suffix = _trim_common(before, after)
    b_end, a_end = len(before) - suffix, len(after) - suffix
    b_mid, a_mid = before[prefix:b_end], after[prefix:a_end]
    out: list[tuple[str, int, int, int, int]] = []
    if prefix:
        out.append(("equal", 0, prefix, 0, prefix))
    budget = [_FINE_BUDGET_CHARS]
    if not b_mid:
        out.append(("insert", prefix, prefix, prefix, a_end))
    elif not a_mid:
        out.append(("delete", prefix, b_end, prefix, prefix))
    elif max(len(b_mid), len(a_mid)) <= _FINE_CHAR_LIMIT and len(b_mid) * len(a_mid) <= _FINE_AREA_LIMIT:
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, b_mid, a_mid, autojunk=False).get_opcodes():
            out.append((tag, prefix + i1, prefix + i2, prefix + j1, prefix + j2))
    else:
        b_lines = b_mid.splitlines(keepends=True)
        a_lines = a_mid.splitlines(keepends=True)
        if len(b_lines) > 1 or len(a_lines) > 1:
            out.extend(
                _seq_units(
                    b_lines,
                    a_lines,
                    prefix,
                    prefix,
                    refine_hunk_fn=lambda xa, xb, xo, yo: _refine_line_hunk(xa, xb, xo, yo, budget),
                )
            )
        else:
            out.extend(_fine_diff(b_mid, a_mid, prefix, prefix, budget))
    if suffix:
        out.append(("equal", b_end, len(before), a_end, len(after)))
    return _merge_opcodes(out)


def manual_diffs(before: str, after: str) -> list[dict]:
    diffs: list[dict] = []
    paragraph = 1
    prev_nl = False
    cursor = 0
    for tag, i1, i2, j1, j2 in opcodes(before, after):
        if j1 > cursor:
            for ch in after[cursor:j1]:
                if ch == "\r":
                    continue
                if ch == "\n":
                    if prev_nl:
                        paragraph += 1
                        prev_nl = False
                    else:
                        prev_nl = True
                else:
                    prev_nl = False
            cursor = j1
        if tag != "equal":
            diffs.append(
                {
                    "id": f"{i1}:{i2}:{j1}:{j2}",
                    "before": before[i1:i2],
                    "after": after[j1:j2],
                    "base_start": i1,
                    "base_end": i2,
                    "start": j1,
                    "end": j2,
                    "paragraph": paragraph,
                }
            )
    return diffs


def mapped_range(start: int, end: int, codes) -> tuple[int, int] | None:
    for tag, i1, i2, j1, _j2 in codes:
        if tag == "equal" and i1 <= start <= end <= i2:
            return j1 + start - i1, j1 + end - i1
    return None


def semantic_marks(tree: dict | None, markdown: str) -> list[dict]:
    from app.docs.markdown_json import extract_frontmatter

    fm, _ = extract_frontmatter(markdown)
    result: list[dict] = []
    cursor = int(fm["end_offset"]) if fm is not None else 0
    paragraph = 0

    def walk(node):
        nonlocal cursor, paragraph
        if node.get("type") == "frontmatter":
            return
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
    from app.docs.markdown_json import extract_frontmatter, parse

    fm, _ = extract_frontmatter(old)
    fm_end = int(fm["end_offset"]) if fm is not None else 0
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
    cursor = fm_end
    found = False

    def walk(node):
        nonlocal cursor, found
        if node.get("type") == "frontmatter":
            return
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
        start >= fm_end
        and found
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
