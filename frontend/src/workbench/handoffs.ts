import { request } from '../api'
import { docPath } from './api'
import type { Annotation } from './types'

export const isolatedProcessors = {
  orca: "Codex CLI",
  codex: "Codex CLI",
  agy: "Antigravity CLI",
  dsh: "DeepSeek Harness",
} as const
export type IsolatedRunner = keyof typeof isolatedProcessors

export interface HandoffTarget {
  id: string
  device: string
  assistant: string
  session: string | null
  paired_at: string | null
  channel: 'manual' | 'orca'
  runner?: IsolatedRunner
  model?: string
}

export type HandoffState = 'preview' | 'waiting' | 'claimed' | 'returned' | 'stale' | 'cancelled' | 'expired'
export type HandoffAction = 'accept' | 'reject'
export type HandoffIssue = 'connection' | 'return_unknown'

export interface HandoffResult {
  id: string
  annotation_id: string
  kind: 'suggestion' | 'no_change' | 'question'
  text: string
  decision: HandoffAction | null
  decided_at: string | null
  decider_label: string | null
}

export interface HandoffRound {
  id: string
  doc_id: string
  parent_id: string | null
  reply_to: string | null
  state: HandoffState
  stale: boolean
  target: HandoffTarget
  author_label: string
  content_revision: number
  confirmed_at: string | null
  delivered_at: string | null
  claimed_at: string | null
  submitted_at: string | null
  model: string | null
  bridge_issue?: HandoffIssue | null
  anchors: Array<{ annotation_id: string; version: number; quote: string }>
  packet: {
    instruction?: string
    items: Array<{
      annotation_id: string
      version?: number
      quote?: string
      kind: Annotation['kind']
      instruction?: string
      mark_instructions?: string[]
      question?: string
      reply?: string
    }>
  }
  items: HandoffResult[]
}

type IsolatedConsent = { target_id: string; runner: IsolatedRunner; model: string; consent: true }

export function isolatedConsent(target: HandoffTarget): IsolatedConsent | undefined {
  if (target.runner && target.model) {
    return { target_id: target.id, runner: target.runner, model: target.model, consent: true }
  }
}

type HandoffSummary = Record<string, {
  id: string; state: HandoffState; delivered_at: string | null; bridge_issue?: HandoffIssue
}>

const path = '/api/handoffs'
const roundPath = (id: string) => `${path}/${encodeURIComponent(id)}`
const post = <T>(url: string, body: unknown) => request<T>(url, { method: 'POST', body, localErrors: true })

export const getHandoffTargets = () => request<{ items: HandoffTarget[]; orca_test_enabled?: boolean; isolated_runners?: Partial<Record<IsolatedRunner, string>> }>(path + '/targets')
export const pairHandoffTarget = (body: Pick<HandoffTarget, 'device' | 'assistant'> & (
  { session: string } | { channel: 'orca'; consent: true; runner?: IsolatedRunner }
)) =>
  post<{ id: string; credential: string }>(path + '/targets', body)
export const revokeHandoffTarget = (id: string) =>
  request<void>(path + '/targets/' + encodeURIComponent(id), { method: 'DELETE', localErrors: true })
export const getHandoffRounds = (docId: string, signal?: AbortSignal) =>
  request<{ items: HandoffRound[] }>(docPath(docId) + '/handoffs', { signal })
export const getHandoffSummary = (signal?: AbortSignal) =>
  request<{ items: HandoffSummary }>(path + '/summary', { signal })
export const previewHandoff = (docId: string, targetId: string, ids: string[], instruction: string) =>
  post<HandoffRound>(docPath(docId) + '/handoffs/preview', { target_id: targetId, annotation_ids: ids, instruction })
export const confirmHandoff = (id: string, replaces: string | null, isolated?: IsolatedConsent) =>
  post<HandoffRound>(roundPath(id) + '/confirm', { replaces, isolated })
export const cancelHandoff = (id: string) => post<HandoffRound>(roundPath(id) + '/cancel', {})
export const decideHandoff = (id: string, items: Array<{ id: string; action: HandoffAction }>) =>
  post<HandoffRound>(roundPath(id) + '/decide', { items })
export const replyToHandoff = (id: string, annotationId: string, text: string, isolated?: IsolatedConsent) =>
  post<HandoffRound>(roundPath(id) + '/reply', { annotation_id: annotationId, text, isolated })

export function handoffEligible(annotation: Annotation): boolean {
  return annotation.status === 'open' && annotation.kind !== 'full_doc' && annotation.anchor_valid
}

export function handoffStatus(round: Pick<HandoffRound, 'state' | 'delivered_at' | 'bridge_issue'> & { stale?: boolean }): string {
  if (round.stale || round.state === 'stale') return '已过期'
  if (round.state === 'waiting' || round.state === 'claimed') {
    if (round.bridge_issue === 'return_unknown') return '回稿状态待核对'
    if (round.bridge_issue === 'connection') return '已暂停发送'
  }
  switch (round.state) {
    case 'preview': return '待确认'
    case 'waiting': return round.delivered_at ? '等待接单' : '等待通知'
    case 'claimed': return '已接单，等待回稿'
    case 'returned': return '有回稿'
    case 'cancelled': return '已撤回'
    case 'expired': return '已过期'
  }
}

export function roundSuggestions(round: HandoffRound): HandoffResult[] {
  if (round.stale || round.state !== 'returned') return []
  return round.items.filter(item => item.kind === 'suggestion' && !item.decision)
}

export function archivedEmptyHandoff(round: HandoffRound): boolean {
  return !round.items.length && (round.stale || ['cancelled', 'expired', 'stale'].includes(round.state))
}
