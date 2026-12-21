import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { OIDC_AUTO_LOGIN_GUARD_KEY, sessionState } from '../src/auth'
import { oidcRedirect } from '../src/oidcRedirect'
import Login from '../src/views/Login.vue'

function setSubpathRuntime(oidcAutoLogin = true) {
  window.__COWRITE_CONFIG__ = {
    basePath: '/cowrite',
    publicBaseUrl: 'https://docs.example.test/cowrite',
    authMode: 'password',
    oidcEnabled: true,
    oidcAutoLogin,
  }
}

async function mountLogin(path: string) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/login', component: Login },
      { path: '/:pathMatch(.*)*', component: { template: '<div/>' } },
    ],
  })
  await router.push(path)
  await router.isReady()
  return mount(Login, { global: { plugins: [router] } })
}

beforeEach(() => {
  sessionStorage.clear()
  sessionState.loaded = true
  sessionState.auth_mode = 'password'
  sessionState.initialized = true
  sessionState.authenticated = false
  sessionState.user = null
  sessionState.oidc_enabled = true
  sessionState.oidc_auto_login = true
  sessionState.oidc_button_label = '使用 SSO 登录'
  setSubpathRuntime(true)
})

afterEach(() => {
  sessionStorage.clear()
  delete window.__COWRITE_CONFIG__
  vi.useRealTimers()
  vi.restoreAllMocks()
})

describe('Login OIDC auto-login & subpath next handling', () => {
  it('auto-redirects with subpath-prefixed next target when oidcAutoLogin is active', async () => {
    const replaceSpy = vi.spyOn(oidcRedirect, 'replace').mockImplementation(() => {})
    const wrapper = await mountLogin('/login?next=%2Fdoc%2Fdoc_abc')

    const expected = '/cowrite/api/auth/oidc/login?next=%2Fcowrite%2Fdoc%2Fdoc_abc'
    expect(wrapper.get('a.cw-btn').attributes('href')).toBe(expected)
    expect(replaceSpy).toHaveBeenCalledTimes(1)
    expect(replaceSpy).toHaveBeenCalledWith(expected)
    wrapper.unmount()
  })

  it.each(['/login?local=1', '/login?logged_out=1', '/login?sso_error=access_denied'])(
    'does not auto-redirect on bypass route %s',
    async (path) => {
      const replaceSpy = vi.spyOn(oidcRedirect, 'replace').mockImplementation(() => {})
      const wrapper = await mountLogin(path)
      expect(replaceSpy).not.toHaveBeenCalled()
      expect(wrapper.find('form').exists()).toBe(true)
      expect(wrapper.find('a.cw-btn').exists()).toBe(true)
      wrapper.unmount()
    },
  )

  it('defaults next to /cowrite/ when omitted and skips redirect when oidcAutoLogin is false', async () => {
    setSubpathRuntime(false)
    sessionState.oidc_auto_login = false
    const replaceSpy = vi.spyOn(oidcRedirect, 'replace').mockImplementation(() => {})
    const wrapper = await mountLogin('/login')

    expect(wrapper.get('a.cw-btn').attributes('href')).toBe('/cowrite/api/auth/oidc/login?next=%2Fcowrite%2F')
    expect(replaceSpy).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('stops auto-login redirect loop via sessionStorage 30s guard and resets after cooldown', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-12-21T08:00:00Z'))
    const replaceSpy = vi.spyOn(oidcRedirect, 'replace').mockImplementation(() => {})

    const w1 = await mountLogin('/login')
    expect(replaceSpy).toHaveBeenCalledTimes(1)
    expect(sessionStorage.getItem(OIDC_AUTO_LOGIN_GUARD_KEY)).toBe(String(Date.now()))
    w1.unmount()

    vi.advanceTimersByTime(10_000)
    const w2 = await mountLogin('/login')
    expect(replaceSpy).toHaveBeenCalledTimes(1)
    expect(w2.get('[role="alert"]').text()).toContain('暂停自动跳转')
    expect(w2.get('a.cw-btn').text()).toContain('重新 SSO 登录')
    expect(w2.find('form').exists()).toBe(true)
    w2.unmount()

    vi.advanceTimersByTime(21_000)
    const w3 = await mountLogin('/login')
    expect(replaceSpy).toHaveBeenCalledTimes(2)
    w3.unmount()
  })

  it('shows localized error message and retry button for sso_error=oidc_forbidden without redirecting', async () => {
    const replaceSpy = vi.spyOn(oidcRedirect, 'replace').mockImplementation(() => {})
    const wrapper = await mountLogin('/login?sso_error=oidc_forbidden')
    expect(replaceSpy).not.toHaveBeenCalled()
    expect(wrapper.get('[role="alert"]').text()).toBe('当前 SSO 账号不在允许白名单内')
    expect(wrapper.get('a.cw-btn').text()).toContain('重新 SSO 登录')
    expect(wrapper.find('form').exists()).toBe(true)
    wrapper.unmount()
  })
})
