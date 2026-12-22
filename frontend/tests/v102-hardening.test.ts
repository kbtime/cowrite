import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { reactive } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { ApiError } from '../src/api'
import { sessionState } from '../src/auth'
import DocWorkbench from '../src/views/DocWorkbench.vue'
import { revise } from '../src/workbench/api'
import CoEditor from '../src/workbench/CoEditor.vue'
import CoRevisionPane from '../src/workbench/CoRevisionPane.vue'
import { applySelectedHunks, diffParagraphHunks, type DiffHunk } from '../src/workbench/hunks'
import { createLivePoller } from '../src/workbench/liveSync'
import { stripReviewMarks } from '../src/workbench/markdownClean'
import { documentSession } from '../src/workbench/session'
import CoRevisionEvents from '../src/workbench/CoRevisionEvents.vue'
import type { Annotation, Doc } from '../src/workbench/types'

function makeDoc(overrides: Partial<Doc> = {}): Doc {
  const md = overrides.content_md ?? 'A'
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

function makeAnnotation(overrides: Partial<Annotation> = {}): Annotation {
  return {
    id: 'ann_1',
    doc_id: 'doc_1',
    kind: 'modify',
    anchor_id: 'ann_1',
    quote_text: 'A',
    context_before: '',
    context_after: '',
    start: 0,
    end: 1,
    anchor_valid: true,
    instruction: '优化',
    status: 'proposed',
    proposal_text: 'X',
    proposal_note: '说明',
    proposal_model: 'bot',
    version: 1,
    created_at: '2026-01-01T00:00:00+00:00',
    updated_at: '2026-01-01T00:00:00+00:00',
    ...overrides,
  }
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function sseResponse(events: Array<[string, Record<string, unknown>]>): Response {
  const payload = events.map(([name, data]) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`).join('')
  return new Response(payload, {
    status: 200,
    headers: { 'Content-Type': 'text/event-stream' },
  })
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
})

describe('#01 & #27: SSE stream disconnect, revision_conflict, and error contract', () => {
  it('adopts remote new body when disconnected with no local edit, never patching old body on new rev', async () => {
    const patches: Array<{ content_revision: number; content_md: string }> = []
    let serverDoc = makeDoc({ content_md: 'A', revision: 1, content_revision: 1 })
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        const method = init?.method || 'GET'
        if (url.endsWith('/revise')) {
          serverDoc = makeDoc({ content_md: 'B', revision: 2, content_revision: 2, sync_version: 2 })
          return sseResponse([['start', { model: 'fast', revision: 1 }]]) // EOF without done
        }
        if (method === 'GET' && url.endsWith('/api/docs/doc_1')) return jsonResponse(serverDoc)
        if (method === 'PATCH' && url.endsWith('/api/docs/doc_1')) {
          const body = JSON.parse(String(init?.body || '{}'))
          patches.push({ content_revision: body.content_revision, content_md: body.content_md })
          serverDoc = { ...serverDoc, content_md: body.content_md, revision: 3, content_revision: 3 }
          return jsonResponse(serverDoc)
        }
        return jsonResponse({})
      }),
    )

    const session = documentSession(makeDoc({ content_md: 'A', revision: 1, content_revision: 1 }))
    await expect(session.stream(['ann_1'], 'fast')).rejects.toThrow('中断')
    expect(session.state.doc.content_revision).toBe(2)
    expect(session.state.md).toBe('B')
    expect(session.state.dirty).toBe(false)

    session.edit({ md: 'B+' })
    await session.save()
    expect(patches).toEqual([{ content_revision: 2, content_md: 'B+' }])
    session.dispose()
  })

  it('keeps local rev 1 and pauses autosave when stream disconnects with local edit', async () => {
    const patches: Array<{ content_revision: number; content_md: string }> = []
    const streamGate = deferred<Response>()
    let serverDoc = makeDoc({ content_md: 'A', revision: 1, content_revision: 1 })
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        const method = init?.method || 'GET'
        if (url.endsWith('/revise')) return streamGate.promise
        if (method === 'GET' && url.endsWith('/api/docs/doc_1')) return jsonResponse(serverDoc)
        if (method === 'PATCH' && url.endsWith('/api/docs/doc_1')) {
          const body = JSON.parse(String(init?.body || '{}'))
          patches.push({ content_revision: body.content_revision, content_md: body.content_md })
          serverDoc = { ...serverDoc, content_md: body.content_md, revision: body.revision + 1, content_revision: body.content_revision + 1 }
          return jsonResponse(serverDoc)
        }
        return jsonResponse({})
      }),
    )

    const session = documentSession(makeDoc({ content_md: 'A', revision: 1, content_revision: 1 }))
    const streamPromise = session.stream(['ann_1'], 'fast')
    await Promise.resolve()
    // Window B saves v2 while window A edits locally
    serverDoc = makeDoc({ content_md: 'B', revision: 2, content_revision: 2, sync_version: 2 })
    session.edit({ md: 'A+' })
    streamGate.resolve(
      sseResponse([
        ['start', { model: 'fast', revision: 1 }],
        ['error', { code: 'revision_conflict', status: 409, message: '文档已改变' }],
      ]),
    )

    await expect(streamPromise).rejects.toMatchObject({ status: 409, code: 'revision_conflict' })
    expect(session.state.doc.content_revision).toBe(1)
    expect(session.state.md).toBe('A+')
    expect(session.state.remote?.content_md).toBe('B')
    expect(session.state.conflict).toBe(true)
    expect(session.state.remoteContentChanged).toBe(true)
    await expect(session.save()).rejects.toThrow()
    expect(patches).toHaveLength(0)
    session.dispose()
  })

  it('preserves SSE business errors for llm_empty (with/without trailing done) and proposal_error', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        sseResponse([
          ['start', { model: 'fast', revision: 1 }],
          ['error', { code: 'llm_empty', status: 503, message: 'AI 未生成有效提案' }],
          ['done', { saved: 0 }],
        ]),
      ),
    )
    await expect(revise('doc_1', 1, ['ann_1'], 'fast', '', () => {})).rejects.toMatchObject({
      status: 503,
      code: 'llm_empty',
      message: 'AI 未生成有效提案',
    })

    const ann = makeAnnotation({ id: 'ann_1', proposal_text: null, status: 'open' })
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.endsWith('/revise')) {
          return sseResponse([
            ['start', { model: 'fast', revision: 1 }],
            ['proposal', { annotation_id: 'ann_1', text: '新文', note: '说明', model: 'fast' }],
            ['proposal_error', { code: 'unexpected_annotation_id', message: '忽略未知批注 ID' }],
            ['done', { saved: 1, error_count: 1 }],
          ])
        }
        return jsonResponse(makeDoc({ annotations: [{ ...ann, status: 'proposed', proposal_text: '新文' }] }))
      }),
    )
    const session = documentSession(makeDoc({ annotations: [ann] }))
    await session.stream(['ann_1'], 'fast')
    expect(session.state.doc.annotations[0]?.proposal_text).toBe('新文')
    expect(session.state.error).toContain('忽略未知批注 ID')
    session.dispose()
  })
})

describe('#02: route update guard blocks /doc/A -> /doc/B on save failure or paused/conflict state', () => {
  it('saves before switching docs and blocks switch/back when save fails or autosave is paused', async () => {
    sessionState.loaded = true
    sessionState.auth_mode = 'password'
    let failPatch = true
    const docs: Record<string, Doc> = {
      doc_A: makeDoc({ id: 'doc_A', title: 'A', content_md: 'A 原文' }),
      doc_B: makeDoc({ id: 'doc_B', title: 'B', content_md: 'B 原文' }),
    }
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        const method = init?.method || 'GET'
        if (method === 'GET' && url.includes('/sync')) {
          return jsonResponse({ changed: false, content_changed: false, meta_changed: false, revision: 1, content_revision: 1, sync_version: 1, updated_at: '' })
        }
        if (method === 'GET' && url.endsWith('/api/docs/doc_A')) return jsonResponse(docs.doc_A)
        if (method === 'GET' && url.endsWith('/api/docs/doc_B')) return jsonResponse(docs.doc_B)
        if (method === 'PATCH' && url.endsWith('/api/docs/doc_A')) {
          if (failPatch) return jsonResponse({ error: 'server_error', message: '写入失败' }, 500)
          const body = JSON.parse(String(init?.body || '{}'))
          docs.doc_A = { ...docs.doc_A!, content_md: body.content_md, revision: 2, content_revision: 2 }
          return jsonResponse(docs.doc_A)
        }
        return jsonResponse({})
      }),
    )

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: { template: '<div />' } },
        { path: '/doc/:docId', component: DocWorkbench },
      ],
    })
    await router.push('/doc/doc_A')
    await router.isReady()

    const Host = { components: { RouterView }, template: '<RouterView :key="$route.path" />' }
    const wrapper = mount(Host, { global: { plugins: [router] } })
    await flushPromises()

    const wb = wrapper.findComponent(DocWorkbench).vm as unknown as {
      controller: ReturnType<typeof documentSession>
    }
    wb.controller.edit({ md: 'A 未保存草稿' })

    // 1. Failing save blocks /doc/A -> /doc/B
    await router.push('/doc/doc_B').catch(() => {})
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/doc/doc_A')
    expect(wb.controller.state.md).toBe('A 未保存草稿')

    // 2. Paused remoteContentChanged state blocks navigation even if server works
    failPatch = false
    wb.controller.markRemoteContentChanged(2)
    await router.push('/doc/doc_B').catch(() => {})
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/doc/doc_A')

    // 3. Clearing remote pause allows save & navigation to /doc/B
    wb.controller.state.remoteContentChanged = false
    await router.push('/doc/doc_B')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/doc/doc_B')
    expect(docs.doc_A!.content_md).toBe('A 未保存草稿')
    wrapper.unmount()
  })
})

describe('#03: source input buffer immediately notifies session and blocks remote overwrite & beforeunload', () => {
  beforeEach(() => {
    vi.useFakeTimers()
  })
  afterEach(() => {
    vi.clearAllTimers()
    vi.useRealTimers()
  })

  it('prevents hanging GET from overwriting buffered source input and triggers beforeunload', async () => {
    const getGate = deferred<Response>()
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        const method = init?.method || 'GET'
        if (method === 'GET' && url.endsWith('/api/docs/doc_1')) return getGate.promise
        return jsonResponse({})
      }),
    )

    const session = documentSession(makeDoc({ content_md: '原稿', revision: 1, content_revision: 1 }))
    const editorWrap = mount(CoEditor, {
      props: {
        md: session.state.md,
        baseMd: session.state.doc.base_content_md,
        json: null,
        annotations: [],
        source: true,
        onPendingChange: (p: boolean) => session.setPendingInput(p),
        onChange: (v: { md: string; json: Record<string, unknown>; canonicalBase?: string }) => session.edit(v),
      },
    })

    const syncPromise = session.syncRemoteContent(undefined, undefined, () =>
      (editorWrap.vm as unknown as { hasPendingSource: () => boolean }).hasPendingSource(),
    )
    const ta = editorWrap.find('textarea.co-source-text')
    await ta.setValue('新缓冲草稿')
    expect(session.state.pendingInput).toBe(true)

    await vi.advanceTimersByTimeAsync(100)
    getGate.resolve(jsonResponse(makeDoc({ content_md: '远端新版', revision: 2, content_revision: 2 })))
    const outcome = await syncPromise
    expect(outcome).toBe('dirty')
    expect(session.state.remoteContentChanged).toBe(true)
    expect(session.state.doc.content_revision).toBe(1)

    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()
    expect(session.state.md).toBe('新缓冲草稿')
    expect(session.state.pendingInput).toBe(false)
    editorWrap.unmount()
    session.dispose()
  })

  it('calls preventDefault on beforeunload during 300ms source buffer window', async () => {
    sessionState.loaded = true
    sessionState.auth_mode = 'password'
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/sync')) {
          return jsonResponse({ changed: false, content_changed: false, meta_changed: false, revision: 1, content_revision: 1, sync_version: 1, updated_at: '' })
        }
        return jsonResponse(makeDoc({ content_md: '初始稿' }))
      }),
    )
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/doc/:docId', component: DocWorkbench }],
    })
    await router.push('/doc/doc_1')
    await router.isReady()
    const wrapper = mount(DocWorkbench, { global: { plugins: [router] } })
    await flushPromises()

    await wrapper.find('button[aria-label="Markdown 源码"]').trigger('click')
    await wrapper.find('textarea.co-source-text').setValue('300ms 缓冲输入')
    const evt = new Event('beforeunload', { cancelable: true }) as BeforeUnloadEvent
    window.dispatchEvent(evt)
    expect(evt.defaultPrevented).toBe(true)
    wrapper.unmount()
  })
})

describe('#04: manual reload guards new input during GET, prevents duplicate GET, and cancels late response', () => {
  it('aborts silent overwrite when new input arrives while reload GET is in flight', async () => {
    const gate = deferred<Response>()
    let getCalls = 0
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        getCalls += 1
        return gate.promise
      }),
    )
    const session = documentSession(makeDoc({ content_md: 'A', revision: 1, content_revision: 1 }))
    const p1 = session.reload()
    const p2 = session.reload() // duplicate call shares same GET
    expect(p1).toBe(p2)
    await Promise.resolve()
    expect(getCalls).toBe(1)

    session.edit({ md: 'new draft' })
    gate.resolve(jsonResponse(makeDoc({ content_md: 'B', revision: 2, content_revision: 2 })))
    expect(await p1).toBe('aborted_dirty')
    expect(session.state.md).toBe('new draft')
    expect(session.state.dirty).toBe(true)
    expect(session.state.remoteContentChanged).toBe(true)
    session.dispose()
  })

  it('ignores late GET response after cancelReload()', async () => {
    const gate = deferred<Response>()
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => gate.promise),
    )
    const session = documentSession(makeDoc({ content_md: 'local', revision: 1, content_revision: 1 }))
    const p = session.reload()
    await Promise.resolve()
    session.cancelReload()
    gate.resolve(jsonResponse(makeDoc({ content_md: 'remote B', revision: 2, content_revision: 2 })))
    expect(await p).toBe('cancelled')
    expect(session.state.md).toBe('local')
    session.dispose()
  })
})

describe('#05: reverting back to original mid-save recomputes dirty and converges server to A', () => {
  it('queues a second PATCH returning server to A after mid-flight revert', async () => {
    const firstPatch = deferred<Response>()
    const patches: Array<{ content_revision: number; content_md: string }> = []
    let serverDoc = makeDoc({ content_md: 'A', revision: 1, content_revision: 1 })
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
        const body = JSON.parse(String(init?.body || '{}'))
        patches.push({ content_revision: body.content_revision, content_md: body.content_md })
        if (patches.length === 1) return firstPatch.promise
        serverDoc = { ...serverDoc, content_md: body.content_md, revision: 3, content_revision: 3 }
        return jsonResponse(serverDoc)
      }),
    )

    const session = documentSession(serverDoc)
    session.edit({ md: 'B' })
    const savePromise = session.save()
    await Promise.resolve()
    expect(patches).toEqual([{ content_revision: 1, content_md: 'B' }])

    // User reverts back to A while PATCH(1, B) is in flight
    session.edit({ md: 'A' })
    expect(session.state.dirty).toBe(false)

    serverDoc = { ...serverDoc, content_md: 'B', revision: 2, content_revision: 2 }
    firstPatch.resolve(jsonResponse(serverDoc))
    await savePromise

    expect(patches).toEqual([
      { content_revision: 1, content_md: 'B' },
      { content_revision: 2, content_md: 'A' },
    ])
    expect(serverDoc.content_md).toBe('A')
    expect(session.state.md).toBe('A')
    expect(session.state.dirty).toBe(false)
    session.dispose()
  })
})

describe('#06: frontend sends expected_version/expected_versions and handles 409 proposal_stale', () => {
  it('attaches expected_version on single and batch decisions without locking editor', async () => {
    sessionState.loaded = true
    sessionState.auth_mode = 'password'
    const ann = makeAnnotation({ id: 'ann_s', version: 3, quote_text: 'A', proposal_text: 'X' })
    const sentBodies: Array<Record<string, unknown>> = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        const method = init?.method || 'GET'
        if (url.includes('/sync')) {
          return jsonResponse({ changed: false, content_changed: false, meta_changed: false, revision: 1, content_revision: 1, sync_version: 2, updated_at: '' })
        }
        if (method === 'GET') return jsonResponse(makeDoc({ content_md: 'ABCD', annotations: [ann], sync_version: 2 }))
        if (url.endsWith('/annotations/ann_s') || url.endsWith('/annotations/batch')) {
          sentBodies.push(JSON.parse(String(init?.body || '{}')))
          return jsonResponse({ error: 'proposal_stale', message: '该批注的修订提案已更新，请重新审阅后再操作' }, 409)
        }
        return jsonResponse({})
      }),
    )

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/doc/:docId', component: DocWorkbench }],
    })
    await router.push('/doc/doc_1')
    await router.isReady()
    const wrapper = mount(DocWorkbench, { global: { plugins: [router] } })
    await flushPromises()

    const vm = wrapper.vm as unknown as {
      controller: ReturnType<typeof documentSession>
      decide: (a: Annotation, act: 'accept' | 'reject') => Promise<void>
      batch: (act: 'accept' | 'reject', reviewed: Annotation[]) => Promise<void>
    }
    await vm.decide(ann, 'accept')
    await vm.batch('accept', [ann])
    expect(sentBodies[0]?.expected_version).toBe(3)
    expect(sentBodies[1]?.expected_versions).toEqual({ ann_s: 3 })
    expect(vm.controller.state.conflict).toBe(false)
    expect(wrapper.text()).toContain('重新审阅')
    wrapper.unmount()
  })
})

describe('#07: batch accept matches skipped hunks across desktop top, card, and mobile drawer', () => {
  it('routes single full_doc with skipped hunk identically and disables top button when mixed', async () => {
    const base = '段落一旧\n\n中间保留\n\n段落三旧'
    const proposed = '段落一新\n\n中间保留\n\n段落三新'
    const fullAnn = makeAnnotation({
      id: 'ann_full',
      kind: 'full_doc',
      quote_text: base,
      proposal_text: proposed,
      start: 0,
      end: base.length,
    })
    const skippedMap = reactive<Record<string, Record<string, boolean>>>({})
    const unselectedMap = reactive<Record<string, Record<string, boolean>>>({})

    const desktop = mount(CoRevisionPane, {
      props: {
        doc: makeDoc({ content_md: base, annotations: [fullAnn] }),
        diffs: [],
        busy: false,
        streaming: false,
        conflict: false,
        active: 'ann_full',
        skippedHunksMap: skippedMap,
        unselectedHunksMap: unselectedMap,
      },
    })
    const mobile = mount(CoRevisionPane, {
      props: {
        doc: makeDoc({ content_md: base, annotations: [fullAnn] }),
        diffs: [],
        busy: false,
        streaming: false,
        conflict: false,
        active: 'ann_full',
        compact: true,
        skippedHunksMap: skippedMap,
        unselectedHunksMap: unselectedMap,
      },
    })

    // Skip the first hunk on desktop
    await desktop.findAll('[data-hunk-skip]')[0]!.trigger('click')
    await flushPromises()

    // Desktop top button, desktop card button, and mobile top button all emit identical partialText
    await desktop.find('[data-batch-accept]').trigger('click')
    document.querySelector<HTMLButtonElement>('[data-batch-confirm]')?.click()
    await flushPromises()
    await desktop.find('.co-proposal > .co-actions > .co-primary').trigger('click')
    await mobile.find('[data-batch-accept]').trigger('click')
    document.querySelector<HTMLButtonElement>('[data-batch-confirm]')?.click()
    await flushPromises()

    const topEmit = desktop.emitted('partialAccept')?.[0]
    const cardEmit = desktop.emitted('partialAccept')?.[1]
    const mobileEmit = mobile.emitted('partialAccept')?.[0]
    expect(desktop.emitted('batch')).toBeUndefined()
    expect(topEmit?.[1]).toBe('段落一旧\n\n中间保留\n\n段落三新')
    expect(cardEmit?.[1]).toBe(topEmit?.[1])
    expect(mobileEmit?.[1]).toBe(topEmit?.[1])

    // Mixed proposals (full_doc with skipped hunk + local annotation) disable top batch accept
    const localAnn = makeAnnotation({ id: 'ann_loc', kind: 'modify', quote_text: '中间保留', proposal_text: '中间改', start: 6, end: 10 })
    const mixed = mount(CoRevisionPane, {
      props: {
        doc: makeDoc({ content_md: base, annotations: [fullAnn, localAnn] }),
        diffs: [],
        busy: false,
        streaming: false,
        conflict: false,
        active: 'ann_full',
        skippedHunksMap: skippedMap,
        unselectedHunksMap: unselectedMap,
      },
    })
    expect((mixed.find('[data-batch-accept]').element as HTMLButtonElement).disabled).toBe(true)

    desktop.unmount()
    mobile.unmount()
    mixed.unmount()
  })
})

describe('#13: liveSync recovers polling after manual refresh skipped by shouldPoll', () => {
  beforeEach(() => {
    vi.useFakeTimers()
  })
  afterEach(() => {
    vi.clearAllTimers()
    vi.useRealTimers()
  })

  it('reschedules polling even when refreshNow() is rejected by shouldPoll()', async () => {
    let allow = false
    const poll = vi.fn().mockResolvedValue(undefined)
    const poller = createLivePoller({
      intervalMs: 10,
      backoffMs: 20,
      shouldPoll: () => allow,
      poll,
    })
    poller.start()
    expect(await poller.refreshNow()).toBe(false)
    allow = true
    await vi.advanceTimersByTimeAsync(70)
    expect(poll.mock.calls.length).toBeGreaterThanOrEqual(1)
    poller.stop()
  })
})

describe('#14: partial metadata updates never skip intermediate Bot proposals', () => {
  it('keeps pages on refresh and discards late details after switching documents', async () => {
    vi.useFakeTimers()
    const oldDetail = deferred<Response>()
    const row = (id:number, actor_label:string) => ({
      id, actor_label, action:'save', actor_kind:'user', created_at:'2026-01-01T00:00:00Z',
      content_before:1, content_after:2, item_count:1,
    })
    const fetcher = vi.fn(async (input:RequestInfo|URL) => {
      const url=String(input)
      if(url.includes('/doc_a/revision-events/2'))return oldDetail.promise
      if(url.includes('/doc_b/'))return jsonResponse({items:[row(4,'New document')],next_before:null})
      if(url.includes('newer=2'))return jsonResponse({items:[row(3,'Newer event')],next_before:null})
      if(url.includes('before=2'))return jsonResponse({items:[row(1,'Older event')],next_before:null})
      return jsonResponse({items:[row(2,'Original event')],next_before:2})
    })
    vi.stubGlobal('fetch',fetcher)
    const wrapper=mount(CoRevisionEvents,{props:{
      doc:makeDoc({id:'doc_a',sync_version:1}),active:true,annotation:null,
      filters:{type:'',person:'',date:'',query:''},safeLocate:false,
    }})
    try{
      await vi.advanceTimersByTimeAsync(130)
      await flushPromises()
      await wrapper.find('button.co-card-toggle').trigger('click')
      await wrapper.findAll('button').find(button=>button.text()==='加载更早记录')!.trigger('click')
      await flushPromises()
      await wrapper.setProps({doc:makeDoc({id:'doc_a',sync_version:2})})
      await vi.advanceTimersByTimeAsync(130)
      await flushPromises()
      expect(wrapper.text()).toContain('Older event')
      expect(wrapper.text()).toContain('Newer event')
      expect(wrapper.findAll('[aria-expanded=true]')).toHaveLength(1)
      await wrapper.setProps({doc:makeDoc({id:'doc_b',sync_version:1})})
      expect(wrapper.text()).not.toContain('Original event')
      oldDetail.resolve(jsonResponse({items:[{id:1,action:'comment',detail:{instruction:'Old private detail'}}]}))
      await vi.advanceTimersByTimeAsync(130)
      await flushPromises()
      expect(wrapper.text()).toContain('New document')
      expect(wrapper.text()).not.toContain('Old private detail')
    }finally{
      wrapper.unmount()
      vi.useRealTimers()
    }
  })

  it('merges current processed counts, including zero, without accepting older metadata', () => {
    const session = documentSession(makeDoc({ sync_version: 5, processed_count: 1 }))
    session.mergeDocMeta(makeDoc({ sync_version: 6, processed_count: 2, status: 'finalized' }))
    expect(session.state.doc.processed_count).toBe(2)
    session.mergeDocMeta(makeDoc({ sync_version: 5, processed_count: 8, status: 'revising' }))
    expect(session.state.doc.status).toBe('finalized')
    expect(session.state.doc.processed_count).toBe(2)
    session.mergeDocMeta(makeDoc({ sync_version: 7, processed_count: 0, status: 'revising' }))
    expect(session.state.doc.processed_count).toBe(0)
    session.applyMetaSync({changed:true,content_changed:false,meta_changed:true,revision:1,content_revision:1,
      sync_version:8,updated_at:'',processed_count:3,title:null,status:null,folder_id:null,folder_path:null,
      tags:null,pending_count:null,snapshot_count:null,annotations:null})
    expect(session.state.doc.processed_count).toBe(3)
    session.dispose()
  })

  it('merges annotations on status/folder/tags updates and triggers sync on auto-tag', async () => {
    sessionState.loaded = true
    sessionState.auth_mode = 'password'
    const botAnn = makeAnnotation({ id: 'ann_bot', version: 1, proposal_text: 'Bot建议' })
    let serverDoc = makeDoc({ content_md: '原正文', sync_version: 5, content_revision: 1, annotations: [] })
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        const method = init?.method || 'GET'
        if (method === 'GET' && url.endsWith('/api/docs/doc_1')) return jsonResponse(serverDoc)
        if (method === 'GET' && url.endsWith('/api/settings/models')) {
          return jsonResponse({ connections: [], options: [{
            id: 'legacy:fast', label: 'Synthetic model', model: 'fake', connection_name: 'Synthetic',
            base_url: 'http://127.0.0.1:9000/v1', configured: true, confirmation: 'a'.repeat(64),
          }], defaults: { draft: 'legacy:fast', revise: 'legacy:fast', organize: 'legacy:fast', suggest_organization: false } })
        }
        if (method === 'PATCH' && url.endsWith('/status')) {
          const body = JSON.parse(String(init?.body || '{}'))
          serverDoc = { ...serverDoc, status: body.status || 'pending_review', sync_version: 7, annotations: [botAnn] }
          return jsonResponse(serverDoc)
        }
        if (method === 'POST' && url.endsWith('/auto-tag')) {
          serverDoc = { ...serverDoc, tags: ['新标签'], sync_version: 8, annotations: [botAnn] }
          return jsonResponse({ tags: ['新标签'], added: ['新标签'], sync_version: 8, content_revision: 1, updated_at: '' })
        }
        if (url.includes('/sync')) {
          return jsonResponse({
            changed: true,
            content_changed: false,
            meta_changed: true,
            revision: 1,
            content_revision: 1,
            sync_version: serverDoc.sync_version,
            updated_at: '',
            status: serverDoc.status,
            tags: serverDoc.tags,
            annotations: serverDoc.annotations,
            folder_id: null,
            folder_path: null,
            pending_count: 1,
            snapshot_count: 1,
          })
        }
        return jsonResponse({})
      }),
    )

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/doc/:docId', component: DocWorkbench }],
    })
    await router.push('/doc/doc_1')
    await router.isReady()
    const wrapper = mount(DocWorkbench, { global: { plugins: [router] } })
    await flushPromises()

    const vm = wrapper.vm as unknown as { controller: ReturnType<typeof documentSession> }
    vm.controller.edit({ md: '本地未保存修改' })

    // Bot pushed at sync=6, user changes status at sync=7 -> ann_bot merged & marked unread while local edit intact
    await wrapper.find('[data-doc-status-trigger]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-doc-status-option="pending_review"]').trigger('click')
    await flushPromises()
    expect(vm.controller.state.doc.annotations.map((a) => a.id)).toContain('ann_bot')
    expect(wrapper.find('[data-incoming-proposal-hint]').exists()).toBe(true)
    expect(vm.controller.state.md).toBe('本地未保存修改')

    // Auto-tag bumps sync to 8 without skipping sync cursor
    await wrapper.find('[data-doc-tags-trigger]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-auto-tag-btn]').trigger('click')
    document.querySelector<HTMLButtonElement>('[data-confirm-auto-tag]')?.click()
    await flushPromises()
    expect(vm.controller.state.doc.tags).toEqual(['新标签'])
    wrapper.unmount()
  })
})

describe('#23: stripReviewMarks matches backend preservation of code, frontmatter, and legal HTML', () => {
  it('preserves non-review HTML and code while stripping review wrappers and internal comments', () => {
    const sample =
      '---\n' +
      'title: "<span>标题</span>"\n' +
      '---\n\n' +
      '普通 <span>例</span> 与 <span class="badge">徽章</span> 以及 <!-- normal comment -->。\n\n' +
      '审阅 <span style="color:red">标红</span>、<span data-cowrite-mark="true" style="background-color:#ffef9f">黄底</span>、' +
      '<mark>高亮</mark>、<u>下划线</u>、<!-- cowrite internal -->。\n\n' +
      '行内代码 `<span>例</span>` 和 `<mark>x</mark>`。\n\n' +
      '```html\n' +
      '<span>例</span>\n' +
      '<span style="color:red">代码内红字</span>\n' +
      '<!-- cowrite code comment -->\n' +
      '```\n'
    const expected =
      '---\n' +
      'title: "<span>标题</span>"\n' +
      '---\n\n' +
      '普通 <span>例</span> 与 <span class="badge">徽章</span> 以及 <!-- normal comment -->。\n\n' +
      '审阅 标红、黄底、高亮、下划线、。\n\n' +
      '行内代码 `<span>例</span>` 和 `<mark>x</mark>`。\n\n' +
      '```html\n' +
      '<span>例</span>\n' +
      '<span style="color:red">代码内红字</span>\n' +
      '<!-- cowrite code comment -->\n' +
      '```\n'
    expect(stripReviewMarks(sample)).toBe(expected)
  })
})

