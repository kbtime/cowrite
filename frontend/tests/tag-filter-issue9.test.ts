import { readFileSync } from 'node:fs'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { sessionState } from '../src/auth'
import Docs from '../src/views/Docs.vue'
import CoFolderDrawer from '../src/workbench/CoFolderDrawer.vue'
import CoFolderRail from '../src/workbench/CoFolderRail.vue'
import {
  buildQuickTags,
  computeTagPopoverPosition,
  filterTags,
  highlightTagName,
  isShortMobileViewport,
  sortTags,
} from '../src/workbench/tagFilter'
import type { Folder, Listing, Summary, TagCount } from '../src/workbench/types'

const LONG_TAG_NAME = '无障碍语音导航与读屏兼容性验收记录及移动端辅助技术适配复测表'

const SAMPLE_FOLDER: Folder = {
  id: 'f_demo',
  name: '示例文件夹',
  parent_id: null,
  path: '示例文件夹',
  doc_count: 16,
  created_at: '2026-12-01T00:00:00+00:00',
  updated_at: '2026-12-01T00:00:00+00:00',
}

function buildSample120Tags(): TagCount[] {
  const base: TagCount[] = [
    { name: '产品设计', count: 32 },
    { name: '交互规范', count: 28 },
    { name: '用户研究', count: 24 },
    { name: '会议纪要', count: 21 },
    { name: '版本发布', count: 18 },
    { name: '设计系统', count: 16 },
    { name: '需求评审', count: 14 },
    { name: '项目复盘', count: 13 },
    { name: '移动端', count: 12 },
    { name: '内容策略', count: 11 },
    { name: '无障碍设计', count: 8 },
    { name: 'API设计', count: 5 },
    { name: '无障碍走查', count: 2 },
    { name: LONG_TAG_NAME, count: 1 },
  ]
  const used = new Set(base.map((t) => t.name))
  let idx = 1
  while (base.length < 120) {
    const name = `合成标签${String(idx).padStart(3, '0')}`
    idx++
    if (used.has(name)) continue
    used.add(name)
    base.push({
      name,
      count: base.length < 60 ? 6 : base.length < 95 ? 3 : 1,
    })
  }
  return base
}

function makeSummary(index: number, overrides: Partial<Summary> = {}): Summary {
  const statuses: Summary['status'][] = ['pending_review', 'revising', 'finalized']
  return {
    id: `doc_${index}`,
    title: `合成文档 ${index}`,
    status: statuses[index % 3],
    source_type: index % 2 === 0 ? 'manual' : 'bot_push',
    source_meta: index % 2 === 0 ? {} : { agent: 'Codex' },
    folder_id: index <= 16 ? SAMPLE_FOLDER.id : null,
    folder_path: index <= 16 ? SAMPLE_FOLDER.path : null,
    tags: [],
    revision: 1,
    content_revision: 1,
    sync_version: 1,
    open_count: 0,
    pending_count: 0,
    review_url: `https://example.test/doc/doc_${index}`,
    created_at: '2026-12-20T09:00:00+00:00',
    updated_at: '2026-12-20T09:00:00+00:00',
    ...overrides,
  }
}

function buildSynthetic96Docs(tags: TagCount[]): Summary[] {
  const docs: Summary[] = []
  for (let i = 1; i <= 96; i++) {
    let status: Summary['status'] = 'revising'
    if (i <= 26 && i !== 10) status = 'pending_review'
    else if (i > 65) status = 'finalized'
    const docTags: string[] = []
    if (i === 9) docTags.push('无障碍走查', '读屏体验')
    if (i === 10) docTags.push('无障碍走查', '键盘操作')
    if (i <= 8) docTags.push('无障碍设计')
    if (i <= 5) docTags.push('API设计')
    if (i === 83) docTags.push(LONG_TAG_NAME)
    if (i <= 32) docTags.push('产品设计')
    if (i <= 28 && docTags.length < 7) docTags.push('交互规范')
    docs.push(
      makeSummary(i, {
        title:
          i === 9
            ? '从搜索框到正文的读屏体验记录'
            : i === 10
              ? '用键盘浏览文档目录的复测报告'
              : `合成文档 ${i}`,
        status,
        tags: docTags,
      }),
    )
  }
  // Sanity reference so linter keeps parameter used.
  void tags.length
  return docs
}

function filterDocsResponse(
  docs: Summary[],
  allTags: TagCount[],
  urlString: string,
): Listing {
  const url = new URL(urlString, 'http://127.0.0.1:8092')
  const page = Math.max(1, Number(url.searchParams.get('page')) || 1)
  const pageSize = Number(url.searchParams.get('page_size')) === 50 ? 50 : 20
  const q = (url.searchParams.get('q') || '').trim().toLowerCase()
  const folderId = (url.searchParams.get('folder_id') || '').trim()
  const status = (url.searchParams.get('status') || '').trim()
  const tag = (url.searchParams.get('tag') || '').trim().toLowerCase()

  const scopedDocs = docs.filter((doc) => {
    if (q && !doc.title.toLowerCase().includes(q)) return false
    if (folderId === 'unfiled' && doc.folder_id !== null) return false
    if (folderId && folderId !== 'unfiled' && doc.folder_id !== folderId) return false
    return true
  })

  const scopedTags: TagCount[] =
    q || folderId
      ? (() => {
          const map = new Map<string, { name: string; count: number }>()
          for (const doc of scopedDocs) {
            for (const name of new Set(doc.tags)) {
              const key = name.toLowerCase()
              const existing = map.get(key)
              if (existing) existing.count += 1
              else map.set(key, { name, count: 1 })
            }
          }
          return Array.from(map.values())
        })()
      : allTags

  const tagFiltered = tag
    ? scopedDocs.filter((doc) => doc.tags.some((t) => t.toLowerCase() === tag))
    : scopedDocs

  const counts = { all: 0, pending_review: 0, revising: 0, finalized: 0 }
  for (const doc of tagFiltered) {
    counts.all += 1
    counts[doc.status] += 1
  }

  const finalDocs = status ? tagFiltered.filter((doc) => doc.status === status) : tagFiltered
  const start = (page - 1) * pageSize
  return {
    items: finalDocs.slice(start, start + pageSize),
    total: finalDocs.length,
    page,
    page_size: pageSize,
    status_counts: counts,
    folders: [SAMPLE_FOLDER],
    tags: scopedTags,
    total_count: docs.length,
    unfiled_count: docs.filter((d) => !d.folder_id).length,
    sync: null,
  }
}

