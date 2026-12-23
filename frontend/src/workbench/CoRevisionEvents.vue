<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { errorMessage, request } from '../api'
import { SourceIcon } from '../source'
import { docPath } from './api'
import type { Annotation, Doc } from './types'

interface EventRow {
  id: number
  action: string
  actor_kind: string
  actor_label: string | null
  model: string | null
  model_source: string | null
  created_at: string
  content_before: number | null
  content_after: number
  item_count: number
}
interface Change {
  before_range: [number, number]
  after_range: [number, number]
  before: string
  after: string
}
interface EventItem {
  id: number
  annotation_id: string | null
  action: string
  contributes: boolean
  proposer_label: string | null
  proposer_kind: string | null
  proposed_at: string | null
  proposal_model: string | null
  proposal_model_source: string | null
  detail: {
    changes?: Change[]
    title?: { before: string; after: string } | string
    instruction?: string
    instruction_after?: string
    note?: string
    remaining?: boolean
    proposal_match_verified?: boolean
    handoff_assistant?: string
    handoff_submitted_at?: string | null
    handoff_declared_model?: string | null
  }
}
interface EventPage {
  items: EventRow[]
  item_count: number
  record_count: number
  next_before: number | null
  next_newer?: number | null
  complete_trace?: boolean | null
}
interface ItemPage {
  items: EventItem[]
  next_after: number | null
}
const props = defineProps<{
  doc: Doc
  active: boolean
  annotation: Annotation | null
  filters: { type: string; person: string; date: string; query: string }
  safeLocate: boolean
}>()
const emit = defineEmits<{
  back: []
  locate: [annotation: Annotation]
  locateRange: [start: number, end: number]
  paragraph: [annotation: Annotation]
}>()
const rows = ref<EventRow[]>([])
const next = ref<number | null>(null)
const counts = ref({ item_count: 0, record_count: 0 })
const completeTrace = ref<boolean | null>(null)
const loading = ref(false)
const error = ref('')
const expanded = ref<Record<number, boolean>>({})
const detail = ref<Record<number, ItemPage>>({})
const itemBusy = ref<Record<number, boolean>>({})
let generation = 0
let reloadAfterRequest = false
let lastSync = -1
const labels: Record<string, string> = {
  create: '初稿', propose: '提议', comment: '批注', comment_edit: '更新批注', comment_delete: '删除批注',
  accept: '已采纳', batch_accept: '批量采纳', partial_accept: '部分采纳', reject: '未采纳', batch_reject: '批量驳回',
  save: '已保存', manual_edit: '已手改', finalize: '已定稿', status: '状态更新', restore: '已恢复',
  undo: '已撤销', reopen: '重新待处理', snapshot: '保存快照', baseline: '确认新基准',
  handoff_decide: '交接验收',
}
const types: Record<string, string> = {
  manual: 'manual_edit', ai: 'propose,accept,batch_accept,partial_accept,reject,batch_reject,handoff_decide',
  comment: 'comment,comment_edit,comment_delete',
}
function historyPath() { return docPath(props.doc.id) + '/revision-events' }
function time(iso: string) {
  return new Date(iso).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
}
function day(iso: string) { return new Date(iso).toLocaleDateString('zh-CN') }
function actor(label: string | null, kind: string | null) {
  return kind === 'local_agent' ? '本机 Agent（身份未记录）' : label || '未记录'
}
const grouped = computed(() => {
  const groups: { day: string; rows: EventRow[] }[] = []
  for (const row of rows.value) {
    const key = day(row.created_at)
    if (groups.at(-1)?.day !== key) groups.push({ day: key, rows: [] })
    groups.at(-1)?.rows.push(row)
  }
  return groups
})
async function load(direction: 'initial' | 'older' | 'newer') {
  if (loading.value) {
    if (direction === 'newer') reloadAfterRequest = true
    return
  }
  const turn = generation
  const documentId = props.doc.id
  const syncVersion = props.doc.sync_version
  const params = new URLSearchParams()
  if (props.annotation) params.set('annotation_id', props.annotation.id)
  else {
    params.set('processed', 'true')
    const { type, person, date, query } = props.filters
    if (types[type]) params.set('action', types[type])
    if (person.trim()) params.set('actor', person.trim())
    if (query.trim()) params.set('q', query.trim())
    if (date) {
      const start = new Date(date + 'T00:00:00')
      const end = new Date(start)
      end.setDate(end.getDate() + 1)
      params.set('since', start.toISOString().replace('.000Z', '+00:00'))
      params.set('until', end.toISOString().replace('.000Z', '+00:00'))
    }
  }
  if (direction === 'older' && next.value !== null) params.set('before', String(next.value))
  if (direction === 'newer' && rows.value[0]) params.set('newer', String(rows.value[0].id))
  loading.value = true
  error.value = ''
  try {
    do {
      const page = await request<EventPage>(docPath(documentId) + '/revision-events?' + params)
      if (turn !== generation) return
      if (!Array.isArray(page.items)) throw new Error('无法读取修订记录，请刷新后重试')
      if (direction === 'newer' && params.has('newer')) {
        rows.value = [...page.items.slice().reverse(), ...rows.value]
      } else {
        rows.value = direction === 'older' ? [...rows.value, ...page.items] : page.items
        next.value = page.next_before
      }
      counts.value = page
      completeTrace.value = page.complete_trace ?? null
      if (!page.next_newer) break
      params.set('newer', String(page.next_newer))
    } while (props.active)
    if (direction !== 'older') lastSync = syncVersion
  } catch (cause) {
    if (turn === generation) error.value = errorMessage(cause)
  } finally {
    if (turn === generation) {
      loading.value = false
      if (reloadAfterRequest && props.active) {
        reloadAfterRequest = false
        void load('newer')
      }
    }
  }
}
const scope = computed(() => JSON.stringify([
  props.doc.id, props.annotation?.id, ...(!props.annotation ? Object.values(props.filters) : []),
]))
watch(scope, () => {
  generation++
  rows.value = []; next.value = null; expanded.value = {}; detail.value = {}; itemBusy.value = {}
  counts.value = { item_count: 0, record_count: 0 }; completeTrace.value = null
  loading.value = false; error.value = ''; reloadAfterRequest = false; lastSync = -1
}, { flush: 'sync' })
watch(
  () => [scope.value, props.doc.sync_version, props.active],
  (_value, _prior, cleanup) => {
    if (!props.active || props.doc.sync_version === lastSync) return
    const timer = setTimeout(() => { void load(lastSync < 0 ? 'initial' : 'newer') }, 120)
    cleanup(() => { clearTimeout(timer) })
  },
  { immediate: true },
)
async function open(row: EventRow, more = false) {
  if (!more) {
    expanded.value[row.id] = !expanded.value[row.id]
    if (!expanded.value[row.id] || detail.value[row.id]) return
  }
  itemBusy.value[row.id] = true
  const turn = generation
  error.value = ''
  try {
    const prior = detail.value[row.id]
    const page = await request<ItemPage>(historyPath() + '/' + row.id + (more ? '?after=' + prior?.next_after : ''))
    if (turn !== generation) return
    if (!Array.isArray(page.items)) throw new Error('无法读取这条修订记录，请重试')
    detail.value[row.id] = { ...page, items: more && prior ? [...prior.items, ...page.items] : page.items }
  } catch (cause) {
    if (turn !== generation) return
    error.value = errorMessage(cause)
    expanded.value[row.id] = false
  } finally {
    if (turn === generation) itemBusy.value[row.id] = false
  }
}
function original(annotation: Annotation) {
  return props.safeLocate && annotation.anchor_valid && annotation.kind !== 'full_doc'
}
function canLocate(row: EventRow, item: EventItem, change: Change) {
  if (!props.safeLocate || row.content_after !== props.doc.content_revision || !item.contributes ||
      row.action.startsWith('batch') || !change.after) return false
  const text = props.doc.content_md
  const first = text.indexOf(change.after)
  return first >= 0 && first === text.lastIndexOf(change.after) &&
    Array.from(text.slice(0, first)).length === change.after_range[0]
}
</script>

