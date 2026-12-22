import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { ApiError } from '../src/api'
import { sessionState } from '../src/auth'
import DocWorkbench from '../src/views/DocWorkbench.vue'
import { manualDiffs, undoDiff } from '../src/workbench/diff'
import {
  createDocumentEditor,
  isSafeImageSrc,
  markdown,
  sanitizeImageSrc,
  selectionRange,
} from '../src/workbench/editor'
import { splitMarkdownBlocks } from '../src/workbench/hunks'
import { markdownCoordinates } from '../src/workbench/markdownCoordinates'
import { documentSession, isRevisionConflict } from '../src/workbench/session'
import type { Doc } from '../src/workbench/types'

function makeDoc(overrides: Partial<Doc> = {}): Doc {
  const md = overrides.content_md ?? '# 测试文档\n\n第一段包含需要修改的句子。\n\n第二段保持不变。'
  return {
    id: 'doc_1',
    title: '测试文档',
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
    review_url: 'https://docs.example.test/doc/doc_1',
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

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function build16kChineseDoc(): string {
  const para =
    '在实际的企业级项目交付和研发协同管理中，我们经常需要处理超过一万五千字的长篇技术方案、' +
    '行业研究报告以及课程教学大纲。每当作者在文档的开头、中间或末尾进行文字润色、语句增删、' +
    '案例补充或者结构调整时，双写系统都需要快速计算出当前版本与基准版本之间的所有手工修改差异，' +
    '同时将所有未验收的审阅批注锚点精准重映射到新正文位置。如果底层的差异计算直接对整篇一万六千字' +
    '全文执行无过滤的字符级最长公共子序列匹配，随着字符重复度增加，时间复杂度将迅速恶化。'
  const header = '---\ntitle: 长文性能测试\nauthor: 测试组\ntags:\n- 性能\n- 协同\n---\n\n'
  const parts = [header]
  for (let i = 1; i < 70; i++) {
    parts.push(
      `## 第 ${i} 节 架构与实践详述\n\n` +
        `${para}（第 ${i} 节补充说明，版本号 v1.${i}）\n\n` +
        `| 维度 | 基线 | 目标 |\n| --- | --- | --- |\n| 延迟 | 1800ms | 50ms |\n\n` +
        `- 保留图片 ![示意图${i}](./images/fig-${i}.png "图 ${i}")\n\n`,
    )
  }
  return parts.join('').slice(0, 15990)
}

async function mountWorkbench() {
  sessionState.loaded = true
  sessionState.auth_mode = 'password'
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: { template: '<div />' } },
      { path: '/doc/:docId', component: DocWorkbench },
      { path: '/settings', component: { template: '<div />' } },
    ],
  })
  await router.push('/doc/doc_1')
  await router.isReady()
  const wrapper = mount(DocWorkbench, { global: { plugins: [router] } })
  await flushPromises()
  return { wrapper, router }
}

