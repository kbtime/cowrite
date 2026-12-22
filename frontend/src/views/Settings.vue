<script setup lang="ts">
import CoModelSettings from '../workbench/CoModelSettings.vue'
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { errorMessage, request } from '../api'
import { refreshSession, sessionState } from '../auth'
import {
  agentAccessPrompt,
  cowriteApiEndpoint,
  posixRemoteInstallScript,
  windowsRemoteInstallScript,
} from '../workbench/cliGuide'
import { getMarkSemantics, resetMarkSemantics, updateMarkSemantics } from '../workbench/api'
import {
  cloneDefaultMarkSemantics,
  MAX_MARK_INSTRUCTION_LEN,
  MAX_MARK_LABEL_LEN,
} from '../workbench/markSemantics'
import type { MarkKey, MarkSemanticItem } from '../workbench/types'
import { getRuntimeConfig, publicBaseUrl } from '../runtimeConfig'
import AppIcon from '../components/AppIcon.vue'
import AppShell from '../components/AppShell.vue'
import CliGuideModal from '../components/CliGuideModal.vue'

interface LLMView {
  configured: boolean
  source: 'db' | 'env' | 'none'
  base_url: string
  api_key_configured: boolean
  api_key_masked: string
  fast_model: string
  strong_model: string
  timeout_s: number
}

interface AgentToken {
  id: number
  name: string
  agent_name: string
  token_prefix: string
  scopes: string[]
  is_active: boolean
  created_at: string
  last_used_at: string | null
  revoked_at: string | null
}

interface TokenListing {
  items: AgentToken[]
  total: number
  page: number
  page_size: number
  counts: { all: number; active: number; inactive: number }
}

const runtime = getRuntimeConfig()
const isLocalMode = computed(() => (sessionState.loaded ? sessionState.auth_mode : runtime.authMode) === 'local')
const activeTab = ref<'llm' | 'marks' | 'tokens'>('llm')
const base = computed(() => publicBaseUrl())
const endpoint = computed(() => cowriteApiEndpoint(base.value))

// --- Tab 1: LLM Settings ---
const llm = reactive({
  base_url: '',
  api_key: '',
  clear_api_key: false,
  fast_model: 'gpt-4o-mini',
  strong_model: 'gpt-4o',
  timeout_s: 90,
})
const llmState = ref<LLMView | null>(null)
const llmLoading = ref(true)
const llmBusy = ref(false)
const llmTesting = ref(false)
const llmMessage = ref('')
const llmError = ref('')
const llmTestResult = ref<{ ok: boolean; message: string; latency_ms: number; model: string } | null>(null)

async function loadLLM() {
  llmLoading.value = true
  llmError.value = ''
  try {
    const data = await request<LLMView>('/api/settings/llm')
    llmState.value = data
    llm.base_url = data.base_url
    llm.fast_model = data.fast_model
    llm.strong_model = data.strong_model
    llm.timeout_s = data.timeout_s
    llm.api_key = ''
    llm.clear_api_key = false
  } catch (e) {
    llmError.value = errorMessage(e)
  } finally {
    llmLoading.value = false
  }
}

async function saveLLM() {
  llmBusy.value = true
  llmError.value = ''
  llmMessage.value = ''
  llmTestResult.value = null
  try {
    const data = await request<LLMView>('/api/settings/llm', {
      method: 'PUT',
      body: {
        base_url: llm.base_url.trim(),
        api_key: llm.api_key.trim() || null,
        clear_api_key: llm.clear_api_key,
        fast_model: llm.fast_model.trim() || 'gpt-4o-mini',
        strong_model: llm.strong_model.trim() || llm.fast_model.trim() || 'gpt-4o',
        timeout_s: Number(llm.timeout_s) || 90,
      },
      localErrors: true,
    })
    llmState.value = data
    llm.api_key = ''
    llm.clear_api_key = false
    llmMessage.value = 'AI 模型配置已加密保存'
    await refreshSession(true)
  } catch (e) {
    llmError.value = errorMessage(e)
  } finally {
    llmBusy.value = false
  }
}

