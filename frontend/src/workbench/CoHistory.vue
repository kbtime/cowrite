<script setup lang="ts">
import {computed,onMounted,ref,watch} from 'vue'
import {errorMessage,request} from '../api'
import {SourceIcon} from '../source'
import CoDiff from './CoDiff.vue'
import CoModal from './CoModal.vue'
import CoReadDoc from './CoReadDoc.vue'
import {docPath,downloadFinalSnapshotUrl} from './api'
import {dateLabel,type Doc,type Snapshot} from './types'
import type {DocumentSession} from './session'

const props=defineProps<{controller:DocumentSession;finalizeBusy?:boolean}>()
const emit=defineEmits<{close:[];restored:[]}>()
const items=ref<Snapshot[]>([]),selected=ref<Snapshot|null>(null),loading=ref(true),error=ref(''),confirm=ref(false)
const filterMode=ref<'all'|'finalized'>('all')
const viewMode=ref<'full'|'diff'>('full')
const triggers:Record<string,string>={
 initial:'初稿',
 manual:'手动保存',
 before_accept:'采纳前',
 before_batch_accept:'批量采纳前',
 before_restore:'恢复前备份',
 baseline:'新基准版本',
 commit_baseline:'新基准版本',
}
const filteredItems=computed(()=>filterMode.value==='finalized'?items.value.filter(item=>item.trigger==='finalized'):items.value)
const currentMd=computed(()=>props.controller.state.md)
const currentTitle=computed(()=>props.controller.state.title)
const titleChanged=computed(()=>!!selected.value&&selected.value.title!==currentTitle.value)
const contentSame=computed(()=>!!selected.value&&selected.value.content_md===currentMd.value&&!titleChanged.value)
const isCurrentFinalized=computed(()=>props.controller.state.doc.status==='finalized')
const restoreBlocked=computed(()=>isCurrentFinalized.value||!!props.finalizeBusy)
const restoreDisabled=computed(()=>!selected.value||restoreBlocked.value||props.controller.state.busy||props.controller.state.conflict||props.controller.state.streaming)
watch(restoreBlocked,blocked=>{
 if(blocked)confirm.value=false
},{flush:'sync'})
function openRestoreConfirm() {
 if(restoreDisabled.value)return
 confirm.value=true
}

