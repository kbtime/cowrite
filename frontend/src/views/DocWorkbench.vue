<script setup lang="ts">
import {computed,nextTick,onBeforeUnmount,onMounted,reactive,ref,shallowRef,watch} from 'vue'
import {onBeforeRouteLeave,onBeforeRouteUpdate,useRoute,useRouter} from 'vue-router'
import Shell from '../components/AppShell.vue'
import {ApiError,errorMessage,request} from '../api'
import {SourceIcon} from '../source'
import CoEditor from '../workbench/CoEditor.vue'
import CoModal from '../workbench/CoModal.vue'
import CoTagInput from '../workbench/CoTagInput.vue'
import CoRevisionPane,{type FullDocPlan} from '../workbench/CoRevisionPane.vue'
import CoHistory from '../workbench/CoHistory.vue'
import {autoTagDoc,docPath,downloadDocUrl,getDoc,getDocs,getDocSync,getFolders,getMarkSemantics,patchDocMeta,patchDocStatus} from '../workbench/api'
import {cpSlice,manualDiffs,undoDiff,type LocalDiff} from '../workbench/diff'
import {listQuery,listState} from '../workbench/list'
import {createLivePoller} from '../workbench/liveSync'
import {markSemanticsFromList,resolveMarkSemanticsMap} from '../workbench/markSemantics'
import {stripReviewMarks} from '../workbench/markdownClean'
import {documentSession,type DocumentSession} from '../workbench/session'
import {docRoutePath,publicBaseUrl} from '../runtimeConfig'
import {resolveDocSourceLabel,sourceIcons,type Annotation,type Doc,type DocStatus,type Folder,type MarkSemanticsMap,type Model,type Summary} from '../workbench/types'
const reviewUrl=(doc:Doc)=>/^https?:\/\//.test(doc.review_url||'')?doc.review_url:`${publicBaseUrl()}${docRoutePath(doc.id)}`
import '../workbench/cowrite.css'
const route=useRoute(),router=useRouter(),id=String(route.params.docId||route.params.id||'')
const controller=shallowRef<DocumentSession>(),state=computed(()=>controller.value?.state)
const docSourceLabel=computed(()=>state.value?resolveDocSourceLabel(state.value.doc):'')
const fetchedMarkSemantics=ref<MarkSemanticsMap|null>(null)
const effectiveMarkSemantics=computed(()=>resolveMarkSemanticsMap(fetchedMarkSemantics.value??state.value?.doc.mark_semantics))
const error=ref(''),notice=ref(''),noticeTone=ref<'info'|'warning'>('info'),loading=ref(true),source=ref(false),history=ref(false),downloadOpen=ref(false),downloadStripMarks=ref(true),downloadBusy=ref(false),copiedClean=ref(false),mobileRevisions=ref(false),switcher=ref(false),active=ref(''),hasSelection=ref(false)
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
const metaFolders=ref<Folder[]>([]),metaTags=ref<string[]>([]),metaBusy=ref(false),autoTagBusy=ref(false),foldersLoaded=ref(false),tagsLoaded=ref(false)
let cleanCopyTimer:ReturnType<typeof setTimeout>|undefined
async function copyCleanMarkdown() {
 if(!state.value)return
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
function openDownloadModal(){flush();downloadStripMarks.value=true;downloadOpen.value=true}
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
async function saveStatusMeta(nextStatus:string) {
 const session=controller.value;if(!session||metaBusy.value||locked.value)return
 if(nextStatus!=='pending_review'&&nextStatus!=='revising'&&nextStatus!=='finalized')return
 metaBusy.value=true
 try{
  const updated=await patchDocStatus(session.state.doc.id,nextStatus as DocStatus)
  session.mergeDocMeta(updated,addUnreadProposals)
  if(updated.content_revision>session.state.doc.content_revision&&!session.state.dirty&&!session.state.pendingInput)poller.triggerNow()
  const labels:Record<DocStatus,string>={pending_review:'待审阅',revising:'修订中',finalized:'已定稿'}
  showNotice('状态已更新为「'+labels[nextStatus as DocStatus]+'」')
 }catch(e){showNotice(errorMessage(e),'warning')}
 finally{metaBusy.value=false}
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
async function runAutoTag() {
 const session=controller.value;if(!session||autoTagBusy.value||metaBusy.value||locked.value)return
 autoTagBusy.value=true
 try{
  const result=await autoTagDoc(session.state.doc.id,'merge')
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
const locked=computed(()=>!!state.value&&(state.value.busy||state.value.streaming||state.value.conflict))
const cardCount=computed(()=>diffs.value.length+(state.value?.doc.annotations.length||0))
const suspended=computed(()=>annotationDialog.value||history.value||downloadOpen.value||mobileRevisions.value||switcher.value||confirmBaseline.value||!!deleteAnnotation.value||reloadConfirm.value||loadLatestConfirm.value)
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
   sync=await getDocSync(session.state.doc.id,session.state.doc.content_revision,session.state.doc.sync_version,signal)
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
  if(!sync.content_changed&&sync.meta_changed){
   if(sync.content_revision<session.state.doc.content_revision)return
   const {newProposedIds,orgChanged,statusChanged}=session.applyMetaSync(sync,addUnreadProposals)
   if(foldersLoaded.value&&sync.folder_id&&!metaFolders.value.some(f=>f.id===sync.folder_id))foldersLoaded.value=false
   if(manual){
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
     if(manual){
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
   const locallyDirty=session.state.dirty||session.state.pendingInput||!!editor.value?.hasPendingSource?.()||annotationDialog.value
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
function flush(){editor.value?.flush()}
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
onMounted(()=>{void load();window.addEventListener('keydown',hotkey);window.addEventListener('beforeunload',beforeUnload);document.addEventListener('visibilitychange',onVisibilityChange)})
onBeforeUnmount(()=>{stopAfterEach();clearTimeout(cleanCopyTimer);clearTimeout(diffTimer);poller.stop();controller.value?.dispose();window.removeEventListener('keydown',hotkey);window.removeEventListener('beforeunload',beforeUnload);document.removeEventListener('visibilitychange',onVisibilityChange)})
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
 const range=selectedRange();if(!range)return
 mobileRevisions.value=false
 anchorRange.value=range;anchorContent.value=state.value!.md
 annotationKind.value=intent==='删除此段'?'delete':'modify';instruction.value=intent
 handwriting.value=false;handwritten.value='';existing.value=null;reanchoring.value=false;dialogError.value='';annotationDialog.value=true
}
function insert(range:Range) {
 flush();anchorRange.value=range;anchorContent.value=state.value!.md
 annotationKind.value='insert';instruction.value='';handwriting.value=false;handwritten.value='';existing.value=null;reanchoring.value=false;dialogError.value='';annotationDialog.value=true
}
function handwrite(annotation:Annotation){
 existing.value=annotation;anchorRange.value={start:annotation.start,end:annotation.end,quote_text:''};anchorContent.value=state.value!.md
 annotationKind.value='insert';instruction.value=annotation.instruction;handwriting.value=true;handwritten.value='';reanchoring.value=false;dialogError.value='';mobileRevisions.value=false;annotationDialog.value=true
}
function reanchor(annotation:Annotation){
 const range=selectedRange();if(!range)return
 existing.value=annotation;anchorRange.value=annotation.kind==='insert'?{start:range.end,end:range.end,quote_text:''}:range
 anchorContent.value=state.value!.md;annotationKind.value=annotation.kind as 'modify'|'delete'|'insert';instruction.value=annotation.instruction;handwriting.value=false;reanchoring.value=true;dialogError.value='';mobileRevisions.value=false;annotationDialog.value=true
}
async function submitAnnotation(runAI=false) {
 const session=controller.value,range=anchorRange.value
 if(!session||!range||dialogBusy.value)return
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
  if(runAI&&createdId)await session.stream([createdId],'fast')
 }catch(e){dialogError.value=errorMessage(e)}
 finally{dialogBusy.value=false}
}
async function annotationPatch(annotation:Annotation,instructionText:string) {
 const session=controller.value;if(!session)return
 await safely(()=>session.mutation(doc=>request<Doc>(docPath(id)+'/annotations/'+encodeURIComponent(annotation.id),{method:'PATCH',body:{revision:doc.revision,content_revision:doc.content_revision,instruction:instructionText}}),{localErrors:true}))
}
async function revise(ids:string[],model:Model,followUp='',instructionText?:string) {
 const session=controller.value;if(!session)return
 await safely(async()=>{
  if(ids.length===1&&instructionText!==undefined){
   const ann=session.state.doc.annotations.find(item=>item.id===ids[0])
   if(ann&&ann.instruction!==instructionText)await session.mutation(doc=>request<Doc>(docPath(id)+'/annotations/'+encodeURIComponent(ids[0]!),{method:'PATCH',body:{revision:doc.revision,content_revision:doc.content_revision,instruction:instructionText}}),{localErrors:true})
  }
  await session.stream(ids,model,followUp)
 })
}
async function decide(annotation:Annotation,action:'accept'|'reject') {
 const session=controller.value;if(!session)return
 const seenVersion=annotation.version
 await safely(async()=>{
  const updated=await session.mutation(doc=>request<Doc>(docPath(id)+'/annotations/'+encodeURIComponent(annotation.id),{method:'PATCH',body:{revision:doc.revision,content_revision:doc.content_revision,action,expected_version:seenVersion}}),{localErrors:true})
  markProposalRead(annotation.id)
  if(action==='accept'&&updated.undo_snapshot_id){
   lastUndo.value={
    snapshotId:updated.undo_snapshot_id,
    annotationIds:[annotation.id],
    label:annotation.kind==='full_doc'?'已采纳全文提案':'已采纳局部提案',
   }
  }
 })
}
async function partialAccept(annotation:Annotation,partialText:string,remainingProposalText:string|null,label:string) {
 const session=controller.value;if(!session)return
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
  if(updated.undo_snapshot_id){
   lastUndo.value={snapshotId:updated.undo_snapshot_id,annotationIds:[annotation.id],label}
  }
 })
}
async function batch(action:'accept'|'reject') {
 const session=controller.value;if(!session)return
 await safely(async()=>{
  const reviewed=session.state.doc.annotations
   .filter(item=>item.status==='proposed'&&(action==='reject'||item.anchor_valid))
   .map(item=>({id:item.id,version:item.version}))
  const eligibleIds=reviewed.map(item=>item.id)
  if(!eligibleIds.length)return
  const expectedVersions=Object.fromEntries(reviewed.map(item=>[item.id,item.version]))
  const updated=await session.mutation(doc=>request<Doc>(docPath(id)+'/annotations/batch',{method:'POST',body:{revision:doc.revision,content_revision:doc.content_revision,action,annotation_ids:eligibleIds,expected_versions:expectedVersions}}),{localErrors:true})
  removeUnreadIds(eligibleIds)
  if(action==='accept'&&updated.undo_snapshot_id&&eligibleIds.length){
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
 if(!session||!undoItem)return
 await safely(async()=>{
  await session.mutation(doc=>request<Doc>(docPath(id)+'/snapshots/'+encodeURIComponent(undoItem.snapshotId)+'/restore',{
   method:'POST',
   body:{revision:doc.revision,content_revision:doc.content_revision,reopen_annotation_ids:undoItem.annotationIds},
  }),{localErrors:true})
  lastUndo.value=null
  showNotice('已撤销此步采纳，提案已还原回待验收状态')
 })
}
async function removeAnnotation() {
 const annotation=deleteAnnotation.value,session=controller.value;if(!annotation||!session)return
 await safely(async()=>{await session.mutation(()=>request<Doc>(docPath(id)+'/annotations/'+encodeURIComponent(annotation.id),{method:'DELETE'}));markProposalRead(annotation.id);deleteAnnotation.value=null})
}
async function baseline() {
 if(!controller.value)return
 await safely(async()=>{await controller.value!.patch({commit_baseline:true});confirmBaseline.value=false;showNotice('已保存为新基准版本')})
}
function undo(diff:LocalDiff) {
 try{flush();editor.value?.undoChange(diff)}
 catch(e){showNotice(errorMessage(e),'warning')}
}
async function locate(annotation:Annotation) {
 active.value=annotation.id;mobileRevisions.value=false;await nextTick()
 if(annotation.anchor_valid)editor.value?.locate(annotation.start,annotation.end)
}
async function locateRange(start:number,end:number) {
 mobileRevisions.value=false;await nextTick();editor.value?.locate(start,end)
}
async function locateDiff(diff:LocalDiff){mobileRevisions.value=false;await nextTick();editor.value?.locate(diff.start,diff.end)}
async function locateCard(annotationId:string) {
 active.value=annotationId
 if(window.innerWidth<800){mobileRevisions.value=true;await nextTick();mobilePane.value?.scroll(annotationId)}
 else pane.value?.scroll(annotationId)
}
async function loadSwitcher() {
 switchBusy.value=true
 try{switchDocs.value=(await getDocs({page:'1',page_size:'20',q:switchQuery.value})).items}
 catch(e){showNotice(errorMessage(e),'warning')}
 finally{switchBusy.value=false}
}
function openSwitcher(){flush();switcher.value=true;void loadSwitcher()}
async function switchDocument(doc:Summary) {
 switcher.value=false
 await router.push({path:docRoutePath(doc.id),query:listQuery(listState(route.query))})
}
function showHistory(){flush();history.value=true}
</script>
<template>
 <Shell compact>
  <div v-if="loading" class="co-page co-empty" role="status">正在打开文档…</div>
  <div v-else-if="error" class="co-page co-alert" role="alert">{{error}}<button class="co-button" @click="load">重试</button><button class="co-button" @click="back">返回文档列表</button></div>
  <section v-else-if="state&&controller" class="co-page co-workbench co-focus">
   <header class="co-work-toolbar"><div class="co-title-tools"><button class="co-button co-back" aria-label="返回文档列表" @click="back"><SourceIcon name="docs-back"/><span>返回列表</span></button><button class="co-icon" aria-label="切换文档" @click="openSwitcher"><SourceIcon name="docs-switcher"/></button><input :value="state.title" class="co-title-input" aria-label="文档标题" maxlength="300" :disabled="locked||navigating" @input="controller.edit({title:($event.target as HTMLInputElement).value})"></div>
    <div class="co-work-actions"><button class="co-save-status" :class="{'co-danger':state.conflict||state.error||state.remoteContentChanged}" :disabled="locked||state.saving||overwriteBusy||reloadBusy" @click="onSaveStatusClick"><SourceIcon :name="state.conflict||state.remoteContentChanged?'docs-warning':(state.dirty||state.pendingInput)?'docs-save':'docs-done'"/>{{state.conflict?'版本冲突':state.remoteContentChanged?'自动保存已暂停':state.saving?'保存中…':(state.dirty||state.pendingInput)?'未保存':state.error?'保存失败':'已保存'}}</button>
     <div class="co-sync-cluster">
      <span class="co-sync-indicator" data-sync-status :data-sync-state="syncState" :title="syncStatusTitle">
       <span v-if="syncState==='checking'" class="co-sync-spinner" aria-hidden="true"></span>
       <span v-else class="co-sync-dot" :class="syncState==='reconnecting'?'co-sync-dot-warn':'co-sync-dot-ok'" aria-hidden="true"></span>
       <span class="co-sync-text">{{syncStatusLabel}}</span>
      </span>
      <button type="button" class="co-icon co-sync-refresh" data-manual-refresh aria-label="手动刷新同步状态" title="手动刷新同步状态" :disabled="manualRefreshing" @click="manualRefresh">
       <SourceIcon name="docs-retry" :class="{'co-spin':syncState==='checking'||manualRefreshing}"/>
      </button>
     </div>
     <div class="co-view-toggle"><button class="co-button" aria-label="编辑视图" :class="{'co-current':!source}" :aria-pressed="!source" @click="source=false"><SourceIcon name="docs-pen"/><span>编辑视图</span></button><button class="co-button" aria-label="Markdown 源码" :class="{'co-current':source}" :aria-pressed="source" @click="source=true"><SourceIcon name="docs-code"/><span>Markdown 源码</span></button></div>
     <button class="co-button co-copy-button" aria-label="复制文档链接" @click="copy(reviewUrl(state.doc))"><SourceIcon name="docs-linkDoc"/><span>复制链接</span></button><button class="co-button co-history-button" aria-label="历史版本" :disabled="locked" @click="showHistory"><SourceIcon name="docs-history"/><span>历史版本</span></button>
     <button type="button" class="co-button" data-copy-clean-btn aria-label="复制纯净 Markdown" @click="copyCleanMarkdown"><SourceIcon :name="copiedClean?'check':'docs-copy'"/><span>{{copiedClean?'已复制':'复制纯净 MD'}}</span></button>
     <button type="button" class="co-button co-primary" data-download-btn aria-label="下载 .md" @click="openDownloadModal"><SourceIcon name="download"/><span>下载 .md</span></button>
    </div>
   </header>
   <div class="co-meta-bar" data-doc-meta-bar>
    <label class="co-meta-field">
     <span class="co-meta-label">状态</span>
     <select class="co-input co-meta-status-select" data-doc-status-select aria-label="文档状态" :value="state.doc.status" :disabled="metaBusy||locked" @change="saveStatusMeta(($event.target as HTMLSelectElement).value)">
      <option value="pending_review">待审阅</option>
      <option value="revising">修订中</option>
      <option value="finalized">已定稿</option>
     </select>
    </label>
    <div class="co-meta-field co-meta-source" data-doc-source :title="docSourceLabel">
     <SourceIcon :name="sourceIcons[state.doc.source_type]"/>
     <span class="co-meta-label">来源</span>
     <span class="co-meta-source-value">{{docSourceLabel}}</span>
    </div>
    <label class="co-meta-field">
     <SourceIcon name="docs-folder"/>
     <span class="co-meta-label">文件夹</span>
     <select class="co-input co-meta-select" data-doc-folder-select aria-label="文档所属文件夹" :value="state.doc.folder_id||''" :disabled="metaBusy" @focus="ensureMetaFolders" @mousedown="ensureMetaFolders" @change="saveFolderMeta(($event.target as HTMLSelectElement).value)">
      <option value="">未归档</option>
      <option v-for="folder in folderSelectOptions" :key="folder.id" :value="folder.id">{{folder.path}}</option>
     </select>
    </label>
    <div class="co-meta-field co-meta-tags">
     <span class="co-meta-label">标签</span>
     <CoTagInput compact :model-value="state.doc.tags||[]" :suggestions="metaTags" :disabled="metaBusy||autoTagBusy" aria-label="编辑文档标签" data-doc-tags-input @focusin="ensureMetaTags" @update:model-value="saveTagsMeta"/>
     <button type="button" class="co-button co-auto-tag-btn" data-auto-tag-btn :disabled="autoTagBusy||metaBusy||locked" @click="runAutoTag">
      <SourceIcon name="docs-ai" :class="{'co-spin':autoTagBusy}"/><span>{{autoTagBusy?'补标中…':'AI 补标'}}</span>
     </button>
    </div>
    <div v-if="unreadProposalList.length" class="co-unread-hint" data-incoming-proposal-hint role="status">
     <button type="button" class="co-unread-hint-btn" data-jump-incoming-proposal @click="jumpToIncomingProposal">
      <SourceIcon name="docs-comment"/><span>收到 {{unreadProposalList.length}} 条新修订提案 · 查看</span>
     </button>
    </div>
   </div>
   <div v-if="state.error||state.conflict" class="co-alert" role="alert"><p>{{state.error}}</p><div class="co-actions"><button class="co-button" @click="copyLocal">复制本地稿</button><button v-if="state.conflict" class="co-button co-primary" data-overwrite-local-btn :disabled="overwriteBusy" @click="overwriteLocalContent">{{overwriteBusy?'保存中…':'用本地覆盖保存'}}</button><button v-if="state.conflict" class="co-button" @click="reloadConfirm=true">对照并加载服务器版本</button><button v-else class="co-button" @click="safely(()=>controller!.save())">重试保存</button></div></div>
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
   <p v-if="notice" class="co-notice" :class="{'co-notice-warn':noticeTone==='warning'}" :role="noticeTone==='warning'?'alert':'status'">{{notice}}</p>
   <div v-if="lastUndo" class="co-undo-banner" data-undo-banner role="status">
    <span class="co-undo-text"><SourceIcon name="docs-done"/><span>{{lastUndo.label}}</span></span>
    <div class="co-undo-actions">
     <button type="button" class="co-button co-undo-btn" data-undo-step :disabled="locked" @click="undoLastAccept"><SourceIcon name="docs-undo"/>撤销此步</button>
     <button type="button" class="co-icon co-undo-dismiss" data-undo-dismiss aria-label="关闭撤销提示" @click="lastUndo=null"><SourceIcon name="docs-close"/></button>
    </div>
   </div>
   <textarea v-if="copyFallback" :value="copyFallback" readonly class="co-input co-copy-fallback" aria-label="手动复制内容" @focus="($event.target as HTMLTextAreaElement).select()"></textarea>
   <div class="co-work-grid"><main class="co-canvas"><CoEditor ref="editor" :md="state.md" :base-md="state.doc.base_content_md" :json="state.json" :source="source" :annotations="state.doc.annotations" :mark-semantics="effectiveMarkSemantics" :disabled="state.busy||state.conflict||state.reloading||navigating" :suspend="suspended" @change="edit" @pending-change="controller.setPendingInput($event)" @annotate="annotate" @insert="insert" @locate="locateCard" @selection-change="hasSelection=$event" @message="showNotice($event,'warning')"/></main>
    <aside class="co-desktop-revisions"><CoRevisionPane ref="pane" :doc="state.doc" :diffs="diffs" :busy="state.busy" :streaming="state.streaming" :conflict="state.conflict" :active="active" :has-selection="hasSelection" :unread-ids="unreadProposalSet" :skipped-hunks-map="sharedSkippedHunks" :unselected-hunks-map="sharedUnselectedHunks" :full-doc-plans-cache="sharedFullDocPlans" @locate="locate" @locate-range="locateRange" @locate-diff="locateDiff" @undo="undo" @baseline="confirmBaseline=true" @save="annotationPatch" @revise="revise" @remove="deleteAnnotation=$event" @accept="decide($event,'accept')" @partial-accept="partialAccept" @reject="decide($event,'reject')" @batch="batch" @reanchor="reanchor" @copy="copy" @handwrite="handwrite" @annotate="annotate()" @mark-read="markProposalRead"/></aside>
   </div>
   <footer class="co-mobile-work-actions"><button class="co-button" @click="mobileRevisions=true"><SourceIcon name="docs-comment"/>修订（{{cardCount}}）</button><button type="button" class="co-button" @click="copyCleanMarkdown"><SourceIcon :name="copiedClean?'check':'docs-copy'"/>{{copiedClean?'已复制':'复制 .md'}}</button><button type="button" class="co-button co-primary" @click="openDownloadModal"><SourceIcon name="download"/>下载 .md</button></footer>
   <CoModal v-if="mobileRevisions" title="修订记录" drawer revision @close="mobileRevisions=false"><CoRevisionPane ref="mobilePane" compact :doc="state.doc" :diffs="diffs" :busy="state.busy" :streaming="state.streaming" :conflict="state.conflict" :active="active" :has-selection="hasSelection" :unread-ids="unreadProposalSet" :skipped-hunks-map="sharedSkippedHunks" :unselected-hunks-map="sharedUnselectedHunks" :full-doc-plans-cache="sharedFullDocPlans" @locate="locate" @locate-range="locateRange" @locate-diff="locateDiff" @undo="undo" @baseline="confirmBaseline=true" @save="annotationPatch" @revise="revise" @remove="deleteAnnotation=$event" @accept="decide($event,'accept')" @partial-accept="partialAccept" @reject="decide($event,'reject')" @batch="batch" @reanchor="reanchor" @copy="copy" @handwrite="handwrite" @annotate="annotate()" @mark-read="markProposalRead"/></CoModal>
   <CoHistory v-if="history" :controller="controller" @close="history=false" @restored="lastUndo=null"/>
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