async function testLLM() {
  llmTesting.value = true
  llmError.value = ''
  llmTestResult.value = null
  try {
    llmTestResult.value = await request('/api/settings/llm/test', {
      method: 'POST',
      body: {
        base_url: llm.base_url.trim() || null,
        api_key: llm.api_key.trim() || null,
        model: llm.fast_model.trim() || null,
      },
      localErrors: true,
    })
  } catch (e) {
    llmError.value = errorMessage(e)
  } finally {
    llmTesting.value = false
  }
}

// --- Tab 2: Review Mark Semantics ---
const markIconByKey: Record<MarkKey, string> = {
  red: 'docs-swatch',
  yellow: 'docs-swatch',
  green: 'docs-swatch',
  bold: 'docs-bold',
  italic: 'docs-italic',
  underline: 'docs-underline',
  wavyUnderline: 'docs-wave',
  strike: 'docs-strike',
}
const markItems = ref<MarkSemanticItem[]>(cloneDefaultMarkSemantics())
const marksIsDefault = ref(true)
const marksLoading = ref(false)
const marksBusy = ref(false)
const marksResetting = ref(false)
const marksMessage = ref('')
const marksError = ref('')

function applyMarksResponse(data: { items?: MarkSemanticItem[]; is_default?: boolean } | null | undefined) {
  if (data && Array.isArray(data.items) && data.items.length > 0) {
    markItems.value = data.items.map((item) => ({ ...item }))
    marksIsDefault.value = Boolean(data.is_default)
  } else {
    markItems.value = cloneDefaultMarkSemantics()
    marksIsDefault.value = true
  }
}

async function loadMarks() {
  marksLoading.value = true
  marksError.value = ''
  try {
    const data = await getMarkSemantics()
    applyMarksResponse(data)
  } catch (e) {
    markItems.value = cloneDefaultMarkSemantics()
    marksIsDefault.value = true
    marksError.value = errorMessage(e)
  } finally {
    marksLoading.value = false
  }
}

async function saveMarks() {
  marksBusy.value = true
  marksError.value = ''
  marksMessage.value = ''
  try {
    const payload = markItems.value.map((item) => ({
      key: item.key,
      label: item.label.trim(),
      instruction: item.instruction.trim(),
    }))
    const data = await updateMarkSemantics(payload)
    applyMarksResponse(data)
    marksMessage.value = '审阅标记指令已保存，工作台浮条、内置 AI 与 CLI 将自动生效'
  } catch (e) {
    marksError.value = errorMessage(e)
  } finally {
    marksBusy.value = false
  }
}

async function resetMarks() {
  marksResetting.value = true
  marksError.value = ''
  marksMessage.value = ''
  try {
    const data = await resetMarkSemantics()
    applyMarksResponse(data)
    marksMessage.value = '已恢复默认审阅标记配置'
  } catch (e) {
    marksError.value = errorMessage(e)
  } finally {
    marksResetting.value = false
  }
}

// --- Tab 3: Agent Tokens ---
const tokenData = ref<TokenListing>({
  items: [],
  total: 0,
  page: 1,
  page_size: 10,
  counts: { all: 0, active: 0, inactive: 0 },
})
const tokenQuery = ref('')
const tokenStatus = ref<'all' | 'active' | 'inactive'>('all')
const tokenPageSize = ref<10 | 20 | 50>(10)
const tokenPage = ref(1)
const tokenLoading = ref(false)
const tokenError = ref('')
const showGuide = ref(false)

const showCreate = ref(false)
const createForm = reactive({
  name: '',
  agent_name: '',
  scopes: ['docs:read', 'docs:write'] as string[],
})
const createBusy = ref(false)
const createError = ref('')

const createdPlaintext = ref('')
const copiedKey = ref('')
const showScript = ref(false)
const scriptPlatform = ref<'posix' | 'windows'>('posix')

const scopeLabels: Record<string, string> = {
  'docs:read': '文档读取',
  'docs:write': '文档推稿与提案',
}

