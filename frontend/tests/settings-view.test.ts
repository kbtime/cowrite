import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import { createRouter, createWebHistory } from 'vue-router'
import Settings from '../src/views/Settings.vue'
import CoModelSettings from '../src/workbench/CoModelSettings.vue'

vi.mock('../src/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../src/api')>()
  return {
    ...actual,
    request: vi.fn(async (url: string) => {
      if (url === '/api/settings/models') {
        return { connections: [], options: [], defaults: { draft:'legacy:fast', revise:'legacy:fast', organize:'legacy:fast' } }
      }
      if (url.startsWith('/api/settings/models/usage')) {
        return {
          items: [{
            id:1,purpose:'organize',connection_name:'Synthetic',configured_model:'legacy-strong-v2',
            reported_model:null,one_time:false,started_at:'2026-12-21T00:00:00Z',status:'succeeded',
            input_tokens:42,output_tokens:null,billed_amount:null,billed_currency:null,
            estimated_amount:null,estimated_currency:null,
          }],
          costs:[],next_before:null,acceptance:{submitted:0,accepted:0},
          totals:{calls:1,input_tokens:42,output_tokens:null,unknown_usage:1,unknown_cost:1},
        }
      }
      if (url === '/api/settings/llm') {
        return {
          configured: true,
          source: 'db',
          base_url: 'https://api.example.com/v1',
          api_key_configured: true,
          api_key_masked: '****4321',
          fast_model: 'gpt-4o-mini',
          strong_model: 'gpt-4o',
          timeout_s: 60,
        }
      }
      if (url.startsWith('/api/tokens')) {
        return {
          items: [
            {
              id: 1,
              name: '写作助手',
              agent_name: 'writer',
              token_prefix: 'cw_abcd123',
              scopes: ['docs:read', 'docs:write'],
              is_active: true,
              created_at: '2026-12-21T00:00:00+00:00',
              last_used_at: null,
              revoked_at: null,
            },
          ],
          total: 1,
          page: 1,
          page_size: 10,
          counts: { all: 1, active: 1, inactive: 0 },
        }
      }
      return {}
    }),
  }
})

describe('Settings view', () => {
  it('shows partial tokens and unknown cost explicitly in the summary and usage drawer', async () => {
    const wrapper = mount(CoModelSettings)
    try {
      await flushPromises()
      expect(wrapper.text()).toContain('1 次用量不完整')
      expect(wrapper.text()).toContain('已知费用未知')
      await wrapper.findAll('button').find(button=>button.text().includes('查看明细'))!.trigger('click')
      await flushPromises()
      const details = document.querySelector('[aria-label="用量与费用"]')?.textContent
      expect(details).toContain('输入 42')
      expect(details).toContain('输出 未知')
      expect(details).toContain('费用未知')
    } finally {
      wrapper.unmount()
    }
  })

  it('renders masked LLM key without echoing secret and displays token table in tab 2', async () => {
    const router = createRouter({
      history: createWebHistory(),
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
    expect(wrapper.text()).toContain('已配置')
    expect(wrapper.html()).toContain('****4321')
    expect(wrapper.find('input[type="password"]').element instanceof HTMLInputElement).toBe(true)
    expect((wrapper.find('input[type="password"]').element as HTMLInputElement).value).toBe('')

    await wrapper.find('[data-tab="tokens"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('写作助手')
    expect(wrapper.text()).toContain('cw_abcd123')
    expect(wrapper.text()).toContain('10 条/页')
  })
})
