import { readFileSync } from 'node:fs'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { sessionState } from '../src/auth'
import Docs from '../src/views/Docs.vue'
import type { Listing, ListSync } from '../src/workbench/types'

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

const makeSync = (ver = 1, count = 1): ListSync => ({
  doc_count: count,
  max_updated_at: '2026-12-20T09:00:00+00:00',
  max_sync_version: ver,
  sync_version_sum: ver,
  folder_count: 0,
  folder_max_updated_at: null,
})

const makeListing = (titles: string[], ver = 1): Listing => ({
  items: titles.map((title, i) => ({
    id: `doc_${i + 1}`,
    title,
    status: 'pending_review',
    source_type: 'manual',
    source_meta: {},
    folder_id: null,
    folder_path: null,
    tags: [],
    revision: 1,
    content_revision: 1,
    sync_version: ver,
    open_count: 0,
    pending_count: 0,
    review_url: `https://example.test/doc/doc_${i + 1}`,
    created_at: '2026-12-20T09:00:00+00:00',
    updated_at: '2026-12-20T09:00:00+00:00',
  })),
  total: titles.length,
  page: 1,
  page_size: 20,
  status_counts: { all: titles.length, pending_review: titles.length, revising: 0, finalized: 0 },
  folders: [],
  tags: [],
  total_count: titles.length,
  unfiled_count: titles.length,
  sync: makeSync(ver, titles.length),
})

const setOnline = (online: boolean) => {
  Object.defineProperty(globalThis.navigator, 'onLine', { configurable: true, value: online })
  if (window.navigator !== globalThis.navigator) {
    Object.defineProperty(window.navigator, 'onLine', { configurable: true, value: online })
  }
}

