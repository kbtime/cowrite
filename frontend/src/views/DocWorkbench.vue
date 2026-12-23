<script setup lang="ts">
import {findModel,loadModelCatalog,routeFields,type ModelCatalog,type ModelChoice} from '../workbench/models'
import CoReferencePreview from '../workbench/CoReferencePreview.vue'
import {referencePurpose,type ReferenceSource} from '../workbench/references'
import {computed,nextTick,onBeforeUnmount,onMounted,reactive,ref,shallowRef,watch} from 'vue'
import {onBeforeRouteLeave,onBeforeRouteUpdate,useRoute,useRouter} from 'vue-router'
import Shell from '../components/AppShell.vue'
import {ApiError,errorMessage,request} from '../api'
import {keyboardOutlineFocus} from '../outlineFocus'
import {SourceIcon} from '../source'
import CoEditor from '../workbench/CoEditor.vue'
import CoModal from '../workbench/CoModal.vue'
import CoTagInput from '../workbench/CoTagInput.vue'
import CoRevisionPane,{type FullDocPlan} from '../workbench/CoRevisionPane.vue'
import CoHistory from '../workbench/CoHistory.vue'
import CoHandoff from '../workbench/CoHandoff.vue'
import {decideHandoff,getHandoffRounds,type HandoffAction,type HandoffRound} from '../workbench/handoffs'
import {autoTagDoc,docPath,docShareUrl,downloadDocUrl,getDoc,getDocs,getDocSync,getFolders,getMarkSemantics,patchDocMeta,patchDocStatus} from '../workbench/api'
import {cpSlice,manualDiffs,type LocalDiff} from '../workbench/diff'
import {listQuery,listState} from '../workbench/list'
import {createLivePoller} from '../workbench/liveSync'
import {markSemanticsFromList,resolveMarkSemanticsMap} from '../workbench/markSemantics'
import {stripReviewMarks} from '../workbench/markdownClean'
import {documentSession,type DocumentSession} from '../workbench/session'
import {docRoutePath} from '../runtimeConfig'
import {resolveDocSourceLabel,statusLabels,type Annotation,type Doc,type DocStatus,type Folder,type MarkSemanticsMap,type Model,type Summary} from '../workbench/types'
import '../workbench/cowrite.css'

type PopoverKey='status'|'folder'|'tags'|'more'|null
type PendingFinalize={
 pendingCount:number
 openCount:number
 proposedCount:number
 revision:number
 contentRevision:number
 syncVersion:number
 latestFinalVersion:number|null
 stale:boolean
 message:string
}

const route=useRoute(),router=useRouter(),id=String(route.params.docId||route.params.id||'')
const controller=shallowRef<DocumentSession>(),state=computed(()=>controller.value?.state)
const docSourceLabel=computed(()=>state.value?resolveDocSourceLabel(state.value.doc):'')
const fetchedMarkSemantics=ref<MarkSemanticsMap|null>(null)
const effectiveMarkSemantics=computed(()=>resolveMarkSemanticsMap(fetchedMarkSemantics.value??state.value?.doc.mark_semantics))
const error=ref(''),notice=ref(''),noticeTone=ref<'info'|'warning'>('info'),loading=ref(true),source=ref(false),history=ref(false),downloadOpen=ref(false),downloadStripMarks=ref(true),downloadBusy=ref(false),copiedClean=ref(false),mobileRevisions=ref(false),switcher=ref(false),active=ref(''),hasSelection=ref(false)
const mobileMoreOpen=ref(false),mobileInfoOpen=ref(false)
const openPopover=ref<PopoverKey>(null)
const titleComposing=ref(false)
const finalizeBusy=ref(false)
const pendingFinalize=ref<PendingFinalize|null>(null)

const titleInput=ref<HTMLInputElement|null>(null)
const statusTriggerEl=ref<HTMLButtonElement|null>(null)
const folderTriggerEl=ref<HTMLButtonElement|null>(null)
const tagsTriggerEl=ref<HTMLButtonElement|null>(null)
const moreTriggerEl=ref<HTMLButtonElement|null>(null)
const statusMenuEl=ref<HTMLElement|null>(null)
const moreMenuEl=ref<HTMLElement|null>(null)
const folderPopoverEl=ref<HTMLElement|null>(null)
const tagsPopoverEl=ref<HTMLElement|null>(null)
const editor=ref<InstanceType<typeof CoEditor>|null>(null),pane=ref<InstanceType<typeof CoRevisionPane>|null>(null),mobilePane=ref<InstanceType<typeof CoRevisionPane>|null>(null)
const instructionInput=ref<HTMLTextAreaElement|null>(null)
const lastUndo=ref<{snapshotId:string;annotationIds:string[];label:string}|null>(null)
const quickIntents=['精简','补案例','换口径','重写','删除此段'] as const
function showNotice(text:string,tone:'info'|'warning'='info'){notice.value=text;noticeTone.value=tone}
const switchDocs=ref<Summary[]>([]),switchQuery=ref(''),switchBusy=ref(false),copyFallback=ref(''),confirmBaseline=ref(false),deleteAnnotation=ref<Annotation|null>(null),reloadConfirm=ref(false),keptLocal=ref(false),loadLatestConfirm=ref(false),loadLatestBackedUp=ref(false),overwriteBusy=ref(false),reloadBusy=ref(false),navigating=ref(false)
const sharedSkippedHunks=reactive<Record<string,Record<string,boolean>>>({})
const sharedUnselectedHunks=reactive<Record<string,Record<string,boolean>>>({})
const sharedFullDocPlans=new Map<string,FullDocPlan>()
const annotationDialog=ref(false),annotationKind=ref<'modify'|'delete'|'insert'>('modify'),instruction=ref(''),handwriting=ref(false),handwritten=ref(''),dialogBusy=ref(false),dialogError=ref(''),existing=ref<Annotation|null>(null),reanchoring=ref(false)
const modelCatalog=ref<ModelCatalog|null>(null)
const organizeConfirm=ref<ReturnType<typeof findModel>>(undefined)
const organizationPrompt=ref(false),applySuggestedTags=ref(true),applySuggestedFolder=ref(false)
const sourceDrawer=ref(false),sourceError=ref(''),sourceList=ref<(ReferenceSource&{part_count:number})[]>([])
const sourcePreview=ref<ReferenceSource|null>(null)
async function showSources(){
 const docId=state.value?.doc.id
 if(!docId)return
 sourceList.value=[];sourceError.value='';sourceDrawer.value=true
 try{
  const result=await request<{items:(ReferenceSource&{part_count:number})[]}>(docPath(docId)+'/reference-sources')
  if(state.value?.doc.id===docId)sourceList.value=result.items
 }catch(cause){if(state.value?.doc.id===docId)sourceError.value=errorMessage(cause)}
}
const metaFolders=ref<Folder[]>([]),metaTags=ref<string[]>([]),metaBusy=ref(false),autoTagBusy=ref(false),foldersLoaded=ref(false),tagsLoaded=ref(false)
let cleanCopyTimer:ReturnType<typeof setTimeout>|undefined

const isMobileViewport=()=>typeof window!=='undefined'&&window.innerWidth<800

const hasLocalUnsaved=computed(()=>!!state.value&&(state.value.dirty||state.value.pendingInput||state.value.conflict||state.value.remoteContentChanged||!!state.value.error))
const handoffRounds=ref<HandoffRound[]>([])
const handoffModal=ref<{ids:string[];round?:string}|null>(null)
let handoffQueryVersion=0
const handoffBlocked=computed(()=>hasLocalUnsaved.value||!!state.value?.saving||!!state.value?.busy||
 !!state.value?.streaming||!!state.value?.reloading||state.value?.doc.status==='finalized')
async function refreshHandoffs(signal?:AbortSignal){
 const version=++handoffQueryVersion
 const value=await getHandoffRounds(id,signal)
 if(!signal?.aborted&&version===handoffQueryVersion)handoffRounds.value=value.items
}
function updateHandoff(round:HandoffRound){
 handoffQueryVersion++
 handoffRounds.value=[round,...handoffRounds.value.filter(item=>item.id!==round.id)]
 void refreshHandoffs().catch(()=>{})
}
async function reviewHandoff(roundId:string,items:Array<{id:string;action:HandoffAction}>){
 const session=controller.value
 if(!session||handoffBlocked.value)throw new Error('请先保存当前修改，再处理回稿')
 let result:HandoffRound|undefined
 await session.mutation(async doc=>{
  result=await decideHandoff(roundId,items)
  return getDoc(doc.id)
 },{localErrors:true})
 if(!result)throw new Error('未取得回稿处理结果，请刷新')
 return result
}
function openHandoff(round:string){
 handoffModal.value={ids:[],round}
}
async function openLinkedHandoff(){
 const round=route.query.handoff
 if(!state.value)return
 try{
  await refreshHandoffs()
  if(typeof round==='string'&&route.query.handoff===round&&handoffRounds.value.some(item=>item.id===round))openHandoff(round)
 }catch{/* list and workbench remain usable while the handoff endpoint is unreachable */}
}
watch(()=>[state.value?.doc.id,route.query.handoff],()=>{void openLinkedHandoff()})
const isFinalized=computed(()=>state.value?.doc.status==='finalized')
const isFinalizedReadOnly=computed(()=>isFinalized.value&&!hasLocalUnsaved.value)
watch(
 ()=>state.value?.doc.status,
 next=>{
  if(next==='finalized')lastUndo.value=null
 },
 {flush:'sync'},
)
const latestFinalVersion=computed(()=>{
 const v=state.value?.doc.latest_final_version
 return typeof v==='number'&&Number.isInteger(v)&&v>=1?v:null
})
const currentStatusLabel=computed(()=>{
 if(!state.value)return ''
 return statusLabels[state.value.doc.status]||state.value.doc.status
})
const folderSummary=computed(()=>state.value?.doc.folder_path||'未归档')
const tagSummary=computed(()=>{
 const tags=state.value?.doc.tags||[]
 if(!tags.length)return '标签'
 if(tags.length===1)return tags[0]!
 return `${tags[0]} +${tags.length-1}`
})
const tagsTitle=computed(()=>{
 const tags=state.value?.doc.tags||[]
 return tags.length?`标签：${tags.join('、')}`:'编辑标签'
})
const locked=computed(()=>!!state.value&&(state.value.busy||state.value.streaming||state.value.conflict))
const finalizedBannerVisible=computed(()=>isFinalized.value&&hasLocalUnsaved.value&&!state.value?.conflict)

const saveStatusKind=computed(()=>{
 if(!state.value)return 'saved'
 if(state.value.conflict||state.value.remoteContentChanged||state.value.error)return 'warn'
 if(state.value.saving)return 'saving'
 if(state.value.dirty||state.value.pendingInput)return 'dirty'
 return 'saved'
})
const saveStatusLabel=computed(()=>{
 if(!state.value)return ''
 if(state.value.conflict)return '版本冲突'
 if(state.value.remoteContentChanged)return '保存已暂停'
 if(state.value.saving)return '保存中…'
 if(state.value.dirty||state.value.pendingInput)return '未保存'
 if(state.value.error)return '保存失败'
 return '已保存'
})