describe('Bug 1: annotation overlap never triggers revision conflict lock', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('classifies only 409 revision_conflict as version conflict', async () => {
    expect(isRevisionConflict(new ApiError(409, { error: 'revision_conflict', message: 'conflict' }))).toBe(true)
    expect(isRevisionConflict(new ApiError(409, { error: 'annotation_overlap', message: 'overlap' }))).toBe(false)
    expect(isRevisionConflict(new ApiError(409, { error: 'anchor_changed', message: 'changed' }))).toBe(false)
    expect(isRevisionConflict(new ApiError(422, { error: 'validation_error', message: 'bad' }))).toBe(false)

    const session = documentSession(makeDoc())
    await expect(
      session.mutation(
        async () => {
          throw new ApiError(409, {
            error: 'annotation_overlap',
            message: '该选区与已有批注重叠，请调整范围或直接编辑已有批注',
          })
        },
        { localErrors: true },
      ),
    ).rejects.toThrow('重叠')
    expect(session.state.conflict).toBe(false)
    expect(session.state.error).toBe('')
    session.dispose()
  })

  it('keeps DocWorkbench editable and shows non-blocking message on annotation_overlap', async () => {
    let serverDoc = makeDoc()
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method || 'GET'
      if (method === 'GET' && url.endsWith('/api/docs/doc_1')) return jsonResponse(serverDoc)
      if (url.includes('/api/docs/doc_1/sync')) {
        return jsonResponse({
          changed: false,
          content_changed: false,
          meta_changed: false,
          revision: serverDoc.revision,
          content_revision: serverDoc.content_revision,
          sync_version: serverDoc.sync_version,
          updated_at: serverDoc.updated_at,
        })
      }
      if (method === 'POST' && url.endsWith('/api/docs/doc_1/annotations')) {
        return jsonResponse(
          { error: 'annotation_overlap', message: '该选区与已有批注重叠，请调整范围或直接编辑已有批注' },
          409,
        )
      }
      if (method === 'PATCH' && url.endsWith('/api/docs/doc_1')) {
        const body = JSON.parse(String(init?.body || '{}'))
        serverDoc = {
          ...serverDoc,
          content_md: body.content_md ?? serverDoc.content_md,
          title: body.title ?? serverDoc.title,
          revision: serverDoc.revision + 1,
          content_revision: serverDoc.content_revision + 1,
          sync_version: serverDoc.sync_version + 1,
        }
        return jsonResponse(serverDoc)
      }
      return jsonResponse({})
    })
    vi.stubGlobal('fetch', fetchMock)

    const { wrapper } = await mountWorkbench()
    const vm = wrapper.vm as unknown as {
      controller: ReturnType<typeof documentSession>
      annotate: () => void
      instruction: string
      submitAnnotation: () => Promise<void>
      editor: { rangeDetail: () => { ok: true; range: { start: number; end: number; quote_text: string } } }
    }
    expect(wrapper.find('[data-remote-content-banner]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('版本冲突')

    // Trigger annotation dialog directly via selection stub
    const annPromise = vm.controller.mutation(
      async (doc) => {
        const res = await fetch('/api/docs/doc_1/annotations', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            revision: doc.revision,
            content_revision: doc.content_revision,
            kind: 'modify',
            start: 0,
            end: 2,
            quote_text: '# ',
            instruction: '重叠测试',
          }),
        })
        if (!res.ok) throw new ApiError(res.status, await res.json())
        return doc
      },
      { localErrors: true },
    )
    await expect(annPromise).rejects.toThrow('重叠')
    await flushPromises()

    expect(vm.controller.state.conflict).toBe(false)
    expect(wrapper.text()).not.toContain('版本冲突')
    expect((wrapper.find('.co-title-input').element as HTMLInputElement).disabled).toBe(false)

    // Subsequent edit & save succeed cleanly
    vm.controller.edit({ title: '继续可编辑标题' })
    await vm.controller.save()
    await flushPromises()
    expect(serverDoc.title).toBe('继续可编辑标题')
    wrapper.unmount()
  })
})

