<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { errorMessage, request } from '../api'
import { SourceIcon } from '../source'
import CoModal from './CoModal.vue'
import { loadModelCatalog, modelPurposes, type Connection, type ConnectionModel, type ModelCatalog } from './models'

type ConnectionForm = Pick<Connection, 'name' | 'base_url' | 'timeout_s' | 'include_stream_usage' | 'models'> &
  { id?: number; version?: number; api_key: string; clear_api_key: boolean }
type Cost = { kind: 'actual' | 'estimated'; currency: string; amount: string }
type UsageRow = {
  id: number; purpose: string; connection_name: string; configured_model: string; reported_model: string | null;
  one_time: boolean; started_at: string; status: string; input_tokens: number | null; output_tokens: number | null;
  billed_amount: string | null; billed_currency: string | null; estimated_amount: string | null; estimated_currency: string | null
}
type Usage = {
  items: UsageRow[]; next_before: number | null; costs: Cost[];
  totals: { calls: number; input_tokens: number | null; output_tokens: number | null; unknown_usage: number; unknown_cost: number };
  acceptance: { submitted: number; accepted: number };
}
const catalog = ref<ModelCatalog | null>(null)
const form = ref<ConnectionForm | null>(null)
const original = ref<Connection | null>(null)
const usage = ref<Usage | null>(null)
const details = ref(false)
const period = ref<'today' | 'week' | 'month'>('today')
const usagePurpose = ref('')
const usageModel = ref('')
const pending = ref(false), error = ref(''), message = ref(''), usageError = ref('')
const existingKey = computed(() => original.value?.api_key_configured && original.value.base_url === form.value?.base_url)
const emptyModel = (): ConnectionModel => ({ provider_model: '', label: '', currency: null, input_price: null, output_price: null })
let usageRequest = 0

async function refresh() { catalog.value = await loadModelCatalog() }
async function action(fn: () => Promise<void>) {
  pending.value = true; error.value = ''; message.value = ''
  try { await fn() } catch (cause) { error.value = errorMessage(cause) }
  finally { pending.value = false }
}
function edit(connection?: Connection) {
  original.value = connection || null
  error.value = ''; message.value = ''
  form.value = connection ? {
    id: connection.id, version: connection.version, name: connection.name, base_url: connection.base_url,
    timeout_s: connection.timeout_s, include_stream_usage: connection.include_stream_usage,
    models: connection.models.map(model => ({ ...model })), api_key: '', clear_api_key: false,
  } : { name: '', base_url: '', timeout_s: 90, include_stream_usage: false, models: [emptyModel()], api_key: '', clear_api_key: false }
}
function saveConnection() {
  const value = form.value
  if (!value) return
  void action(async () => {
    const { id, api_key, models, ...fields } = value
    await request('/api/settings/models/connections' + (id ? '/' + id : ''), {
      method: id ? 'PUT' : 'POST',
      body: { ...fields, api_key: api_key || null, models: models.map(({ provider_model, label, currency, input_price, output_price }) =>
        ({ provider_model, label, currency: currency || null, input_price: input_price || null, output_price: output_price || null })) },
    })
    form.value = null
    await refresh()
    message.value = '连接已保存'
  })
}
function saveDefaults() {
  void action(async () => {
    await request('/api/settings/models/defaults', { method: 'PUT', body: catalog.value?.defaults })
    message.value = '默认模型已保存'
  })
}
function testConnection(connection: Connection, model: ConnectionModel) {
  void action(async () => {
    const result = await request<{ ok: boolean }>(`/api/settings/models/connections/${connection.id}/test/${model.id}`, { method: 'POST' })
    await refresh()
    void loadUsage()
    if (!result.ok) throw new Error('连通测试失败，请检查接口地址、密钥与模型 ID')
    message.value = '连通测试成功'
  })
}
async function loadUsage(more = false) {
  const nonce = ++usageRequest
  usageError.value = ''
  const start = new Date(); start.setHours(0, 0, 0, 0)
  const end = new Date(start); end.setDate(end.getDate() + 1)
  if (period.value === 'week') start.setDate(start.getDate() - 6)
  if (period.value === 'month') start.setDate(1)
  const params = new URLSearchParams({ since: start.toISOString(), until: end.toISOString(), purpose: usagePurpose.value, model_id: usageModel.value })
  if (more && usage.value?.next_before) params.set('before', String(usage.value.next_before))
  try {
    const next = await request<Usage>('/api/settings/models/usage?' + params)
    if (nonce !== usageRequest || !next.totals) return
    usage.value = { ...next, items: more ? [...(usage.value?.items || []), ...next.items] : next.items }
  } catch (cause) {
    if (nonce === usageRequest) usageError.value = errorMessage(cause)
  }
}
const knownTokens = computed(() => {
  const totals = usage.value?.totals
  return totals && (totals.input_tokens !== null || totals.output_tokens !== null)
    ? ((totals.input_tokens ?? 0) + (totals.output_tokens ?? 0)).toLocaleString() : '未知'
})
function purposeLabel(purpose: string) {
  return modelPurposes.find(item => item.key === purpose)?.label || ({ test: '连通测试', reference: '通读参考' }[purpose as 'test' | 'reference']) || purpose
}
function stateLabel(status: string) {
  return ({ succeeded: '成功', failed: '失败', cancelled: '已取消', running: '进行中' } as Record<string,string>)[status] || status
}
function money(row: UsageRow) {
  if (row.billed_amount !== null) return `${row.billed_currency} ${row.billed_amount} 实际`
  if (row.estimated_amount !== null) return `${row.estimated_currency} ${row.estimated_amount} 估算`
  return '费用未知'
}
watch([period, usagePurpose, usageModel], () => { void loadUsage() })
onMounted(() => { void action(refresh); void loadUsage() })
</script>

