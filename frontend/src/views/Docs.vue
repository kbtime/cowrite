<script setup lang="ts">
import {computed,nextTick,onBeforeUnmount,onMounted,ref,watch} from 'vue'
import {useRoute,useRouter} from 'vue-router'
import Shell from '../components/AppShell.vue'
import {SourceIcon} from '../source'
import {ApiError,errorMessage,request} from '../api'
import {keyboardOutlineFocus} from '../outlineFocus'
import {findModel,loadModelCatalog,routeFields,type ModelCatalog} from '../workbench/models'
import CoModal from '../workbench/CoModal.vue'
import CoTagInput from '../workbench/CoTagInput.vue'
import CoFolderRail from '../workbench/CoFolderRail.vue'
import CoFolderDrawer from '../workbench/CoFolderDrawer.vue'
import CoDraftReferences from '../workbench/CoDraftReferences.vue'
import type {ReadingState} from '../workbench/references'
import {createFolder,deleteFolder,docsPath,getDocs,getListSync,updateFolder} from '../workbench/api'
import {listQuery,listState,pageNumbers,validateUpload,type ListState} from '../workbench/list'
import {createLivePoller} from '../workbench/liveSync'
import {getHandoffSummary,handoffStatus} from '../workbench/handoffs'
import {docRoutePath,publicBaseUrl} from '../runtimeConfig'
import {dateLabel,resolveDocSourceLabel,sourceIcons,statusLabel,type Doc,type Folder,type Listing,type ListSync,type Model,type Summary} from '../workbench/types'
const reviewUrl=(doc:Summary)=>/^https?:\/\//.test(doc.review_url||'')?doc.review_url:`${publicBaseUrl()}${docRoutePath(doc.id)}`
import '../workbench/cowrite.css'
const route=useRoute(),router=useRouter()
const state=computed(()=>listState(route.query)),query=ref(state.value.q)
const data=ref<Listing|null>(null),loading=ref(false),busy=ref(false),error=ref(''),notice=ref(''),manualLink=ref('')
const handoffSummary=ref<Awaited<ReturnType<typeof getHandoffSummary>>['items']>({})
let handoffSummaryVersion=0
async function loadHandoffSummary(signal:AbortSignal){
 const version=++handoffSummaryVersion
 const summary=await getHandoffSummary(signal)
 if(!signal.aborted&&version===handoffSummaryVersion)handoffSummary.value=summary.items
}
const create=ref<'manual'|'ai'|null>(null),remove=ref<Summary|null>(null),fileInput=ref<HTMLInputElement|null>(null),modalFileInput=ref<HTMLInputElement|null>(null),results=ref<HTMLElement|null>(null)
const pagination=ref<HTMLElement|null>(null)
const title=ref(''),content=ref(''),instruction=ref(''),style=ref(''),words=ref(''),model=ref<Model>('fast'),dragging=ref(false)
const catalog=ref<ModelCatalog|null>(null),draftModelId=ref(''),suggestOrganization=ref(false),modelLoading=ref(false)
const draftRoute=computed(()=>findModel(catalog.value,'draft',draftModelId.value))
const organizeRoute=computed(()=>findModel(catalog.value,'organize'))
const referencePanel=ref<InstanceType<typeof CoDraftReferences>|null>(null)
const initialReading:ReadingState={phase:'select',selected:0,planId:null,canDraft:false,confirmConflicts:false}
const reading=ref<ReadingState>({...initialReading})
const readingSelection=computed(()=>create.value==='ai'&&reading.value.phase!=='select')
const draftModalTitle=computed(()=>{
 if(create.value!=='ai')return '新建文档 / 粘贴 Markdown'
 return {select:'AI 起草',confirm:'确认通读范围',reading:'通读参考资料',paused:'起草已暂停',ready:'来源清单'}[reading.value.phase]
})
let draftingRequest:AbortController|null=null
async function loadDraftModels(){
 modelLoading.value=true
 try {
  const fresh=await loadModelCatalog()
  catalog.value=fresh
  if(create.value==='ai')suggestOrganization.value=fresh.defaults.suggest_organization&&!!findModel(fresh,'organize')?.configured
 }catch{catalog.value=null}
 finally{modelLoading.value=false}
}
const createFolderId=ref(''),createTags=ref<string[]>([])
const railCollapsed=ref(false),mobileOrgOpen=ref(false),manualRefreshing=ref(false)
type RefreshFeedbackTone='success'|'error'
const refreshFeedback=ref<{tone:RefreshFeedbackTone;text:string;seq:number}|null>(null)
const folderModal=ref<{mode:'create'|'rename';target?:Folder}|null>(null),folderName=ref(''),folderParentId=ref(''),folderBusy=ref(false),folderError=ref('')
const removeFolderTarget=ref<Folder|null>(null)
let controller:AbortController|undefined,searchTimer:ReturnType<typeof setTimeout>|undefined
let pageFocus:HTMLElement|null=null
let lastSyncFingerprint:string|null=null,loadSeq=0
let manualPollOutcome:'none'|'latest'|'updated'|'error'='none'
let refreshFeedbackTimer:ReturnType<typeof setTimeout>|undefined,refreshFeedbackSeq=0,unmounted=false
const syncFingerprint=(s:ListSync)=>[s.doc_count,s.max_updated_at??'',s.max_sync_version,s.sync_version_sum??0,s.folder_count,s.folder_max_updated_at??''].join('|')
const hasOpenModal=computed(()=>!!(create.value||remove.value||folderModal.value||removeFolderTarget.value||mobileOrgOpen.value))
const pages=computed(()=>Math.max(1,Math.ceil((data.value?.total||0)/state.value.page_size)))
const pageItems=computed(()=>pageNumbers(state.value.page,pages.value))
const range=computed(()=>data.value?.total?String((state.value.page-1)*state.value.page_size+1)+'–'+Math.min(state.value.page*state.value.page_size,data.value.total):'0')
const statuses=[{key:'',label:'全部'},{key:'pending_review',label:'待审'},{key:'revising',label:'修订中'},{key:'finalized',label:'已定稿'}]
const folders=computed<Folder[]>(()=>data.value?.folders||[])
const rootFolders=computed(()=>folders.value.filter(f=>!f.parent_id))
const childrenOf=(parentId:string)=>folders.value.filter(f=>f.parent_id===parentId)
const availableTags=computed(()=>data.value?.tags||[])
const tagSuggestions=computed(()=>availableTags.value.map(t=>t.name))
const totalCount=computed(()=>data.value?.total_count??data.value?.total??0)
const unfiledCount=computed(()=>data.value?.unfiled_count??0)
const activeFolderLabel=computed(()=>{
 if(!state.value.folder_id)return '全部文档'
 if(state.value.folder_id==='unfiled')return '未归档'
 return folders.value.find(f=>f.id===state.value.folder_id)?.path||'文件夹'
})
const mobileOrgSummary=computed(()=>{
 const parts:string[]=[]
 if(state.value.folder_id)parts.push(activeFolderLabel.value)
 if(state.value.tag)parts.push(state.value.tag)
 return parts.join(' · ')
})
const hasActiveFilters=computed(()=>!!(state.value.q||state.value.status||state.value.folder_id||state.value.tag))
const canChooseParent=computed(()=>{
 if(folderModal.value?.mode!=='rename'||!folderModal.value.target)return true
 return !childrenOf(folderModal.value.target.id).length
})
const parentOptions=computed(()=>{
 const excludeId=folderModal.value?.target?.id
 return rootFolders.value.filter(f=>f.id!==excludeId)
})
async function load() {
 loadSeq++
 controller?.abort();controller=new AbortController();const signal=controller.signal
 loading.value=true;error.value=''
 try {
  const [listing]=await Promise.all([
   getDocs(listQuery(state.value),signal),
   loadHandoffSummary(signal).catch(()=>{}),
  ])
  if(signal.aborted)return
  data.value=listing
  if(listing.sync)lastSyncFingerprint=syncFingerprint(listing.sync)
  if(state.value.page>Math.max(1,Math.ceil(listing.total/listing.page_size))){await change({page:Math.max(1,Math.ceil(listing.total/listing.page_size))});return}
  results.value?.scrollTo?.({top:0})
 }catch(e){if(!signal.aborted)error.value=errorMessage(e)}
 finally{
  if(!signal.aborted){
   loading.value=false
   await nextTick()
   const active=document.activeElement
   if(pageFocus&&(active===pageFocus||active===document.body||pagination.value?.contains(active))){
    pagination.value?.querySelector<HTMLElement>('[aria-current="page"]')?.focus({preventScroll:true})
   }
   pageFocus=null
  }
 }
}
watch(()=>route.query,()=>{query.value=state.value.q;void load()},{immediate:true})
function change(value:Partial<ListState>,event?:MouseEvent) {
 if(event&&'page' in value)pageFocus=event.detail===0&&keyboardOutlineFocus()?event.currentTarget as HTMLElement:null
 else if(!('page' in value))pageFocus=null
 return router.replace({path:'/',query:listQuery(listState(route.query,value))})
}
function toggleTag(name:string) {
 const current=state.value.tag.toLowerCase()===name.toLowerCase()
 void change({tag:current?'':name})
}
function search() {clearTimeout(searchTimer);searchTimer=setTimeout(()=>void change({q:query.value}),300)}
function open(doc:Summary){return router.push({path:docRoutePath(doc.id),query:listQuery(state.value)})}
function openHandoff(doc:Summary){
 return router.push({path:docRoutePath(doc.id),query:{...listQuery(state.value),handoff:handoffSummary.value[doc.id]?.id}})
}
async function enter(doc:Doc){await router.push({
 path:docRoutePath(doc.id),query:{page:'1',page_size:String(state.value.page_size)},
 state:doc.organization_error?{organizationSuggestionFailed:true}:undefined,
})}
function newDocument(kind:'manual'|'ai'){
 title.value='';content.value='';instruction.value='';style.value='';words.value='';error.value=''
 createFolderId.value=state.value.folder_id&&state.value.folder_id!=='unfiled'?state.value.folder_id:''
 createTags.value=[]
 create.value=kind
 draftModelId.value='';model.value='fast';suggestOrganization.value=false
 reading.value={...initialReading}
 if(kind==='ai')void loadDraftModels()
}
async function submit() {
 if(busy.value||modelLoading.value)return
 const plan=create.value==='ai'&&reading.value.selected?reading.value.planId:null
 if(create.value==='ai'&&reading.value.selected&&(!plan||!reading.value.canDraft))return
 busy.value=true;error.value=''
 const abort=new AbortController()
 draftingRequest=abort
 const orgFields:{folder_id?:string;tags?:string[]}={}
 if(createFolderId.value)orgFields.folder_id=createFolderId.value
 if(createTags.value.length)orgFields.tags=[...createTags.value]
 try{
  const doc=create.value==='manual'
   ?await request<Doc>(docsPath,{method:'POST',body:{title:title.value,content_md:content.value,...orgFields}})
   :await request<Doc>(docsPath+'/draft',{method:'POST',signal:abort.signal,body:{title:title.value,model:model.value,...routeFields(draftRoute.value),
    reference_plan_id:plan,confirm_reference_conflicts:reading.value.confirmConflicts,
    suggest_organization:suggestOrganization.value,
    organize_confirmation:suggestOrganization.value?organizeRoute.value?.confirmation:undefined,instruction:[
    title.value?'标题：'+title.value:'', '需求：'+instruction.value,style.value?'风格：'+style.value:'',words.value?'字数：'+words.value:'',
   ].filter(Boolean).join('\n'),...orgFields}})
  create.value=null;await enter(doc)
 }catch(e){
  if(!abort.signal.aborted){
   error.value=errorMessage(e)
   if(e instanceof ApiError&&e.code==='model_route_changed')void loadDraftModels()
  }
 }
 finally{busy.value=false;draftingRequest=null}
}
function draftAction(){
 if(create.value!=='ai'||reading.value.selected===0||reading.value.phase==='ready')void submit()
 else if(reading.value.phase==='select')void referencePanel.value?.preflight()
 else if(reading.value.phase==='confirm'||reading.value.phase==='paused')void referencePanel.value?.read()
}
function closeDraft(){
 if(busy.value&&reading.value.planId){
  draftingRequest?.abort()
  void referencePanel.value?.stop()
  return
 }
 if(!busy.value)create.value=null
}
async function upload(files:FileList|File[]|null,opts?:{folder_id?:string;tags?:string[]}) {
 dragging.value=false
 if(!files?.length||busy.value)return
 if(files.length!==1){error.value='一次请选择一份文档';return}
 const file=files[0]!;const invalid=validateUpload(file)
 if(invalid){error.value=invalid;return}
 busy.value=true;error.value=''
 try {
  const body=new FormData();body.append('file',file)
  const targetFolder=opts?.folder_id??(state.value.folder_id&&state.value.folder_id!=='unfiled'?state.value.folder_id:'')
  if(targetFolder)body.append('folder_id',targetFolder)
  if(opts?.tags?.length)body.append('tags',JSON.stringify(opts.tags))
  const doc=await request<Doc>(docsPath+'/upload',{method:'POST',body})
  create.value=null
  await enter(doc)
 }catch(e){error.value=errorMessage(e)}
 finally{
  busy.value=false
  if(fileInput.value)fileInput.value.value=''
  if(modalFileInput.value)modalFileInput.value.value=''
 }
}
function drop(event:DragEvent){void upload(event.dataTransfer?.files||null)}
function openCreateFolder(parentId='') {
 folderName.value='';folderParentId.value=parentId;folderError.value=''
 folderModal.value={mode:'create'}
}
function openRenameFolder(folder:Folder) {
 folderName.value=folder.name;folderParentId.value=folder.parent_id||'';folderError.value=''
 folderModal.value={mode:'rename',target:folder}
}
async function submitFolder() {
 if(!folderModal.value||folderBusy.value)return
 const clean=folderName.value.trim()
 if(!clean){folderError.value='请输入文件夹名称';return}
 folderBusy.value=true;folderError.value=''
 try {
  if(folderModal.value.mode==='create'){
   await createFolder({name:clean,parent_id:folderParentId.value||null})
   notice.value='文件夹已创建'
  }else if(folderModal.value.target){
   await updateFolder(folderModal.value.target.id,{name:clean,parent_id:folderParentId.value||null})
   notice.value='文件夹已更新'
  }
  folderModal.value=null
  await load()
 }catch(e){folderError.value=errorMessage(e)}
 finally{folderBusy.value=false}
}
function askDeleteFolder(folder:Folder) {
 folderError.value='';removeFolderTarget.value=folder
}
async function confirmDeleteFolder() {
 if(!removeFolderTarget.value||folderBusy.value)return
 const target=removeFolderTarget.value
 const affected=new Set([target.id,...childrenOf(target.id).map(c=>c.id)])
 folderBusy.value=true;folderError.value=''
 try {
  await deleteFolder(target.id)
  removeFolderTarget.value=null
  notice.value='文件夹已删除，文档已安全移回「未归档」'
  if(affected.has(state.value.folder_id))await change({folder_id:''})
  else await load()
 }catch(e){folderError.value=errorMessage(e)}
 finally{folderBusy.value=false}
}
async function copy(doc:Summary) {
 const url=reviewUrl(doc);manualLink.value=''
 try{await navigator.clipboard.writeText(url);notice.value='链接已复制'}
 catch{manualLink.value=url;notice.value='请手动复制下方链接'}
}
async function deleteDocument() {
 if(!remove.value||busy.value)return
 busy.value=true
 try {await request(docsPath+'/'+encodeURIComponent(remove.value.id),{method:'DELETE'});remove.value=null;await load();notice.value='平台文档已删除'}
 catch(e){error.value=errorMessage(e)}
 finally{busy.value=false}
}
const isBrowserOnline=()=>typeof navigator==='undefined'||navigator.onLine!==false
function isAbortError(err:unknown):boolean {
 return (typeof DOMException!=='undefined'&&err instanceof DOMException&&err.name==='AbortError')||(err instanceof Error&&err.name==='AbortError')
}
function clearRefreshFeedbackTimer() {
 if(refreshFeedbackTimer!==undefined){clearTimeout(refreshFeedbackTimer);refreshFeedbackTimer=undefined}
}
function clearRefreshFeedback() {
 clearRefreshFeedbackTimer()
 refreshFeedback.value=null
}
function showRefreshFeedback(tone:RefreshFeedbackTone,text:string,durationMs:number) {
 if(unmounted)return
 clearRefreshFeedbackTimer()
 refreshFeedbackSeq++
 refreshFeedback.value={tone,text,seq:refreshFeedbackSeq}
 refreshFeedbackTimer=setTimeout(()=>{
  refreshFeedbackTimer=undefined
  refreshFeedback.value=null
 },durationMs)
}
const poller=createLivePoller({
 intervalMs:5000,
 backoffMs:10000,
 shouldPoll:()=>!loading.value&&!busy.value&&!folderBusy.value&&!hasOpenModal.value,
 poll:async (signal,meta)=>{
  const manual=!!meta?.manual
  const seq=loadSeq
  const querySnapshot=JSON.stringify(listQuery(state.value))
  const isStale=()=>unmounted||seq!==loadSeq||loading.value||hasOpenModal.value||JSON.stringify(listQuery(state.value))!==querySnapshot
  let sync
  try{
   const [snapshot]=await Promise.all([getListSync(signal),loadHandoffSummary(signal).catch(()=>{})])
   sync=snapshot
  }catch(err){
   if(manual&&!signal.aborted&&!isAbortError(err)&&!isStale())manualPollOutcome='error'
   throw err
  }
  if(signal.aborted||isStale())return
  const fp=syncFingerprint(sync)
  if(lastSyncFingerprint===null){
   lastSyncFingerprint=fp
   if(manual)manualPollOutcome='latest'
   return
  }
  if(fp===lastSyncFingerprint){
   if(manual)manualPollOutcome='latest'
   return
  }
  let listing
  try{
   listing=await getDocs(listQuery(state.value),signal)
  }catch(err){
   if(manual&&!signal.aborted&&!isAbortError(err)&&!isStale())manualPollOutcome='error'
   throw err
  }
  if(signal.aborted||isStale())return
  data.value=listing
  lastSyncFingerprint=listing.sync?syncFingerprint(listing.sync):fp
  if(manual)manualPollOutcome='updated'
  const maxPage=Math.max(1,Math.ceil(listing.total/listing.page_size))
  if(state.value.page>maxPage)await change({page:maxPage})
 },
})
async function manualRefreshList() {
 if(manualRefreshing.value||loading.value||hasOpenModal.value)return
 clearRefreshFeedback()
 if(!isBrowserOnline()){
  showRefreshFeedback('error','点击重试',3000)
  return
 }
 manualRefreshing.value=true
 const resetManualPoll=()=>{manualPollOutcome='none'}
 resetManualPoll()
 try{
  const ran=await poller.refreshNow()
  if(unmounted)return
  if(manualPollOutcome==='latest'){
   showRefreshFeedback('success','已是最新',1500)
  }else if(manualPollOutcome==='updated'){
   showRefreshFeedback('success','已刷新',1500)
  }else if(manualPollOutcome==='error'||(!ran&&!isBrowserOnline())){
   showRefreshFeedback('error','点击重试',3000)
  }
 }finally{
  manualRefreshing.value=false
 }
}
onMounted(()=>{poller.start()})
onBeforeUnmount(()=>{unmounted=true;handoffSummaryVersion++;clearRefreshFeedback();poller.stop();controller?.abort();clearTimeout(searchTimer)})
</script>
<template>
 <Shell>
  <section class="co-page co-list-page co-focus" @dragover.prevent="dragging=true" @dragleave.self="dragging=false" @drop.prevent="drop">
   <header class="co-list-head"><div><h1>文档</h1><p>在这里起草、审阅、修订并导出纯净 Markdown。</p></div><div class="co-actions">
    <input ref="fileInput" type="file" accept=".md,.markdown,.txt" class="co-file-input" aria-label="上传 Markdown 文档" @change="upload(($event.target as HTMLInputElement).files)">
    <button class="co-button" :disabled="busy" @click="fileInput?.click()"><SourceIcon name="docs-upload"/>上传 .md</button>
    <button class="co-button" :disabled="busy" @click="newDocument('ai')"><SourceIcon name="docs-ai"/>AI 起草</button>
    <button class="co-button co-primary" :disabled="busy" @click="newDocument('manual')"><SourceIcon name="docs-plus"/>新建文档</button>
   </div></header>
   <div v-if="error&&!create&&!remove" class="co-alert" role="alert">{{error}}<button class="co-button" @click="load">重新加载</button></div>
   <p v-if="notice" class="co-notice" role="status">{{notice}}</p>
   <input v-if="manualLink" :value="manualLink" readonly aria-label="手动复制文档链接" class="co-input" @focus="($event.target as HTMLInputElement).select()">
   <div class="co-list-body">
    <CoFolderRail
     :folders="folders"
     :tags="availableTags"
     :selected-folder-id="state.folder_id"
     :selected-tag="state.tag"
     :total-count="totalCount"
     :unfiled-count="unfiledCount"
     :collapsed="railCollapsed"
     @toggle-collapsed="railCollapsed=!railCollapsed"
     @select-folder="change({folder_id:$event})"
     @create-folder="openCreateFolder($event||'')"
     @rename-folder="openRenameFolder"
     @delete-folder="askDeleteFolder"
     @toggle-tag="toggleTag"
     @clear-tag="change({tag:''})"
    />
    <div class="co-list-main">
     <div class="co-list-filters">
      <div class="co-mobile-org-control" :class="{'co-mobile-org-active':!!(state.folder_id||state.tag)}" data-mobile-org-control>
       <button type="button" class="co-button co-mobile-org-btn" data-mobile-org-trigger @click="mobileOrgOpen=true">
        <SourceIcon name="docs-folder"/><span class="co-mobile-org-label">目录与筛选</span>
        <template v-if="mobileOrgSummary"><span class="co-mobile-org-sep" aria-hidden="true"></span><span class="co-mobile-org-summary" :title="mobileOrgSummary">{{mobileOrgSummary}}</span></template>
       </button>
       <button v-if="state.tag" type="button" class="co-mobile-org-clear" data-mobile-tag-clear :aria-label="'清除标签筛选 '+state.tag" @click="change({tag:''})">
        <SourceIcon name="docs-close"/>
       </button>
      </div>
      <label class="co-search"><SourceIcon name="docs-search"/><input v-model="query" type="search" maxlength="300" placeholder="搜索文档标题" aria-label="搜索文档标题" @input="search"></label>
      <div class="co-status-tabs" role="group" aria-label="筛选状态"><button v-for="item in statuses" :key="item.key" class="co-button" :class="{'co-current':state.status===item.key}" :aria-pressed="state.status===item.key" :aria-label="item.label" @click="change({status:item.key})">{{item.label}} <span>{{data?.status_counts?.[item.key||'all']??(item.key===state.status?data?.total:0)??0}}</span></button></div>
      <button v-if="state.tag&&railCollapsed" type="button" class="co-active-tag-chip" data-active-tag-chip :aria-label="'清除标签筛选 '+state.tag" @click="change({tag:''})">
       <span>#{{state.tag}}</span><SourceIcon name="docs-close"/>
      </button>
      <button
       type="button"
       class="co-button co-list-refresh-btn"
       :class="refreshFeedback?`co-list-refresh-btn-${refreshFeedback.tone}`:undefined"
       data-list-manual-refresh
       :data-refresh-state="manualRefreshing?'loading':(refreshFeedback?.tone||'idle')"
       :aria-label="refreshFeedback?.tone==='error'?'刷新失败，点击重试':'刷新文档列表'"
       :title="manualRefreshing||refreshFeedback?undefined:'刷新文档列表'"
       :disabled="manualRefreshing"
       @mousedown.prevent
       @click="manualRefreshList"
      >
       <SourceIcon v-if="!refreshFeedback" name="docs-retry" :class="{'co-spin':manualRefreshing}"/><span>{{refreshFeedback?refreshFeedback.text:'刷新'}}</span>
      </button>
      <span class="co-sr-only" role="status" aria-live="polite" aria-atomic="true"><span v-if="refreshFeedback" :key="refreshFeedback.seq">{{refreshFeedback.tone==='error'?'刷新失败，点击重试':refreshFeedback.text}}</span></span>
     </div>
     <div v-if="dragging" class="co-drop-zone">松开上传 .md / .markdown / .txt，最大 2 MiB</div>
     <div v-if="busy&&!create&&!remove" class="co-notice" role="status">正在上传文档…</div>
     <div ref="results" class="co-list-results" :aria-busy="loading">
      <p v-if="loading" class="co-empty" role="status">正在加载文档…</p>
      <template v-else-if="data?.items.length">
       <div class="co-list-columns" aria-hidden="true"><span>标题</span><span>状态</span><span>来源</span><span>待处理</span><span>更新时间</span><span>操作</span></div>
       <article v-for="doc in data.items" :key="doc.id" class="co-document-row">
        <div class="co-document-title"><button class="co-title-link" @click="open(doc)"><SourceIcon name="docs-document"/><strong>{{doc.title}}</strong></button>
         <button v-if="handoffSummary[doc.id]" type="button" class="co-text-button co-handoff-list-link" @click="openHandoff(doc)"><SourceIcon name="docs-comment"/>{{handoffStatus(handoffSummary[doc.id]!)}}</button>
         <div v-if="doc.folder_path||doc.tags?.length" class="co-doc-org-row" data-doc-org-row>
          <span v-if="doc.folder_path" class="co-doc-folder-badge"><SourceIcon name="docs-folder"/>{{doc.folder_path}}</span>
          <span v-for="tagName in doc.tags||[]" :key="tagName" class="co-doc-tag-badge">{{tagName}}</span>
         </div>
        </div>
        <span class="co-state" :class="{'co-state-ok':doc.status==='finalized','co-state-review':doc.status==='pending_review','co-state-revising':doc.status==='revising'}">{{statusLabel(doc)}}</span>
        <span class="co-source" data-doc-source :title="resolveDocSourceLabel(doc)"><SourceIcon :name="sourceIcons[doc.source_type]"/><span class="co-doc-source-text">{{resolveDocSourceLabel(doc)}}</span></span>
        <span class="co-pending">{{doc.pending_count}} <span class="co-mobile-label">条待处理</span></span>
        <time class="co-time" :datetime="doc.updated_at">{{dateLabel(doc.updated_at)}}</time>
        <div class="co-row-actions"><button class="co-icon" :aria-label="'复制 '+doc.title+' 的链接'" @click="copy(doc)"><SourceIcon name="docs-linkDoc"/></button><button class="co-icon co-danger" :aria-label="'删除 '+doc.title" @click="remove=doc"><SourceIcon name="docs-trash"/></button></div>
       </article>
      </template>
      <div v-else class="co-empty"><SourceIcon name="docs-document"/><p>{{hasActiveFilters?'没有符合条件的文档':'还没有文档，上传或新建一篇开始'}}</p><button v-if="hasActiveFilters" class="co-button" @click="change({q:'',status:'',folder_id:'',tag:''})">清空筛选</button><p v-else>也可以把 Markdown 文件拖到这里。</p></div>
     </div>
    </div>
   </div>
   <footer v-if="data?.total" class="co-pagination">
    <p>共 {{data.total}} 篇 · 显示第 {{range}} 篇</p>
    <label class="co-page-size">每页条数<select class="co-input" :value="state.page_size" aria-label="每页条数" @change="change({page_size:Number(($event.target as HTMLSelectElement).value) as 20|50})"><option :value="20">20 条/页</option><option :value="50">50 条/页</option></select></label>
    <nav ref="pagination" aria-label="文档分页" class="co-page-buttons"><button class="co-icon" :disabled="state.page<=1||loading" aria-label="上一页" @click="change({page:state.page-1},$event)"><SourceIcon name="docs-back"/></button>
     <button v-for="page in pageItems" :key="page" class="co-icon" :class="{'co-current':page===state.page}" :aria-current="page===state.page?'page':undefined" @click="change({page},$event)">{{page}}</button>
     <button class="co-icon" :disabled="state.page>=pages||loading" aria-label="下一页" @click="change({page:state.page+1},$event)"><SourceIcon name="docs-right"/></button>
    </nav>
   </footer>
  </section>
  <CoFolderDrawer
   v-if="mobileOrgOpen"
   :folders="folders"
   :tags="availableTags"
   :selected-folder-id="state.folder_id"
   :selected-tag="state.tag"
   :total-count="totalCount"
   :unfiled-count="unfiledCount"
   @close="mobileOrgOpen=false"
   @select-folder="change({folder_id:$event})"
   @create-folder="openCreateFolder($event||'')"
   @rename-folder="openRenameFolder"
   @delete-folder="askDeleteFolder"
   @toggle-tag="toggleTag"
   @clear-tag="change({tag:''})"
   @clear-all="change({folder_id:'',tag:''})"
  />
  <CoModal v-if="create" :title="draftModalTitle" :wide="create==='ai'" :dialog-class="create==='ai'?'co-reference-draft-dialog':undefined" @close="closeDraft">
   <form id="co-create" class="co-form" @submit.prevent="draftAction">
    <div v-show="!readingSelection" class="co-form">
    <label>文档标题<input v-model="title" class="co-input" maxlength="300" placeholder="未填写时按正文标题命名"></label>
    <template v-if="create==='ai'"><label>需求说明<textarea v-model="instruction" class="co-input" rows="5" required placeholder="文档用途、读者和需要覆盖的内容"></textarea></label>
     <label>风格提示（可选）<input v-model="style" class="co-input" maxlength="500"></label><label>字数提示（可选）<input v-model="words" class="co-input" maxlength="100"></label>
     <fieldset v-if="catalog?.options.some(option=>option.configured)" class="co-model-choices">
      <legend>本次使用</legend>
      <label v-for="option in catalog.options.filter(option=>option.configured)" :key="option.id" class="co-model-choice">
       <input v-model="draftModelId" type="radio" :value="option.id===catalog.defaults.draft?'':option.id" name="draft-model">
       <span><strong>{{option.label}}</strong><small>{{option.connection_name}}</small></span>
       <small v-if="option.id===catalog.defaults.draft">写新稿默认</small><small v-else-if="option.id===draftModelId">仅本次</small>
      </label>
      <p v-if="draftRoute?.configured" class="co-muted">写作要求将发送到 {{draftRoute.base_url}}。</p>
     </fieldset>
     <label v-else>模型<select v-model="model" class="co-input"><option value="fast">快模型</option><option value="reasoning">强推理</option></select></label>
     <label v-if="organizeRoute?.configured" class="co-model-toggle">
      <input v-model="suggestOrganization" type="checkbox">
      <span><strong>完成后建议标签和分类</strong><small>增加一次 {{organizeRoute.label}} 调用，正文摘录发送到 {{organizeRoute.base_url}}。</small></span>
     </label>
    </template>
    <label v-else>正文 Markdown（可空白）<textarea v-model="content" class="co-input co-mono" rows="10" placeholder="粘贴 Markdown，或留空开始写作"></textarea></label>
    <label>所属文件夹（可选）
     <select v-model="createFolderId" class="co-input" data-create-folder>
      <option value="">未归档</option>
      <option v-for="folder in folders" :key="folder.id" :value="folder.id">{{folder.path}}</option>
     </select>
    </label>
    <div class="co-card-label">标签（可选，最多 8 个）<CoTagInput v-model="createTags" :suggestions="tagSuggestions" :disabled="busy" data-create-tags/></div>
    <div v-if="create==='manual'" class="co-upload-inline">
     <input ref="modalFileInput" type="file" accept=".md,.markdown,.txt" class="co-file-input" aria-label="按所选目录与标签上传 Markdown" @change="upload(($event.target as HTMLInputElement).files,{folder_id:createFolderId,tags:createTags})">
     <button type="button" class="co-button" :disabled="busy" @click="modalFileInput?.click()"><SourceIcon name="docs-upload"/>或选择本地 .md 按以上目录与标签上传</button>
    </div>
    </div>
    <CoDraftReferences v-if="create==='ai'" ref="referencePanel" :folders="folders" :tags="tagSuggestions" :route="draftRoute" @state="reading=$event" @route-changed="loadDraftModels"/>
    <p v-if="error" class="co-alert" role="alert">{{error}}</p><p v-if="busy" role="status">正在{{create==='ai'?'生成初稿，请稍候':'创建文档'}}…</p>
   </form>
   <template #footer>
    <button v-if="reading.phase==='reading'" type="button" class="co-button" @click="referencePanel?.stop()">停止通读</button>
    <button v-else-if="busy&&reading.planId" type="button" class="co-button" @click="closeDraft">停止起草</button>
    <template v-else>
     <button v-if="readingSelection" type="button" class="co-button" @click="referencePanel?.back()">返回选择</button>
     <button v-else type="button" class="co-button" :disabled="busy" @click="closeDraft">取消</button>
     <button type="submit" form="co-create" class="co-button co-primary"
      :disabled="busy||modelLoading||referencePanel?.loading||(create==='ai'&&!!catalog&&!draftRoute?.configured&&catalog.options.some(option=>option.configured))||(reading.phase==='ready'&&!reading.canDraft)">
      {{busy?'处理中…':create!=='ai'?'创建文档':reading.phase==='confirm'?'确认并开始通读':reading.phase==='paused'?'重试通读':reading.phase==='ready'?'开始起草':reading.selected?`通读所选 ${reading.selected} 篇`:'开始起草'}}
     </button>
    </template>
   </template>
  </CoModal>
  <CoModal v-if="folderModal" :title="folderModal.mode==='create'?'新建文件夹':'重命名文件夹'" @close="!folderBusy&&(folderModal=null)">
   <form id="co-folder-form" class="co-form" data-folder-modal @submit.prevent="submitFolder">
    <label>文件夹名称<input v-model="folderName" class="co-input" maxlength="60" required placeholder="例如：方案库 或 年度规划"></label>
    <label>上级目录（最多 2 级）
     <select v-model="folderParentId" class="co-input" :disabled="!canChooseParent" data-folder-parent>
      <option value="">无（一级文件夹）</option>
      <option v-for="root in parentOptions" :key="root.id" :value="root.id">{{root.name}}</option>
     </select>
    </label>
    <p v-if="!canChooseParent" class="co-muted">此文件夹下已有子文件夹，不能移入其他目录。</p>
    <p v-if="folderError" class="co-alert" role="alert">{{folderError}}</p>
   </form>
   <template #footer><button class="co-button" :disabled="folderBusy" @click="folderModal=null">取消</button><button type="submit" form="co-folder-form" class="co-button co-primary" :disabled="folderBusy">{{folderBusy?'保存中…':folderModal.mode==='create'?'创建':'保存'}}</button></template>
  </CoModal>
  <CoModal v-if="removeFolderTarget" title="删除文件夹？" @close="!folderBusy&&(removeFolderTarget=null)">
   <div data-folder-delete-modal>
    <p>确认删除「{{removeFolderTarget.path}}」？<strong>仅删除文件夹，文件夹及子文件夹下的所有文档将安全移回「未归档」，绝不会删除任何文档。</strong></p>
    <p v-if="folderError" class="co-alert" role="alert">{{folderError}}</p>
   </div>
   <template #footer><button class="co-button" :disabled="folderBusy" @click="removeFolderTarget=null">取消</button><button class="co-button co-destructive" :disabled="folderBusy" data-folder-delete-confirm @click="confirmDeleteFolder">确认删除文件夹</button></template>
  </CoModal>
  <CoModal v-if="remove" title="删除文档？" @close="!busy&&(remove=null)"><p>确认删除「{{remove.title}}」？正文、批注和版本记录会一并删除，此操作不可撤销。</p><p v-if="error" class="co-alert" role="alert">{{error}}</p><template #footer><button class="co-button" :disabled="busy" @click="remove=null">取消</button><button class="co-button co-destructive" :disabled="busy" @click="deleteDocument">确认删除</button></template></CoModal>
 </Shell>
</template>
