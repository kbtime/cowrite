/** Strip only CoWrite review wrappers and internal comments outside frontmatter and code. */

const FRONTMATTER_RE = /^(?:\uFEFF)?(?:[ \t]*\r?\n)*---[ \t]*\r?\n(?:([\s\S]*?)\r?\n)?(---|(?:\.\.\.))[ \t]*(?:\r?\n|$)/
const YAML_KEY_RE = /^(?:[A-Za-z0-9_.\u4e00-\u9fff\u00a0-\uffff][^:\r\n]*?|"(?:[^"\\]|\\.)+"|'(?:[^']|'')+')[ \t]*:(?:[ \t]|$)/
const COWRITE_COMMENT_RE = /<!--\s*cowrite[\s\S]*?-->/g
const REVIEW_TAG_RE = /<(\/?)(span|mark|u)(?=[\s>/])((?:"[^"]*"|'[^']*'|[^>"'])*)>/gi
const HTML_ATTR_RE = /([A-Za-z_:][A-Za-z0-9_.:-]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/y
const REVIEW_STYLE_PROPS = new Set([
  'color',
  'background',
  'background-color',
  'text-decoration',
  'text-decoration-color',
  'text-decoration-style',
  'text-decoration-line',
])
const REVIEW_BG_VALUES = new Set([
  '#ffe0db',
  '#ffef9f',
  '#ccf1dd',
  'rgb(255,224,219)',
  'rgb(255,239,159)',
  'rgb(204,241,221)',
])
const REVIEW_COLOR_VALUES = new Set(['red', '#ad3434', '#dc2626', 'rgb(173,52,52)', 'rgb(220,38,38)'])
const REVIEW_DECO_COLOR_VALUES = new Set(['#ad3434', 'rgb(173,52,52)'])
const REVIEW_DECO_LINE_VALUES = new Set(['underline'])
const REVIEW_DECO_STYLE_VALUES = new Set(['wavy', 'solid'])
const REVIEW_CLASS_TOKENS = new Set(['co-wavy', 'co-anchor', 'co-mark'])

function advanceFlowDepth(text: string, depth: number): number {
  let inSingle = false
  let inDouble = false
  let prev = ''
  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i]!
    if (ch === "'" && !inDouble) inSingle = !inSingle
    else if (ch === '"' && !inSingle && prev !== '\\') inDouble = !inDouble
    else if (!inSingle && !inDouble) {
      if (ch === '[' || ch === '{') depth += 1
      else if (ch === ']' || ch === '}') depth = Math.max(0, depth - 1)
    }
    prev = ch
  }
  return depth
}

