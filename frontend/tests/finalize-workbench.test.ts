import { flushPromises, mount } from '@vue/test-utils'
import type { Editor } from '@tiptap/core'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { sessionState } from '../src/auth'
import DocWorkbench from '../src/views/DocWorkbench.vue'
import { docShareUrl, downloadFinalSnapshotUrl, downloadLatestFinalUrl } from '../src/workbench/api'
import CoHistory from '../src/workbench/CoHistory.vue'
import CoRevisionPane from '../src/workbench/CoRevisionPane.vue'
import CoTagInput from '../src/workbench/CoTagInput.vue'
import CoEditor from '../src/workbench/CoEditor.vue'
import { documentSession } from '../src/workbench/session'
import type { Annotation, Doc, Snapshot } from '../src/workbench/types'
import type { HandoffRound } from '../src/workbench/handoffs'

function makeAnnotation(overrides: Partial<Annotation> = {}): Annotation {
  return {
    id: 'ann_1',
    doc_id: 'doc_1',
    kind: 'modify',
    anchor_id: 'anc_1',
    quote_text: '原句',
    context_before: '',
    context_after: '',
    start: 0,
    end: 2,
    anchor_valid: true,
    instruction: '优化表达',
    status: 'open',
    proposal_text: null,
    proposal_note: null,
    proposal_model: null,
    version: 1,
    created_at: '2026-12-22T08:00:00+00:00',
    updated_at: '2026-12-22T08:00:00+00:00',
    ...overrides,
  }
}

function makeDoc(overrides: Partial<Doc> = {}): Doc {
  const md = overrides.content_md ?? '# 南城早市\n\n清晨六点，沿河的街道刚刚醒来。'
  return {
    id: 'doc_1',
    title: '南城早市走访手记',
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
    latest_final_version: null,
    review_url: '',
    created_at: '2026-12-22T07:00:00+00:00',
    updated_at: '2026-12-22T07:00:00+00:00',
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

function makeSnapshot(overrides: Partial<Snapshot> = {}): Snapshot {
  return {
    id: 'snap_1',
    doc_id: 'doc_1',
    version_no: 1,
    trigger: 'initial',
    title: '南城早市走访手记',
    content_md: '# 南城早市\n\n初稿内容。',
    doc_json: null,
    created_at: '2026-12-22T07:00:00+00:00',
    summary: '',
    ...overrides,
  }
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

async function mountWorkbench(docId = 'doc_1') {
  sessionState.loaded = true
  sessionState.authenticated = true
  sessionState.auth_mode = 'local'
  sessionState.user = { id: 0, username: 'local', display_name: '本机用户', role: 'admin' }
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: { template: '<div />' } },
      { path: '/doc/:docId', component: DocWorkbench },
      { path: '/settings', component: { template: '<div />' } },
    ],
  })
  await router.push(`/doc/${docId}`)
  await router.isReady()
  const wrapper = mount(DocWorkbench, { attachTo: document.body, global: { plugins: [router] } })
  await flushPromises()
  return { wrapper, router }
}

beforeEach(() => {
  Object.defineProperty(window, 'innerWidth', { value: 1440, configurable: true })
  document.documentElement.dataset.outlineInput = 'keyboard'
  delete window.__COWRITE_CONFIG__
})

afterEach(() => {
  vi.restoreAllMocks()
  document.body.innerHTML = ''
})