const totalPages = computed(() => Math.max(1, Math.ceil(tokenData.value.total / tokenPageSize.value)))
const promptText = computed(() => agentAccessPrompt(base.value))
const oneTimeScript = computed(() =>
  scriptPlatform.value === 'posix'
    ? posixRemoteInstallScript(base.value, createdPlaintext.value)
    : windowsRemoteInstallScript(base.value, createdPlaintext.value),
)

let searchTimer: ReturnType<typeof setTimeout> | undefined

async function loadTokens() {
  tokenLoading.value = true
  tokenError.value = ''
  try {
    const params = new URLSearchParams({
      q: tokenQuery.value.trim(),
      status: tokenStatus.value,
      page: String(tokenPage.value),
      page_size: String(tokenPageSize.value),
    })
    tokenData.value = await request<TokenListing>(`/api/tokens?${params}`)
  } catch (e) {
    tokenError.value = errorMessage(e)
  } finally {
    tokenLoading.value = false
  }
}

watch(tokenQuery, () => {
  clearTimeout(searchTimer)
  searchTimer = setTimeout(() => {
    tokenPage.value = 1
    void loadTokens()
  }, 220)
})

watch([tokenStatus, tokenPageSize], () => {
  tokenPage.value = 1
  void loadTokens()
})

watch(tokenPage, () => void loadTokens())

async function submitCreate() {
  if (!createForm.scopes.length) {
    createError.value = '请至少勾选一项权限'
    return
  }
  createBusy.value = true
  createError.value = ''
  try {
    const res = await request<{ token: AgentToken; plaintext: string }>('/api/tokens', {
      method: 'POST',
      body: {
        name: createForm.name.trim(),
        agent_name: createForm.agent_name.trim(),
        scopes: createForm.scopes,
      },
      localErrors: true,
    })
    createdPlaintext.value = res.plaintext
    showScript.value = false
    showCreate.value = false
    createForm.name = ''
    createForm.agent_name = ''
    createForm.scopes = ['docs:read', 'docs:write']
    tokenPage.value = 1
    await loadTokens()
  } catch (e) {
    createError.value = errorMessage(e)
  } finally {
    createBusy.value = false
  }
}

async function toggleToken(item: AgentToken) {
  tokenError.value = ''
  try {
    await request(`/api/tokens/${item.id}`, {
      method: 'PATCH',
      body: { is_active: !item.is_active },
    })
    await loadTokens()
  } catch (e) {
    tokenError.value = errorMessage(e)
  }
}

async function removeToken(item: AgentToken) {
  if (!confirm(`确认永久删除凭据「${item.name}」吗？删除后对应 Agent 将立即失效。`)) return
  tokenError.value = ''
  try {
    await request(`/api/tokens/${item.id}`, { method: 'DELETE' })
    await loadTokens()
  } catch (e) {
    tokenError.value = errorMessage(e)
  }
}

async function copy(key: string, text: string) {
  try {
    await navigator.clipboard.writeText(text)
    copiedKey.value = key
    setTimeout(() => {
      if (copiedKey.value === key) copiedKey.value = ''
    }, 1800)
  } catch {
    copiedKey.value = ''
  }
}

function formatDate(iso: string | null): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso.slice(0, 16)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

onMounted(() => {
  void loadLLM()
  void loadMarks()
  void loadTokens()
})
</script>

