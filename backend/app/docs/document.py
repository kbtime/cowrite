"""Bounded text diffs, exact anchor mapping and structured review marks."""

import copy
import difflib
import re
from bisect import bisect_left
from html import escape

COLORS = {"#ffe0db": "red", "#ffef9f": "yellow", "#ccf1dd": "green"}
MARKS = {"bold", "italic", "underline", "wavyUnderline", "strike"}
_FINE_CHAR_LIMIT = 2000
_FINE_AREA_LIMIT = 400_000
_FINE_BUDGET_CHARS = 60_000
_SENTENCE_RE = re.compile(r"[^，。！？；,.!?;:\n]+[，。！？；,.!?;:\n]*|\n+|[\s\S]")
_LINE_GROUP_RE = re.compile(r"[^\r\n]*(?:\r\n|\n|\r)+|[^\r\n]+")
_INLINE_MARKDOWN_SYNTAX_RE = re.compile(r"[\n*_~#`|\[<\\&]")
_COWRITE_COMMENT_RE = re.compile(r"<!--\s*cowrite[\s\S]*?-->")
_REVIEW_TAG_RE = re.compile(r'<(/?)(span|mark|u)(?=[\s>/])((?:"[^"]*"|\'[^\']*\'|[^>"\'])*)>', re.IGNORECASE)
_HTML_ATTR_RE = re.compile(r"""([A-Za-z_:][A-Za-z0-9_.:-]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?""")
_REVIEW_STYLE_PROPS = frozenset(
    {
        "color",
        "background",
        "background-color",
        "text-decoration",
        "text-decoration-color",
        "text-decoration-style",
        "text-decoration-line",
    }
)
_REVIEW_BG_VALUES = frozenset(
    {
        "#ffe0db",
        "#ffef9f",
        "#ccf1dd",
        "rgb(255,224,219)",
        "rgb(255,239,159)",
        "rgb(204,241,221)",
    }
)
_REVIEW_COLOR_VALUES = frozenset({"red", "#ad3434", "#dc2626", "rgb(173,52,52)", "rgb(220,38,38)"})
_REVIEW_DECO_COLOR_VALUES = frozenset({"#ad3434", "rgb(173,52,52)"})
_REVIEW_DECO_LINE_VALUES = frozenset({"underline"})
_REVIEW_DECO_STYLE_VALUES = frozenset({"wavy", "solid"})
_REVIEW_CLASS_TOKENS = frozenset({"co-wavy", "co-anchor", "co-mark"})
_COLOR_BY_KIND = {kind: color for color, kind in COLORS.items()}
_INLINE_TEXT_KINDS = frozenset({"text"})
_INLINE_CODE_KINDS = frozenset({"code_inline"})
_CODE_BLOCK_KINDS = frozenset({"code_block"})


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
        if (
            len(sa) > 1
            and len(sb) > 1
            and max(len(sa), len(sb)) <= 2000
            and "".join(sa) == core_a
            and "".join(sb) == core_b
        ):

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
        b_lines = _LINE_GROUP_RE.findall(b_mid)
        a_lines = _LINE_GROUP_RE.findall(a_mid)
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
    merged = _merge_opcodes(out)
    cur_b = 0
    cur_a = 0
    for tag, i1, i2, j1, j2 in merged:
        if i1 != cur_b or j1 != cur_a or (tag == "equal" and before[i1:i2] != after[j1:j2]):
            return [("replace", 0, len(before), 0, len(after))]
        cur_b, cur_a = i2, j2
    if cur_b != len(before) or cur_a != len(after):
        return [("replace", 0, len(before), 0, len(after))]
    return merged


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


def _allowed_kinds_for_leaf(node: dict, in_code_block: bool) -> frozenset[str]:
    if in_code_block:
        return _CODE_BLOCK_KINDS
    if any(m.get("type") == "code" for m in node.get("marks", [])):
        return _INLINE_CODE_KINDS
    return _INLINE_TEXT_KINDS


