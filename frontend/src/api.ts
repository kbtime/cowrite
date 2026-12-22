import { apiUrl } from './runtimeConfig'

export class ApiError extends Error {
  status: number
  code?: string
  data: Record<string, unknown>
  constructor(status: number, body: Record<string, unknown> = {}) {
    super(String(body.message || body.detail || `请求失败 (${status})`))
    this.status = status
    this.data = body
    this.code =
      typeof body.error === 'string'
        ? body.error
        : typeof body.code === 'string'
          ? body.code
          : undefined
  }
}

export function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return err.message
  if (err instanceof Error && err.message) return err.message
  return '操作未完成，请稍后重试'
}

export interface RequestOptions {
  method?: string
  body?: unknown
  signal?: AbortSignal
  localErrors?: boolean
}

export async function request<T = unknown>(path: string, opts: RequestOptions = {}): Promise<T> {
  const headers: Record<string, string> = {
    'X-Requested-With': 'cowrite',
    Accept: 'application/json',
  }
  let body: BodyInit | undefined
  if (opts.body instanceof FormData) {
    body = opts.body
  } else if (opts.body !== undefined) {
    headers['Content-Type'] = 'application/json'
    body = JSON.stringify(opts.body)
  }

  const res = await fetch(apiUrl(path), {
    method: opts.method || 'GET',
    credentials: 'same-origin',
    headers,
    body,
    signal: opts.signal,
  })

  if (!res.ok) {
    const details = (await res.json().catch(() => ({ message: `请求失败 (${res.status})` }))) as Record<
      string,
      unknown
    >
    if (res.status === 401 && !opts.localErrors && typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('cowrite:session-expired'))
    }
    throw new ApiError(res.status, details)
  }

  if (res.status === 204) return undefined as T
  const contentType = res.headers.get('content-type') || ''
  if (contentType.includes('application/json')) {
    return (await res.json()) as T
  }
  return (await res.text()) as T
}