<template>
  <AppShell>
    <div class="cw-settings-wrap">
      <div class="cw-settings-head">
        <h1>系统设置</h1>
        <p class="cw-hint" style="margin:0">配置 OpenAI 兼容模型（API Key 经 Fernet 加密落库）、8 类审阅标记 AI 指令及外部 Agent 接入凭据。</p>
      </div>

      <div class="cw-tabs" role="tablist">
        <button
          type="button"
          role="tab"
          class="cw-tab"
          :class="{ active: activeTab === 'llm' }"
          :aria-selected="activeTab === 'llm'"
          data-tab="llm"
          @click="activeTab = 'llm'"
        >
          <AppIcon name="sliders" />AI 模型配置
        </button>
        <button
          type="button"
          role="tab"
          class="cw-tab"
          :class="{ active: activeTab === 'marks' }"
          :aria-selected="activeTab === 'marks'"
          data-tab="marks"
          @click="activeTab = 'marks'"
        >
          <AppIcon name="docs-pen" />审阅标记指令
        </button>
        <button
          type="button"
          role="tab"
          class="cw-tab"
          :class="{ active: activeTab === 'tokens' }"
          :aria-selected="activeTab === 'tokens'"
          data-tab="tokens"
          @click="activeTab = 'tokens'"
        >
          <AppIcon name="key" />Agent 接入与凭据
        </button>
      </div>

      <!-- Tab 1: AI 模型配置 -->
      <section v-if="activeTab === 'llm'" class="cw-card" data-panel="llm">
        <CoModelSettings/>
        <details class="co-model-legacy">
          <summary>兼容连接设置</summary>
        <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:14px">
          <div>
            <h2 style="margin:0;font-size:16px">OpenAI 兼容模型接口</h2>
            <p class="cw-hint" style="margin:4px 0 0">未配置时，手动写作、批注、红绿 Diff、外部 Agent CLI 与下载均完整可用。</p>
          </div>
          <span class="cw-badge" :class="llmState?.configured ? 'cw-badge-ok' : 'cw-badge-warn'">
            {{ llmState?.configured ? '已配置' : '未配置' }}
          </span>
        </div>

        <p v-if="llmLoading" class="cw-hint">加载中…</p>
        <form v-else class="cw-form" @submit.prevent="saveLLM">
          <p v-if="llmError" class="cw-alert" role="alert">{{ llmError }}</p>
          <p v-if="llmMessage" class="cw-ok" role="status">{{ llmMessage }}</p>
          <p v-if="llmTestResult" :class="llmTestResult.ok ? 'cw-ok' : 'cw-alert'" role="status">
            {{ llmTestResult.message }}（{{ llmTestResult.model }} · {{ llmTestResult.latency_ms }} ms）
          </p>

          <label class="cw-field">
            <span class="cw-label">API Base URL</span>
            <input v-model="llm.base_url" class="cw-input" placeholder="https://api.openai.com/v1" />
          </label>

          <div class="cw-field">
            <span class="cw-label">API Key（加密存储，永不回显明文）</span>
            <input
              v-model="llm.api_key"
              type="password"
              class="cw-input"
              autocomplete="new-password"
              :placeholder="llmState?.api_key_configured ? `已保存（${llmState.api_key_masked}），留空保留原密钥` : '请输入 API Key'"
            />
            <label v-if="llmState?.api_key_configured" style="display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--cw-muted);margin-top:4px">
              <input v-model="llm.clear_api_key" type="checkbox" />清除已保存的 API Key
            </label>
          </div>

          <div class="cw-grid-2">
            <label class="cw-field">
              <span class="cw-label">快模型（自动打标 / 快速修订）</span>
              <input v-model="llm.fast_model" class="cw-input" required placeholder="gpt-4o-mini" />
            </label>
            <label class="cw-field">
              <span class="cw-label">强模型（复杂深度修订）</span>
              <input v-model="llm.strong_model" class="cw-input" required placeholder="gpt-4o" />
            </label>
          </div>

          <label class="cw-field" style="max-width:220px">
            <span class="cw-label">超时秒数（5–300）</span>
            <input v-model.number="llm.timeout_s" type="number" min="5" max="300" class="cw-input" />
          </label>

          <div style="display:flex;gap:10px;flex-wrap:wrap;padding-top:4px">
            <button type="submit" class="cw-btn cw-btn-primary" :disabled="llmBusy">
              <AppIcon name="shield" />{{ llmBusy ? '保存中…' : '保存配置' }}
            </button>
            <button type="button" class="cw-btn" :disabled="llmTesting" @click="testLLM">
              <AppIcon name="refresh" />{{ llmTesting ? '测试中…' : '测试连通' }}
            </button>
          </div>
        </form>
        </details>
      </section>

      <!-- Tab 2: 审阅标记指令配置 -->
      <section v-else-if="activeTab === 'marks'" class="cw-card" data-panel="marks">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:14px">
          <div>
            <h2 style="margin:0;font-size:16px">审阅标记指令配置</h2>
            <p class="cw-hint" style="margin:4px 0 0">一处配置，工作台划词浮条、内置 AI 修订与外部 Agent CLI 自动同步生效。指令留空表示仅作视觉强调。</p>
          </div>
          <span class="cw-badge" :class="marksIsDefault ? 'cw-badge-off' : 'cw-badge-ok'" data-marks-status-badge>
            {{ marksIsDefault ? '默认配置' : '已自定义' }}
          </span>
        </div>

        <p v-if="marksLoading" class="cw-hint">加载审阅标记配置…</p>
        <form v-else class="cw-form" @submit.prevent="saveMarks">
          <p v-if="marksError" class="cw-alert" role="alert">{{ marksError }}</p>
          <p v-if="marksMessage" class="cw-ok" role="status" data-marks-feedback>{{ marksMessage }}</p>

          <div class="cw-mark-list">
            <div v-for="item in markItems" :key="item.key" class="cw-mark-row" :data-mark-row="item.key">
              <div class="cw-mark-preview">
                <span class="cw-mark-icon" aria-hidden="true">
                  <AppIcon :name="markIconByKey[item.key]" />
                </span>
                <span class="cw-mark-sample" :class="`cw-mark-sample-${item.key}`">
                  {{ item.label.trim() || item.default_label }}
                </span>
              </div>

              <label class="cw-field cw-mark-field">
                <span class="cw-label">短标签</span>
                <input
                  v-model="item.label"
                  class="cw-input"
                  required
                  :maxlength="MAX_MARK_LABEL_LEN"
                  :data-mark-label="item.key"
                  :aria-label="`${item.default_label}短标签`"
                  :placeholder="item.default_label"
                />
              </label>

              <label class="cw-field cw-mark-field">
                <span class="cw-mark-field-head">
                  <span class="cw-label">给 AI 的指令</span>
                  <span class="cw-mark-char-count">{{ item.instruction.length }}/{{ MAX_MARK_INSTRUCTION_LEN }}</span>
                </span>
                <input
                  v-model="item.instruction"
                  class="cw-input"
                  :maxlength="MAX_MARK_INSTRUCTION_LEN"
                  :data-mark-instruction="item.key"
                  :aria-label="`${item.default_label}AI 修订指令`"
                  placeholder="留空表示仅作视觉强调（例如：全面改写、再细化、直接删除）"
                />
              </label>
            </div>
          </div>

          <div style="display:flex;gap:10px;flex-wrap:wrap;padding-top:4px">
            <button type="submit" class="cw-btn cw-btn-primary" data-save-marks :disabled="marksBusy || marksResetting">
              <AppIcon name="check" />{{ marksBusy ? '保存中…' : '保存配置' }}
            </button>
            <button type="button" class="cw-btn" data-reset-marks :disabled="marksBusy || marksResetting" @click="resetMarks">
              <AppIcon name="refresh" />{{ marksResetting ? '恢复中…' : '恢复默认' }}
            </button>
          </div>
        </form>
      </section>

      <!-- Tab 3: Agent 接入与凭据 -->
      <section v-else class="cw-card" data-panel="tokens">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:14px">
          <div>
            <h2 style="margin:0;font-size:16px">Agent 接入与凭据</h2>
            <p class="cw-hint" style="margin:4px 0 0">API 入口：<code>{{ endpoint }}</code> · Token 前缀 <code>cw_</code>，数据库仅存 SHA-256 哈希。</p>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap">
            <button type="button" class="cw-btn" @click="showGuide = true">
              <AppIcon name="terminal" />CLI 接入说明
            </button>
            <button type="button" class="cw-btn cw-btn-primary" data-open-create-token @click="showCreate = true">
              <AppIcon name="plus" />签发 Token
            </button>
          </div>
        </div>

        <p v-if="isLocalMode" class="cw-ok" style="margin-bottom:12px" data-local-token-hint>
          当前为本机模式（127.0.0.1），本机 CLI 可免 Token 直连；如需限制权限或后续切至密码模式，也可在此签发 Token。
        </p>
        <p v-if="tokenError" class="cw-alert" role="alert" style="margin-bottom:12px">{{ tokenError }}</p>

        <div class="cw-token-toolbar">
          <div class="cw-token-filters">
            <input v-model="tokenQuery" type="search" class="cw-input" style="max-width:240px" placeholder="搜索名称、Agent 或前缀" aria-label="搜索凭据" />
            <select v-model="tokenStatus" class="cw-select" style="width:auto" aria-label="状态筛选">
              <option value="all">全部（{{ tokenData.counts.all }}）</option>
              <option value="active">启用中（{{ tokenData.counts.active }}）</option>
              <option value="inactive">已吊销（{{ tokenData.counts.inactive }}）</option>
            </select>
            <select v-model.number="tokenPageSize" class="cw-select" style="width:auto" aria-label="每页条数">
              <option :value="10">10 条/页</option>
              <option :value="20">20 条/页</option>
              <option :value="50">50 条/页</option>
            </select>
          </div>
        </div>

        <div v-if="tokenLoading" class="cw-hint">加载凭据列表…</div>
        <div v-else-if="!tokenData.items.length" class="cw-hint" style="padding:20px 0;text-align:center">
          暂无匹配的凭据，点击右上角「签发 Token」创建。
        </div>
        <div v-else class="cw-token-table-wrap">
          <table class="cw-token-table">
            <thead>
              <tr>
                <th>名称 / Agent</th>
                <th>前缀</th>
                <th>权限</th>
                <th>状态</th>
                <th>最近使用</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in tokenData.items" :key="item.id">
                <td>
                  <strong>{{ item.name }}</strong>
                  <div class="cw-hint">{{ item.agent_name }}</div>
                </td>
                <td><code>{{ item.token_prefix }}…</code></td>
                <td>
                  <div style="display:flex;gap:4px;flex-wrap:wrap">
                    <span v-for="sc in item.scopes" :key="sc" class="cw-badge">{{ scopeLabels[sc] || sc }}</span>
                  </div>
                </td>
                <td>
                  <span class="cw-badge" :class="item.is_active ? 'cw-badge-ok' : 'cw-badge-off'">
                    {{ item.is_active ? '启用中' : '已吊销' }}
                  </span>
                </td>
                <td class="cw-hint">{{ formatDate(item.last_used_at) }}</td>
                <td>
                  <div style="display:flex;gap:6px;flex-wrap:wrap">
                    <button type="button" class="cw-btn" style="min-height:34px;padding:4px 10px" @click="toggleToken(item)">
                      {{ item.is_active ? '吊销' : '恢复' }}
                    </button>
                    <button type="button" class="cw-btn cw-btn-danger" style="min-height:34px;padding:4px 10px" @click="removeToken(item)">
                      删除
                    </button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <div class="cw-token-pager">
          <span>共 {{ tokenData.total }} 条 · 第 {{ tokenData.page }} / {{ totalPages }} 页</span>
          <div style="display:flex;gap:8px">
            <button type="button" class="cw-btn" :disabled="tokenPage <= 1" @click="tokenPage -= 1">上一页</button>
            <button type="button" class="cw-btn" :disabled="tokenPage >= totalPages" @click="tokenPage += 1">下一页</button>
          </div>
        </div>
      </section>
    </div>

    <!-- 新建 Token 弹窗 -->
    <div v-if="showCreate" class="cw-modal-backdrop" role="dialog" aria-modal="true" aria-label="签发 Agent Token" @click.self="showCreate = false">
      <div class="cw-modal-panel" style="max-width:480px">
        <div class="cw-modal-head">
          <h2>签发 Agent Token</h2>
          <button type="button" class="cw-btn" @click="showCreate = false"><AppIcon name="x" />取消</button>
        </div>
        <form class="cw-form" @submit.prevent="submitCreate">
          <p v-if="createError" class="cw-alert" role="alert">{{ createError }}</p>
          <label class="cw-field">
            <span class="cw-label">凭据名称</span>
            <input v-model="createForm.name" class="cw-input" required placeholder="例如：写作助手" />
          </label>
          <label class="cw-field">
            <span class="cw-label">Agent 标识</span>
            <input v-model="createForm.agent_name" class="cw-input" required placeholder="例如：writer-agent" />
          </label>
          <div class="cw-field">
            <span class="cw-label">权限范围</span>
            <label style="display:flex;align-items:center;gap:8px;font-size:13px">
              <input v-model="createForm.scopes" type="checkbox" value="docs:read" />文档读取（<code>docs:read</code>）
            </label>
            <label style="display:flex;align-items:center;gap:8px;font-size:13px">
              <input v-model="createForm.scopes" type="checkbox" value="docs:write" />文档推稿与提案（<code>docs:write</code>）
            </label>
          </div>
          <div style="display:flex;justify-content:flex-end;gap:8px">
            <button type="button" class="cw-btn" @click="showCreate = false">取消</button>
            <button type="submit" class="cw-btn cw-btn-primary" :disabled="createBusy">{{ createBusy ? '创建中…' : '创建' }}</button>
          </div>
        </form>
      </div>
    </div>

    <!-- 创建成功弹窗（一次性明文 + 4 行极简 SSOT 自举 Prompt + 可展开落盘脚本） -->
    <div v-if="createdPlaintext" class="cw-modal-backdrop" role="dialog" aria-modal="true" aria-label="Token 创建成功">
      <div class="cw-modal-panel">
        <div class="cw-modal-head">
          <h2>Token 已签发（仅展示这一次）</h2>
          <button type="button" class="cw-btn" @click="createdPlaintext = ''"><AppIcon name="x" />关闭</button>
        </div>
        <div class="cw-form">
          <p class="cw-warn">请立即复制保存，关闭窗口后将无法再次查看明文。</p>
          <div style="display:flex;gap:8px;align-items:stretch;flex-wrap:wrap">
            <code class="cw-code" style="flex:1;min-width:200px">{{ createdPlaintext }}</code>
            <button type="button" class="cw-btn cw-btn-primary" @click="copy('plain', createdPlaintext)">
              <AppIcon :name="copiedKey === 'plain' ? 'check' : 'copy'" />{{ copiedKey === 'plain' ? '已复制' : '复制 Token' }}
            </button>
          </div>

          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-top:6px">
            <span class="cw-label">发给 Agent 的 4 行自举指令（不含明文 Token）</span>
            <button type="button" class="cw-btn" @click="copy('prompt', promptText)">
              <AppIcon :name="copiedKey === 'prompt' ? 'check' : 'copy'" />{{ copiedKey === 'prompt' ? '已复制' : '复制指令' }}
            </button>
          </div>
          <pre class="cw-code" data-created-agent-prompt>{{ promptText }}</pre>

          <div>
            <button type="button" class="cw-btn" @click="showScript = !showScript">
              <AppIcon name="terminal" />{{ showScript ? '收起本机 0600 落盘脚本' : '展开本机 0600 落盘脚本' }}
            </button>
          </div>
          <template v-if="showScript">
            <div style="display:flex;gap:8px">
              <button type="button" class="cw-btn" :class="{ 'cw-btn-primary': scriptPlatform === 'posix' }" @click="scriptPlatform = 'posix'">macOS / Linux</button>
              <button type="button" class="cw-btn" :class="{ 'cw-btn-primary': scriptPlatform === 'windows' }" @click="scriptPlatform = 'windows'">Windows PowerShell</button>
              <button type="button" class="cw-btn" style="margin-left:auto" @click="copy('script', oneTimeScript)">
                <AppIcon :name="copiedKey === 'script' ? 'check' : 'copy'" />{{ copiedKey === 'script' ? '已复制' : '复制脚本' }}
              </button>
            </div>
            <pre class="cw-code">{{ oneTimeScript }}</pre>
          </template>
        </div>
      </div>
    </div>

    <CliGuideModal v-if="showGuide" @close="showGuide = false" />
  </AppShell>
</template>
