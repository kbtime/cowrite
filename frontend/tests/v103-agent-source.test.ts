import { readFileSync } from 'node:fs'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { sessionState } from '../src/auth'
import Docs from '../src/views/Docs.vue'
import DocWorkbench from '../src/views/DocWorkbench.vue'
import CoEditor from '../src/workbench/CoEditor.vue'
import { resolveDocSourceLabel, type Doc, type Listing, type Summary } from '../src/workbench/types'

function makeSummary(overrides: Partial<Summary> = {}): Summary {
  return {
    id: 'doc_1',
    title: '测试文档',
    status: 'pending_review',
    source_type: 'bot_push',
    source_meta: {},
    folder_id: null,
    folder_path: null,
    tags: [],
    revision: 1,
    content_revision: 1,
    sync_version: 1,
    open_count: 0,
    pending_count: 0,
    review_url: 'https://docs.example.test/doc/doc_1',
    created_at: '2026-01-01T00:00:00+00:00',
    updated_at: '2026-01-01T00:00:00+00:00',
    ...overrides,
  }
}

function makeDoc(overrides: Partial<Doc> = {}): Doc {
  const md = overrides.content_md ?? '# 标题\n\n正文'
  return {
    ...makeSummary(overrides),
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

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('resolveDocSourceLabel', () => {
  it('resolves upload, manual, ai_draft and bot_push priorities accurately', () => {
    expect(resolveDocSourceLabel({ source_type: 'upload', source_meta: { agent: '写作助手' } })).toBe('本地上传')
    expect(resolveDocSourceLabel({ source_type: 'manual', source_meta: { agent: '写作助手' } })).toBe('网页新建')
    expect(resolveDocSourceLabel({ source_type: 'ai_draft', source_meta: {} })).toBe('AI 起草')
    expect(
      resolveDocSourceLabel({
        source_type: 'bot_push',
        source_meta: { agent: ' Claude Code ', source_agent: 'Research Bot', token_name: '写作助手' },
      }),
    ).toBe('Claude Code')
    expect(
      resolveDocSourceLabel({
        source_type: 'bot_push',
        source_meta: { agent: '   ', source_agent: ' Research Bot ', token_name: '写作助手' },
      }),
    ).toBe('Research Bot')
    expect(
      resolveDocSourceLabel({
        source_type: 'bot_push',
        source_meta: { agent: '', source_agent: '  ', token_name: ' 写作助手 ' },
      }),
    ).toBe('写作助手')
    expect(resolveDocSourceLabel({ source_type: 'bot_push', source_meta: {} })).toBe('Agent')
    expect(
      resolveDocSourceLabel({
        source_type: 'bot_push',
        source_meta: { agent: '  ', source_agent: '', token_name: '\n\t' },
      }),
    ).toBe('Agent')
  })
})

describe('Docs list & DocWorkbench source display', () => {
  let stylesheet: HTMLStyleElement

  beforeEach(() => {
    stylesheet = document.createElement('style')
    stylesheet.textContent = readFileSync('src/workbench/cowrite.css', 'utf8')
    document.head.appendChild(stylesheet)
  })

  afterEach(() => {
    stylesheet.remove()
  })

  it('renders exact agent names and fallback labels with title tooltips in Docs list', async () => {
    sessionState.loaded = true
    sessionState.authenticated = true
    sessionState.auth_mode = 'password'
    sessionState.user = { id: 1, username: 'admin', display_name: '管理员', role: 'admin' }

    const longName = '超长自动化写作与深度审阅助手名称示例用于测试截断'
    const listing: Listing = {
      items: [
        makeSummary({ id: 'doc_a', title: '文档A', source_type: 'bot_push', source_meta: { agent: '写作助手' } }),
        makeSummary({
          id: 'doc_b',
          title: '文档B',
          source_type: 'bot_push',
          source_meta: { source_agent: 'Research Bot', token_name: '写作助手' },
        }),
        makeSummary({ id: 'doc_c', title: '文档C', source_type: 'bot_push', source_meta: { token_name: longName } }),
        makeSummary({ id: 'doc_d', title: '文档D', source_type: 'bot_push', source_meta: {} }),
        makeSummary({ id: 'doc_e', title: '文档E', source_type: 'upload', source_meta: {} }),
        makeSummary({ id: 'doc_f', title: '文档F', source_type: 'manual', source_meta: {} }),
      ],
      total: 6,
      page: 1,
      page_size: 20,
      status_counts: { all: 6, pending_review: 6, revising: 0, finalized: 0 },
      folders: [],
      tags: [],
      total_count: 6,
      unfiled_count: 6,
      sync: null,
    }

    vi.spyOn(globalThis, 'fetch').mockImplementation(async () => jsonResponse(listing))

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: Docs },
        { path: '/settings', component: { template: '<div />' } },
      ],
    })
    await router.push('/')
    await router.isReady()

    const wrapper = mount(RouterView, {
      attachTo: document.body,
      global: { plugins: [router] },
    })
    await flushPromises()

    const badges = wrapper.findAll('[data-doc-source]')
    expect(badges).toHaveLength(6)
    expect(badges.map((b) => b.text())).toEqual(['写作助手', 'Research Bot', longName, 'Agent', '本地上传', '网页新建'])
    expect(badges[2].attributes('title')).toBe(longName)
    expect(badges[0].attributes('title')).toBe('写作助手')
    for (const badge of badges) {
      const style = getComputedStyle(badge.get('span').element)
      expect(style.resize).not.toBe('vertical')
      expect(style.minHeight).not.toMatch(/vh$/)
      expect(style.whiteSpace).toBe('nowrap')
      expect(style.overflow).toBe('hidden')
      expect(style.textOverflow).toBe('ellipsis')
    }
    wrapper.unmount()
  })

  it('keeps Markdown source sizing and wrapping independent from list ellipsis styles', () => {
    const md = '# 标题\n\n正文'
    const wrapper = mount(CoEditor, {
      attachTo: document.body,
      props: { md, baseMd: md, json: null, annotations: [], source: true },
    })

    const style = getComputedStyle(wrapper.get('textarea').element)
    expect(style.whiteSpace).toBe('pre-wrap')
    expect(style.overflow).not.toBe('hidden')
    expect(style.textOverflow).not.toBe('ellipsis')
    expect(style.minHeight).toBe('60dvh')
    expect(style.resize).toBe('vertical')
    // happy-dom has no layout engine: these guard the native resize prerequisites.
    // The browser-written height must be the flex basis and must not be shrunk away.
    expect(style.flexBasis).toBe('auto')
    expect(style.flexShrink).toBe('0')
    wrapper.unmount()
  })

  it('renders resolved agent source name with title tooltip in DocWorkbench meta bar', async () => {
    sessionState.loaded = true
    sessionState.authenticated = true
    sessionState.auth_mode = 'password'
    sessionState.user = { id: 1, username: 'admin', display_name: '管理员', role: 'admin' }

    const doc = makeDoc({
      id: 'doc_wb',
      source_type: 'bot_push',
      source_meta: { agent: '写作助手', token_name: '写作助手' },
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
    await router.push('/doc/doc_wb')
    await router.isReady()

    const wrapper = mount(RouterView, {
      global: {
        plugins: [router],
        stubs: { CoEditor: true, CoRevisionPane: true, CoHistory: true },
      },
    })
    await flushPromises()

    const sourceEl = wrapper.find('[data-doc-source]')
    expect(sourceEl.exists()).toBe(true)
    expect(sourceEl.text()).toContain('写作助手')
    expect(sourceEl.attributes('title')).toBe('写作助手')
    wrapper.unmount()
  })
})
