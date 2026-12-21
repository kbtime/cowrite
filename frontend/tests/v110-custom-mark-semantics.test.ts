import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { sessionState } from '../src/auth'
import DocWorkbench from '../src/views/DocWorkbench.vue'
import Settings from '../src/views/Settings.vue'
import CoEditor from '../src/workbench/CoEditor.vue'
import { cloneDefaultMarkSemantics, formatMarkTooltip, MARK_KEYS } from '../src/workbench/markSemantics'
import type { Doc, MarkSemanticItem } from '../src/workbench/types'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function makeDoc(overrides: Partial<Doc> = {}): Doc {
  const md = overrides.content_md ?? '示例正文内容用于测试。'
  return {
    id: 'doc_marks',
    title: '标记语义测试',
    status: 'revising',
    source_type: 'manual',
    source_meta: {},
    folder_id: null,
    folder_path: null,
    tags: [],
    revision: 1,
    content_revision: 1,
    sync_version: 1,
    open_count: 0,
    pending_count: 0,
    review_url: 'https://docs.example.test/doc/doc_marks',
    created_at: '2026-01-01T00:00:00+00:00',
    updated_at: '2026-01-01T00:00:00+00:00',
    content_md: md,
    base_content_md: md,
    doc_json: null,
    annotations: [],
    manual_diffs: [],
    semantic_marks: [],
    snapshot_count: 1,
    undo_snapshot_id: null,
    ...overrides,
  }
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('Settings mark semantics tab', () => {
  it('renders 8 marks, saves custom instructions, and resets to defaults', async () => {
    sessionState.loaded = true
    sessionState.authenticated = true
    sessionState.auth_mode = 'password'
    sessionState.user = { id: 1, username: 'admin', display_name: '管理员', role: 'admin' }

    let currentItems: MarkSemanticItem[] = cloneDefaultMarkSemantics()
    let isDefault = true
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input)
      const method = (init?.method || 'GET').toUpperCase()
      if (url.endsWith('/api/settings/llm')) {
        return jsonResponse({
          configured: false,
          source: 'none',
          base_url: '',
          api_key_configured: false,
          api_key_masked: '',
          fast_model: 'gpt-4o-mini',
          strong_model: 'gpt-4o',
          timeout_s: 90,
        })
      }
      if (url.includes('/api/tokens')) {
        return jsonResponse({
          items: [],
          total: 0,
          page: 1,
          page_size: 10,
          counts: { all: 0, active: 0, inactive: 0 },
        })
      }
      if (url.endsWith('/api/settings/marks/reset') && method === 'POST') {
        currentItems = cloneDefaultMarkSemantics()
        isDefault = true
        return jsonResponse({ items: currentItems, is_default: true })
      }
      if (url.endsWith('/api/settings/marks') && method === 'PUT') {
        const body = JSON.parse(String(init?.body || '{}')) as {
          items: Array<{ key: string; label: string; instruction: string }>
        }
        currentItems = currentItems.map((item) => {
          const hit = body.items.find((entry) => entry.key === item.key)
          return hit ? { ...item, label: hit.label, instruction: hit.instruction } : item
        })
        isDefault = false
        return jsonResponse({ items: currentItems, is_default: false })
      }
      if (url.endsWith('/api/settings/marks') && method === 'GET') {
        return jsonResponse({ items: currentItems, is_default: isDefault })
      }
      return jsonResponse({})
    })

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: { template: '<div />' } },
        { path: '/settings', component: Settings },
        { path: '/login', component: { template: '<div />' } },
      ],
    })
    await router.push('/settings')
    await router.isReady()

    const wrapper = mount(Settings, { global: { plugins: [router] } })
    await flushPromises()

    await wrapper.find('[data-tab="marks"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-panel="marks"]').exists()).toBe(true)
    expect(wrapper.find('[data-marks-status-badge]').text()).toBe('默认配置')
    expect(wrapper.findAll('[data-mark-row]')).toHaveLength(8)
    for (const key of MARK_KEYS) {
      expect(wrapper.find(`.cw-mark-sample-${key}`).exists()).toBe(true)
    }

    await wrapper.find('[data-mark-instruction="red"]').setValue('全面改写')
    await wrapper.find('[data-mark-instruction="yellow"]').setValue('再细化')
    await wrapper.find('[data-mark-instruction="strike"]').setValue('直接删除')
    await wrapper.find('[data-panel="marks"] form').trigger('submit')
    await flushPromises()

    const putCall = fetchSpy.mock.calls.find(
      ([u, opts]) => String(u).endsWith('/api/settings/marks') && (opts?.method || 'GET').toUpperCase() === 'PUT',
    )
    expect(putCall).toBeTruthy()
    expect(wrapper.find('[data-marks-status-badge]').text()).toBe('已自定义')
    expect(wrapper.find('[data-marks-feedback]').text()).toContain('已保存')

    await wrapper.find('[data-reset-marks]').trigger('click')
    await flushPromises()

    const resetCall = fetchSpy.mock.calls.find(
      ([u, opts]) => String(u).endsWith('/api/settings/marks/reset') && (opts?.method || 'GET').toUpperCase() === 'POST',
    )
    expect(resetCall).toBeTruthy()
    expect(wrapper.find('[data-marks-status-badge]').text()).toBe('默认配置')
    expect(wrapper.find('[data-marks-feedback]').text()).toContain('已恢复默认')
    expect((wrapper.find('[data-mark-instruction="red"]').element as HTMLInputElement).value).toBe(
      '重点修改或重写，修正事实、逻辑或表达问题',
    )
    wrapper.unmount()
  })
})