describe('Bug 2: load latest confirm guard and persistent autosave-paused banner', () => {
  beforeEach(() => {
    vi.useFakeTimers()
  })
  afterEach(() => {
    vi.clearAllTimers()
    vi.useRealTimers()
    vi.restoreAllMocks()
  })

  it('guards dirty discard on load latest, persists paused banner on ignore, and resumes autosave after overwrite', async () => {
    let serverDoc = makeDoc()
    let patchCalls = 0
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText },
      configurable: true,
    })

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method || 'GET'
      if (method === 'GET' && url.endsWith('/api/docs/doc_1')) return jsonResponse(serverDoc)
      if (url.includes('/api/docs/doc_1/sync')) {
        const params = new URL(url, 'http://localhost').searchParams
        const sinceC = Number(params.get('since_content_rev') || 0)
        const sinceS = Number(params.get('since_sync_ver') || 0)
        return jsonResponse({
          changed: serverDoc.content_revision !== sinceC || serverDoc.sync_version !== sinceS,
          content_changed: serverDoc.content_revision !== sinceC,
          meta_changed: serverDoc.sync_version !== sinceS,
          revision: serverDoc.revision,
          content_revision: serverDoc.content_revision,
          sync_version: serverDoc.sync_version,
          updated_at: serverDoc.updated_at,
        })
      }
      if (method === 'PATCH' && url.endsWith('/api/docs/doc_1')) {
        patchCalls += 1
        const body = JSON.parse(String(init?.body || '{}'))
        if (body.content_revision !== serverDoc.content_revision) {
          return jsonResponse({ error: 'revision_conflict', message: 'conflict' }, 409)
        }
        serverDoc = {
          ...serverDoc,
          title: body.title ?? serverDoc.title,
          content_md: body.content_md ?? serverDoc.content_md,
          revision: serverDoc.revision + 1,
          content_revision: serverDoc.content_revision + 1,
          sync_version: serverDoc.sync_version + 1,
        }
        return jsonResponse(serverDoc)
      }
      return jsonResponse({})
    })
    vi.stubGlobal('fetch', fetchMock)

    const { wrapper } = await mountWorkbench()
    try {
      const vm = wrapper.vm as unknown as {
        controller: ReturnType<typeof documentSession>
      }

      // Advance close to next poll tick, then edit locally so poll fires before 650ms autosave
      await vi.advanceTimersByTimeAsync(3800)
      vm.controller.edit({ md: '# 本地未保存稿\n\n本地改动内容。' })
      expect(vm.controller.state.dirty).toBe(true)

      // Simulate another window updating content_revision to 2
      serverDoc = {
        ...serverDoc,
        content_md: '# 远端新正文\n\n另一个窗口修改。',
        revision: 2,
        content_revision: 2,
        sync_version: 2,
      }
      await vi.advanceTimersByTimeAsync(300)
      await flushPromises()

      // Initial remote update banner appears and autosave is paused
      expect(wrapper.find('[data-remote-content-banner]').exists()).toBe(true)
      expect(vm.controller.state.remoteContentChanged).toBe(true)
      expect(vm.controller.state.conflict).toBe(false)

      // Confirm 650ms autosave does NOT fire while paused
      await vi.advanceTimersByTimeAsync(1000)
      await flushPromises()
      expect(patchCalls).toBe(0)

      // Clicking "载入最新版本" while dirty MUST NOT discard immediately — opens confirm modal
      await wrapper.find('[data-load-latest-btn]').trigger('click')
      await flushPromises()
      const modal = document.body.querySelector('[data-load-latest-modal]')
      expect(modal).not.toBeNull()
      expect(vm.controller.state.md).toContain('本地未保存稿')

      // One-click backup button copies local content
      const copyBtn = document.body.querySelector('[data-copy-local-before-load]') as HTMLButtonElement | null
      expect(copyBtn).not.toBeNull()
      copyBtn!.click()
      await flushPromises()
      expect(writeText).toHaveBeenCalledWith(expect.stringContaining('本地未保存稿'))

      // Close modal without discarding
      const cancelBtn = Array.from(document.body.querySelectorAll('button')).find((b) =>
        b.textContent?.includes('取消，保留本地'),
      )
      expect(cancelBtn).toBeDefined()
      cancelBtn!.click()
      await flushPromises()
      expect(document.body.querySelector('[data-load-latest-modal]')).toBeNull()
      expect(vm.controller.state.md).toContain('本地未保存稿')

      // Clicking "先保留本地继续编辑" MUST keep a persistent paused banner visible
      await wrapper.find('[data-dismiss-remote-banner]').trigger('click')
      await flushPromises()
      expect(wrapper.find('[data-remote-content-banner]').exists()).toBe(false)
      expect(wrapper.find('[data-autosave-paused-banner]').exists()).toBe(true)
      expect(wrapper.find('[data-autosave-paused-banner]').text()).toContain('自动保存已暂停')

      // Clicking "用本地覆盖保存" saves with latest remote content_revision & restores autosave
      await wrapper.find('[data-autosave-paused-banner] [data-overwrite-local-btn]').trigger('click')
      await flushPromises()
      expect(patchCalls).toBe(1)
      expect(serverDoc.content_md).toContain('本地未保存稿')
      expect(wrapper.find('[data-autosave-paused-banner]').exists()).toBe(false)
      expect(vm.controller.state.remoteContentChanged).toBe(false)

      // Subsequent edit triggers autosave again after 650ms
      vm.controller.edit({ md: '# 本地未保存稿\n\n恢复自动保存后的新改动。' })
      await vi.advanceTimersByTimeAsync(700)
      await flushPromises()
      expect(patchCalls).toBe(2)
      expect(serverDoc.content_md).toContain('恢复自动保存后的新改动')

      // When dirty and confirming load latest, it reloads remote cleanly
      vm.controller.edit({ md: '# 待丢弃草稿' })
      serverDoc = {
        ...serverDoc,
        content_md: '# 远端最终稿',
        revision: serverDoc.revision + 1,
        content_revision: serverDoc.content_revision + 1,
        sync_version: serverDoc.sync_version + 1,
      }
      await wrapper.find('[data-more-menu-trigger]').trigger('click')
      await flushPromises()
      await wrapper.find('[data-manual-refresh]').trigger('click')
      await flushPromises()
      await wrapper.find('[data-load-latest-btn]').trigger('click')
      await flushPromises()
      const confirmBtn = document.body.querySelector('[data-confirm-load-latest]') as HTMLButtonElement | null
      expect(confirmBtn).not.toBeNull()
      confirmBtn!.click()
      await flushPromises()
      expect(vm.controller.state.md).toBe('# 远端最终稿')
      expect(vm.controller.state.dirty).toBe(false)
      expect(vm.controller.state.remoteContentChanged).toBe(false)
    } finally {
      wrapper.unmount()
    }
  })
})