function looksLikeYamlFrontmatter(body: string | undefined): boolean {
  if (body === undefined || !body.trim()) return true
  let hasKey = false
  let inBlockScalar = false
  let blockIndent = 0
  let flowDepth = 0
  for (const line of body.split(/\r?\n/)) {
    if (!line.trim()) continue
    const indent = (line.match(/^[ \t]*/) || [''])[0].length
    if (inBlockScalar) {
      if (indent > blockIndent) continue
      inBlockScalar = false
    }
    if (flowDepth > 0) {
      flowDepth = advanceFlowDepth(line, flowDepth)
      continue
    }
    if (/^[ \t]*#/.test(line)) continue
    if (indent > 0) continue
    if (/^-[ \t]*(?:$|.+)/.test(line)) {
      if (!hasKey) return false
      continue
    }
    const keyMatch = YAML_KEY_RE.exec(line)
    if (keyMatch) {
      hasKey = true
      const rest = line.slice(keyMatch[0].length).trim()
      if (/^[|>][+-]?\d*[+-]?(?:\s+#.*)?$/.test(rest)) {
        inBlockScalar = true
        blockIndent = indent
      } else {
        flowDepth = advanceFlowDepth(rest, 0)
      }
      continue
    }
    return false
  }
  return hasKey
}

function extractFrontmatterRaw(markdown: string): [string, string] {
  const match = FRONTMATTER_RE.exec(markdown)
  if (!match || !looksLikeYamlFrontmatter(match[1])) return ['', markdown]
  return [match[0], markdown.slice(match[0].length)]
}

function parseHtmlAttrs(attrStr: string): Array<[string, string]> | null {
  let s = attrStr.trim()
  if (s.endsWith('/')) s = s.slice(0, -1).trim()
  if (!s) return []
  const attrs: Array<[string, string]> = []
  let pos = 0
  while (pos < s.length) {
    while (pos < s.length && /\s/.test(s[pos]!)) pos += 1
    if (pos >= s.length) break
    HTML_ATTR_RE.lastIndex = pos
    const match = HTML_ATTR_RE.exec(s)
    if (!match) return null
    const name = match[1]!.toLowerCase()
    const value = match[2] ?? match[3] ?? match[4] ?? ''
    attrs.push([name, value])
    pos = HTML_ATTR_RE.lastIndex
  }
  return attrs
}

function isReviewStyle(styleVal: string): boolean {
  const parts = styleVal.split(';').map((p) => p.trim()).filter(Boolean)
  if (!parts.length) return false
  for (const decl of parts) {
    const colon = decl.indexOf(':')
    if (colon < 0) return false
    const prop = decl.slice(0, colon).trim().toLowerCase()
    const rawVal = decl.slice(colon + 1).trim()
    const val = rawVal.toLowerCase().replace(/\s+/g, '')
    if (!REVIEW_STYLE_PROPS.has(prop) || !val) return false
    if (prop === 'background' || prop === 'background-color') {
      if (!REVIEW_BG_VALUES.has(val)) return false
    } else if (prop === 'color') {
      if (!REVIEW_COLOR_VALUES.has(val)) return false
    } else if (prop === 'text-decoration-line') {
      if (!REVIEW_DECO_LINE_VALUES.has(val)) return false
    } else if (prop === 'text-decoration-style') {
      if (!REVIEW_DECO_STYLE_VALUES.has(val)) return false
    } else if (prop === 'text-decoration-color') {
      if (!REVIEW_DECO_COLOR_VALUES.has(val)) return false
    } else if (prop === 'text-decoration') {
      const tokens = rawVal.toLowerCase().split(/\s+/).filter(Boolean)
      if (!tokens.length || !tokens.includes('underline')) return false
      for (const tok of tokens) {
        const compact = tok.replace(/\s+/g, '')
        if (compact !== 'underline' && compact !== 'wavy' && compact !== 'solid' && !REVIEW_DECO_COLOR_VALUES.has(compact)) {
          return false
        }
      }
    }
  }
  return true
}

function isReviewOpenTag(tagLower: string, attrStr: string): boolean {
  const attrs = parseHtmlAttrs(attrStr)
  if (attrs === null) return false
  const map = new Map<string, string>(attrs)
  if (tagLower === 'span') {
    if (!attrs.length) return false
    const allowed = new Set(['style', 'class', 'data-cowrite-mark', 'data-wavy-underline', 'data-annotation-id'])
    for (const name of map.keys()) {
      if (!allowed.has(name)) return false
    }
    if (map.has('data-cowrite-mark') || map.has('data-wavy-underline') || map.has('data-annotation-id')) return true
    if (map.has('class')) {
      const tokens = map.get('class')!.split(/\s+/).filter(Boolean)
      if (!tokens.length || tokens.some((tok) => !REVIEW_CLASS_TOKENS.has(tok))) return false
    }
    if (map.has('style') && !isReviewStyle(map.get('style')!)) return false
    return map.has('class') || map.has('style')
  }
  if (tagLower === 'mark') {
    if (!attrs.length) return true
    const allowed = new Set(['style', 'data-color', 'data-cowrite-mark'])
    for (const name of map.keys()) {
      if (!allowed.has(name)) return false
    }
    if (map.has('data-color')) {
      const dc = map.get('data-color')!.trim().toLowerCase().replace(/\s+/g, '')
      if (!REVIEW_BG_VALUES.has(dc)) return false
    }
    if (map.has('style') && !isReviewStyle(map.get('style')!)) return false
    return true
  }
  if (tagLower === 'u') {
    if (!attrs.length) return true
    const allowed = new Set(['style', 'data-cowrite-mark'])
    for (const name of map.keys()) {
      if (!allowed.has(name)) return false
    }
    if (map.has('style') && !isReviewStyle(map.get('style')!)) return false
    return true
  }
  return false
}

function stripTagsInProse(text: string, stacks: Record<'span' | 'mark' | 'u', boolean[]>): string {
  const noComments = text.replace(COWRITE_COMMENT_RE, '')
  let out = ''
  let pos = 0
  REVIEW_TAG_RE.lastIndex = 0
  for (let m = REVIEW_TAG_RE.exec(noComments); m !== null; m = REVIEW_TAG_RE.exec(noComments)) {
    out += noComments.slice(pos, m.index)
    const isClose = m[1] === '/'
    const tag = m[2]!.toLowerCase() as 'span' | 'mark' | 'u'
    const attrStr = m[3] || ''
    if (isClose) {
      if (stacks[tag].length > 0) {
        if (!stacks[tag].pop()) out += m[0]
      } else {
        out += m[0]
      }
    } else {
      const isReview = isReviewOpenTag(tag, attrStr)
      const selfClosing = attrStr.trimEnd().endsWith('/')
      if (!selfClosing) stacks[tag].push(isReview)
      if (!isReview) out += m[0]
    }
    pos = REVIEW_TAG_RE.lastIndex
  }
  out += noComments.slice(pos)
  return out
}

function splitLinesKeepEnds(text: string): string[] {
  if (!text) return []
  const lines: string[] = []
  let pos = 0
  while (pos < text.length) {
    const nl = text.indexOf('\n', pos)
    if (nl < 0) {
      lines.push(text.slice(pos))
      break
    }
    lines.push(text.slice(pos, nl + 1))
    pos = nl + 1
  }
  return lines
}

function escapeRegExp(ch: string): string {
  return ch.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

export function stripReviewMarks(markdown: string): string {
  const [frontmatter, body] = extractFrontmatterRaw(markdown)
  const out: string[] = []
  if (frontmatter) out.push(frontmatter)

  const lines = splitLinesKeepEnds(body)
  let inFence = false
  let fenceChar = ''
  let fenceLen = 0
  let inIndentedCode = false
  let prevBlank = true
  let proseBuf = ''

  const flushProse = () => {
    if (!proseBuf) return
    const chunk = proseBuf
    proseBuf = ''
    const stacks: Record<'span' | 'mark' | 'u', boolean[]> = { span: [], mark: [], u: [] }
    let pos = 0
    let plainStart = 0
    while (pos < chunk.length) {
      if (chunk[pos] === '`') {
        let tickEnd = pos
        while (tickEnd < chunk.length && chunk[tickEnd] === '`') tickEnd += 1
        const ticks = chunk.slice(pos, tickEnd)
        const blankMatch = /\r?\n[ \t]*\r?\n/.exec(chunk.slice(tickEnd))
        const searchLimit = blankMatch ? tickEnd + blankMatch.index : chunk.length
        let closePos = tickEnd
        let foundClose = -1
        while (closePos < searchLimit) {
          const idx = chunk.indexOf(ticks, closePos)
          if (idx < 0 || idx >= searchLimit) break
          const beforeOk = idx === tickEnd || chunk[idx - 1] !== '`'
          const afterOk = idx + ticks.length >= searchLimit || chunk[idx + ticks.length] !== '`'
          if (beforeOk && afterOk) {
            foundClose = idx + ticks.length
            break
          }
          closePos = idx + 1
          while (closePos < searchLimit && chunk[closePos] === '`') closePos += 1
        }
        if (foundClose >= 0) {
          if (pos > plainStart) out.push(stripTagsInProse(chunk.slice(plainStart, pos), stacks))
          out.push(chunk.slice(pos, foundClose))
          pos = foundClose
          plainStart = pos
          continue
        }
        pos = tickEnd
        continue
      }
      pos += 1
    }
    if (plainStart < chunk.length) out.push(stripTagsInProse(chunk.slice(plainStart), stacks))
  }

  for (const line of lines) {
    const stripped = line.replace(/\r?\n$/, '')
    const isBlank = !stripped.trim()
    if (inFence) {
      out.push(line)
      const closeRe = new RegExp(`^ {0,3}${escapeRegExp(fenceChar)}{${fenceLen},}[ \\t]*$`)
      if (closeRe.test(stripped)) {
        inFence = false
        prevBlank = false
      }
      continue
    }
    if (inIndentedCode) {
      if (isBlank || stripped.startsWith('    ') || stripped.startsWith('\t')) {
        out.push(line)
        prevBlank = isBlank
        continue
      }
      inIndentedCode = false
    }
    const fenceMatch = /^ {0,3}(`{3,}|~{3,})/.exec(stripped)
    if (fenceMatch) {
      flushProse()
      inFence = true
      fenceChar = fenceMatch[1]![0]!
      fenceLen = fenceMatch[1]!.length
      prevBlank = false
      out.push(line)
      continue
    }
    if (prevBlank && /^(?: {4}|\t)\S/.test(stripped)) {
      flushProse()
      inIndentedCode = true
      prevBlank = false
      out.push(line)
      continue
    }
    proseBuf += line
    prevBlank = isBlank
  }
  flushProse()
  return out.join('')
}
