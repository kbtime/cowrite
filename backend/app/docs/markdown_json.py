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


_HTML_TAG_LEAF_RE = re.compile(r"^(?:</?[A-Za-z][^>]*>|<!--[\s\S]*-->)$")
_TASK_MARKER_RE = re.compile(r"^\[([ xX])\]\s+")
_HTML_ENTITY_RE = re.compile(r"&(?:#[0-9]{1,7}|#[xX][0-9a-fA-F]{1,6}|[A-Za-z][A-Za-z0-9]{1,31});")
_ASCII_PUNCT = frozenset("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")


def is_html_tag_leaf(text: str) -> bool:
    """Return True when a leaf is strictly an inline HTML tag or comment."""
    return bool(text and text[0] == "<" and _HTML_TAG_LEAF_RE.match(text))


def _normalize_ref_label(label: str) -> str:
    return re.sub(r"\s+", " ", label.strip()).upper()


def _has_ref(label: str, references: dict) -> bool:
    if not references:
        return False
    norm_u = _normalize_ref_label(label)
    if norm_u in references:
        return True
    norm_cf = re.sub(r"\s+", " ", label.strip()).casefold()
    return norm_cf in references


def _skip_inline_dest_strict(text: str, pos: int, limit: int) -> int | None:
    if pos >= limit or text[pos] != "(":
        return None
    end = _skip_link_destination_or_ref(text, pos, limit)
    return end if end > pos else None


def _skip_image_syntax(text: str, pos: int, limit: int, references: dict | None = None) -> tuple[int, int] | None:
    refs = references or {}
    search = pos
    while search < limit:
        start = _find_unescaped(text, "![", search, limit)
        if start < 0:
            return None
        p = start + 2
        alt_start = p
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
                    alt_raw = text[alt_start:p]
                    after_alt = p + 1
                    # 1. Inline image: ![alt](dest "title")
                    inline_end = _skip_inline_dest_strict(text, after_alt, limit)
                    if inline_end is not None:
                        return start, inline_end
                    # 2. Full / collapsed reference image: ![alt][ref] or ![alt][]
                    if after_alt < limit and text[after_alt] == "[":
                        ref_end = _skip_link_destination_or_ref(text, after_alt, limit)
                        if ref_end > after_alt:
                            ref_label = text[after_alt + 1 : ref_end - 1]
                            if _has_ref(alt_raw if not ref_label.strip() else ref_label, refs):
                                return start, ref_end
                    # 3. Shortcut reference image: ![alt]
                    if _has_ref(alt_raw, refs):
                        return start, after_alt
                    break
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


_INLINE_TEXT_ALLOWED = frozenset({"text"})
_CODE_INLINE_ALLOWED = frozenset({"code_inline"})
_CODE_BLOCK_ALLOWED = frozenset({"code_block"})


def _match_raw_text_from(
    text: str, decoded: str, raw_start: int, limit: int
) -> tuple[list[tuple[str, int, int, bool]], int] | None:
    """Match decoded inline text against raw markdown starting strictly at raw_start.

    Returns contiguous (decoded_chunk, raw_start, raw_end, atomic) runs covering every
    character of decoded, plus the ending raw offset. HTML entities and backslash escapes
    are emitted as atomic runs so callers can never split them or skip past them.
    """
    r = raw_start
    d = 0
    d_len = len(decoded)
    runs: list[tuple[str, int, int, bool]] = []
    lit_r: int | None = None
    lit_d: int | None = None

    def flush_lit(end_r: int, end_d: int) -> None:
        nonlocal lit_r, lit_d
        if lit_r is not None and lit_d is not None and end_r > lit_r:
            runs.append((decoded[lit_d:end_d], lit_r, end_r, False))
        lit_r = None
        lit_d = None

    while d < d_len:
        if r >= limit:
            return None
        if text[r] == "&":
            em = _HTML_ENTITY_RE.match(text, r, limit)
            if em is not None:
                raw_ent = em.group(0)
                unescaped = html.unescape(raw_ent)
                if unescaped and unescaped != raw_ent:
                    if decoded.startswith(unescaped, d):
                        flush_lit(r, d)
                        runs.append((unescaped, r, em.end(), True))
                        r = em.end()
                        d += len(unescaped)
                        continue
                    return None
        if text[r] == "\\" and r + 1 < limit and text[r + 1] in _ASCII_PUNCT:
            if text[r + 1] == decoded[d]:
                flush_lit(r, d)
                runs.append((decoded[d], r, r + 2, True))
                r += 2
                d += 1
                continue
            return None
        if text[r] == decoded[d]:
            if lit_r is None:
                lit_r = r
                lit_d = d
            r += 1
            d += 1
            continue
        return None
    flush_lit(r, d)
    return runs, r


