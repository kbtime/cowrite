import {reactive} from 'vue'
import {ApiError,errorMessage,request} from '../api'
import {docPath,getDoc,revise} from './api'
import type {Annotation,Doc,DocSync,Model,Patch} from './types'

/** One mutation queue owns the revision. Failed saves never erase the local draft. */
export function documentSession(initial:Doc) {
 const state=reactive({
  doc:initial,title:initial.title,md:initial.content_md,json:initial.doc_json,
  canonicalBase:null as string|null,
  dirty:false,saving:false,busy:false,streaming:false,conflict:false,remoteContentChanged:false,error:'',remote:null as Doc|null,epoch:0,
 })
 let queue:Promise<unknown>=Promise.resolve(),timer:ReturnType<typeof setTimeout>|undefined
 const streamAbort=new AbortController()
 const serialize=<T>(work:()=>Promise<T>)=>{
  const next=queue.then(work,work)
  queue=next.catch(()=>{})
  return next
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
  state.dirty=state.title!==state.doc.title||state.md!==state.doc.content_md||JSON.stringify(state.json)!==JSON.stringify(state.doc.doc_json)||(state.canonicalBase!==null&&state.canonicalBase!==state.doc.base_content_md)
  clearTimeout(timer)
  if(state.dirty&&!state.conflict&&!state.remoteContentChanged)timer=setTimeout(()=>void save().catch(()=>{}),650)
 }
 function adopt(doc:Doc,body=true) {
  state.doc=doc
  if(state.canonicalBase===doc.base_content_md)state.canonicalBase=null
  if(body){state.title=doc.title;state.md=doc.content_md;state.json=doc.doc_json;state.canonicalBase=null;state.dirty=false;state.remoteContentChanged=false;state.epoch++}
 }
 async function fail(error:unknown) {
  const conflictBypass=false
  if(error instanceof ApiError&&error.status===409&&!conflictBypass){
   state.conflict=true;state.error='服务器已有新版本。本地编辑已保留，请先复制本地稿，再加载服务器版本。'
   try{state.remote=await getDoc(state.doc.id)}catch{/* Keep the draft even when the comparison request fails. */}
  }else state.error=errorMessage(error)
 }
 async function saveNow() {
  if(state.conflict)throw new Error(state.error)
  state.saving=true
  try {
   while(state.dirty) {
    const epoch=state.epoch
    const patch:Patch&{canonical_base_md?:string}={revision:state.doc.revision,content_revision:state.doc.content_revision,title:state.title.trim()||'未命名文档',content_md:state.md,doc_json:state.json}
    if(state.canonicalBase!==null)patch.canonical_base_md=state.canonicalBase
    const doc=await request<Doc>(docPath(state.doc.id),{method:'PATCH',body:patch})
    adopt(doc,epoch===state.epoch)
    state.error=''
   }
  }catch(error){await fail(error);throw error}
  finally{state.saving=false}
 }
 function save(){clearTimeout(timer);return serialize(saveNow)}
 async function mutation(work:(doc:Doc)=>Promise<Doc>,options:{localErrors?:boolean}={}) {
  clearTimeout(timer)
  return serialize(async()=>{
   await saveNow()
   state.busy=true;const epoch=state.epoch
   try {
    const doc=await work(state.doc)
    if(epoch!==state.epoch&&doc.content_md!==state.doc.content_md){
     state.remote=doc;state.conflict=true
     state.error='操作期间正文发生了本地编辑。已保留本地稿，请复制后加载服务器版本。'
     adopt(doc,false)
    }else adopt(doc,epoch===state.epoch)
    if(!state.conflict)state.error=''
    return doc
   }catch(error){if(!options.localErrors||(error instanceof ApiError&&error.code==='revision_conflict'))await fail(error);throw error}
   finally{state.busy=false}
  })
 }
 function patch(value:Omit<Patch,'revision'|'content_revision'>) {
  return mutation(doc=>request<Doc>(docPath(doc.id),{method:'PATCH',body:{...value,revision:doc.revision,content_revision:doc.content_revision}}))
 }
 function stream(ids:string[],model:Model,followUp='') {
  clearTimeout(timer)
  return serialize(async()=>{
   await saveNow()
   state.streaming=true;state.error=''
   const original=state.doc.content_md,epoch=state.epoch
   try {
    await revise(state.doc.id,state.doc.revision,ids,model,followUp,event=>{
     if(event.event==='proposal'||event.event==='full_proposal'){
      const annotation=event.data.annotation as Annotation|undefined
      if(annotation){state.doc.annotations=state.doc.annotations.filter(item=>item.id!==annotation.id).concat(annotation)}
     }
     if(event.event==='proposal_error')state.error=String(event.data.message||event.data.error||'一条修订未能完成，请检查指令后重试')
    },streamAbort.signal)
    const remote=await getDoc(state.doc.id)
    if(remote.content_md!==original&&epoch!==state.epoch){
     state.remote=remote;state.conflict=true;state.error='生成期间服务器正文有更新，本地编辑已保留。请复制后加载服务器版本。';adopt(remote,false)
    }else adopt(remote,epoch===state.epoch)
   }catch(error){
    // A disconnected stream may already have persisted proposals and advanced revision.
    try{adopt(await getDoc(state.doc.id),false)}catch{/* Do not mask the original stream error. */}
    await fail(error);throw error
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
 function applyMetaSync(sync:DocSync,onNewProposals?:(ids:string[])=>void):{newProposedIds:string[];orgChanged:boolean} {
  if(sync.sync_version<state.doc.sync_version)return {newProposedIds:[],orgChanged:false}
  const nextAnnotations=sync.annotations??state.doc.annotations
  const newProposedIds=diffIncomingProposals(state.doc.annotations,nextAnnotations)
  const folderChanged=(sync.folder_id!==undefined&&sync.folder_id!==state.doc.folder_id)||(sync.folder_path!==undefined&&sync.folder_path!==state.doc.folder_path)
  const tagsChanged=sync.tags!==null&&sync.tags!==undefined&&JSON.stringify(sync.tags)!==JSON.stringify(state.doc.tags||[])
  const orgChanged=folderChanged||tagsChanged
  if(newProposedIds.length)onNewProposals?.(newProposedIds)
  state.doc.sync_version=sync.sync_version
  state.doc.updated_at=sync.updated_at
  if(sync.status!==null&&sync.status!==undefined)state.doc.status=sync.status
  if(sync.folder_id!==undefined)state.doc.folder_id=sync.folder_id
  if(sync.folder_path!==undefined)state.doc.folder_path=sync.folder_path
  if(sync.tags!==null&&sync.tags!==undefined)state.doc.tags=sync.tags
  if(sync.pending_count!==null&&sync.pending_count!==undefined)state.doc.pending_count=sync.pending_count
  if(sync.snapshot_count!==null&&sync.snapshot_count!==undefined)state.doc.snapshot_count=sync.snapshot_count
  if(sync.annotations!==null&&sync.annotations!==undefined)state.doc.annotations=sync.annotations
  return {newProposedIds,orgChanged}
 }
 function markRemoteContentChanged() {
  clearTimeout(timer)
  state.remoteContentChanged=true
 }
 async function syncRemoteContent(signal?:AbortSignal,onNewProposals?:(ids:string[])=>void):Promise<'applied'|'dirty'|'skipped'> {
  if(state.saving||state.busy||state.streaming||state.conflict)return 'skipped'
  if(state.dirty){markRemoteContentChanged();return 'dirty'}
  const epochBefore=state.epoch
  const fresh=await getDoc(state.doc.id,signal)
  if(signal?.aborted||state.saving||state.busy||state.streaming||state.conflict)return 'skipped'
  if(state.dirty||state.epoch!==epochBefore){
   state.remote=fresh
   markRemoteContentChanged()
   return 'dirty'
  }
  if(fresh.content_revision<state.doc.content_revision)return 'skipped'
  const newProposedIds=diffIncomingProposals(state.doc.annotations,fresh.annotations)
  if(newProposedIds.length)onNewProposals?.(newProposedIds)
  adopt(fresh,true)
  state.remoteContentChanged=false
  return 'applied'
 }
 async function reload() {
  clearTimeout(timer)
  return serialize(async()=>{
   const doc=await getDoc(state.doc.id);adopt(doc);state.conflict=false;state.remote=null;state.remoteContentChanged=false;state.error=''
  })
 }
 function dispose(){clearTimeout(timer);streamAbort.abort()}
 return {state,edit,save,mutation,patch,stream,applyMetaSync,markRemoteContentChanged,syncRemoteContent,reload,dispose}
}
export type DocumentSession=ReturnType<typeof documentSession>
