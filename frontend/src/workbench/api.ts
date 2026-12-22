import { ApiError, request } from '../api'
import { apiUrl, docRoutePath, publicBaseUrl } from '../runtimeConfig'
import type {
  AutoTagOut,
  Doc,
  DocMetaPatch,
  DocStatus,
  DocStatusPatch,
  DocSync,
  Folder,
  FoldersListing,
  Listing,
  ListSync,
  MarkKey,
  MarkSemanticsResponse,
  Model,
  Summary,
} from './types'

export const docsPath = '/api/docs'
export const syncPath = '/api/sync'
export const foldersPath = '/api/folders'
export const markSettingsPath = '/api/settings/marks'
export const docPath = (id: string) => `${docsPath}/${encodeURIComponent(id)}`
export const folderPath = (id: string) => `${foldersPath}/${encodeURIComponent(id)}`

export function getDoc(id: string, signal?: AbortSignal) {
  return request<Doc>(docPath(id), { signal })
}

export function getDocSync(id: string, sinceContentRev: number, sinceSyncVer: number, signal?: AbortSignal) {
  const params = new URLSearchParams({
    since_content_rev: String(sinceContentRev),
    since_sync_ver: String(sinceSyncVer),
  })
  return request<DocSync>(`${docPath(id)}/sync?${params}`, { signal })
}

export function getListSync(signal?: AbortSignal) {
  return request<ListSync>(syncPath, { signal })
}

export function getDocs(query: Record<string, string>, signal?: AbortSignal) {
  return request<Listing>(`${docsPath}?${new URLSearchParams(query)}`, { signal })
}

export function patchDocMeta(id: string, body: DocMetaPatch) {
  return request<Doc>(`${docPath(id)}/meta`, { method: 'PATCH', body })
}

export function patchDocStatus(id: string, input: DocStatus | DocStatusPatch) {
  const body = typeof input === 'string' ? { status: input } : input
  return request<Doc>(`${docPath(id)}/status`, { method: 'PATCH', body })
}

export function autoTagDoc(id: string, mode: 'merge' | 'replace' = 'merge', modelConfirmation?: string) {
  return request<AutoTagOut>(`${docPath(id)}/auto-tag`, { method: 'POST', body: { mode, model_confirmation: modelConfirmation } })
}

export function getFolders(signal?: AbortSignal) {
  return request<FoldersListing>(foldersPath, { signal })
}

export function createFolder(body: { name?: string; parent_id?: string | null; path?: string }) {
  return request<Folder>(foldersPath, { method: 'POST', body })
}

export function updateFolder(id: string, body: { name?: string; parent_id?: string | null }) {
  return request<Folder>(folderPath(id), { method: 'PATCH', body })
}

export function deleteFolder(id: string) {
  return request<void>(folderPath(id), { method: 'DELETE' })
}

export function downloadDocUrl(id: string, stripMarks = true): string {
  return apiUrl(`${docPath(id)}/download?strip_marks=${stripMarks ? '1' : '0'}`)
}

export function downloadLatestFinalUrl(id: string, stripMarks = true): string {
  return apiUrl(`${docPath(id)}/finals/latest/download?strip_marks=${stripMarks ? '1' : '0'}`)
}

export function downloadFinalSnapshotUrl(id: string, snapshotId: string, stripMarks = true): string {
  return apiUrl(`${docPath(id)}/finals/${encodeURIComponent(snapshotId)}/download?strip_marks=${stripMarks ? '1' : '0'}`)
}

