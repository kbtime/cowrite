export type AuthMode = 'local' | 'password'

export interface RuntimeConfig {
  basePath: string
  publicBaseUrl: string
  authMode: AuthMode
  oidcEnabled: boolean
  oidcAutoLogin: boolean
  version: string
}

declare global {
  interface Window {
    __COWRITE_CONFIG__?: Partial<RuntimeConfig>
  }
}

function normalizeBasePath(raw?: string): string {
  const val = (raw || '').trim()
  if (!val || val === '/') return ''
  const withLead = val.startsWith('/') ? val : `/${val}`
  return withLead.replace(/\/+$/, '')
}

export function getRuntimeConfig(): RuntimeConfig {
  const raw = typeof window !== 'undefined' ? window.__COWRITE_CONFIG__ || {} : {}
  const basePath = normalizeBasePath(raw.basePath)
  const authMode: AuthMode = raw.authMode === 'local' ? 'local' : 'password'
  return {
    basePath,
    publicBaseUrl: (raw.publicBaseUrl || '').trim().replace(/\/+$/, ''),
    authMode,
    oidcEnabled: authMode === 'password' && Boolean(raw.oidcEnabled),
    oidcAutoLogin: authMode === 'password' && Boolean(raw.oidcAutoLogin),
    version: raw.version || '1.1.2',
  }
}

export function appBasePath(): string {
  return getRuntimeConfig().basePath
}

export function routerBase(): string {
  const bp = getRuntimeConfig().basePath
  return bp ? `${bp}/` : '/'
}

export function appUrl(path: string): string {
  const bp = getRuntimeConfig().basePath
  const clean = path.startsWith('/') ? path : `/${path}`
  return `${bp}${clean}`
}

export function apiUrl(path: string): string {
  const bp = getRuntimeConfig().basePath
  const apiBase = `${bp}/api`
  const clean = path.startsWith('/') ? path : `/${path}`
  if (clean === '/api') return apiBase
  if (clean.startsWith('/api/')) {
    return `${apiBase}${clean.slice(4)}`
  }
  return `${apiBase}${clean}`
}

export function docRoutePath(id: string): string {
  return `/doc/${encodeURIComponent(id)}`
}

export function publicBaseUrl(): string {
  const cfg = getRuntimeConfig()
  if (cfg.publicBaseUrl) return cfg.publicBaseUrl
  const origin = typeof window !== 'undefined' ? window.location.origin.replace(/\/+$/, '') : ''
  return `${origin}${cfg.basePath}`
}

export function publicApiBaseUrl(): string {
  return `${publicBaseUrl()}/api`
}