<template>
 <div class="co-rev-events">
  <div v-if="annotation" class="co-rev-history-summary">
    <div class="co-rev-history-line">
      <button class="co-button" type="button" @click="emit('back')"><SourceIcon name="wb-back"/>返回</button>
      <strong>这段的修改过程</strong>
    </div>
    <p v-if="annotation.quote_text && annotation.kind !== 'full_doc'">{{annotation.quote_text}}</p>
    <button class="co-text-button" type="button" :disabled="!original(annotation)" @click="emit('locate',annotation)">
      <SourceIcon name="docs-locate"/>定位原文
    </button>
    <p v-if="completeTrace===false" class="co-muted">部分版本无法确定是同一段，相关记录保留原版本范围。</p>
  </div>
  <p v-if="error" class="co-alert" role="alert">{{error}}</p>
  <p v-if="loading && !rows.length" class="co-muted" role="status">正在读取修订记录…</p>
  <p v-else-if="!rows.length" class="co-empty">暂无匹配记录。旧版缺少记录的操作无法确认改写人。</p>
  <p v-else class="co-muted">已记录 {{counts.item_count}} 项 · {{counts.record_count}} 条记录</p>
  <section v-for="group in grouped" :key="group.day" class="co-rev-history-day">
    <h3>{{group.day}}</h3>
    <article v-for="row in group.rows" :key="row.id" class="co-review-card" :class="{'co-card-expanded':expanded[row.id]}">
      <button type="button" class="co-card-toggle co-card-toggle-stacked" :aria-expanded="!!expanded[row.id]" @click="open(row)">
        <span class="co-card-head-row">
          <span class="co-status-pill" :class="{'co-status-accepted':row.action.includes('accept')}">{{labels[row.action] || row.action}}</span>
          <strong><template v-if="row.action==='handoff_decide'">验收人 · </template>{{actor(row.actor_label,row.actor_kind)}}</strong>
          <time :datetime="row.created_at" :aria-label="row.action==='handoff_decide'?'验收时间 '+day(row.created_at)+' '+time(row.created_at):undefined">{{time(row.created_at)}}</time>
          <SourceIcon :name="expanded[row.id]?'docs-down':'docs-right'" class="co-card-chevron"/>
        </span>
        <span class="co-card-summary">
          {{row.item_count > 1 ? `同一轮 · ${row.item_count} 项 · ` : ''}}
          {{row.content_before !== null ? `正文版本 ${row.content_before} → ${row.content_after}` : `初始版本 ${row.content_after}`}}
        </span>
      </button>
      <div v-if="expanded[row.id]" class="co-card-body">
        <p v-if="row.model" class="co-muted">{{row.model_source==='server'?'实际模型':'声明模型'}} · {{row.model}}</p>
        <p v-if="row.actor_kind==='agent_token'" class="co-muted">Agent 凭据代交</p>
        <div v-for="item in detail[row.id]?.items" :key="item.id" class="co-rev-event-item">
          <strong>{{labels[item.action] || item.action}}</strong>
          <span v-if="item.contributes" class="co-muted"> · 正文已变更</span>
          <p v-if="item.action==='reject'" class="co-muted">正文未变</p>
          <p v-if="item.detail.remaining" class="co-muted">仍有部分待确认</p>
          <p v-if="item.proposed_at" class="co-muted">
            {{day(item.proposed_at)}} {{time(item.proposed_at)}} · {{actor(item.proposer_label,item.proposer_kind)}}
            {{item.proposer_kind==='agent_token'?'代交':'提交提案'}}
          </p>
          <p v-else-if="row.action==='handoff_decide'" class="co-muted">
            回稿人 · {{item.detail.handoff_assistant||'未记录'}} ·
            <time v-if="item.detail.handoff_submitted_at" :datetime="item.detail.handoff_submitted_at">{{day(item.detail.handoff_submitted_at)}} {{time(item.detail.handoff_submitted_at)}}</time>
            <span v-else>回稿时间未记录</span>
            <span v-if="item.detail.handoff_declared_model"> · 声明模型 {{item.detail.handoff_declared_model}}</span>
          </p>
          <p v-else-if="['accept','reject','partial_accept'].includes(item.action)" class="co-muted">提案提交人未记录</p>
          <p v-if="item.proposal_model && item.detail.proposal_match_verified!==false" class="co-muted">
            {{item.proposal_model_source==='server'?'实际模型':'声明模型'}} · {{item.proposal_model}}
          </p>
          <p v-if="item.detail.proposal_match_verified===false" class="co-muted">提交内容与原提案的对应关系未确认</p>
          <p v-if="item.detail.instruction || item.detail.instruction_after || item.detail.note">
            {{item.detail.instruction || item.detail.instruction_after || item.detail.note}}
          </p>
          <template v-if="typeof item.detail.title==='object'">
            <p class="co-rev-before">原标题 · {{item.detail.title.before}}</p>
            <p class="co-rev-after">新标题 · {{item.detail.title.after}}</p>
          </template>
          <div v-for="(change,index) in item.detail.changes" :key="index" class="co-rev-event-diff">
            <p v-if="change.before" class="co-rev-before">原文 · {{change.before}}</p>
            <p v-if="change.after" class="co-rev-after">{{item.action==='propose'?'建议':'改后'}} · {{change.after}}</p>
            <button v-if="canLocate(row,item,change)" type="button" class="co-text-button" @click="emit('locateRange',...change.after_range)">
              <SourceIcon name="docs-locate"/>定位原文
            </button>
            <small v-else class="co-muted">原版本范围 {{change.before_range[0]}}–{{change.before_range[1]}}</small>
          </div>
          <template v-for="ann in props.doc.annotations.filter(a=>a.id===item.annotation_id)" :key="ann.id">
            <button v-if="!annotation" type="button" class="co-text-button" @click="emit('paragraph',ann)">这段的全部记录</button>
          </template>
        </div>
        <button v-if="detail[row.id]?.next_after || itemBusy[row.id]" type="button" class="co-button" :disabled="itemBusy[row.id]" @click="open(row,true)">更多项目</button>
      </div>
    </article>
  </section>
  <button v-if="next!==null" type="button" class="co-button" :disabled="loading" @click="load('older')">加载更早记录</button>
 </div>
</template>