function itemLabel(item:Snapshot):string {
 if(item.trigger==='finalized'){
  const summary=(item.summary||'').trim()
  return summary&&summary!=='确认定稿'?`定稿 · ${summary}`:'定稿'
 }
 const label=triggers[item.trigger]||item.trigger
 return `快照 · ${label}`
}
function shortTime(iso:string):string {
 if(!iso)return ''
 const d=new Date(iso)
 if(Number.isNaN(d.getTime()))return dateLabel(iso)
 const now=new Date()
 const pad=(n:number)=>String(n).padStart(2,'0')
 const hm=`${pad(d.getHours())}:${pad(d.getMinutes())}`
 const todayStart=new Date(now.getFullYear(),now.getMonth(),now.getDate()).getTime()
 const targetStart=new Date(d.getFullYear(),d.getMonth(),d.getDate()).getTime()
 const diffDays=Math.round((todayStart-targetStart)/86400000)
 if(diffDays===0)return `今天 ${hm}`
 if(diffDays===1)return `昨天 ${hm}`
 if(d.getFullYear()===now.getFullYear())return `${pad(d.getMonth()+1)}-${pad(d.getDate())} ${hm}`
 return `${d.getFullYear()}-${pad(d.getMonth()+1)}-${pad(d.getDate())} ${hm}`
}
function setFilter(next:'all'|'finalized') {
 filterMode.value=next
 if(!selected.value||!filteredItems.value.some(item=>item.id===selected.value!.id)){
  selected.value=filteredItems.value[0]||null
 }
}
async function load() {
 loading.value=true;error.value=''
 try{
  const res=await request<{items:Snapshot[]}>(docPath(props.controller.state.doc.id)+'/snapshots')
  items.value=res.items
  if(!selected.value||!filteredItems.value.some(item=>item.id===selected.value!.id)){
   selected.value=filteredItems.value[0]||null
  }
 }catch(e){error.value=errorMessage(e)}
 finally{loading.value=false}
}
async function snapshot() {
 try{
  error.value=''
  await props.controller.mutation(doc=>request<Doc>(docPath(doc.id)+'/snapshots',{method:'POST',body:{revision:doc.revision,content_revision:doc.content_revision}}),{localErrors:true})
  await load()
 }catch(e){error.value=errorMessage(e)}
}
async function restore() {
 if(!selected.value||restoreDisabled.value){
  confirm.value=false
  return
 }
 try{
  error.value=''
  const id=selected.value.id
  await props.controller.mutation(doc=>{
   if(doc.status==='finalized'||props.finalizeBusy){
    throw new Error('当前已定稿，请先点击「继续修订」后再恢复历史版本')
   }
   return request<Doc>(docPath(doc.id)+'/snapshots/'+encodeURIComponent(id)+'/restore',{method:'POST',body:{revision:doc.revision,content_revision:doc.content_revision}})
  },{localErrors:true})
  confirm.value=false;emit('restored');await load()
 }catch(e){error.value=errorMessage(e)}
}
onMounted(load)
</script>
<template>
 <CoModal title="历史版本" drawer dialog-class="co-hist-dialog" @close="emit('close')">
  <div class="co-hist-scope">
   <div class="co-hist-tabs" role="tablist" aria-label="版本筛选">
    <button type="button" role="tab" class="co-wb-ink co-wb-tab" :aria-pressed="filterMode==='all'" :aria-selected="filterMode==='all'" data-history-filter="all" @click="setFilter('all')">全部</button>
    <button type="button" role="tab" class="co-wb-ink co-wb-tab" :aria-pressed="filterMode==='finalized'" :aria-selected="filterMode==='finalized'" data-history-filter="finalized" @click="setFilter('finalized')">仅定稿</button>
   </div>
   <button type="button" class="co-wb-ink co-hist-save" data-history-save-snapshot :disabled="controller.state.busy||controller.state.conflict||controller.state.streaming" @click="snapshot"><SourceIcon name="wb-plus"/><span>存一个版本</span></button>
  </div>
  <p v-if="error" class="co-alert" role="alert">{{error}}</p>
  <p v-if="loading" class="co-muted" role="status">正在加载版本…</p>
  <div v-else-if="!filteredItems.length" class="co-hist-empty" data-history-empty>{{filterMode==='finalized'?'暂无定稿版本':'暂无历史版本'}}</div>
  <div v-else class="co-hist-versions" role="list">
   <button
    v-for="item in filteredItems"
    :key="item.id"
    type="button"
    role="listitem"
    class="co-hist-item"
    :class="{'co-hist-fixed':item.trigger==='finalized','co-hist-selected':selected?.id===item.id}"
    :data-history-item="item.id"
    :data-history-trigger="item.trigger"
    @click="selected=item"
   >
    <SourceIcon :name="item.trigger==='finalized'?'wb-finalize':'wb-snapshot'"/>
    <b>v{{item.version_no}}</b>
    <span class="co-hist-label">{{itemLabel(item)}}</span>
    <time :title="dateLabel(item.created_at)">{{shortTime(item.created_at)}}</time>
   </button>
  </div>
  <div v-if="selected" class="co-hist-preview">
   <div class="co-hist-scope co-hist-preview-scope">
    <div class="co-hist-tabs" role="tablist" aria-label="历史版本视图">
     <button type="button" role="tab" class="co-wb-ink co-wb-tab" :aria-pressed="viewMode==='full'" :aria-selected="viewMode==='full'" data-history-view="full" @click="viewMode='full'">全文预览</button>
     <button type="button" role="tab" class="co-wb-ink co-wb-tab" :aria-pressed="viewMode==='diff'" :aria-selected="viewMode==='diff'" data-history-view="diff" @click="viewMode='diff'">对比当前</button>
    </div>
    <a
     v-if="selected.trigger==='finalized'"
     class="co-wb-ink co-hist-down"
     :href="downloadFinalSnapshotUrl(controller.state.doc.id,selected.id,true)"
     rel="noopener"
     download
     data-history-download-final
     :aria-label="'下载定稿 v'+selected.version_no+' 的 Markdown 文件'"
     :title="'下载定稿 v'+selected.version_no+' 的 Markdown 文件'"
    ><SourceIcon name="wb-download"/><span>下载 v{{selected.version_no}}</span></a>
   </div>
   <div v-if="viewMode==='full'" class="co-hist-excerpt">
    <strong class="co-hist-doc-title">{{selected.title}}</strong>
    <CoReadDoc :md="selected.content_md"/>
   </div>
   <div v-else class="co-hist-excerpt">
    <p v-if="contentSame" class="co-muted" data-history-same>该历史版本与当前正文内容一致，无差异。</p>
    <template v-else>
     <p class="co-muted co-history-legend">红色为 v{{selected.version_no}} 原有内容，绿色为当前正文改动</p>
     <div v-if="titleChanged" class="co-history-title-diff">
      <span class="co-muted">标题变化：</span>
      <CoDiff :collapse="false" :before="selected.title" :after="currentTitle"/>
     </div>
     <CoDiff :before="selected.content_md" :after="currentMd"/>
    </template>
   </div>
  </div>
  <template #footer>
   <span class="co-hist-foot-note" :data-history-finalized-hint="isCurrentFinalized?'':undefined">{{isCurrentFinalized?'当前已定稿，请先点击「继续修订」后再恢复':'恢复前自动备份当前版本'}}</span>
   <button type="button" class="co-button co-hist-restore-btn" data-history-restore-btn :disabled="restoreDisabled" @click="openRestoreConfirm">恢复到此版本</button>
  </template>
 </CoModal>
 <CoModal v-if="confirm" title="恢复历史版本？" @close="confirm=false"><p>将恢复 v{{selected?.version_no}} 的正文和标题，当前版本会先备份。批注锚点将由服务器重新校验。</p><p v-if="error" class="co-alert" role="alert">{{error}}</p><template #footer><button type="button" class="co-button" @click="confirm=false">取消</button><button type="button" class="co-button co-primary" data-history-restore-confirm :disabled="restoreDisabled" @click="restore">确认恢复</button></template></CoModal>
</template>
