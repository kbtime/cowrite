import {diffArrays} from 'diff'
import {looksLikeYamlFrontmatter} from './editor'

export type MarkdownBlock = {
  text: string
  start: number
  end: number
  cpStart: number
  cpEnd: number
  paragraph: number
}

export type ContextSegment = {
  kind: 'context'
  id: string
  count: number
  startParagraph: number
  endParagraph: number
  text: string
}

export type DiffHunk = {
  kind: 'hunk'
  id: string
  hunkKind: 'modify' | 'insert' | 'delete'
  paragraph: number
  cpStart: number
  cpEnd: number
  spliceStart: number
  spliceEnd: number
  replacement: string
  before: string
  after: string
}

export type DiffSegment = ContextSegment | DiffHunk

const cpLen = (text: string) => Array.from(text).length

/** Split Markdown into block units while preserving exact UTF-16 and code-point offsets. */
export function splitMarkdownBlocks(text: string): MarkdownBlock[] {
  if (!text) return []
  const lines: {start: number; contentEnd: number; end: number; raw: string}[] = []
  let pos = 0
  while (pos < text.length) {
    const nl = text.indexOf('\n', pos)
    if (nl < 0) {
      const hasCr = text.endsWith('\r')
      const contentEnd = hasCr ? text.length - 1 : text.length
      lines.push({start: pos, contentEnd, end: text.length, raw: text.slice(pos, contentEnd)})
      break
    }
    const contentEnd = nl > pos && text[nl - 1] === '\r' ? nl - 1 : nl
    lines.push({start: pos, contentEnd, end: nl + 1, raw: text.slice(pos, contentEnd)})
    pos = nl + 1
  }

  const blocks: {start: number; end: number}[] = []
  let idx = 0

  // Keep YAML frontmatter at document start as one atomic block (supports BOM, leading blank lines, ---/...).
  let fmStart = 0
  while (fmStart < lines.length) {
    const rawFirst = fmStart === 0 ? lines[fmStart]!.raw.replace(/^\uFEFF/, '') : lines[fmStart]!.raw
    if (/^[ \t]*$/.test(rawFirst)) {
      fmStart += 1
      continue
    }
    if (/^---[ \t]*$/.test(rawFirst)) {
      let endIdx = -1
      for (let k = fmStart + 1; k < lines.length; k += 1) {
        if (/^(?:---|(?:\.\.\.))[ \t]*$/.test(lines[k]!.raw)) {
          endIdx = k
          break
        }
      }
      if (endIdx > fmStart) {
        const fmBody =
          endIdx === fmStart + 1
            ? undefined
            : lines
                .slice(fmStart + 1, endIdx)
                .map((l) => l.raw)
                .join('\n')
        if (looksLikeYamlFrontmatter(fmBody)) {
          blocks.push({start: lines[fmStart]!.start, end: lines[endIdx]!.contentEnd})
          idx = endIdx + 1
        }
      }
    }
    break
  }

  while (idx < lines.length) {
    const line = lines[idx]!
    if (/^[ \t]*$/.test(line.raw)) {
      idx += 1
      continue
    }

    const fenceMatch = line.raw.match(/^ {0,3}(`{3,}|~{3,})/)
    if (fenceMatch) {
      const fenceChar = fenceMatch[1]![0]!
      const fenceLen = fenceMatch[1]!.length
      const closeRe = new RegExp(`^ {0,3}${fenceChar}{${fenceLen},}[ \\t]*$`)
      const start = line.start
      let endIdx = idx
      idx += 1
      while (idx < lines.length) {
        endIdx = idx
        if (closeRe.test(lines[idx]!.raw)) {
          idx += 1
          break
        }
        idx += 1
      }
      blocks.push({start, end: lines[endIdx]!.contentEnd})
      continue
    }

    const start = line.start
    let endIdx = idx
    idx += 1
    while (idx < lines.length) {
      const next = lines[idx]!
      if (/^[ \t]*$/.test(next.raw)) break
      if (/^ {0,3}(`{3,}|~{3,})/.test(next.raw)) break
      endIdx = idx
      idx += 1
    }
    blocks.push({start, end: lines[endIdx]!.contentEnd})
  }

  const result: MarkdownBlock[] = []
  let prevOffset = 0
  let cpOffset = 0
  for (let i = 0; i < blocks.length; i += 1) {
    const {start, end} = blocks[i]!
    cpOffset += cpLen(text.slice(prevOffset, start))
    const cpStart = cpOffset
    const slice = text.slice(start, end)
    cpOffset += cpLen(slice)
    prevOffset = end
    result.push({text: slice, start, end, cpStart, cpEnd: cpOffset, paragraph: i + 1})
  }
  return result
}

