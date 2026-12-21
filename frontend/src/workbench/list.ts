export type ListState = {page:number; page_size:20|50; q:string; status:string; folder_id:string; tag:string}
type Query = Record<string,unknown>
export function listState(query:Query, change:Partial<ListState> = {}): ListState {
 const state:ListState = {
  page:Math.max(1, Number(query.page)||1),
  page_size:Number(query.page_size) === 50 ? 50 : 20,
  q:String(query.q||'').slice(0,300),
  status:['pending_review','revising','finalized'].includes(String(query.status)) ? String(query.status) : '',
  folder_id:String(query.folder_id||'').trim().slice(0,100),
  tag:String(query.tag||'').trim().slice(0,60),
 }
 if ('q' in change || 'status' in change || 'page_size' in change || 'folder_id' in change || 'tag' in change) state.page=1
 return {...state,...change}
}
export function pageNumbers(page:number, totalPages:number) {
 const start=Math.max(1,Math.min(page-1,totalPages-2))
 return Array.from({length:Math.min(3,totalPages)},(_,index)=>start+index)
}
export function listQuery(state:ListState) {
 return {
  page:String(state.page),
  page_size:String(state.page_size),
  ...(state.q?{q:state.q}:{}),
  ...(state.status?{status:state.status}:{}),
  ...(state.folder_id?{folder_id:state.folder_id}:{}),
  ...(state.tag?{tag:state.tag}:{}),
 }
}
export function validateUpload(file:File) {
 if (!/\.(md|markdown|txt)$/i.test(file.name)) return '请选择 .md、.markdown 或 .txt 文本文件'
 if (file.size>2*1024*1024) return '文件不能超过 2 MiB'
 return ''
}