function setViewport(width: number, height: number, offsetTop = 0) {
  Object.defineProperty(window, 'innerWidth', { configurable: true, writable: true, value: width })
  Object.defineProperty(window, 'innerHeight', { configurable: true, writable: true, value: height })
  const listeners = new Map<string, Set<EventListener>>()
  const visualViewport = {
    width,
    height,
    offsetTop,
    addEventListener: (type: string, fn: EventListener) => {
      if (!listeners.has(type)) listeners.set(type, new Set())
      listeners.get(type)!.add(fn)
    },
    removeEventListener: (type: string, fn: EventListener) => {
      listeners.get(type)?.delete(fn)
    },
    dispatchEvent: (event: Event) => {
      listeners.get(event.type)?.forEach((fn) => fn(event))
      return true
    },
  }
  Object.defineProperty(window, 'visualViewport', {
    configurable: true,
    writable: true,
    value: visualViewport,
  })
  window.dispatchEvent(new Event('resize'))
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  document.body.innerHTML = ''
  document.documentElement.dataset.outlineInput = 'keyboard'
  setViewport(1440, 900)
})

afterEach(() => {
  vi.restoreAllMocks()
  document.body.innerHTML = ''
})

describe('tagFilter pure helpers', () => {
  it('sorts by count DESC with zh-CN tie breaking without mutating input', () => {
    const raw: TagCount[] = [
      { name: '项目复盘', count: 5 },
      { name: '产品设计', count: 10 },
      { name: '版本发布', count: 5 },
      { name: 'API设计', count: 5 },
    ]
    const snapshot = raw.map((item) => ({ ...item }))
    const sorted = sortTags(raw)
    expect(raw).toEqual(snapshot)
    expect(sorted[0].name).toBe('产品设计')
    const tied = sorted.slice(1).map((t) => t.name)
    expect(tied).toEqual([...tied].sort((a, b) => a.localeCompare(b, 'zh-CN')))
  })

  it('pins low-frequency selected tag to row 1, dedupes top-5 selection, and keeps missing selected tag at count 0', () => {
    const sorted = sortTags(buildSample120Tags())
    const baseTop5 = buildQuickTags(sorted, '', 5).map((t) => t.name)
    expect(baseTop5).toEqual(['产品设计', '交互规范', '用户研究', '会议纪要', '版本发布'])

    const lowSelected = buildQuickTags(sorted, '无障碍走查', 5)
    expect(lowSelected).toHaveLength(5)
    expect(lowSelected[0]).toEqual({ name: '无障碍走查', count: 2, selected: true, missingInScope: false })
    expect(lowSelected.slice(1).map((t) => t.name)).toEqual(['产品设计', '交互规范', '用户研究', '会议纪要'])

    const topSelected = buildQuickTags(sorted, '用户研究', 5)
    expect(topSelected).toHaveLength(5)
    expect(new Set(topSelected.map((t) => t.name)).size).toBe(5)
    expect(topSelected[0].name).toBe('用户研究')
    expect(topSelected[0].selected).toBe(true)

    const missingSelected = buildQuickTags(sorted, '不存在标签', 5)
    expect(missingSelected).toHaveLength(5)
    expect(missingSelected[0]).toEqual({ name: '不存在标签', count: 0, selected: true, missingInScope: true })
    expect(missingSelected.slice(1).map((t) => t.name)).toEqual(['产品设计', '交互规范', '用户研究', '会议纪要'])
  })

  it('supports Chinese fragment, case-insensitive English substring, safe highlights, and popover bounds', () => {
    const sorted = sortTags(buildSample120Tags())
    expect(filterTags(sorted, '无障碍').map((t) => t.name)).toEqual([
      '无障碍设计',
      '无障碍走查',
      LONG_TAG_NAME,
    ])
    expect(filterTags(sorted, 'api').map((t) => t.name)).toEqual(['API设计'])
    expect(filterTags(sorted, '语音翻译')).toHaveLength(0)
    expect(highlightTagName('API设计', 'api')).toEqual([
      { text: 'API', match: true },
      { text: '设计', match: false },
    ])
    expect(isShortMobileViewport(320, 568)).toBe(true)
    expect(isShortMobileViewport(390, 844)).toBe(false)

    const box = computeTagPopoverPosition(
      { left: 32, right: 252, top: 380, bottom: 416 },
      { width: 1024, height: 640 },
    )
    expect(box.width).toBe(344)
    expect(box.maxHeight).toBe(460)
    expect(box.left).toBe(262)
    expect(box.top + box.maxHeight).toBeLessThanOrEqual(640 - 12)
  })
})