describe('CoEditor bubble toolbar & DocWorkbench markSemantics wiring', () => {
  it('formats mark tooltips cleanly for custom and empty instructions', () => {
    const custom = {
      red: { label: '红标', instruction: '全面改写' },
      bold: { label: '加粗', instruction: '' },
    }
    expect(formatMarkTooltip('red', custom)).toBe('红标 · 全面改写')
    expect(formatMarkTooltip('bold', custom)).toBe('加粗')
  })

  it('displays reactive custom mark titles and aria-labels on bubble toolbar buttons', async () => {
    const wrapper = mount(CoEditor, {
      props: {
        md: '第一段示例文字用于划词浮条测试。',
        baseMd: '第一段示例文字用于划词浮条测试。',
        json: null,
        annotations: [],
        source: false,
        markSemantics: {
          red: { label: '标红', instruction: '全面改写' },
          yellow: { label: '标黄', instruction: '再细化' },
          strike: { label: '删除线', instruction: '直接删除' },
          bold: { label: '加粗', instruction: '' },
        },
      },
    })
    await flushPromises()

    // Select a non-empty text range using TipTap editor instance via exposed locate()
    const vm = wrapper.vm as unknown as { locate: (start: number, end: number) => boolean }
    const located = vm.locate(0, 4)
    expect(located).toBe(true)
    await nextTick()
    await flushPromises()

    const bubble = wrapper.find('.co-bubble')
    expect(bubble.exists()).toBe(true)
    expect(bubble.find('[data-mark-tool="red"]').attributes('title')).toBe('标红 · 全面改写')
    expect(bubble.find('[data-mark-tool="red"]').attributes('aria-label')).toBe('标红 · 全面改写')
    expect(bubble.find('[data-mark-tool="yellow"]').attributes('title')).toBe('标黄 · 再细化')
    expect(bubble.find('[data-mark-tool="strike"]').attributes('title')).toBe('删除线 · 直接删除')
    expect(bubble.find('[data-mark-tool="bold"]').attributes('title')).toBe('加粗')
    expect(bubble.find('[data-mark-tool="erase"]').attributes('title')).toBe('清除标记')

    await wrapper.setProps({
      markSemantics: {
        red: { label: '红标', instruction: '核对数据' },
      },
    })
    await nextTick()
    expect(bubble.find('[data-mark-tool="red"]').attributes('title')).toBe('红标 · 核对数据')
    wrapper.unmount()
  })

  it('passes doc.mark_semantics from GET /api/docs/{id} to CoEditor', async () => {
    sessionState.loaded = true
    sessionState.authenticated = true
    sessionState.auth_mode = 'password'
    sessionState.user = { id: 1, username: 'admin', display_name: '管理员', role: 'admin' }

    const doc = makeDoc({
      mark_semantics: {
        red: { label: '标红', instruction: '全面改写' },
        yellow: { label: '标黄', instruction: '再细化' },
        strike: { label: '删除线', instruction: '直接删除' },
      },
    })

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input)
      if (url.includes('/sync')) {
        return jsonResponse({
          changed: false,
          content_changed: false,
          meta_changed: false,
          revision: 1,
          content_revision: 1,
          sync_version: 1,
          updated_at: doc.updated_at,
        })
      }
      return jsonResponse(doc)
    })

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: { template: '<div />' } },
        { path: '/doc/:docId', component: DocWorkbench },
        { path: '/settings', component: { template: '<div />' } },
      ],
    })
    await router.push('/doc/doc_marks')
    await router.isReady()

    const wrapper = mount(RouterView, {
      global: {
        plugins: [router],
        stubs: { CoEditor: true, CoRevisionPane: true, CoHistory: true },
      },
    })
    await flushPromises()

    const editorStub = wrapper.findComponent(CoEditor)
    expect(editorStub.exists()).toBe(true)
    const passed = editorStub.props('markSemantics') as Record<string, { label: string; instruction: string }>
    expect(passed.red).toEqual({ label: '标红', instruction: '全面改写' })
    expect(passed.yellow).toEqual({ label: '标黄', instruction: '再细化' })
    expect(passed.strike).toEqual({ label: '删除线', instruction: '直接删除' })
    wrapper.unmount()
  })
})