describe('Bug 3: status-only updates refresh silently without content conflict', () => {
  beforeEach(() => {
    vi.useFakeTimers()
  })
  afterEach(() => {
    vi.clearAllTimers()
    vi.useRealTimers()
    vi.restoreAllMocks()
  })

  it('uses PATCH /status locally and silently refreshes remote status-only sync', async () => {
    let serverDoc = makeDoc({ status: 'revising', content_revision: 1, sync_version: 1 })
    const statusUrls: string[] = []
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method || 'GET'
      if (method === 'GET' && url.endsWith('/api/docs/doc_1')) return jsonResponse(serverDoc)
      if (method === 'PATCH' && url.endsWith('/api/docs/doc_1/status')) {
        statusUrls.push(url)
        const body = JSON.parse(String(init?.body || '{}'))
        serverDoc = { ...serverDoc, status: body.status, sync_version: serverDoc.sync_version + 1 }
        return jsonResponse(serverDoc)
      }
      if (method === 'PATCH' && url.endsWith('/api/docs/doc_1')) {
        const body = JSON.parse(String(init?.body || '{}'))
        serverDoc = {
          ...serverDoc,
          title: body.title ?? serverDoc.title,
          content_md: body.content_md ?? serverDoc.content_md,
          revision: serverDoc.revision + 1,
          content_revision: serverDoc.content_revision + 1,
          sync_version: serverDoc.sync_version + 1,
        }
        return jsonResponse(serverDoc)
      }
      if (url.includes('/api/docs/doc_1/sync')) {
        const params = new URL(url, 'http://localhost').searchParams
        const sinceC = Number(params.get('since_content_rev') || 0)
        const sinceS = Number(params.get('since_sync_ver') || 0)
        return jsonResponse({
          changed: serverDoc.content_revision !== sinceC || serverDoc.sync_version !== sinceS,
          content_changed: serverDoc.content_revision !== sinceC,
          meta_changed: serverDoc.sync_version !== sinceS,
          revision: serverDoc.revision,
          content_revision: serverDoc.content_revision,
          sync_version: serverDoc.sync_version,
          updated_at: serverDoc.updated_at,
          status: serverDoc.status,
          annotations: serverDoc.annotations,
          tags: serverDoc.tags,
          folder_id: serverDoc.folder_id,
          folder_path: serverDoc.folder_path,
          pending_count: 0,
          snapshot_count: 1,
        })
      }
      return jsonResponse({})
    })
    vi.stubGlobal('fetch', fetchMock)

    const { wrapper } = await mountWorkbench()
    try {
      const vm = wrapper.vm as unknown as { controller: ReturnType<typeof documentSession> }

      // Advance close to poll tick, edit locally, and receive status-only change from window B
      await vi.advanceTimersByTimeAsync(3800)
      serverDoc = { ...serverDoc, status: 'finalized', sync_version: 2 }
      vm.controller.edit({ md: '# 测试文档\n\n窗口 A 正在编辑但未保存。' })
      await vi.advanceTimersByTimeAsync(300)
      await flushPromises()

      expect(vm.controller.state.doc.status).toBe('finalized')
      expect(wrapper.find('[data-remote-finalized-banner]').exists()).toBe(true)
      expect(vm.controller.state.doc.content_revision).toBe(1)
      expect(vm.controller.state.remoteContentChanged).toBe(false)
      expect(vm.controller.state.conflict).toBe(false)
      expect(wrapper.find('[data-remote-content-banner]').exists()).toBe(false)

      // Window A changes status via dedicated /status endpoint
      await wrapper.find('[data-doc-status-trigger]').trigger('click')
      await flushPromises()
      await wrapper.find('[data-doc-status-option="pending_review"]').trigger('click')
      await flushPromises()
      expect(statusUrls).toHaveLength(1)
      expect(statusUrls[0]).toContain('/api/docs/doc_1/status')
      expect(vm.controller.state.doc.content_revision).toBe(1)
    } finally {
      wrapper.unmount()
    }
  })
})

