import type { MarkKey, MarkSemanticBrief, MarkSemanticItem, MarkSemanticsMap } from './types'

export const MAX_MARK_LABEL_LEN = 20
export const MAX_MARK_INSTRUCTION_LEN = 160

export const MARK_KEYS: readonly MarkKey[] = [
  'red',
  'yellow',
  'green',
  'bold',
  'italic',
  'underline',
  'wavyUnderline',
  'strike',
] as const

export const DEFAULT_MARK_SEMANTICS: readonly MarkSemanticItem[] = [
  {
    key: 'red',
    label: '标红',
    instruction: '重点修改或重写，修正事实、逻辑或表达问题',
    default_label: '标红',
    default_instruction: '重点修改或重写，修正事实、逻辑或表达问题',
  },
  {
    key: 'yellow',
    label: '标黄',
    instruction: '存疑或待优化，补充细节、论据或进一步细化',
    default_label: '标黄',
    default_instruction: '存疑或待优化，补充细节、论据或进一步细化',
  },
  {
    key: 'green',
    label: '标绿',
    instruction: '重点保留，维持此处原意与表达风格',
    default_label: '标绿',
    default_instruction: '重点保留，维持此处原意与表达风格',
  },
  {
    key: 'bold',
    label: '加粗',
    instruction: '',
    default_label: '加粗',
    default_instruction: '',
  },
  {
    key: 'italic',
    label: '斜体',
    instruction: '',
    default_label: '斜体',
    default_instruction: '',
  },
  {
    key: 'underline',
    label: '下划线',
    instruction: '重点关注，核对措辞并保持清晰准确',
    default_label: '下划线',
    default_instruction: '重点关注，核对措辞并保持清晰准确',
  },
  {
    key: 'wavyUnderline',
    label: '波浪线',
    instruction: '措辞存疑或不够通顺，请润色优化表达',
    default_label: '波浪线',
    default_instruction: '措辞存疑或不够通顺，请润色优化表达',
  },
  {
    key: 'strike',
    label: '删除线',
    instruction: '建议删除或大幅精简此处内容',
    default_label: '删除线',
    default_instruction: '建议删除或大幅精简此处内容',
  },
]

const DEFAULT_MAP: MarkSemanticsMap = Object.fromEntries(
  DEFAULT_MARK_SEMANTICS.map((item) => [item.key, { label: item.default_label, instruction: item.default_instruction }]),
) as MarkSemanticsMap

export function cloneDefaultMarkSemantics(): MarkSemanticItem[] {
  return DEFAULT_MARK_SEMANTICS.map((item) => ({ ...item }))
}

export function markSemanticsFromList(items: MarkSemanticItem[]): MarkSemanticsMap {
  const out = resolveMarkSemanticsMap(null)
  for (const item of items) {
    if (!MARK_KEYS.includes(item.key)) continue
    const fallback = DEFAULT_MAP[item.key]
    out[item.key] = {
      label: (item.label || '').trim() || fallback.label,
      instruction: (item.instruction ?? '').trim(),
    }
  }
  return out
}

export function resolveMarkSemanticsMap(
  raw?: Partial<Record<MarkKey, MarkSemanticBrief>> | null,
): MarkSemanticsMap {
  const out = {} as MarkSemanticsMap
  for (const key of MARK_KEYS) {
    const fallback = DEFAULT_MAP[key]
    const entry = raw?.[key]
    if (entry && typeof entry === 'object') {
      out[key] = {
        label: (typeof entry.label === 'string' && entry.label.trim()) || fallback.label,
        instruction: typeof entry.instruction === 'string' ? entry.instruction.trim() : fallback.instruction,
      }
    } else {
      out[key] = { label: fallback.label, instruction: fallback.instruction }
    }
  }
  return out
}

export function formatMarkTooltip(
  key: MarkKey,
  semantics?: Partial<Record<MarkKey, MarkSemanticBrief>> | null,
): string {
  const map = resolveMarkSemanticsMap(semantics)
  const spec = map[key]
  const label = spec.label.trim() || DEFAULT_MAP[key].label
  const instruction = spec.instruction.trim()
  return instruction ? `${label} · ${instruction}` : label
}