export type DiffParagraphOptions = {
  timeout?: number
  maxEditLength?: number
}

/** Group block-level differences into collapsible unchanged context runs and actionable hunks. */
export function diffParagraphHunks(before: string, after: string, options: DiffParagraphOptions = {}): DiffSegment[] {
  const oldBlocks = splitMarkdownBlocks(before)
  if (before === after) {
    if (!before) return []
    return [
      {
        kind: 'context',
        id: 'ctx-0',
        count: Math.max(1, oldBlocks.length),
        startParagraph: 1,
        endParagraph: Math.max(1, oldBlocks.length),
        text: before,
      },
    ]
  }

  const eol = before.includes('\r\n') ? '\r\n' : '\n'
  const blankSep = eol + eol
  const newBlocks = splitMarkdownBlocks(after)
  const minBlocks = Math.min(oldBlocks.length, newBlocks.length)
  let prefixCount = 0
  while (prefixCount < minBlocks && oldBlocks[prefixCount]!.text === newBlocks[prefixCount]!.text) {
    prefixCount += 1
  }
  let suffixCount = 0
  const maxSuffix = minBlocks - prefixCount
  while (
    suffixCount < maxSuffix &&
    oldBlocks[oldBlocks.length - 1 - suffixCount]!.text === newBlocks[newBlocks.length - 1 - suffixCount]!.text
  ) {
    suffixCount += 1
  }
  const midOld = oldBlocks.slice(prefixCount, oldBlocks.length - suffixCount)
  const midNew = newBlocks.slice(prefixCount, newBlocks.length - suffixCount)
  const parts: Array<{value: string[]; added?: boolean; removed?: boolean}> = []
  if (prefixCount > 0) {
    parts.push({value: oldBlocks.slice(0, prefixCount).map((b) => b.text)})
  }
  if (midOld.length === 0 && midNew.length > 0) {
    parts.push({value: midNew.map((b) => b.text), added: true})
  } else if (midNew.length === 0 && midOld.length > 0) {
    parts.push({value: midOld.map((b) => b.text), removed: true})
  } else if (midOld.length > 0 && midNew.length > 0) {
    const oldTexts = midOld.map((b) => b.text)
    const newTexts = midNew.map((b) => b.text)
    const midParts = diffArrays(oldTexts, newTexts, {
      timeout: options.timeout ?? 30,
      maxEditLength: options.maxEditLength ?? 400,
    })
    if (midParts === undefined) {
      // Budget exceeded: return a faithful slice-based diff preserving exact boundary whitespace.
      let effectivePrefix = prefixCount
      let effectiveSuffix = suffixCount
      let spliceStart = effectivePrefix > 0 ? oldBlocks[effectivePrefix - 1]!.end : 0
      let spliceEnd = effectiveSuffix > 0 ? oldBlocks[oldBlocks.length - effectiveSuffix]!.start : before.length
      let afterStart = effectivePrefix > 0 ? newBlocks[effectivePrefix - 1]!.end : 0
      let afterEnd = effectiveSuffix > 0 ? newBlocks[newBlocks.length - effectiveSuffix]!.start : after.length
      if (before.slice(0, spliceStart) !== after.slice(0, afterStart)) {
        effectivePrefix = 0
        spliceStart = 0
        afterStart = 0
      }
      if (before.slice(spliceEnd) !== after.slice(afterEnd)) {
        effectiveSuffix = 0
        spliceEnd = before.length
        afterEnd = after.length
      }
      const fallback: DiffSegment[] = []
      let fSeq = 0
      if (effectivePrefix > 0) {
        const firstP = oldBlocks[0]!
        const lastP = oldBlocks[effectivePrefix - 1]!
        fallback.push({
          kind: 'context',
          id: `ctx-${fSeq++}-0`,
          count: effectivePrefix,
          startParagraph: firstP.paragraph,
          endParagraph: lastP.paragraph,
          text: before.slice(firstP.start, lastP.end),
        })
      }
      const firstOld = oldBlocks[effectivePrefix]
      const lastOld = oldBlocks[oldBlocks.length - effectiveSuffix - 1]
      const replacement = after.slice(afterStart, afterEnd)
      const oldSlice = before.slice(spliceStart, spliceEnd)
      const hunkKind: DiffHunk['hunkKind'] =
        oldSlice && replacement ? 'modify' : replacement ? 'insert' : 'delete'
      fallback.push({
        kind: 'hunk',
        id: `h-fallback-${fSeq++}-${effectivePrefix}-${oldBlocks.length - effectiveSuffix}-${effectivePrefix}-${newBlocks.length - effectiveSuffix}`,
        hunkKind,
        paragraph: firstOld ? firstOld.paragraph : 1,
        cpStart: firstOld ? firstOld.cpStart : cpLen(before.slice(0, spliceStart)),
        cpEnd: lastOld ? lastOld.cpEnd : cpLen(before.slice(0, spliceEnd)),
        spliceStart,
        spliceEnd,
        replacement,
        before: oldSlice,
        after: replacement,
      })
      if (effectiveSuffix > 0) {
        const firstS = oldBlocks[oldBlocks.length - effectiveSuffix]!
        const lastS = oldBlocks[oldBlocks.length - 1]!
        fallback.push({
          kind: 'context',
          id: `ctx-${fSeq++}-${oldBlocks.length - effectiveSuffix}`,
          count: effectiveSuffix,
          startParagraph: firstS.paragraph,
          endParagraph: lastS.paragraph,
          text: before.slice(firstS.start, lastS.end),
        })
      }
      return fallback
    } else {
      parts.push(...midParts)
    }
  }
  if (suffixCount > 0) {
    parts.push({value: oldBlocks.slice(oldBlocks.length - suffixCount).map((b) => b.text)})
  }

  const segments: DiffSegment[] = []
  let i = 0
  let j = 0
  let pIdx = 0
  let seq = 0

  while (pIdx < parts.length) {
    const part = parts[pIdx]!
    const count = part.value.length
    if (!part.added && !part.removed) {
      const startBlock = oldBlocks[i]!
      const endBlock = oldBlocks[i + count - 1]!
      segments.push({
        kind: 'context',
        id: `ctx-${seq++}-${i}`,
        count,
        startParagraph: startBlock.paragraph,
        endParagraph: endBlock.paragraph,
        text: before.slice(startBlock.start, endBlock.end),
      })
      i += count
      j += count
      pIdx += 1
      continue
    }

    let removedCount = 0
    let addedCount = 0
    while (pIdx < parts.length && (parts[pIdx]!.added || parts[pIdx]!.removed)) {
      const cur = parts[pIdx]!
      if (cur.removed) removedCount += cur.value.length
      if (cur.added) addedCount += cur.value.length
      pIdx += 1
    }

    const i1 = i
    const i2 = i + removedCount
    const j1 = j
    const j2 = j + addedCount
    i = i2
    j = j2

    if (removedCount > 0 && addedCount > 0) {
      const firstOld = oldBlocks[i1]!
      const lastOld = oldBlocks[i2 - 1]!
      const replacement = after.slice(newBlocks[j1]!.start, newBlocks[j2 - 1]!.end)
      segments.push({
        kind: 'hunk',
        id: `h-${seq++}-${i1}-${i2}-${j1}-${j2}`,
        hunkKind: 'modify',
        paragraph: firstOld.paragraph,
        cpStart: firstOld.cpStart,
        cpEnd: lastOld.cpEnd,
        spliceStart: firstOld.start,
        spliceEnd: lastOld.end,
        replacement,
        before: before.slice(firstOld.start, lastOld.end),
        after: replacement,
      })
    } else if (removedCount > 0) {
      const firstOld = oldBlocks[i1]!
      const lastOld = oldBlocks[i2 - 1]!
      let spliceStart = firstOld.start
      let spliceEnd = lastOld.end
      if (i2 < oldBlocks.length) {
        spliceEnd = oldBlocks[i2]!.start
      } else if (i1 > 0) {
        spliceStart = oldBlocks[i1 - 1]!.end
      }
      segments.push({
        kind: 'hunk',
        id: `h-${seq++}-${i1}-${i2}-${j1}-${j2}`,
        hunkKind: 'delete',
        paragraph: firstOld.paragraph,
        cpStart: firstOld.cpStart,
        cpEnd: lastOld.cpEnd,
        spliceStart,
        spliceEnd,
        replacement: '',
        before: before.slice(firstOld.start, lastOld.end),
        after: '',
      })
    } else if (addedCount > 0) {
      const inserted = after.slice(newBlocks[j1]!.start, newBlocks[j2 - 1]!.end)
      if (i1 === 0) {
        if (oldBlocks.length > 0) {
          const first = oldBlocks[0]!
          segments.push({
            kind: 'hunk',
            id: `h-${seq++}-${i1}-${i2}-${j1}-${j2}`,
            hunkKind: 'insert',
            paragraph: 1,
            cpStart: first.cpStart,
            cpEnd: first.cpStart,
            spliceStart: first.start,
            spliceEnd: first.start,
            replacement: `${inserted}${blankSep}`,
            before: '',
            after: inserted,
          })
        } else {
          segments.push({
            kind: 'hunk',
            id: `h-${seq++}-${i1}-${i2}-${j1}-${j2}`,
            hunkKind: 'insert',
            paragraph: 1,
            cpStart: 0,
            cpEnd: 0,
            spliceStart: 0,
            spliceEnd: 0,
            replacement: inserted,
            before: '',
            after: inserted,
          })
        }
      } else {
        const anchor = oldBlocks[i1 - 1]!
        segments.push({
          kind: 'hunk',
          id: `h-${seq++}-${i1}-${i2}-${j1}-${j2}`,
          hunkKind: 'insert',
          paragraph: anchor.paragraph,
          cpStart: anchor.cpEnd,
          cpEnd: anchor.cpEnd,
          spliceStart: anchor.end,
          spliceEnd: anchor.end,
          replacement: `${blankSep}${inserted}`,
          before: '',
          after: inserted,
        })
      }
    }
  }

  // Fallback for whitespace-only differences outside block boundaries.
  if (!segments.some((seg) => seg.kind === 'hunk')) {
    return [
      {
        kind: 'hunk',
        id: 'h-ws-0',
        hunkKind: 'modify',
        paragraph: 1,
        cpStart: 0,
        cpEnd: cpLen(before),
        spliceStart: 0,
        spliceEnd: before.length,
        replacement: after,
        before,
        after,
      },
    ]
  }

  return segments
}