describe('Bug 4: lossless images and old-article YAML frontmatter round-trip', () => {
  it('sanitizes unsafe image schemes while preserving valid URLs and relative paths', () => {
    expect(sanitizeImageSrc('https://example.com/a.png')).toBe('https://example.com/a.png')
    expect(sanitizeImageSrc('http://example.com/b.jpg')).toBe('http://example.com/b.jpg')
    expect(sanitizeImageSrc('/images/c.webp')).toBe('/images/c.webp')
    expect(sanitizeImageSrc('./img/d.png')).toBe('./img/d.png')
    expect(sanitizeImageSrc('../assets/e.gif')).toBe('../assets/e.gif')
    expect(sanitizeImageSrc('assets/f.png')).toBe('assets/f.png')
    expect(sanitizeImageSrc('data:image/png;base64,iVBORw0KGgo=')).toBe('data:image/png;base64,iVBORw0KGgo=')

    for (const unsafe of [
      'javascript:alert(1)',
      'JaVaScRiPt:alert(1)',
      '  JAVASCRIPT:alert(1)  ',
      'java\tscript:alert(1)',
      'java\nscript:alert(1)',
      'java\x00script:alert(1)',
      'j a v a s c r i p t : alert(1)',
      'vbscript:msgbox(1)',
      'VbScRiPt:msgbox(1)',
      'vb\tscript:msgbox(1)',
      'data:text/html,<script>alert(1)</script>',
      'DATA:TEXT/HTML;base64,PHNjcmlwdD4=',
      'data:image/svg+xml,<svg onload=alert(1)>',
      'data:image/svg+xml;base64,PHN2Zz4=',
      'DATA:IMAGE/SVG+XML;base64,PHN2Zz4=',
      '&#106;avascript:alert(1)',
      '&#x6a;avascript:alert(1)',
      'javascript&colon;alert(1)',
      '//evil.example.com/p.png',
    ]) {
      expect(isSafeImageSrc(unsafe), `should block ${JSON.stringify(unsafe)}`).toBe(false)
    }
  })

  it('round-trips images and complex YAML frontmatter without losing URLs or breaking annotations', () => {
    const complexMd = [
      '\uFEFF---',
      'title: "老文章：架构演进"',
      'url: https://example.com:8080/a',
      'tags:',
      '- 技术',
      '- 写作',
      'description: |',
      '  第一行说明',
      '  https://example.com/desc',
      '...',
      '',
      '# 正文标题',
      '',
      '![外链图](https://example.com/a.png "架构图")',
      '',
      '![HTTP图](http://example.com/b.jpg)',
      '',
      '![绝对相对](/images/c.webp)',
      '',
      '![当前相对](./img/d.png)',
      '',
      '![上级相对](../assets/e.png "上级说明")',
      '',
      '![Base64图](data:image/png;base64,iVBORw0KGgo=)',
      '',
      '行内 ![图标](https://example.com/icon.png) 后接目标批注句子。',
      '',
      '---',
      '',
      '结尾段落原文。',
    ].join('\r\n')

    const ed = createDocumentEditor(complexMd)
    try {
      ed.state.doc.check()
      const types = (ed.getJSON().content || []).map((n) => n.type + (n.attrs?.level || ''))
      expect(types[0]).toBe('frontmatter')
      expect(types).not.toContain('heading2')
      expect(types).toContain('horizontalRule')

      // Check every image URL survived in HTML
      const html = ed.getHTML()
      expect(html).toContain('src="https://example.com/a.png"')
      expect(html).toContain('title="架构图"')
      expect(html).toContain('src="http://example.com/b.jpg"')
      expect(html).toContain('src="/images/c.webp"')
      expect(html).toContain('src="./img/d.png"')
      expect(html).toContain('src="../assets/e.png"')
      expect(html).toContain('src="data:image/png;base64,iVBORw0KGgo="')

      // Edit last paragraph and project back onto raw CRLF + BOM + '...' frontmatter
      const canonicalBefore = markdown(ed)
      const coords = markdownCoordinates(complexMd, canonicalBefore, (text) => {
        const tmp = createDocumentEditor(text)
        try {
          return markdown(tmp)
        } finally {
          tmp.destroy()
        }
      })
      const endPos = ed.state.doc.content.size - 1
      ed.commands.insertContentAt(endPos, '已补充')
      const canonicalAfter = markdown(ed)
      const projected = coords.project(canonicalAfter, (text) => {
        const tmp = createDocumentEditor(text)
        try {
          return markdown(tmp)
        } finally {
          tmp.destroy()
        }
      })
      expect(projected).not.toBeNull()
      const saved = projected!
      expect(saved.startsWith('\uFEFF---\r\n')).toBe(true)
      expect(saved).toContain('\r\n...\r\n')
      expect(saved).toContain('url: https://example.com:8080/a')
      expect(saved).toContain('![外链图](https://example.com/a.png "架构图")')
      expect(saved).toContain('![绝对相对](/images/c.webp)')
      expect(saved).toContain('![当前相对](./img/d.png)')
      expect(saved).toContain('![上级相对](../assets/e.png "上级说明")')
      expect(saved).toContain('![Base64图](data:image/png;base64,iVBORw0KGgo=)')
      expect(saved).toContain('结尾段落原文。已补充')

      // Reparse saved markdown and confirm exact lossless preservation
      const ed2 = createDocumentEditor(saved)
      try {
        ed2.state.doc.check()
        const ser2 = markdown(ed2)
        expect(ser2).toContain('![外链图](https://example.com/a.png "架构图")')
        expect(ser2).toContain('![上级相对](../assets/e.png "上级说明")')
        expect(ser2).toContain('url: https://example.com:8080/a')
      } finally {
        ed2.destroy()
      }

      // Annotation coordinate mapping on body sentence stays exact
      const target = '目标批注句子'
      const bodyStart = canonicalAfter.indexOf(target)
      expect(bodyStart).toBeGreaterThan(0)
      const posFrom = ed.state.doc.textBetween(0, ed.state.doc.content.size, '\n').indexOf(target)
      expect(posFrom).toBeGreaterThan(0)
      const rawCoords = coords.toRaw(
        Array.from(canonicalBefore.slice(0, canonicalBefore.indexOf(target))).length,
        Array.from(canonicalBefore.slice(0, canonicalBefore.indexOf(target) + target.length)).length,
      )
      expect(rawCoords).not.toBeNull()
      expect(Array.from(complexMd).slice(rawCoords!.start, rawCoords!.end).join('')).toBe(target)

      // selectionRange sanity check on non-empty editor selection
      let foundFrom = -1
      ed.state.doc.descendants((node, pos) => {
        if (foundFrom < 0 && node.isText && node.text?.includes(target)) {
          foundFrom = pos + node.text.indexOf(target)
        }
      })
      expect(foundFrom).toBeGreaterThan(0)
      const sel = selectionRange(ed, foundFrom, foundFrom + target.length)
      expect(sel?.quote_text).toBe(target)
    } finally {
      ed.destroy()
    }
  })

  it('blocks XSS image URLs from HTML output and distinguishes prose between HRs from frontmatter', () => {
    const xssMd = [
      '![a](javascript:alert(1))',
      '',
      '![b](vbscript:msgbox(1))',
      '',
      '![c](data:text/html,<script>alert(1)</script>)',
      '',
      '![d](data:image/svg+xml;base64,PHN2Zz4=)',
    ].join('\n')
    const ed = createDocumentEditor(xssMd)
    try {
      ed.state.doc.check()
      const html = ed.getHTML()
      expect(html).not.toContain('javascript:')
      expect(html).not.toContain('vbscript:')
      expect(html).not.toContain('data:text/html')
      expect(html).not.toContain('data:image/svg+xml')
      expect(html).toContain('data-blocked-image="true"')
    } finally {
      ed.destroy()
    }

    const emptyFmEd = createDocumentEditor('---\n---\n\n正文')
    try {
      expect(emptyFmEd.getJSON().content?.[0]?.type).toBe('frontmatter')
      expect(markdown(emptyFmEd)).toBe('---\n---\n\n正文')
    } finally {
      emptyFmEd.destroy()
    }

    const twoHrProse = '---\n\n普通正文\n\n---\n\n第二段'
    const hrEd = createDocumentEditor(twoHrProse)
    try {
      expect(hrEd.getJSON().content?.map((n) => n.type)).toEqual([
        'horizontalRule',
        'paragraph',
        'horizontalRule',
        'paragraph',
      ])
    } finally {
      hrEd.destroy()
    }
    const blocks = splitMarkdownBlocks(twoHrProse)
    expect(blocks.length).toBe(4)
  })

  it('preserves BOM/CRLF/closing delimiter/blank-line gaps and body duplicate-word offsets', () => {
    for (const closing of ['---', '...'] as const) {
      for (const gapCount of [0, 1, 2]) {
        const gap = '\r\n'.repeat(gapCount)
        const raw =
          `\uFEFF---\r\ntitle: 架构演进\r\nauthor: 测试\r\n${closing}\r\n` +
          `${gap}# 架构演进\r\n\r\n目标段落内容。`
        const ed = createDocumentEditor(raw)
        try {
          ed.state.doc.check()
          const can = markdown(ed)
          const coords = markdownCoordinates(raw, can, (text) => {
            const tmp = createDocumentEditor(text)
            try {
              return markdown(tmp)
            } finally {
              tmp.destroy()
            }
          })

          // Body heading '架构演进' duplicates YAML title; offset MUST resolve into body, not YAML
          let hFrom = -1
          ed.state.doc.descendants((node, pos) => {
            if (node.type.name === 'frontmatter') return false
            if (hFrom < 0 && node.isText && node.text?.includes('架构演进')) {
              hFrom = pos + node.text.indexOf('架构演进')
            }
          })
          expect(hFrom).toBeGreaterThan(0)
          const hSel = selectionRange(ed, hFrom, hFrom + 4)
          expect(hSel?.quote_text).toBe('架构演进')
          const hRaw = coords.toRaw(hSel!.start, hSel!.end)
          expect(hRaw).not.toBeNull()
          const expectedStart = Array.from(raw.slice(0, raw.lastIndexOf('架构演进'))).length
          expect(hRaw!.start).toBe(expectedStart)

          // Edit body and project back onto raw -> BOM, CRLF, closing delimiter, and exact gap preserved
          ed.commands.insertContentAt(ed.state.doc.content.size - 1, '已补充')
          const projected = coords.project(markdown(ed), (text) => {
            const tmp = createDocumentEditor(text)
            try {
              return markdown(tmp)
            } finally {
              tmp.destroy()
            }
          })
          expect(projected).toBe(raw + '已补充')
        } finally {
          ed.destroy()
        }
      }
    }
  })
})

