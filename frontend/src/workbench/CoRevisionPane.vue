<script setup lang="ts">
import {computed,nextTick,reactive,ref,watch} from 'vue'
import {SourceIcon} from '../source'
import CoDiff from './CoDiff.vue'
import CoModal from './CoModal.vue'
import CoReadDoc from './CoReadDoc.vue'
import CoRevisionEvents from './CoRevisionEvents.vue'
import {buildPartialAccept,diffParagraphHunks,type DiffHunk,type DiffSegment} from './hunks'
import type {Annotation,Doc,Model} from './types'
import type {LocalDiff} from './diff'
import {findModel,routeFields,type ModelCatalog,type ModelChoice} from './models'
import {archivedEmptyHandoff,handoffEligible,handoffStatus,type HandoffRound} from './handoffs'

export type FullDocPlan={segments:DiffSegment[];hunks:DiffHunk[]}
const props=defineProps<{doc:Doc;modelCatalog?:ModelCatalog|null;diffs:LocalDiff[];busy:boolean;streaming:boolean;conflict:boolean;readonly?:boolean;locateBlocked?:boolean;active:string;compact?:boolean;hasSelection?:boolean;unreadIds?:ReadonlySet<string>;skippedHunksMap?:Record<string,Record<string,boolean>>;unselectedHunksMap?:Record<string,Record<string,boolean>>;fullDocPlansCache?:Map<string,FullDocPlan>;handoffs?:HandoffRound[];handoffBlocked?:boolean}>()
const emit=defineEmits<{
 locate:[annotation:Annotation];
 locateRange:[start:number,end:number];
 locateDiff:[diff:LocalDiff];
 undo:[diff:LocalDiff];
 baseline:[];
 save:[annotation:Annotation,instruction:string];
 revise:[ids:string[],model:Model,followUp?:string,instruction?:string,selected?:ModelChoice];
 polish:[instruction:string,model:Model,selected?:ModelChoice];
 remove:[annotation:Annotation];
 accept:[annotation:Annotation];
 partialAccept:[annotation:Annotation,partialText:string,remainingProposalText:string|null,label:string];
 reject:[annotation:Annotation];
 batch:[action:'accept'|'reject',reviewed:ReadonlyArray<{id:string;version:number}>];
 reanchor:[annotation:Annotation];
 copy:[text:string];
 handwrite:[annotation:Annotation];
 annotate:[];
 markRead:[annotationId:string];
 resumeRevising:[];
 handoff:[ids:string[]];
 openHandoff:[id:string];
}>()

const tab=ref<'pending'|'processed'>('pending'),model=ref<Model>('fast')
const modelId=ref('')
const polishOpen=ref(false),polishInstruction=ref('')
const availableModels=computed(()=>props.modelCatalog?.options.filter(option=>option.configured)||[])
const selectedModel=computed(()=>findModel(props.modelCatalog??null,'revise',modelId.value))
const filters=reactive({type:'',person:'',date:'',query:''})
const showFilters=ref(false),section=ref<Annotation|null>(null)
const scrollTop=ref(0)
const batchConfirm=ref<{action:'accept'|'reject';items:Annotation[];syncVersion:number}|null>(null)
const instructions=reactive<Record<string,string>>({}),followups=reactive<Record<string,string>>({}),followOpen=reactive<Record<string,boolean>>({}),previewOpen=reactive<Record<string,boolean>>({})
const expanded=reactive<Record<string,boolean>>({})
const localSkippedHunks=reactive<Record<string,Record<string,boolean>>>({})
const localUnselectedHunks=reactive<Record<string,Record<string,boolean>>>({})
const skippedHunks=computed(()=>props.skippedHunksMap??localSkippedHunks)
const unselectedHunks=computed(()=>props.unselectedHunksMap??localUnselectedHunks)
const expandedFolds=reactive<Record<string,boolean>>({})
const lastInstructions:Record<string,string>={}
const lastFullSignatures:Record<string,string>={}
let prevAnnotationState:Record<string,{status:string;proposal:string|null}>={}
let annotationsInitialized=false
const root=ref<HTMLElement|null>(null)
const diffKey=(id:string)=>'diff:'+id
const annKey=(id:string)=>'ann:'+id
const foldKey=(annId:string,segId:string)=>annId+':'+segId
const isUnread=(id:string)=>!!props.unreadIds?.has(id)

watch(()=>props.active,id=>{if(id)expanded[annKey(id)]=true},{immediate:true})
watch(()=>props.doc.id,()=>{
 section.value=null
 batchConfirm.value=null
},{flush:'sync'})
watch(()=>props.doc.annotations,items=>{
 const nextState:Record<string,{status:string;proposal:string|null}>={}
 for(const item of items){
  if(instructions[item.id]===undefined||instructions[item.id]===lastInstructions[item.id])instructions[item.id]=item.instruction
  lastInstructions[item.id]=item.instruction
  if(item.kind==='full_doc'){
   const sig=`${item.quote_text}\u0000${item.proposal_text??''}`
   if(lastFullSignatures[item.id]!==undefined&&lastFullSignatures[item.id]!==sig){
    delete skippedHunks.value[item.id]
    delete unselectedHunks.value[item.id]
    for(const key of Object.keys(expandedFolds)){
     if(key.startsWith(item.id+':'))delete expandedFolds[key]
    }
   }
   lastFullSignatures[item.id]=sig
  }
  const prev=prevAnnotationState[item.id]
  if(annotationsInitialized&&!isUnread(item.id)){
   if(!prev||(prev.status!=='proposed'&&item.status==='proposed')||(item.proposal_text&&item.proposal_text!==prev.proposal)){
    expanded[annKey(item.id)]=true
   }
  }
  nextState[item.id]={status:item.status,proposal:item.proposal_text}
 }
 prevAnnotationState=nextState
 annotationsInitialized=true
},{immediate:true,deep:true})

