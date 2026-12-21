import {diffArrays} from 'diff'
export type LocalDiff = {id:string;before:string;after:string;start:number;end:number;baseStart:number;baseEnd:number;paragraph:number}
export const cpSlice = (text:string,start:number,end?:number) => Array.from(text).slice(start,end).join('')

const FINE_CP_LIMIT = 1500
const SENTENCE_RE = /[^，。！？；,.!?;:\n]+[，。！？；,.!?;:\n]*|./gu

type DiffPart = {text:string;cpLen:number;added?:boolean;removed?:boolean}

function cpLength(str:string):number {
 let n=0
 for(let i=0;i<str.length;i++){
  const c=str.charCodeAt(i)
  if(c>=0xd800&&c<=0xdbff&&i+1<str.length){
   const next=str.charCodeAt(i+1)
   if(next>=0xdc00&&next<=0xdfff)i++
  }
  n++
 }
 return n
}

function isLowSurrogate(str:string,idx:number):boolean {
 const c=str.charCodeAt(idx)
 return c>=0xdc00&&c<=0xdfff
}

function isHighSurrogate(str:string,idx:number):boolean {
 const c=str.charCodeAt(idx)
 return c>=0xd800&&c<=0xdbff
}

function trimCommonUtf16(a:string,b:string):{p:number;s:number} {
 const minLen=Math.min(a.length,b.length)
 let p=0
 while(p<minLen&&a.charCodeAt(p)===b.charCodeAt(p))p++
 if(p>0&&((p<a.length&&isLowSurrogate(a,p))||(p<b.length&&isLowSurrogate(b,p))||(isHighSurrogate(a,p-1)||isHighSurrogate(b,p-1))))p--
 let s=0
 const maxS=minLen-p
 while(s<maxS&&a.charCodeAt(a.length-1-s)===b.charCodeAt(b.length-1-s))s++
 if(s>0&&((a.length-s<a.length&&isLowSurrogate(a,a.length-s))||(b.length-s<b.length&&isLowSurrogate(b,b.length-s))))s--
 return {p,s}
}

function isSimilarLine(a:string,b:string):boolean {
 if(!a||!b)return false
 const {p,s}=trimCommonUtf16(a,b)
 const shared=p+s
 return shared>=32||shared*4>=Math.min(a.length,b.length)
}

function refineLineHunk(remLines:string[],addLines:string[],parts:DiffPart[]) {
 if(remLines.length===1&&addLines.length===1){
  fineChunkParts(remLines[0]!,addLines[0]!,parts)
  return
 }
 if(remLines.length===addLines.length&&remLines.length>1){
  for(let k=0;k<remLines.length;k++){
   fineChunkParts(remLines[k]!,addLines[k]!,parts)
  }
  return
 }
 const remText=remLines.join(''),addText=addLines.join('')
 if(Math.max(remText.length,addText.length)<=FINE_CP_LIMIT){
  fineChunkParts(remText,addText,parts)
  return
 }
 let aStart=0,aEnd=remLines.length,bStart=0,bEnd=addLines.length
 while(aStart<aEnd&&bStart<bEnd&&isSimilarLine(remLines[aStart]!,addLines[bStart]!)){
  fineChunkParts(remLines[aStart]!,addLines[bStart]!,parts)
  aStart++;bStart++
 }
 const tailPairs:[string,string][]=[]
 while(aStart<aEnd&&bStart<bEnd&&isSimilarLine(remLines[aEnd-1]!,addLines[bEnd-1]!)){
  tailPairs.push([remLines[aEnd-1]!,addLines[bEnd-1]!])
  aEnd--;bEnd--
 }
 tailPairs.reverse()
 const midRem=remLines.slice(aStart,aEnd).join('')
 const midAdd=addLines.slice(bStart,bEnd).join('')
 if(midRem&&midAdd)fineChunkParts(midRem,midAdd,parts)
 else if(midRem)parts.push({text:midRem,cpLen:cpLength(midRem),removed:true})
 else if(midAdd)parts.push({text:midAdd,cpLen:cpLength(midAdd),added:true})
 for(const [al,bl] of tailPairs)fineChunkParts(al,bl,parts)
}

