import {diffArrays} from 'diff'
export type LocalDiff = {id:string;before:string;after:string;start:number;end:number;baseStart:number;baseEnd:number;paragraph:number}
export const cpSlice = (text:string,start:number,end?:number) => Array.from(text).slice(start,end).join('')

/** Bound work for large pastes. Small nearby edits form one reversible card. */
export function manualDiffs(before:string,after:string):LocalDiff[] {
 if (before===after) return []
 const old=Array.from(before), now=Array.from(after)
 let parts:{value:string[];count:number;added?:boolean;removed?:boolean}[]|undefined
 if (Math.max(old.length,now.length)<=32000) parts=diffArrays(old,now,{timeout:35,maxEditLength:4000})
 if (!parts) {
  let start=0,end=0
  while(start<Math.min(old.length,now.length)&&old[start]===now[start])start++
  while(end<Math.min(old.length,now.length)-start&&old[old.length-1-end]===now[now.length-1-end])end++
  parts=[{value:old.slice(0,start),count:start},{value:old.slice(start,old.length-end),removed:true,count:old.length-start-end},{value:now.slice(start,now.length-end),added:true,count:now.length-start-end}]
 }
 let i=0,j=0,active:LocalDiff|null=null
 const result:LocalDiff[]=[]
 const finish=()=>{if(active){active.id=[active.baseStart,active.baseEnd,active.start,active.end].join(':');result.push(active);active=null}}
 parts.forEach((part,index)=>{
  const text=part.value.join(''),size=part.value.length
  if (!part.added&&!part.removed) {
   const next=parts![index+1]
   if (active&&size<10&&!text.includes('\n\n')&&next&&(next.added||next.removed)) {
    active.before+=text;active.after+=text;active.baseEnd+=size;active.end+=size
   } else finish()
   i+=size;j+=size;return
  }
  active??={id:'',before:'',after:'',start:j,end:j,baseStart:i,baseEnd:i,paragraph:now.slice(0,j).join('').split('\n\n').length}
  if(part.removed){active.before+=text;i+=size;active.baseEnd=i}
  if(part.added){active.after+=text;j+=size;active.end=j}
 })
 finish()
 return result
}
export function undoDiff(current:string,diff:LocalDiff) {
 if(cpSlice(current,diff.start,diff.end)!==diff.after)throw new Error('这处内容已经变化，请重新选择修改记录')
 return cpSlice(current,0,diff.start)+diff.before+cpSlice(current,diff.end)
}