describe('CoFolderRail boundary counts & desktop popover behavior', () => {
  it.each([0, 5, 8, 10, 11, 120, 500])('handles %i tags with bounded quick rows and full browsing', async (count) => {
    const tags: TagCount[] = Array.from({ length: count }, (_, i) => ({
      name: `标签${String(i + 1).padStart(3, '0')}`,
      count: count - i + 1,
    }))
    const wrapper = mount(CoFolderRail, {
      attachTo: document.body,
      props: {
        folders: [SAMPLE_FOLDER],
        tags,
        selectedFolderId: '',
        selectedTag: '',
        totalCount: 96,
        unfiledCount: 80,
        collapsed: false,
      },
    })
    expect(wrapper.find('[data-tag-total-count]').text()).toBe(String(count))
    expect(wrapper.findAll('[data-tag-pill]')).toHaveLength(Math.min(count, 5))
    expect(wrapper.find('[data-tag-expand-toggle]').exists()).toBe(false)

    const trigger = wrapper.find('[data-tag-picker-trigger]')
    if (count === 0) {
      expect(trigger.exists()).toBe(false)
      expect(wrapper.find('[data-tag-empty]').text()).toContain('暂无标签')
    } else {
      expect(trigger.exists()).toBe(true)
      await trigger.trigger('click')
      const options = document.body.querySelectorAll('[data-tag-option]')
      expect(options).toHaveLength(count)
      expect(options[count - 1].getAttribute('data-tag-option')).toBe(`标签${String(count).padStart(3, '0')}`)
    }
    wrapper.unmount()
  })

  it('keeps missing selected tag visible with count 0 and clear button without inflating total', async () => {
    const wrapper = mount(CoFolderRail, {
      attachTo: document.body,
      props: {
        folders: [SAMPLE_FOLDER],
        tags: [],
        selectedFolderId: 'f_demo',
        selectedTag: '过时标签',
        totalCount: 96,
        unfiledCount: 80,
        collapsed: false,
      },
    })
    expect(wrapper.find('[data-tag-total-count]').text()).toBe('0')
    const missingPill = wrapper.find('[data-tag-pill="过时标签"]')
    expect(missingPill.exists()).toBe(true)
    expect(missingPill.attributes('data-tag-missing')).toBe('true')
    expect(missingPill.text()).toContain('0')
    expect(wrapper.find('[data-tag-empty-scope]').exists()).toBe(true)
    await wrapper.find('[data-tag-clear-inline]').trigger('click')
    expect(wrapper.emitted('clearTag')).toHaveLength(1)
    wrapper.unmount()
  })

  it('supports keyboard navigation, Escape focus return, pointer outside close, and IME guards', async () => {
    const tags = buildSample120Tags()
    const wrapper = mount(CoFolderRail, {
      attachTo: document.body,
      props: {
        folders: [SAMPLE_FOLDER],
        tags,
        selectedFolderId: '',
        selectedTag: '',
        totalCount: 96,
        unfiledCount: 80,
        collapsed: false,
      },
    })
    const triggerEl = wrapper.find('[data-tag-picker-trigger]').element as HTMLButtonElement
    triggerEl.focus()
    await wrapper.find('[data-tag-picker-trigger]').trigger('click')
    const search = document.body.querySelector<HTMLInputElement>('[data-tag-picker-search]')!
    expect(search).not.toBeNull()

    // No match + clear search leaves document filter untouched
    search.value = '语音翻译'
    search.dispatchEvent(new Event('input'))
    await wrapper.vm.$nextTick()
    expect(document.body.querySelector('[data-tag-picker-summary]')?.textContent).toBe('找到 0 个标签')
    document.body.querySelector<HTMLButtonElement>('[data-tag-picker-empty-clear]')!.click()
    await wrapper.vm.$nextTick()
    expect(wrapper.emitted('toggleTag')).toBeUndefined()
    expect(document.body.querySelector('[data-tag-picker-summary]')?.textContent).toBe('全部标签 · 120')

    // Chinese fragment matches 3 items including 30-char long name
    search.value = '无障碍'
    search.dispatchEvent(new Event('input'))
    await wrapper.vm.$nextTick()
    expect(document.body.querySelector('[data-tag-picker-summary]')?.textContent).toBe('找到 3 个标签')
    expect(document.body.querySelector(`[data-tag-option="${LONG_TAG_NAME}"]`)?.textContent).toContain(LONG_TAG_NAME)

    // IME composing blocks Enter and Escape
    search.dispatchEvent(new Event('compositionstart'))
    search.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }))
    search.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    await wrapper.vm.$nextTick()
    expect(document.body.querySelector('[data-tag-popover]')).not.toBeNull()
    expect(wrapper.emitted('toggleTag')).toBeUndefined()

    search.dispatchEvent(new Event('compositionend'))
    search.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true, cancelable: true }))
    await wrapper.vm.$nextTick()
    expect(
      document.body.querySelector('[data-tag-option="无障碍走查"]')?.getAttribute('data-tag-active'),
    ).toBe('true')
    search.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }))
    await flushPromises()
    expect(wrapper.emitted('toggleTag')?.[0]).toEqual(['无障碍走查'])
    expect(document.body.querySelector('[data-tag-popover]')).toBeNull()
    expect(document.activeElement).toBe(triggerEl)

    // Escape closes and returns focus to trigger
    await wrapper.find('[data-tag-picker-trigger]').trigger('click')
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    await flushPromises()
    expect(document.body.querySelector('[data-tag-popover]')).toBeNull()
    expect(document.activeElement).toBe(triggerEl)

    // Pointer outside click closes without calling focus on trigger
    await wrapper.find('[data-tag-picker-trigger]').trigger('click')
    document.documentElement.dataset.outlineInput = 'pointer'
    const focusSpy = vi.spyOn(triggerEl, 'focus')
    document.body.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await flushPromises()
    expect(document.body.querySelector('[data-tag-popover]')).toBeNull()
    expect(focusSpy).not.toHaveBeenCalled()
    wrapper.unmount()
  })
})