export function docShareUrl(doc: Pick<Summary, 'id' | 'review_url'>): string {
  if (/^https?:\/\//.test(doc.review_url || '')) return doc.review_url
  return `${publicBaseUrl()}${docRoutePath(doc.id)}`
}

export function getMarkSemantics(signal?: AbortSignal) {
  return request<MarkSemanticsResponse>(markSettingsPath, { signal })
}

export function updateMarkSemantics(items: Array<{ key: MarkKey; label: string; instruction: string }>) {
  return request<MarkSemanticsResponse>(markSettingsPath, { method: 'PUT', body: { items }, localErrors: true })
}

export function resetMarkSemantics() {
  return request<MarkSemanticsResponse>(`${markSettingsPath}/reset`, { method: 'POST', localErrors: true })
}

export type StreamEvent = { event: string; data: Record<string, unknown> }

/** Incremental UTF-8 SSE parsing, including split frames, CRLF and multi-line data. */
export async function readEvents(body: ReadableStream<Uint8Array>, receive: (event: StreamEvent) => void) {
  const reader = body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  const frame = (text: string) => {
    let event = 'message'
    const data: string[] = []
    for (const line of text.split('\n')) {
      if (line.startsWith('event:')) event = line.slice(6).trim()
      if (line.startsWith('data:')) data.push(line.slice(5).trimStart())
    }
    if (data.length) receive({ event, data: JSON.parse(data.join('\n')) })
  }
  try {
    for (;;) {
      const { value, done } = await reader.read()
      buffer += (done ? decoder.decode() : decoder.decode(value, { stream: true })).replace(/\r\n/g, '\n')
      buffer = buffer.replace(/\r\n/g, '\n')
      let at: number
      while ((at = buffer.indexOf('\n\n')) >= 0) {
        frame(buffer.slice(0, at))
        buffer = buffer.slice(at + 2)
      }
      if (buffer.length > 4 * 1024 * 1024) throw new Error('修订返回内容过大')
      if (done) {
        if (buffer.trim()) frame(buffer)
        break
      }
    }
  } finally {
    await reader.cancel().catch(() => {})
    reader.releaseLock()
  }
}

export async function revise(
  id: string,
  revision: number,
  ids: string[],
  model: Model,
  followUp: string,
  receive: (event: StreamEvent) => void,
  signal?: AbortSignal,
  selected?: import('./models').ModelChoice,
  fullInstruction?: string,
) {
  const payload = {
    revision, content_revision: revision, annotation_ids: ids,
    mode: fullInstruction ? 'full_doc' : 'annotations', global_instruction: fullInstruction,
    model, follow_up: followUp, ...selected,
  }
  const response = await fetch(apiUrl(`${docPath(id)}/revise`), {
    method: 'POST',
    credentials: 'same-origin',
    headers: {
      'Content-Type': 'application/json',
      Accept: 'text/event-stream',
      'X-Requested-With': 'cowrite',
    },
    body: JSON.stringify(payload),
    signal,
  })
  if (!response.ok) {
    const details = (await response.json().catch(() => ({ message: '修订请求失败' }))) as Record<string, unknown>
    if (response.status === 401) window.dispatchEvent(new CustomEvent('cowrite:session-expired'))
    throw new ApiError(response.status, details)
  }
  if (!response.body || !response.headers.get('content-type')?.includes('text/event-stream')) {
    throw new Error('服务未返回修订事件流')
  }
  let done = false
  let streamError: ApiError | null = null
  try {
    await readEvents(response.body, (event) => {
      if (event.event === 'done') done = true
      if (event.event === 'error') {
        const code = typeof event.data.code === 'string'
          ? event.data.code
          : typeof event.data.error === 'string'
            ? event.data.error
            : 'stream_error'
        const rawStatus = event.data.status
        const status = typeof rawStatus === 'number'
          ? rawStatus
          : code === 'revision_conflict'
            ? 409
            : 500
        streamError = new ApiError(status, {
          ...event.data,
          error: code,
          message: event.data.message || event.data.error || '修订请求失败',
        })
      }
      receive(event)
    })
  } catch (err) {
    if (streamError) throw streamError
    throw err
  }
  if (streamError) throw streamError
  if (!done) throw new Error('修订连接已中断，已收到的提案会保留，请刷新记录后重试')
}