describe('#25: diffParagraphHunks enforces budget on 4000-paragraph documents', () => {
  it('handles 4000 all-changed and sparse-changed paragraphs under 150ms faithfully', () => {
    const before = Array.from({ length: 4000 }, () => '甲甲').join('\n\n')
    const afterAll = Array.from({ length: 4000 }, () => '乙乙').join('\n\n')

    const t0 = performance.now()
    const segsAll = diffParagraphHunks(before, afterAll)
    const msAll = performance.now() - t0
    expect(msAll).toBeLessThan(150)
    const hunksAll = segsAll.filter((s): s is DiffHunk => s.kind === 'hunk')
    expect(hunksAll.length).toBeGreaterThanOrEqual(1)
    expect(applySelectedHunks(before, hunksAll, new Set(hunksAll.map((h) => h.id)))).toBe(afterAll)

    const sparseArr = Array.from({ length: 4000 }, (_, i) => `段${i}`)
    const sparseBefore = sparseArr.join('\n\n')
    sparseArr[10] = '段10改'
    sparseArr[2000] = '段2000改'
    sparseArr[3990] = '段3990改'
    const sparseAfter = sparseArr.join('\n\n')
    const t1 = performance.now()
    const segsSparse = diffParagraphHunks(sparseBefore, sparseAfter)
    const msSparse = performance.now() - t1
    expect(msSparse).toBeLessThan(150)
    const hunksSparse = segsSparse.filter((s): s is DiffHunk => s.kind === 'hunk')
    expect(hunksSparse).toHaveLength(3)
    expect(segsSparse.some((s) => s.kind === 'context')).toBe(true)
    expect(applySelectedHunks(sparseBefore, hunksSparse, new Set(hunksSparse.map((h) => h.id)))).toBe(sparseAfter)
  })

  it('preserves trailing newline boundary byte-for-byte on timeout fallback', () => {
    const before = Array.from({ length: 4000 }, () => '甲甲').join('\n\n')
    const after = Array.from({ length: 4000 }, () => '乙乙').join('\n\n') + '\n'
    const segs = diffParagraphHunks(before, after, { maxEditLength: 10 })
    const hunks = segs.filter((s): s is DiffHunk => s.kind === 'hunk')
    expect(hunks).toHaveLength(1)
    const rebuilt = applySelectedHunks(before, hunks, new Set([hunks[0]!.id]))
    expect(rebuilt.length).toBe(after.length)
    expect(rebuilt).toBe(after)
  })
})