describe('CoFolderDrawer mobile single-layer flow', () => {
  it('switches inside one drawer on 390x844, keeps drawer open on select, and handles back/clear/done', async () => {
    setViewport(390, 844)
    const tags = buildSample120Tags()
    const wrapper = mount(CoFolderDrawer, {
      attachTo: document.body,
      props: {
        folders: [SAMPLE_FOLDER],
        tags,
        selectedFolderId: '',
        selectedTag: '',
        totalCount: 96,
        unfiledCount: 80,
      },
    })
    await flushPromises()
    expect(document.body.querySelectorAll('[role="dialog"]')).toHaveLength(1)
    expect(document.body.querySelectorAll('[data-tag-pill]')).toHaveLength(5)

    document.body.querySelector<HTMLButtonElement>('[data-tag-picker-trigger]')!.click()
    await flushPromises()
    expect(document.body.querySelectorAll('[role="dialog"]')).toHaveLength(1)
    expect(document.body.querySelector('[data-tag-picker-back]')).not.toBeNull()

    const search = document.body.querySelector<HTMLInputElement>('[data-tag-picker-search]')!
    search.value = '无障碍'
    search.dispatchEvent(new Event('input'))
    await flushPromises()

    // IME composing blocks Escape closing the drawer
    search.dispatchEvent(new Event('compositionstart'))
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    await flushPromises()
    expect(wrapper.emitted('close')).toBeUndefined()
    search.dispatchEvent(new Event('compositionend'))

    document.body.querySelector<HTMLButtonElement>('[data-tag-option="无障碍走查"]')!.click()
    await flushPromises()
    expect(wrapper.emitted('toggleTag')?.[0]).toEqual(['无障碍走查'])
    expect(wrapper.emitted('close')).toBeUndefined()
    expect(document.body.querySelectorAll('[role="dialog"]')).toHaveLength(1)

    await wrapper.setProps({ selectedTag: '无障碍走查' })
    document.body.querySelector<HTMLButtonElement>('[data-tag-picker-back]')!.click()
    await flushPromises()
    expect(document.body.querySelectorAll('[data-tag-pill]')).toHaveLength(5)
    expect(document.body.querySelector('[data-tag-pill="无障碍走查"]')?.getAttribute('aria-pressed')).toBe('true')

    document.body.querySelector<HTMLButtonElement>('[data-drawer-clear-all]')!.click()
    expect(wrapper.emitted('clearAll')).toHaveLength(1)

    document.body.querySelector<HTMLButtonElement>('[data-drawer-done]')!.click()
    expect(wrapper.emitted('close')).toHaveLength(1)
    wrapper.unmount()
  })

  it('uses 2 quick rows + inline trigger on 320x568 and keeps picker reachable on keyboard-compressed height', async () => {
    setViewport(320, 568)
    const tags = buildSample120Tags()
    const wrapper = mount(CoFolderDrawer, {
      attachTo: document.body,
      props: {
        folders: [SAMPLE_FOLDER],
        tags,
        selectedFolderId: '',
        selectedTag: '无障碍走查',
        totalCount: 96,
        unfiledCount: 80,
      },
    })
    await flushPromises()
    const pills = document.body.querySelectorAll('[data-tag-pill]')
    expect(pills).toHaveLength(2)
    expect(pills[0].getAttribute('data-tag-pill')).toBe('无障碍走查')
    expect(document.body.querySelector('.co-tag-picker-trigger-compact')).not.toBeNull()
    expect(document.body.querySelector('[data-tag-clear-inline]')).not.toBeNull()

    document.body.querySelector<HTMLButtonElement>('[data-tag-picker-trigger]')!.click()
    await flushPromises()
    setViewport(320, 312)
    await flushPromises()

    const dialog = document.body.querySelector<HTMLElement>('.co-folder-drawer-dialog')!
    expect(dialog.classList.contains('co-drawer-keyboard-short')).toBe(true)
    expect(dialog.style.height).toBe('304px')
    expect(document.body.querySelector('[data-tag-picker-search]')).not.toBeNull()
    expect(document.body.querySelector('[data-tag-picker-back]')).not.toBeNull()
    expect(document.body.querySelector('[data-modal-close]')).not.toBeNull()
    expect(document.body.querySelector('[data-tag-picker-results]')).not.toBeNull()
    expect(document.body.querySelector('[data-drawer-done]')).not.toBeNull()
    wrapper.unmount()
  })
})

