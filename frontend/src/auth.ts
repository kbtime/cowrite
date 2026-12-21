import { reactive } from 'vue'
import { request } from './api'
import type { AuthMode } from './runtimeConfig'

export interface SessionUser {
  id: number
  username: string
  display_name: string
  role: string
}

export interface SessionState {
  loaded: boolean
  auth_mode: AuthMode
  initialized: boolean
  authenticated: boolean
  user: SessionUser | null
  oidc_enabled: boolean
  oidc_auto_login: boolean
  oidc_button_label: string
  llm_configured: boolean
}

export const sessionState = reactive<SessionState>({
  loaded: false,
  auth_mode: 'password',
  initialized: false,
  authenticated: false,
  user: null,
  oidc_enabled: false,
  oidc_auto_login: false,
  oidc_button_label: '使用 SSO 登录',
  llm_configured: false,
})

export const OIDC_AUTO_LOGIN_GUARD_KEY = 'cowrite_oidc_auto_ts'

export function clearOidcAutoLoginGuard(): void {
  try {
    if (typeof sessionStorage !== 'undefined') {
      sessionStorage.removeItem(OIDC_AUTO_LOGIN_GUARD_KEY)
    }
  } catch {
    // Ignore storage access errors in restricted browsing contexts.
  }
}

let inflight: Promise<SessionState> | null = null

export async function refreshSession(force = false): Promise<SessionState> {
  if (sessionState.loaded && !force) return sessionState
  if (inflight && !force) return inflight
  inflight = (async () => {
    try {
      const data = await request<Omit<SessionState, 'loaded'>>('/api/auth/session', { localErrors: true })
      sessionState.auth_mode = data.auth_mode === 'local' ? 'local' : 'password'
      sessionState.initialized = Boolean(data.initialized)
      sessionState.authenticated = Boolean(data.authenticated)
      sessionState.user = data.user || null
      sessionState.oidc_enabled = Boolean(data.oidc_enabled)
      sessionState.oidc_auto_login = Boolean(data.oidc_auto_login)
      sessionState.oidc_button_label = data.oidc_button_label || '使用 SSO 登录'
      sessionState.llm_configured = Boolean(data.llm_configured)
      sessionState.loaded = true
      if (sessionState.authenticated) {
        clearOidcAutoLoginGuard()
      }
    } finally {
      inflight = null
    }
    return sessionState
  })()
  return inflight
}

export async function logout(): Promise<void> {
  await request('/api/auth/logout', { method: 'POST', localErrors: true }).catch(() => undefined)
  sessionState.authenticated = false
  sessionState.user = null
}
