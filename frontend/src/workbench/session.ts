import {reactive} from 'vue'
import {ApiError,errorMessage,request} from '../api'
import {docPath,getDoc,revise} from './api'
import type {Annotation,Doc,DocSync,Model,Patch} from './types'
import type {ModelChoice} from './models'

export function isRevisionConflict(error:unknown):boolean {
 return error instanceof ApiError&&error.status===409&&error.code==='revision_conflict'
}

/** One mutation queue owns the revision. Failed saves never erase the local draft. */
export function documentSession(initial:Doc) {
 const state=reactive({
  doc:initial,title:initial.title,md:initial.content_md,json:initial.doc_json,
  canonicalBase:null as string|null,
  dirty:false,pendingInput:false,saving:false,busy:false,streaming:false,reloading:false,conflict:false,
  remoteContentChanged:false,remoteContentIgnored:false,latestRemoteContentRev:initial.content_revision,
  error:'',remote:null as Doc|null,epoch:0,
 })
 let queue:Promise<unknown>=Promise.resolve(),timer:ReturnType<typeof setTimeout>|undefined
 let reloadSeq=0,reloadAbort:AbortController|null=null
 let activeReloadPromise:Promise<'reloaded'|'aborted_dirty'|'cancelled'>|null=null
 const streamAbort=new AbortController()
 const serialize=<T>(work:()=>Promise<T>)=>{
  const next=queue.then(work,work)
  queue=next.catch(()=>{})
  return next
 }
 function recomputeDirty() {
  state.dirty=state.title!==state.doc.title||state.md!==state.doc.content_md||JSON.stringify(state.json)!==JSON.stringify(state.doc.doc_json)||(state.canonicalBase!==null&&state.canonicalBase!==state.doc.base_content_md)
 }
 function edit(value:{title?:string;md?:string;json?:Record<string,unknown>|null;canonicalBase?:string}) {
  const changed=(value.title!==undefined&&value.title!==state.title)||(value.md!==undefined&&value.md!==state.md)
   ||(value.json!==undefined&&JSON.stringify(value.json)!==JSON.stringify(state.json))
   ||(value.canonicalBase!==undefined&&value.canonicalBase!==state.canonicalBase)
  if(!changed)return
  if(value.title!==undefined)state.title=value.title
  if(value.md!==undefined)state.md=value.md
  if(value.json!==undefined)state.json=value.json
  if(value.canonicalBase!==undefined)state.canonicalBase=value.canonicalBase
  state.epoch++
  recomputeDirty()
  clearTimeout(timer)
  if(state.dirty&&!state.conflict&&!state.remoteContentChanged)timer=setTimeout(()=>void save().catch(()=>{}),650)
 }
 function setPendingInput(pending:boolean) {
  if(pending){
   state.pendingInput=true
   state.epoch++
   clearTimeout(timer)
  }else{
   state.pendingInput=false
   clearTimeout(timer)
   if(state.dirty&&!state.conflict&&!state.remoteContentChanged&&!state.saving&&!state.busy&&!state.streaming){
    timer=setTimeout(()=>void save().catch(()=>{}),650)
   }
  }
 }
 function needsUnloadGuard():boolean {
  return state.dirty||state.pendingInput||state.saving||state.busy||state.conflict||state.remoteContentChanged
 }
 function adopt(doc:Doc,body=true) {
  state.doc=doc
  state.latestRemoteContentRev=Math.max(state.latestRemoteContentRev,doc.content_revision)
  if(state.canonicalBase===doc.base_content_md)state.canonicalBase=null
  if(body){
   state.title=doc.title;state.md=doc.content_md;state.json=doc.doc_json;state.canonicalBase=null
   state.dirty=false;state.remoteContentChanged=false;state.remoteContentIgnored=false;state.epoch++
  }else{
   recomputeDirty()
  }
 }
 async function fail(error:unknown) {
  if(isRevisionConflict(error)){
   state.conflict=true;state.error='服务器已有新版本。本地编辑已保留，请先复制本地稿，再加载服务器版本。'
   try{state.remote=await getDoc(state.doc.id)}catch{/* Keep the draft even when the comparison request fails. */}
  }else state.error=errorMessage(error)
 }
 async function saveNow() {
  if(state.conflict)throw new Error(state.error)
  if(state.remoteContentChanged)throw new Error('已忽略远端新版本，自动保存已暂停，请先选择「用本地覆盖保存」或「载入最新」')
  state.saving=true
  let divergentConflict=false
  try {
   while(state.dirty&&!state.conflict&&!state.remoteContentChanged) {
    const epoch=state.epoch
    const sentContentRev=state.doc.content_revision
    const sentTitle=state.title.trim()||'未命名文档'
    const sentMd=state.md
    const patch:Patch&{canonical_base_md?:string}={revision:state.doc.revision,content_revision:sentContentRev,title:sentTitle,content_md:sentMd,doc_json:state.json}
    if(state.canonicalBase!==null)patch.canonical_base_md=state.canonicalBase
    const doc=await request<Doc>(docPath(state.doc.id),{method:'PATCH',body:patch})
    const matchesSubmitted=doc.content_md===sentMd&&doc.title===sentTitle&&(doc.content_revision===sentContentRev||doc.content_revision===sentContentRev+1)
    if(!matchesSubmitted){
     divergentConflict=true
     state.remote=doc
     state.conflict=true
     markRemoteContentChanged(doc.content_revision)
     state.error='保存响应包含其他窗口的新版本。本地编辑已保留，自动保存已暂停，请先对照服务器版本。'
     throw new ApiError(409,{error:'revision_conflict',message:state.error})
    }
    adopt(doc,epoch===state.epoch&&!state.pendingInput)
    state.error=''
   }
  }catch(error){
   if(!divergentConflict)await fail(error)
   throw error
  }
  finally{state.saving=false}
 }
 function save(){clearTimeout(timer);return serialize(saveNow)}
 async function mutation(work:(doc:Doc)=>Promise<Doc>,options:{localErrors?:boolean}={}) {
  clearTimeout(timer)
  return serialize(async()=>{
   await saveNow()
   state.busy=true;const epoch=state.epoch
   const prevContentRev=state.doc.content_revision,prevContentMd=state.doc.content_md
   try {
    const doc=await work(state.doc)
    const bodyChanged=doc.content_revision!==prevContentRev||doc.content_md!==prevContentMd
    const locallyEdited=epoch!==state.epoch||state.pendingInput
    if(locallyEdited&&bodyChanged){
     state.remote=doc;state.conflict=true
     markRemoteContentChanged(doc.content_revision)
     state.error='操作期间正文发生了本地编辑。已保留本地稿，请复制后加载服务器版本。'
    }else adopt(doc,!locallyEdited)
    if(!state.conflict)state.error=''
    return doc
   }catch(error){
    if(isRevisionConflict(error)||(!options.localErrors&&!(error instanceof ApiError&&error.status>=400&&error.status<500))){
     await fail(error)
    }
    throw error
   }
   finally{
    state.busy=false
    if(state.dirty&&!state.conflict&&!state.remoteContentChanged)timer=setTimeout(()=>void save().catch(()=>{}),650)
   }
  })
 }
 function patch(value:Omit<Patch,'revision'|'content_revision'>) {
  return mutation(doc=>request<Doc>(docPath(doc.id),{method:'PATCH',body:{...value,revision:doc.revision,content_revision:doc.content_revision}}))
 }
 function reconcileStreamRemote(remote:Doc,startContentRev:number,original:string,epoch:number,error?:unknown):'same_body'|'adopted_new_body'|'conflict_preserved' {
  const remoteBodyChanged=remote.content_revision!==startContentRev||remote.content_md!==original
  const locallyEdited=epoch!==state.epoch||state.dirty||state.pendingInput
  if(!remoteBodyChanged){
   adopt(remote,!locallyEdited)
   return 'same_body'
  }
  if(!locallyEdited){
   adopt(remote,true)
   return 'adopted_new_body'
  }
  // Never advance state.doc.content_revision over unmerged local edits.
  state.remote=remote
  state.conflict=true
  markRemoteContentChanged(remote.content_revision)
  state.error=isRevisionConflict(error)
   ?'修订期间服务器已有新版本。本地编辑已保留，请先复制本地稿，再对照或覆盖保存。'
   :'修订中断且服务器正文已有新版本。本地编辑已保留，自动保存已暂停，请先对照服务器版本。'
  return 'conflict_preserved'
 }
 function stream(ids:string[],model:Model,followUp='',selected?:ModelChoice,fullInstruction?:string) {
  clearTimeout(timer)
  return serialize(async()=>{
   await saveNow()
   state.streaming=true;state.error=''
   const startContentRev=state.doc.content_revision,original=state.doc.content_md,epoch=state.epoch
   let proposalErrorMsg=''
   try {
    await revise(state.doc.id,startContentRev,ids,model,followUp,event=>{
     if(event.event==='proposal'||event.event==='full_proposal'){
      const annotation=event.data.annotation as Annotation|undefined
      if(annotation){
       state.doc.annotations=state.doc.annotations.filter(item=>item.id!==annotation.id).concat(annotation)
      }else if(typeof event.data.annotation_id==='string'){
       const targetId=event.data.annotation_id
       state.doc.annotations=state.doc.annotations.map(item=>item.id===targetId?{
        ...item,
        status:'proposed',
        proposal_text:typeof event.data.text==='string'?event.data.text:item.proposal_text,
        proposal_note:typeof event.data.note==='string'?event.data.note:item.proposal_note,
        proposal_model:typeof event.data.model==='string'?event.data.model:item.proposal_model,
       }:item)
      }
     }
     if(event.event==='proposal_error'){
      proposalErrorMsg=String(event.data.message||event.data.error||'一条修订未能完成，请检查指令后重试')
      state.error=proposalErrorMsg
     }
    },streamAbort.signal,selected,fullInstruction)
    const remote=await getDoc(state.doc.id)
    const outcome=reconcileStreamRemote(remote,startContentRev,original,epoch)
    if(outcome!=='conflict_preserved'&&proposalErrorMsg)state.error=proposalErrorMsg
   }catch(error){
    // A disconnected stream may already have persisted proposals and/or another window updated body.
    let reconciled:'same_body'|'adopted_new_body'|'conflict_preserved'|null=null
    try{
     const fresh=await getDoc(state.doc.id)
     reconciled=reconcileStreamRemote(fresh,startContentRev,original,epoch,error)
    }catch{/* Keep original state.doc and do not mask the original stream error. */}
    if(reconciled==='adopted_new_body'){
     state.error=errorMessage(error)
    }else if(reconciled!=='conflict_preserved'){
     await fail(error)
    }
    throw error
   }finally{
    state.streaming=false
    if(state.dirty&&!state.conflict&&!state.remoteContentChanged)timer=setTimeout(()=>void save().catch(()=>{}),650)
   }
  })
 }
 function diffIncomingProposals(prevList:Annotation[],nextList:Annotation[]):string[] {
  const prevById=new Map(prevList.map(a=>[a.id,a]))
  return nextList.filter(ann=>{
   if(ann.status!=='proposed')return false
   const prev=prevById.get(ann.id)
   if(!prev||prev.status!=='proposed')return true
   return prev.proposal_text!==ann.proposal_text||prev.proposal_note!==ann.proposal_note||prev.version!==ann.version||prev.updated_at!==ann.updated_at
  }).map(ann=>ann.id)
 }
 function applyMetaSync(sync:DocSync,onNewProposals?:(ids:string[])=>void):{newProposedIds:string[];orgChanged:boolean;statusChanged:boolean} {
  if(sync.sync_version<state.doc.sync_version)return {newProposedIds:[],orgChanged:false,statusChanged:false}
  const nextAnnotations=sync.annotations??state.doc.annotations
  const newProposedIds=diffIncomingProposals(state.doc.annotations,nextAnnotations)
  const folderChanged=(sync.folder_id!==undefined&&sync.folder_id!==state.doc.folder_id)||(sync.folder_path!==undefined&&sync.folder_path!==state.doc.folder_path)
  const tagsChanged=sync.tags!==null&&sync.tags!==undefined&&JSON.stringify(sync.tags)!==JSON.stringify(state.doc.tags||[])
  const orgChanged=folderChanged||tagsChanged
  const statusChanged=sync.status!==null&&sync.status!==undefined&&sync.status!==state.doc.status
  if(newProposedIds.length)onNewProposals?.(newProposedIds)
  state.doc.sync_version=sync.sync_version
  state.doc.updated_at=sync.updated_at
  if(sync.status!==null&&sync.status!==undefined)state.doc.status=sync.status
  if(sync.folder_id!==undefined)state.doc.folder_id=sync.folder_id
  if(sync.folder_path!==undefined)state.doc.folder_path=sync.folder_path
  if(sync.tags!==null&&sync.tags!==undefined)state.doc.tags=sync.tags
  if(sync.pending_count!==null&&sync.pending_count!==undefined)state.doc.pending_count=sync.pending_count
  if(sync.processed_count!==null&&sync.processed_count!==undefined)state.doc.processed_count=sync.processed_count
  if(sync.snapshot_count!==null&&sync.snapshot_count!==undefined)state.doc.snapshot_count=sync.snapshot_count
  if('latest_final_version' in sync&&sync.latest_final_version!==undefined)state.doc.latest_final_version=sync.latest_final_version
  if(sync.annotations!==null&&sync.annotations!==undefined)state.doc.annotations=sync.annotations
  return {newProposedIds,orgChanged,statusChanged}
 }
 function markRemoteContentChanged(remoteRev?:number) {
  clearTimeout(timer)
  state.remoteContentChanged=true
  if(remoteRev!==undefined&&remoteRev>state.latestRemoteContentRev){
   state.latestRemoteContentRev=remoteRev
   state.remoteContentIgnored=false
  }
 }
 function ignoreRemoteContent() {
  clearTimeout(timer)
  state.remoteContentChanged=true
  state.remoteContentIgnored=true
 }
 function mergeDocMeta(updated:Doc,onNewProposals?:(ids:string[])=>void):{newProposedIds:string[]} {
  if(updated.sync_version<state.doc.sync_version)return {newProposedIds:[]}
  const newProposedIds=diffIncomingProposals(state.doc.annotations,updated.annotations)
  if(newProposedIds.length)onNewProposals?.(newProposedIds)
  state.doc.sync_version=updated.sync_version
  state.doc.updated_at=updated.updated_at
  state.doc.status=updated.status
  state.doc.folder_id=updated.folder_id
  state.doc.folder_path=updated.folder_path
  state.doc.tags=updated.tags
  state.doc.pending_count=updated.pending_count
  if(updated.processed_count!==undefined)state.doc.processed_count=updated.processed_count
  state.doc.snapshot_count=updated.snapshot_count
  if(updated.latest_final_version!==undefined)state.doc.latest_final_version=updated.latest_final_version
  state.doc.annotations=updated.annotations
  if(updated.content_revision>state.doc.content_revision&&(state.dirty||state.pendingInput)){
   state.remote=updated
   markRemoteContentChanged(updated.content_revision)
  }
  return {newProposedIds}
 }
 async function syncRemoteContent(signal?:AbortSignal,onNewProposals?:(ids:string[])=>void,hasUnflushed?:()=>boolean):Promise<'applied'|'dirty'|'skipped'> {
  if(state.saving||state.busy||state.streaming||state.reloading||state.conflict)return 'skipped'
  if(state.dirty||state.pendingInput||hasUnflushed?.()){markRemoteContentChanged();return 'dirty'}
  const epochBefore=state.epoch
  const fresh=await getDoc(state.doc.id,signal)
  if(signal?.aborted||state.saving||state.busy||state.streaming||state.reloading||state.conflict)return 'skipped'
  if(state.dirty||state.pendingInput||hasUnflushed?.()||state.epoch!==epochBefore){
   state.remote=fresh
   markRemoteContentChanged(fresh.content_revision)
   return 'dirty'
  }
  if(fresh.content_revision<state.doc.content_revision)return 'skipped'
  const newProposedIds=diffIncomingProposals(state.doc.annotations,fresh.annotations)
  if(newProposedIds.length)onNewProposals?.(newProposedIds)
  adopt(fresh,true)
  return 'applied'
 }
 async function overwriteWithLocal():Promise<Doc> {
  clearTimeout(timer)
  return serialize(async()=>{
   state.saving=true
   let divergentConflict=false
   try{
    let lastError:unknown
    for(let attempt=0;attempt<2;attempt++){
     const baseDoc=await getDoc(state.doc.id)
     const epoch=state.epoch
     const sentContentRev=baseDoc.content_revision
     const sentTitle=state.title.trim()||'未命名文档'
     const sentMd=state.md
     const patchBody:Patch&{canonical_base_md?:string}={
      revision:baseDoc.revision,
      content_revision:sentContentRev,
      title:sentTitle,
      content_md:sentMd,
      doc_json:state.json,
     }
     if(state.canonicalBase!==null&&baseDoc.base_content_md===state.doc.base_content_md){
      patchBody.canonical_base_md=state.canonicalBase
     }
     try{
      const saved=await request<Doc>(docPath(state.doc.id),{method:'PATCH',body:patchBody})
      const matchesSubmitted=saved.content_md===sentMd&&saved.title===sentTitle&&(saved.content_revision===sentContentRev||saved.content_revision===sentContentRev+1)
      if(!matchesSubmitted){
       divergentConflict=true
       state.remote=saved
       state.conflict=true
       markRemoteContentChanged(saved.content_revision)
       state.error='保存响应包含其他窗口的新版本。本地编辑已保留，自动保存已暂停，请先对照服务器版本。'
       throw new ApiError(409,{error:'revision_conflict',message:state.error})
      }
      state.conflict=false
      state.remote=null
      state.remoteContentChanged=false
      state.remoteContentIgnored=false
      state.error=''
      adopt(saved,epoch===state.epoch&&!state.pendingInput)
      if((epoch!==state.epoch||state.pendingInput)&&state.dirty){
       timer=setTimeout(()=>void save().catch(()=>{}),650)
      }
      return saved
     }catch(error){
      lastError=error
      if(divergentConflict||!isRevisionConflict(error)||attempt===1)throw error
     }
    }
    throw lastError
   }catch(error){
    if(!divergentConflict)await fail(error)
    throw error
   }
   finally{state.saving=false}
  })
 }
 function cancelReload() {
  reloadSeq++
  if(reloadAbort){
   reloadAbort.abort()
   reloadAbort=null
  }
  state.reloading=false
 }
 function reload(options:{expectedEpoch?:number;hasPendingSource?:()=>boolean;signal?:AbortSignal}={}):Promise<'reloaded'|'aborted_dirty'|'cancelled'> {
  if(activeReloadPromise)return activeReloadPromise
  clearTimeout(timer)
  const capturedEpoch=options.expectedEpoch??state.epoch
  const capturedPending=state.pendingInput||!!options.hasPendingSource?.()
  const mySeq=++reloadSeq
  const ac=new AbortController()
  reloadAbort=ac
  const onOuterAbort=()=>ac.abort()
  if(options.signal){
   if(options.signal.aborted)ac.abort()
   else options.signal.addEventListener('abort',onOuterAbort,{once:true})
  }
  const run=serialize(async():Promise<'reloaded'|'aborted_dirty'|'cancelled'>=>{
   if(mySeq!==reloadSeq||ac.signal.aborted)return 'cancelled'
   const preDirty=state.epoch!==capturedEpoch||(!capturedPending&&(state.pendingInput||!!options.hasPendingSource?.()))
   if(preDirty){
    markRemoteContentChanged()
    return 'aborted_dirty'
   }
   state.reloading=true
   let doc:Doc
   try{
    doc=await getDoc(state.doc.id,ac.signal)
   }catch(error){
    if(mySeq!==reloadSeq||ac.signal.aborted||(error instanceof DOMException&&error.name==='AbortError')||(error instanceof Error&&error.name==='AbortError')){
     return 'cancelled'
    }
    throw error
   }finally{
    if(reloadAbort===ac)reloadAbort=null
    state.reloading=false
   }
   if(mySeq!==reloadSeq||ac.signal.aborted)return 'cancelled'
   const hasNewInput=state.epoch!==capturedEpoch||(!capturedPending&&(state.pendingInput||!!options.hasPendingSource?.()))
   if(hasNewInput){
    state.remote=doc
    markRemoteContentChanged(doc.content_revision)
    return 'aborted_dirty'
   }
   adopt(doc,true)
   state.pendingInput=false
   state.conflict=false
   state.remote=null
   state.remoteContentChanged=false
   state.remoteContentIgnored=false
   state.latestRemoteContentRev=doc.content_revision
   state.error=''
   return 'reloaded'
  })
  const tracked=run.finally(()=>{
   options.signal?.removeEventListener('abort',onOuterAbort)
   if(activeReloadPromise===tracked)activeReloadPromise=null
  })
  activeReloadPromise=tracked
  return tracked
 }
 function dispose(){clearTimeout(timer);cancelReload();streamAbort.abort()}
 return {state,edit,setPendingInput,needsUnloadGuard,save,mutation,patch,stream,applyMetaSync,mergeDocMeta,markRemoteContentChanged,ignoreRemoteContent,syncRemoteContent,overwriteWithLocal,reload,cancelReload,dispose}
}
export type DocumentSession=ReturnType<typeof documentSession>