const pending=computed(()=>props.doc.annotations.filter(a=>a.status==='proposed'||(a.status==='open'&&a.kind!=='full_doc')))
function day(iso:string){return new Date(iso).toLocaleDateString('zh-CN')}
function actionTime(a:Annotation){return a.status==='proposed'?(a.proposed_at||a.updated_at):a.updated_at}
const filteredAnnotations=computed(()=>pending.value.filter(a=>{
 const isProposal=a.status==='proposed'
 const label=isProposal?a.proposer_label:a.commenter_label
 if(filters.type&&filters.type!==(isProposal?'ai':'comment'))return false
 if(filters.person&&!label?.toLocaleLowerCase().includes(filters.person.trim().toLocaleLowerCase()))return false
 if(filters.date&&day(actionTime(a))!==day(filters.date+'T00:00:00'))return false
 const query=filters.query.trim().toLocaleLowerCase()
 return !query||[a.instruction,a.quote_text,a.proposal_text,a.proposal_note].some(text=>text?.toLocaleLowerCase().includes(query))
}).sort((a,b)=>actionTime(b).localeCompare(actionTime(a))))
const open=computed(()=>filteredAnnotations.value.filter(item=>item.kind!=='full_doc'&&item.status==='open'&&item.anchor_valid&&item.instruction.trim()))
const proposedAny=computed(()=>filteredAnnotations.value.filter(item=>item.status==='proposed'))
const proposed=computed(()=>proposedAny.value.filter(item=>item.anchor_valid))
const annotations=computed(()=>filteredAnnotations.value)
const handoffSelection=ref<string[]>([])
const handoffAvailable=computed(()=>pending.value.filter(handoffEligible))
const handoffSelected=computed(()=>handoffSelection.value.filter(id=>handoffAvailable.value.some(item=>item.id===id)))
watch(()=>props.doc.id,()=>{handoffSelection.value=[]})
watch(handoffAvailable,()=>{handoffSelection.value=handoffSelected.value})
const locked=computed(()=>props.busy||props.streaming||props.conflict)
const editLocked=computed(()=>locked.value||!!props.readonly)
const locateBlocked=computed(()=>locked.value||!!props.locateBlocked)
const filtersActive=computed(()=>Object.values(filters).some(Boolean))
const archivedHandoffCount=computed(()=>(props.handoffs||[]).filter(archivedEmptyHandoff).length)
const shownHandoffs=computed(()=>{
 const visible=new Set(annotations.value.map(item=>item.id))
 return (props.handoffs||[]).filter(round=>
  (!filtersActive.value||round.packet.items.some(item=>visible.has(item.annotation_id)))&&
  (tab.value==='pending'
   ? !archivedEmptyHandoff(round)&&(!round.items.length||round.items.some(item=>!item.decision))
   : archivedEmptyHandoff(round)||round.items.some(item=>!!item.decision))
 )
})
function handoffFor(id:string){
 return shownHandoffs.value.find(round=>round.items.some(item=>item.annotation_id===id&&!item.decision))
}
const historicalAnnotations=computed(()=>props.doc.annotations.filter(a=>a.status==='accepted'||a.status==='rejected'))
const shownDiffs=computed(()=>tab.value==='processed'&&!section.value&&
 (filters.type===''||filters.type==='manual')&&!filters.person&&!filters.date
 ?props.diffs.filter(d=>!filters.query||(d.before+d.after).toLocaleLowerCase().includes(filters.query.trim().toLocaleLowerCase())):[])
const visibleKeys=computed(()=>{
 return tab.value==='processed'?shownDiffs.value.map(d=>diffKey(d.id)):annotations.value.map(a=>annKey(a.id))
})
const allExpanded=computed(()=>visibleKeys.value.length>0&&visibleKeys.value.every(k=>!!expanded[k]))
const kindLabels:Record<Annotation['kind'],string>={modify:'修改',delete:'删除',insert:'插入',full_doc:'全文建议'}
const statusLabels:Record<Annotation['status'],string>={open:'待改写',proposed:'待你确认',accepted:'已采纳',rejected:'未采纳'}
const hunkKindLabels:Record<DiffHunk['hunkKind'],string>={modify:'修改',insert:'新增',delete:'删除'}

const localFullDocPlansCache=new Map<string,FullDocPlan>()
const fullDocPlans=computed<Record<string,FullDocPlan>>(()=>{
 const cache=props.fullDocPlansCache??localFullDocPlansCache
 const activePrefixes=new Set<string>()
 const out:Record<string,FullDocPlan>={}
 for(const item of props.doc.annotations){
  if(item.kind==='full_doc'&&item.status==='proposed'){
   const prefix=item.id+'\u0000'
   activePrefixes.add(prefix)
   const cacheKey=`${item.id}\u0000${item.version}\u0000${item.quote_text}\u0000${item.proposal_text??''}`
   let plan=cache.get(cacheKey)
   if(!plan){
    const segments=diffParagraphHunks(item.quote_text,item.proposal_text||'')
    plan={segments,hunks:segments.filter((seg):seg is DiffHunk=>seg.kind==='hunk')}
    cache.set(cacheKey,plan)
   }
   out[item.id]=plan
  }
 }
 for(const key of Array.from(cache.keys())){
  const sep=key.indexOf('\u0000')
  const prefix=sep>=0?key.slice(0,sep+1):key
  if(!activePrefixes.has(prefix))cache.delete(key)
 }
 return out
})