describe('Docs.vue manual list refresh feedback', () => {
  let stylesheet: HTMLStyleElement
  let activeWrapper: VueWrapper | null = null

  async function mountDocs(handler: (url: string, init?: RequestInit) => Response | Promise<Response>) {
    sessionState.loaded = true
    sessionState.authenticated = true
    sessionState.auth_mode = 'local'
    sessionState.user = { id: 1, username: 'admin', display_name: '管理员', role: 'admin' }
    vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => Promise.resolve(handler(String(input), init)))
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: Docs },
        { path: '/settings', component: { template: '<div />' } },
      ],
    })
    await router.push('/')
    await router.isReady()
    activeWrapper = mount(RouterView, { attachTo: document.body, global: { plugins: [router] } })
    await flushPromises()
    return { wrapper: activeWrapper, router }
  }

  const clickRefresh = async (wrapper: VueWrapper) => {
    await wrapper.find('[data-list-manual-refresh]').trigger('click')
    await flushPromises()
  }

  const advance = async (ms: number) => {
    await vi.advanceTimersByTimeAsync(ms)
    await flushPromises()
  }

  beforeEach(() => {
    vi.useFakeTimers()
    setOnline(true)
    stylesheet = document.createElement('style')
    stylesheet.textContent = readFileSync('src/workbench/cowrite.css', 'utf8')
    document.head.appendChild(stylesheet)
  })

  afterEach(() => {
    activeWrapper?.unmount()
    activeWrapper = null
    stylesheet.remove()
    vi.useRealTimers()
    vi.restoreAllMocks()
    setOnline(true)
    document.body.innerHTML = ''
  })

  it('shows "已是最新" for 1500ms without global notice, hides native title while active, and keeps spinning during flight', async () => {
    const sync = makeSync(1)
    let resolveSync: ((res: Response) => void) | undefined
    const { wrapper } = await mountDocs((url) =>
      url.includes('/api/sync')
        ? new Promise<Response>((resolve) => { resolveSync = resolve })
        : json(makeListing(['初始文档'], 1)),
    )
    const btn = wrapper.find('[data-list-manual-refresh]')
    expect(btn.attributes('title')).toBe('刷新文档列表')

    await btn.trigger('click')
    expect(btn.attributes('disabled')).toBeDefined()
    expect(btn.find('.co-spin').exists()).toBe(true)
    expect(btn.attributes('title')).toBeUndefined()

    resolveSync!(json(sync))
    await flushPromises()

    const pill = wrapper.find('[data-list-refresh-feedback]')
    expect(wrapper.find('.co-notice').exists()).toBe(false)
    expect(pill.text()).toBe('已是最新')
    expect(pill.attributes('data-refresh-state')).toBe('success')
    expect(wrapper.find('[role="status"]').text()).toBe('已是最新')
    expect(getComputedStyle(pill.element).pointerEvents).toBe('none')
    expect(btn.attributes('title')).toBeUndefined()

    await advance(1499)
    expect(wrapper.find('[data-list-refresh-feedback]').exists()).toBe(true)
    await advance(1)
    expect(wrapper.find('[data-list-refresh-feedback]').exists()).toBe(false)
    expect(btn.attributes('title')).toBe('刷新文档列表')
  })

  it('shows "列表已刷新" for 1500ms when sync changes and resets timer on repeated click', async () => {
    let ver = 1
    let titles = ['旧文档']
    const { wrapper } = await mountDocs((url) =>
      url.includes('/api/sync') ? json(makeSync(ver, titles.length)) : json(makeListing(titles, ver)),
    )

    await clickRefresh(wrapper)
    expect(wrapper.find('[data-list-refresh-feedback]').text()).toBe('已是最新')
    await advance(1000)

    ver = 2
    titles = ['旧文档', '新文档']
    await clickRefresh(wrapper)
    expect(wrapper.find('.co-notice').exists()).toBe(false)
    expect(wrapper.text()).toContain('新文档')
    expect(wrapper.find('[data-list-refresh-feedback]').text()).toBe('列表已刷新')

    await advance(1000)
    expect(wrapper.find('[data-list-refresh-feedback]').exists()).toBe(true)
    await advance(500)
    expect(wrapper.find('[data-list-refresh-feedback]').exists()).toBe(false)
  })

  it('shows red error pill for 3000ms on failure and supports direct retry', async () => {
    let fail = true
    const { wrapper } = await mountDocs((url) =>
      url.includes('/api/sync')
        ? fail ? json({ error: { message: 'boom' } }, 500) : json(makeSync(1))
        : json(makeListing(['文档A'], 1)),
    )
    const btn = wrapper.find('[data-list-manual-refresh]')

    await clickRefresh(wrapper)
    expect(wrapper.find('.co-notice').exists()).toBe(false)
    expect(btn.attributes('disabled')).toBeUndefined()
    expect(wrapper.find('[data-list-refresh-feedback]').text()).toBe('刷新失败，请重试')
    expect(wrapper.find('[data-list-refresh-feedback]').attributes('data-refresh-state')).toBe('error')

    await advance(2999)
    expect(wrapper.find('[data-list-refresh-feedback]').exists()).toBe(true)
    await advance(1)
    expect(wrapper.find('[data-list-refresh-feedback]').exists()).toBe(false)

    await clickRefresh(wrapper)
    expect(wrapper.find('[data-list-refresh-feedback]').text()).toBe('刷新失败，请重试')

    fail = false
    await clickRefresh(wrapper)
    expect(wrapper.find('[data-list-refresh-feedback]').text()).toBe('已是最新')
    expect(wrapper.find('[data-list-refresh-feedback]').attributes('data-refresh-state')).toBe('success')
  })

  it('shows retryable failure when offline before or during refresh and recovers online', async () => {
    let syncCalls = 0
    let resolveSync: ((res: Response) => void) | undefined
    const { wrapper } = await mountDocs((url, init) => {
      if (!url.includes('/api/sync')) return json(makeListing(['文档A'], 1))
      syncCalls += 1
      return syncCalls === 1
        ? new Promise<Response>((resolve, reject) => {
            resolveSync = resolve
            init?.signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
          })
        : json(makeSync(1))
    })

    // Offline before click
    setOnline(false)
    await clickRefresh(wrapper)
    expect(syncCalls).toBe(0)
    expect(wrapper.find('[data-list-refresh-feedback]').text()).toBe('刷新失败，请重试')

    // Re-click offline resets 3000ms timer
    await advance(2000)
    await clickRefresh(wrapper)
    await advance(2000)
    expect(wrapper.find('[data-list-refresh-feedback]').exists()).toBe(true)
    await advance(1000)
    expect(wrapper.find('[data-list-refresh-feedback]').exists()).toBe(false)

    // Go offline mid-flight
    setOnline(true)
    await wrapper.find('[data-list-manual-refresh]').trigger('click')
    setOnline(false)
    window.dispatchEvent(new Event('offline'))
    await flushPromises()
    expect(wrapper.find('[data-list-refresh-feedback]').text()).toBe('刷新失败，请重试')
    resolveSync?.(json(makeSync(1)))

    // Recover online
    setOnline(true)
    await clickRefresh(wrapper)
    expect(wrapper.find('[data-list-refresh-feedback]').text()).toBe('已是最新')
  })

  it('keeps automatic polling silent and ignores aborted or stale manual responses', async () => {
    let mode: 'same' | 'updated' | 'error' | 'abort' | 'stale' = 'same'
    let resolveDocs: ((res: Response) => void) | undefined
    let rejectSync: ((err: unknown) => void) | undefined
    const { wrapper, router } = await mountDocs((url) => {
      if (url.includes('/api/sync')) {
        if (mode === 'error') return json({ error: { message: 'err' } }, 500)
        if (mode === 'abort') return new Promise<Response>((_, reject) => { rejectSync = reject })
        if (mode === 'stale') return json(makeSync(3, 3))
        return json(mode === 'updated' ? makeSync(2, 2) : makeSync(1))
      }
      if (mode === 'stale') return new Promise<Response>((resolve) => { resolveDocs = resolve })
      return json(mode === 'updated' ? makeListing(['文档A', '自动更新'], 2) : makeListing(['文档A'], 1))
    })

    await advance(5000)
    mode = 'updated'
    await advance(5000)
    expect(wrapper.text()).toContain('自动更新')
    mode = 'error'
    await advance(5000)
    expect(wrapper.find('[data-list-refresh-feedback]').exists()).toBe(false)
    expect(wrapper.find('.co-notice').exists()).toBe(false)

    // Aborted manual request
    mode = 'abort'
    await wrapper.find('[data-list-manual-refresh]').trigger('click')
    rejectSync!(new DOMException('Aborted', 'AbortError'))
    await flushPromises()
    expect(wrapper.find('[data-list-refresh-feedback]').exists()).toBe(false)

    // Stale manual response after route query change
    mode = 'stale'
    await wrapper.find('[data-list-manual-refresh]').trigger('click')
    await flushPromises()
    await router.push('/?status=finalized')
    resolveDocs!(json(makeListing(['过期数据'], 2)))
    await flushPromises()
    expect(wrapper.find('[data-list-refresh-feedback]').exists()).toBe(false)
  })

  it('clears pending timer on unmount and leaves copy-link notice on global .co-notice', async () => {
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: vi.fn().mockResolvedValue(undefined) },
    })
    const { wrapper } = await mountDocs((url) =>
      url.includes('/api/sync') ? json(makeSync(1)) : json(makeListing(['文档A'], 1)),
    )

    await wrapper.find('[aria-label="复制 文档A 的链接"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('.co-notice').text()).toBe('链接已复制')

    await clickRefresh(wrapper)
    expect(wrapper.find('[data-list-refresh-feedback]').text()).toBe('已是最新')

    const clearSpy = vi.spyOn(globalThis, 'clearTimeout')
    wrapper.unmount()
    activeWrapper = null
    expect(clearSpy).toHaveBeenCalled()
  })
})
