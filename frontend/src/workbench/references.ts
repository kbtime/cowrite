import {request} from '../api'
import {docPath} from './api'

export const referencePurposes = [
  {value:'knowledge',label:'知识'},
  {value:'wording',label:'措辞'},
  {value:'template',label:'指定模板'},
] as const
export type ReferencePurpose = typeof referencePurposes[number]['value']
export interface Candidate {
  doc_id:string
  snapshot_id:string|null
  title:string
  version_no:number|null
  finalized_at:string|null
  folder_id:string|null
  status:string
  tags:string[]
}
export interface ReferenceSource {
  doc_id:string
  snapshot_id:string
  title:string
  version_no:number
  finalized_at:string
  purpose:ReferencePurpose
  folder_path:string|null
  position:number
  parts:number
  completed:number
}
export interface ReadingPlan {
  id:string
  state:'planned'|'reading'|'paused'|'ready'|'writing'|'consumed'
  sources:ReferenceSource[]
  errors:{source_position:number;part:number;error_code:string}[]
  conflicts:{source_position:number;part:number;conflict:string}[]
  review_conflict:string|null
  review_error:string|null
  model:string
  connection:string
}
export type ReadingPhase = 'select'|'confirm'|'reading'|'paused'|'ready'
export interface ReadingState {
  phase:ReadingPhase
  selected:number
  planId:string|null
  canDraft:boolean
  confirmConflicts:boolean
}
export function referencePreview(docId:string,snapshotId:string){
  return request<{title:string;version_no:number;content_md:string}>(
    docPath(docId)+'/finals/'+encodeURIComponent(snapshotId)+'/preview',
  )
}
export function referencePurpose(value:ReferencePurpose){
  return referencePurposes.find(purpose=>purpose.value===value)?.label || value
}