function planFor(ann:Annotation):FullDocPlan{
 return fullDocPlans.value[ann.id]||{segments:[],hunks:[]}
}
function isSkipped(annId:string,hunkId:string){return !!skippedHunks.value[annId]?.[hunkId]}
function rawSkippedIdsFor(ann:Annotation):string[]{
 return Object.entries(skippedHunks.value[ann.id]||{}).filter(([,v])=>v).map(([k])=>k)
}
function rawUnselectedIdsFor(ann:Annotation):string[]{
 return Object.entries(unselectedHunks.value[ann.id]||{}).filter(([,v])=>v).map(([k])=>k)
}
function skippedSetFor(ann:Annotation):Set<string>{
 return new Set(rawSkippedIdsFor(ann))
}
function hasUnmappedSelection(ann:Annotation):boolean{
 const validIds=new Set(planFor(ann).hunks.map(h=>h.id))
 for(const id of rawSkippedIdsFor(ann))if(!validIds.has(id))return true
 for(const id of rawUnselectedIdsFor(ann))if(!validIds.has(id))return true
 return false
}
function resetHunkSelection(ann:Annotation){
 delete skippedHunks.value[ann.id]
 delete unselectedHunks.value[ann.id]
}
function isSelected(annId:string,hunkId:string){return !unselectedHunks.value[annId]?.[hunkId]}
function activeHunksFor(ann:Annotation){return planFor(ann).hunks.filter(h=>!isSkipped(ann.id,h.id))}
function skippedCountFor(ann:Annotation){return planFor(ann).hunks.filter(h=>isSkipped(ann.id,h.id)).length}
function selectedActiveHunksFor(ann:Annotation){return activeHunksFor(ann).filter(h=>isSelected(ann.id,h.id))}
function hasPartialSelection(ann:Annotation){
 return selectedActiveHunksFor(ann).length<activeHunksFor(ann).length
}
const hasAnyUnmappedSelection=computed(()=>proposed.value.some(ann=>ann.kind==='full_doc'&&hasUnmappedSelection(ann)))
const hasSkippedOrPartial=computed(()=>proposed.value.some(ann=>ann.kind==='full_doc'&&(hasUnmappedSelection(ann)||skippedCountFor(ann)>0||hasPartialSelection(ann))))
const singleFullDocProposed=computed(()=>proposed.value.length===1&&proposed.value[0]?.kind==='full_doc'?proposed.value[0]:null)
const batchStatusText=computed(()=>{
 if(!proposedAny.value.length)return '暂无待验收建议'
 if(!proposed.value.length)return '原文已变，无法采纳'
 return `本次可采纳 ${proposed.value.length} 条`
})
const batchAcceptDisabled=computed(()=>{
 if(editLocked.value||!proposed.value.length||hasAnyUnmappedSelection.value)return true
 if(!hasSkippedOrPartial.value)return false
 const only=singleFullDocProposed.value
 if(!only)return true
 return !only.anchor_valid||selectedActiveHunksFor(only).length===0
})
const batchAcceptTitle=computed(()=>{
 if(hasAnyUnmappedSelection.value){
  return '分段结果已变化，原跳过/取消勾选状态无法精确映射，请在对应卡片重置并重新确认'
 }
 if(hasSkippedOrPartial.value&&!singleFullDocProposed.value){
  return '存在已跳过或未勾选的全文段落，请在对应卡片内逐段采纳'
 }
 return ''
})
function onBatchAccept(){
 if(batchAcceptDisabled.value||hasAnyUnmappedSelection.value)return
 batchConfirm.value={action:'accept',items:[...proposed.value],syncVersion:props.doc.sync_version}
}
function submitBatch(){
 const selection=batchConfirm.value
 batchConfirm.value=null
 if(!selection||editLocked.value||selection.syncVersion!==props.doc.sync_version)return
 if(selection.action==='reject'){
  emit('batch','reject',selection.items)
  return
 }
 if(hasSkippedOrPartial.value&&singleFullDocProposed.value){
  const ann=singleFullDocProposed.value
  if(hasUnmappedSelection(ann))return
  if(hasPartialSelection(ann))applyCheckedHunks(ann)
  else acceptRemainingHunks(ann)
  return
 }
 emit('batch','accept',selection.items)
}

function toggleFold(annId:string,segId:string){
 const key=foldKey(annId,segId)
 expandedFolds[key]=!expandedFolds[key]
}
function toggleHunkSelect(annId:string,hunkId:string,checked:boolean){
 if(!unselectedHunks.value[annId])unselectedHunks.value[annId]={}
 if(checked)delete unselectedHunks.value[annId]![hunkId]
 else unselectedHunks.value[annId]![hunkId]=true
}
function unskipHunk(annId:string,hunkId:string){
 if(skippedHunks.value[annId])delete skippedHunks.value[annId]![hunkId]
}
function acceptSingleHunk(ann:Annotation,hunk:DiffHunk){
 if(editLocked.value||!ann.anchor_valid||hasUnmappedSelection(ann))return
 const plan=planFor(ann)
 const {partialText,remainingProposalText}=buildPartialAccept(
  ann.quote_text,
  plan.hunks,
  new Set([hunk.id]),
  skippedSetFor(ann),
 )
 emit('partialAccept',ann,partialText,remainingProposalText,'已采纳此段改动')
}
function skipHunk(ann:Annotation,hunk:DiffHunk){
 if(editLocked.value||hasUnmappedSelection(ann))return
 if(!skippedHunks.value[ann.id])skippedHunks.value[ann.id]={}
 skippedHunks.value[ann.id]![hunk.id]=true
 if(activeHunksFor(ann).length===0){
  if(ann.version>1)emit('partialAccept',ann,ann.quote_text,ann.quote_text,'已完成全文提案审阅')
  else emit('reject',ann)
 }
}
function applyCheckedHunks(ann:Annotation){
 if(editLocked.value||!ann.anchor_valid||hasUnmappedSelection(ann))return
 const plan=planFor(ann)
 const selectedIds=selectedActiveHunksFor(ann).map(x=>x.id)
 if(!selectedIds.length)return
 const {partialText,remainingProposalText}=buildPartialAccept(
  ann.quote_text,
  plan.hunks,
  new Set(selectedIds),
  skippedSetFor(ann),
 )
 emit('partialAccept',ann,partialText,remainingProposalText,`已应用所选 ${selectedIds.length} 处改动`)
}
function acceptRemainingHunks(ann:Annotation){
 if(editLocked.value||!ann.anchor_valid||hasUnmappedSelection(ann))return
 const plan=planFor(ann)
 if(skippedCountFor(ann)>0){
  const activeIds=new Set(activeHunksFor(ann).map(x=>x.id))
  const {partialText}=buildPartialAccept(ann.quote_text,plan.hunks,activeIds,skippedSetFor(ann))
  emit('partialAccept',ann,partialText,partialText,'已采纳保留的改动')
  return
 }
 emit('accept',ann)
}