def raw_slice_matches_decoded(raw_slice: str, decoded: str) -> bool:
    """Return True only when raw_slice decodes completely and strictly to decoded."""
    if not raw_slice or not decoded:
        return False
    matched = _match_raw_text_from(raw_slice, decoded, 0, len(raw_slice))
    return matched is not None and matched[1] == len(raw_slice)


def _match_raw_text_segments(
    text: str, decoded: str, pos: int, limit: int
) -> tuple[list[tuple[str, int, int, bool]], int] | None:
    if not decoded:
        return [], pos
    if "&" not in text[pos:limit] and "\\" not in text[pos:limit]:
        idx = text.find(decoded, pos, limit)
        if idx >= 0:
            return [(decoded, idx, idx + len(decoded), False)], idx + len(decoded)
        return None
    first = decoded[0]
    candidate = pos
    while candidate < limit:
        ch = text[candidate]
        if ch == first or ch == "&" or (ch == "\\" and candidate + 1 < limit and text[candidate + 1] in _ASCII_PUNCT):
            res = _match_raw_text_from(text, decoded, candidate, limit)
            if res is not None:
                return res
        if ch == "&":
            em = _HTML_ENTITY_RE.match(text, candidate, limit)
            if em is not None and html.unescape(em.group(0)) != em.group(0):
                candidate = em.end()
                continue
        if ch == "\\" and candidate + 1 < limit and text[candidate + 1] in _ASCII_PUNCT:
            candidate += 2
            continue
        candidate += 1
    return None


def _clip_runs_decoded_prefix(
    runs: list[tuple[str, int, int, bool]], prefix_len: int
) -> list[tuple[str, int, int, bool]] | None:
    """Drop exactly prefix_len decoded characters from the front of runs.

    Returns None if the boundary lands strictly inside an atomic entity or escape run.
    """
    rem = prefix_len
    out: list[tuple[str, int, int, bool]] = []
    for dec, rs, re_, atomic in runs:
        if rem <= 0:
            out.append((dec, rs, re_, atomic))
            continue
        d_len = len(dec)
        if rem >= d_len:
            rem -= d_len
            continue
        if atomic:
            return None
        out.append((dec[rem:], rs + rem, re_, False))
        rem = 0
    return out if rem == 0 else None


def _runs_from_code_eol(markdown: str, start: int, end: int, expected: str) -> list[tuple[str, int, int, bool]] | None:
    """Map raw code text with CRLF line endings onto LF decoded runs."""
    raw = markdown[start:end]
    if raw == expected:
        return [(expected, start, end, False)] if expected else []
    if raw.replace("\r\n", "\n") != expected:
        return None
    runs: list[tuple[str, int, int, bool]] = []
    pos = start
    lit_start = start
    while pos < end:
        if markdown[pos] == "\r" and pos + 1 < end and markdown[pos + 1] == "\n":
            if pos > lit_start:
                runs.append((markdown[lit_start:pos], lit_start, pos, False))
            runs.append(("\n", pos, pos + 2, True))
            pos += 2
            lit_start = pos
            continue
        pos += 1
    if end > lit_start:
        runs.append((markdown[lit_start:end], lit_start, end, False))
    return runs


def _runs_from_code_inline(
    markdown: str, inner_s: int, inner_e: int, expected: str
) -> list[tuple[str, int, int, bool]] | None:
    raw_inner = markdown[inner_s:inner_e]
    if raw_inner == expected:
        return [(expected, inner_s, inner_e, False)] if expected else []
    runs: list[tuple[str, int, int, bool]] = []
    pos = inner_s
    lit_start = inner_s
    decoded_parts: list[str] = []
    while pos < inner_e:
        ch = markdown[pos]
        if ch in "\r\n":
            if pos > lit_start:
                chunk = markdown[lit_start:pos]
                runs.append((chunk, lit_start, pos, False))
                decoded_parts.append(chunk)
            eol_end = pos + 2 if ch == "\r" and pos + 1 < inner_e and markdown[pos + 1] == "\n" else pos + 1
            runs.append((" ", pos, eol_end, True))
            decoded_parts.append(" ")
            pos = eol_end
            lit_start = pos
            continue
        pos += 1
    if inner_e > lit_start:
        chunk = markdown[lit_start:inner_e]
        runs.append((chunk, lit_start, inner_e, False))
        decoded_parts.append(chunk)
    joined = "".join(decoded_parts)
    if joined == expected:
        return runs
    if len(joined) >= 2 and joined[0] == " " and joined[-1] == " " and joined[1:-1] == expected:
        clipped = _clip_runs_decoded_prefix(runs, 1)
        if clipped is None or not clipped:
            return None
        last_dec, last_rs, last_re, last_atomic = clipped[-1]
        if last_atomic:
            if len(last_dec) != 1:
                return None
            clipped.pop()
        elif len(last_dec) == 1:
            clipped.pop()
        else:
            clipped[-1] = (last_dec[:-1], last_rs, last_re - 1, False)
        return clipped
    return None