describe('adopting handoff decisions with Markdown paragraph gaps', () => {
  it('preserves a semantic mark on the correct repeated paragraph, raw offsets and edit undo', async () => {
    const md='echo\n\n\n\necho'
    const json={type:'doc',content:[
      {type:'paragraph',content:[{type:'text',text:'echo'}]},
      {type:'paragraph',content:[{type:'text',text:'echo',marks:[{type:'highlight',attrs:{color:'#ffe0db'}}]}]},
    ]}
    const wrapper=mount(CoEditor,{props:{md,baseMd:md,json,annotations:[],source:false}})
    try{
      await flushPromises()
      const editor=(wrapper.get('.tiptap').element as HTMLElement & {editor:Editor}).editor
      expect(wrapper.findAll('.tiptap p').map(p=>p.find('mark').exists())).toEqual([false,false,true])
      expect(wrapper.emitted('change')).toBeUndefined()
      expect(editor.can().undo()).toBe(false)
      expect(wrapper.vm.locate(8,12)).toBe(true)
      expect(wrapper.vm.range()).toEqual({start:8,end:12,quote_text:'echo'})
      editor.commands.insertContent('last')
      expect(wrapper.emitted('change')?.at(-1)?.[0]).toMatchObject({md:'echo\n\n\n\nlast'})
      editor.commands.undo()
      expect(wrapper.emitted('change')?.at(-1)?.[0]).toMatchObject({md})
    }finally{wrapper.unmount()}
  })

  it('keeps buffered source input while a new server tree is received', async () => {
    const md='one\n\n\n\nfive'
    const wrapper=mount(CoEditor,{props:{md,baseMd:md,json:null,annotations:[],source:true}})
    try{
      const local='local\n\n\n\nfive'
      await wrapper.get('textarea').setValue(local)
      await wrapper.setProps({md:'server\n\n\n\nfive',json:{type:'doc',content:[
        {type:'paragraph',content:[{type:'text',text:'server'}]},
        {type:'paragraph',content:[{type:'text',text:'five'}]},
      ]}})
      expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toBe(local)
      expect(wrapper.vm.hasPendingSource()).toBe(true)
      wrapper.vm.flush()
      expect(wrapper.emitted('change')?.at(-1)?.[0]).toMatchObject({md:local})
    }finally{wrapper.unmount()}
  })

  it.each([[4, 'single', false], [4, 'batch', false], [2, 'batch', false], [2, 'single', true]] as const)(
    'keeps the question actionable after %i newlines and %s acceptance (retired anchor: %s)', async (newlines, mode, retiredAnchor) => {
      vi.useFakeTimers()
      const gap = '\n'.repeat(newlines)
      const anchors = ['one', 'three', 'five'].map((quote, i) => {
        const start = ['one', 'three', 'five'].slice(0, i).join(gap).length + (i ? gap.length : 0)
        return makeAnnotation({ id: `ann_${i}`, start, end: start + quote.length, quote_text: quote })
      })
      let serverDoc = makeDoc({ content_md: ['one', 'three', 'five'].join(gap), annotations: anchors })
      let guard = 1
      let round = {
        id: 'handoff_1', doc_id: serverDoc.id, state: 'returned', stale: false, submitted_at: '2026-12-22T08:00:00Z',
        target: {assistant:'Synthetic',device:'local',session:'fixed'},
        packet: {items: anchors.map(a=>({annotation_id:a.id,quote:a.quote_text,instruction:a.instruction}))},
        anchors: anchors.map(a=>({annotation_id:a.id,quote:a.quote_text,version:a.version})),
        items: anchors.map((a,i)=>({
          id:`result_${i}`,annotation_id:a.id,kind:i===2?'question':'suggestion',
          text:i===2?'How many?':a.quote_text.toUpperCase(),decision:null,
        })),
      } as HandoffRound
      const patches: Array<Pick<Doc,'content_md'|'doc_json'>> = []
      const reply = vi.fn()
      vi.spyOn(globalThis,'fetch').mockImplementation(async (input,init)=>{
        const url = String(input)
        const method = init?.method || 'GET'
        if(url.endsWith('/decide')){
          const accepted = new Set<string>(JSON.parse(String(init?.body)).items.map((item:{id:string})=>item.id))
          const paragraphs = anchors.map((a,i)=>accepted.has(`result_${i}`)?a.quote_text.toUpperCase():a.quote_text)
          // The backend Markdown parse omits the extra empty paragraph that the editor represents.
          const doc_json = {type:'doc',content:paragraphs.map((text,i)=>({type:'paragraph',content:[{
            type:'text',text,...(i===0&&retiredAnchor?{marks:[{type:'reviewAnchor',attrs:{annotationId:anchors[0]!.id}}]}:{}),
          }]}))}
          const content_md = paragraphs.join(gap)
          serverDoc = {...serverDoc,content_md,doc_json,revision:2,content_revision:2,sync_version:2,
            annotations:anchors.map((anchor,i)=>accepted.has(`result_${i}`)?{...anchor,status:'accepted'}:anchor)}
          guard = 2
          round = {...round,items:round.items.map(item=>accepted.has(item.id)?{...item,decision:'accept'}:item)}
          return jsonResponse(round)
        }
        if(url.endsWith('/reply')){
          reply(JSON.parse(String(init?.body)))
          return guard===serverDoc.content_revision?jsonResponse({...round,id:'followup_1',state:'waiting'},201)
            :jsonResponse({error:'handoff_question_stale'},409)
        }
        if(url.endsWith('/handoffs'))return jsonResponse({items:[{...round,stale:guard!==serverDoc.content_revision}]})
        if(url.includes('/sync'))return jsonResponse({changed:false})
        if(url.endsWith('/api/docs/doc_1')){
          if(method==='PATCH'){
            const {content_md,doc_json}=JSON.parse(String(init?.body))
            patches.push({content_md,doc_json})
            serverDoc={...serverDoc,content_md,doc_json,revision:3,content_revision:3,sync_version:3}
          }
          return jsonResponse(serverDoc)
        }
        return jsonResponse({items:[]})
      })
      const {wrapper} = await mountWorkbench('doc_1?handoff=handoff_1')
      const findButton = (label:string)=>Array.from(document.querySelectorAll<HTMLButtonElement>('[role="dialog"] button'))
        .find(button=>button.textContent?.trim()===label)!
      try{
        findButton(mode==='single'?'采纳':'仅采纳本轮 2 条建议').click()
        await flushPromises()
        await vi.advanceTimersByTimeAsync(1900)
        expect(patches).toEqual([])
        expect(serverDoc.content_md).toBe(['ONE',mode==='single'?'three':'THREE','five'].join(gap))
        expect(serverDoc.content_revision).toBe(2)
        expect(findButton('回复追问').disabled).toBe(false)
        findButton('回复追问').click()
        await flushPromises()
        const input = document.querySelector<HTMLTextAreaElement>('[role="dialog"] textarea')!
        input.value = '42'
        input.dispatchEvent(new Event('input',{bubbles:true}))
        await flushPromises()
        findButton('发送回复').click()
        await flushPromises()
        expect(reply).toHaveBeenCalledWith({annotation_id:'ann_2',text:'42'})
      }finally{wrapper.unmount();vi.useRealTimers()}
    },
  )
})

describe('docShareUrl and download URL helpers (BASE_PATH aware)', () => {
  it('keeps /doc/<id> and avoids duplicating BASE_PATH across root and subpath deployments', () => {
    window.__COWRITE_CONFIG__ = { basePath: '', publicBaseUrl: '' }
    const origin = window.location.origin.replace(/\/+$/, '')
    expect(docShareUrl({ id: 'doc_1', review_url: '' })).toBe(`${origin}/doc/doc_1`)
    expect(docShareUrl({ id: 'doc_1', review_url: '/doc/doc_1' })).toBe(`${origin}/doc/doc_1`)
    expect(downloadFinalSnapshotUrl('doc_1', 'snap 2', true)).toBe('/api/docs/doc_1/finals/snap%202/download?strip_marks=1')
    expect(downloadLatestFinalUrl('doc_1', false)).toBe('/api/docs/doc_1/finals/latest/download?strip_marks=0')

    window.__COWRITE_CONFIG__ = { basePath: '/cowrite', publicBaseUrl: '' }
    expect(docShareUrl({ id: 'doc_2', review_url: '' })).toBe(`${origin}/cowrite/doc/doc_2`)
    expect(docShareUrl({ id: 'doc_2', review_url: '/cowrite/doc/doc_2' })).toBe(`${origin}/cowrite/doc/doc_2`)
    expect(downloadFinalSnapshotUrl('doc_2', 'snap_9', true)).toBe(
      '/cowrite/api/docs/doc_2/finals/snap_9/download?strip_marks=1',
    )

    window.__COWRITE_CONFIG__ = { basePath: '/cowrite', publicBaseUrl: 'https://docs.example.test/cowrite' }
    expect(docShareUrl({ id: 'doc_3', review_url: '' })).toBe('https://docs.example.test/cowrite/doc/doc_3')
    expect(docShareUrl({ id: 'doc_3', review_url: 'https://docs.example.test/cowrite/doc/doc_3' })).toBe(
      'https://docs.example.test/cowrite/doc/doc_3',
    )
  })
})