function cleanSnippet(text:string){return text.replace(/(\*\*|__|~~|`)/g,'').replace(/\s+/g,' ').trim()}
function diffSummary(diff:LocalDiff){
 const before=cleanSnippet(diff.before),after=cleanSnippet(diff.after)
 if(before&&after)return before+' → '+after
 if(after)return '+ '+after
 if(before)return '- '+before
 return '格式调整'
}
function annotationSummary(item:Annotation){
 const quote=item.quote_text.trim().replace(/\s+/g,' '),inst=item.instruction.trim().replace(/\s+/g,' ')
 if(item.kind==='insert')return inst||'待插入内容'
 if(item.kind==='full_doc')return (item.proposal_note?.trim()||inst||'Bot 全文修改建议').replace(/\s+/g,' ')
 if(quote&&inst)return quote+' · '+inst
 return quote||inst||'待填写修改意见'
}
function proposalMetaLabel(item:Annotation):string {
 const isProposal=item.status==='proposed'
 const name=(isProposal?item.proposer_label:item.commenter_label)||'未记录'
 const action=isProposal?(item.proposer_kind==='agent_token'||item.proposer_kind==='local_agent'?'代交':'提交提案'):'批注'
 const time=new Date(actionTime(item)).toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit'})
 return `${name} ${action} · ${time}`
}
function toggleCard(key:string,annotationId?:string){
 const next=!expanded[key]
 expanded[key]=next
 if(next&&annotationId&&isUnread(annotationId))emit('markRead',annotationId)
}
function toggleAll(){const next=!allExpanded.value;for(const k of visibleKeys.value)expanded[k]=next}
function runRevision(ids:string[],followUp='',instruction?:string){
 if(editLocked.value||!ids.length||availableModels.value.length&&!selectedModel.value?.configured)return
 emit('revise',ids,model.value,followUp,instruction,routeFields(selectedModel.value))
 modelId.value='';model.value='fast'
}
function run(item:Annotation,followUp=''){runRevision([item.id],followUp,instructions[item.id])}
function startPolish(){
 if(editLocked.value||!polishInstruction.value.trim()||availableModels.value.length&&!selectedModel.value?.configured)return
 emit('polish',polishInstruction.value.trim(),model.value,routeFields(selectedModel.value))
 polishOpen.value=false;polishInstruction.value='';modelId.value='';model.value='fast'
}
async function revealFocus(event:FocusEvent) {
 await nextTick()
 const target=event.target as HTMLElement,cards=root.value?.querySelector<HTMLElement>('.co-revision-cards')
 if(!cards?.contains(target))return
 const r=target.getBoundingClientRect(),view=cards.getBoundingClientRect(),inset=5
 if(r.top<view.top+inset)cards.scrollTop+=r.top-view.top-inset
 else if(r.bottom>view.bottom-inset)cards.scrollTop+=r.bottom-view.bottom+inset
}
async function scroll(id:string) {
 tab.value='pending'
 Object.assign(filters,{type:'',person:'',date:'',query:''})
 section.value=null
 expanded[annKey(id)]=true
 if(isUnread(id))emit('markRead',id)
 await nextTick()
 const card=Array.from(root.value?.querySelectorAll<HTMLElement>('[data-annotation-card]')||[]).find(element=>element.dataset.annotationCard===id)
 card?.scrollIntoView?.({block:'nearest',behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'})
}
function showSection(annotation:Annotation){
 scrollTop.value=root.value?.querySelector('.co-revision-cards')?.scrollTop||0
 section.value=annotation
 void nextTick(()=>root.value?.querySelector('.co-revision-cards')?.scrollTo(0,0))
}
function closeSection(){
 section.value=null
 void nextTick(()=>root.value?.querySelector('.co-revision-cards')?.scrollTo(0,scrollTop.value))
}
defineExpose({scroll})
</script>
<template>
 <section ref="root" class="co-revision-pane" aria-label="修订记录" @focusin="revealFocus">
  <header v-show="!section" class="co-revision-head">
   <div class="co-rev-bar-top">
    <h2 v-if="!compact" class="co-rev-title">修订记录</h2>
    <button type="button" class="co-button co-rev-filter-toggle" :aria-expanded="showFilters" @click="showFilters=!showFilters">{{showFilters?"收起筛选":"筛选"}}</button>
   </div>
   <div class="co-tabs co-rev-tabs" role="tablist" aria-label="修订记录状态">
    <button type="button" role="tab" :aria-selected="tab==='pending'" class="co-button co-rev-tab" :class="{'co-current':tab==='pending'}" @click="tab='pending'">待处理 {{pending.length}}</button>
    <button type="button" role="tab" :aria-selected="tab==='processed'" class="co-button co-rev-tab" :class="{'co-current':tab==='processed'}" @click="tab='processed'">已处理 {{(doc.processed_count??0)+archivedHandoffCount}}</button>
   </div>
   <div class="co-rev-run-row">
     <label class="co-model-label"><span class="co-sr-only">修订模型</span>
      <select v-if="availableModels.length" v-model="modelId" class="co-input co-rev-model" :disabled="locked">
       <option value="">{{findModel(modelCatalog??null,'revise')?.label||'用途默认模型'}} · 默认</option>
       <option v-for="option in availableModels.filter(item=>item.id!==modelCatalog?.defaults.revise)" :key="option.id" :value="option.id">{{option.label}} · 仅本次</option>
      </select>
      <select v-else v-model="model" class="co-input co-rev-model" :disabled="locked"><option value="fast">快模型</option><option value="reasoning">强推理</option></select>
     </label>
     <button type="button" class="co-button co-primary co-rev-ai-btn" :disabled="editLocked||!open.length||tab!=='pending'||(availableModels.length>0&&!selectedModel?.configured)" @click="runRevision(open.map(item=>item.id))"><SourceIcon name="docs-ai"/>{{streaming?"正在修订…":'AI 执行修订（'+open.length+'）'}}</button>
   </div>
   <p v-if="selectedModel?.configured" class="co-muted co-model-destination">修订资料将发送到 {{selectedModel.base_url}}。</p>
   <button v-if="selectedModel?.configured" type="button" class="co-text-button co-rev-ctx-btn" :disabled="editLocked" @click="polishOpen=true">润色全文</button>
   <div v-if="readonly" class="co-rev-readonly-hint" data-finalized-revision-hint role="status">
    <span>当前已定稿，如需处理修订或修改正文请先继续修订</span>
    <button type="button" class="co-text-button co-rev-readonly-btn" data-pane-resume-btn :disabled="locked" @click="emit('resumeRevising')">继续修订</button>
   </div>
   <div v-if="diffs.length>0" class="co-rev-ctx-row co-rev-ctx-manual">
    <span class="co-muted">手改 {{diffs.length}} 处</span>
    <button type="button" class="co-text-button co-rev-ctx-btn" :disabled="editLocked" @click="emit('baseline')"><SourceIcon name="docs-save"/>{{compact?'确认新基准':'确认并存为新基准版本'}}</button>
   </div>

   <div class="co-rev-ctx-row co-batch-actions">
    <span class="co-muted">{{batchStatusText}}</span>
    <button type="button" class="co-text-button co-rev-ctx-btn" data-batch-accept :disabled="batchAcceptDisabled||tab!=='pending'" :title="batchAcceptTitle" @click="onBatchAccept">全部采纳</button>
    <button v-if="proposedAny.length>0" type="button" class="co-text-button co-rev-ctx-btn" data-batch-reject :disabled="editLocked||tab!=='pending'" @click="batchConfirm={action:'reject',items:[...proposedAny],syncVersion:doc.sync_version}">全部驳回</button>
   </div>
   <button v-if="hasSelection&&!readonly" type="button" class="co-button co-source-comment co-rev-ctx-annotate" :disabled="editLocked" @mousedown.prevent @click="emit('annotate')"><SourceIcon name="docs-comment"/>为当前选区添加批注</button>
  </header>
  <div class="co-revision-cards">
   <div v-if="showFilters&&!section" class="co-rev-filters">
    <input v-model="filters.query" class="co-input" type="search" maxlength="200" aria-label="搜索修订记录" placeholder="搜段落或改动内容">
    <div class="co-rev-filter-inputs">
     <input v-model="filters.person" class="co-input" maxlength="120" aria-label="按人筛选" placeholder="所有人">
     <input v-model="filters.date" class="co-input" type="date" aria-label="按日期筛选">
    </div>
    <strong>记录类型</strong>
    <div class="co-rev-filter-types">
     <button v-for="[value,label] in [['','全部'],['manual','手改'],['ai','AI 建议'],['comment','批注']]" :key="value" class="co-button" :aria-pressed="filters.type===value" type="button" @click="filters.type=value||''">{{label}}</button>
    </div>
    <div class="co-rev-history-line">
     <span v-if="tab==='pending'" class="co-muted">匹配 {{annotations.length}} 条待处理记录</span>
     <button type="button" class="co-text-button" @click="Object.assign(filters,{type:'',person:'',date:'',query:''})">清除筛选</button>
    </div>
   </div>
   <div v-if="!section&&tab==='pending'&&handoffAvailable.length&&!readonly" class="co-handoff-selection">
    <span>已选 {{handoffSelected.length}} / {{handoffAvailable.length}} 条批注</span>
    <div class="co-handoff-actions">
     <button v-if="handoffSelected.length" type="button" class="co-text-button" @click="handoffSelection=[]">清空</button>
     <button type="button" class="co-button" :disabled="editLocked||handoffBlocked||!handoffSelected.length" @click="emit('handoff',handoffSelected)"><SourceIcon name="docs-comment"/>交给 Agent</button>
    </div>
   </div>
   <article v-for="round in section?[]:shownHandoffs" :key="round.id" class="co-handoff-selection">
    <div><strong>{{handoffStatus(round)}}</strong><br><span class="co-muted">{{round.target.assistant}} · {{round.packet.items.length}} 条批注</span></div>
    <button class="co-button" type="button" @click="emit('openHandoff',round.id)">{{round.submitted_at?'查看本轮回稿':'交接详情'}}</button>
   </article>
   <CoRevisionEvents v-show="!section&&tab==='processed'" :doc="doc" :active="!section&&tab==='processed'" :annotation="null" :filters="filters" :safe-locate="!locateBlocked" @paragraph="showSection" @locate="emit('locate',$event)" @locate-range="(start,end)=>emit('locateRange',start,end)"/>
   <CoRevisionEvents v-if="section" :doc="doc" active :annotation="section" :filters="filters" :safe-locate="!locateBlocked" @back="closeSection" @locate="emit('locate',$event)" @locate-range="(start,end)=>emit('locateRange',start,end)"/>
   <template v-if="tab==='processed'&&!section">
    <details v-if="historicalAnnotations.some(a=>!a.has_revision_history)&&!filtersActive" class="co-review-card co-rev-legacy">
     <summary>旧版记录 · 改写人未记录</summary>
     <p v-for="a in historicalAnnotations.filter(a=>!a.has_revision_history)" :key="a.id">{{statusLabels[a.status]}} · {{annotationSummary(a)}}</p>
    </details>
    <p v-if="shownDiffs.length" class="co-muted">与基准的正文对比</p>
    <article v-for="diff in shownDiffs" :key="diff.id" class="co-review-card co-manual-card" :class="{'co-card-expanded':!!expanded[diffKey(diff.id)]}">
     <button type="button" class="co-card-toggle" :aria-expanded="!!expanded[diffKey(diff.id)]" @click="toggleCard(diffKey(diff.id))">
      <span class="co-tag co-tag-mine"><SourceIcon name="docs-pen"/>手改</span>
      <span class="co-card-meta">第 {{diff.paragraph}} 段</span>
      <span class="co-card-summary">{{diffSummary(diff)}}</span>
      <SourceIcon :name="expanded[diffKey(diff.id)]?'docs-down':'docs-right'" class="co-card-chevron"/>
     </button>
     <div v-if="expanded[diffKey(diff.id)]" class="co-card-body">
      <button type="button" class="co-locate-button" @click="emit('locateDiff',diff)"><span class="co-location-label"><SourceIcon name="docs-locate"/>第 {{diff.paragraph}} 段</span><CoDiff readable :before="diff.before" :after="diff.after"/></button>
      <div class="co-actions co-card-footer"><button type="button" class="co-text-button" :disabled="editLocked" @click="emit('undo',diff)"><SourceIcon name="docs-undo"/>撤销此改</button></div>
     </div>
    </article>
   </template>
   <template v-if="tab==='pending'&&!section">
    <div class="co-rev-history-line"><span class="co-muted">{{annotations.length}} 条待处理记录</span><button type="button" class="co-text-button" :disabled="!visibleKeys.length" @click="toggleAll">{{allExpanded?'全部收起':'全部展开'}}</button></div>
    <template v-for="(annotation,index) in annotations" :key="annotation.id">
    <h3 v-if="index===0||day(actionTime(annotation))!==day(actionTime(annotations[index-1]!))" class="co-rev-day-label">{{day(actionTime(annotation))}}</h3>
    <article :data-annotation-card="annotation.id" class="co-review-card" :class="{'co-selected-card':active===annotation.id||handoffSelected.includes(annotation.id),'co-insert-card':annotation.kind==='insert','co-stale':!annotation.anchor_valid,'co-card-expanded':!!expanded[annKey(annotation.id)],'co-card-unread':isUnread(annotation.id)}">
     <label v-if="handoffEligible(annotation)&&!readonly" class="co-handoff-option">
      <input v-model="handoffSelection" type="checkbox" :value="annotation.id" :disabled="editLocked" :aria-label="'选择交接 '+annotationSummary(annotation)">
      <span>选择交接</span>
     </label>
     <button v-if="handoffFor(annotation.id)" class="co-text-button co-handoff-annotation-link" type="button" @click="emit('openHandoff',handoffFor(annotation.id)!.id)">查看此批注的回稿</button>
     <button type="button" class="co-card-toggle co-card-toggle-stacked" :aria-expanded="!!expanded[annKey(annotation.id)]" @click="toggleCard(annKey(annotation.id),annotation.id)">
      <span class="co-card-head-row">
       <span class="co-tag" :class="{'co-tag-insert':annotation.kind==='insert'}"><SourceIcon :name="annotation.kind==='insert'?'docs-insert':'docs-comment'"/>{{kindLabels[annotation.kind]}}</span>
       <span class="co-status-pill" :class="'co-status-'+annotation.status">{{!annotation.anchor_valid?'待重新定位':statusLabels[annotation.status]}}</span>
       <span v-if="isUnread(annotation.id)" class="co-unread-badge" data-unread-badge>新推送</span>
       <span v-if="proposalMetaLabel(annotation)" class="co-card-origin" data-card-origin>{{proposalMetaLabel(annotation)}}</span>
       <SourceIcon :name="expanded[annKey(annotation.id)]?'docs-down':'docs-right'" class="co-card-chevron"/>
      </span>
      <span class="co-card-summary">{{annotationSummary(annotation)}}</span>
     </button>
     <div v-if="expanded[annKey(annotation.id)]" class="co-card-body">
      <p v-if="!annotation.anchor_valid" class="co-stale-label"><SourceIcon name="docs-warning"/>锚点已变动 · 仅供参考</p>
      <button v-if="annotation.quote_text&&annotation.kind!=='full_doc'" type="button" class="co-locate-button co-quote" :disabled="locateBlocked||!annotation.anchor_valid" @click="emit('locate',annotation)"><SourceIcon name="docs-locate"/>{{annotation.quote_text}}</button>
      <button v-else-if="annotation.kind==='insert'" type="button" class="co-text-button" :disabled="locateBlocked||!annotation.anchor_valid" @click="emit('locate',annotation)"><SourceIcon name="docs-locate"/>定位插入点</button>
       <button type="button" class="co-text-button" @click="showSection(annotation)"><SourceIcon name="wb-history"/>这段的全部记录</button>
      <p v-if="annotation.proposal_origin_verified===false" class="co-muted">余项与原提案的对应关系未确认</p>
      <p v-else-if="annotation.recorded_model" class="co-muted">{{annotation.recorded_model_source==='server'?'实际模型':'声明模型'}} · {{annotation.recorded_model}}</p>
      <template v-if="annotation.status==='open'||annotation.status==='proposed'">
       <label class="co-card-label">修改意见<textarea v-model="instructions[annotation.id]" class="co-input" rows="3" :readonly="readonly" :disabled="locked" :aria-label="'修改意见 '+annotation.id"></textarea></label>
       <div v-if="annotation.status==='proposed'" class="co-proposal">
        <template v-if="annotation.kind==='full_doc'">
         <p v-if="planFor(annotation).hunks.length>=2" class="co-hunk-summary">
          共 {{activeHunksFor(annotation).length}} 处改动<span v-if="skippedCountFor(annotation)>0"> · 已跳过 {{skippedCountFor(annotation)}} 处</span>
         </p>
         <div class="co-hunk-list">
          <template v-for="seg in planFor(annotation).segments" :key="seg.id">
           <div v-if="seg.kind==='context'" class="co-diff-fold-wrap">
            <button type="button" class="co-diff-fold-btn" data-diff-fold :aria-expanded="!!expandedFolds[foldKey(annotation.id,seg.id)]" @click="toggleFold(annotation.id,seg.id)">
             <SourceIcon :name="expandedFolds[foldKey(annotation.id,seg.id)]?'docs-down':'docs-right'"/>
             <span>{{expandedFolds[foldKey(annotation.id,seg.id)]?'收起未改动的 '+seg.count+' 段':'已折叠未改动的 '+seg.count+' 段 · 点击展开'}}</span>
            </button>
            <div v-if="expandedFolds[foldKey(annotation.id,seg.id)]" class="co-diff-context" data-diff-context>{{seg.text}}</div>
           </div>
           <div v-else class="co-hunk-card" :class="{'co-hunk-skipped':isSkipped(annotation.id,seg.id)}" :data-proposal-hunk="seg.id">
            <template v-if="isSkipped(annotation.id,seg.id)">
             <div class="co-hunk-skipped-row">
              <span class="co-muted">第 {{seg.paragraph}} 段已跳过</span>
              <button type="button" class="co-text-button co-hunk-mini-btn" data-hunk-unskip :disabled="editLocked" @click="unskipHunk(annotation.id,seg.id)">恢复</button>
             </div>
            </template>
            <template v-else>
             <div class="co-hunk-head">
              <label v-if="planFor(annotation).hunks.length>=2" class="co-hunk-check">
               <input type="checkbox" data-hunk-select :checked="isSelected(annotation.id,seg.id)" :disabled="editLocked||!annotation.anchor_valid||hasUnmappedSelection(annotation)" :aria-label="'选中第 '+seg.paragraph+' 段改动'" @change="toggleHunkSelect(annotation.id,seg.id,($event.target as HTMLInputElement).checked)">
              </label>
              <button type="button" class="co-text-button co-hunk-locate" data-hunk-locate :disabled="!annotation.anchor_valid" @click="emit('locateRange',seg.cpStart,seg.cpEnd)">
               <SourceIcon name="docs-locate"/><span>第 {{seg.paragraph}} 段</span>
              </button>
              <span class="co-status-pill">{{hunkKindLabels[seg.hunkKind]}}</span>
             </div>
             <CoDiff :collapse="false" :before="seg.before" :after="seg.after"/>
             <div v-if="planFor(annotation).hunks.length>=2||annotation.version>1" class="co-actions co-hunk-actions">
              <button type="button" class="co-button co-hunk-action-btn" data-hunk-accept :disabled="editLocked||!annotation.anchor_valid||hasUnmappedSelection(annotation)" @click="acceptSingleHunk(annotation,seg)">
               <SourceIcon name="docs-accept"/>采纳此段
              </button>
              <button type="button" class="co-text-button co-hunk-action-btn" data-hunk-skip :disabled="editLocked||hasUnmappedSelection(annotation)" @click="skipHunk(annotation,seg)">
               跳过
              </button>
             </div>
            </template>
           </div>
          </template>
         </div>
         <details v-if="annotation.proposal_text" @toggle="previewOpen[annotation.id]=($event.target as HTMLDetailsElement).open"><summary>阅读建议的 Markdown 排版</summary><CoReadDoc v-if="previewOpen[annotation.id]" :md="annotation.proposal_text"/></details>
         <p v-if="annotation.proposal_note" class="co-muted">{{annotation.proposal_note}}</p>
         <p v-if="hasUnmappedSelection(annotation)" class="co-stale-label" data-hunk-unmapped-warning>
          <SourceIcon name="docs-warning"/>分段结果已变化，已跳过的段落无法匹配，请重置后重新审阅
          <button type="button" class="co-text-button co-hunk-mini-btn" data-hunk-reset-selection :disabled="editLocked" @click="resetHunkSelection(annotation)">重置并重新确认</button>
         </p>
         <div class="co-actions">
          <button v-if="planFor(annotation).hunks.length>=2&&hasPartialSelection(annotation)" type="button" class="co-button co-primary" data-hunk-apply-selected :disabled="editLocked||!annotation.anchor_valid||hasUnmappedSelection(annotation)||!selectedActiveHunksFor(annotation).length" @click="applyCheckedHunks(annotation)">
           <SourceIcon name="docs-accept"/>应用所选改动（{{selectedActiveHunksFor(annotation).length}}）
          </button>
          <button v-else type="button" class="co-button co-primary" :disabled="editLocked||!annotation.anchor_valid||hasUnmappedSelection(annotation)" @click="acceptRemainingHunks(annotation)">
           <SourceIcon name="docs-accept"/>{{skippedCountFor(annotation)>0?'采纳保留的改动（'+activeHunksFor(annotation).length+'）':planFor(annotation).hunks.length>=2?'全部采纳':'采纳'}}
          </button>
          <button type="button" class="co-button" :disabled="editLocked" @click="emit('reject',annotation)">
           <SourceIcon name="docs-reject"/>{{annotation.version>1?'驳回剩余':'驳回'}}
          </button>
         </div>
        </template>
        <template v-else>
         <CoDiff :before="annotation.kind==='insert'?'':annotation.quote_text" :after="annotation.proposal_text||''"/>
         <details v-if="annotation.proposal_text" @toggle="previewOpen[annotation.id]=($event.target as HTMLDetailsElement).open"><summary>阅读建议的 Markdown 排版</summary><CoReadDoc v-if="previewOpen[annotation.id]" :md="annotation.proposal_text"/></details>
         <p v-if="annotation.proposal_note" class="co-muted">{{annotation.proposal_note}}</p>
         <div class="co-actions"><button type="button" class="co-button co-primary" :disabled="editLocked||!annotation.anchor_valid" @click="emit('accept',annotation)"><SourceIcon name="docs-accept"/>采纳</button><button type="button" class="co-button" :disabled="editLocked" @click="emit('reject',annotation)"><SourceIcon name="docs-reject"/>驳回</button><button type="button" class="co-text-button" :disabled="editLocked||!annotation.anchor_valid" @click="followOpen[annotation.id]=!followOpen[annotation.id]">补充意见重改</button></div>
         <div v-if="followOpen[annotation.id]&&!readonly" class="co-form"><label>补充意见<textarea v-model="followups[annotation.id]" rows="2" class="co-input"></textarea></label><button type="button" class="co-button" :disabled="editLocked||!followups[annotation.id]?.trim()" @click="run(annotation,followups[annotation.id])">只重改这一条</button></div>
        </template>
       </div>
       <div class="co-actions co-card-footer"><button type="button" class="co-button" :disabled="editLocked" @click="emit('save',annotation,instructions[annotation.id]||'')">仅保存</button><button v-if="annotation.kind!=='full_doc'" type="button" class="co-button" :disabled="editLocked||!annotation.anchor_valid||!instructions[annotation.id]?.trim()" @click="run(annotation)">立即让 AI 改这条</button><button v-if="annotation.kind==='insert'" type="button" class="co-button" :disabled="editLocked||!annotation.anchor_valid" @click="emit('handwrite',annotation)">我直接手写</button><button v-if="!annotation.anchor_valid&&annotation.kind!=='full_doc'" type="button" class="co-button" :disabled="editLocked" @mousedown.prevent @click="emit('reanchor',annotation)">重新锚定到当前选区</button><button type="button" class="co-icon co-danger" :disabled="editLocked" aria-label="删除批注" @click="emit('remove',annotation)"><SourceIcon name="docs-trash"/></button></div>
      </template>
      <div v-if="annotation.proposal_text" class="co-actions"><button type="button" class="co-text-button" @click="emit('copy',annotation.proposal_text||'')"><SourceIcon name="docs-copy"/>复制建议</button></div>
     </div>
    </article>
    </template>
   </template>
   <p v-if="tab==='pending'&&!section&&!annotations.length" class="co-empty">暂无待处理记录。</p>
  </div>
  <CoModal v-if="batchConfirm" :title="batchConfirm.action==='accept'?'确认全部采纳':'确认全部驳回'" @close="batchConfirm=null">
   <p>本次{{batchConfirm.action==='accept'?'采纳':'驳回'}}当前筛选和可执行范围内的 {{batchConfirm.items.length}} 条提案。</p>
   <p v-if="batchConfirm.syncVersion!==doc.sync_version" role="status">记录已更新，请关闭后重新确认。</p>
   <template #footer>
    <button type="button" class="co-button" @click="batchConfirm=null">取消</button>
    <button type="button" class="co-button co-primary" data-batch-confirm :disabled="editLocked||batchConfirm.syncVersion!==doc.sync_version" @click="submitBatch">确认</button>
   </template>
  </CoModal>
  <CoModal v-if="polishOpen" title="AI 润色全文" @close="polishOpen=false">
   <form id="co-full-polish" class="co-form" @submit.prevent="startPolish">
    <label>润色要求<textarea v-model="polishInstruction" class="co-input" maxlength="8000" rows="5" required></textarea></label>
    <p v-if="selectedModel" class="co-muted">{{selectedModel.label}} · 全文将发送到 {{selectedModel.base_url}}。</p>
   </form>
   <template #footer><button class="co-button" type="button" @click="polishOpen=false">取消</button><button class="co-button co-primary" type="submit" form="co-full-polish" :disabled="editLocked||!polishInstruction.trim()">开始润色</button></template>
  </CoModal>
 </section>
</template>
