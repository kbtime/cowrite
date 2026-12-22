<script setup lang="ts">
import {computed,onBeforeUnmount,ref,watch} from 'vue'
import {ApiError,errorMessage,request} from '../api'
import {SourceIcon} from '../source'
import CoTagInput from './CoTagInput.vue'
import CoReferencePreview from './CoReferencePreview.vue'
import type {ModelOption} from './models'
import {
  referencePurpose,referencePurposes,type Candidate,type ReadingPhase,type ReadingPlan,
  type ReadingState,type ReferencePurpose,
} from './references'
import type {Folder} from './types'

interface CandidatePage {items:Candidate[];next_before:string|null}
interface Scope {folder:string;tags:string[];match:'any'|'all';q:string}
type Selection=Candidate & {snapshot_id:string;purpose:ReferencePurpose}
const props=defineProps<{folders:Folder[];tags:string[];route?:ModelOption}>()
const emit=defineEmits<{state:[state:ReadingState];routeChanged:[]}>()
const expanded=ref(false),phase=ref<ReadingPhase>('select'),error=ref(''),loading=ref(false)
const folder=ref(''),tags=ref<string[]>([]),match=ref<'any'|'all'>('any'),q=ref('')
const rows=ref<Candidate[]>([]),next=ref<string|null>(null),selected=ref<Record<string,Selection>>({})
const excluded=ref<Record<string,Selection>>({}),wholeScope=ref<Scope|null>(null),scopeExcluded=ref<string[]>([])
const plan=ref<ReadingPlan|null>(null),confirmConflicts=ref(false)
const preview=ref<{docId:string;snapshotId:string}|null>(null)
const sources=computed(()=>Object.values(selected.value))
const finalized=computed(()=>rows.value.filter(row=>row.snapshot_id))
const noFinal=computed(()=>rows.value.filter(row=>!row.snapshot_id))
const parts=computed(()=>plan.value?.sources.reduce((sum,source)=>sum+source.parts,0)||0)
const completed=computed(()=>plan.value?.sources.reduce((sum,source)=>sum+source.completed,0)||0)
const completedSources=computed(()=>plan.value?.sources.filter(source=>source.completed===source.parts).length||0)
const hasConflicts=computed(()=>!!plan.value?.conflicts.length||!!plan.value?.review_conflict)
let listEpoch=0,readEpoch=0
let controller:AbortController|null=null
let stoppedRequest:Promise<unknown>|null=null
const issueLabels:Record<string,string>={
 reference_incomplete:'模型未确认读到完整段落', reference_changed:'定稿已变化，请返回重选',
 llm_incomplete:'模型响应被截断', llm_unavailable:'服务请求失败', model_route_changed:'接收服务已变化，请返回重选',
}
watch(()=>[phase.value,sources.value.length,plan.value?.id,hasConflicts.value,confirmConflicts.value],()=>{
 emit('state',{phase:phase.value,selected:sources.value.length,planId:plan.value?.id||null,
   canDraft:phase.value==='ready'&&(!hasConflicts.value||confirmConflicts.value),confirmConflicts:confirmConflicts.value})
},{immediate:true})
const currentScope=()=>({folder:folder.value,tags:[...tags.value],match:match.value,q:q.value})
function listParams(scope:Scope,after:string|null){
 const params=new URLSearchParams({folder:scope.folder,match:scope.match,q:scope.q})
 for(const tag of scope.tags)params.append('tag',tag)
 if(after)params.set('before',after)
 return params
}
async function loadCandidates(reset:boolean,all=false){
 const epoch=++listEpoch,scope=currentScope()
 let cursor=reset?null:next.value
 const found=new Map(reset?[]:rows.value.map(row=>[row.doc_id,row]))
 loading.value=true;error.value=''
 try{
  for(let page=0;page<100;page++){
   const result=await request<CandidatePage>('/api/references/candidates?'+listParams(scope,cursor))
   if(epoch!==listEpoch)return
   for(const row of result.items)found.set(row.doc_id,row)
   cursor=result.next_before
   if(!all||!cursor)break
  }
  if(epoch!==listEpoch)return
  rows.value=[...found.values()];next.value=cursor
  if(all){
   if(cursor)throw new Error('匹配范围过大，请缩小筛选后再查全。')
   const candidates=finalized.value.filter(row=>!excluded.value[row.doc_id])
   const count=new Set([...sources.value.map(row=>row.doc_id),...candidates.map(row=>row.doc_id)]).size
   if(count>100)throw new Error('一次最多通读 100 篇定稿，请缩小范围或逐篇选择。')
   for(const row of candidates)choose(row,true)
   wholeScope.value=scope
   scopeExcluded.value=finalized.value.filter(row=>!!excluded.value[row.doc_id]).map(row=>row.doc_id)
  }
 }catch(cause){if(epoch===listEpoch)error.value=errorMessage(cause)}
 finally{if(epoch===listEpoch)loading.value=false}
}
watch(()=>[expanded.value,folder.value,match.value,q.value,...tags.value],(_value,_old,cleanup)=>{
 listEpoch++
 wholeScope.value=null;scopeExcluded.value=[]
 if(!expanded.value)return
 const timer=setTimeout(()=>{void loadCandidates(true)},140)
 cleanup(()=>clearTimeout(timer))
})
watch(()=>props.route?.confirmation,(_value,prior)=>{
 if(prior&&plan.value)back()
})
function choose(row:Candidate,preserve=false){
 if(!row.snapshot_id)return
 const previous=selected.value[row.doc_id]||excluded.value[row.doc_id]
 if(!preserve&&Object.keys(selected.value).length>=100&&!selected.value[row.doc_id]){
  error.value='一次最多通读 100 篇定稿';return
 }
 selected.value[row.doc_id]={...row,snapshot_id:row.snapshot_id,purpose:previous?.purpose||'knowledge'}
 delete excluded.value[row.doc_id]
 scopeExcluded.value=scopeExcluded.value.filter(id=>id!==row.doc_id)
}
function exclude(row:Selection){
 excluded.value[row.doc_id]=row
 delete selected.value[row.doc_id]
 if(wholeScope.value&&!scopeExcluded.value.includes(row.doc_id))scopeExcluded.value.push(row.doc_id)
 if(phase.value!=='select')back()
}
function clear(){
 selected.value={};excluded.value={};wholeScope.value=null;scopeExcluded.value=[]
}
function cancelCurrent(){
 readEpoch++
 controller?.abort();controller=null
 if(plan.value){
  stoppedRequest=request('/api/references/'+encodeURIComponent(plan.value.id)+'/stop',{method:'POST'}).catch(()=>{})
 }
}
function back(){
 cancelCurrent()
 plan.value=null;phase.value='select';confirmConflicts.value=false
 error.value=''
 if(expanded.value)void loadCandidates(true)
}
async function stop(){
 cancelCurrent()
 phase.value='paused'
 await stoppedRequest
}
async function preflight(){
 const route=props.route
 if(loading.value||!route?.configured||!sources.value.length)return
 const turn=++readEpoch
 error.value='';loading.value=true
 try{
  const current=await request<ReadingPlan>('/api/references',{method:'POST',body:{
   model_id:route.id,model_confirmation:route.confirmation,
   whole_scope:wholeScope.value?{...wholeScope.value,excluded:scopeExcluded.value}:null,
   sources:sources.value.map(({doc_id,snapshot_id,purpose})=>({doc_id,snapshot_id,purpose})),
  }})
  if(turn===readEpoch){plan.value=current;phase.value='confirm'}
 }catch(cause){if(turn===readEpoch){
  error.value=errorMessage(cause)
  if(cause instanceof ApiError&&cause.code==='model_route_changed')emit('routeChanged')
 }}
 finally{if(turn===readEpoch)loading.value=false}
}
async function read(){
 const planId=plan.value?.id
 if(!planId||phase.value==='reading')return
 const turn=++readEpoch
 phase.value='reading';error.value=''
 await stoppedRequest
 if(turn!==readEpoch||plan.value?.id!==planId)return
 const abort=new AbortController()
 controller=abort
 try{
  // Each request advances one actual section. The server retains completed work for retries.
  for(let part=0;part<=parts.value;part++){
   const progress=await request<ReadingPlan>('/api/references/'+encodeURIComponent(planId)+'/next',{
    method:'POST',signal:abort.signal,
   })
   if(turn!==readEpoch)return
   plan.value=progress
   if(progress.state==='ready'){phase.value='ready';return}
   if(progress.errors.length||progress.review_error){phase.value='paused';return}
  }
  throw new Error('仍有未处理的资料，请核对后继续。')
 }catch(cause){
  if(turn===readEpoch){
   error.value=errorMessage(cause);phase.value='paused'
   if(cause instanceof ApiError&&cause.code==='model_route_changed')emit('routeChanged')
  }
 }finally{if(turn===readEpoch)controller=null}
}
function openOriginal(source:{doc_id:string;snapshot_id:string|null}){
 if(source.snapshot_id)preview.value={docId:source.doc_id,snapshotId:source.snapshot_id}
}
onBeforeUnmount(()=>{
 if(phase.value==='reading')cancelCurrent()
 else {readEpoch++;listEpoch++}
})
defineExpose({preflight,read,stop,back,loading})
</script>