function triggerElForPopover(key:PopoverKey):HTMLElement|null {
 if(key==='status')return statusTriggerEl.value
 if(key==='folder')return folderTriggerEl.value
 if(key==='tags')return tagsTriggerEl.value
 if(key==='more')return moreTriggerEl.value
 return null
}
function closePopover(restoreFocus=false) {
 const prev=openPopover.value
 if(prev===null)return
 openPopover.value=null
 if(restoreFocus&&keyboardOutlineFocus()){
  void nextTick(()=>triggerElForPopover(prev)?.focus({preventScroll:true}))
 }
}
function toggleStatusMenu() {
 if(locked.value||metaBusy.value||finalizeBusy.value)return
 openPopover.value=openPopover.value==='status'?null:'status'
}
function toggleFolderPopover() {
 if(metaBusy.value)return
 const opening=openPopover.value!=='folder'
 openPopover.value=opening?'folder':null
 if(opening)void ensureMetaFolders()
}
function toggleTagsPopover() {
 if(metaBusy.value||autoTagBusy.value)return
 const opening=openPopover.value!=='tags'
 openPopover.value=opening?'tags':null
 if(opening)void ensureMetaTags()
}
function toggleMoreMenu() {
 if(isMobileViewport()){
  openPopover.value=null
  mobileMoreOpen.value=true
  return
 }
 openPopover.value=openPopover.value==='more'?null:'more'
}
function openMobileInfo() {
 mobileMoreOpen.value=false
 mobileInfoOpen.value=true
 void ensureMetaFolders()
 void ensureMetaTags()
}
function openHistoryFromMobile() {
 mobileMoreOpen.value=false
 showHistory()
}
function openSwitcherFromMobile() {
 mobileMoreOpen.value=false
 openSwitcher()
}
function onPopoverMenuKeydown(event:KeyboardEvent) {
 if(event.isComposing||event.keyCode===229)return
 if(event.key!=='ArrowDown'&&event.key!=='ArrowUp')return
 const root=event.currentTarget as HTMLElement|null
 if(!root)return
 const items=Array.from(root.querySelectorAll<HTMLButtonElement>('button:not([disabled])'))
 if(!items.length)return
 event.preventDefault()
 const idx=items.indexOf(document.activeElement as HTMLButtonElement)
 const next=event.key==='ArrowDown'?(idx+1+items.length)%items.length:(idx-1+items.length)%items.length
 items[next]?.focus({preventScroll:true})
}
function onDocumentPointerDown(event:Event) {
 if(openPopover.value===null)return
 const target=event.target as Node|null
 if(target instanceof Element&&target.closest('.co-wb-pop-wrap'))return
 closePopover(false)
}
function onDocumentFocusIn(event:FocusEvent) {
 if(openPopover.value===null)return
 const target=event.target as Node|null
 if(target instanceof Element&&target.closest('.co-wb-pop-wrap'))return
 closePopover(false)
}
function onGlobalKeydown(event:KeyboardEvent) {
 if(event.isComposing||event.keyCode===229)return
 if(event.key==='Escape'&&openPopover.value!==null){
  event.preventDefault()
  event.stopPropagation()
  closePopover(true)
 }
}
function onTitleInput(event:Event) {
 if(isFinalizedReadOnly.value)return
 const el=event.target as HTMLInputElement
 if(titleComposing.value)return
 controller.value?.edit({title:el.value})
}
function onTitleCompositionEnd(event:Event) {
 titleComposing.value=false
 if(isFinalizedReadOnly.value)return
 const el=event.target as HTMLInputElement
 controller.value?.edit({title:el.value})
}
function flushTitle() {
 if(!controller.value||isFinalizedReadOnly.value||titleComposing.value||!titleInput.value)return
 const el=titleInput.value
 if(el.value!==controller.value.state.title)controller.value.edit({title:el.value})
}

async function copyLink() {
 if(!state.value)return
 closePopover(false)
 mobileMoreOpen.value=false
 await copy(docShareUrl(state.value.doc))
}
async function copyCleanMarkdown() {
 if(!state.value)return
 closePopover(false)
 mobileMoreOpen.value=false
 flush()
 const cleaned=stripReviewMarks(state.value.md)
 const ok=await copy(cleaned)
 if(ok){
  showNotice('已复制纯净 Markdown')
  copiedClean.value=true
  clearTimeout(cleanCopyTimer)
  cleanCopyTimer=setTimeout(()=>{copiedClean.value=false},1800)
 }
}
function openDownloadModal() {
 closePopover(false)
 mobileMoreOpen.value=false
 flush()
 downloadStripMarks.value=true
 downloadOpen.value=true
}
async function confirmDownload() {
 const session=controller.value;if(!session||downloadBusy.value)return
 downloadBusy.value=true
 try{
  flush()
  if(session.state.dirty&&!session.state.conflict)await session.save()
  const a=document.createElement('a')
  a.href=downloadDocUrl(session.state.doc.id,downloadStripMarks.value)
  a.rel='noopener'
  document.body.appendChild(a)
  a.click()
  a.remove()
  downloadOpen.value=false
  showNotice(downloadStripMarks.value?'已开始下载纯净 .md':'已开始下载（保留审阅标记）')
 }catch(e){showNotice(errorMessage(e),'warning')}
 finally{downloadBusy.value=false}
}

async function saveStatusMeta(nextStatus:DocStatus) {
 const session=controller.value;if(!session||metaBusy.value||finalizeBusy.value||locked.value)return
 if(nextStatus!=='pending_review'&&nextStatus!=='revising')return
 closePopover(false)
 metaBusy.value=true
 try{
  const updated=await patchDocStatus(session.state.doc.id,{
   status:nextStatus,
   revision:session.state.doc.revision,
   content_revision:session.state.doc.content_revision,
   sync_version:session.state.doc.sync_version,
  })
  session.mergeDocMeta(updated,addUnreadProposals)
  if(updated.content_revision>session.state.doc.content_revision&&!session.state.dirty&&!session.state.pendingInput)poller.triggerNow()
  showNotice('状态已更新为「'+statusLabels[nextStatus]+'」')
 }catch(e){
  if(e instanceof ApiError&&e.status===409&&(e.code==='sync_conflict'||e.code==='revision_conflict'))void poller.triggerNow()
  showNotice(errorMessage(e),'warning')
 }
 finally{metaBusy.value=false}
}

async function requestFinalize() {
 const session=controller.value
 if(!session||finalizeBusy.value||metaBusy.value)return
 closePopover(false)
 if(locked.value||session.state.streaming||session.state.busy){
  showNotice('当前正在处理其他操作，请完成后再定稿','warning')
  return
 }
 if(session.state.conflict){
  showNotice('存在版本冲突，请先处理冲突后再定稿','warning')
  return
 }
 if(session.state.remoteContentChanged){
  showNotice('远端已有新正文，请先载入最新或覆盖保存后再定稿','warning')
  return
 }
 if(titleComposing.value){
  showNotice('标题正在输入中，请完成输入后再定稿','warning')
  return
 }
 finalizeBusy.value=true
 try{
  flush()
  if(session.state.pendingInput||editor.value?.hasPendingSource?.()){
   showNotice('源码编辑暂未完成解析，请检查后再定稿','warning')
   return
  }
  if(session.state.error&&!session.state.dirty){
   showNotice('当前存在未解决的保存失败，请先重试保存成功后再定稿','warning')
   return
  }
  try{
   await session.save()
  }catch(err){
   showNotice(`保存失败，尚未定稿：${errorMessage(err)}`,'warning')
   return
  }
  flush()
  if(session.state.dirty||session.state.pendingInput||editor.value?.hasPendingSource?.()||session.state.conflict||session.state.remoteContentChanged||session.state.error){
   showNotice('仍有未完成保存的修改或冲突，请先保存后再定稿','warning')
   return
  }
  const targetRev=session.state.doc.revision
  const targetContentRev=session.state.doc.content_revision
  const targetSyncVer=session.state.doc.sync_version
  const updated=await patchDocStatus(session.state.doc.id,{
   status:'finalized',
   revision:targetRev,
   content_revision:targetContentRev,
   sync_version:targetSyncVer,
   confirm_pending:false,
  })
  session.mergeDocMeta(updated,addUnreadProposals)
  const ver=typeof updated.latest_final_version==='number'&&updated.latest_final_version>=1?` v${updated.latest_final_version}`:''
  showNotice(`已定稿${ver}`)
 }catch(e){
  if(e instanceof ApiError&&e.status===409&&e.code==='pending_review_items'){
   const data=e.data||{}
   const pendingCount=typeof data.pending_count==='number'?data.pending_count:session.state.doc.pending_count
   const openCount=typeof data.open_count==='number'?data.open_count:0
   const proposedCount=typeof data.proposed_count==='number'?data.proposed_count:0
   const pinnedContentRev=typeof data.content_revision==='number'?data.content_revision:session.state.doc.content_revision
   const pinnedSyncVer=typeof data.sync_version==='number'?data.sync_version:session.state.doc.sync_version
   const latestVer=typeof data.latest_final_version==='number'?data.latest_final_version:(session.state.doc.latest_final_version??null)
   pendingFinalize.value={
    pendingCount,
    openCount,
    proposedCount,
    revision:typeof data.revision==='number'?data.revision:session.state.doc.revision,
    contentRevision:pinnedContentRev,
    syncVersion:pinnedSyncVer,
    latestFinalVersion:latestVer,
    stale:false,
    message:e.message,
   }
   return
  }
  if(e instanceof ApiError&&e.status===409&&(e.code==='sync_conflict'||e.code==='revision_conflict')){
   void poller.triggerNow()
   showNotice('文档内容或待处理项已变化，请核对后再定稿','warning')
   return
  }
  showNotice(errorMessage(e),'warning')
 }finally{
  finalizeBusy.value=false
 }
}

function closePendingFinalize() {
 if(finalizeBusy.value)return
 pendingFinalize.value=null
}

watch(
 ()=>state.value?[
  state.value.doc.content_revision,
  state.value.doc.sync_version,
  state.value.dirty,
  state.value.pendingInput,
  state.value.conflict,
  state.value.remoteContentChanged,
 ] as const:null,
 vals=>{
  const p=pendingFinalize.value
  if(!p||!vals)return
  const [contentRev,syncVer,dirty,pendingInput,conflict,remoteChanged]=vals
  if(contentRev!==p.contentRevision||syncVer!==p.syncVersion||dirty||pendingInput||conflict||remoteChanged){
   p.stale=true
  }
 },
)

async function confirmFinalizePending() {
 const session=controller.value
 const p=pendingFinalize.value
 if(!session||!p||p.stale||finalizeBusy.value)return
 if(
  session.state.dirty
  ||session.state.pendingInput
  ||session.state.conflict
  ||session.state.remoteContentChanged
  ||session.state.doc.content_revision!==p.contentRevision
  ||session.state.doc.sync_version!==p.syncVersion
 ){
  p.stale=true
  return
 }
 finalizeBusy.value=true
 try{
  const updated=await patchDocStatus(session.state.doc.id,{
   status:'finalized',
   revision:p.revision,
   content_revision:p.contentRevision,
   sync_version:p.syncVersion,
   confirm_pending:true,
  })
  pendingFinalize.value=null
  session.mergeDocMeta(updated,addUnreadProposals)
  const ver=typeof updated.latest_final_version==='number'&&updated.latest_final_version>=1?` v${updated.latest_final_version}`:''
  showNotice(`已定稿${ver}（未处理批注与建议已原样保留）`)
 }catch(e){
  if(e instanceof ApiError&&e.status===409&&(e.code==='sync_conflict'||e.code==='revision_conflict')){
   pendingFinalize.value=null
   void poller.triggerNow()
   showNotice('确认期间文档或待处理项已变化，已取消本次确认，请复查后再定稿','warning')
   return
  }
  pendingFinalize.value=null
  showNotice(errorMessage(e),'warning')
 }finally{
  finalizeBusy.value=false
 }
}

async function resumeRevising() {
 const session=controller.value
 if(!session||finalizeBusy.value||metaBusy.value||locked.value)return
 closePopover(false)
 finalizeBusy.value=true
 try{
  const updated=await patchDocStatus(session.state.doc.id,{
   status:'revising',
   revision:session.state.doc.revision,
   content_revision:session.state.doc.content_revision,
   sync_version:session.state.doc.sync_version,
  })
  session.mergeDocMeta(updated,addUnreadProposals)
  showNotice('已恢复修订，可继续编辑；历史定稿仍可查看和下载')
 }catch(e){
  if(e instanceof ApiError&&e.status===409&&(e.code==='sync_conflict'||e.code==='revision_conflict'))void poller.triggerNow()
  showNotice(errorMessage(e),'warning')
 }finally{
  finalizeBusy.value=false
 }
}