describe('Finalize confirmation flow and strict guards', () => {
  it('flushes buffered source and title edits and saves before PATCH /status finalized', async () => {
    let serverDoc = makeDoc({ content_revision: 1, sync_version: 1, snapshot_count: 5 })
    const callOrder: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        const method = init?.method || 'GET'
        if (url.includes('/sync')) {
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
        if (method === 'GET' && url.endsWith('/api/docs/doc_1')) return jsonResponse(serverDoc)
        if (method === 'PATCH' && url.endsWith('/api/docs/doc_1')) {
          const body = JSON.parse(String(init?.body || '{}'))
          callOrder.push(`patch:${body.title}:${body.content_md}`)
          serverDoc = {
            ...serverDoc,
            title: body.title,
            content_md: body.content_md,
            revision: serverDoc.revision + 1,
            content_revision: serverDoc.content_revision + 1,
            sync_version: serverDoc.sync_version + 1,
          }
          return jsonResponse(serverDoc)
        }
        if (method === 'PATCH' && url.endsWith('/api/docs/doc_1/status')) {
          const body = JSON.parse(String(init?.body || '{}'))
          callOrder.push(`status:${body.status}:${body.content_revision}:${body.sync_version}:${Boolean(body.confirm_pending)}`)
          serverDoc = {
            ...serverDoc,
            status: body.status,
            sync_version: serverDoc.sync_version + 1,
            latest_final_version: body.status === 'finalized' ? 12 : serverDoc.latest_final_version,
            snapshot_count: body.status === 'finalized' ? 6 : serverDoc.snapshot_count,
          }
          return jsonResponse(serverDoc)
        }
        return jsonResponse({})
      }),
    )

    const { wrapper } = await mountWorkbench()
    // Type into title and buffered source editor (300ms debounce not elapsed yet)
    await wrapper.find('.co-title-input').setValue('最后输入标题')
    await wrapper.find('button[aria-label="Markdown 源码"]').trigger('click')
    await wrapper.find('textarea.co-source-text').setValue('最后缓冲源码正文')

    // Double click finalize right away -> single serialized save then single finalize
    const finalizeBtn = wrapper.find('[data-finalize-btn]')
    await Promise.all([finalizeBtn.trigger('click'), finalizeBtn.trigger('click')])
    await flushPromises()

    expect(callOrder).toEqual([
      'patch:最后输入标题:最后缓冲源码正文',
      'status:finalized:2:2:false',
    ])
    // Uses latest_final_version (v12), NOT snapshot_count (6)
    expect(wrapper.find('[data-finalized-version]').text()).toBe('v12')
    expect(wrapper.find('[data-reopen-btn]').exists()).toBe(true)
    expect(wrapper.find('[data-finalize-btn]').exists()).toBe(false)
    // Edit tab relabels to 正文 and source textarea becomes readonly
    expect(wrapper.find('button[aria-label="编辑视图"]').text()).toBe('正文')
    expect((wrapper.find('textarea.co-source-text').element as HTMLTextAreaElement).readOnly).toBe(true)
    expect((wrapper.find('.co-title-input').element as HTMLInputElement).readOnly).toBe(true)

    // Reopen restores editing and retains finalized version metadata
    await wrapper.find('[data-reopen-btn]').trigger('click')
    await flushPromises()
    expect(callOrder).toEqual([
      'patch:最后输入标题:最后缓冲源码正文',
      'status:finalized:2:2:false',
      'status:revising:2:3:false',
    ])
    expect(wrapper.find('[data-finalize-btn]').exists()).toBe(true)
    expect((wrapper.find('.co-title-input').element as HTMLInputElement).readOnly).toBe(false)
    expect((wrapper.find('textarea.co-source-text').element as HTMLTextAreaElement).readOnly).toBe(false)
    const vm = wrapper.vm as unknown as { controller: ReturnType<typeof documentSession> }
    expect(vm.controller.state.doc.latest_final_version).toBe(12)
    wrapper.unmount()
  })

  it('blocks finalize when save fails or when conflict / remote update / busy occurs', async () => {
    let statusCalls = 0
    const serverDoc = makeDoc()
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        const method = init?.method || 'GET'
        if (url.includes('/sync')) {
          return jsonResponse({
            changed: false,
            content_changed: false,
            meta_changed: false,
            revision: 1,
            content_revision: 1,
            sync_version: 1,
            updated_at: '',
          })
        }
        if (method === 'GET') return jsonResponse(serverDoc)
        if (method === 'PATCH' && url.endsWith('/api/docs/doc_1')) {
          return jsonResponse({ error: 'internal', message: '写入失败' }, 500)
        }
        if (method === 'PATCH' && url.endsWith('/status')) {
          statusCalls += 1
          return jsonResponse({ ...serverDoc, status: 'finalized', latest_final_version: 2 })
        }
        return jsonResponse({})
      }),
    )

    const { wrapper } = await mountWorkbench()
    const vm = wrapper.vm as unknown as { controller: ReturnType<typeof documentSession> }
    vm.controller.edit({ md: '未保存修改' })
    await wrapper.find('[data-finalize-btn]').trigger('click')
    await flushPromises()

    expect(statusCalls).toBe(0)
    expect(wrapper.find('[data-finalized-badge]').exists()).toBe(false)
    expect(wrapper.text()).toContain('保存失败')

    // Remote content update blocks finalize
    vm.controller.markRemoteContentChanged(2)
    await flushPromises()
    await wrapper.find('[data-finalize-btn]').trigger('click')
    await flushPromises()
    expect(statusCalls).toBe(0)
    expect(wrapper.text()).toContain('远端已有新正文')
    wrapper.unmount()
  })

  it('handles pending items confirmation with pinned versions and refuses stale auto-confirm', async () => {
    const ann = makeAnnotation({ id: 'ann_open', status: 'open' })
    let serverDoc = makeDoc({ annotations: [ann], pending_count: 1, sync_version: 3, content_revision: 2 })
    const sentPayloads: Array<Record<string, unknown>> = []
    let failWithSyncConflict = false

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        const method = init?.method || 'GET'
        if (url.includes('/sync')) {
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
        if (method === 'GET') return jsonResponse(serverDoc)
        if (method === 'PATCH' && url.endsWith('/status')) {
          const body = JSON.parse(String(init?.body || '{}'))
          sentPayloads.push(body)
          if (!body.confirm_pending) {
            return jsonResponse(
              {
                error: 'pending_review_items',
                message: '仍有未处理项',
                pending_count: 2,
                open_count: 1,
                proposed_count: 1,
                revision: serverDoc.revision,
                content_revision: serverDoc.content_revision,
                sync_version: serverDoc.sync_version,
                latest_final_version: null,
              },
              409,
            )
          }
          if (failWithSyncConflict) {
            return jsonResponse(
              {
                error: 'sync_conflict',
                message: '已变化',
                pending_count: 3,
                content_revision: serverDoc.content_revision,
                sync_version: serverDoc.sync_version + 1,
              },
              409,
            )
          }
          serverDoc = {
            ...serverDoc,
            status: body.status,
            sync_version: serverDoc.sync_version + 1,
            latest_final_version: 4,
          }
          return jsonResponse(serverDoc)
        }
        return jsonResponse({})
      }),
    )

    const { wrapper } = await mountWorkbench()
    // First click -> pending modal displays server counts
    await wrapper.find('[data-finalize-btn]').trigger('click')
    await flushPromises()
    const modal = document.body.querySelector('[data-finalize-pending-modal]')
    expect(modal).not.toBeNull()
    expect(modal?.textContent).toContain('2')
    expect(modal?.textContent).toContain('待处理批注 1 条')
    expect(modal?.textContent).toContain('待验收建议 1 条')

    // Cancel returns without changing status
    const cancelBtn = Array.from(document.body.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('返回处理'),
    )
    cancelBtn?.click()
    await flushPromises()
    expect(document.body.querySelector('[data-finalize-pending-modal]')).toBeNull()
    expect(wrapper.find('[data-finalized-badge]').exists()).toBe(false)

    // Reopen and simulate server sync_conflict on confirm -> cancels confirmation, does NOT auto-retry
    failWithSyncConflict = true
    await wrapper.find('[data-finalize-btn]').trigger('click')
    await flushPromises()
    ;(document.body.querySelector('[data-confirm-finalize-pending]') as HTMLButtonElement).click()
    await flushPromises()
    expect(document.body.querySelector('[data-finalize-pending-modal]')).toBeNull()
    expect(wrapper.find('[data-finalized-badge]').exists()).toBe(false)
    expect(wrapper.text()).toContain('已取消本次确认')

    // Reopen and confirm successfully -> sends pinned versions and keeps annotation untouched
    failWithSyncConflict = false
    await wrapper.find('[data-finalize-btn]').trigger('click')
    await flushPromises()
    ;(document.body.querySelector('[data-confirm-finalize-pending]') as HTMLButtonElement).click()
    await flushPromises()
    const lastPayload = sentPayloads.at(-1)!
    expect(lastPayload).toMatchObject({
      status: 'finalized',
      content_revision: 2,
      sync_version: 3,
      confirm_pending: true,
    })
    expect(wrapper.find('[data-finalized-version]').text()).toBe('v4')
    const vm = wrapper.vm as unknown as { controller: ReturnType<typeof documentSession> }
    expect(vm.controller.state.doc.annotations[0]?.status).toBe('open')
    wrapper.unmount()
  })

  it('excludes finalized from status menu and handles long title, 8 tags, long source, and 4-digit version', async () => {
    const serverDoc = makeDoc({
      title: '这是一段非常非常长的文档标题用于验证工具栏不会换行也不会挤压主按钮',
      status: 'finalized',
      source_type: 'bot_push',
      source_meta: { agent: '超长自定义智能体名称用于截断测试' },
      tags: ['标签一', '标签二', '标签三', '标签四', '标签五', '标签六', '标签七', '标签八'],
      latest_final_version: 1234,
      snapshot_count: 1500,
    })
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/sync')) {
          return jsonResponse({
            changed: false,
            content_changed: false,
            meta_changed: false,
            revision: 1,
            content_revision: 1,
            sync_version: 1,
            updated_at: '',
          })
        }
        return jsonResponse(serverDoc)
      }),
    )

    const { wrapper } = await mountWorkbench()
    expect(wrapper.find('[data-finalized-version]').text()).toBe('v1234')
    expect(wrapper.find('[data-reopen-btn]').exists()).toBe(true)
    expect(wrapper.find('[data-doc-source]').text()).toContain('超长自定义智能体名称用于截断测试')
    expect(wrapper.find('[data-doc-tags-trigger]').text()).toBe('标签一 +7')
    expect(wrapper.find('[data-doc-tags-trigger]').attributes('title')).toContain('标签八')

    // Reopen status menu check on revising doc: only pending_review and revising exist
    const revisingDoc = makeDoc({ status: 'revising' })
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        if (String(input).includes('/sync')) {
          return jsonResponse({
            changed: false,
            content_changed: false,
            meta_changed: false,
            revision: 1,
            content_revision: 1,
            sync_version: 1,
            updated_at: '',
          })
        }
        return jsonResponse(revisingDoc)
      }),
    )
    wrapper.unmount()

    const { wrapper: w2 } = await mountWorkbench()
    await w2.find('[data-doc-status-trigger]').trigger('click')
    await flushPromises()
    const options = w2.findAll('[data-doc-status-option]')
    expect(options.map((o) => o.attributes('data-doc-status-option'))).toEqual(['pending_review', 'revising'])
    // Esc closes popover and restores focus in keyboard mode
    const triggerEl = w2.find('[data-doc-status-trigger]').element as HTMLButtonElement
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await flushPromises()
    expect(w2.find('[data-doc-status-menu]').exists()).toBe(false)
    expect(document.activeElement).toBe(triggerEl)

    // Pointer mode closes on outside click without grabbing focus
    document.documentElement.dataset.outlineInput = 'pointer'
    await w2.find('[data-more-menu-trigger]').trigger('click')
    await flushPromises()
    expect(w2.find('[data-more-menu]').exists()).toBe(true)
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    await flushPromises()
    expect(w2.find('[data-more-menu]').exists()).toBe(false)
    w2.unmount()
  })

  it('syncs latest_final_version via /sync and protects unsaved local edits when remote finalizes', async () => {
    const serverDoc = makeDoc({ status: 'revising', latest_final_version: null, sync_version: 1 })
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/sync')) {
          return jsonResponse({
            changed: true,
            content_changed: false,
            meta_changed: true,
            revision: 1,
            content_revision: 1,
            sync_version: 2,
            updated_at: '2026-12-22T09:00:00+00:00',
            title: serverDoc.title,
            status: 'finalized',
            folder_id: null,
            folder_path: null,
            tags: [],
            pending_count: 0,
            snapshot_count: 2,
            latest_final_version: 2,
            annotations: [],
          })
        }
        return jsonResponse(serverDoc)
      }),
    )

    const { wrapper } = await mountWorkbench()
    const vm = wrapper.vm as unknown as { controller: ReturnType<typeof documentSession> }
    vm.controller.edit({ md: '本机未保存的编辑草稿' })

    await wrapper.find('[data-more-menu-trigger]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-manual-refresh]').trigger('click')
    await flushPromises()

    expect(vm.controller.state.doc.latest_final_version).toBe(2)
    expect(vm.controller.state.md).toBe('本机未保存的编辑草稿')
    expect(wrapper.find('[data-remote-finalized-banner]').exists()).toBe(true)
    expect(wrapper.find('[data-finalized-badge]').exists()).toBe(false)
    expect((wrapper.find('.co-title-input').element as HTMLInputElement).readOnly).toBe(false)
    wrapper.unmount()
  })

  it('opens mobile more sheet and doc info sheet on narrow viewports with copy link & download', async () => {
    Object.defineProperty(window, 'innerWidth', { value: 390, configurable: true })
    window.__COWRITE_CONFIG__ = { basePath: '/cowrite', publicBaseUrl: 'https://docs.example.test/cowrite' }
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        if (String(input).includes('/sync')) {
          return jsonResponse({ changed: false, content_changed: false, meta_changed: false, revision: 1, content_revision: 1, sync_version: 1, updated_at: '' })
        }
        if (String(input).includes('/folders')) {
          return jsonResponse({ items: [], total_count: 0, unfiled_count: 0 })
        }
        return jsonResponse(makeDoc({ id: 'doc_m', source_type: 'bot_push', source_meta: { agent: '手机助手' } }))
      }),
    )

    const { wrapper } = await mountWorkbench('doc_m')
    await wrapper.find('[data-more-menu-trigger]').trigger('click')
    await flushPromises()
    expect(document.body.querySelector('[data-more-sheet]')).not.toBeNull()

    // Copy link preserves BASE_PATH/doc/<id>
    ;(document.body.querySelector('[data-more-sheet] [data-copy-link-btn]') as HTMLButtonElement).click()
    await flushPromises()
    expect(writeText).toHaveBeenCalledWith('https://docs.example.test/cowrite/doc/doc_m')

    // Reopen more -> open doc info sheet
    await wrapper.find('[data-more-menu-trigger]').trigger('click')
    await flushPromises()
    ;(document.body.querySelector('[data-mobile-info-btn]') as HTMLButtonElement).click()
    await flushPromises()
    const info = document.body.querySelector('[data-mobile-doc-info-sheet]')
    expect(info).not.toBeNull()
    expect(info?.textContent).toContain('手机助手')
    expect(info?.querySelector('[data-auto-tag-btn]')).not.toBeNull()
    wrapper.unmount()
  })
})