def semantic_marks(tree: dict | None, markdown: str) -> list[dict]:
    from app.docs.markdown_json import (
        block_has_body_nodes,
        body_block_spans,
        extract_frontmatter,
        locate_in_runs,
        resolve_tree_blocks,
        should_skip_html_tag_leaf,
        skip_pending_softbreak,
    )

    fm, _ = extract_frontmatter(markdown)
    result: list[dict] = []
    if not tree:
        return result
    all_blocks, _flat_spans, _image_spans = body_block_spans(markdown)
    resolved = resolve_tree_blocks(tree, all_blocks)
    blocks, filter_body = resolved if resolved is not None else ([], False)
    block_idx = 0
    cursor = int(fm["end_offset"]) if fm is not None else 0
    paragraph = 0

    def walk(
        node,
        in_code_block: bool = False,
        cur_block: dict | None = None,
        cur_state: list[int] | None = None,
        cur_img_box: list[int] | None = None,
        cur_failed: list[bool] | None = None,
    ):
        nonlocal cursor, paragraph, block_idx
        ntype = node.get("type")
        if ntype == "frontmatter":
            return
        if ntype == "image":
            if cur_block is not None and cur_img_box is not None and cur_failed is not None:
                blk_imgs = cur_block["image_spans"]
                if not cur_block["unprovable"] and cur_img_box[0] < len(blk_imgs):
                    cursor = max(cursor, blk_imgs[cur_img_box[0]][1])
                    cur_img_box[0] += 1
                else:
                    cur_failed[0] = True
            return
        if ntype == "hardBreak":
            if cur_block is not None and cur_state is not None and not cur_block["unprovable"]:
                skip_pending_softbreak(cur_block["runs"], cur_state)
            return
        next_code_block = in_code_block or ntype == "codeBlock"
        is_textblock = ntype in {"paragraph", "heading", "codeBlock"}
        block_result_start = len(result) if is_textblock else -1
        paired_block = False
        if is_textblock:
            paragraph += 1
            if resolved is not None and (not filter_body or block_has_body_nodes(node)) and block_idx < len(blocks):
                cur_block = blocks[block_idx]
                cur_state = [0, 0]
                cur_img_box = [0]
                cur_failed = [False]
                cursor = max(cursor, cur_block["start"])
                block_idx += 1
                paired_block = True
            else:
                cur_block = None
                cur_state = None
                cur_img_box = None
                cur_failed = None
        text = node.get("text", "")
        if isinstance(text, str) and text:
            allowed = _allowed_kinds_for_leaf(node, next_code_block)
            skip_html = (
                cur_block is not None
                and cur_state is not None
                and not cur_block["unprovable"]
                and should_skip_html_tag_leaf(text, cur_block["runs"], cur_state, allowed)
            )
            start: int | None = None
            end: int | None = None
            if (
                not skip_html
                and cur_block is not None
                and cur_state is not None
                and cur_failed is not None
                and not cur_block["unprovable"]
                and not cur_failed[0]
            ):
                matched, provable = locate_in_runs(cur_block["runs"], text, cursor, allowed, cur_state)
                if not matched:
                    cur_failed[0] = True
                elif provable is not None:
                    start, end, _pieces = provable
                    cursor = end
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
                            "end": end,
                            "context_before": markdown[max(0, start - 60) : start] if start is not None else "",
                            "context_after": markdown[end : end + 60] if end is not None else "",
                        }
                    )
        for child in node.get("content", []):
            walk(child, next_code_block, cur_block, cur_state, cur_img_box, cur_failed)
        if paired_block and cur_block is not None and cur_state is not None and cur_failed is not None:
            if cur_failed[0] or cur_state[0] != len(cur_block["runs"]) or cur_state[1] != 0:
                for idx in range(block_result_start, len(result)):
                    result[idx]["start"] = None
                    result[idx]["end"] = None
                    result[idx]["context_before"] = ""
                    result[idx]["context_after"] = ""

    walk(tree)
    return result


