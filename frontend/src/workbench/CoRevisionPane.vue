<script setup lang="ts">
import {computed,nextTick,onBeforeUnmount,onMounted,reactive,ref,watch} from 'vue'
import {SourceIcon} from '../source'
import CoDiff from './CoDiff.vue'
import CoReadDoc from './CoReadDoc.vue'
import {buildPartialAccept,diffParagraphHunks,type DiffHunk,type DiffSegment} from './hunks'
import type {Annotation,Doc,Model} from './types'
import type {LocalDiff} from './diff'

export type FullDocPlan={segments:DiffSegment[];hunks:DiffHunk[]}
const props=defineProps<{doc:Doc;diffs:LocalDiff[];busy:boolean;streaming:boolean;conflict:boolean;readonly?:boolean;active:string;compact?:boolean;hasSelection?:boolean;unreadIds?:ReadonlySet<string>;skippedHunksMap?:Record<string,Record<string,boolean>>;unselectedHunksMap?:Record<string,Record<string,boolean>>;fullDocPlansCache?:Map<string,FullDocPlan>}>()
const emit=defineEmits<{
 locate:[annotation:Annotation];
 locateRange:[start:number,end:number];
 locateDiff:[diff:LocalDiff];
 undo:[diff:LocalDiff];
 baseline:[];
 save:[annotation:Annotation,instruction:string];
 revise:[ids:string[],model:Model,followUp?:string,instruction?:string];
 remove:[annotation:Annotation];
 accept:[annotation:Annotation];
 partialAccept:[annotation:Annotation,partialText:string,remainingProposalText:string|null,label:string];
 reject:[annotation:Annotation];
 batch:[action:'accept'|'reject'];
 reanchor:[annotation:Annotation];
 copy:[text:string];
 handwrite:[annotation:Annotation];
 annotate:[];
 markRead:[annotationId:string];
 resumeRevising:[];
}>()

const tab=ref<'all'|'mine'|'annotations'>('all'),model=ref<Model>('fast')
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
const nowMs=ref(Date.now())
let relativeTimer:ReturnType<typeof setInterval>|undefined
onMounted(()=>{relativeTimer=setInterval(()=>{nowMs.value=Date.now()},30000)})
onBeforeUnmount(()=>{if(relativeTimer!==undefined)clearInterval(relativeTimer)})
const diffKey=(id:string)=>'diff:'+id
const annKey=(id:string)=>'ann:'+id
const foldKey=(annId:string,segId:string)=>annId+':'+segId
const isUnread=(id:string)=>!!props.unreadIds?.has(id)

watch(()=>props.active,id=>{if(id)expanded[annKey(id)]=true},{immediate:true})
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