def _empty_block(start: int, end: int) -> dict:
    return {"runs": [], "image_spans": [], "start": start, "end": end, "unprovable": False}


def _strip_line_block_prefix(
    markdown: str,
    line_start: int,
    line_end: int,
    line_idx: int,
    containers: list[tuple[str, int, str]],
) -> tuple[int, int] | None:
    """Strip Markdown container prefixes from a single source line while preserving offsets."""
    content_end = line_end
    if content_end > line_start and markdown[content_end - 1] == "\n":
        content_end -= 1
        if content_end > line_start and markdown[content_end - 1] == "\r":
            content_end -= 1
    pos = line_start
    for c_kind, c_start_line, c_markup in containers:
        if c_kind == "blockquote":
            m = re.match(r" {0,3}>[ \t]?", markdown[pos:content_end])
            if m is not None:
                pos += m.end()
            elif line_idx == c_start_line:
                return None
        elif c_kind == "bullet_item":
            if line_idx == c_start_line:
                m = re.match(rf" {{0,3}}{re.escape(c_markup)}(?:[ \t]+|$)", markdown[pos:content_end])
                if m is None:
                    return None
                pos += m.end()
            else:
                m = re.match(r"[ \t]*", markdown[pos:content_end])
                if m is not None:
                    pos += m.end()
        elif c_kind == "ordered_item":
            if line_idx == c_start_line:
                m = re.match(rf" {{0,3}}\d{{1,9}}{re.escape(c_markup)}(?:[ \t]+|$)", markdown[pos:content_end])
                if m is None:
                    return None
                pos += m.end()
            else:
                m = re.match(r"[ \t]*", markdown[pos:content_end])
                if m is not None:
                    pos += m.end()
        elif c_kind == "atx_heading":
            if line_idx == c_start_line:
                m = re.match(rf" {{0,3}}{re.escape(c_markup)}(?:[ \t]+|$)", markdown[pos:content_end])
                if m is None:
                    return None
                pos += m.end()
                close_m = re.search(r"[ \t]+#+[ \t]*$", markdown[pos:content_end])
                if close_m is not None:
                    content_end = pos + close_m.start()
                else:
                    trail_m = re.search(r"[ \t]+$", markdown[pos:content_end])
                    if trail_m is not None:
                        content_end = pos + trail_m.start()
    lead_m = re.match(r"[ \t]*", markdown[pos:content_end])
    if lead_m is not None:
        pos += lead_m.end()
    return pos, content_end


def atomic_raw_ranges(blocks: list[dict]) -> list[tuple[int, int]]:
    """Return sorted non-overlapping (raw_start, raw_end) intervals for atomic entity/escape runs."""
    raw: list[tuple[int, int]] = []
    for blk in blocks:
        for _kind, _dec, rs, re_, atomic in blk["runs"]:
            if atomic and rs < re_:
                raw.append((rs, re_))
    if not raw:
        return []
    raw.sort()
    merged: list[tuple[int, int]] = [raw[0]]
    for rs, re_ in raw[1:]:
        prev_rs, prev_re = merged[-1]
        if rs < prev_re:
            if re_ > prev_re:
                merged[-1] = (prev_rs, re_)
        else:
            merged.append((rs, re_))
    return merged