describe('PR #2 re-review regressions (5 P1 + 7 P2)', () => {
  it('P1-1: pauses with conflict and never emits (3, A) when PATCH(1, B) returns divergent C/3', async () => {
    const firstPatch = deferred<Response>()
    const patches: Array<{ content_revision: number; content_md: string }> = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
        const body = JSON.parse(String(init?.body || '{}'))
        patches.push({ content_revision: body.content_revision, content_md: body.content_md })
        return firstPatch.promise
      }),
    )

    const session = documentSession(makeDoc({ content_md: 'A', revision: 1, content_revision: 1 }))
    session.edit({ md: 'B' })
    const savePromise = session.save()
    await Promise.resolve()
    // Revert back to A while B save is in flight
    session.edit({ md: 'A' })
    // Simulate stale response containing another window's C/3
    firstPatch.resolve(jsonResponse(makeDoc({ content_md: 'C', revision: 3, content_revision: 3 })))

    await expect(savePromise).rejects.toMatchObject({ status: 409, code: 'revision_conflict' })
    expect(patches).toEqual([{ content_revision: 1, content_md: 'B' }])
    expect(session.state.conflict).toBe(true)
    expect(session.state.remoteContentChanged).toBe(true)
    expect(session.state.remote?.content_md).toBe('C')
    expect(session.state.doc.content_revision).toBe(1)
    expect(session.state.md).toBe('A')
    session.dispose()
  })

  it('P1-2 (#02): route guard re-checks pending source input arriving during save on update and leave', async () => {
    sessionState.loaded = true
    sessionState.auth_mode = 'password'
    const patchGate = deferred<Response>()
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        const method = init?.method || 'GET'
        if (url.includes('/sync')) {
          return jsonResponse({ changed: false, content_changed: false, meta_changed: false, revision: 1, content_revision: 1, sync_version: 1, updated_at: '' })
        }
        if (method === 'GET' && url.endsWith('/api/docs/doc_A')) return jsonResponse(makeDoc({ id: 'doc_A', content_md: 'A' }))
        if (method === 'GET' && url.endsWith('/api/docs/doc_B')) return jsonResponse(makeDoc({ id: 'doc_B', content_md: 'B' }))
        if (method === 'PATCH' && url.endsWith('/api/docs/doc_A')) return patchGate.promise
        return jsonResponse({})
      }),
    )

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: { template: '<div />' } },
        { path: '/doc/:docId', component: DocWorkbench },
      ],
    })
    await router.push('/doc/doc_A')
    await router.isReady()
    const Host = { components: { RouterView }, template: '<RouterView :key="$route.path" />' }
    const wrapper = mount(Host, { global: { plugins: [router] } })
    await flushPromises()

    const wb = wrapper.findComponent(DocWorkbench).vm as unknown as {
      controller: ReturnType<typeof documentSession>
    }
    wb.controller.edit({ md: 'B' })
    const navUpdate = router.push('/doc/doc_B').catch(() => {})
    await Promise.resolve()
    // Source buffer arrives while PATCH(1, B) is in flight
    wb.controller.setPendingInput(true)
    patchGate.resolve(jsonResponse(makeDoc({ id: 'doc_A', content_md: 'B', revision: 2, content_revision: 2 })))
    await navUpdate
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/doc/doc_A')
    expect(wb.controller.state.pendingInput).toBe(true)

    // Leave route (/doc/A -> /) also remains blocked while pendingInput is true
    await router.push('/').catch(() => {})
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/doc/doc_A')
    wrapper.unmount()
  })

  it('P1-3 (#05): beforeunload blocks closing while saving mid-flight revert until A persists', async () => {
    sessionState.loaded = true
    sessionState.auth_mode = 'password'
    const firstPatch = deferred<Response>()
    const secondPatch = deferred<Response>()
    let patchCount = 0
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        const method = init?.method || 'GET'
        if (url.includes('/sync')) {
          return jsonResponse({ changed: false, content_changed: false, meta_changed: false, revision: 1, content_revision: 1, sync_version: 1, updated_at: '' })
        }
        if (method === 'GET') return jsonResponse(makeDoc({ content_md: 'A', revision: 1, content_revision: 1 }))
        if (method === 'PATCH') {
          patchCount += 1
          return patchCount === 1 ? firstPatch.promise : secondPatch.promise
        }
        return jsonResponse({})
      }),
    )

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/doc/:docId', component: DocWorkbench }],
    })
    await router.push('/doc/doc_1')
    await router.isReady()
    const wrapper = mount(DocWorkbench, { global: { plugins: [router] } })
    await flushPromises()

    const vm = wrapper.vm as unknown as { controller: ReturnType<typeof documentSession> }
    vm.controller.edit({ md: 'B' })
    const savePromise = vm.controller.save()
    await Promise.resolve()
    // Revert to A while PATCH(1, B) is in flight -> dirty=false, saving=true
    vm.controller.edit({ md: 'A' })
    expect(vm.controller.state.dirty).toBe(false)
    expect(vm.controller.state.saving).toBe(true)

    const evtMid = new Event('beforeunload', { cancelable: true }) as BeforeUnloadEvent
    window.dispatchEvent(evtMid)
    expect(evtMid.defaultPrevented).toBe(true)

    firstPatch.resolve(jsonResponse(makeDoc({ content_md: 'B', revision: 2, content_revision: 2 })))
    await Promise.resolve()
    secondPatch.resolve(jsonResponse(makeDoc({ content_md: 'A', revision: 3, content_revision: 3 })))
    await savePromise
    await flushPromises()

    const evtDone = new Event('beforeunload', { cancelable: true }) as BeforeUnloadEvent
    window.dispatchEvent(evtDone)
    expect(evtDone.defaultPrevented).toBe(false)
    wrapper.unmount()
  })

  it('P1-4 (#07 + #25): caches shared hunk plan across panes and fails closed on unmapped skip', async () => {
    const base = 'A\n\nkeep\n\nC'
    const proposed = 'B\n\nkeep\n\nD'
    const fullAnn = makeAnnotation({
      id: 'ann_f',
      kind: 'full_doc',
      quote_text: base,
      proposal_text: proposed,
      start: 0,
      end: base.length,
      version: 1,
    })
    const skippedMap = reactive<Record<string, Record<string, boolean>>>({})
    const unselectedMap = reactive<Record<string, Record<string, boolean>>>({})
    const sharedCache = new Map<string, { segments: ReturnType<typeof diffParagraphHunks>; hunks: DiffHunk[] }>()

    const desktop = mount(CoRevisionPane, {
      props: {
        doc: makeDoc({ content_md: base, annotations: [fullAnn] }),
        diffs: [],
        busy: false,
        streaming: false,
        conflict: false,
        active: 'ann_f',
        skippedHunksMap: skippedMap,
        unselectedHunksMap: unselectedMap,
        fullDocPlansCache: sharedCache,
      },
    })
    await desktop.findAll('[data-hunk-skip]')[0]!.trigger('click')
    await flushPromises()

    // Mounting mobile drawer with sharedCache reuses stable plan without losing skip
    const mobile = mount(CoRevisionPane, {
      props: {
        doc: makeDoc({ content_md: base, annotations: [{ ...fullAnn }] }),
        diffs: [],
        busy: false,
        streaming: false,
        conflict: false,
        active: 'ann_f',
        compact: true,
        skippedHunksMap: skippedMap,
        unselectedHunksMap: unselectedMap,
        fullDocPlansCache: sharedCache,
      },
    })
    await mobile.find('[data-batch-accept]').trigger('click')
    document.querySelector<HTMLButtonElement>('[data-batch-confirm]')?.click()
    await flushPromises()
    expect(mobile.emitted('batch')).toBeUndefined()
    expect(mobile.emitted('partialAccept')?.[0]?.[1]).toBe('A\n\nkeep\n\nD')

    // Unmapped skipped ID (e.g. stale ID after forced re-segmentation) MUST disable both accept buttons
    const staleSkipped = reactive<Record<string, Record<string, boolean>>>({
      ann_f: { 'h-stale-timeout-id': true },
    })
    const unmapped = mount(CoRevisionPane, {
      props: {
        doc: makeDoc({ content_md: base, annotations: [fullAnn] }),
        diffs: [],
        busy: false,
        streaming: false,
        conflict: false,
        active: 'ann_f',
        skippedHunksMap: staleSkipped,
      },
    })
    expect(unmapped.find('[data-hunk-unmapped-warning]').exists()).toBe(true)
    expect((unmapped.find('[data-batch-accept]').element as HTMLButtonElement).disabled).toBe(true)
    expect((unmapped.find('.co-proposal > .co-actions > .co-primary').element as HTMLButtonElement).disabled).toBe(true)
    await unmapped.find('[data-batch-accept]').trigger('click')
    expect(unmapped.emitted('batch')).toBeUndefined()

    await unmapped.find('[data-hunk-reset-selection]').trigger('click')
    await flushPromises()
    expect(unmapped.find('[data-hunk-unmapped-warning]').exists()).toBe(false)
    expect((unmapped.find('[data-batch-accept]').element as HTMLButtonElement).disabled).toBe(false)

    desktop.unmount()
    mobile.unmount()
    unmapped.unmount()
  })

  it('P2-#03: clearing pendingInput on a dirty draft restarts autosave timer', async () => {
    vi.useFakeTimers()
    let patchCalls = 0
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
        patchCalls += 1
        const body = JSON.parse(String(init?.body || '{}'))
        return jsonResponse(makeDoc({ content_md: body.content_md, revision: 2, content_revision: 2 }))
      }),
    )

    const session = documentSession(makeDoc({ content_md: 'A', revision: 1, content_revision: 1 }))
    session.edit({ md: 'B' })
    session.setPendingInput(true)
    await vi.advanceTimersByTimeAsync(1000)
    expect(patchCalls).toBe(0)

    session.setPendingInput(false)
    await vi.advanceTimersByTimeAsync(700)
    await flushPromises()
    expect(patchCalls).toBe(1)
    expect(session.state.doc.content_md).toBe('B')
    session.dispose()
  })

  it('P2-#04: caught reload failure produces zero unhandledRejection', async () => {
    const unhandled: unknown[] = []
    const handler = (reason: unknown) => unhandled.push(reason)
    process.on('unhandledRejection', handler)
    try {
      vi.stubGlobal(
        'fetch',
        vi.fn(async () => jsonResponse({ error: 'boom', message: '载入失败' }, 500)),
      )
      const session = documentSession(makeDoc())
      await expect(session.reload()).rejects.toThrow('载入失败')
      await new Promise((resolve) => setTimeout(resolve, 20))
      expect(unhandled).toHaveLength(0)
      session.dispose()
    } finally {
      process.off('unhandledRejection', handler)
    }
  })

  it('P2-#23: preserves blue span and 4-space indented code, strips span across inline code cleanly', () => {
    const sample =
      '<span style="color:blue">info</span>\n\n' +
      '    <mark>test</mark>\n\n' +
      '<span style="color:red">a `code` b</span>\n'
    const cleaned = stripReviewMarks(sample)
    expect(cleaned).toContain('<span style="color:blue">info</span>')
    expect(cleaned).toContain('    <mark>test</mark>')
    expect(cleaned.endsWith('a `code` b\n')).toBe(true)
    expect((cleaned.match(/<\/span>/g) || []).length).toBe(1)
  })

  it('P2-#27: preserves parsed SSE business error even if reader throws socket reset afterwards', async () => {
    const encoder = new TextEncoder()
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(
          encoder.encode('event: error\ndata: {"code":"revision_conflict","status":409,"message":"版本冲突"}\n\n'),
        )
      },
      pull() {
        throw new Error('socket closed')
      },
    })
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(stream, { status: 200, headers: { 'Content-Type': 'text/event-stream' } })),
    )

    await expect(revise('doc_1', 1, ['ann_1'], 'fast', '', () => {})).rejects.toMatchObject({
      status: 409,
      code: 'revision_conflict',
      message: '版本冲突',
    })
  })

  it('P1 #07 final: unmapped timeout fallback on version bump disables per-hunk accept and guards handler', async () => {
    const base = 'A\n\nkeep\n\nC'
    const proposed = 'B\n\nkeep\n\nD'
    const fullAnn = makeAnnotation({
      id: 'ann_f',
      kind: 'full_doc',
      quote_text: base,
      proposal_text: proposed,
      start: 0,
      end: base.length,
      version: 1,
    })
    const skippedMap = reactive<Record<string, Record<string, boolean>>>({})
    const unselectedMap = reactive<Record<string, Record<string, boolean>>>({})
    const sharedCache = new Map<string, { segments: ReturnType<typeof diffParagraphHunks>; hunks: DiffHunk[] }>()

    const wrapper = mount(CoRevisionPane, {
      props: {
        doc: makeDoc({ content_md: base, annotations: [fullAnn] }),
        diffs: [],
        busy: false,
        streaming: false,
        conflict: false,
        active: 'ann_f',
        skippedHunksMap: skippedMap,
        unselectedHunksMap: unselectedMap,
        fullDocPlansCache: sharedCache,
      },
    })

    // Step 1: skip the first hunk (A -> B) while version=1 has 2 hunks
    const initialSkips = wrapper.findAll('[data-hunk-skip]')
    expect(initialSkips).toHaveLength(2)
    await initialSkips[0]!.trigger('click')
    await flushPromises()
    expect(Object.keys(skippedMap.ann_f || {})).toHaveLength(1)

    // Step 2: bump version to 2 (same quote/proposal) while Date.now advances >30ms to force real diffArrays timeout fallback
    // Keep fakeNow <= real Date.now() so Vue's event-handler attach timestamp never suppresses subsequent clicks
    let fakeNow = Date.now() - 5000
    const nowSpy = vi.spyOn(Date, 'now').mockImplementation(() => {
      fakeNow += 50
      return fakeNow
    })
    try {
      await wrapper.setProps({
        doc: makeDoc({ content_md: base, annotations: [{ ...fullAnn, version: 2 }] }),
      })
      await flushPromises()
    } finally {
      nowSpy.mockRestore()
    }

    expect(wrapper.find('[data-hunk-unmapped-warning]').exists()).toBe(true)
    expect(wrapper.findAll('[data-proposal-hunk]')).toHaveLength(1)

    const hunkAccept = wrapper.find('[data-hunk-accept]')
    const hunkSkip = wrapper.find('[data-hunk-skip]')
    const batchAccept = wrapper.find('[data-batch-accept]')
    const cardPrimaryAccept = wrapper.find('.co-proposal > .co-actions > .co-primary')

    expect(hunkAccept.exists()).toBe(true)
    expect((hunkAccept.element as HTMLButtonElement).disabled).toBe(true)
    expect((hunkSkip.element as HTMLButtonElement).disabled).toBe(true)
    expect((batchAccept.element as HTMLButtonElement).disabled).toBe(true)
    expect((cardPrimaryAccept.element as HTMLButtonElement).disabled).toBe(true)

    // Clicking disabled button emits nothing
    await hunkAccept.trigger('click')
    expect(wrapper.emitted('partialAccept')).toBeUndefined()
    expect(wrapper.emitted('accept')).toBeUndefined()
    expect(wrapper.emitted('batch')).toBeUndefined()

    // Even forcing DOM enabled and invoking handler directly MUST guard and emit nothing
    ;(hunkAccept.element as HTMLButtonElement).disabled = false
    await hunkAccept.trigger('click')
    expect(wrapper.emitted('partialAccept')).toBeUndefined()
    expect(wrapper.emitted('accept')).toBeUndefined()
    expect(wrapper.emitted('batch')).toBeUndefined()

    ;(hunkSkip.element as HTMLButtonElement).disabled = false
    await hunkSkip.trigger('click')
    expect(wrapper.emitted('partialAccept')).toBeUndefined()
    expect(wrapper.emitted('reject')).toBeUndefined()

    // Resetting unmapped selection clears warning and re-enables accept button (also proves clicks are not suppressed)
    await wrapper.find('[data-hunk-reset-selection]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-hunk-unmapped-warning]').exists()).toBe(false)
    expect((wrapper.find('[data-hunk-accept]').element as HTMLButtonElement).disabled).toBe(false)

    wrapper.unmount()
  })
})