describe('Bug 5: 16k Chinese Markdown diff performance benchmark', () => {
  it('computes manualDiffs on 16,000-char Chinese doc well under 150ms', () => {
    const doc = build16kChineseDoc()
    expect(doc.length).toBeGreaterThanOrEqual(15000)
    expect(doc.length).toBeLessThanOrEqual(16000)
    const mid = Math.floor(doc.length / 2)

    const cases: Array<[string, string, string]> = [
      ['single edit start', doc, doc.slice(0, 60) + '新' + doc.slice(61)],
      ['single edit mid', doc, doc.slice(0, mid) + '【局部优化】' + doc.slice(mid + 4)],
      ['global two-word replace', doc, doc.replace(/系统/g, '平台').replace(/方案/g, '设计')],
      [
        'six rewritten paragraphs',
        doc,
        doc
          .split('\n\n')
          .map((p, idx) => (idx % 20 === 5 ? '这是一段完全重写后的新内容，用于验证多段重写性能。' : p))
          .join('\n\n'),
      ],
    ]

    for (const [label, before, after] of cases) {
      const t0 = performance.now()
      const diffs = manualDiffs(before, after)
      const elapsed = performance.now() - t0
      expect(elapsed, `${label} took ${elapsed.toFixed(1)}ms`).toBeLessThan(150)
      expect(diffs.length).toBeGreaterThan(0)
      for (const d of diffs) {
        expect(Array.from(before).slice(d.baseStart, d.baseEnd).join('')).toBe(d.before)
        expect(Array.from(after).slice(d.start, d.end).join('')).toBe(d.after)
      }
      if (diffs.length === 1) {
        expect(undoDiff(after, diffs[0]!)).toBe(before)
      }
    }
  })

  it('handles repeated paragraphs, 6k single-line mid edits, empty/full/CRLF edge cases', () => {
    // a) Repeated identical paragraphs
    const rep = '段落A\n\n段落A\n\n段落A'
    const repMid = manualDiffs(rep, '段落A\n\n段落B\n\n段落A')
    expect(repMid).toHaveLength(1)
    expect(repMid[0]!.before).toBe('A')
    expect(repMid[0]!.after).toBe('B')
    expect(undoDiff('段落A\n\n段落B\n\n段落A', repMid[0]!)).toBe(rep)

    const repIns = manualDiffs(rep, '段落A\n\n新增段\n\n段落A\n\n段落A')
    expect(repIns).toHaveLength(1)
    expect(undoDiff('段落A\n\n新增段\n\n段落A\n\n段落A', repIns[0]!)).toBe(rep)

    // b) 6,000-char single line with no newlines, 2 chars changed in middle (< 20ms, exact 2-char diff)
    const bigLine = '甲乙丙丁戊己庚辛壬癸'.repeat(600)
    const bigLineAfter = bigLine.slice(0, 3000) + '新改' + bigLine.slice(3002)
    const t0 = performance.now()
    const singleDiffs = manualDiffs(bigLine, bigLineAfter)
    const singleMs = performance.now() - t0
    expect(singleMs).toBeLessThan(20)
    expect(singleDiffs).toHaveLength(1)
    expect(singleDiffs[0]!.before).toHaveLength(2)
    expect(singleDiffs[0]!.after).toBe('新改')
    expect(undoDiff(bigLineAfter, singleDiffs[0]!)).toBe(bigLine)

    // Mixed edit: adjacent short line changed + 6,000-char line mid 2 chars changed
    const t1 = performance.now()
    const mixDiffs = manualDiffs('标题行旧\n' + bigLine, '标题行新\n' + bigLineAfter)
    const mixMs = performance.now() - t1
    expect(mixMs).toBeLessThan(20)
    expect(mixDiffs).toHaveLength(2)
    expect(mixDiffs[1]!.after).toBe('新改')

    // Mixed edit: short line inserted before 6,000-char line mid 2 chars changed
    const t2 = performance.now()
    const insDiffs = manualDiffs(bigLine, '新增短行\n' + bigLineAfter)
    const insMs = performance.now() - t2
    expect(insMs).toBeLessThan(20)
    expect(insDiffs).toHaveLength(2)
    expect(insDiffs[1]!.after).toBe('新改')

    // c) Empty, full insert, full delete, and CRLF paragraph number
    expect(manualDiffs('', '')).toEqual([])
    const fullIns = manualDiffs('', '新增全部\r\n\r\n第二段')
    expect(fullIns).toHaveLength(1)
    expect(undoDiff('新增全部\r\n\r\n第二段', fullIns[0]!)).toBe('')
    const fullDel = manualDiffs('原有全部\r\n\r\n第二段', '')
    expect(fullDel).toHaveLength(1)
    expect(undoDiff('', fullDel[0]!)).toBe('原有全部\r\n\r\n第二段')
    const crlfDiffs = manualDiffs('第一段\r\n\r\n第二段原文\r\n\r\n第三段', '第一段\r\n\r\n第二段改写\r\n\r\n第三段')
    expect(crlfDiffs).toHaveLength(1)
    expect(crlfDiffs[0]!.paragraph).toBe(2)
    expect(undoDiff('第一段\r\n\r\n第二段改写\r\n\r\n第三段', crlfDiffs[0]!)).toBe('第一段\r\n\r\n第二段原文\r\n\r\n第三段')
  })
})