def body_block_spans(markdown: str) -> tuple[list[dict], list[tuple[int, int, str]], list[tuple[int, int]]]:
    """Map Markdown tokens to block-scoped decoded-to-raw character runs.

    Excludes frontmatter, fence info strings, block container prefixes (headings, blockquotes,
    list markers, task-list checkboxes), image alt/src/title (only validating real CommonMark
    images via inline destination or parsed reference definitions), link destinations/titles,
    and HTML inline tags. HTML entities and escapes remain atomic runs.
    """
    fm, body_md = extract_frontmatter(markdown)
    body_offset = int(fm["end_offset"]) if fm is not None else 0
    if not body_md:
        return [], [], []
    starts = _line_starts(body_md, body_offset)
    max_idx = len(starts) - 1
    blocks: list[dict] = []
    flat_spans: list[tuple[int, int, str]] = []
    image_spans: list[tuple[int, int]] = []
    scan_cursor = body_offset

    def emit(blk: dict, kind: str, decoded: str, start: int, end: int, atomic: bool = False) -> None:
        if start >= end or not decoded:
            return
        blk_runs = blk["runs"]
        if blk_runs and blk_runs[-1][0] == kind and blk_runs[-1][3] == start and not blk_runs[-1][4] and not atomic:
            prev_kind, prev_dec, prev_rs, _prev_re, _prev_at = blk_runs[-1]
            blk_runs[-1] = (prev_kind, prev_dec + decoded, prev_rs, end, False)
        else:
            blk_runs.append((kind, decoded, start, end, atomic))
        if flat_spans and flat_spans[-1][1] == start and flat_spans[-1][2] == kind:
            flat_spans[-1] = (flat_spans[-1][0], end, kind)
        else:
            flat_spans.append((start, end, kind))

    env: dict = {}
    tokens = MarkdownIt("commonmark").enable(["table", "strikethrough"]).parse(body_md, env)
    references = env.get("references") or {}
    list_stack: list[str] = []
    item_para_seen: list[bool] = []
    containers: list[tuple[str, int, str]] = []
    heading_pushed_stack: list[bool] = []
    in_first_bullet_item_para = False
    in_table_cell = False
    table_cell_idx = -1

    for token in tokens:
        ttype = token.type
        if ttype == "blockquote_open":
            containers.append(("blockquote", token.map[0] if token.map else -1, ">"))
            continue
        if ttype == "blockquote_close":
            if containers and containers[-1][0] == "blockquote":
                containers.pop()
            continue
        if ttype == "bullet_list_open":
            list_stack.append("bullet")
            continue
        if ttype == "ordered_list_open":
            list_stack.append("ordered")
            continue
        if ttype in {"bullet_list_close", "ordered_list_close"}:
            if list_stack:
                list_stack.pop()
            continue
        if ttype == "list_item_open":
            item_para_seen.append(False)
            c_kind = "ordered_item" if token.markup in {".", ")"} else "bullet_item"
            containers.append((c_kind, token.map[0] if token.map else -1, token.markup or "-"))
            continue
        if ttype == "list_item_close":
            if item_para_seen:
                item_para_seen.pop()
            if containers and containers[-1][0] in {"bullet_item", "ordered_item"}:
                containers.pop()
            continue
        if ttype == "heading_open":
            if token.markup and token.markup.startswith("#"):
                containers.append(("atx_heading", token.map[0] if token.map else -1, token.markup))
                heading_pushed_stack.append(True)
            else:
                heading_pushed_stack.append(False)
            continue
        if ttype == "heading_close":
            if heading_pushed_stack and heading_pushed_stack.pop():
                if containers and containers[-1][0] == "atx_heading":
                    containers.pop()
            continue
        if ttype == "tr_open":
            table_cell_idx = -1
            continue
        if ttype in {"th_open", "td_open"}:
            table_cell_idx += 1
            in_table_cell = True
            continue
        if ttype in {"th_close", "td_close"}:
            in_table_cell = False
            continue
        if ttype == "paragraph_open":
            in_first_bullet_item_para = False
            if item_para_seen and not item_para_seen[-1]:
                item_para_seen[-1] = True
                if list_stack and list_stack[-1] == "bullet":
                    in_first_bullet_item_para = True
            continue
        if ttype == "paragraph_close":
            in_first_bullet_item_para = False
            continue

        if ttype == "fence" and token.map:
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
            blk = _empty_block(inner_start, max(inner_start, inner_end))
            expected = token.content.removesuffix("\n")
            trimmed_end = inner_end
            if trimmed_end > inner_start and markdown[trimmed_end - 1] == "\n":
                trimmed_end -= 1
                if trimmed_end > inner_start and markdown[trimmed_end - 1] == "\r":
                    trimmed_end -= 1
            if expected:
                code_runs = _runs_from_code_eol(markdown, inner_start, max(inner_start, trimmed_end), expected)
                if code_runs is None:
                    blk["unprovable"] = True
                else:
                    for dec, rs, re_, atomic in code_runs:
                        emit(blk, "code_block", dec, rs, re_, atomic)
            blocks.append(blk)
            scan_cursor = max(scan_cursor, f_end, f_start)
            continue

        if ttype == "code_block" and token.map:
            m0, m1 = token.map
            cb_start = starts[min(m0, max_idx)]
            cb_end = starts[min(m1, max_idx)]
            s_pos = max(scan_cursor, cb_start)
            blk = _empty_block(s_pos, max(s_pos, cb_end))
            expected = token.content.removesuffix("\n")
            trimmed_end = cb_end
            if trimmed_end > s_pos and markdown[trimmed_end - 1] == "\n":
                trimmed_end -= 1
                if trimmed_end > s_pos and markdown[trimmed_end - 1] == "\r":
                    trimmed_end -= 1
            if expected:
                code_runs = _runs_from_code_eol(markdown, s_pos, max(s_pos, trimmed_end), expected)
                if code_runs is None:
                    raw_code = markdown[s_pos : max(s_pos, trimmed_end)]
                    if (
                        "\n" not in raw_code
                        and "\r" not in raw_code
                        and raw_code.endswith(expected)
                        and set(raw_code[: len(raw_code) - len(expected)]) <= {" ", "\t"}
                    ):
                        emit(blk, "code_block", expected, trimmed_end - len(expected), trimmed_end, False)
                    else:
                        blk["unprovable"] = True
                else:
                    for dec, rs, re_, atomic in code_runs:
                        emit(blk, "code_block", dec, rs, re_, atomic)
            blocks.append(blk)
            scan_cursor = max(scan_cursor, cb_end)
            continue

        if ttype == "inline":
            if token.map:
                m0, m1 = token.map
                line_start = starts[min(m0, max_idx)]
                line_end = starts[min(m1, max_idx)]
                line_bounds: list[tuple[int, int]] = []
                prefix_ok = True
                if not containers and m1 == m0 + 1:
                    c_end = line_end
                    if c_end > line_start and markdown[c_end - 1] == "\n":
                        c_end -= 1
                        if c_end > line_start and markdown[c_end - 1] == "\r":
                            c_end -= 1
                    c_start = line_start
                    while c_start < c_end and markdown[c_start] in " \t":
                        c_start += 1
                    line_bounds.append((c_start, c_end))
                else:
                    for li in range(m0, max(m0 + 1, m1)):
                        ls = starts[min(li, max_idx)]
                        le = starts[min(li + 1, max_idx)]
                        stripped = _strip_line_block_prefix(markdown, ls, le, li, containers)
                        if stripped is None:
                            prefix_ok = False
                            break
                        line_bounds.append(stripped)
            else:
                line_start = scan_cursor
                line_end = len(markdown)
                line_bounds = [(line_start, line_end)]
                prefix_ok = True
            if not prefix_ok or not line_bounds:
                blk = _empty_block(max(scan_cursor, line_start), max(scan_cursor, line_end))
                blk["unprovable"] = True
                blocks.append(blk)
                scan_cursor = max(scan_cursor, line_end)
                continue
            cur_line = 0
            p = max(scan_cursor, line_bounds[0][0])
            limit = max(p, line_end)
            blk = _empty_block(p, limit)
            if in_table_cell:
                cell_limit = max(p, line_bounds[0][1])
                if table_cell_idx == 0:
                    cm = re.match(r"[ \t]*\|?[ \t]*", markdown[p:cell_limit])
                    if cm is not None:
                        p += cm.end()
                else:
                    cm = re.match(r"[ \t]*\|[ \t]*", markdown[p:cell_limit])
                    if cm is None:
                        blk["unprovable"] = True
                        blocks.append(blk)
                        scan_cursor = max(scan_cursor, p)
                        continue
                    p += cm.end()
                blk["start"] = p

            def sync_line(pos: int, bounds: list[tuple[int, int]] = line_bounds) -> int:
                nonlocal cur_line
                while cur_line + 1 < len(bounds) and pos > bounds[cur_line][1]:
                    cur_line += 1
                if pos < bounds[cur_line][0]:
                    return bounds[cur_line][0]
                return pos

            is_first_child = True
            for child in token.children or ():
                ctype = child.type
                if ctype == "image":
                    is_first_child = False
                    found_img = _skip_image_syntax(markdown, p, limit, references)
                    if found_img is None:
                        blk["unprovable"] = True
                        break
                    blk["image_spans"].append(found_img)
                    image_spans.append(found_img)
                    p = sync_line(found_img[1])
                    continue
                if ctype == "link_open":
                    is_first_child = False
                    delim = "<" if child.markup == "autolink" else "["
                    idx = _find_unescaped(markdown, delim, p, limit)
                    if idx >= 0:
                        p = sync_line(idx + 1)
                    continue
                if ctype == "link_close":
                    is_first_child = False
                    if child.markup == "autolink":
                        idx = markdown.find(">", p, limit)
                        if idx >= 0:
                            p = sync_line(idx + 1)
                    else:
                        idx = _find_unescaped(markdown, "]", p, limit)
                        if idx >= 0:
                            p = sync_line(_skip_link_destination_or_ref(markdown, idx + 1, limit))
                    continue
                if ctype == "code_inline":
                    is_first_child = False
                    found_code = _find_code_inline_span(markdown, child.markup, p, limit)
                    if found_code is None:
                        blk["unprovable"] = True
                        break
                    inner_s, inner_e, after_e = found_code
                    code_runs = _runs_from_code_inline(markdown, inner_s, inner_e, child.content)
                    if code_runs is None:
                        blk["unprovable"] = True
                        break
                    for dec, rs, re_, atomic in code_runs:
                        emit(blk, "code_inline", dec, rs, re_, atomic)
                    p = sync_line(after_e)
                    continue
                if ctype == "html_inline":
                    is_first_child = False
                    idx = markdown.find(child.content, p, limit)
                    if idx >= 0:
                        p = sync_line(idx + len(child.content))
                    continue
                if ctype in {"strong_open", "strong_close", "em_open", "em_close", "s_open", "s_close"}:
                    is_first_child = False
                    if child.markup:
                        idx = _find_unescaped(markdown, child.markup, p, limit)
                        if idx >= 0:
                            p = sync_line(idx + len(child.markup))
                    continue
                if ctype in {"softbreak", "hardbreak"}:
                    is_first_child = False
                    nl = markdown.find("\n", p, limit)
                    if nl >= 0:
                        if ctype == "softbreak":
                            if nl > p and markdown[nl - 1] == "\r":
                                emit(blk, "text", "\n", nl - 1, nl + 1, True)
                            else:
                                emit(blk, "text", "\n", nl, nl + 1, False)
                        p = sync_line(nl + 1)
                    continue
                if ctype == "text" and child.content:
                    check_task = is_first_child and in_first_bullet_item_para
                    is_first_child = False
                    line_lim = max(p, line_bounds[cur_line][1])
                    matched = _match_raw_text_segments(markdown, child.content, p, line_lim)
                    if matched is None:
                        blk["unprovable"] = True
                        break
                    runs, end_pos = matched
                    if check_task:
                        task_m = _TASK_MARKER_RE.match(child.content)
                        if task_m is not None:
                            clipped = _clip_runs_decoded_prefix(runs, task_m.end())
                            if clipped is None:
                                blk["unprovable"] = True
                                break
                            runs = clipped
                    for dec, rs, re_, atomic in runs:
                        emit(blk, "text", dec, rs, re_, atomic)
                    p = end_pos
                    continue
                is_first_child = False
            blk["end"] = max(blk["start"], p)
            blocks.append(blk)
            scan_cursor = max(scan_cursor, p)

    return blocks, flat_spans, image_spans