describe('batch accept empty state (cowrite-accept-261)', () => {
  it.each([
    { label: 'desktop', compact: false },
    { label: 'compact', compact: true },
  ])('$label keeps disabled 全部采纳 visible across empty/open/resolved, recovers on valid proposed, and guards stale proposed', async ({ compact }) => {
    const mountProps = (annotations: Annotation[]) => ({
      doc: makeDoc({ content_md: '正文内容', annotations }),
      diffs: [],
      busy: false,
      streaming: false,
      conflict: false,
      active: '',
      compact,
    })

    const wrapper = mount(CoRevisionPane, { props: mountProps([]) })

    // 1. Empty doc
    const assertEmptyState = () => {
      const row = wrapper.find('.co-batch-actions')
      expect(row.exists()).toBe(true)
      const acceptButtons = row.findAll('[data-batch-accept]')
      expect(acceptButtons).toHaveLength(1)
      const acceptBtn = acceptButtons[0]!
      expect(acceptBtn.text()).toBe('全部采纳')
      expect((acceptBtn.element as HTMLButtonElement).disabled).toBe(true)
      expect(row.find('.co-muted').text()).toBe('暂无待验收建议')
      expect(row.find('[data-batch-reject]').exists()).toBe(false)
    }

    assertEmptyState()
    await wrapper.find('[data-batch-accept]').trigger('click')
    expect(wrapper.emitted('batch')).toBeUndefined()
    expect(wrapper.emitted('partialAccept')).toBeUndefined()
    expect(wrapper.emitted('accept')).toBeUndefined()

    // 2. Only open annotations
    await wrapper.setProps(mountProps([
      makeAnnotation({ id: 'ann_open', status: 'open', proposal_text: null, proposal_model: null }),
    ]))
    assertEmptyState()

    // 3. Only accepted/rejected annotations
    await wrapper.setProps(mountProps([
      makeAnnotation({ id: 'ann_acc', status: 'accepted' }),
      makeAnnotation({ id: 'ann_rej', status: 'rejected' }),
    ]))
    assertEmptyState()

    // 4. Valid proposed arrives -> recovers and emits batch accept
    const p1 = makeAnnotation({ id: 'ann_p1', status: 'proposed', anchor_valid: true })
    const p2 = makeAnnotation({ id: 'ann_p2', status: 'proposed', anchor_valid: true })
    await wrapper.setProps(mountProps([p1, p2]))
    expect(wrapper.find('.co-batch-actions .co-muted').text()).toBe('本次可采纳 2 条')
    expect((wrapper.find('[data-batch-accept]').element as HTMLButtonElement).disabled).toBe(false)
    expect(wrapper.find('[data-batch-reject]').exists()).toBe(true)
    await wrapper.find('[data-batch-accept]').trigger('click')
    expect(wrapper.emitted('batch')).toBeUndefined()
    document.querySelector<HTMLButtonElement>('[data-batch-confirm]')?.click()
    await flushPromises()
    expect(wrapper.emitted('batch')).toEqual([['accept', [p1, p2]]])

    // 5. After resolution -> returns to empty disabled state
    await wrapper.setProps(mountProps([
      makeAnnotation({ id: 'ann_p1', status: 'accepted' }),
      makeAnnotation({ id: 'ann_p2', status: 'rejected' }),
    ]))
    assertEmptyState()
    await wrapper.find('[data-batch-accept]').trigger('click')
    expect(wrapper.emitted('batch')).toHaveLength(1)

    // 6. All proposed anchors invalid -> keep reject visible, show reason, guard accept
    await wrapper.setProps(mountProps([
      makeAnnotation({ id: 'ann_stale', status: 'proposed', anchor_valid: false }),
    ]))
    const staleRow = wrapper.find('.co-batch-actions')
    expect(staleRow.find('.co-muted').text()).toBe('原文已变，无法采纳')
    const staleAccept = staleRow.find('[data-batch-accept]').element as HTMLButtonElement
    expect(staleAccept.disabled).toBe(true)
    expect(staleRow.find('[data-batch-reject]').exists()).toBe(true)
    expect((staleRow.find('[data-batch-reject]').element as HTMLButtonElement).disabled).toBe(false)

    // Force-enable in DOM and click -> handler guard must still block
    staleAccept.disabled = false
    await staleRow.find('[data-batch-accept]').trigger('click')
    expect(wrapper.emitted('batch')).toHaveLength(1)

    // Reject still works when all anchors are invalid
    await staleRow.find('[data-batch-reject]').trigger('click')
    document.querySelector<HTMLButtonElement>('[data-batch-confirm]')?.click()
    await flushPromises()
    expect(wrapper.emitted('batch')?.map(call => call[0])).toEqual(['accept', 'reject'])

    wrapper.unmount()
  })
})