describe('CoRevisionPane readonly, CoHistory filter & final download, and CoTagInput IME', () => {
  it('shows resume hint and disables mutations in readonly CoRevisionPane while keeping view/copy', async () => {
    const ann = makeAnnotation({
      id: 'ann_p',
      status: 'proposed',
      proposal_text: '建议文字',
      quote_text: '原句',
    })
    const wrapper = mount(CoRevisionPane, {
      props: {
        doc: makeDoc({ status: 'finalized', latest_final_version: 2, annotations: [ann] }),
        diffs: [],
        busy: false,
        streaming: false,
        conflict: false,
        readonly: true,
        active: 'ann_p',
        hasSelection: true,
      },
    })
    expect(wrapper.find('[data-finalized-revision-hint]').exists()).toBe(true)
    expect(wrapper.find('[data-batch-accept]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-batch-reject]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('.co-rev-ctx-annotate').exists()).toBe(false)
    await wrapper.find('[data-pane-resume-btn]').trigger('click')
    expect(wrapper.emitted('resumeRevising')).toHaveLength(1)
    wrapper.unmount()
  })

  it('filters finalized versions, labels legacy retention, and links download only for finalized snapshots', async () => {
    window.__COWRITE_CONFIG__ = { basePath: '/cowrite' }
    const snaps: Snapshot[] = [
      makeSnapshot({ id: 's_fin12', version_no: 12, trigger: 'finalized', summary: '确认定稿' }),
      makeSnapshot({ id: 's_man11', version_no: 11, trigger: 'manual', summary: '手动保存快照' }),
      makeSnapshot({ id: 's_leg9', version_no: 9, trigger: 'finalized', summary: '旧版定稿留存' }),
    ]
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => jsonResponse({ items: snaps })),
    )
    const session = documentSession(makeDoc({ id: 'doc_h', status: 'finalized', latest_final_version: 12 }))
    const wrapper = mount(CoHistory, { props: { controller: session } })
    await flushPromises()

    // Finalized v12 selected by default -> download link present and uses subpath + snapshot_id
    const dl12 = document.body.querySelector('[data-history-download-final]') as HTMLAnchorElement | null
    expect(dl12).not.toBeNull()
    expect(dl12?.getAttribute('href')).toBe('/cowrite/api/docs/doc_h/finals/s_fin12/download?strip_marks=1')
    expect(document.body.textContent).toContain('定稿 · 旧版定稿留存')
    expect(document.body.textContent).toContain('快照 · 手动保存')

    // Selecting a manual snapshot hides final download link
    ;(document.body.querySelector('[data-history-item="s_man11"]') as HTMLButtonElement).click()
    await flushPromises()
    expect(document.body.querySelector('[data-history-download-final]')).toBeNull()

    // Filtering "仅定稿" shows only finalized rows and auto-selects v12
    ;(document.body.querySelector('[data-history-filter="finalized"]') as HTMLButtonElement).click()
    await flushPromises()
    const items = document.body.querySelectorAll('[data-history-item]')
    expect(items).toHaveLength(2)
    expect(document.body.querySelector('[data-history-download-final]')?.getAttribute('href')).toBe(
      '/cowrite/api/docs/doc_h/finals/s_fin12/download?strip_marks=1',
    )
    wrapper.unmount()
    session.dispose()
  })

  it('ignores Enter during IME composition in CoTagInput', async () => {
    const wrapper = mount(CoTagInput, { props: { modelValue: [] } })
    const input = wrapper.find('input')
    await input.setValue('中文')
    await input.trigger('keydown', { key: 'Enter', isComposing: true })
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
    await input.trigger('keydown', { key: 'Enter', isComposing: false })
    expect(wrapper.emitted('update:modelValue')).toEqual([[['中文']]])
    wrapper.unmount()
  })
})