def body_text_spans(markdown: str) -> tuple[list[tuple[int, int, str]], list[tuple[int, int]]]:
    """Return flattened body text spans and verified image spans."""
    _blocks, flat_spans, image_spans = body_block_spans(markdown)
    return flat_spans, image_spans


def count_tree_textblocks(tree: dict | None) -> int:
    if not tree:
        return 0
    total = 0
    stack = [tree]
    while stack:
        node = stack.pop()
        if node.get("type") in {"paragraph", "heading", "codeBlock"}:
            total += 1
            continue
        children = node.get("content")
        if children:
            stack.extend(reversed(children))
    return total


def block_has_body_nodes(node: dict) -> bool:
    """Return True if a textblock carries body content represented in block runs/images."""
    ntype = node.get("type")
    if ntype == "codeBlock":
        return any(isinstance(c.get("text"), str) and c["text"] for c in node.get("content", []))
    for child in node.get("content", []):
        ctype = child.get("type")
        if ctype == "image":
            return True
        if ctype == "text":
            t = child.get("text", "")
            if isinstance(t, str) and t:
                if any(m.get("type") == "code" for m in child.get("marks", [])) or not is_html_tag_leaf(t):
                    return True
    return False


def _count_tree_body_textblocks(tree: dict | None) -> int:
    if not tree:
        return 0
    total = 0
    stack = [tree]
    while stack:
        node = stack.pop()
        if node.get("type") in {"paragraph", "heading", "codeBlock"}:
            if block_has_body_nodes(node):
                total += 1
            continue
        children = node.get("content")
        if children:
            stack.extend(reversed(children))
    return total