describe('Docs.vue integration with 96 synthetic docs and 120 tags', () => {
  it('preserves counts, resets page on tag change, keeps search local, and separates mobile clear button', async () => {
    setViewport(1440, 900)
    sessionState.loaded = true
    sessionState.authenticated = true
    sessionState.auth_mode = 'local'
    sessionState.user = { id: 1, username: 'admin', display_name: '管理员', role: 'admin' }

    const tags = buildSample120Tags()
    const docs = buildSynthetic96Docs(tags)
    let docsFetchCount = 0

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input)
      if (url.includes('/api/sync')) {
        return jsonResponse({
          doc_count: docs.length,
          max_updated_at: '2026-12-20T09:00:00+00:00',
          max_sync_version: 1,
          sync_version_sum: 96,
          folder_count: 1,
          folder_max_updated_at: '2026-12-01T00:00:00+00:00',
        })
      }
      docsFetchCount += 1
      return jsonResponse(filterDocsResponse(docs, tags, url))
    })

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: Docs },
        { path: '/settings', component: { template: '<div />' } },
      ],
    })
    await router.push('/?page=2&folder_id=f_demo&q=')
    await router.isReady()

    const wrapper = mount(RouterView, {
      attachTo: document.body,
      global: { plugins: [router] },
    })
    await flushPromises()
    await router.push('/?page=2')
    await flushPromises()

    expect(wrapper.find('[data-tag-total-count]').text()).toBe('120')
    expect(wrapper.findAll('[data-tag-pill]')).toHaveLength(5)
    const fetchesBeforeSearch = docsFetchCount

    await wrapper.find('[data-tag-picker-trigger]').trigger('click')
    const search = document.body.querySelector<HTMLInputElement>('[data-tag-picker-search]')!
    search.value = '无障碍'
    search.dispatchEvent(new Event('input'))
    await flushPromises()
    expect(docsFetchCount).toBe(fetchesBeforeSearch)
    expect(wrapper.text()).toContain('全部 96')

    document.body.querySelector<HTMLButtonElement>('[data-tag-option="无障碍走查"]')!.click()
    await flushPromises()

    expect(router.currentRoute.value.query.tag).toBe('无障碍走查')
    expect(router.currentRoute.value.query.page).toBe('1')
    expect(wrapper.text()).toContain('全部 2')
    expect(wrapper.text()).toContain('待审 1')
    expect(wrapper.text()).toContain('修订中 1')
    expect(wrapper.text()).toContain('已定稿 0')
    expect(wrapper.find('[data-tag-total-count]').text()).toBe('120')
    expect(wrapper.find('[data-folder-select=""]').text()).toContain('96')

    // Mobile split trigger has no nested button and clears only tag
    await router.push('/?folder_id=f_demo&status=pending_review&q=读屏&tag=无障碍走查')
    await flushPromises()
    const mobileControl = wrapper.find('[data-mobile-org-control]')
    expect(mobileControl.exists()).toBe(true)
    const nestedButtons = mobileControl.element.querySelectorAll('button button')
    expect(nestedButtons).toHaveLength(0)

    await wrapper.find('[data-mobile-tag-clear]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.tag).toBeUndefined()
    expect(router.currentRoute.value.query.folder_id).toBe('f_demo')
    expect(router.currentRoute.value.query.status).toBe('pending_review')
    expect(router.currentRoute.value.query.q).toBe('读屏')
    expect(router.currentRoute.value.query.page).toBe('1')

    // Status change & pagination preserve candidate tags in scope
    await router.push('/?status=finalized&page=2')
    await flushPromises()
    expect(wrapper.find('[data-tag-total-count]').text()).toBe('120')

    wrapper.unmount()
  })
})