<template>
  <section v-if="catalog" class="co-model-settings">
    <p v-if="error && !form" class="cw-alert" role="alert">{{error}}</p>
    <p v-if="message" class="cw-ok" role="status">{{message}}</p>
    <div class="co-model-heading">
      <h2>连接与模型</h2>
      <button type="button" class="co-button" @click="edit()"><SourceIcon name="wb-plus"/>添加连接</button>
    </div>
    <div v-if="catalog.connections.length" class="co-model-table">
      <article v-for="connection in catalog.connections" :key="connection.id" class="co-model-row">
        <div><strong>{{connection.name}}</strong><p class="co-muted">{{connection.configured?'已配置':'未配置'}} · {{connection.test_ok===null?'未测试':connection.test_ok?'已测试连通':'测试未通过'}}</p></div>
        <p>{{connection.models.map(model=>model.label).join('、') || '待添加模型'}}</p>
        <button type="button" class="co-text-button" @click="edit(connection)">编辑连接与模型</button>
      </article>
    </div>
    <form class="co-model-defaults" @submit.prevent="saveDefaults">
      <h2>默认模型</h2>
      <label v-for="purpose in modelPurposes" :key="purpose.key" class="co-model-row">
        <strong>{{purpose.label}}</strong><span class="co-muted">{{purpose.hint}}</span>
        <select v-model="catalog.defaults[purpose.key]" class="co-input">
          <option v-for="option in catalog.options" :key="option.id" :value="option.id">{{option.label}} · {{option.connection_name}}</option>
        </select>
      </label>
      <label class="co-model-toggle">
        <input v-model="catalog.defaults.suggest_organization" type="checkbox">
        <span><strong>完成后建议标签和分类</strong><small>起草时可取消。开启会多调用一次 AI，文件夹由你决定。</small></span>
      </label>
      <button type="submit" class="co-button co-primary" :disabled="pending">保存设置</button>
    </form>
    <div class="co-model-heading">
      <h2>用量与费用</h2>
      <button type="button" class="co-text-button" @click="details=true">查看明细 <SourceIcon name="wb-next"/></button>
    </div>
    <div v-if="usage" class="co-usage-totals">
      <div>调用次数<strong>{{usage.totals.calls}}</strong></div>
      <div>已知用量<strong>{{knownTokens}}</strong></div>
      <div>已知费用<strong v-if="!usage.costs.length">未知</strong><p v-for="cost in usage.costs" :key="cost.kind+cost.currency">{{cost.currency}} {{cost.amount}} {{cost.kind==='actual'?'实际':'估算'}}</p></div>
    </div>
    <p v-if="usage&&(usage.totals.unknown_usage||usage.totals.unknown_cost)" class="co-muted">
      {{usage.totals.unknown_usage}} 次用量不完整 · {{usage.totals.unknown_cost}} 次费用未知
    </p>
  </section>
  <p v-else-if="error" class="cw-alert" role="alert">{{error}}</p>
  <CoModal v-if="form" :title="form.id?'编辑连接与模型':'添加连接'" drawer @close="form=null">
    <form id="co-model-connection-form" class="co-form" @submit.prevent="saveConnection">
      <p v-if="error" class="co-alert" role="alert">{{error}}</p>
      <label>连接名称<input v-model="form.name" class="co-input" required maxlength="120"></label>
      <label>API Base URL<input v-model="form.base_url" class="co-input" type="url" required maxlength="300"></label>
      <label>API Key<input v-model="form.api_key" class="co-input" type="password" autocomplete="new-password" maxlength="500" :placeholder="existingKey?'已保存 · 留空保留':'输入此地址使用的密钥'"></label>
      <p v-if="original && !existingKey" class="co-muted">切换地址后需为新地址重新设置密钥。</p>
      <label v-if="existingKey" class="co-check-label"><input v-model="form.clear_api_key" type="checkbox">清除已保存密钥</label>
      <label>超时（秒）<input v-model.number="form.timeout_s" class="co-input" type="number" min="5" max="300" required></label>
      <label class="co-check-label"><input v-model="form.include_stream_usage" type="checkbox">向支持此功能的服务请求流式用量</label>
      <fieldset v-for="(model,index) in form.models" :key="index" class="co-model-fields">
        <legend>模型 {{index+1}}</legend>
        <label>模型 ID<input v-model="model.provider_model" class="co-input" required maxlength="120"></label>
        <label>显示名称<input v-model="model.label" class="co-input" required maxlength="120"></label>
        <div class="co-model-price-fields">
          <label>币种<input v-model="model.currency" class="co-input" maxlength="3" placeholder="CNY"></label>
          <label>每百万输入 tokens<input v-model="model.input_price" class="co-input" inputmode="decimal"></label>
          <label>每百万输出 tokens<input v-model="model.output_price" class="co-input" inputmode="decimal"></label>
        </div>
        <div class="co-model-heading">
          <button type="button" class="co-text-button" @click="form.models.splice(index,1)">移除模型</button>
          <button v-if="original?.configured && model.id" type="button" class="co-button" :disabled="pending" @click="testConnection(original,model)">测试已保存连接</button>
        </div>
      </fieldset>
      <button type="button" class="co-button" :disabled="form.models.length>=40" @click="form.models.push(emptyModel())">添加模型</button>
      <p v-if="message" class="cw-ok" role="status">{{message}}</p>
    </form>
    <template #footer><button type="button" class="co-button" @click="form=null">取消</button><button class="co-button co-primary" form="co-model-connection-form" type="submit" :disabled="pending">保存连接</button></template>
  </CoModal>
  <CoModal v-if="details" title="用量与费用" drawer @close="details=false;period='today';usagePurpose='';usageModel=''">
    <div class="co-tabs co-rev-tabs" role="tablist" aria-label="用量时间范围">
      <button v-for="[value,label] in [['today','今天'],['week','近 7 天'],['month','本月']] as const" :key="value" type="button" role="tab" :aria-selected="period===value" class="co-button co-rev-tab" :class="{'co-current':period===value}" @click="period=value">{{label}}</button>
    </div>
    <div class="co-rev-filter-inputs">
      <select v-model="usagePurpose" class="co-input" aria-label="按用途筛选"><option value="">所有用途</option><option v-for="p in modelPurposes" :key="p.key" :value="p.key">{{p.label}}</option><option value="reference">通读参考</option><option value="test">连通测试</option></select>
      <select v-model="usageModel" class="co-input" aria-label="按模型筛选"><option value="">所有模型</option><option v-for="m in catalog?.options" :key="m.id" :value="m.id">{{m.label}}</option></select>
    </div>
    <p v-if="usageError" class="co-alert" role="alert">{{usageError}}</p>
    <div v-if="usage">
      <p><strong>{{usage.totals.calls}} 次调用</strong> · 已知用量 {{knownTokens}}</p>
      <p v-for="cost in usage.costs" :key="cost.kind+cost.currency">{{cost.currency}} {{cost.amount}} · {{cost.kind==='actual'?'实际费用':'按配置单价估算'}}</p>
      <p class="co-muted">{{usage.totals.unknown_usage}} 次用量不完整 · {{usage.totals.unknown_cost}} 次费用未知</p>
      <p class="co-muted">内置 AI 提案曾采纳 {{usage.acceptance.accepted}} / 已提交 {{usage.acceptance.submitted}} 条，撤销仍保留采纳记录。</p>
      <h3>调用明细</h3>
      <article v-for="row in usage.items" :key="row.id" class="co-usage-item">
        <div class="co-model-heading"><strong>{{purposeLabel(row.purpose)}}<small v-if="row.one_time"> · 单次切换</small></strong><time>{{new Date(row.started_at).toLocaleString()}}</time></div>
        <p>{{row.reported_model || row.configured_model}} · {{row.connection_name}} · {{stateLabel(row.status)}}</p>
        <p class="co-muted">输入 {{row.input_tokens ?? '未知'}} · 输出 {{row.output_tokens ?? '未知'}} · {{money(row)}}</p>
      </article>
      <button v-if="usage.next_before" type="button" class="co-button" @click="loadUsage(true)">加载更早调用</button>
    </div>
  </CoModal>
</template>