def resolve_tree_blocks(tree: dict | None, all_blocks: list[dict]) -> tuple[list[dict], bool] | None:
    """Pair editor textblocks with parsed markdown blocks, failing closed on divergence."""
    if not tree:
        return None
    if count_tree_textblocks(tree) == len(all_blocks):
        return all_blocks, False
    content_blocks = [b for b in all_blocks if b["runs"] or b["image_spans"] or b["unprovable"]]
    if _count_tree_body_textblocks(tree) == len(content_blocks):
        return content_blocks, True
    return None


def _sync_state_to_raw(runs: list[tuple[str, str, int, int, bool]], state: list[int], raw_cursor: int) -> None:
    idx, off = state
    n = len(runs)
    while idx < n:
        _kind, dec, rs, re_, atomic = runs[idx]
        if re_ <= raw_cursor:
            idx += 1
            off = 0
            continue
        if not atomic and rs < raw_cursor < re_:
            next_off = raw_cursor - rs
            if next_off > off and next_off < len(dec):
                off = next_off
        break
    state[0] = idx
    state[1] = off


def skip_pending_softbreak(runs: list[tuple[str, str, int, int, bool]], state: list[int]) -> None:
    """Advance past a markdown softbreak run when the editor stores a hardBreak node."""
    idx, off = state
    if idx < len(runs) and off == 0 and runs[idx][0] == "text" and runs[idx][1] == "\n":
        state[0] = idx + 1