describe('Issue #9 review regressions', () => {
  async function mountDocsWithRoute(initialUrl: string) {
    sessionState.loaded = true
    sessionState.authenticated = true
    sessionState.auth_mode = 'local'
    sessionState.user = { id: 1, username: 'admin', display_name: '管理员', role: 'admin' }

    const tags = buildSample120Tags()
    const docs = buildSynthetic96Docs(tags)

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input)
      if (url.includes('/api/sync')) {
        return jsonResponse({
          doc_count: docs.length,
          max_updated_at: '2026-12-20T09:00:00+00:00',
          max_sync_version: 1,
          sync_version_sum: 96,
          folder_count: 1,
          folder_max_updated_at: '2026-12-01T00:00:00+00:00',
        })
      }
      return jsonResponse(filterDocsResponse(docs, tags, url))
    })

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: Docs },
        { path: '/settings', component: { template: '<div />' } },
      ],
    })
    await router.push(initialUrl)
    await router.isReady()

    const wrapper = mount(RouterView, {
      attachTo: document.body,
      global: { plugins: [router] },
    })
    await flushPromises()
    return { wrapper, router, tags }
  }

  it('keeps active low-frequency tag visible and clearable when only the tag section is collapsed', async () => {
    setViewport(1440, 900)
    const { wrapper, router } = await mountDocsWithRoute(
      '/?folder_id=f_demo&status=pending_review&q=读屏&tag=无障碍走查&page=2',
    )

    // Collapse ONLY the tag section while keeping the desktop rail expanded
    const sectionToggle = wrapper.find('[data-tag-section-toggle]')
    await sectionToggle.trigger('click')
    await flushPromises()

    expect(sectionToggle.attributes('aria-expanded')).toBe('false')
    expect(wrapper.find('[data-folder-rail-toggle]').attributes('aria-expanded')).toBe('true')
    expect(wrapper.find('[data-tag-picker-trigger]').exists()).toBe(false)
    expect(wrapper.find('[data-active-tag-chip]').exists()).toBe(false)

    const collapsedPills = wrapper.findAll('[data-tag-pill]')
    expect(collapsedPills).toHaveLength(1)
    expect(collapsedPills[0].attributes('data-tag-pill')).toBe('无障碍走查')
    expect(collapsedPills[0].attributes('aria-pressed')).toBe('true')
    expect(wrapper.find('[data-tag-clear-inline]').exists()).toBe(true)

    // Re-expand: selected tag stays in row 1 without duplication (folder_id=f_demo & q=读屏 has 4 scoped tags)
    await sectionToggle.trigger('click')
    await flushPromises()
    expect(sectionToggle.attributes('aria-expanded')).toBe('true')
    const expandedPills = wrapper.findAll('[data-tag-pill]')
    expect(expandedPills).toHaveLength(4)
    expect(expandedPills[0].attributes('data-tag-pill')).toBe('无障碍走查')
    expect(wrapper.findAll('[data-tag-pill="无障碍走查"]')).toHaveLength(1)

    // Collapse again and clear tag inline: preserve folder/status/q, reset page=1, keep section collapsed & rail expanded
    await sectionToggle.trigger('click')
    await flushPromises()
    await wrapper.find('[data-tag-clear-inline]').trigger('click')
    await flushPromises()

    expect(router.currentRoute.value.query.tag).toBeUndefined()
    expect(router.currentRoute.value.query.folder_id).toBe('f_demo')
    expect(router.currentRoute.value.query.status).toBe('pending_review')
    expect(router.currentRoute.value.query.q).toBe('读屏')
    expect(router.currentRoute.value.query.page).toBe('1')
    expect(sectionToggle.attributes('aria-expanded')).toBe('false')
    expect(wrapper.find('[data-folder-rail-toggle]').attributes('aria-expanded')).toBe('true')
    expect(wrapper.findAll('[data-tag-pill]')).toHaveLength(0)

    wrapper.unmount()
  })

  it('keeps 1 row when collapsed and restores 5 deduplicated rows when re-expanded with 120 tags', async () => {
    const wrapper = mount(CoFolderRail, {
      attachTo: document.body,
      props: {
        folders: [SAMPLE_FOLDER],
        tags: buildSample120Tags(),
        selectedFolderId: '',
        selectedTag: '无障碍走查',
        totalCount: 96,
        unfiledCount: 80,
        collapsed: false,
      },
    })
    const toggle = wrapper.find('[data-tag-section-toggle]')
    await toggle.trigger('click')
    expect(wrapper.findAll('[data-tag-pill]')).toHaveLength(1)
    expect(wrapper.find('[data-tag-pill="无障碍走查"]').exists()).toBe(true)
    expect(wrapper.find('[data-tag-clear-inline]').exists()).toBe(true)

    await toggle.trigger('click')
    const pills = wrapper.findAll('[data-tag-pill]')
    expect(pills).toHaveLength(5)
    expect(pills[0].attributes('data-tag-pill')).toBe('无障碍走查')
    expect(wrapper.findAll('[data-tag-pill="无障碍走查"]')).toHaveLength(1)
    wrapper.unmount()
  })

  it('keeps missing-in-scope selected tag visible and clearable when tag section is collapsed', async () => {
    const wrapper = mount(CoFolderRail, {
      attachTo: document.body,
      props: {
        folders: [SAMPLE_FOLDER],
        tags: [],
        selectedFolderId: 'f_demo',
        selectedTag: '过时标签',
        totalCount: 96,
        unfiledCount: 80,
        collapsed: false,
      },
    })
    await wrapper.find('[data-tag-section-toggle]').trigger('click')
    expect(wrapper.find('[data-tag-total-count]').text()).toBe('0')
    expect(wrapper.find('[data-tag-empty-scope]').exists()).toBe(false)
    const missingPill = wrapper.find('[data-tag-pill="过时标签"]')
    expect(missingPill.exists()).toBe(true)
    expect(missingPill.attributes('data-tag-missing')).toBe('true')
    expect(missingPill.text()).toContain('0')
    await wrapper.find('[data-tag-clear-inline]').trigger('click')
    expect(wrapper.emitted('clearTag')).toHaveLength(1)
    wrapper.unmount()
  })

  it('collapses cleanly with zero rows and no empty text when no tag is selected', async () => {
    const wrapper = mount(CoFolderRail, {
      attachTo: document.body,
      props: {
        folders: [SAMPLE_FOLDER],
        tags: [],
        selectedFolderId: '',
        selectedTag: '',
        totalCount: 96,
        unfiledCount: 80,
        collapsed: false,
      },
    })
    await wrapper.find('[data-tag-section-toggle]').trigger('click')
    expect(wrapper.findAll('[data-tag-pill]')).toHaveLength(0)
    expect(wrapper.find('[data-tag-picker-trigger]').exists()).toBe(false)
    expect(wrapper.find('[data-tag-empty]').exists()).toBe(false)
    expect(wrapper.find('[data-tag-empty-scope]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('keeps active-tag-chip clear path when the entire desktop rail is collapsed', async () => {
    setViewport(1440, 900)
    const { wrapper, router } = await mountDocsWithRoute('/?folder_id=f_demo&status=pending_review&q=读屏&tag=无障碍走查')

    await wrapper.find('[data-folder-rail-toggle]').trigger('click')
    await flushPromises()
    const chip = wrapper.find('[data-active-tag-chip]')
    expect(chip.exists()).toBe(true)
    expect(chip.text()).toContain('无障碍走查')
    await chip.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.tag).toBeUndefined()
    expect(router.currentRoute.value.query.folder_id).toBe('f_demo')
    expect(router.currentRoute.value.query.status).toBe('pending_review')
    expect(router.currentRoute.value.query.q).toBe('读屏')
    wrapper.unmount()
  })

  it.each([
    [390, 844, 5],
    [320, 568, 2],
  ])('keeps single selected row without duplication when mobile drawer tag section collapses at %ix%i', async (w, h, expandedCount) => {
    setViewport(w, h)
    const wrapper = mount(CoFolderDrawer, {
      attachTo: document.body,
      props: {
        folders: [SAMPLE_FOLDER],
        tags: buildSample120Tags(),
        selectedFolderId: '',
        selectedTag: '无障碍走查',
        totalCount: 96,
        unfiledCount: 80,
      },
    })
    await flushPromises()
    expect(document.body.querySelectorAll('[data-tag-pill]')).toHaveLength(expandedCount)
    expect(document.body.querySelectorAll('[data-tag-pill="无障碍走查"]')).toHaveLength(1)

    document.body.querySelector<HTMLButtonElement>('[data-tag-section-toggle]')!.click()
    await flushPromises()
    expect(document.body.querySelectorAll('[data-tag-pill]')).toHaveLength(1)
    expect(document.body.querySelectorAll('[data-tag-pill="无障碍走查"]')).toHaveLength(1)
    expect(document.body.querySelector('[data-tag-clear-inline]')).not.toBeNull()
    document.body.querySelector<HTMLButtonElement>('[data-tag-clear-inline]')!.click()
    expect(wrapper.emitted('clearTag')).toHaveLength(1)
    wrapper.unmount()
  })

  it('blocks Escape while actively composing, then allows Escape after returning to directory without compositionend', async () => {
    setViewport(390, 844)
    const wrapper = mount(CoFolderDrawer, {
      attachTo: document.body,
      props: {
        folders: [SAMPLE_FOLDER],
        tags: buildSample120Tags(),
        selectedFolderId: '',
        selectedTag: '',
        totalCount: 96,
        unfiledCount: 80,
      },
    })
    await flushPromises()
    document.body.querySelector<HTMLButtonElement>('[data-tag-picker-trigger]')!.click()
    await flushPromises()

    const search = document.body.querySelector<HTMLInputElement>('[data-tag-picker-search]')!
    search.dispatchEvent(new Event('compositionstart'))
    await flushPromises()

    // While actively composing in picker, Escape must NOT close
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    await flushPromises()
    expect(wrapper.emitted('close')).toBeUndefined()

    // Return to directory WITHOUT firing compositionend
    document.body.querySelector<HTMLButtonElement>('[data-tag-picker-back]')!.click()
    await flushPromises()

    // Escape MUST now close the drawer
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    await flushPromises()
    expect(wrapper.emitted('close')).toHaveLength(1)
    wrapper.unmount()
  })

  it('allows backdrop click to close after returning to directory without compositionend', async () => {
    setViewport(390, 844)
    const wrapper = mount(CoFolderDrawer, {
      attachTo: document.body,
      props: {
        folders: [SAMPLE_FOLDER],
        tags: buildSample120Tags(),
        selectedFolderId: '',
        selectedTag: '',
        totalCount: 96,
        unfiledCount: 80,
      },
    })
    await flushPromises()
    document.body.querySelector<HTMLButtonElement>('[data-tag-picker-trigger]')!.click()
    await flushPromises()

    const search = document.body.querySelector<HTMLInputElement>('[data-tag-picker-search]')!
    search.dispatchEvent(new Event('compositionstart'))
    document.body.querySelector<HTMLButtonElement>('[data-tag-picker-back]')!.click()
    await flushPromises()

    const backdrop = document.body.querySelector<HTMLElement>('.co-drawer-backdrop')!
    backdrop.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await flushPromises()
    expect(wrapper.emitted('close')).toHaveLength(1)
    wrapper.unmount()
  })

  it('does not inherit stale composing state when re-entering picker after returning without compositionend', async () => {
    setViewport(390, 844)
    const wrapper = mount(CoFolderDrawer, {
      attachTo: document.body,
      props: {
        folders: [SAMPLE_FOLDER],
        tags: buildSample120Tags(),
        selectedFolderId: '',
        selectedTag: '',
        totalCount: 96,
        unfiledCount: 80,
      },
    })
    await flushPromises()
    document.body.querySelector<HTMLButtonElement>('[data-tag-picker-trigger]')!.click()
    await flushPromises()
    document.body.querySelector<HTMLInputElement>('[data-tag-picker-search]')!.dispatchEvent(new Event('compositionstart'))
    document.body.querySelector<HTMLButtonElement>('[data-tag-picker-back]')!.click()
    await flushPromises()

    // Re-enter picker: fresh input is NOT composing, so Escape and backdrop must close
    document.body.querySelector<HTMLButtonElement>('[data-tag-picker-trigger]')!.click()
    await flushPromises()
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    await flushPromises()
    expect(wrapper.emitted('close')).toHaveLength(1)

    const backdrop = document.body.querySelector<HTMLElement>('.co-drawer-backdrop')!
    backdrop.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await flushPromises()
    expect(wrapper.emitted('close')).toHaveLength(2)
    wrapper.unmount()
  })

  it.each([
    ['close button', '[data-modal-close]'],
    ['done button', '[data-drawer-done]'],
  ])('closes cleanly via %s mid-composition and reopens without stale composing state', async (_label, selector) => {
    setViewport(390, 844)
    const { wrapper } = await mountDocsWithRoute('/')

    // First open: start composition and explicitly close
    await wrapper.find('[data-mobile-org-trigger]').trigger('click')
    await flushPromises()
    document.body.querySelector<HTMLButtonElement>('.co-folder-drawer-dialog [data-tag-picker-trigger]')!.click()
    await flushPromises()
    document.body.querySelector<HTMLInputElement>('[data-tag-picker-search]')!.dispatchEvent(new Event('compositionstart'))
    document.body.querySelector<HTMLButtonElement>(selector)!.click()
    await flushPromises()
    expect(document.body.querySelector('.co-folder-drawer-dialog')).toBeNull()

    // Reopen: Escape closes cleanly
    await wrapper.find('[data-mobile-org-trigger]').trigger('click')
    await flushPromises()
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    await flushPromises()
    expect(document.body.querySelector('.co-folder-drawer-dialog')).toBeNull()

    // Reopen again: backdrop click closes cleanly
    await wrapper.find('[data-mobile-org-trigger]').trigger('click')
    await flushPromises()
    document.body.querySelector<HTMLElement>('.co-drawer-backdrop')!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await flushPromises()
    expect(document.body.querySelector('.co-folder-drawer-dialog')).toBeNull()

    wrapper.unmount()
  })
})