function splitLinesKeepEnds(str:string):string[] {
 return str.match(/[^\n]*\n|[^\n]+/g)||[]
}

function fineChunkParts(a:string,b:string,out:DiffPart[]) {
 if(a===b){
  if(a)out.push({text:a,cpLen:cpLength(a)})
  return
 }
 const {p,s}=trimCommonUtf16(a,b)
 if(p>0){
  const pre=a.slice(0,p)
  out.push({text:pre,cpLen:cpLength(pre)})
 }
 const ca=a.slice(p,a.length-s)
 const cb=b.slice(p,b.length-s)
 if(!ca){
  out.push({text:cb,cpLen:cpLength(cb),added:true})
 }else if(!cb){
  out.push({text:ca,cpLen:cpLength(ca),removed:true})
 }else{
  const caLen=cpLength(ca),cbLen=cpLength(cb)
  if(Math.max(caLen,cbLen)<=FINE_CP_LIMIT){
   const changes=diffArrays(Array.from(ca),Array.from(cb),{timeout:25,maxEditLength:3000})
   if(changes){
    for(const ch of changes){
     out.push({text:ch.value.join(''),cpLen:ch.value.length,added:ch.added,removed:ch.removed})
    }
   }else{
    out.push({text:ca,cpLen:caLen,removed:true})
    out.push({text:cb,cpLen:cbLen,added:true})
   }
  }else{
   const sa=ca.match(SENTENCE_RE)||[ca]
   const sb=cb.match(SENTENCE_RE)||[cb]
   if(sa.length>1&&sb.length>1&&Math.max(sa.length,sb.length)<=2000){
    const sChanges=diffArrays(sa,sb,{timeout:25,maxEditLength:2000})
    if(sChanges){
     let idx=0
     while(idx<sChanges.length){
      const cur=sChanges[idx]!
      if(!cur.added&&!cur.removed){
       const t=cur.value.join('')
       out.push({text:t,cpLen:cpLength(t)})
       idx++
       continue
      }
      let rem='',add=''
      while(idx<sChanges.length&&(sChanges[idx]!.added||sChanges[idx]!.removed)){
       if(sChanges[idx]!.removed)rem+=sChanges[idx]!.value.join('')
       if(sChanges[idx]!.added)add+=sChanges[idx]!.value.join('')
       idx++
      }
      if(rem&&add){
       const {p:p2,s:s2}=trimCommonUtf16(rem,add)
       if(p2>0){const t=rem.slice(0,p2);out.push({text:t,cpLen:cpLength(t)})}
       const r2=rem.slice(p2,rem.length-s2),a2=add.slice(p2,add.length-s2)
       const r2L=cpLength(r2),a2L=cpLength(a2)
       if(!r2)out.push({text:a2,cpLen:a2L,added:true})
       else if(!a2)out.push({text:r2,cpLen:r2L,removed:true})
       else if(Math.max(r2L,a2L)<=FINE_CP_LIMIT){
        const sub=diffArrays(Array.from(r2),Array.from(a2),{timeout:15,maxEditLength:2000})
        if(sub)for(const c of sub)out.push({text:c.value.join(''),cpLen:c.value.length,added:c.added,removed:c.removed})
        else{out.push({text:r2,cpLen:r2L,removed:true});out.push({text:a2,cpLen:a2L,added:true})}
       }else{
        out.push({text:r2,cpLen:r2L,removed:true})
        out.push({text:a2,cpLen:a2L,added:true})
       }
       if(s2>0){const t=rem.slice(rem.length-s2);out.push({text:t,cpLen:cpLength(t)})}
      }else if(rem)out.push({text:rem,cpLen:cpLength(rem),removed:true})
      else if(add)out.push({text:add,cpLen:cpLength(add),added:true})
     }
    }else{
     out.push({text:ca,cpLen:caLen,removed:true})
     out.push({text:cb,cpLen:cbLen,added:true})
    }
   }else{
    out.push({text:ca,cpLen:caLen,removed:true})
    out.push({text:cb,cpLen:cbLen,added:true})
   }
  }
 }
 if(s>0){
  const suf=a.slice(a.length-s)
  out.push({text:suf,cpLen:cpLength(suf)})
 }
}