describe('Finalized readonly guards for post-accept undo and history restore', () => {
  type WorkbenchVm = {
    controller: ReturnType<typeof documentSession>
    lastUndo: { snapshotId: string; annotationIds: string[]; label: string } | null
    undoLastAccept: () => Promise<void>
  }
  type HistoryVm = {
    openRestoreConfirm: () => void
    restore: () => Promise<void>
  }

  function makeProposedDoc(overrides: Partial<Doc> = {}): Doc {
    const ann = makeAnnotation({
      id: 'ann_1',
      status: 'proposed',
      quote_text: '原句',
      proposal_text: '改写句',
      start: 0,
      end: 2,
      anchor_valid: true,
    })
    return makeDoc({
      content_md: '原句和后续正文',
      base_content_md: '原句和后续正文',
      annotations: [ann],
      pending_count: 1,
      ...overrides,
    })
  }

  function installDocServer(options: {
    initialDoc: Doc
    onStatus?: (body: Record<string, unknown>, doc: Doc) => Response | Promise<Response>
    onSync?: (doc: Doc) => Response | Promise<Response>
    onRestore?: (url: string, body: Record<string, unknown>, doc: Doc) => Response | Promise<Response>
  }) {
    let serverDoc = structuredClone(options.initialDoc)
    const restoreCalls: Array<{ url: string; body: Record<string, unknown> }> = []
    const statusCalls: Array<Record<string, unknown>> = []

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method || 'GET'
      const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {}

      if (url.includes('/sync')) {
        if (options.onSync) return options.onSync(serverDoc)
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
      if (method === 'GET' && url.endsWith(`/api/docs/${serverDoc.id}`)) {
        return jsonResponse(serverDoc)
      }
      if (method === 'PATCH' && url.endsWith(`/api/docs/${serverDoc.id}`)) {
        serverDoc = {
          ...serverDoc,
          title: typeof body.title === 'string' ? body.title : serverDoc.title,
          content_md: typeof body.content_md === 'string' ? body.content_md : serverDoc.content_md,
          revision: serverDoc.revision + 1,
          content_revision: serverDoc.content_revision + 1,
          sync_version: serverDoc.sync_version + 1,
        }
        return jsonResponse(serverDoc)
      }
      if (method === 'PATCH' && url.includes('/annotations/')) {
        const annId = decodeURIComponent(url.split('/annotations/')[1] || '')
        serverDoc = {
          ...serverDoc,
          content_md: '改写句和后续正文',
          revision: serverDoc.revision + 1,
          content_revision: serverDoc.content_revision + 1,
          sync_version: serverDoc.sync_version + 1,
          pending_count: 0,
          undo_snapshot_id: 'snap_undo_1',
          annotations: serverDoc.annotations.map((item) =>
            item.id === annId ? { ...item, status: 'accepted', version: item.version + 1 } : item,
          ),
        }
        return jsonResponse(serverDoc)
      }
      if (method === 'POST' && url.includes('/snapshots/') && url.endsWith('/restore')) {
        restoreCalls.push({ url, body })
        if (options.onRestore) return options.onRestore(url, body, serverDoc)
        serverDoc = {
          ...serverDoc,
          content_md: '原句和后续正文',
          revision: serverDoc.revision + 1,
          content_revision: serverDoc.content_revision + 1,
          sync_version: serverDoc.sync_version + 1,
          pending_count: 1,
          undo_snapshot_id: null,
          annotations: serverDoc.annotations.map((item) => ({
            ...item,
            status: 'proposed',
            version: item.version + 1,
          })),
        }
        return jsonResponse(serverDoc)
      }
      if (method === 'PATCH' && url.endsWith(`/api/docs/${serverDoc.id}/status`)) {
        statusCalls.push(body)
        if (options.onStatus) {
          const resp = await options.onStatus(body, serverDoc)
          if (resp.ok) {
            const parsed = (await resp.clone().json()) as Partial<Doc>
            serverDoc = { ...serverDoc, ...parsed }
          }
          return resp
        }
        const nextStatus = body.status as Doc['status']
        serverDoc = {
          ...serverDoc,
          status: nextStatus,
          sync_version: serverDoc.sync_version + 1,
          latest_final_version: nextStatus === 'finalized' ? 2 : serverDoc.latest_final_version,
          snapshot_count: nextStatus === 'finalized' ? serverDoc.snapshot_count + 1 : serverDoc.snapshot_count,
        }
        return jsonResponse(serverDoc)
      }
      return jsonResponse({})
    })
    vi.stubGlobal('fetch', fetchMock)
    return {
      restoreCalls,
      statusCalls,
      getServerDoc: () => serverDoc,
      setServerDoc: (next: Doc) => {
        serverDoc = next
      },
    }
  }

  async function acceptFirstProposal(wrapper: ReturnType<typeof mount>) {
    const card = wrapper.find('[data-annotation-card="ann_1"]')
    if (!card.find('button.co-primary').exists()) {
      await card.find('.co-card-toggle').trigger('click')
      await flushPromises()
    }
    await card.find('button.co-primary').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-undo-banner]').exists()).toBe(true)
  }

  it('clears post-accept undo on direct finalize, blocks programmatic restore, and does not resurrect after reopen', async () => {
    const server = installDocServer({ initialDoc: makeProposedDoc() })
    const { wrapper } = await mountWorkbench()
    const vm = wrapper.vm as unknown as WorkbenchVm

    await acceptFirstProposal(wrapper)
    await wrapper.find('[data-finalize-btn]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-finalized-badge]').exists()).toBe(true)
    expect(wrapper.find('[data-undo-banner]').exists()).toBe(false)
    expect(vm.lastUndo).toBeNull()

    // Even if stale undo metadata were somehow present while finalized, handler must never call /restore
    vm.lastUndo = { snapshotId: 'snap_undo_1', annotationIds: ['ann_1'], label: '已采纳局部提案' }
    await flushPromises()
    expect(wrapper.find('[data-undo-banner]').exists()).toBe(false)
    await vm.undoLastAccept()
    await flushPromises()
    expect(server.restoreCalls).toHaveLength(0)

    // Reopen to revising must not resurrect stale undo banner
    vm.lastUndo = null
    await wrapper.find('[data-reopen-btn]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-finalize-btn]').exists()).toBe(true)
    expect(wrapper.find('[data-undo-banner]').exists()).toBe(false)
    expect(vm.lastUndo).toBeNull()
    expect(server.restoreCalls).toHaveLength(0)
    wrapper.unmount()
  })

  it('keeps undo when pending finalize is cancelled, clears it when confirmed, and never resurrects on reopen', async () => {
    const server = installDocServer({
      initialDoc: makeProposedDoc(),
      onStatus: (body, doc) => {
        if (body.status === 'finalized' && !body.confirm_pending) {
          return jsonResponse(
            {
              error: 'pending_review_items',
              message: '仍有未处理项',
              pending_count: 1,
              open_count: 1,
              proposed_count: 0,
              revision: doc.revision,
              content_revision: doc.content_revision,
              sync_version: doc.sync_version,
              latest_final_version: null,
            },
            409,
          )
        }
        const nextStatus = body.status as Doc['status']
        return jsonResponse({
          ...doc,
          status: nextStatus,
          sync_version: doc.sync_version + 1,
          latest_final_version: nextStatus === 'finalized' ? 2 : doc.latest_final_version,
        })
      },
    })
    const { wrapper } = await mountWorkbench()
    const vm = wrapper.vm as unknown as WorkbenchVm

    // Accept -> finalize hits 409 pending_review_items -> cancel -> undo stays valid and works
    await acceptFirstProposal(wrapper)
    await wrapper.find('[data-finalize-btn]').trigger('click')
    await flushPromises()
    expect(document.body.querySelector('[data-finalize-pending-modal]')).not.toBeNull()
    const cancelBtn = Array.from(document.body.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('返回处理'),
    )
    cancelBtn?.click()
    await flushPromises()

    expect(wrapper.find('[data-undo-banner]').exists()).toBe(true)
    await wrapper.find('[data-undo-step]').trigger('click')
    await flushPromises()
    expect(server.restoreCalls).toHaveLength(1)
    expect(wrapper.find('[data-undo-banner]').exists()).toBe(false)

    // Accept again -> finalize hits 409 -> confirm -> undo cleared, 0 extra restore calls, no resurrection on reopen
    await acceptFirstProposal(wrapper)
    await wrapper.find('[data-finalize-btn]').trigger('click')
    await flushPromises()
    ;(document.body.querySelector('[data-confirm-finalize-pending]') as HTMLButtonElement).click()
    await flushPromises()

    expect(wrapper.find('[data-finalized-badge]').exists()).toBe(true)
    expect(wrapper.find('[data-undo-banner]').exists()).toBe(false)
    expect(vm.lastUndo).toBeNull()
    await vm.undoLastAccept()
    await flushPromises()
    expect(server.restoreCalls).toHaveLength(1)

    await wrapper.find('[data-reopen-btn]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-undo-banner]').exists()).toBe(false)
    expect(vm.lastUndo).toBeNull()
    expect(server.restoreCalls).toHaveLength(1)
    wrapper.unmount()
  })

  it('retains valid undo when finalize request fails with server error', async () => {
    const server = installDocServer({
      initialDoc: makeProposedDoc(),
      onStatus: () => jsonResponse({ error: 'internal', message: '定稿失败' }, 500),
    })
    const { wrapper } = await mountWorkbench()

    await acceptFirstProposal(wrapper)
    await wrapper.find('[data-finalize-btn]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-finalized-badge]').exists()).toBe(false)
    expect(wrapper.find('[data-undo-banner]').exists()).toBe(true)
    expect(wrapper.find('[data-undo-step]').attributes('disabled')).toBeUndefined()

    await wrapper.find('[data-undo-step]').trigger('click')
    await flushPromises()
    expect(server.restoreCalls).toHaveLength(1)
    wrapper.unmount()
  })

  it('disables undo button and blocks undoLastAccept during in-flight finalize request', async () => {
    let resolveFinalize!: (resp: Response) => void
    const server = installDocServer({
      initialDoc: makeProposedDoc(),
      onStatus: () =>
        new Promise<Response>((resolve) => {
          resolveFinalize = resolve
        }),
    })
    const { wrapper } = await mountWorkbench()
    const vm = wrapper.vm as unknown as WorkbenchVm

    await acceptFirstProposal(wrapper)
    await wrapper.find('[data-finalize-btn]').trigger('click')
    await flushPromises()

    // Finalize is still in flight
    expect(wrapper.find('[data-undo-step]').attributes('disabled')).toBeDefined()
    await wrapper.find('[data-undo-step]').trigger('click')
    await vm.undoLastAccept()
    await flushPromises()
    expect(server.restoreCalls).toHaveLength(0)

    const cur = server.getServerDoc()
    resolveFinalize(
      jsonResponse({
        ...cur,
        status: 'finalized',
        sync_version: cur.sync_version + 1,
        latest_final_version: 2,
      }),
    )
    await flushPromises()

    expect(wrapper.find('[data-finalized-badge]').exists()).toBe(true)
    expect(wrapper.find('[data-undo-banner]').exists()).toBe(false)
    expect(vm.lastUndo).toBeNull()
    expect(server.restoreCalls).toHaveLength(0)
    wrapper.unmount()
  })

  it('clears pre-finalize undo on remote metadata finalize while preserving unsaved local edits', async () => {
    let remoteFinalized = false
    const server = installDocServer({
      initialDoc: makeProposedDoc(),
      onSync: (doc) => {
        if (!remoteFinalized) {
          return jsonResponse({
            changed: false,
            content_changed: false,
            meta_changed: false,
            revision: doc.revision,
            content_revision: doc.content_revision,
            sync_version: doc.sync_version,
            updated_at: doc.updated_at,
          })
        }
        return jsonResponse({
          changed: true,
          content_changed: false,
          meta_changed: true,
          revision: doc.revision,
          content_revision: doc.content_revision,
          sync_version: doc.sync_version + 1,
          updated_at: '2026-12-22T09:30:00+00:00',
          title: doc.title,
          status: 'finalized',
          folder_id: null,
          folder_path: null,
          tags: [],
          pending_count: 0,
          snapshot_count: doc.snapshot_count + 1,
          latest_final_version: 3,
          annotations: doc.annotations,
        })
      },
    })
    const { wrapper } = await mountWorkbench()
    const vm = wrapper.vm as unknown as WorkbenchVm

    await acceptFirstProposal(wrapper)
    vm.controller.edit({ md: '本地未保存草稿' })
    remoteFinalized = true

    await wrapper.find('[data-more-menu-trigger]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-manual-refresh]').trigger('click')
    await flushPromises()

    expect(vm.lastUndo).toBeNull()
    expect(wrapper.find('[data-undo-banner]').exists()).toBe(false)
    expect(vm.controller.state.md).toBe('本地未保存草稿')
    expect(wrapper.find('[data-remote-finalized-banner]').exists()).toBe(true)

    await vm.undoLastAccept()
    await flushPromises()
    expect(server.restoreCalls).toHaveLength(0)
    wrapper.unmount()
  })

  it('keeps valid undo when a stale finalized /sync arrives after local revising advanced sync_version', async () => {
    let syncCallCount = 0
    let resolveStaleSync!: (resp: Response) => void
    const server = installDocServer({
      initialDoc: makeProposedDoc({ content_revision: 1, sync_version: 1 }),
      onStatus: (body, doc) => {
        const nextStatus = body.status as Doc['status']
        return jsonResponse({
          ...doc,
          status: nextStatus,
          sync_version: 4,
          updated_at: '2026-12-22T09:40:00+00:00',
        })
      },
      onSync: (doc) => {
        syncCallCount += 1
        if (syncCallCount === 1) {
          return new Promise<Response>((resolve) => {
            resolveStaleSync = resolve
          })
        }
        return jsonResponse({
          changed: true,
          content_changed: false,
          meta_changed: true,
          revision: doc.revision,
          content_revision: doc.content_revision,
          sync_version: 5,
          updated_at: '2026-12-22T09:42:00+00:00',
          title: doc.title,
          status: 'finalized',
          folder_id: null,
          folder_path: null,
          tags: [],
          pending_count: 0,
          snapshot_count: doc.snapshot_count + 1,
          latest_final_version: 2,
          annotations: doc.annotations,
        })
      },
    })
    const { wrapper } = await mountWorkbench()
    const vm = wrapper.vm as unknown as WorkbenchVm

    await acceptFirstProposal(wrapper)
    expect(vm.controller.state.doc.content_revision).toBe(2)
    expect(vm.controller.state.doc.sync_version).toBe(2)

    // Trigger manual refresh whose /sync stays in flight while local revising advances sync_version to 4
    await wrapper.find('[data-more-menu-trigger]').trigger('click')
    await flushPromises()
    const refreshPromise = wrapper.find('[data-manual-refresh]').trigger('click')
    await flushPromises()
    expect(syncCallCount).toBe(1)

    await wrapper.find('[data-doc-status-trigger]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-doc-status-option="revising"]').trigger('click')
    await flushPromises()
    expect(vm.controller.state.doc.status).toBe('revising')
    expect(vm.controller.state.doc.sync_version).toBe(4)
    expect(vm.lastUndo?.snapshotId).toBe('snap_undo_1')

    // Stale finalized response arrives with same content_revision (2) and lower sync_version (3 < 4)
    const cur = server.getServerDoc()
    resolveStaleSync(
      jsonResponse({
        changed: true,
        content_changed: false,
        meta_changed: true,
        revision: cur.revision,
        content_revision: 2,
        sync_version: 3,
        updated_at: '2026-12-22T09:35:00+00:00',
        title: cur.title,
        status: 'finalized',
        folder_id: null,
        folder_path: null,
        tags: [],
        pending_count: 0,
        snapshot_count: cur.snapshot_count + 1,
        latest_final_version: 2,
        annotations: cur.annotations,
      }),
    )
    await refreshPromise
    await flushPromises()

    expect(vm.controller.state.doc.status).toBe('revising')
    expect(vm.controller.state.doc.sync_version).toBe(4)
    expect(vm.lastUndo?.snapshotId).toBe('snap_undo_1')
    expect(wrapper.find('[data-undo-banner]').exists()).toBe(true)
    expect(server.restoreCalls).toHaveLength(0)

    // A genuinely newer finalized /sync (sync_version 5 > 4) still clears lastUndo
    await wrapper.find('[data-more-menu-trigger]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-manual-refresh]').trigger('click')
    await flushPromises()
    expect(vm.controller.state.doc.status).toBe('finalized')
    expect(vm.controller.state.doc.sync_version).toBe(5)
    expect(vm.lastUndo).toBeNull()
    expect(wrapper.find('[data-undo-banner]').exists()).toBe(false)
    expect(server.restoreCalls).toHaveLength(0)
    wrapper.unmount()
  })

  it('blocks CoHistory restore (including open confirm modal) while finalized or finalizing, keeps preview/filter/download, and re-enables restore after resume revising', async () => {
    window.__COWRITE_CONFIG__ = { basePath: '/cowrite' }
    const snaps: Snapshot[] = [
      makeSnapshot({ id: 's_fin2', version_no: 2, trigger: 'finalized', summary: '确认定稿', content_md: '# 定稿正文' }),
      makeSnapshot({ id: 's_man1', version_no: 1, trigger: 'manual', summary: '手动保存', content_md: '# 草稿正文' }),
    ]
    const restoreCalls: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        const method = init?.method || 'GET'
        if (method === 'GET' && url.endsWith('/snapshots')) return jsonResponse({ items: snaps })
        if (method === 'POST' && url.includes('/snapshots/') && url.endsWith('/restore')) {
          restoreCalls.push(url)
          return jsonResponse(makeDoc({ id: 'doc_h', status: 'revising', latest_final_version: 2, revision: 2, content_revision: 2, sync_version: 3 }))
        }
        return jsonResponse({})
      }),
    )

    const session = documentSession(makeDoc({ id: 'doc_h', status: 'revising', latest_final_version: null, sync_version: 1 }))
    const wrapper = mount(CoHistory, { props: { controller: session } })
    await flushPromises()
    const vm = wrapper.vm as unknown as HistoryVm

    // Open confirm modal while revising
    ;(document.body.querySelector('[data-history-restore-btn]') as HTMLButtonElement).click()
    await flushPromises()
    expect(document.body.textContent).toContain('恢复历史版本？')

    // Remote metadata sync transitions current doc to finalized while confirm modal is open
    session.applyMetaSync({
      changed: true,
      content_changed: false,
      meta_changed: true,
      revision: 1,
      content_revision: 1,
      sync_version: 2,
      updated_at: '2026-12-22T09:45:00+00:00',
      title: session.state.doc.title,
      status: 'finalized',
      folder_id: null,
      folder_path: null,
      tags: [],
      pending_count: 0,
      snapshot_count: 2,
      latest_final_version: 2,
      annotations: [],
    })
    await flushPromises()

    // Confirm modal must close automatically, footer shows finalized hint, restore button disabled
    expect(document.body.textContent).not.toContain('恢复历史版本？')
    const hint = document.body.querySelector('[data-history-finalized-hint]')
    expect(hint).not.toBeNull()
    expect(hint?.textContent).toBe('继续修订后可恢复')
    expect((document.body.querySelector('[data-history-restore-btn]') as HTMLButtonElement).disabled).toBe(true)

    // Programmatic event paths must never fire /restore while finalized
    vm.openRestoreConfirm()
    await vm.restore()
    await flushPromises()
    expect(restoreCalls).toHaveLength(0)

    // Full preview, diff compare, filter, and download link remain active
    ;(document.body.querySelector('[data-history-view="diff"]') as HTMLButtonElement).click()
    await flushPromises()
    expect(document.body.querySelector('.co-history-legend')).not.toBeNull()
    ;(document.body.querySelector('[data-history-view="full"]') as HTMLButtonElement).click()
    ;(document.body.querySelector('[data-history-filter="finalized"]') as HTMLButtonElement).click()
    await flushPromises()
    const dl = document.body.querySelector('[data-history-download-final]') as HTMLAnchorElement | null
    expect(dl?.getAttribute('href')).toBe('/cowrite/api/docs/doc_h/finals/s_fin2/download?strip_marks=1')

    // Resume revising -> restoring a historical finalized snapshot is allowed with normal footer & confirm modal
    session.applyMetaSync({
      changed: true,
      content_changed: false,
      meta_changed: true,
      revision: 1,
      content_revision: 1,
      sync_version: 3,
      updated_at: '2026-12-22T09:50:00+00:00',
      title: session.state.doc.title,
      status: 'revising',
      folder_id: null,
      folder_path: null,
      tags: [],
      pending_count: 0,
      snapshot_count: 2,
      latest_final_version: 2,
      annotations: [],
    })
    await flushPromises()

    expect(document.body.querySelector('[data-history-finalized-hint]')).toBeNull()
    expect(document.body.querySelector('.co-hist-foot-note')?.textContent).toContain('恢复前自动备份当前版本')
    const restoreBtn = document.body.querySelector('[data-history-restore-btn]') as HTMLButtonElement
    expect(restoreBtn.disabled).toBe(false)

    // finalizeBusy prop also blocks restore on a revising doc
    await wrapper.setProps({ finalizeBusy: true })
    await flushPromises()
    expect(restoreBtn.disabled).toBe(true)
    vm.openRestoreConfirm()
    await vm.restore()
    await flushPromises()
    expect(restoreCalls).toHaveLength(0)

    await wrapper.setProps({ finalizeBusy: false })
    await flushPromises()
    expect(restoreBtn.disabled).toBe(false)
    restoreBtn.click()
    await flushPromises()
    expect(document.body.textContent).toContain('恢复历史版本？')
    const confirmBtn = document.body.querySelector('[data-history-restore-confirm]') as HTMLButtonElement
    confirmBtn.click()
    await flushPromises()
    expect(restoreCalls).toHaveLength(1)
    expect(restoreCalls[0]).toContain('/snapshots/s_fin2/restore')
    expect(wrapper.emitted('restored')).toHaveLength(1)

    wrapper.unmount()
    session.dispose()
  })
})