const open=computed(()=>props.doc.annotations.filter(item=>item.kind!=='full_doc'&&item.status==='open'&&item.anchor_valid&&item.instruction.trim()))
const proposed=computed(()=>props.doc.annotations.filter(item=>item.status==='proposed'&&item.anchor_valid))
const proposedAny=computed(()=>props.doc.annotations.filter(item=>item.status==='proposed'))
const annotations=computed(()=>props.doc.annotations)
const totalCount=computed(()=>props.diffs.length+annotations.value.length)
const locked=computed(()=>props.busy||props.streaming||props.conflict)
const editLocked=computed(()=>locked.value||!!props.readonly)
const visibleKeys=computed(()=>{
 const keys:string[]=[]
 if(tab.value!=='annotations')keys.push(...props.diffs.map(d=>diffKey(d.id)))
 if(tab.value!=='mine')keys.push(...annotations.value.map(a=>annKey(a.id)))
 return keys
})
const allExpanded=computed(()=>visibleKeys.value.length>0&&visibleKeys.value.every(k=>!!expanded[k]))
const kindLabels:Record<Annotation['kind'],string>={modify:'修改',delete:'删除',insert:'插入',full_doc:'全文建议'}
const statusLabels:Record<Annotation['status'],string>={open:'待处理',proposed:'待验收',accepted:'已采纳',rejected:'已驳回'}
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
 return `待验收 ${proposed.value.length} 条`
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
 if(hasSkippedOrPartial.value&&singleFullDocProposed.value){
  const ann=singleFullDocProposed.value
  if(hasUnmappedSelection(ann))return
  if(hasPartialSelection(ann))applyCheckedHunks(ann)
  else acceptRemainingHunks(ann)
  return
 }
 emit('batch','accept')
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
function relativeTime(iso:string|null|undefined,now:number):string {
 if(!iso)return ''
 const ts=Date.parse(iso)
 if(Number.isNaN(ts))return ''
 const diffSec=Math.max(0,Math.floor((now-ts)/1000))
 if(diffSec<60)return '刚刚'
 const diffMin=Math.floor(diffSec/60)
 if(diffMin<60)return `${diffMin} 分钟前`
 const diffHour=Math.floor(diffMin/60)
 if(diffHour<24)return `${diffHour} 小时前`
 const diffDay=Math.floor(diffHour/24)
 if(diffDay<30)return `${diffDay} 天前`
 const d=new Date(ts)
 return `${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`
}
function proposalMetaLabel(item:Annotation):string {
 const rel=relativeTime(item.updated_at||item.created_at,nowMs.value)
 const source=item.proposal_model==='bot'||(item.kind==='full_doc'&&!item.proposal_model)?'Bot':(item.proposal_model?'AI':'')
 if(!source&&item.status!=='proposed')return ''
 if(source&&rel)return `${source} · ${rel}`
 return source||rel
}
function toggleCard(key:string,annotationId?:string){
 const next=!expanded[key]
 expanded[key]=next
 if(next&&annotationId&&isUnread(annotationId))emit('markRead',annotationId)
}
function toggleAll(){const next=!allExpanded.value;for(const k of visibleKeys.value)expanded[k]=next}
function run(item:Annotation,followUp=''){emit('revise',[item.id],model.value,followUp,instructions[item.id])}
async function revealFocus(event:FocusEvent) {
 await nextTick()
 const target=event.target as HTMLElement,cards=root.value?.querySelector<HTMLElement>('.co-revision-cards')
 if(!cards?.contains(target))return
 const r=target.getBoundingClientRect(),view=cards.getBoundingClientRect(),inset=5
 if(r.top<view.top+inset)cards.scrollTop+=r.top-view.top-inset
 else if(r.bottom>view.bottom-inset)cards.scrollTop+=r.bottom-view.bottom+inset
}
async function scroll(id:string) {
 if(tab.value==='mine')tab.value='annotations'
 expanded[annKey(id)]=true
 if(isUnread(id))emit('markRead',id)
 await nextTick()
 const card=Array.from(root.value?.querySelectorAll<HTMLElement>('[data-annotation-card]')||[]).find(element=>element.dataset.annotationCard===id)
 card?.scrollIntoView?.({block:'nearest',behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'})
}
defineExpose({scroll})
</script>
<template>
 <section ref="root" class="co-revision-pane" aria-label="修订记录" @focusin="revealFocus">
  <header class="co-revision-head">
   <div class="co-rev-bar-top">
    <h2 v-if="!compact" class="co-rev-title">修订记录</h2>
    <div class="co-rev-top-controls">
     <label class="co-model-label"><span class="co-sr-only">修订模型</span><select v-model="model" class="co-input co-rev-model" :disabled="locked"><option value="fast">快模型</option><option value="reasoning">强推理</option></select></label>
     <button type="button" class="co-button co-rev-mini-btn" :disabled="!visibleKeys.length" @click="toggleAll">{{allExpanded?'全部收起':'全部展开'}}</button>
    </div>
   </div>
   <div class="co-tabs co-rev-tabs" role="tablist" aria-label="修订分类">
    <button v-for="item in [{key:'all',label:'全部',count:totalCount},{key:'mine',label:'手改',count:diffs.length},{key:'annotations',label:'批注',count:annotations.length}] as const" :key="item.key" type="button" role="tab" :aria-selected="tab===item.key" class="co-button co-rev-tab" :class="{'co-current':tab===item.key}" @click="tab=item.key">{{item.label}} ({{item.count}})</button>
   </div>
   <div v-if="readonly" class="co-rev-readonly-hint" data-finalized-revision-hint role="status">
    <span>当前已定稿，如需处理修订或修改正文请先继续修订</span>
    <button type="button" class="co-text-button co-rev-readonly-btn" data-pane-resume-btn :disabled="locked" @click="emit('resumeRevising')">继续修订</button>
   </div>
   <div v-if="diffs.length>0" class="co-rev-ctx-row co-rev-ctx-manual">
    <span class="co-muted">手改 {{diffs.length}} 处</span>
    <button type="button" class="co-text-button co-rev-ctx-btn" :disabled="editLocked" @click="emit('baseline')"><SourceIcon name="docs-save"/>{{compact?'确认新基准':'确认并存为新基准版本'}}</button>
   </div>
   <button v-if="open.length>0||streaming" type="button" class="co-button co-primary co-full co-rev-ai-btn" :disabled="editLocked||!open.length" @click="emit('revise',open.map(item=>item.id),model)"><SourceIcon name="docs-ai"/>{{streaming?'AI 正在逐条修订…':'AI 执行修订（'+open.length+'）'}}</button>
   <div class="co-rev-ctx-row co-batch-actions">
    <span class="co-muted">{{batchStatusText}}</span>
    <button type="button" class="co-text-button co-rev-ctx-btn" data-batch-accept :disabled="batchAcceptDisabled" :title="batchAcceptTitle" @click="onBatchAccept">全部采纳</button>
    <button v-if="proposedAny.length>0" type="button" class="co-text-button co-rev-ctx-btn" data-batch-reject :disabled="editLocked" @click="emit('batch','reject')">全部驳回</button>
   </div>
   <button v-if="hasSelection&&!readonly" type="button" class="co-button co-source-comment co-rev-ctx-annotate" :disabled="editLocked" @mousedown.prevent @click="emit('annotate')"><SourceIcon name="docs-comment"/>为当前选区添加批注</button>
  </header>
  <div class="co-revision-cards">
   <template v-if="tab!=='annotations'">
    <article v-for="diff in diffs" :key="diff.id" class="co-review-card co-manual-card" :class="{'co-card-expanded':!!expanded[diffKey(diff.id)]}">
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
   <template v-if="tab!=='mine'">
    <article v-for="annotation in annotations" :data-annotation-card="annotation.id" :key="annotation.id" class="co-review-card" :class="{'co-selected-card':active===annotation.id,'co-insert-card':annotation.kind==='insert','co-stale':!annotation.anchor_valid,'co-card-expanded':!!expanded[annKey(annotation.id)],'co-card-unread':isUnread(annotation.id)}">
     <button type="button" class="co-card-toggle co-card-toggle-stacked" :aria-expanded="!!expanded[annKey(annotation.id)]" @click="toggleCard(annKey(annotation.id),annotation.id)">
      <span class="co-card-head-row">
       <span class="co-tag" :class="{'co-tag-insert':annotation.kind==='insert'}"><SourceIcon :name="annotation.kind==='insert'?'docs-insert':'docs-comment'"/>{{kindLabels[annotation.kind]}}</span>
       <span class="co-status-pill" :class="'co-status-'+annotation.status">{{statusLabels[annotation.status]}}</span>
       <span v-if="isUnread(annotation.id)" class="co-unread-badge" data-unread-badge>新推送</span>
       <span v-if="proposalMetaLabel(annotation)" class="co-card-origin" data-card-origin>{{proposalMetaLabel(annotation)}}</span>
       <SourceIcon :name="expanded[annKey(annotation.id)]?'docs-down':'docs-right'" class="co-card-chevron"/>
      </span>
      <span class="co-card-summary">{{annotationSummary(annotation)}}</span>
     </button>
     <div v-if="expanded[annKey(annotation.id)]" class="co-card-body">
      <p v-if="!annotation.anchor_valid" class="co-stale-label"><SourceIcon name="docs-warning"/>锚点已变动 · 仅供参考</p>
      <button v-if="annotation.quote_text&&annotation.kind!=='full_doc'" type="button" class="co-locate-button co-quote" :disabled="!annotation.anchor_valid" @click="emit('locate',annotation)"><SourceIcon name="docs-locate"/>{{annotation.quote_text}}</button>
      <button v-else-if="annotation.kind==='insert'&&annotation.anchor_valid" type="button" class="co-text-button" @click="emit('locate',annotation)"><SourceIcon name="docs-locate"/>定位插入点</button>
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
   <p v-if="(tab==='mine'&&!diffs.length)||(tab==='annotations'&&!annotations.length)||(tab==='all'&&!diffs.length&&!annotations.length)" class="co-empty">暂无修订记录。直接编辑正文，或选中文字添加批注。</p>
  </div>
 </section>
</template>
