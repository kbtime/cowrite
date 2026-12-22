import type { TagCount } from './types'

export const DESKTOP_QUICK_TAG_LIMIT = 5
export const MOBILE_QUICK_TAG_LIMIT = 5
export const MOBILE_SHORT_QUICK_TAG_LIMIT = 2

export const TAG_POPOVER_WIDTH = 344
export const TAG_POPOVER_MAX_HEIGHT = 460
export const TAG_POPOVER_MARGIN = 12
export const TAG_POPOVER_GAP = 10

export const MOBILE_SHORT_WIDTH = 359
export const MOBILE_SHORT_HEIGHT = 640
export const MOBILE_KEYBOARD_HEIGHT = 540

export interface QuickTagItem {
  name: string
  count: number
  selected: boolean
  missingInScope: boolean
}

export interface TagHighlightPart {
  text: string
  match: boolean
}

export interface AnchorRect {
  left: number
  right: number
  top: number
  bottom: number
}

export interface ViewportSize {
  width: number
  height: number
}

export interface PopoverBox {
  top: number
  left: number
  width: number
  maxHeight: number
}

export function normalizeTagKey(name: string): string {
  return name.trim().toLowerCase()
}

export function isSameTag(a: string, b: string): boolean {
  const keyA = normalizeTagKey(a)
  if (!keyA) return false
  return keyA === normalizeTagKey(b)
}

export function sortTags(tags: readonly TagCount[]): TagCount[] {
  return [...tags].sort((a, b) => b.count - a.count || a.name.localeCompare(b.name, 'zh-CN'))
}

export function filterTags(sortedTags: readonly TagCount[], query: string): TagCount[] {
  const q = query.trim().toLowerCase()
  if (!q) return [...sortedTags]
  return sortedTags.filter((tag) => tag.name.toLowerCase().includes(q))
}

export function buildQuickTags(
  sortedTags: readonly TagCount[],
  selectedTag: string,
  maxRows: number,
): QuickTagItem[] {
  if (maxRows <= 0) return []
  const sel = selectedTag.trim()
  if (!sel) {
    return sortedTags.slice(0, maxRows).map((tag) => ({
      name: tag.name,
      count: tag.count,
      selected: false,
      missingInScope: false,
    }))
  }

  const matched = sortedTags.find((tag) => isSameTag(tag.name, sel))
  const result: QuickTagItem[] = []

  if (matched) {
    result.push({
      name: matched.name,
      count: matched.count,
      selected: true,
      missingInScope: false,
    })
  } else {
    result.push({
      name: sel,
      count: 0,
      selected: true,
      missingInScope: true,
    })
  }

  for (const tag of sortedTags) {
    if (result.length >= maxRows) break
    if (isSameTag(tag.name, sel)) continue
    result.push({
      name: tag.name,
      count: tag.count,
      selected: false,
      missingInScope: false,
    })
  }

  return result
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

export function highlightTagName(name: string, query: string): TagHighlightPart[] {
  const clean = query.trim()
  if (!clean) return [{ text: name, match: false }]
  const regex = new RegExp(`(${escapeRegExp(clean)})`, 'gi')
  const parts = name.split(regex).filter((part) => part.length > 0)
  if (parts.length <= 1 && !name.toLowerCase().includes(clean.toLowerCase())) {
    return [{ text: name, match: false }]
  }
  const lowerClean = clean.toLowerCase()
  return parts.map((text) => ({
    text,
    match: text.toLowerCase() === lowerClean,
  }))
}

export function isShortMobileViewport(width: number, height: number): boolean {
  return width <= MOBILE_SHORT_WIDTH || height <= MOBILE_SHORT_HEIGHT
}

export function computeTagPopoverPosition(anchor: AnchorRect, viewport: ViewportSize): PopoverBox {
  const width = Math.min(TAG_POPOVER_WIDTH, Math.max(220, viewport.width - TAG_POPOVER_MARGIN * 2))
  const maxHeight = Math.min(TAG_POPOVER_MAX_HEIGHT, Math.max(180, viewport.height - TAG_POPOVER_MARGIN * 2))

  let left = anchor.right + TAG_POPOVER_GAP
  if (left + width > viewport.width - TAG_POPOVER_MARGIN) {
    const leftCandidate = anchor.left - width - TAG_POPOVER_GAP
    if (leftCandidate >= TAG_POPOVER_MARGIN) {
      left = leftCandidate
    } else {
      left = Math.min(
        Math.max(TAG_POPOVER_MARGIN, left),
        Math.max(TAG_POPOVER_MARGIN, viewport.width - width - TAG_POPOVER_MARGIN),
      )
    }
  }
  left = Math.max(TAG_POPOVER_MARGIN, left)

  let top = anchor.top - 48
  if (top + maxHeight > viewport.height - TAG_POPOVER_MARGIN) {
    top = viewport.height - maxHeight - TAG_POPOVER_MARGIN
  }
  top = Math.max(TAG_POPOVER_MARGIN, top)

  return {
    top: Math.round(top),
    left: Math.round(left),
    width: Math.round(width),
    maxHeight: Math.round(maxHeight),
  }
}