/** Apply selected non-overlapping hunks right-to-left onto the original text. */
export function applySelectedHunks(original: string, hunks: DiffHunk[], selectedIds: Set<string>): string {
  const chosen = hunks
    .filter((h) => selectedIds.has(h.id))
    .sort((a, b) => b.spliceStart - a.spliceStart || b.spliceEnd - a.spliceEnd)
  let result = original
  for (const hunk of chosen) {
    result = result.slice(0, hunk.spliceStart) + hunk.replacement + result.slice(hunk.spliceEnd)
  }
  return result
}

/**
 * Compute partial_text and remaining_proposal_text for a partial full_doc accept.
 * Accepted hunks are present in both outputs (so they produce 0 diff next round),
 * skipped hunks are omitted from both (so they stay reverted and never reappear),
 * and only pendingIds remain as diffs between partialText and remainingProposalText.
 */
export function buildPartialAccept(
  base: string,
  hunks: DiffHunk[],
  acceptedIds: Set<string>,
  skippedIds: Set<string> = new Set(),
): {partialText: string; remainingProposalText: string; pendingIds: string[]} {
  const pendingIds = hunks
    .filter((h) => !acceptedIds.has(h.id) && !skippedIds.has(h.id))
    .map((h) => h.id)
  const partialText = applySelectedHunks(base, hunks, acceptedIds)
  if (pendingIds.length === 0) {
    return {partialText, remainingProposalText: partialText, pendingIds: []}
  }
  const remainingProposalText = applySelectedHunks(base, hunks, new Set([...acceptedIds, ...pendingIds]))
  return {partialText, remainingProposalText, pendingIds}
}