const folderSelectOptions=computed(()=>{
 const list=[...metaFolders.value]
 const curId=state.value?.doc.folder_id
 const curPath=state.value?.doc.folder_path
 if(curId&&!list.some(item=>item.id===curId)){
  list.unshift({id:curId,name:curPath||curId,parent_id:null,path:curPath||curId,doc_count:0,created_at:'',updated_at:''})
 }
 return list
})
async function ensureMetaFolders() {
 if(foldersLoaded.value)return
 foldersLoaded.value=true
 try{metaFolders.value=(await getFolders()).items}
 catch{foldersLoaded.value=false}
}
async function ensureMetaTags() {
 if(tagsLoaded.value)return
 tagsLoaded.value=true
 try{metaTags.value=((await getDocs({page:'1',page_size:'20'})).tags||[]).map(t=>t.name)}
 catch{tagsLoaded.value=false}
}
async function saveFolderMeta(folderId:string) {
 const session=controller.value;if(!session||metaBusy.value)return
 metaBusy.value=true
 try{
  const updated=await patchDocMeta(session.state.doc.id,{folder_id:folderId})
  session.mergeDocMeta(updated,addUnreadProposals)
  if(updated.content_revision>session.state.doc.content_revision&&!session.state.dirty&&!session.state.pendingInput)poller.triggerNow()
  if(openPopover.value==='folder')closePopover(false)
  showNotice(updated.folder_path?'已移至「'+updated.folder_path+'」':'已移至「未归档」')
 }catch(e){showNotice(errorMessage(e),'warning')}
 finally{metaBusy.value=false}
}
async function saveTagsMeta(tags:string[]) {
 const session=controller.value;if(!session||metaBusy.value)return
 metaBusy.value=true
 try{
  const updated=await patchDocMeta(session.state.doc.id,{tags})
  session.mergeDocMeta(updated,addUnreadProposals)
  if(updated.content_revision>session.state.doc.content_revision&&!session.state.dirty&&!session.state.pendingInput)poller.triggerNow()
  showNotice('标签已更新')
 }catch(e){showNotice(errorMessage(e),'warning')}
 finally{metaBusy.value=false}
}
function confirmAutoTag() {
 const target=findModel(modelCatalog.value,'organize')
 if(target?.configured)organizeConfirm.value=target
 else showNotice('请先配置标签与分类模型','warning')
}
async function runAutoTag() {
 const session=controller.value;if(!session||autoTagBusy.value||metaBusy.value||locked.value)return
 const confirmation=organizeConfirm.value?.confirmation
 if(!confirmation)return
 organizeConfirm.value=undefined
 autoTagBusy.value=true
 try{
  const result=await autoTagDoc(session.state.doc.id,'merge',confirmation)
  session.state.doc.tags=result.tags
  if(result.sync_version>session.state.doc.sync_version)poller.triggerNow()
  if(result.added.length>0){
   tagsLoaded.value=false
   showNotice('已自动补充标签')
  }else{
   showNotice('当前标签已完整')
  }
 }catch(e){showNotice(errorMessage(e),'warning')}
 finally{autoTagBusy.value=false}
}
async function decideOrganization(apply:boolean) {
 const session=controller.value
 if(!session||locked.value)return
 await safely(async()=>{
  await session.mutation(doc=>request<Doc>(docPath(doc.id)+'/organization-decision',{method:'POST',body:{
   content_revision:doc.content_revision,sync_version:doc.sync_version,
   apply_tags:apply&&applySuggestedTags.value,apply_folder:apply&&applySuggestedFolder.value,
  }}),{localErrors:true})
  organizationPrompt.value=false
 })
}

