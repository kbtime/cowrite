import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { sessionState } from '../src/auth'
import AppShell from '../src/components/AppShell.vue'
import CoFolderRail from '../src/workbench/CoFolderRail.vue'
import { manualDiffs, undoDiff } from '../src/workbench/diff'
import { diffParagraphHunks } from '../src/workbench/hunks'
import { listQuery, listState, pageNumbers, validateUpload } from '../src/workbench/list'
import { createLivePoller } from '../src/workbench/liveSync'
import { stripReviewMarks } from '../src/workbench/markdownClean'

describe('workbench core helpers', () => {
  it('computes manual diffs and undo cleanly', () => {
    const diffs = manualDiffs('第一行保留\n旧文字结束', '第一行保留\n新文字结束')
    expect(diffs).toHaveLength(1)
    expect(diffs[0].before).toBe('旧')
    expect(diffs[0].after).toBe('新')
    expect(undoDiff('第一行保留\n新文字结束', diffs[0])).toBe('第一行保留\n旧文字结束')
  })

  it('builds partial acceptance hunks', () => {
    const segs = diffParagraphHunks('段落A原文\n\n段落B原文', '段落A改写\n\n段落B改写')
    const hunks = segs.filter((s) => s.kind === 'hunk')
    expect(hunks.length).toBeGreaterThanOrEqual(1)
  })

  it('strips review marks and validates uploads', () => {
    const dirty = '这是<span style="color:red">重点</span>和<mark>高亮</mark><u>下划线</u>**加粗**<!-- cowrite note -->'
    expect(stripReviewMarks(dirty)).toBe('这是重点和高亮下划线**加粗**')
    const validFile = new File(['hello'], 'note.md', { type: 'text/markdown' })
    expect(validateUpload(validFile)).toBe('')
    const badFile = new File(['x'], 'bad.exe')
    expect(validateUpload(badFile)).not.toBe('')
  })

  it('normalizes 3-state list query and pagination items', () => {
    const st = listState({ q: '方案', status: 'revising', page: '2', page_size: '50', folder_id: 'f1', tag: 'PRD' })
    expect(listQuery(st)).toMatchObject({ q: '方案', status: 'revising', page: '2', page_size: '50', folder_id: 'f1', tag: 'PRD' })
    const removed = listState({ status: 'exp' + 'orted' })
    expect(removed.status).toBe('')
    expect(pageNumbers(1, 3)).toContain(1)
  })

  it('runs live poller without overlapping ticks', async () => {
    vi.useFakeTimers()
    const poll = vi.fn().mockResolvedValue(undefined)
    const poller = createLivePoller({ poll, intervalMs: 4000, backoffMs: 10000 })
    poller.start()
    await vi.advanceTimersByTimeAsync(4100)
    expect(poll).toHaveBeenCalledTimes(1)
    poller.stop()
    vi.useRealTimers()
  })
})

describe('AppShell auth mode display', () => {
  it('shows local mode badge and hides logout button in local mode', async () => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: { template: '<div />' } },
        { path: '/settings', component: { template: '<div />' } },
      ],
    })
    await router.push('/')
    await router.isReady()

    sessionState.loaded = true
    sessionState.auth_mode = 'local'
    const localWrap = mount(AppShell, { global: { plugins: [router] } })
    expect(localWrap.find('[data-local-mode-badge]').exists()).toBe(true)
    expect(localWrap.text()).toContain('本机模式')
    expect(localWrap.text()).not.toContain('退出登录')
    localWrap.unmount()

    sessionState.auth_mode = 'password'
    const pwdWrap = mount(AppShell, { global: { plugins: [router] } })
    expect(pwdWrap.find('[data-local-mode-badge]').exists()).toBe(false)
    expect(pwdWrap.text()).toContain('退出登录')
    pwdWrap.unmount()
  })
})

describe('CoFolderRail tag folding & search', () => {
  it('shows up to 5 quick tags with a fixed picker trigger, no expand-all button, and searches in popover', async () => {
    const tags = Array.from({ length: 12 }, (_, i) => ({ name: `标签${i + 1}`, count: 20 - i }))
    const wrapper = mount(CoFolderRail, {
      attachTo: document.body,
      props: {
        folders: [{ id: 'f1', name: '方案', parent_id: null, path: '方案', doc_count: 2, created_at: '', updated_at: '' }],
        selectedFolderId: '',
        tags,
        selectedTag: '',
        totalCount: 10,
        unfiledCount: 8,
        collapsed: false,
      },
    })
    expect(wrapper.findAll('[data-tag-pill]')).toHaveLength(5)
    expect(wrapper.find('[data-tag-expand-toggle]').exists()).toBe(false)
    expect(wrapper.find('[data-tag-picker-trigger]').exists()).toBe(true)

    await wrapper.find('[data-tag-picker-trigger]').trigger('click')
    const search = document.body.querySelector<HTMLInputElement>('[data-tag-picker-search]')
    expect(search).not.toBeNull()
    search!.value = '标签11'
    search!.dispatchEvent(new Event('input'))
    await wrapper.vm.$nextTick()

    const options = document.body.querySelectorAll<HTMLButtonElement>('[data-tag-option]')
    expect(options).toHaveLength(1)
    expect(options[0].getAttribute('data-tag-option')).toBe('标签11')
    options[0].click()
    await wrapper.vm.$nextTick()
    expect(wrapper.emitted('toggleTag')?.[0]).toEqual(['标签11'])
    expect(document.body.querySelector('[data-tag-popover]')).toBeNull()
    wrapper.unmount()
  })
})