def _match_runs_at(
    runs: list[tuple[str, str, int, int, bool]],
    start_idx: int,
    start_off: int,
    text: str,
    allowed_kinds: frozenset[str],
) -> tuple[bool, int | None, int | None, list[tuple[int, int, int, int, bool]], int, int]:
    """Match decoded text strictly starting at (start_idx, start_off) in runs.

    Returns (decoded_matched, raw_start, raw_end, pieces, end_idx, end_off), where each piece is
    (dec_s, dec_e, raw_s, raw_e, atomic). Marks provable=False when a match cuts inside an atomic
    entity/escape run or crosses a raw syntax gap.
    """
    t_len = len(text)
    if t_len == 0:
        return True, None, None, [], start_idx, start_off
    idx, off = start_idx, start_off
    d_pos = 0
    n = len(runs)
    raw_start: int | None = None
    prev_raw_end: int | None = None
    provable = True
    pieces: list[tuple[int, int, int, int, bool]] = []

    while d_pos < t_len:
        if idx >= n:
            return False, None, None, [], start_idx, start_off
        kind, dec, rs, re_, atomic = runs[idx]
        if kind not in allowed_kinds:
            return False, None, None, [], start_idx, start_off
        avail = len(dec) - off
        take = t_len - d_pos if t_len - d_pos < avail else avail
        if dec[off : off + take] != text[d_pos : d_pos + take]:
            return False, None, None, [], start_idx, start_off
        if atomic:
            if off > 0 or off + take < len(dec):
                provable = False
            seg_rs, seg_re = rs, re_
        else:
            seg_rs, seg_re = rs + off, rs + off + take
        if raw_start is None:
            raw_start = seg_rs
        elif prev_raw_end is not None and seg_rs != prev_raw_end:
            provable = False
        prev_raw_end = seg_re
        if provable:
            pieces.append((d_pos, d_pos + take, seg_rs, seg_re, atomic))
        d_pos += take
        if off + take == len(dec):
            idx += 1
            off = 0
        else:
            off += take

    if not provable or raw_start is None or prev_raw_end is None:
        return True, None, None, [], idx, off
    return True, raw_start, prev_raw_end, pieces, idx, off


def should_skip_html_tag_leaf(
    text: str,
    runs: list[tuple[str, str, int, int, bool]],
    state: list[int],
    allowed: frozenset[str],
) -> bool:
    """Skip literal HTML inline tag leaves absent from body runs, preserving escaped &lt;tag&gt;."""
    if allowed != _INLINE_TEXT_ALLOWED or not is_html_tag_leaf(text):
        return False
    idx, off = state
    if idx < len(runs) and runs[idx][0] == "text":
        dec = runs[idx][1]
        if off < len(dec) and dec[off] == "<":
            return not _match_runs_at(runs, idx, off, text, allowed)[0]
    return True