describe('P1 tag search focus & pointer-mode regressions', () => {
  let stylesheet: HTMLStyleElement

  beforeEach(() => {
    stylesheet = document.createElement('style')
    stylesheet.textContent = readFileSync('src/workbench/cowrite.css', 'utf8')
    document.head.appendChild(stylesheet)
  })

  afterEach(() => {
    stylesheet.remove()
  })

  it('does not auto-focus search or paint wrapper amber ring on desktop pointer open and pointer input focus', async () => {
    setViewport(1440, 900)
    document.documentElement.dataset.outlineInput = 'pointer'
    const wrapper = mount(CoFolderRail, {
      attachTo: document.body,
      props: {
        folders: [SAMPLE_FOLDER],
        tags: buildSample120Tags(),
        selectedFolderId: '',
        selectedTag: '',
        totalCount: 96,
        unfiledCount: 80,
        collapsed: false,
      },
    })
    try {
      const triggerEl = wrapper.find('[data-tag-picker-trigger]').element as HTMLButtonElement
      triggerEl.dispatchEvent(new Event('pointerdown', { bubbles: true }))
      triggerEl.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, detail: 1 }))
      await flushPromises()

      const search = document.body.querySelector<HTMLInputElement>('[data-tag-picker-search]')!
      const searchBox = document.body.querySelector<HTMLElement>('.co-tag-picker-search')!
      expect(search).not.toBeNull()
      expect(document.activeElement).not.toBe(search)

      // Directly clicking/focusing search input in pointer mode keeps it editable without amber ring
      search.dispatchEvent(new Event('pointerdown', { bubbles: true }))
      search.focus()
      search.value = '无障碍'
      search.dispatchEvent(new Event('input'))
      await flushPromises()

      expect(document.activeElement).toBe(search)
      expect(document.body.querySelector('[data-tag-picker-summary]')?.textContent).toBe('找到 3 个标签')
      const boxStyle = getComputedStyle(searchBox)
      expect(boxStyle.boxShadow).not.toMatch(/#b45309|rgb\(180,\s*83,\s*9\)/i)
      expect(boxStyle.borderColor).not.toMatch(/#b45309|rgb\(180,\s*83,\s*9\)/i)
    } finally {
      wrapper.unmount()
    }
  })

  it.each(['Enter', ' '])(
    'focuses search and shows wrapper amber ring on direct keyboard %j activation even after pointer mode, then handles Esc and switch back to pointer',
    async (key) => {
      setViewport(1440, 900)
      document.documentElement.dataset.outlineInput = 'pointer'
      const wrapper = mount(CoFolderRail, {
        attachTo: document.body,
        props: {
          folders: [SAMPLE_FOLDER],
          tags: buildSample120Tags(),
          selectedFolderId: '',
          selectedTag: '',
          totalCount: 96,
          unfiledCount: 80,
          collapsed: false,
        },
      })
      try {
        const triggerEl = wrapper.find('[data-tag-picker-trigger]').element as HTMLButtonElement
        triggerEl.focus()
        triggerEl.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }))
        triggerEl.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, detail: 0 }))
        await flushPromises()

        const search = document.body.querySelector<HTMLInputElement>('[data-tag-picker-search]')!
        const searchBox = document.body.querySelector<HTMLElement>('.co-tag-picker-search')!
        expect(document.documentElement.dataset.outlineInput).toBe('keyboard')
        expect(document.activeElement).toBe(search)
        expect(searchBox.classList.contains('co-tag-picker-search-focused')).toBe(true)

        const kbStyle = getComputedStyle(searchBox)
        expect(kbStyle.boxShadow).toMatch(/#b45309|rgb\(180,\s*83,\s*9\)/i)
        expect(kbStyle.borderColor).toMatch(/#b45309|rgb\(180,\s*83,\s*9\)/i)

        // Escape closes and returns focus to trigger
        document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
        await flushPromises()
        expect(document.body.querySelector('[data-tag-popover]')).toBeNull()
        expect(document.activeElement).toBe(triggerEl)

        // Switching back to mouse open must NOT auto-focus search or paint amber ring
        document.documentElement.dataset.outlineInput = 'pointer'
        triggerEl.dispatchEvent(new Event('pointerdown', { bubbles: true }))
        triggerEl.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, detail: 1 }))
        await flushPromises()

        const search2 = document.body.querySelector<HTMLInputElement>('[data-tag-picker-search]')!
        const searchBox2 = document.body.querySelector<HTMLElement>('.co-tag-picker-search')!
        expect(document.activeElement).not.toBe(search2)
        expect(getComputedStyle(searchBox2).boxShadow).not.toMatch(/#b45309|rgb\(180,\s*83,\s*9\)/i)
      } finally {
        wrapper.unmount()
      }
    },
  )

  it('does not auto-focus or paint amber wrapper ring on mobile drawer pointer interaction', async () => {
    setViewport(390, 844)
    document.documentElement.dataset.outlineInput = 'pointer'
    const wrapper = mount(CoFolderDrawer, {
      attachTo: document.body,
      props: {
        folders: [SAMPLE_FOLDER],
        tags: buildSample120Tags(),
        selectedFolderId: '',
        selectedTag: '',
        totalCount: 96,
        unfiledCount: 80,
      },
    })
    try {
      await flushPromises()

      const triggerEl = document.body.querySelector<HTMLButtonElement>('[data-tag-picker-trigger]')!
      triggerEl.dispatchEvent(new Event('pointerdown', { bubbles: true }))
      triggerEl.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, detail: 1 }))
      await flushPromises()

      const search = document.body.querySelector<HTMLInputElement>('[data-tag-picker-search]')!
      const searchBox = document.body.querySelector<HTMLElement>('.co-tag-picker-search')!
      expect(document.activeElement).not.toBe(search)

      search.dispatchEvent(new Event('pointerdown', { bubbles: true }))
      search.focus()
      search.value = 'API'
      search.dispatchEvent(new Event('input'))
      await flushPromises()

      expect(document.activeElement).toBe(search)
      expect(document.body.querySelector('[data-tag-picker-summary]')?.textContent).toBe('找到 1 个标签')
      const boxStyle = getComputedStyle(searchBox)
      expect(boxStyle.boxShadow).not.toMatch(/#b45309|rgb\(180,\s*83,\s*9\)/i)
      expect(boxStyle.borderColor).not.toMatch(/#b45309|rgb\(180,\s*83,\s*9\)/i)
    } finally {
      wrapper.unmount()
    }
  })
})