/** Two-level hierarchical diff with O(N) common prefix/suffix trim and incremental paragraph counts. */
export function manualDiffs(before:string,after:string):LocalDiff[] {
 if(before===after)return []
 const {p,s}=trimCommonUtf16(before,after)
 const parts:DiffPart[]=[]
 if(p>0){
  const pre=before.slice(0,p)
  parts.push({text:pre,cpLen:cpLength(pre)})
 }
 const bMid=before.slice(p,before.length-s)
 const aMid=after.slice(p,after.length-s)
 if(!bMid){
  parts.push({text:aMid,cpLen:cpLength(aMid),added:true})
 }else if(!aMid){
  parts.push({text:bMid,cpLen:cpLength(bMid),removed:true})
 }else if(Math.max(bMid.length,aMid.length)<=FINE_CP_LIMIT){
  fineChunkParts(bMid,aMid,parts)
 }else{
  const bLines=splitLinesKeepEnds(bMid)
  const aLines=splitLinesKeepEnds(aMid)
  if(bLines.length>1||aLines.length>1){
   const lineDiff=diffArrays(bLines,aLines,{timeout:30})
   if(lineDiff){
    let idx=0
    while(idx<lineDiff.length){
     const cur=lineDiff[idx]!
     if(!cur.added&&!cur.removed){
      const t=cur.value.join('')
      parts.push({text:t,cpLen:cpLength(t)})
      idx++
      continue
     }
     const remLines:string[]=[],addLines:string[]=[]
     while(idx<lineDiff.length&&(lineDiff[idx]!.added||lineDiff[idx]!.removed)){
      if(lineDiff[idx]!.removed)remLines.push(...lineDiff[idx]!.value)
      if(lineDiff[idx]!.added)addLines.push(...lineDiff[idx]!.value)
      idx++
     }
     if(remLines.length&&addLines.length)refineLineHunk(remLines,addLines,parts)
     else if(remLines.length){const rem=remLines.join('');parts.push({text:rem,cpLen:cpLength(rem),removed:true})}
     else if(addLines.length){const add=addLines.join('');parts.push({text:add,cpLen:cpLength(add),added:true})}
    }
   }else{
    fineChunkParts(bMid,aMid,parts)
   }
  }else{
   fineChunkParts(bMid,aMid,parts)
  }
 }
 if(s>0){
  const suf=before.slice(before.length-s)
  parts.push({text:suf,cpLen:cpLength(suf)})
 }

 let i=0,j=0,active:LocalDiff|null=null
 let paragraph=1,prevNewline=false
 const advanceParagraph=(text:string)=>{
  for(let k=0;k<text.length;k++){
   const code=text.charCodeAt(k)
   if(code===13)continue
   if(code===10){
    if(prevNewline){paragraph++;prevNewline=false}
    else prevNewline=true
   }else{
    prevNewline=false
   }
  }
 }
 const result:LocalDiff[]=[]
 const finish=()=>{if(active){active.id=[active.baseStart,active.baseEnd,active.start,active.end].join(':');result.push(active);active=null}}
 for(let index=0;index<parts.length;index++){
  const part=parts[index]!
  if(!part.added&&!part.removed){
   const next=parts[index+1]
   if(active&&part.cpLen<10&&!part.text.includes('\n\n')&&next&&(next.added||next.removed)){
    active.before+=part.text;active.after+=part.text;active.baseEnd+=part.cpLen;active.end+=part.cpLen
   }else finish()
   i+=part.cpLen;j+=part.cpLen;advanceParagraph(part.text)
   continue
  }
  active??={id:'',before:'',after:'',start:j,end:j,baseStart:i,baseEnd:i,paragraph}
  if(part.removed){active.before+=part.text;i+=part.cpLen;active.baseEnd=i}
  if(part.added){active.after+=part.text;j+=part.cpLen;active.end=j;advanceParagraph(part.text)}
 }
 finish()
 return result
}
export function undoDiff(current:string,diff:LocalDiff) {
 if(cpSlice(current,diff.start,diff.end)!==diff.after)throw new Error('这处内容已经变化，请重新选择修改记录')
 return cpSlice(current,0,diff.start)+diff.before+cpSlice(current,diff.end)
}