<template>
 <section class="co-reference-panel">
  <template v-if="phase==='select'">
   <div class="co-model-heading">
    <h2>参考资料 <small class="co-muted">可选</small></h2>
    <button type="button" class="co-text-button" :aria-expanded="expanded" @click="expanded=!expanded">{{expanded?'收起':'选择参考资料'}}</button>
   </div>
   <template v-if="expanded">
    <p class="co-muted">每篇使用最近一次定稿。继续修订的内容不会纳入本次起草。</p>
    <div class="co-ref-filters">
     <div class="co-rev-filter-inputs">
      <select v-model="folder" class="co-input" aria-label="参考资料文件夹"><option value="">所有文件夹</option><option value="unfiled">未归档</option><option v-for="item in folders" :key="item.id" :value="item.id">{{item.path}}</option></select>
      <input v-model="q" type="search" class="co-input" placeholder="搜索文档名称" maxlength="200" aria-label="搜索参考资料">
     </div>
     <CoTagInput v-model="tags" :suggestions="props.tags" aria-label="参考资料标签"/>
     <div class="co-model-heading">
      <label>匹配标签 <select v-model="match" class="co-input"><option value="any">任一</option><option value="all">全部</option></select></label>
      <button type="button" class="co-button" :disabled="loading" @click="loadCandidates(true,true)">查全并选中匹配定稿</button>
     </div>
    </div>
    <p v-if="loading" class="co-muted" role="status">正在查询资料…</p>
    <div v-if="finalized.length" class="co-ref-table">
     <article v-for="row in finalized" :key="row.doc_id" class="co-ref-row">
      <label class="co-ref-check">
       <input type="checkbox" :checked="!!selected[row.doc_id]" @change="selected[row.doc_id]?exclude(selected[row.doc_id]!):choose(row)">
       <span><strong>{{row.title}}</strong><small class="co-muted">v{{row.version_no}} · {{new Date(row.finalized_at!).toLocaleString()}}</small><small v-if="row.tags.length" class="co-muted">{{row.tags.join('、')}}</small></span>
      </label>
      <button type="button" class="co-text-button" @click="openOriginal(row)">查看原文</button>
      <button v-if="selected[row.doc_id]&&selected[row.doc_id]?.snapshot_id!==row.snapshot_id" type="button" class="co-button" @click="choose(row,true)">改选最新定稿</button>
     </article>
    </div>
    <button v-if="next" type="button" class="co-button" :disabled="loading" @click="loadCandidates(false)">加载更多资料</button>
    <details v-if="noFinal.length" class="co-ref-no-final">
     <summary>尚无定稿（{{noFinal.length}} 篇，未纳入）</summary>
     <p v-for="row in noFinal" :key="row.doc_id">{{row.title}}</p>
    </details>
    <div v-if="sources.length||Object.keys(excluded).length" class="co-ref-selected">
     <div class="co-model-heading"><strong>已选 {{sources.length}} 篇 · 已排除 {{Object.keys(excluded).length}} 篇</strong><button type="button" class="co-text-button" @click="clear">清空选择</button></div>
     <article v-for="source in sources" :key="source.doc_id" class="co-ref-row">
      <strong>{{source.title}} · v{{source.version_no}}</strong>
      <select v-model="source.purpose" class="co-input" :aria-label="source.title+' 的用途'"><option v-for="purpose in referencePurposes" :key="purpose.value" :value="purpose.value">{{purpose.label}}</option></select>
      <button type="button" class="co-text-button" @click="exclude(source)">排除</button>
     </article>
     <article v-for="source in excluded" :key="source.doc_id" class="co-ref-row"><span>{{source.title}} · 已排除</span><button type="button" class="co-text-button" @click="choose(source)">恢复</button></article>
    </div>
   </template>
  </template>
  <template v-else-if="plan">
   <div class="co-model-heading">
    <strong>{{phase==='ready'?'通读完成':`已读完 ${completedSources} / ${plan.sources.length} 篇`}}</strong>
    <span class="co-muted">{{completed}} / {{parts}} 段</span>
   </div>
   <progress :value="completed" :max="parts||1" aria-label="通读进度"></progress>
   <template v-if="phase==='confirm'">
    <p>将向 {{props.route?.base_url}} 发送所选 {{plan.sources.length}} 篇定稿。使用 {{plan.model}}，预计 {{parts+(plan.sources.length>1?1:0)}} 次通读及核对调用，起草另计。</p>
    <p v-if="props.route?.currency" class="co-muted">每百万 tokens 单价 · 输入 {{props.route.input_price??'未知'}} · 输出 {{props.route.output_price??'未知'}}（{{props.route.currency}}）。额外费用按实际用量估算。</p>
    <p v-else class="co-muted">尚无本模型的单价，额外费用待服务返回实际用量和费用。</p>
   </template>
   <p v-else-if="phase==='reading'&&completed===parts" role="status">正在核对资料之间的矛盾…</p>
   <p v-else-if="phase==='paused'" class="co-muted">读完全部所选资料后才能起草。重试会续读未完成的部分。</p>
   <div class="co-ref-table">
    <article v-for="source in plan.sources" :key="source.position" class="co-ref-source">
     <div class="co-model-heading"><strong>{{source.title}} · v{{source.version_no}}</strong><span>{{source.completed}} / {{source.parts}} 段</span></div>
     <p class="co-muted">{{new Date(source.finalized_at).toLocaleString()}} 定稿 · {{referencePurpose(source.purpose)}}<span v-if="source.folder_path"> · {{source.folder_path}}</span></p>
     <p v-for="problem in plan.errors.filter(item=>item.source_position===source.position)" :key="problem.part" class="co-alert" role="alert">第 {{problem.part}} 段 · {{issueLabels[problem.error_code]||'通读未完成'}}</p>
     <div class="co-model-heading">
      <button type="button" class="co-text-button" @click="openOriginal(source)">查看原文</button>
      <button v-if="phase==='paused'" type="button" class="co-text-button" @click="selected[source.doc_id]&&exclude(selected[source.doc_id]!)">移出本次</button>
     </div>
    </article>
   </div>
   <p v-if="plan.review_error" class="co-alert" role="alert">{{issueLabels[plan.review_error]||'资料冲突核对未完成'}}</p>
   <div v-if="phase==='ready'&&hasConflicts" class="co-alert">
    <strong>参考资料有待核内容</strong>
    <p v-if="plan.review_conflict">{{plan.review_conflict}}</p>
    <p v-for="conflict in plan.conflicts" :key="`${conflict.source_position}-${conflict.part}`">{{plan.sources.find(s=>s.position===conflict.source_position)?.title}} · 段 {{conflict.part}} · {{conflict.conflict}}</p>
    <label class="co-check-label"><input v-model="confirmConflicts" type="checkbox">起草时标记这些待核内容</label>
   </div>
  </template>
  <p v-if="error" class="co-alert" role="alert">{{error}}</p>
 </section>
 <CoReferencePreview v-if="preview" :doc-id="preview.docId" :snapshot-id="preview.snapshotId" @close="preview=null"/>
</template>