def _mark_from_kind(kind: str) -> dict:
    return {"type": kind} if kind in MARKS else {"type": "highlight", "attrs": {"color": _COLOR_BY_KIND[kind]}}


def _clip_interval_against_atomics(a: int, b: int, atomics: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Drop partial overlaps with atomic HTML entities or backslash escapes."""
    if a >= b:
        return []
    if not atomics:
        return [(a, b)]
    idx = bisect_left(atomics, (a, 0))
    if idx > 0 and atomics[idx - 1][1] > a:
        idx -= 1
    out: list[tuple[int, int]] = []
    cur = a
    n = len(atomics)
    while idx < n and atomics[idx][0] < b:
        as_, ae = atomics[idx]
        if a <= as_ and ae <= b:
            idx += 1
            continue
        if cur < as_:
            out.append((cur, as_))
        if ae > cur:
            cur = ae
        if cur >= b:
            return out
        idx += 1
    if cur < b:
        out.append((cur, b))
    return out


def _append_preserved_mark(
    preserved: list[dict],
    a: int,
    b: int,
    shift: int,
    mark: dict,
    old_atomics: list[tuple[int, int]],
    new_atomics: list[tuple[int, int]],
) -> None:
    for ca, cb in _clip_interval_against_atomics(a, b, old_atomics):
        for ta, tb in _clip_interval_against_atomics(ca + shift, cb + shift, new_atomics):
            preserved.append({"start": ta, "end": tb, "mark": mark})


def _change_touches_entity_or_escape(old: str, new: str, i1: int, i2: int, j1: int, j2: int) -> bool:
    """Return True when a change sits within entity/escape range in either old or new text."""
    pad = 36
    old_win = old[max(0, i1 - pad) : min(len(old), i2 + pad)]
    if "&" in old_win or "\\" in old_win:
        return True
    new_win = new[max(0, j1 - pad) : min(len(new), j2 + pad)]
    return "&" in new_win or "\\" in new_win


def replace_json(tree: dict | None, old: str, start: int, end: int, replacement: str) -> dict | None:
    """Replace a plain leaf once, or parse structure and restore unchanged marks.

    Empty text nodes never reach ProseMirror, and structural proposals preserve
    review semantics in storage before any client reloads the document.
    """
    from app.docs.markdown_json import (
        atomic_raw_ranges,
        block_has_body_nodes,
        body_block_spans,
        extract_frontmatter,
        locate_in_runs,
        parse,
        resolve_tree_blocks,
        should_skip_html_tag_leaf,
        skip_pending_softbreak,
    )

    fm, _ = extract_frontmatter(old)
    fm_end = int(fm["end_offset"]) if fm is not None else 0
    new = old[:start] + replacement + old[end:]
    unchanged = [
        (start + left, start + right, new_left - left)
        for tag, left, right, new_left, _ in opcodes(old[start:end], replacement)
        if tag == "equal"
    ]
    old_blocks_cache: list[dict] | None = None
    old_atomics: list[tuple[int, int]] = []
    if "&" in old or "\\" in old:
        old_blocks_cache, _flat, _imgs = body_block_spans(old)
        old_atomics = atomic_raw_ranges(old_blocks_cache)
    raw_candidates: list[tuple[int, int, int, dict]] = []
    for item in semantic_marks(tree, old):
        left, right = item["start"], item["end"]
        if left is None:
            continue
        kind = item["type"]
        mark = _mark_from_kind(kind)
        segments = [(0, start, 0), (end, len(old), len(replacement) - (end - start))]
        # Review-only styles are absent from Markdown. Keep exact unchanged
        # spans even inside a full-document proposal; standard formatting in
        # that replacement must follow the new Markdown instead.
        if kind not in {"bold", "italic", "strike"}:
            segments += unchanged
        for a, b, shift in segments:
            a, b = max(left, a), min(right, b)
            if a < b:
                raw_candidates.append((a, b, shift, mark))
    new_atomics: list[tuple[int, int]] = []
    if raw_candidates and ("&" in new or "\\" in new):
        new_blocks, _nf, _ni = body_block_spans(new)
        new_atomics = atomic_raw_ranges(new_blocks)
    preserved = []
    for a, b, shift, mark in raw_candidates:
        _append_preserved_mark(preserved, a, b, shift, mark, old_atomics, new_atomics)
    if not tree:
        return parse(new, preserved)
    can_fast = (
        start >= fm_end
        and not _INLINE_MARKDOWN_SYNTAX_RE.search(replacement)
        and (bool(replacement) or not re.search(r"[*_~]", old[max(0, start - 2) : end + 2]))
        and not _change_touches_entity_or_escape(old, new, start, end, start, start + len(replacement))
    )
    if can_fast:
        if old_blocks_cache is None:
            old_blocks_cache, _flat_spans, _image_spans = body_block_spans(old)
        all_blocks = old_blocks_cache
        resolved = resolve_tree_blocks(tree, all_blocks)
        if resolved is not None:
            blocks, filter_body = resolved
            block_idx = 0
            result = copy.deepcopy(tree)
            cursor = fm_end
            found = False

            def walk(
                node,
                in_code_block: bool = False,
                cur_block: dict | None = None,
                cur_state: list[int] | None = None,
                cur_img_box: list[int] | None = None,
                cur_failed: list[bool] | None = None,
            ):
                nonlocal cursor, found, block_idx
                ntype = node.get("type")
                if ntype == "frontmatter":
                    return
                if ntype == "image":
                    if cur_block is not None and cur_img_box is not None and cur_failed is not None:
                        blk_imgs = cur_block["image_spans"]
                        if not cur_block["unprovable"] and cur_img_box[0] < len(blk_imgs):
                            cursor = max(cursor, blk_imgs[cur_img_box[0]][1])
                            cur_img_box[0] += 1
                        else:
                            cur_failed[0] = True
                    return
                if ntype == "hardBreak":
                    if cur_block is not None and cur_state is not None and not cur_block["unprovable"]:
                        skip_pending_softbreak(cur_block["runs"], cur_state)
                    return
                next_code_block = in_code_block or ntype == "codeBlock"
                if ntype in {"paragraph", "heading", "codeBlock"}:
                    if (not filter_body or block_has_body_nodes(node)) and block_idx < len(blocks):
                        cur_block = blocks[block_idx]
                        cur_state = [0, 0]
                        cur_img_box = [0]
                        cur_failed = [False]
                        cursor = max(cursor, cur_block["start"])
                        block_idx += 1
                    else:
                        cur_block = None
                        cur_state = None
                        cur_img_box = None
                        cur_failed = None
                text = node.get("text", "")
                if text and cur_block is not None and cur_state is not None and cur_failed is not None:
                    allowed = _allowed_kinds_for_leaf(node, next_code_block)
                    if (
                        not cur_block["unprovable"]
                        and not cur_failed[0]
                        and not should_skip_html_tag_leaf(text, cur_block["runs"], cur_state, allowed)
                    ):
                        matched, provable = locate_in_runs(cur_block["runs"], text, cursor, allowed, cur_state)
                        if not matched:
                            cur_failed[0] = True
                        elif provable is not None:
                            pos, leaf_end, _pieces = provable
                            cursor = leaf_end
                            if not found and leaf_end - pos == len(text) and pos <= start <= end <= leaf_end:
                                node["text"] = text[: start - pos] + replacement + text[end - pos :]
                                found = True
                for child in node.get("content", []):
                    walk(child, next_code_block, cur_block, cur_state, cur_img_box, cur_failed)
                if "content" in node:
                    node["content"] = [
                        child for child in node["content"] if child.get("type") != "text" or child.get("text")
                    ]

            walk(result)
            if found:
                return result
    return parse(new, preserved)


def remap_json(tree: dict | None, old: str, new: str) -> dict:
    """Single-pass O(N) tree remap for multi-point edits, retaining unchanged review marks."""
    from app.docs.markdown_json import (
        atomic_raw_ranges,
        block_has_body_nodes,
        body_block_spans,
        extract_frontmatter,
        locate_in_runs,
        parse,
        resolve_tree_blocks,
        should_skip_html_tag_leaf,
        skip_pending_softbreak,
    )

    if old == new:
        return copy.deepcopy(tree) if tree is not None else parse(new, [])
    ops = opcodes(old, new)
    changes = [(i1, i2, j1, j2) for tag, i1, i2, j1, j2 in ops if tag != "equal"]
    if not changes:
        return copy.deepcopy(tree) if tree is not None else parse(new, [])

    old_blocks_cache: list[dict] | None = None
    if tree is not None:
        fm, _ = extract_frontmatter(old)
        fm_end = int(fm["end_offset"]) if fm is not None else 0
        all_plain = all(
            i1 >= fm_end
            and not _INLINE_MARKDOWN_SYNTAX_RE.search(new[j1:j2])
            and (j1 < j2 or not re.search(r"[*_~]", old[max(0, i1 - 2) : i2 + 2]))
            and not _change_touches_entity_or_escape(old, new, i1, i2, j1, j2)
            for i1, i2, j1, j2 in changes
        )
        if all_plain:
            old_blocks_cache, _flat_spans, _image_spans = body_block_spans(old)
            all_blocks = old_blocks_cache
            resolved = resolve_tree_blocks(tree, all_blocks)
            if resolved is not None:
                blocks, filter_body = resolved
                block_idx = 0
                result = copy.deepcopy(tree)
                cursor = fm_end
                c_idx = 0
                n_changes = len(changes)
                fast_ok = True

                def walk(
                    node,
                    in_code_block: bool = False,
                    cur_block: dict | None = None,
                    cur_state: list[int] | None = None,
                    cur_img_box: list[int] | None = None,
                    cur_failed: list[bool] | None = None,
                ):
                    nonlocal cursor, c_idx, fast_ok, block_idx
                    if not fast_ok:
                        return
                    ntype = node.get("type")
                    if ntype == "frontmatter":
                        return
                    if ntype == "image":
                        if cur_block is not None and cur_img_box is not None and cur_failed is not None:
                            blk_imgs = cur_block["image_spans"]
                            if not cur_block["unprovable"] and cur_img_box[0] < len(blk_imgs):
                                cursor = max(cursor, blk_imgs[cur_img_box[0]][1])
                                cur_img_box[0] += 1
                            else:
                                cur_failed[0] = True
                        return
                    if ntype == "hardBreak":
                        if cur_block is not None and cur_state is not None and not cur_block["unprovable"]:
                            skip_pending_softbreak(cur_block["runs"], cur_state)
                        return
                    next_code_block = in_code_block or ntype == "codeBlock"
                    if ntype in {"paragraph", "heading", "codeBlock"}:
                        if (not filter_body or block_has_body_nodes(node)) and block_idx < len(blocks):
                            cur_block = blocks[block_idx]
                            cur_state = [0, 0]
                            cur_img_box = [0]
                            cur_failed = [False]
                            cursor = max(cursor, cur_block["start"])
                            block_idx += 1
                        else:
                            cur_block = None
                            cur_state = None
                            cur_img_box = None
                            cur_failed = None
                    text = node.get("text", "")
                    if text and cur_block is not None and cur_state is not None and cur_failed is not None:
                        allowed = _allowed_kinds_for_leaf(node, next_code_block)
                        if should_skip_html_tag_leaf(text, cur_block["runs"], cur_state, allowed):
                            return
                        if cur_block["unprovable"] or cur_failed[0]:
                            if c_idx < n_changes and changes[c_idx][0] < cur_block["end"]:
                                fast_ok = False
                            return
                        matched, provable = locate_in_runs(cur_block["runs"], text, cursor, allowed, cur_state)
                        if not matched:
                            cur_failed[0] = True
                            if c_idx < n_changes and changes[c_idx][0] < cur_block["end"]:
                                fast_ok = False
                            return
                        if provable is None:
                            if c_idx < n_changes and changes[c_idx][0] < cur_block["end"]:
                                fast_ok = False
                            return
                        pos, leaf_end, _pieces = provable
                        cursor = leaf_end
                        if c_idx < n_changes and changes[c_idx][0] < pos:
                            fast_ok = False
                            return
                        if c_idx < n_changes and changes[c_idx][0] <= leaf_end:
                            if leaf_end - pos != len(text):
                                if changes[c_idx][0] < leaf_end or changes[c_idx][1] > leaf_end:
                                    fast_ok = False
                                return
                            pieces: list[str] = []
                            rel = 0
                            while c_idx < n_changes and changes[c_idx][0] <= leaf_end:
                                i1, i2, j1, j2 = changes[c_idx]
                                # An insertion exactly at leaf_end belongs to this leaf if followed by no overlap.
                                if i2 > leaf_end:
                                    fast_ok = False
                                    return
                                if i1 == leaf_end and i2 == leaf_end:
                                    break
                                pieces.append(text[rel : i1 - pos])
                                pieces.append(new[j1:j2])
                                rel = i2 - pos
                                c_idx += 1
                            if pieces:
                                pieces.append(text[rel:])
                                node["text"] = "".join(pieces)
                    for child in node.get("content", []):
                        walk(child, next_code_block, cur_block, cur_state, cur_img_box, cur_failed)
                        if not fast_ok:
                            return
                    if "content" in node:
                        node["content"] = [
                            child for child in node["content"] if child.get("type") != "text" or child.get("text")
                        ]

                walk(result)
                if fast_ok and c_idx == n_changes:
                    return result

    preserved: list[dict] = []
    if tree is not None:
        marks = sorted(
            (m for m in semantic_marks(tree, old) if m["start"] is not None and m["end"] is not None),
            key=lambda m: (m["start"], m["end"]),
        )
        if marks:
            old_atomics: list[tuple[int, int]] = []
            if "&" in old or "\\" in old:
                if old_blocks_cache is None:
                    old_blocks_cache, _of, _oi = body_block_spans(old)
                old_atomics = atomic_raw_ranges(old_blocks_cache)
            new_atomics: list[tuple[int, int]] = []
            if "&" in new or "\\" in new:
                new_blocks, _nf, _ni = body_block_spans(new)
                new_atomics = atomic_raw_ranges(new_blocks)
            eq_ops = [(i1, i2, j1 - i1) for tag, i1, i2, j1, _ in ops if tag == "equal"]
            e_idx = 0
            n_eq = len(eq_ops)
            for item in marks:
                kind = item["type"]
                if kind in {"bold", "italic", "strike"}:
                    continue
                left, right = item["start"], item["end"]
                while e_idx < n_eq and eq_ops[e_idx][1] <= left:
                    e_idx += 1
                mark = _mark_from_kind(kind)
                k = e_idx
                while k < n_eq and eq_ops[k][0] < right:
                    ea, eb, shift = eq_ops[k]
                    a = left if left > ea else ea
                    b = right if right < eb else eb
                    if a < b:
                        _append_preserved_mark(preserved, a, b, shift, mark, old_atomics, new_atomics)
                    k += 1

    return parse(new, preserved)


def _parse_html_attrs(attr_str: str) -> list[tuple[str, str]] | None:
    s = attr_str.strip()
    if s.endswith("/"):
        s = s[:-1].strip()
    if not s:
        return []
    attrs: list[tuple[str, str]] = []
    pos = 0
    length = len(s)
    while pos < length:
        while pos < length and s[pos].isspace():
            pos += 1
        if pos >= length:
            break
        m = _HTML_ATTR_RE.match(s, pos)
        if m is None:
            return None
        name = m.group(1).lower()
        value = m.group(2) if m.group(2) is not None else (m.group(3) if m.group(3) is not None else (m.group(4) or ""))
        attrs.append((name, value))
        pos = m.end()
    return attrs


def _is_review_style(style_val: str) -> bool:
    parts = [chunk.strip() for chunk in style_val.split(";") if chunk.strip()]
    if not parts:
        return False
    for decl in parts:
        if ":" not in decl:
            return False
        prop, raw_val = decl.split(":", 1)
        prop = prop.strip().lower()
        val = re.sub(r"\s+", "", raw_val.strip().lower())
        if prop not in _REVIEW_STYLE_PROPS or not val:
            return False
        if prop in {"background", "background-color"}:
            if val not in _REVIEW_BG_VALUES:
                return False
        elif prop == "color":
            if val not in _REVIEW_COLOR_VALUES:
                return False
        elif prop == "text-decoration-line":
            if val not in _REVIEW_DECO_LINE_VALUES:
                return False
        elif prop == "text-decoration-style":
            if val not in _REVIEW_DECO_STYLE_VALUES:
                return False
        elif prop == "text-decoration-color":
            if val not in _REVIEW_DECO_COLOR_VALUES:
                return False
        elif prop == "text-decoration":
            tokens = [t.strip().lower() for t in re.split(r"\s+", raw_val.strip()) if t.strip()]
            if not tokens or "underline" not in tokens:
                return False
            for tok in tokens:
                compact = re.sub(r"\s+", "", tok)
                if compact not in {"underline", "wavy", "solid"} and compact not in _REVIEW_DECO_COLOR_VALUES:
                    return False
    return True


def _is_review_open_tag(tag_lower: str, attr_str: str) -> bool:
    attrs = _parse_html_attrs(attr_str)
    if attrs is None:
        return False
    attr_map = dict(attrs)
    if tag_lower == "span":
        if not attrs:
            return False
        allowed = {"style", "class", "data-cowrite-mark", "data-wavy-underline", "data-annotation-id"}
        if any(name not in allowed for name in attr_map):
            return False
        if "data-cowrite-mark" in attr_map or "data-wavy-underline" in attr_map or "data-annotation-id" in attr_map:
            return True
        if "class" in attr_map:
            tokens = [t for t in attr_map["class"].split() if t]
            if not tokens or any(t not in _REVIEW_CLASS_TOKENS for t in tokens):
                return False
        if "style" in attr_map and not _is_review_style(attr_map["style"]):
            return False
        return "class" in attr_map or "style" in attr_map
    if tag_lower == "mark":
        if not attrs:
            return True
        allowed = {"style", "data-color", "data-cowrite-mark"}
        if any(name not in allowed for name in attr_map):
            return False
        if "data-color" in attr_map:
            dc = re.sub(r"\s+", "", attr_map["data-color"].strip().lower())
            if dc not in _REVIEW_BG_VALUES:
                return False
        if "style" in attr_map and not _is_review_style(attr_map["style"]):
            return False
        return True
    if tag_lower == "u":
        if not attrs:
            return True
        allowed = {"style", "data-cowrite-mark"}
        if any(name not in allowed for name in attr_map):
            return False
        if "style" in attr_map and not _is_review_style(attr_map["style"]):
            return False
        return True
    return False


def _strip_tags_in_prose(text: str, *, strip_wrappers: bool, stacks: dict[str, list[bool]] | None = None) -> str:
    text = _COWRITE_COMMENT_RE.sub("", text)
    if not strip_wrappers:
        return text
    active_stacks = stacks if stacks is not None else {"span": [], "mark": [], "u": []}
    out: list[str] = []
    pos = 0
    for m in _REVIEW_TAG_RE.finditer(text):
        out.append(text[pos : m.start()])
        is_close = m.group(1) == "/"
        tag = m.group(2).lower()
        attr_str = m.group(3)
        if is_close:
            if active_stacks[tag]:
                if not active_stacks[tag].pop():
                    out.append(m.group(0))
            else:
                out.append(m.group(0))
        else:
            is_review = _is_review_open_tag(tag, attr_str)
            self_closing = attr_str.rstrip().endswith("/")
            if not self_closing:
                active_stacks[tag].append(is_review)
            if not is_review:
                out.append(m.group(0))
        pos = m.end()
    out.append(text[pos:])
    return "".join(out)


def _transform_markdown_prose(content: str, transform) -> str:
    from app.docs.markdown_json import extract_frontmatter

    fm, body = extract_frontmatter(content)
    out: list[str] = []
    if fm is not None:
        out.append(fm["raw"])

    lines = body.splitlines(keepends=True)
    in_fence = False
    fence_char = ""
    fence_len = 0
    in_indented_code = False
    prev_blank = True
    prose_buf: list[str] = []

    def flush_prose() -> None:
        if not prose_buf:
            return
        chunk = "".join(prose_buf)
        prose_buf.clear()
        stacks: dict[str, list[bool]] = {"span": [], "mark": [], "u": []}
        pos = 0
        length = len(chunk)
        plain_start = 0
        while pos < length:
            if chunk[pos] == "`":
                tick_end = pos
                while tick_end < length and chunk[tick_end] == "`":
                    tick_end += 1
                ticks = chunk[pos:tick_end]
                # Inline code spans cannot cross a blank line.
                blank = re.search(r"\r?\n[ \t]*\r?\n", chunk[tick_end:])
                search_limit = tick_end + blank.start() if blank else length
                close_pos = tick_end
                found_close = -1
                while close_pos < search_limit:
                    idx = chunk.find(ticks, close_pos, search_limit)
                    if idx < 0:
                        break
                    before_ok = idx == tick_end or chunk[idx - 1] != "`"
                    after_ok = idx + len(ticks) >= search_limit or chunk[idx + len(ticks)] != "`"
                    if before_ok and after_ok:
                        found_close = idx + len(ticks)
                        break
                    close_pos = idx + 1
                    while close_pos < search_limit and chunk[close_pos] == "`":
                        close_pos += 1
                if found_close >= 0:
                    if pos > plain_start:
                        out.append(transform(chunk[plain_start:pos], stacks))
                    out.append(chunk[pos:found_close])
                    pos = found_close
                    plain_start = pos
                    continue
                pos = tick_end
                continue
            pos += 1
        if plain_start < length:
            out.append(transform(chunk[plain_start:], stacks))

    for line in lines:
        stripped = line.rstrip("\r\n")
        is_blank = not stripped.strip()
        if in_fence:
            out.append(line)
            if re.match(rf"^ {{0,3}}{re.escape(fence_char)}{{{fence_len},}}[ \t]*$", stripped):
                in_fence = False
                prev_blank = False
            continue
        if in_indented_code:
            if is_blank or stripped.startswith(("    ", "\t")):
                out.append(line)
                prev_blank = is_blank
                continue
            in_indented_code = False
        fence_match = re.match(r"^ {0,3}(`{3,}|~{3,})", stripped)
        if fence_match:
            flush_prose()
            in_fence = True
            fence_char = fence_match.group(1)[0]
            fence_len = len(fence_match.group(1))
            prev_blank = False
            out.append(line)
            continue
        if prev_blank and re.match(r"^(?: {4}|\t)\S", stripped):
            flush_prose()
            in_indented_code = True
            prev_blank = False
            out.append(line)
            continue
        prose_buf.append(line)
        prev_blank = is_blank

    flush_prose()
    return "".join(out)


def strip_review_marks(content: str) -> str:
    """Strip only CoWrite review wrappers and internal comments outside frontmatter and code."""
    return _transform_markdown_prose(
        content, lambda seg, stacks: _strip_tags_in_prose(seg, strip_wrappers=True, stacks=stacks)
    )


def export_markdown(content: str, tree: dict | None, keep: bool) -> str:
    # Review wrappers only; bold/italic/strike Markdown and non-review HTML remain intact.
    if not keep:
        return strip_review_marks(content)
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
            + f'<span data-cowrite-mark="true" style="{escape(";".join(styles), quote=True)}">'
            + content[start:end]
            + "</span>"
            + content[end:]
        )
    return _transform_markdown_prose(
        content, lambda seg, stacks: _strip_tags_in_prose(seg, strip_wrappers=False, stacks=stacks)
    )