type Range={start:number;end:number;quote_text:string}
const anchorRange=ref<Range|null>(null),anchorContent=ref('')
const diffs=shallowRef<LocalDiff[]>([])
let diffTimer:ReturnType<typeof setTimeout>|undefined,lastDiffBase='',lastDiffMd=''
function computeDiffs(base:string,md:string) {
 if(base===lastDiffBase&&md===lastDiffMd)return
 lastDiffBase=base;lastDiffMd=md
 diffs.value=manualDiffs(base,md)
}
watch(()=>state.value?[(state.value.canonicalBase??state.value.doc.base_content_md),state.value.md] as const:null,pair=>{
 clearTimeout(diffTimer)
 if(!pair){lastDiffBase='';lastDiffMd='';diffs.value=[];return}
 const [base,md]=pair
 if(base===lastDiffBase&&md===lastDiffMd)return
 const baseChanged=base!==lastDiffBase
 if(baseChanged||Math.max(base.length,md.length)<=4000){
  computeDiffs(base,md)
  return
 }
 diffTimer=setTimeout(()=>computeDiffs(base,md),120)
},{immediate:true})
const cardCount=computed(()=>diffs.value.length+(state.value?.doc.annotations.length||0))
const suspended=computed(()=>annotationDialog.value||history.value||downloadOpen.value||mobileRevisions.value||mobileMoreOpen.value||mobileInfoOpen.value||switcher.value||confirmBaseline.value||!!deleteAnnotation.value||reloadConfirm.value||loadLatestConfirm.value||!!pendingFinalize.value||!!handoffModal.value)
const unreadProposalList=ref<string[]>([])
const unreadProposalSet=computed(()=>new Set(unreadProposalList.value))
const syncState=ref<'synced'|'checking'|'reconnecting'>('synced')
const lastSyncedAt=ref<Date|null>(null)
const manualRefreshing=ref(false)
let manualPollError=false
const pad2=(n:number)=>String(n).padStart(2,'0')
const formatHM=(d:Date)=>`${pad2(d.getHours())}:${pad2(d.getMinutes())}`
const formatHMS=(d:Date)=>`${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}`
const syncStatusLabel=computed(()=>{
 if(syncState.value==='reconnecting')return '同步重连中'
 if(lastSyncedAt.value)return '已同步 '+formatHM(lastSyncedAt.value)
 return '同步中…'
})
const syncStatusTitle=computed(()=>{
 if(syncState.value==='reconnecting')return '同步异常，正在自动重连'
 if(lastSyncedAt.value)return '最近同步 '+formatHMS(lastSyncedAt.value)
 return '正在检查同步状态'
})
function addUnreadProposals(ids:string[]) {
 if(!ids.length)return
 const existingSet=new Set(unreadProposalList.value)
 const next=[...unreadProposalList.value]
 for(const pid of ids){
  if(!existingSet.has(pid)){
   existingSet.add(pid)
   next.push(pid)
  }
 }
 unreadProposalList.value=next
}
function markProposalRead(annotationId:string) {
 if(unreadProposalList.value.includes(annotationId)){
  unreadProposalList.value=unreadProposalList.value.filter(pid=>pid!==annotationId)
 }
}
function removeUnreadIds(ids:string[]) {
 if(!ids.length)return
 const drop=new Set(ids)
 unreadProposalList.value=unreadProposalList.value.filter(pid=>!drop.has(pid))
}
watch(()=>state.value?.doc.annotations,items=>{
 if(!items||!unreadProposalList.value.length)return
 const valid=new Set(items.filter(item=>item.status==='proposed').map(item=>item.id))
 const filtered=unreadProposalList.value.filter(pid=>valid.has(pid))
 if(filtered.length!==unreadProposalList.value.length)unreadProposalList.value=filtered
},{deep:true})
async function jumpToIncomingProposal() {
 const targetId=unreadProposalList.value[unreadProposalList.value.length-1]
 if(targetId)await locateCard(targetId)
}
async function requestLoadLatest() {
 const session=controller.value;if(!session||reloadBusy.value)return
 flush()
 const locallyDirty=session.state.dirty||session.state.pendingInput||!!editor.value?.hasPendingSource?.()
 if(locallyDirty){
  loadLatestBackedUp.value=false
  loadLatestConfirm.value=true
  return
 }
 await loadLatestContent()
}
function closeLoadLatestConfirm() {
 controller.value?.cancelReload()
 loadLatestConfirm.value=false
}
function closeReloadConfirm() {
 controller.value?.cancelReload()
 reloadConfirm.value=false
}
async function copyLocalBeforeLoad() {
 if(!state.value)return
 const ok=await copy(state.value.md)
 if(ok)loadLatestBackedUp.value=true
}
async function loadLatestContent() {
 const session=controller.value;if(!session||reloadBusy.value)return
 reloadBusy.value=true
 try{
  const expectedEpoch=session.state.epoch
  const result=await session.reload({
   expectedEpoch,
   hasPendingSource:()=>!!editor.value?.hasPendingSource?.(),
  })
  if(result==='cancelled')return
  if(result==='aborted_dirty'){
   loadLatestBackedUp.value=false
   loadLatestConfirm.value=true
   showNotice('载入期间检测到新的本地输入，已中止替换以保护新内容，请重新确认','warning')
   return
  }
  editor.value?.discardPendingSource?.()
  loadLatestConfirm.value=false
  loadLatestBackedUp.value=false
  lastUndo.value=null
  lastSyncedAt.value=new Date()
  syncState.value='synced'
  showNotice('已载入最新版本')
 }catch(e){showNotice(errorMessage(e),'warning')}
 finally{reloadBusy.value=false}
}
function dismissRemoteBanner() {
 controller.value?.ignoreRemoteContent()
}
async function overwriteLocalContent() {
 const session=controller.value;if(!session||overwriteBusy.value)return
 overwriteBusy.value=true
 try{
  flush()
  await session.overwriteWithLocal()
  loadLatestConfirm.value=false
  reloadConfirm.value=false
  lastUndo.value=null
  lastSyncedAt.value=new Date()
  syncState.value='synced'
  showNotice('已用本地内容覆盖保存，自动保存已恢复')
 }catch(e){showNotice(errorMessage(e),'warning')}
 finally{overwriteBusy.value=false}
}
function onSaveStatusClick() {
 const session=controller.value;if(!session)return
 if(isFinalizedReadOnly.value){
  showNotice('当前已定稿，如需修改请点击「继续修订」')
  return
 }
 if(session.state.remoteContentChanged&&!session.state.conflict){
  showNotice('自动保存已暂停，请点击「用本地覆盖保存」或「载入最新」处理远端更新','warning')
  return
 }
 void safely(()=>session.save())
}
const poller=createLivePoller({
 intervalMs:4000,
 backoffMs:10000,
 onStateChange:next=>{
  if(next==='checking')syncState.value='checking'
  else if(next==='idle')syncState.value='synced'
  else syncState.value='reconnecting'
 },
 shouldPoll:()=>{
  const session=controller.value
  return !!session&&!loading.value&&!session.state.saving&&!session.state.busy&&!session.state.streaming&&!session.state.conflict
 },
 poll:async (signal,meta)=>{
  const manual=!!meta?.manual
  const session=controller.value
  if(!session||loading.value)return
  let sync
  try{
   const [snapshot]=await Promise.all([
    getDocSync(session.state.doc.id,session.state.doc.content_revision,session.state.doc.sync_version,signal),
    refreshHandoffs(signal).catch(()=>{}),
   ])
   sync=snapshot
  }catch(err){
   if(manual&&!signal.aborted)manualPollError=true
   throw err
  }
  if(signal.aborted||controller.value!==session)return
  lastSyncedAt.value=new Date()
  if(!sync.changed){
   if(manual)showNotice('已是最新，Bot 暂无新推送')
   return
  }
  if(session.state.saving||session.state.busy||session.state.streaming||session.state.conflict){
   if(manual)showNotice('正在保存或处理修订，请稍后刷新','warning')
   return
  }
  const locallyDirty=session.state.dirty||session.state.pendingInput||!!editor.value?.hasPendingSource?.()||annotationDialog.value
  if(!sync.content_changed&&sync.meta_changed){
   if(sync.content_revision<session.state.doc.content_revision)return
   const {newProposedIds,orgChanged,statusChanged}=session.applyMetaSync(sync,addUnreadProposals)
   if(foldersLoaded.value&&sync.folder_id&&!metaFolders.value.some(f=>f.id===sync.folder_id))foldersLoaded.value=false
   if(statusChanged&&sync.status==='finalized'&&locallyDirty){
    showNotice('远端已定稿，本地未保存修改已保留','warning')
   }else if(manual){
    if(newProposedIds.length>0)showNotice(`刚同步到 ${newProposedIds.length} 条新提案`)
    else if(orgChanged)showNotice('已同步最新标签与目录')
    else if(statusChanged)showNotice('已同步最新文档状态')
    else showNotice('已同步最新修订状态')
   }
   return
  }
  if(sync.content_changed){
   if(sync.content_revision<=session.state.doc.content_revision){
    if(sync.sync_version>session.state.doc.sync_version){
     const {newProposedIds,orgChanged,statusChanged}=session.applyMetaSync(sync,addUnreadProposals)
     if(statusChanged&&sync.status==='finalized'&&locallyDirty){
      showNotice('远端已定稿，本地未保存修改已保留','warning')
     }else if(manual){
      if(newProposedIds.length>0)showNotice(`刚同步到 ${newProposedIds.length} 条新提案`)
      else if(orgChanged)showNotice('已同步最新标签与目录')
      else if(statusChanged)showNotice('已同步最新文档状态')
      else showNotice('已是最新，Bot 暂无新推送')
     }
    }else if(manual){
     showNotice('已是最新，Bot 暂无新推送')
    }
    return
   }
   if(locallyDirty){
    session.markRemoteContentChanged(sync.content_revision)
    if(manual)showNotice('正文已在别处更新，本地修改已保留（自动保存已暂停）','warning')
    return
   }
   let appliedNewIds:string[]=[]
   const res=await session.syncRemoteContent(signal,ids=>{appliedNewIds=ids;addUnreadProposals(ids)},()=>!!editor.value?.hasPendingSource?.())
   if(res==='applied'){
    lastUndo.value=null
    lastSyncedAt.value=new Date()
    if(manual){
     if(appliedNewIds.length>0)showNotice(`刚同步到 ${appliedNewIds.length} 条新提案`)
     else showNotice('已同步最新正文内容')
    }
   }else if(res==='dirty'){
    if(manual)showNotice('正文已在别处更新，本地修改已保留（自动保存已暂停）','warning')
   }
  }
 },
})
async function refreshMarkSemantics() {
 try{
  const res=await getMarkSemantics()
  if(Array.isArray(res?.items))fetchedMarkSemantics.value=markSemanticsFromList(res.items)
 }catch{/* Keep last known mark semantics when silent refresh fails. */}
}
function onVisibilityChange() {
 if(document.visibilityState==='visible'&&!loading.value&&controller.value)void refreshMarkSemantics()
}
async function manualRefresh() {
 if(manualRefreshing.value||loading.value||!controller.value)return
 manualRefreshing.value=true
 manualPollError=false
 try{
  const [ran]=await Promise.all([poller.refreshNow(),refreshMarkSemantics()])
  if(!ran&&manualPollError){
   showNotice('同步检查失败，正在自动重连','warning')
  }else if(!ran&&syncState.value==='reconnecting'){
   showNotice('当前离线，恢复网络后自动重连','warning')
  }
 }finally{
  manualRefreshing.value=false
 }
}
async function load() {
 loading.value=true;error.value=''
 fetchedMarkSemantics.value=null
 try{
  controller.value=documentSession(await getDoc(id))
  lastSyncedAt.value=new Date()
  syncState.value='synced'
  poller.start()
 }
 catch(e){error.value=errorMessage(e)}
 finally{loading.value=false}
}
function flush(){flushTitle();editor.value?.flush()}
async function safely(action:()=>Promise<unknown>) {
 try{flush();await action()}
 catch(e){
  showNotice(errorMessage(e),'warning')
  if(e instanceof ApiError&&e.status===409&&e.code==='proposal_stale')void poller.refreshNow()
 }
}
function edit(value:{md:string;json:Record<string,unknown>;canonicalBase?:string}){controller.value?.edit(value)}
function hotkey(event:KeyboardEvent) {
 if((event.metaKey||event.ctrlKey)&&event.key.toLowerCase()==='s'){
  event.preventDefault()
  if(suspended.value||locked.value)return
  if(isFinalizedReadOnly.value){
   showNotice('当前已定稿，如需修改请点击「继续修订」')
   return
  }
  if(state.value?.remoteContentChanged){
   showNotice('自动保存已暂停，请先选择「用本地覆盖保存」或「载入最新」','warning')
   return
  }
  void safely(async()=>{await controller.value?.save();showNotice('草稿已保存')})
 }
}
function beforeUnload(event:BeforeUnloadEvent){
 if(controller.value?.needsUnloadGuard()||editor.value?.hasPendingSource?.()){
  event.preventDefault()
  event.returnValue=''
 }
}
async function guardBeforeNavigate() {
 const session=controller.value
 if(!session)return true
 navigating.value=true
 let allowed=false
 try{
  for(let attempt=0;attempt<3;attempt++){
   flush()
   if(session.state.pendingInput||editor.value?.hasPendingSource?.()){
    showNotice('源码编辑暂未完成解析或保存，已保留当前页面和本地稿','warning')
    return false
   }
   if(session.state.conflict||session.state.remoteContentChanged){
    showNotice('本地稿尚未处理，请先复制并处理远端更新或版本冲突后离开','warning')
    return false
   }
   const epochBeforeSave=session.state.epoch
   try{await session.save()}
   catch{
    showNotice('保存未完成，已保留当前页面和本地稿','warning')
    return false
   }
   flush()
   if(session.state.pendingInput||editor.value?.hasPendingSource?.()){
    showNotice('保存期间检测到新的源码输入，已保留当前页面和本地稿','warning')
    return false
   }
   if(session.state.conflict||session.state.remoteContentChanged){
    showNotice('本地稿尚未处理，请先复制并处理远端更新或版本冲突后离开','warning')
    return false
   }
   if(!session.state.dirty&&!session.state.saving&&session.state.epoch===epochBeforeSave){
    allowed=true
    return true
   }
  }
  showNotice('保存期间仍有新改动，已保留当前页面，请稍后再切换','warning')
  return false
 }finally{
  if(!allowed)navigating.value=false
 }
}
const stopAfterEach=router.afterEach(()=>{navigating.value=false})
onMounted(()=>{
 void loadModelCatalog().then(value=>{modelCatalog.value=value}).catch(()=>{})
 void load()
 if(window.history.state?.organizationSuggestionFailed)showNotice('初稿已保存，标签与分类建议生成失败','warning')
 window.addEventListener('keydown',hotkey)
 window.addEventListener('keydown',onGlobalKeydown)
 window.addEventListener('beforeunload',beforeUnload)
 document.addEventListener('pointerdown',onDocumentPointerDown,true)
 document.addEventListener('focusin',onDocumentFocusIn,true)
 document.addEventListener('visibilitychange',onVisibilityChange)
})
onBeforeUnmount(()=>{
 handoffQueryVersion++
 stopAfterEach()
 clearTimeout(cleanCopyTimer)
 clearTimeout(diffTimer)
 poller.stop()
 controller.value?.dispose()
 window.removeEventListener('keydown',hotkey)
 window.removeEventListener('keydown',onGlobalKeydown)
 window.removeEventListener('beforeunload',beforeUnload)
 document.removeEventListener('pointerdown',onDocumentPointerDown,true)
 document.removeEventListener('focusin',onDocumentFocusIn,true)
 document.removeEventListener('visibilitychange',onVisibilityChange)
})
onBeforeRouteLeave(guardBeforeNavigate)
onBeforeRouteUpdate((to,from)=>{
 if(to.params.docId===from.params.docId&&to.path===from.path)return true
 return guardBeforeNavigate()
})
async function back(){await router.push({path:'/',query:listQuery(listState(route.query))})}
async function copy(text:string) {
 try{await navigator.clipboard.writeText(text);showNotice('已复制');copyFallback.value='';return true}
 catch{copyFallback.value=text;showNotice('剪贴板不可用，请手动复制下方文字','warning');return false}
}
async function copyLocal(){if(state.value)keptLocal.value=await copy(state.value.md)}
async function reloadServer() {
 const session=controller.value
 if(!session||!keptLocal.value||reloadBusy.value)return
 reloadBusy.value=true
 try{
  const expectedEpoch=session.state.epoch
  const result=await session.reload({
   expectedEpoch,
   hasPendingSource:()=>!!editor.value?.hasPendingSource?.(),
  })
  if(result==='cancelled')return
  if(result==='aborted_dirty'){
   keptLocal.value=false
   showNotice('载入期间检测到新的本地输入，已中止替换以保护新内容，请重新确认','warning')
   return
  }
  editor.value?.discardPendingSource?.()
  reloadConfirm.value=false
  keptLocal.value=false
  showNotice('已加载服务器版本')
 }
 catch(e){showNotice(errorMessage(e),'warning')}
 finally{reloadBusy.value=false}
}
function selectedRange():Range|null {
 flush()
 const detail=editor.value?.rangeDetail()
 if(!detail||!detail.ok){
  if(detail?.reason==='unmappable')showNotice('当前选区暂不支持直接批注（如纯图片或非正文区域），请重新选择连续文字，或切换到 Markdown 源码视图后添加批注','warning')
  else showNotice('请先在正文或 Markdown 源码中选中要批注的文字','warning')
  return null
 }
 if(!state.value||cpSlice(state.value.md,detail.range.start,detail.range.end)!==detail.range.quote_text){
  showNotice('选区与正文暂时未能精确对齐，请重新选择文字后再试','warning')
  return null
 }
 if(noticeTone.value==='warning')notice.value=''
 return detail.range
}
function applyQuickIntent(intent:string) {
 annotationKind.value=intent==='删除此段'?'delete':'modify'
 const current=instruction.value.trim()
 if(!current||(quickIntents as readonly string[]).includes(current))instruction.value=intent
 else if(!current.includes(intent))instruction.value=intent+'：'+current
 void nextTick(()=>instructionInput.value?.focus())
}
function annotate(intent='') {
 if(isFinalizedReadOnly.value){
  showNotice('当前已定稿，如需批注请先点击「继续修订」')
  return
 }
 const range=selectedRange();if(!range)return
 mobileRevisions.value=false
 anchorRange.value=range;anchorContent.value=state.value!.md
 annotationKind.value=intent==='删除此段'?'delete':'modify';instruction.value=intent
 handwriting.value=false;handwritten.value='';existing.value=null;reanchoring.value=false;dialogError.value='';annotationDialog.value=true
}
function insert(range:Range) {
 if(isFinalizedReadOnly.value)return
 flush();anchorRange.value=range;anchorContent.value=state.value!.md
 annotationKind.value='insert';instruction.value='';handwriting.value=false;handwritten.value='';existing.value=null;reanchoring.value=false;dialogError.value='';annotationDialog.value=true
}
function handwrite(annotation:Annotation){
 if(isFinalizedReadOnly.value)return
 existing.value=annotation;anchorRange.value={start:annotation.start,end:annotation.end,quote_text:''};anchorContent.value=state.value!.md
 annotationKind.value='insert';instruction.value=annotation.instruction;handwriting.value=true;handwritten.value='';reanchoring.value=false;dialogError.value='';mobileRevisions.value=false;annotationDialog.value=true
}
function reanchor(annotation:Annotation){
 if(isFinalizedReadOnly.value)return
 const range=selectedRange();if(!range)return
 existing.value=annotation;anchorRange.value=annotation.kind==='insert'?{start:range.end,end:range.end,quote_text:''}:range
 anchorContent.value=state.value!.md;annotationKind.value=annotation.kind as 'modify'|'delete'|'insert';instruction.value=annotation.instruction;handwriting.value=false;reanchoring.value=true;dialogError.value='';mobileRevisions.value=false;annotationDialog.value=true
}
async function submitAnnotation(runAI=false) {
 const session=controller.value,range=anchorRange.value
 if(!session||!range||dialogBusy.value||isFinalizedReadOnly.value)return
 dialogBusy.value=true;dialogError.value=''
 let createdId=''
 try{
  if(handwriting.value){
   if(!handwritten.value.trim())throw new Error('请填写要插入的正文')
   if(session.state.md!==anchorContent.value)throw new Error('插入位置已发生变化，请重新选择')
   const text=session.state.md
   if(!editor.value)throw new Error('编辑器尚未就绪')
   editor.value.replaceMarkdown(cpSlice(text,0,range.start)+'\n\n'+handwritten.value.trim()+'\n\n'+cpSlice(text,range.end))
   await session.save()
   if(existing.value)await session.mutation(()=>request<Doc>(docPath(id)+'/annotations/'+encodeURIComponent(existing.value!.id),{method:'DELETE'}),{localErrors:true})
  }else if(reanchoring.value&&existing.value){
   await session.mutation(doc=>request<Doc>(docPath(id)+'/annotations/'+encodeURIComponent(existing.value!.id),{method:'PATCH',body:{revision:doc.revision,content_revision:doc.content_revision,...range,instruction:instruction.value}}),{localErrors:true})
  }else{
   await session.mutation(async doc=>{
    if(doc.content_md!==anchorContent.value)throw new Error('正文已变化，请重新选择原文')
    const result=await request<Annotation>(docPath(id)+'/annotations',{method:'POST',body:{revision:doc.revision,content_revision:doc.content_revision,kind:annotationKind.value,instruction:instruction.value,...range}})
    createdId=result.id
    return getDoc(id)
   },{localErrors:true})
   if(createdId&&annotationKind.value!=='insert')editor.value?.anchor(createdId,range.start,range.end)
  }
  annotationDialog.value=false
  if(createdId){active.value=createdId;await nextTick();pane.value?.scroll(createdId);mobilePane.value?.scroll(createdId)}
  if(runAI&&createdId)await session.stream([createdId],'fast','',routeFields(findModel(modelCatalog.value,'revise')))
 }catch(e){dialogError.value=errorMessage(e)}
 finally{dialogBusy.value=false}
}
async function annotationPatch(annotation:Annotation,instructionText:string) {
 const session=controller.value;if(!session||isFinalizedReadOnly.value)return
 await safely(()=>session.mutation(doc=>request<Doc>(docPath(id)+'/annotations/'+encodeURIComponent(annotation.id),{method:'PATCH',body:{revision:doc.revision,content_revision:doc.content_revision,instruction:instructionText}}),{localErrors:true}))
}
async function revise(ids:string[],model:Model,followUp='',instructionText?:string,selected?:ModelChoice) {
 const session=controller.value;if(!session||isFinalizedReadOnly.value)return
 await safely(async()=>{
  if(ids.length===1&&instructionText!==undefined){
   const ann=session.state.doc.annotations.find(item=>item.id===ids[0])
   if(ann&&ann.instruction!==instructionText)await session.mutation(doc=>request<Doc>(docPath(id)+'/annotations/'+encodeURIComponent(ids[0]!),{method:'PATCH',body:{revision:doc.revision,content_revision:doc.content_revision,instruction:instructionText}}),{localErrors:true})
  }
  await session.stream(ids,model,followUp,selected)
 })
}
async function polish(instruction:string,model:Model,selected?:ModelChoice) {
 const session=controller.value
 if(!session||isFinalizedReadOnly.value)return
 await safely(()=>session.stream([],model,'',selected,instruction))
}
async function decide(annotation:Annotation,action:'accept'|'reject') {
 const session=controller.value;if(!session||isFinalizedReadOnly.value)return
 const seenVersion=annotation.version
 await safely(async()=>{
  const updated=await session.mutation(doc=>request<Doc>(docPath(id)+'/annotations/'+encodeURIComponent(annotation.id),{method:'PATCH',body:{revision:doc.revision,content_revision:doc.content_revision,action,expected_version:seenVersion}}),{localErrors:true})
  markProposalRead(annotation.id)
  if(action==='accept'&&updated.undo_snapshot_id&&updated.status!=='finalized'){
   lastUndo.value={
    snapshotId:updated.undo_snapshot_id,
    annotationIds:[annotation.id],
    label:annotation.kind==='full_doc'?'已采纳全文提案':'已采纳局部提案',
   }
  }
 })
}
async function partialAccept(annotation:Annotation,partialText:string,remainingProposalText:string|null,label:string) {
 const session=controller.value;if(!session||isFinalizedReadOnly.value)return
 const seenVersion=annotation.version
 await safely(async()=>{
  const updated=await session.mutation(doc=>request<Doc>(docPath(id)+'/annotations/'+encodeURIComponent(annotation.id),{
   method:'PATCH',
   body:{
    revision:doc.revision,
    content_revision:doc.content_revision,
    action:'accept',
    partial_text:partialText,
    remaining_proposal_text:remainingProposalText,
    expected_version:seenVersion,
   },
  }),{localErrors:true})
  markProposalRead(annotation.id)
  if(updated.undo_snapshot_id&&updated.status!=='finalized'){
   lastUndo.value={snapshotId:updated.undo_snapshot_id,annotationIds:[annotation.id],label}
  }
 })
}
async function batch(action:'accept'|'reject',reviewed:ReadonlyArray<{id:string;version:number}>) {
 const session=controller.value;if(!session||isFinalizedReadOnly.value)return
 await safely(async()=>{
  const eligibleIds=reviewed.map(item=>item.id)
  if(!eligibleIds.length)return
  const expectedVersions=Object.fromEntries(reviewed.map(item=>[item.id,item.version]))
  const updated=await session.mutation(doc=>request<Doc>(docPath(id)+'/annotations/batch',{method:'POST',body:{revision:doc.revision,content_revision:doc.content_revision,action,annotation_ids:eligibleIds,expected_versions:expectedVersions}}),{localErrors:true})
  removeUnreadIds(eligibleIds)
  if(action==='accept'&&updated.undo_snapshot_id&&eligibleIds.length&&updated.status!=='finalized'){
   lastUndo.value={
    snapshotId:updated.undo_snapshot_id,
    annotationIds:eligibleIds,
    label:`已批量采纳 ${eligibleIds.length} 条提案`,
   }
  }
 })
}
async function undoLastAccept() {
 const session=controller.value,undoItem=lastUndo.value
 if(!session||!undoItem||locked.value||finalizeBusy.value||isFinalized.value)return
 await safely(async()=>{
  await session.mutation(doc=>{
   if(finalizeBusy.value||doc.status==='finalized'){
    throw new Error('文档已定稿或正在定稿，请先点击「继续修订」')
   }
   return request<Doc>(docPath(id)+'/snapshots/'+encodeURIComponent(undoItem.snapshotId)+'/restore',{
    method:'POST',
    body:{revision:doc.revision,content_revision:doc.content_revision,reopen_annotation_ids:undoItem.annotationIds},
   })
  },{localErrors:true})
  lastUndo.value=null
  showNotice('已撤销此步采纳，提案已还原回待验收状态')
 })
}
async function removeAnnotation() {
 const annotation=deleteAnnotation.value,session=controller.value;if(!annotation||!session||isFinalizedReadOnly.value)return
 await safely(async()=>{await session.mutation(()=>request<Doc>(docPath(id)+'/annotations/'+encodeURIComponent(annotation.id),{method:'DELETE'}));markProposalRead(annotation.id);deleteAnnotation.value=null})
}
async function baseline() {
 if(!controller.value||isFinalizedReadOnly.value)return
 await safely(async()=>{await controller.value!.patch({commit_baseline:true});confirmBaseline.value=false;showNotice('已保存为新基准版本')})
}
function undo(diff:LocalDiff) {
 if(isFinalizedReadOnly.value)return
 try{flush();editor.value?.undoChange(diff)}
 catch(e){showNotice(errorMessage(e),'warning')}
}
async function locate(annotation:Annotation) {
 if(!annotation.anchor_valid||hasLocalUnsaved.value||syncState.value==='reconnecting'||locked.value)return
 active.value=annotation.id;mobileRevisions.value=false;await nextTick()
 const current=state.value?.doc.annotations.find(item=>item.id===annotation.id)
 if(current?.anchor_valid&&current.version===annotation.version&&!hasLocalUnsaved.value)editor.value?.locate(current.start,current.end)
}
async function locateRange(start:number,end:number) {
 if(hasLocalUnsaved.value||syncState.value==='reconnecting'||locked.value)return
 const revision=state.value?.doc.content_revision
 mobileRevisions.value=false;await nextTick()
 if(revision===state.value?.doc.content_revision&&!hasLocalUnsaved.value)editor.value?.locate(start,end)
}
async function locateDiff(diff:LocalDiff){mobileRevisions.value=false;await nextTick();editor.value?.locate(diff.start,diff.end)}
async function locateCard(annotationId:string) {
 active.value=annotationId
 if(isMobileViewport()){mobileRevisions.value=true;await nextTick();mobilePane.value?.scroll(annotationId)}
 else pane.value?.scroll(annotationId)
}
async function loadSwitcher() {
 switchBusy.value=true
 try{switchDocs.value=(await getDocs({page:'1',page_size:'20',q:switchQuery.value})).items}
 catch(e){showNotice(errorMessage(e),'warning')}
 finally{switchBusy.value=false}
}
function openSwitcher(){closePopover(false);flush();switcher.value=true;void loadSwitcher()}
async function switchDocument(doc:Summary) {
 switcher.value=false
 await router.push({path:docRoutePath(doc.id),query:listQuery(listState(route.query))})
}
function showHistory(){closePopover(false);flush();history.value=true}
</script>
<template>
 <Shell compact>
  <div v-if="loading" class="co-page co-empty" role="status">正在打开文档…</div>
  <div v-else-if="error" class="co-page co-alert" role="alert">{{error}}<button class="co-button" @click="load">重试</button><button class="co-button" @click="back">返回文档列表</button></div>
  <section v-else-if="state&&controller" class="co-page co-workbench co-focus" :class="{'co-wb-readonly':isFinalizedReadOnly}">
   <header class="co-wb-top" data-work-toolbar>
    <div class="co-wb-namebar">
     <button type="button" class="co-wb-ink co-wb-solo co-wb-back" aria-label="返回文档列表" title="返回文档列表" @click="back"><SourceIcon name="wb-back"/></button>
     <button type="button" class="co-wb-ink co-wb-solo co-wb-switch co-wb-desktop" aria-label="切换文档" title="切换文档" @click="openSwitcher"><SourceIcon name="wb-switch"/></button>
     <div class="co-wb-namecol">
      <input
       ref="titleInput"
       :value="state.title"
       class="co-wb-name co-title-input"
       aria-label="文档标题"
       maxlength="300"
       :readonly="isFinalizedReadOnly"
       :disabled="locked||navigating"
       @compositionstart="titleComposing=true"
       @compositionend="onTitleCompositionEnd"
       @input="onTitleInput"
      >
      <div class="co-wb-desc co-wb-desktop">
       <span v-if="isFinalizedReadOnly" class="co-wb-sealed" data-finalized-badge :title="latestFinalVersion?`已定稿 v${latestFinalVersion}`:'已定稿'">
        <SourceIcon name="wb-finalize"/><span>已定稿</span><b v-if="latestFinalVersion" data-finalized-version>v{{latestFinalVersion}}</b>
       </span>
       <div v-else class="co-wb-pop-wrap">
        <button
         ref="statusTriggerEl"
         type="button"
         class="co-wb-ink co-wb-stage"
         :class="{'co-wb-chosen':openPopover==='status'}"
         data-doc-status-trigger
         aria-haspopup="menu"
         :aria-expanded="openPopover==='status'"
         aria-label="切换文档状态"
         :title="finalizedBannerVisible?'远端已定稿，本地有未保存修改':'切换文档状态'"
         :disabled="metaBusy||finalizeBusy||locked"
         @click="toggleStatusMenu"
        >
         <span>{{finalizedBannerVisible?'待保存修订':currentStatusLabel}}</span>
         <SourceIcon name="wb-chevron"/>
        </button>
        <div v-if="openPopover==='status'&&!isMobileViewport()" ref="statusMenuEl" class="co-wb-popup co-wb-popup-left" role="menu" aria-label="文档状态" data-doc-status-menu @keydown="onPopoverMenuKeydown">
         <button type="button" role="menuitem" class="co-wb-ink" :class="{'co-wb-menu-active':state.doc.status==='pending_review'}" data-doc-status-option="pending_review" @click="saveStatusMeta('pending_review')">
          <span>待审阅</span>
         </button>
         <button type="button" role="menuitem" class="co-wb-ink" :class="{'co-wb-menu-active':state.doc.status==='revising'}" data-doc-status-option="revising" @click="saveStatusMeta('revising')">
          <span>修订中</span>
         </button>
        </div>
       </div>
       <span class="co-wb-vline" aria-hidden="true"></span>
       <div class="co-wb-pop-wrap">
        <button
         ref="folderTriggerEl"
         type="button"
         class="co-wb-ink co-wb-meta-field"
         :class="{'co-wb-chosen':openPopover==='folder'}"
         data-doc-folder-trigger
         aria-haspopup="dialog"
         :aria-expanded="openPopover==='folder'"
         :aria-label="'文件夹：'+folderSummary"
         :title="'文件夹：'+folderSummary"
         :disabled="metaBusy"
         @click="toggleFolderPopover"
        >
         <SourceIcon name="wb-folder"/><span>{{folderSummary}}</span>
        </button>
        <div v-if="openPopover==='folder'" ref="folderPopoverEl" class="co-wb-popup co-wb-popup-left co-wb-meta-popover" role="dialog" aria-label="选择文件夹" data-doc-folder-popover>
         <label class="co-wb-pop-label">所属文件夹
          <select class="co-input co-wb-pop-select" data-doc-folder-select aria-label="文档所属文件夹" :value="state.doc.folder_id||''" :disabled="metaBusy" @change="saveFolderMeta(($event.target as HTMLSelectElement).value)">
           <option value="">未归档</option>
           <option v-for="folder in folderSelectOptions" :key="folder.id" :value="folder.id">{{folder.path}}</option>
          </select>
         </label>
        </div>
       </div>
       <div class="co-wb-pop-wrap">
        <button
         ref="tagsTriggerEl"
         type="button"
         class="co-wb-ink co-wb-meta-field"
         :class="{'co-wb-chosen':openPopover==='tags'}"
         data-doc-tags-trigger
         aria-haspopup="dialog"
         :aria-expanded="openPopover==='tags'"
         :aria-label="tagsTitle"
         :title="tagsTitle"
         :disabled="metaBusy||autoTagBusy"
         @click="toggleTagsPopover"
        >
         <SourceIcon name="wb-tag"/><span>{{tagSummary}}</span>
        </button>
        <div v-if="openPopover==='tags'" ref="tagsPopoverEl" class="co-wb-popup co-wb-popup-left co-wb-tags-popover" role="dialog" aria-label="编辑标签" data-doc-tags-popover>
         <CoTagInput compact :model-value="state.doc.tags||[]" :suggestions="metaTags" :disabled="metaBusy||autoTagBusy" aria-label="编辑文档标签" data-doc-tags-input @focusin="ensureMetaTags" @update:model-value="saveTagsMeta"/>
         <button type="button" class="co-wb-ink co-wb-ai-tag-btn" data-auto-tag-btn :disabled="autoTagBusy||metaBusy||locked" @click="confirmAutoTag">
          <SourceIcon name="wb-ai-tag" :class="{'co-spin':autoTagBusy}"/><span>{{autoTagBusy?'补标中…':'AI 补标'}}</span>
         </button>
        </div>
       </div>
       <span class="co-wb-meta-field co-wb-origin" data-doc-source :title="docSourceLabel">
        <SourceIcon name="wb-source"/><span>来源 {{docSourceLabel}}</span>
       </span>
      </div>
     </div>
     <div class="co-wb-mobile">
      <button type="button" class="co-wb-ink co-wb-save" :class="{'co-wb-save-warn':saveStatusKind==='warn'}" :disabled="locked||state.saving||overwriteBusy||reloadBusy" :aria-label="saveStatusLabel+'，点击保存'" :title="saveStatusLabel" @click="onSaveStatusClick">
       <SourceIcon :name="saveStatusKind==='warn'?'docs-warning':saveStatusKind==='dirty'?'docs-save':'wb-saved'"/><span>{{saveStatusLabel}}</span>
      </button>
     </div>
    </div>
    <div class="co-wb-actions">
     <div class="co-wb-desktop">
      <button type="button" class="co-wb-ink co-wb-save" :class="{'co-wb-save-warn':saveStatusKind==='warn'}" data-save-status :disabled="locked||state.saving||overwriteBusy||reloadBusy" :aria-label="saveStatusLabel+'，手动保存'" :title="saveStatusLabel" @click="onSaveStatusClick">
       <SourceIcon :name="saveStatusKind==='warn'?'docs-warning':saveStatusKind==='dirty'?'docs-save':'wb-saved'"/><span>{{saveStatusLabel}}</span>
      </button>
     </div>
     <div class="co-wb-mobile co-wb-pop-wrap">
      <span v-if="isFinalizedReadOnly" class="co-wb-sealed" data-mobile-finalized-badge :title="latestFinalVersion?`已定稿 v${latestFinalVersion}`:'已定稿'">
       <span>已定稿</span><b v-if="latestFinalVersion">v{{latestFinalVersion}}</b>
      </span>
      <button
       v-else
       type="button"
       class="co-wb-ink co-wb-stage"
       data-mobile-status-trigger
       aria-haspopup="menu"
       :aria-expanded="openPopover==='status'"
       :disabled="metaBusy||finalizeBusy||locked"
       aria-label="切换文档状态"
       @click="toggleStatusMenu"
      >
       <span>{{finalizedBannerVisible?'待保存修订':currentStatusLabel}}</span>
       <SourceIcon name="wb-chevron"/>
      </button>
      <div v-if="openPopover==='status'&&isMobileViewport()&&!isFinalizedReadOnly" class="co-wb-popup co-wb-popup-left co-wb-mobile" role="menu" aria-label="文档状态" data-mobile-status-menu @keydown="onPopoverMenuKeydown">
       <button type="button" role="menuitem" class="co-wb-ink" :class="{'co-wb-menu-active':state.doc.status==='pending_review'}" data-doc-status-option="pending_review" @click="saveStatusMeta('pending_review')">
        <span>待审阅</span>
       </button>
       <button type="button" role="menuitem" class="co-wb-ink" :class="{'co-wb-menu-active':state.doc.status==='revising'}" data-doc-status-option="revising" @click="saveStatusMeta('revising')">
        <span>修订中</span>
       </button>
      </div>
     </div>
     <div class="co-wb-modes" role="group" aria-label="视图切换">
      <button type="button" class="co-wb-ink co-wb-tab" aria-label="编辑视图" :aria-pressed="!source" @click="source=false">{{isFinalizedReadOnly?'正文':'编辑'}}</button>
      <button type="button" class="co-wb-ink co-wb-tab" aria-label="Markdown 源码" :aria-pressed="source" @click="source=true">源码</button>
     </div>
     <span class="co-wb-vline co-wb-desktop" aria-hidden="true"></span>
     <button type="button" class="co-wb-ink co-wb-solo co-wb-desktop" data-history-btn aria-label="历史版本" title="历史版本" :disabled="locked" @click="showHistory"><SourceIcon name="wb-history"/></button>
     <div class="co-wb-pop-wrap">
      <button
       ref="moreTriggerEl"
       type="button"
       class="co-wb-ink co-wb-more"
       :class="{'co-wb-chosen':openPopover==='more'||mobileMoreOpen}"
       data-more-menu-trigger
       aria-haspopup="menu"
       :aria-expanded="openPopover==='more'||mobileMoreOpen"
       aria-label="更多操作"
       title="更多操作"
       @click="toggleMoreMenu"
      >
       <SourceIcon name="wb-more"/><span>更多</span>
      </button>
      <div v-if="openPopover==='more'" ref="moreMenuEl" class="co-wb-popup co-wb-desktop" role="menu" aria-label="更多操作" data-more-menu @keydown="onPopoverMenuKeydown">
       <button type="button" role="menuitem" class="co-wb-ink" data-copy-link-btn @click="copyLink"><SourceIcon name="wb-link"/><span>复制链接</span></button>
       <button type="button" role="menuitem" class="co-wb-ink" data-copy-clean-btn @click="copyCleanMarkdown"><SourceIcon :name="copiedClean?'check':'wb-copy-clean'"/><span>{{copiedClean?'已复制':'复制纯净 MD'}}</span></button>
       <button type="button" role="menuitem" class="co-wb-ink" data-download-btn @click="openDownloadModal"><SourceIcon name="wb-download"/><span>下载 .md</span></button>
       <div class="co-wb-sync">
        <span data-sync-status :data-sync-state="syncState" :title="syncStatusTitle">{{syncStatusLabel}}</span>
        <button type="button" class="co-wb-ink co-wb-sync-refresh" data-manual-refresh aria-label="手动刷新同步状态" title="手动刷新同步状态" :disabled="manualRefreshing" @click="manualRefresh">
         <SourceIcon name="wb-sync" :class="{'co-spin':syncState==='checking'||manualRefreshing}"/><span>刷新</span>
        </button>
       </div>
      </div>
     </div>
     <button
      v-if="isFinalizedReadOnly"
      type="button"
      class="co-wb-ink co-wb-act"
      data-reopen-btn
      :disabled="finalizeBusy||metaBusy||locked"
      @click="resumeRevising"
     >
      <span><SourceIcon name="wb-revise"/>{{finalizeBusy?'处理中…':'继续修订'}}</span>
     </button>
     <button
      v-else
      type="button"
      class="co-wb-ink co-wb-act"
      data-finalize-btn
      :disabled="finalizeBusy||metaBusy||locked"
      @click="requestFinalize"
     >
      <span><SourceIcon name="wb-finalize"/>{{finalizeBusy?'定稿中…':'确认定稿'}}</span>
     </button>
    </div>
   </header>
   <div v-if="state.error||state.conflict" class="co-alert" role="alert"><p>{{state.error}}</p><div class="co-actions"><button class="co-button" @click="copyLocal">复制本地稿</button><button v-if="state.conflict" class="co-button co-primary" data-overwrite-local-btn :disabled="overwriteBusy" @click="overwriteLocalContent">{{overwriteBusy?'保存中…':'用本地覆盖保存'}}</button><button v-if="state.conflict" class="co-button" @click="reloadConfirm=true">对照并加载服务器版本</button><button v-else class="co-button" @click="safely(()=>controller!.save())">重试保存</button></div></div>
   <div v-if="finalizedBannerVisible&&!state.remoteContentChanged" class="co-sync-banner" data-remote-finalized-banner role="status">
    <span class="co-sync-banner-text"><SourceIcon name="docs-warning"/><span>文档已定稿，本地未保存修改已保留；请保存或继续修订后再核对定稿</span></span>
   </div>
   <div v-if="state.remoteContentChanged&&!state.conflict&&!state.remoteContentIgnored" class="co-sync-banner" data-remote-content-banner role="status">
    <span class="co-sync-banner-text"><SourceIcon name="docs-warning"/><span>正文已在别处更新，本地未保存修改已保留（自动保存已暂停）</span></span>
    <div class="co-sync-banner-actions">
     <button type="button" class="co-button co-sync-overwrite-btn" data-overwrite-local-btn :disabled="locked||overwriteBusy" @click="overwriteLocalContent"><SourceIcon name="docs-save"/>{{overwriteBusy?'保存中…':'用本地覆盖保存'}}</button>
     <button type="button" class="co-button co-sync-load-btn" data-load-latest-btn :disabled="locked||overwriteBusy" @click="requestLoadLatest"><SourceIcon name="docs-retry"/>载入最新版本</button>
     <button type="button" class="co-button co-sync-keep-btn" data-dismiss-remote-banner :disabled="locked||overwriteBusy" @click="dismissRemoteBanner">先保留本地继续编辑</button>
    </div>
   </div>
   <div v-else-if="state.remoteContentChanged&&!state.conflict&&state.remoteContentIgnored" class="co-sync-banner co-sync-banner-paused" data-autosave-paused-banner role="status">
    <span class="co-sync-banner-text"><SourceIcon name="docs-warning"/><span>已忽略远端新版本，自动保存已暂停 — 本地修改仅保存在当前页面</span></span>
    <div class="co-sync-banner-actions">
     <button type="button" class="co-button co-sync-overwrite-btn" data-overwrite-local-btn :disabled="locked||overwriteBusy" @click="overwriteLocalContent"><SourceIcon name="docs-save"/>{{overwriteBusy?'保存中…':'用本地覆盖保存'}}</button>
     <button type="button" class="co-button co-sync-load-btn" data-load-latest-btn :disabled="locked||overwriteBusy" @click="requestLoadLatest"><SourceIcon name="docs-retry"/>载入最新</button>
    </div>
   </div>
   <div v-if="syncState==='reconnecting'" class="co-sync-banner co-sync-banner-paused" data-sync-reconnecting-banner role="status">
    <span class="co-sync-banner-text"><SourceIcon name="docs-warning"/><span>同步异常，正在自动重连</span></span>
    <button type="button" class="co-button co-sync-load-btn" :disabled="manualRefreshing" @click="manualRefresh">重试刷新</button>
   </div>
   <div v-if="unreadProposalList.length" class="co-wb-incoming-row" data-incoming-proposal-hint role="status">
    <button type="button" class="co-unread-hint-btn" data-jump-incoming-proposal @click="jumpToIncomingProposal">
     <SourceIcon name="docs-comment"/><span>收到 {{unreadProposalList.length}} 条新修订提案 · 查看</span>
    </button>
   </div>
   <p v-if="notice" class="co-notice" :class="{'co-notice-warn':noticeTone==='warning'}" :role="noticeTone==='warning'?'alert':'status'">{{notice}}</p>
   <div v-if="state.doc.organization_suggestion" class="co-undo-banner">
    <span>AI 提议了标签和分类</span>
    <button type="button" class="co-button" @click="organizationPrompt=true;applySuggestedTags=true;applySuggestedFolder=false">查看建议</button>
   </div>
   <div v-if="state.doc.reference_source_count" class="co-undo-banner">
    <span>起草参考 {{state.doc.reference_source_count}} 篇定稿</span>
    <button type="button" class="co-button" @click="showSources">来源清单</button>
   </div>
   <div v-if="lastUndo&&!isFinalized" class="co-undo-banner" data-undo-banner role="status">
    <span class="co-undo-text"><SourceIcon name="docs-done"/><span>{{lastUndo.label}}</span></span>
    <div class="co-undo-actions">
     <button type="button" class="co-button co-undo-btn" data-undo-step :disabled="locked||finalizeBusy||isFinalized" @click="undoLastAccept"><SourceIcon name="docs-undo"/>撤销此步</button>
     <button type="button" class="co-icon co-undo-dismiss" data-undo-dismiss aria-label="关闭撤销提示" @click="lastUndo=null"><SourceIcon name="docs-close"/></button>
    </div>
   </div>
   <textarea v-if="copyFallback" :value="copyFallback" readonly class="co-input co-copy-fallback" aria-label="手动复制内容" @focus="($event.target as HTMLTextAreaElement).select()"></textarea>
   <div class="co-work-grid">
    <main class="co-canvas">
     <CoEditor ref="editor" :md="state.md" :base-md="state.doc.base_content_md" :json="state.json" :source="source" :annotations="state.doc.annotations" :mark-semantics="effectiveMarkSemantics" :disabled="state.busy||state.conflict||state.reloading||navigating" :readonly="isFinalizedReadOnly" :mobile-revisions-count="cardCount" :suspend="suspended" @change="edit" @pending-change="controller.setPendingInput($event)" @annotate="annotate" @insert="insert" @locate="locateCard" @selection-change="hasSelection=$event" @message="showNotice($event,'warning')" @open-revisions="mobileRevisions=true"/>
    </main>
    <aside class="co-desktop-revisions">
     <CoRevisionPane ref="pane" :model-catalog="modelCatalog" :doc="state.doc" :diffs="diffs" :busy="state.busy" :streaming="state.streaming" :conflict="state.conflict" :readonly="isFinalizedReadOnly" :active="active" :has-selection="hasSelection" :locate-blocked="hasLocalUnsaved||syncState==='reconnecting'" :unread-ids="unreadProposalSet" :skipped-hunks-map="sharedSkippedHunks" :unselected-hunks-map="sharedUnselectedHunks" :full-doc-plans-cache="sharedFullDocPlans" @locate="locate" @locate-range="locateRange" @locate-diff="locateDiff" @undo="undo" @baseline="confirmBaseline=true" @save="annotationPatch" @revise="revise" @polish="polish" @remove="deleteAnnotation=$event" @accept="decide($event,'accept')" @partial-accept="partialAccept" @reject="decide($event,'reject')" @batch="batch" @reanchor="reanchor" @copy="copy" @handwrite="handwrite" @annotate="annotate()" @mark-read="markProposalRead" @resume-revising="resumeRevising" :handoffs="handoffRounds" :handoff-blocked="handoffBlocked" @handoff="handoffModal={ids:$event}" @open-handoff="openHandoff"/>
    </aside>
   </div>
   <CoModal v-if="mobileMoreOpen" title="更多操作" drawer dialog-class="co-wb-sheet-dialog" @close="mobileMoreOpen=false">
    <div class="co-wb-sheet-list" data-more-sheet>
     <button type="button" class="co-wb-ink" data-mobile-history-btn @click="openHistoryFromMobile"><SourceIcon name="wb-history"/><span>历史版本</span><SourceIcon name="wb-next" class="co-wb-sheet-arrow"/></button>
     <button type="button" class="co-wb-ink" data-mobile-switcher-btn @click="openSwitcherFromMobile"><SourceIcon name="wb-switch"/><span>切换文档</span><SourceIcon name="wb-next" class="co-wb-sheet-arrow"/></button>
     <button type="button" class="co-wb-ink" data-mobile-info-btn @click="openMobileInfo"><SourceIcon name="wb-info"/><span>文档信息</span><small>文件夹、标签、来源</small><SourceIcon name="wb-next" class="co-wb-sheet-arrow"/></button>
     <hr class="co-wb-sheet-hr">
     <button type="button" class="co-wb-ink" data-copy-link-btn @click="copyLink"><SourceIcon name="wb-link"/><span>复制链接</span></button>
     <button type="button" class="co-wb-ink" data-copy-clean-btn @click="copyCleanMarkdown"><SourceIcon :name="copiedClean?'check':'wb-copy-clean'"/><span>{{copiedClean?'已复制':'复制纯净 MD'}}</span></button>
     <button type="button" class="co-wb-ink" data-download-btn @click="openDownloadModal"><SourceIcon name="wb-download"/><span>下载 .md</span></button>
     <div class="co-wb-sync">
      <span data-sync-status :data-sync-state="syncState" :title="syncStatusTitle">{{syncStatusLabel}}</span>
      <button type="button" class="co-wb-ink co-wb-sync-refresh" data-manual-refresh aria-label="手动刷新同步状态" :disabled="manualRefreshing" @click="manualRefresh">
       <SourceIcon name="wb-sync" :class="{'co-spin':syncState==='checking'||manualRefreshing}"/><span>刷新</span>
      </button>
     </div>
    </div>
   </CoModal>
   <CoModal v-if="mobileInfoOpen" title="文档信息" drawer dialog-class="co-wb-sheet-dialog" @close="mobileInfoOpen=false">
    <div class="co-wb-sheet-list" data-mobile-doc-info-sheet>
     <label class="co-wb-info-row">
      <span class="co-wb-info-head"><SourceIcon name="wb-folder"/><span>文件夹</span></span>
      <select class="co-input co-wb-pop-select" data-doc-folder-select aria-label="文档所属文件夹" :value="state.doc.folder_id||''" :disabled="metaBusy" @change="saveFolderMeta(($event.target as HTMLSelectElement).value)">
       <option value="">未归档</option>
       <option v-for="folder in folderSelectOptions" :key="folder.id" :value="folder.id">{{folder.path}}</option>
      </select>
     </label>
     <div class="co-wb-info-row">
      <span class="co-wb-info-head"><SourceIcon name="wb-tag"/><span>标签</span></span>
      <CoTagInput compact :model-value="state.doc.tags||[]" :suggestions="metaTags" :disabled="metaBusy||autoTagBusy" aria-label="编辑文档标签" data-doc-tags-input @focusin="ensureMetaTags" @update:model-value="saveTagsMeta"/>
     </div>
     <button type="button" class="co-wb-ink co-wb-info-ai-btn" data-auto-tag-btn :disabled="autoTagBusy||metaBusy||locked" @click="confirmAutoTag">
      <SourceIcon name="wb-ai-tag" :class="{'co-spin':autoTagBusy}"/><span>{{autoTagBusy?'补标中…':'AI 补标'}}</span>
     </button>
     <hr class="co-wb-sheet-hr">
     <div class="co-wb-static" data-mobile-doc-source :title="docSourceLabel">
      <SourceIcon name="wb-source"/><span>来源</span><span class="co-wb-static-val">{{docSourceLabel}}</span>
     </div>
    </div>
   </CoModal>
   <CoModal v-if="mobileRevisions" title="修订记录" drawer revision @close="mobileRevisions=false">
    <CoRevisionPane ref="mobilePane" compact :model-catalog="modelCatalog" :doc="state.doc" :diffs="diffs" :busy="state.busy" :streaming="state.streaming" :conflict="state.conflict" :readonly="isFinalizedReadOnly" :active="active" :has-selection="hasSelection" :locate-blocked="hasLocalUnsaved||syncState==='reconnecting'" :unread-ids="unreadProposalSet" :skipped-hunks-map="sharedSkippedHunks" :unselected-hunks-map="sharedUnselectedHunks" :full-doc-plans-cache="sharedFullDocPlans" @locate="locate" @locate-range="locateRange" @locate-diff="locateDiff" @undo="undo" @baseline="confirmBaseline=true" @save="annotationPatch" @revise="revise" @polish="polish" @remove="deleteAnnotation=$event" @accept="decide($event,'accept')" @partial-accept="partialAccept" @reject="decide($event,'reject')" @batch="batch" @reanchor="reanchor" @copy="copy" @handwrite="handwrite" @annotate="annotate()" @mark-read="markProposalRead" @resume-revising="resumeRevising" :handoffs="handoffRounds" :handoff-blocked="handoffBlocked" @handoff="handoffModal={ids:$event}" @open-handoff="openHandoff"/>
   </CoModal>
   <CoHandoff v-if="handoffModal" :doc="state.doc" :rounds="handoffRounds" :initial-ids="handoffModal.ids"
    :initial-round="handoffModal.round" :blocked="handoffBlocked" :decide="reviewHandoff"
    @updated="updateHandoff" @close="handoffModal=null" @locate="locate"/>
   <CoHistory v-if="history" :controller="controller" :finalize-busy="finalizeBusy" @close="history=false" @restored="lastUndo=null"/>
   <CoModal v-if="sourceDrawer" title="来源清单" drawer @close="sourceDrawer=false">
    <p v-if="sourceError" class="co-alert" role="alert">{{sourceError}}</p>
    <p v-else-if="!sourceList.length" class="co-muted" role="status">正在读取来源…</p>
    <article v-for="source in sourceList" :key="source.position" class="co-ref-source">
     <strong>{{source.title}} · v{{source.version_no}}</strong>
     <p class="co-muted">{{new Date(source.finalized_at).toLocaleString()}} 定稿 · {{referencePurpose(source.purpose)}} · {{source.part_count}} 段</p>
     <button type="button" class="co-text-button" @click="sourcePreview=source">查看原文</button>
    </article>
   </CoModal>
   <CoReferencePreview v-if="sourcePreview" :doc-id="sourcePreview.doc_id" :snapshot-id="sourcePreview.snapshot_id" @close="sourcePreview=null"/>
   <CoModal v-if="organizeConfirm" title="AI 补标" @close="organizeConfirm=undefined">
    <p>将额外调用一次 {{organizeConfirm.label}}，发送标题和正文摘录到 {{organizeConfirm.base_url}}。</p>
    <template #footer><button class="co-button" type="button" @click="organizeConfirm=undefined">取消</button><button class="co-button co-primary" type="button" data-confirm-auto-tag :disabled="locked" @click="runAutoTag">确认补标</button></template>
   </CoModal>
   <CoModal v-if="organizationPrompt&&state.doc.organization_suggestion" title="标签与分类建议" @close="organizationPrompt=false">
    <label v-if="state.doc.organization_suggestion.tags.length" class="co-model-toggle">
     <input v-model="applySuggestedTags" type="checkbox">添加标签 {{state.doc.organization_suggestion.tags.join('、')}}
    </label>
    <label v-if="state.doc.organization_suggestion.folder_path" class="co-model-toggle">
     <input v-model="applySuggestedFolder" type="checkbox" :disabled="!!state.doc.folder_id">归档到 {{state.doc.organization_suggestion.folder_path}}
    </label>
    <template #footer><button class="co-button" type="button" :disabled="locked" @click="decideOrganization(false)">忽略建议</button><button class="co-button co-primary" type="button" :disabled="locked" @click="decideOrganization(true)">采纳所选</button></template>
   </CoModal>
   <CoModal v-if="pendingFinalize" title="仍有未处理修订项" @close="closePendingFinalize">
    <div data-finalize-pending-modal>
     <p style="margin-top:0">当前文档还有 <strong>{{pendingFinalize.pendingCount}}</strong> 条未处理项<template v-if="pendingFinalize.openCount||pendingFinalize.proposedCount">（待处理批注 {{pendingFinalize.openCount}} 条、待验收建议 {{pendingFinalize.proposedCount}} 条）</template>。</p>
     <p class="co-muted">确认定稿不会自动采纳、驳回或丢弃这些批注与建议，只会将当前标题和正文留存为定稿版本。</p>
     <p v-if="pendingFinalize.stale" class="co-alert" role="alert" data-finalize-pending-stale>文档内容或待处理项已发生变化，本次确认已失效，请返回复查后重新定稿。</p>
    </div>
    <template #footer>
     <button type="button" class="co-button" :disabled="finalizeBusy" @click="closePendingFinalize">返回处理</button>
     <button type="button" class="co-button co-primary" data-confirm-finalize-pending :disabled="finalizeBusy||pendingFinalize.stale" @click="confirmFinalizePending">{{finalizeBusy?'定稿中…':'仍按当前正文定稿'}}</button>
    </template>
   </CoModal>
   <CoModal v-if="downloadOpen" title="下载 Markdown" @close="!downloadBusy&&(downloadOpen=false)">
    <div data-download-modal>
     <p class="co-muted" style="margin-top:0">选择导出的 Markdown 内容格式：</p>
     <div class="co-download-options" role="radiogroup" aria-label="下载格式">
      <label class="co-download-option" :class="{'co-current':downloadStripMarks}">
       <input type="radio" name="download-mode" :checked="downloadStripMarks" @change="downloadStripMarks=true">
       <span><strong>纯净 Markdown（推荐）</strong><small>自动剥离红黄绿等审阅彩标与内部注释，保留完整排版与加粗/斜体/删除线。</small></span>
      </label>
      <label class="co-download-option" :class="{'co-current':!downloadStripMarks}">
       <input type="radio" name="download-mode" :checked="!downloadStripMarks" @change="downloadStripMarks=false">
       <span><strong>保留审阅标记</strong><small>以 HTML 样式保留标红、高亮、下划线与波浪线，适合继续审校存档。</small></span>
      </label>
     </div>
    </div>
    <template #footer><button type="button" class="co-button" :disabled="downloadBusy" @click="downloadOpen=false">取消</button><button type="button" class="co-button co-primary" data-download-confirm :disabled="downloadBusy" @click="confirmDownload"><SourceIcon name="download"/>{{downloadBusy?'准备中…':'确认下载'}}</button></template>
   </CoModal>
   <CoModal v-if="annotationDialog" :title="reanchoring?'重新锚定批注':annotationKind==='insert'?'在此处插入内容':'添加批注'" @close="!dialogBusy&&(annotationDialog=false)">
    <form id="co-annotation-form" class="co-form" @submit.prevent="submitAnnotation()"><p v-if="anchorRange?.quote_text" class="co-annotation-quote">{{anchorRange.quote_text}}</p><label v-if="annotationKind!=='insert'&&!reanchoring">动作<select v-model="annotationKind" class="co-input"><option value="modify">修改</option><option value="delete">删除</option></select></label>
     <div v-if="annotationKind==='insert'&&!reanchoring" class="co-tabs"><button type="button" class="co-button" :class="{'co-current':!handwriting}" @click="handwriting=false">交给 AI 插入</button><button type="button" class="co-button" :class="{'co-current':handwriting}" @click="handwriting=true">我直接手写</button></div>
     <div v-if="annotationKind!=='insert'&&!reanchoring" class="co-intent-pills" role="group" aria-label="快捷修改意图"><button v-for="intent in quickIntents" :key="intent" type="button" class="co-button co-intent-pill" :class="{'co-current':instruction.trim()===intent}" :aria-pressed="instruction.trim()===intent" @click="applyQuickIntent(intent)">{{intent}}</button></div>
     <label v-if="handwriting">直接插入正文<textarea v-model="handwritten" class="co-input" rows="7" required></textarea></label><label v-else>{{reanchoring?'原有意见':'修改意见'}}<textarea ref="instructionInput" v-model="instruction" class="co-input" rows="5" :required="!reanchoring" placeholder="说明要改什么，未批注的区域会保持原样"></textarea></label>
     <p v-if="reanchoring" class="co-warning">确认将这条批注精确绑定到当前选区。已有建议需重新核对。</p><p v-if="dialogError" class="co-alert" role="alert">{{dialogError}}</p>
    </form>
    <template #footer><button class="co-button" :disabled="dialogBusy" @click="annotationDialog=false">取消</button><button type="submit" form="co-annotation-form" class="co-button co-primary" :disabled="dialogBusy">{{dialogBusy?'保存中…':handwriting?'插入正文':reanchoring?'确认重新锚定':'仅保存批注'}}</button><button v-if="!handwriting&&!reanchoring" class="co-button" :disabled="dialogBusy||!instruction.trim()" @click="submitAnnotation(true)">立即让 AI 改这条</button></template>
   </CoModal>
   <CoModal v-if="confirmBaseline" title="保存为新基准版本？" @close="confirmBaseline=false"><p>当前 {{diffs.length}} 处手动修改会存入历史版本，下一轮从当前正文开始对比。批注与待验收建议继续保留。</p><template #footer><button class="co-button" @click="confirmBaseline=false">取消</button><button class="co-button co-primary" :disabled="locked" @click="baseline">确认并保存</button></template></CoModal>
   <CoModal v-if="deleteAnnotation" title="删除这条批注？" @close="deleteAnnotation=null"><p>将删除批注意见和关联建议，保留正文。</p><template #footer><button class="co-button" @click="deleteAnnotation=null">取消</button><button class="co-button co-destructive" :disabled="locked" @click="removeAnnotation">删除批注</button></template></CoModal>
   <CoModal v-if="loadLatestConfirm" title="确认载入最新版本？" @close="closeLoadLatestConfirm">
    <div data-load-latest-modal>
     <p class="co-warning">当前存在尚未保存的本地修改。直接载入将<strong>丢弃本地未保存修改</strong>并替换为服务器最新版本，建议先备份。</p>
     <div class="co-actions" style="margin-top:12px">
      <button type="button" class="co-button" data-copy-local-before-load @click="copyLocalBeforeLoad"><SourceIcon name="docs-copy"/>先复制我的本地正文</button>
      <span v-if="loadLatestBackedUp" class="co-notice" role="status">已复制本地正文</span>
     </div>
    </div>
    <template #footer><button type="button" class="co-button" @click="closeLoadLatestConfirm">取消，保留本地</button><button type="button" class="co-button co-destructive" data-confirm-load-latest :disabled="reloadBusy" @click="loadLatestContent">{{reloadBusy?'载入中…':'确认丢弃本地未保存修改并载入最新版本'}}</button></template>
   </CoModal>
   <CoModal v-if="reloadConfirm" title="处理版本冲突" wide @close="closeReloadConfirm"><p>本地稿仍保留在下方。复制并确认保留后，才会加载服务器版本，也可直接用本地内容覆盖保存。</p><div class="co-conflict-grid"><label>本地稿<textarea :value="state.md" class="co-input co-mono" rows="12" readonly @focus="($event.target as HTMLTextAreaElement).select()"></textarea></label><label>服务器稿<textarea :value="state.remote?.content_md||'暂未读取，请重新加载页面前先复制本地稿'" class="co-input co-mono" rows="12" readonly></textarea></label></div><label class="co-check-label"><input v-model="keptLocal" type="checkbox">我已保留需要的本地内容</label><template #footer><button class="co-button" @click="closeReloadConfirm">继续保留本地稿</button><button class="co-button" data-overwrite-local-btn :disabled="overwriteBusy||reloadBusy" @click="overwriteLocalContent">{{overwriteBusy?'保存中…':'用本地覆盖保存'}}</button><button class="co-button co-primary" :disabled="!keptLocal||reloadBusy" @click="reloadServer">{{reloadBusy?'载入中…':'加载服务器版本'}}</button></template></CoModal>
   <CoModal v-if="switcher" title="切换文档" drawer @close="switcher=false"><form class="co-inline-form" @submit.prevent="loadSwitcher"><input v-model="switchQuery" class="co-input" placeholder="搜索标题" aria-label="搜索要切换的文档"><button class="co-button" :disabled="switchBusy">搜索</button></form><p v-if="switchBusy" role="status">正在加载…</p><button v-for="item in switchDocs" :key="item.id" class="co-switch-item" :class="{'co-current':item.id===id}" @click="switchDocument(item)"><SourceIcon name="docs-document"/>{{item.title}}</button><button class="co-button" @click="back">查看完整文档列表</button></CoModal>
  </section>
 </Shell>
</template>
