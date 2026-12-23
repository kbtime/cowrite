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

describe('Docs.vue inline list refresh button states', () => {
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
        { path: '/doc/:docId', component: { template: '<div />' } },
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

  it('opens the exact returned handoff for one of two equally named documents', async () => {
    const { wrapper, router } = await mountDocs((url) => {
      if (url.endsWith('/api/handoffs/summary')) {
        return json({ items: { doc_1: { id: 'handoff_1', state: 'returned', delivered_at: null } } })
      }
      return json(makeListing(['同名文档', '同名文档']))
    })
    const rows = wrapper.findAll('.co-document-row')
    expect(rows).toHaveLength(2)
    expect(rows[1]?.find('.co-handoff-list-link').exists()).toBe(false)
    expect(rows[0]?.get('.co-handoff-list-link').text()).toBe('有回稿')
    await rows[0]!.get('.co-handoff-list-link').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value).toMatchObject({ path: '/doc/doc_1', query: { handoff: 'handoff_1' } })
  })

  it('does not restore old handoff badges when a poll completes after a newer route load', async () => {
    let oldSummary: ((response: Response) => void) | undefined
    let calls = 0
    const { wrapper, router } = await mountDocs((url) => {
      if (url.endsWith('/api/handoffs/summary')) {
        calls++
        if (calls === 2) return new Promise<Response>(resolve => { oldSummary = resolve })
        return json({items:{}})
      }
      if (url.endsWith('/api/sync')) return json(makeSync())
      return json(makeListing(['同名文档']))
    })
    await clickRefresh(wrapper)
    expect(oldSummary).toBeDefined()
    await router.replace('/?q=同名')
    await flushPromises()
    oldSummary!(json({items:{doc_1:{id:'handoff_old',state:'returned',delivered_at:null}}}))
    await flushPromises()
    expect(wrapper.find('.co-handoff-list-link').exists()).toBe(false)
  })

  const advance = async (ms: number) => {
    await vi.advanceTimersByTimeAsync(ms)
    await flushPromises()
  }

  const assertNoFloatingFeedback = (wrapper: VueWrapper) => {
    expect(wrapper.find('[data-list-refresh-feedback]').exists()).toBe(false)
    expect(wrapper.find('[data-list-refresh-wrap]').exists()).toBe(false)
    expect(wrapper.find('.co-notice').exists()).toBe(false)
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

  it('shows spinning icon while loading, then inline "已是最新" without icon for 1500ms and no floating pill', async () => {
    const sync = makeSync(1)
    let resolveSync: ((res: Response) => void) | undefined
    const { wrapper } = await mountDocs((url) =>
      url.includes('/api/sync')
        ? new Promise<Response>((resolve) => { resolveSync = resolve })
        : json(makeListing(['初始文档'], 1)),
    )
    const btn = wrapper.find('[data-list-manual-refresh]')
    expect(btn.text()).toBe('刷新')
    expect(btn.find('svg').exists()).toBe(true)
    expect(btn.attributes('data-refresh-state')).toBe('idle')
    expect(btn.attributes('title')).toBe('刷新文档列表')
    assertNoFloatingFeedback(wrapper)

    await btn.trigger('click')
    expect(btn.attributes('disabled')).toBeDefined()
    expect(btn.attributes('data-refresh-state')).toBe('loading')
    expect(btn.find('.co-spin').exists()).toBe(true)
    expect(btn.text()).toBe('刷新')
    expect(btn.attributes('title')).toBeUndefined()

    resolveSync!(json(sync))
    await flushPromises()

    assertNoFloatingFeedback(wrapper)
    expect(btn.attributes('disabled')).toBeUndefined()
    expect(btn.attributes('data-refresh-state')).toBe('success')
    expect(btn.classes()).toContain('co-list-refresh-btn-success')
    expect(btn.find('svg').exists()).toBe(false)
    expect(btn.text()).toBe('已是最新')
    expect(btn.attributes('aria-label')).toBe('刷新文档列表')
    expect(btn.attributes('title')).toBeUndefined()
    expect(wrapper.find('[role="status"]').text()).toBe('已是最新')
    expect(getComputedStyle(btn.element).width).toBe('74px')
    expect(getComputedStyle(btn.element).paddingLeft).toBe('8px')
    expect(getComputedStyle(btn.element).paddingRight).toBe('8px')

    await advance(1499)
    expect(btn.text()).toBe('已是最新')
    await advance(1)
    expect(btn.text()).toBe('刷新')
    expect(btn.find('svg').exists()).toBe(true)
    expect(btn.attributes('data-refresh-state')).toBe('idle')
    expect(btn.attributes('title')).toBe('刷新文档列表')
  })

  it('shows inline "已刷新" for 1500ms when sync changes and resets timer on repeated click', async () => {
    let ver = 1
    let titles = ['旧文档']
    const { wrapper } = await mountDocs((url) =>
      url.includes('/api/sync') ? json(makeSync(ver, titles.length)) : json(makeListing(titles, ver)),
    )
    const btn = wrapper.find('[data-list-manual-refresh]')

    await clickRefresh(wrapper)
    expect(btn.text()).toBe('已是最新')
    await advance(1000)

    ver = 2
    titles = ['旧文档', '新文档']
    await clickRefresh(wrapper)
    assertNoFloatingFeedback(wrapper)
    expect(wrapper.text()).toContain('新文档')
    expect(btn.text()).toBe('已刷新')
    expect(btn.find('svg').exists()).toBe(false)
    expect(btn.attributes('data-refresh-state')).toBe('success')
    expect(wrapper.find('[role="status"]').text()).toBe('已刷新')

    await advance(1000)
    expect(btn.text()).toBe('已刷新')
    await advance(500)
    expect(btn.text()).toBe('刷新')
    expect(btn.find('svg').exists()).toBe(true)
  })

  it('shows red inline "点击重试" for 3000ms on failure with retryable aria-label and direct retry', async () => {
    let fail = true
    const { wrapper } = await mountDocs((url) =>
      url.includes('/api/sync')
        ? fail ? json({ error: { message: 'boom' } }, 500) : json(makeSync(1))
        : json(makeListing(['文档A'], 1)),
    )
    const btn = wrapper.find('[data-list-manual-refresh]')

    await clickRefresh(wrapper)
    assertNoFloatingFeedback(wrapper)
    expect(btn.attributes('disabled')).toBeUndefined()
    expect(btn.attributes('data-refresh-state')).toBe('error')
    expect(btn.classes()).toContain('co-list-refresh-btn-error')
    expect(btn.find('svg').exists()).toBe(false)
    expect(btn.text()).toBe('点击重试')
    expect(btn.attributes('aria-label')).toBe('刷新失败，点击重试')
    expect(wrapper.find('[role="status"]').text()).toBe('刷新失败，点击重试')

    await advance(2999)
    expect(btn.text()).toBe('点击重试')
    await advance(1)
    expect(btn.text()).toBe('刷新')
    expect(btn.find('svg').exists()).toBe(true)
    expect(btn.attributes('aria-label')).toBe('刷新文档列表')

    await clickRefresh(wrapper)
    expect(btn.text()).toBe('点击重试')

    fail = false
    await clickRefresh(wrapper)
    expect(btn.text()).toBe('已是最新')
    expect(btn.attributes('data-refresh-state')).toBe('success')
    expect(btn.attributes('aria-label')).toBe('刷新文档列表')
  })

  it('shows retryable "点击重试" when offline before or during refresh and recovers online', async () => {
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
    const btn = wrapper.find('[data-list-manual-refresh]')

    setOnline(false)
    await clickRefresh(wrapper)
    expect(syncCalls).toBe(0)
    expect(btn.text()).toBe('点击重试')
    assertNoFloatingFeedback(wrapper)

    await advance(2000)
    await clickRefresh(wrapper)
    await advance(2000)
    expect(btn.text()).toBe('点击重试')
    await advance(1000)
    expect(btn.text()).toBe('刷新')

    setOnline(true)
    await btn.trigger('click')
    setOnline(false)
    window.dispatchEvent(new Event('offline'))
    await flushPromises()
    expect(btn.text()).toBe('点击重试')
    resolveSync?.(json(makeSync(1)))

    setOnline(true)
    await clickRefresh(wrapper)
    expect(btn.text()).toBe('已是最新')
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
    const btn = wrapper.find('[data-list-manual-refresh]')

    await advance(5000)
    mode = 'updated'
    await advance(5000)
    expect(wrapper.text()).toContain('自动更新')
    mode = 'error'
    await advance(5000)
    expect(btn.text()).toBe('刷新')
    assertNoFloatingFeedback(wrapper)

    mode = 'abort'
    await btn.trigger('click')
    rejectSync!(new DOMException('Aborted', 'AbortError'))
    await flushPromises()
    expect(btn.text()).toBe('刷新')

    mode = 'stale'
    await btn.trigger('click')
    await flushPromises()
    await router.push('/?status=finalized')
    resolveDocs!(json(makeListing(['过期数据'], 2)))
    await flushPromises()
    expect(btn.text()).toBe('刷新')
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
    expect(wrapper.find('[data-list-manual-refresh]').text()).toBe('已是最新')

    const clearSpy = vi.spyOn(globalThis, 'clearTimeout')
    wrapper.unmount()
    activeWrapper = null
    expect(clearSpy).toHaveBeenCalled()
  })
})