def locate_in_runs(
    runs: list[tuple[str, str, int, int, bool]],
    text: str,
    raw_cursor: int,
    allowed_kinds: frozenset[str],
    state: list[int],
) -> tuple[bool, tuple[int, int, list[tuple[int, int, int, int, bool]]] | None]:
    """Match a leaf strictly at the current decoded run cursor (never skipping ahead).

    Returns (decoded_matched, provable_info). When decoded_matched is False, the caller must
    treat the block as diverged/unprovable rather than scanning forward to a later occurrence.
    """
    if not text:
        return True, None
    _sync_state_to_raw(runs, state, raw_cursor)
    decoded_matched, raw_start, raw_end, pieces, end_idx, end_off = _match_runs_at(
        runs, state[0], state[1], text, allowed_kinds
    )
    if not decoded_matched:
        return False, None
    state[0] = end_idx
    state[1] = end_off
    if raw_start is None or raw_end is None:
        return True, None
    return True, (raw_start, raw_end, pieces)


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

    html_leaf_ids: set[int] = set()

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
                    if token.type == "html_inline":
                        html_leaf_ids.add(id(node))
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
    all_blocks, _flat_spans, _image_spans = body_block_spans(markdown)
    resolved = resolve_tree_blocks(root, all_blocks)
    if resolved is None:
        if not root["content"]:
            root["content"] = [{"type": "paragraph", "content": []}]
        return root
    blocks, filter_body = resolved
    block_idx = 0
    cursor = body_offset
    unique = {(m["start"], m["end"], m["mark"]["type"], m["mark"].get("attrs", {}).get("color")): m for m in preserved}
    intervals = sorted(unique.values(), key=lambda m: (m["start"], m["end"]))
    interval_index, active = 0, []

    def restore(
        node,
        in_code_block: bool = False,
        cur_block: dict | None = None,
        cur_state: list[int] | None = None,
        cur_img_box: list[int] | None = None,
        cur_failed: list[bool] | None = None,
    ):
        nonlocal cursor, interval_index, active, block_idx
        ntype = node.get("type")
        if ntype == "frontmatter":
            return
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
        next_code_block = in_code_block or ntype == "codeBlock"
        children = []
        for child in node.get("content", []):
            ctype = child.get("type")
            if ctype == "image":
                if cur_block is not None and cur_img_box is not None and cur_failed is not None:
                    blk_imgs = cur_block["image_spans"]
                    if not cur_block["unprovable"] and cur_img_box[0] < len(blk_imgs):
                        cursor = max(cursor, blk_imgs[cur_img_box[0]][1])
                        cur_img_box[0] += 1
                    else:
                        cur_failed[0] = True
                children.append(child)
                continue
            if ctype == "hardBreak":
                if cur_block is not None and cur_state is not None and not cur_block["unprovable"]:
                    skip_pending_softbreak(cur_block["runs"], cur_state)
                children.append(child)
                continue
            if ctype != "text":
                restore(child, next_code_block, cur_block, cur_state, cur_img_box, cur_failed)
                children.append(child)
                continue
            if id(child) in html_leaf_ids:
                children.append(child)
                continue
            text = child["text"]
            has_code_mark = any(m.get("type") == "code" for m in child.get("marks", []))
            if cur_block is None or cur_state is None or cur_failed is None or cur_block["unprovable"] or cur_failed[0]:
                children.append(child)
                continue
            allowed = (
                _CODE_BLOCK_ALLOWED
                if next_code_block
                else (_CODE_INLINE_ALLOWED if has_code_mark else _INLINE_TEXT_ALLOWED)
            )
            if should_skip_html_tag_leaf(text, cur_block["runs"], cur_state, allowed):
                children.append(child)
                continue
            matched, provable = locate_in_runs(cur_block["runs"], text, cursor, allowed, cur_state)
            if not matched:
                cur_failed[0] = True
                children.append(child)
                continue
            if provable is None:
                children.append(child)
                continue
            start, end, pieces = provable
            cursor = end
            active = [m for m in active if m["end"] > start]
            while interval_index < len(intervals) and intervals[interval_index]["start"] < end:
                candidate = intervals[interval_index]
                if candidate["end"] > start:
                    active.append(candidate)
                interval_index += 1
            t_len = len(text)
            events: dict[int, list[tuple[tuple[str, str | None], int]]] = {0: [], t_len: []}
            definitions: dict[tuple[str, str | None], dict] = {}
            for mark in active:
                ms, me = mark["start"], mark["end"]
                key = (mark["mark"]["type"], mark["mark"].get("attrs", {}).get("color"))
                for dec_s, dec_e, raw_s, raw_e, atomic in pieces:
                    if atomic:
                        if ms <= raw_s and me >= raw_e:
                            definitions[key] = mark["mark"]
                            events.setdefault(dec_s, []).append((key, 1))
                            events.setdefault(dec_e, []).append((key, -1))
                    else:
                        ol = raw_s if raw_s > ms else ms
                        or_ = raw_e if raw_e < me else me
                        if ol < or_:
                            dl = dec_s + (ol - raw_s)
                            dr = dec_s + (or_ - raw_s)
                            definitions[key] = mark["mark"]
                            events.setdefault(dl, []).append((key, 1))
                            events.setdefault(dr, []).append((key, -1))
            boundaries, counts = sorted(events), {}
            part_nodes: list[dict] = []
            for left, right in zip(boundaries, boundaries[1:], strict=False):
                for key, delta in events[left]:
                    counts[key] = counts.get(key, 0) + delta
                part = {"type": "text", "text": text[left:right]}
                marks = copy.deepcopy(child.get("marks", []))
                for key, count in counts.items():
                    if count > 0 and definitions[key] not in marks:
                        marks.append(copy.deepcopy(definitions[key]))
                if marks:
                    part["marks"] = marks
                if part_nodes and part_nodes[-1].get("marks") == part.get("marks"):
                    part_nodes[-1]["text"] += part["text"]
                else:
                    part_nodes.append(part)
            children.extend(part_nodes)
        node["content"] = children

    restore(root)
    if not root["content"]:
        root["content"] = [{"type": "paragraph", "content": []}]
    return root
