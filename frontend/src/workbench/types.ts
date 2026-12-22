export type DocStatus = 'pending_review' | 'revising' | 'finalized'
export type DocSource = 'manual' | 'upload' | 'ai_draft' | 'bot_push'
export type Model = 'fast' | 'reasoning'
export type AnnotationKind = 'modify' | 'delete' | 'insert' | 'full_doc'
export type AnnotationStatus = 'open' | 'proposed' | 'accepted' | 'rejected'

export interface Annotation {
  id: string
  doc_id: string
  kind: AnnotationKind
  anchor_id: string
  quote_text: string
  context_before: string
  context_after: string
  start: number
  end: number
  anchor_valid: boolean
  instruction: string
  status: AnnotationStatus
  proposal_text: string | null
  proposal_note: string | null
  proposal_model: string | null
  proposer_label?: string | null
  proposer_kind?: string | null
  proposed_at?: string | null
  recorded_model?: string | null
  recorded_model_source?: string | null
  commenter_label?: string | null
  has_revision_history?: boolean
  proposal_origin_verified?: boolean
  version: number
  created_at: string
  updated_at: string
}

export interface Patch {
  revision?: number
  content_revision?: number
  sync_version?: number
  title?: string
  content_md?: string
  canonical_base_md?: string
  doc_json?: Record<string, unknown> | null
  status?: DocStatus
  confirm_pending?: boolean
  commit_baseline?: boolean
  folder_id?: string | null
  folder_path?: string | null
  tags?: string[] | null
}

export interface DocStatusPatch {
  status: DocStatus
  revision?: number
  content_revision?: number
  sync_version?: number
  confirm_pending?: boolean
}

export interface ManualDiff {
  id: string
  before: string
  after: string
  base_start: number
  base_end: number
  start: number
  end: number
  paragraph: number
}

export type MarkKey =
  | 'red'
  | 'yellow'
  | 'green'
  | 'bold'
  | 'italic'
  | 'underline'
  | 'wavyUnderline'
  | 'strike'

export interface MarkSemanticBrief {
  label: string
  instruction: string
}

export interface MarkSemanticItem {
  key: MarkKey
  label: string
  instruction: string
  default_label: string
  default_instruction: string
}

export interface MarkSemanticsResponse {
  items: MarkSemanticItem[]
  is_default: boolean
}

export type MarkSemanticsMap = Record<MarkKey, MarkSemanticBrief>

export interface SemanticMark {
  type: string
  text: string
  paragraph?: number
  start: number | null
  end: number | null
  context_before: string
  context_after: string
  label?: string
  instruction?: string
}

export interface Summary {
  id: string
  title: string
  status: DocStatus
  source_type: DocSource
  source_meta: Record<string, string>
  folder_id: string | null
  folder_path: string | null
  tags: string[]
  revision: number
  content_revision: number
  sync_version: number
  open_count: number
  pending_count: number
  latest_final_version?: number | null
  review_url: string
  created_at: string
  updated_at: string
}

export interface Doc extends Summary {
  content_md: string
  base_content_md: string
  doc_json: Record<string, unknown> | null
  annotations: Annotation[]
  manual_diffs: ManualDiff[]
  semantic_marks: SemanticMark[]
  mark_semantics?: Partial<Record<MarkKey, MarkSemanticBrief>>
  snapshot_count: number
  processed_count?: number
  organization_suggestion?: { tags: string[]; folder_id: string | null; folder_path: string | null } | null
  organization_error?: string | null
  reference_source_count?: number
  undo_snapshot_id: string | null
}

export interface Folder {
  id: string
  name: string
  parent_id: string | null
  path: string
  doc_count: number
  created_at: string
  updated_at: string
}

export interface FoldersListing {
  items: Folder[]
  total_count: number
  unfiled_count: number
}

export interface TagCount {
  name: string
  count: number
}

export interface ListSync {
  doc_count: number
  max_updated_at: string | null
  max_sync_version: number
  sync_version_sum: number
  folder_count: number
  folder_max_updated_at: string | null
}

export interface DocSync {
  changed: boolean
  content_changed: boolean
  meta_changed: boolean
  revision: number
  content_revision: number
  sync_version: number
  updated_at: string
  processed_count?: number | null
  title: string | null
  status: DocStatus | null
  folder_id: string | null
  folder_path: string | null
  tags: string[] | null
  pending_count: number | null
  snapshot_count: number | null
  latest_final_version?: number | null
  annotations: Annotation[] | null
}

export interface Listing {
  items: Summary[]
  total: number
  page: number
  page_size: number
  status_counts: Record<string, number>
  folders: Folder[]
  tags: TagCount[]
  total_count: number
  unfiled_count: number
  sync: ListSync | null
}

export interface AutoTagOut {
  tags: string[]
  added: string[]
  sync_version: number
  content_revision: number
  updated_at: string
}

export interface DocMetaPatch {
  folder_id?: string | null
  folder_path?: string | null
  tags?: string[] | null
}

export interface Snapshot {
  id: string
  doc_id: string
  version_no: number
  trigger: string
  title: string
  content_md: string
  doc_json: Record<string, unknown> | null
  created_at: string
  summary: string
}

export const statusLabels: Record<DocStatus, string> = {
  pending_review: '待审阅',
  revising: '修订中',
  finalized: '已定稿',
}

export const sourceLabels: Record<string, string> = {
  manual: '网页新建',
  upload: '本地上传',
  ai_draft: 'AI 起草',
  bot_push: 'Agent',
}

export const sourceIcons: Record<DocSource, string> = {
  manual: 'docs-pen',
  upload: 'docs-upload',
  ai_draft: 'docs-ai',
  bot_push: 'docs-bot',
}

export function resolveDocSourceLabel(doc: Pick<Summary, 'source_type' | 'source_meta'>): string {
  if (doc.source_type === 'upload') return '本地上传'
  if (doc.source_type === 'manual') return '网页新建'
  if (doc.source_type === 'ai_draft') return 'AI 起草'
  if (doc.source_type === 'bot_push') {
    const meta = doc.source_meta
    for (const raw of [meta?.agent, meta?.source_agent, meta?.token_name]) {
      if (typeof raw !== 'string') continue
      const cleaned = raw.trim()
      if (cleaned) return cleaned
    }
    return 'Agent'
  }
  return sourceLabels[doc.source_type] || String(doc.source_type || '')
}

export function statusLabel(item: Pick<Summary, 'status'>): string {
  return statusLabels[item.status] || item.status
}

export function dateLabel(iso: string): string {
  if (!iso) return ''
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso.slice(0, 16).replace('T', ' ')
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

export function reviewUrl(id: string): string {
  return `/doc/${encodeURIComponent(id)}`
}
