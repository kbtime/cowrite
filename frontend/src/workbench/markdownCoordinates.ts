import {diffArrays} from 'diff'
import {cpSlice,manualDiffs} from './diff'

type Segment={canonicalStart:number;rawStart:number;length:number}
type Range={start:number;end:number}
type LineInfo={rawLine:string;body:string;start:number;len:number;bodyLen:number;looseKey:string}

function splitLines(text:string):LineInfo[] {
 const out:LineInfo[]=[]
 let cp=0
 const rawLines=text.match(/[^\n]*\n|[^\n]+/g)||[]
 for(const rawLine of rawLines){
  const len=Array.from(rawLine).length
  const body=rawLine.replace(/\r?\n$/,'')
  const bodyLen=Array.from(body).length
  out.push({rawLine,body,start:cp,len,bodyLen,looseKey:body.replace(/\s+/g,' ').trim()})
  cp+=len
 }
 return out
}

function diffCodepoints(ca:string[],ra:string[],ci:number,ri:number,segs:Segment[]) {
 let prefix=0,suffix=0
 const minLen=Math.min(ca.length,ra.length)
 while(prefix<minLen&&ca[prefix]===ra[prefix])prefix++
 while(suffix<minLen-prefix&&ca[ca.length-1-suffix]===ra[ra.length-1-suffix])suffix++
 if(prefix)segs.push({canonicalStart:ci,rawStart:ri,length:prefix})
 const cMid=ca.slice(prefix,ca.length-suffix),rMid=ra.slice(prefix,ra.length-suffix)
 if(cMid.length&&rMid.length&&Math.max(cMid.length,rMid.length)<=12000){
  const changes=diffArrays(cMid,rMid,{timeout:150,maxEditLength:12000})
  if(changes){
   let i=ci+prefix,j=ri+prefix
   for(const change of changes){
    if(!change.added&&!change.removed)segs.push({canonicalStart:i,rawStart:j,length:change.value.length})
    if(!change.added)i+=change.value.length
    if(!change.removed)j+=change.value.length
   }
  }
 }
 if(suffix)segs.push({canonicalStart:ci+ca.length-suffix,rawStart:ri+ra.length-suffix,length:suffix})
}

function buildSegments(raw:string,canonical:string):Segment[] {
 const srcArr=Array.from(raw),canArr=Array.from(canonical)
 if(raw===canonical)return srcArr.length?[{canonicalStart:0,rawStart:0,length:srcArr.length}]:[]
 const cAll=splitLines(canonical),rAll=splitLines(raw)
 // Align non-empty lines first so extra/missing blank lines never split table/list hunks.
 const cNE=cAll.filter(l=>l.body.trim().length>0)
 const rNE=rAll.filter(l=>l.body.trim().length>0)
 const pairs:[LineInfo,LineInfo][]=[]
 const exactDiff=diffArrays(cNE.map(l=>l.body),rNE.map(l=>l.body))||[]
 let ci=0,ri=0
 for(let idx=0;idx<exactDiff.length;idx++){
  const part=exactDiff[idx]!
  if(!part.added&&!part.removed){
   for(let k=0;k<part.value.length;k++)pairs.push([cNE[ci+k]!,rNE[ri+k]!])
   ci+=part.value.length;ri+=part.value.length
   continue
  }
  const cH:LineInfo[]=[],rH:LineInfo[]=[]
  while(idx<exactDiff.length&&(exactDiff[idx]!.added||exactDiff[idx]!.removed)){
   const cur=exactDiff[idx]!
   if(cur.removed)for(let k=0;k<cur.value.length;k++)cH.push(cNE[ci++]!)
   if(cur.added)for(let k=0;k<cur.value.length;k++)rH.push(rNE[ri++]!)
   idx++
  }
  idx--
  if(!cH.length||!rH.length)continue
  const looseDiff=diffArrays(cH.map(l=>l.looseKey),rH.map(l=>l.looseKey))||[]
  let lci=0,lri=0
  for(let li=0;li<looseDiff.length;li++){
   const lp=looseDiff[li]!
   if(!lp.added&&!lp.removed){
    for(let k=0;k<lp.value.length;k++)pairs.push([cH[lci+k]!,rH[lri+k]!])
    lci+=lp.value.length;lri+=lp.value.length
    continue
   }
   const subC:LineInfo[]=[],subR:LineInfo[]=[]
   while(li<looseDiff.length&&(looseDiff[li]!.added||looseDiff[li]!.removed)){
    const cur=looseDiff[li]!
    if(cur.removed)for(let k=0;k<cur.value.length;k++)subC.push(cH[lci++]!)
    if(cur.added)for(let k=0;k<cur.value.length;k++)subR.push(rH[lri++]!)
    li++
   }
   li--
   if(subC.length>0&&subC.length===subR.length){
    for(let k=0;k<subC.length;k++)pairs.push([subC[k]!,subR[k]!])
   }else if(subC.length>0&&subR.length>subC.length){
    const subRFiltered=subR.filter((line,idx)=>!(idx>0&&/^\s*(?:=+|-+)\s*$/.test(line.body)))
    if(subC.length===subRFiltered.length){
     for(let k=0;k<subC.length;k++)pairs.push([subC[k]!,subRFiltered[k]!])
    }
   }
  }
 }
 const segs:Segment[]=[]
 let cCursor=0,rCursor=0
 for(const [cl,rl] of pairs){
  if(cl.start>cCursor&&rl.start>rCursor){
   diffCodepoints(canArr.slice(cCursor,cl.start),srcArr.slice(rCursor,rl.start),cCursor,rCursor,segs)
  }
  if(cl.body===rl.body){
   if(cl.bodyLen)segs.push({canonicalStart:cl.start,rawStart:rl.start,length:cl.bodyLen})
  }else{
   diffCodepoints(canArr.slice(cl.start,cl.start+cl.bodyLen),srcArr.slice(rl.start,rl.start+rl.bodyLen),cl.start,rl.start,segs)
  }
  cCursor=cl.start+cl.bodyLen
  rCursor=rl.start+rl.bodyLen
 }
 if(cCursor<canArr.length&&rCursor<srcArr.length){
  diffCodepoints(canArr.slice(cCursor),srcArr.slice(rCursor),cCursor,rCursor,segs)
 }
 const merged:Segment[]=[]
 for(const s of segs){
  const prev=merged[merged.length-1]
  if(prev&&prev.canonicalStart+prev.length===s.canonicalStart&&prev.rawStart+prev.length===s.rawStart){
   prev.length+=s.length
  }else merged.push({...s})
 }
 return merged
}

/** Only exact unchanged characters establish a coordinate mapping. The parser
 * remains the authority: a projected edit is accepted only after a full roundtrip. */
export function markdownCoordinates(raw:string,canonical:string,normalize?:(text:string)=>string) {
 const rawLen=Array.from(raw).length,canLen=Array.from(canonical).length
 const segments=buildSegments(raw,canonical)
 function pointCandidates(offset:number,direction:'raw'|'canonical',bias:'start'|'end',allowGap:boolean):number[] {
  const srcTotal=direction==='raw'?canLen:rawLen
  const dstTotal=direction==='raw'?rawLen:canLen
  const exact:number[]=[]
  for(const segment of segments){
   const from=direction==='raw'?segment.canonicalStart:segment.rawStart
   const to=direction==='raw'?segment.rawStart:segment.canonicalStart
   if(from<=offset&&offset<=from+segment.length)exact.push(to+offset-from)
  }
  if(!allowGap){
   if(exact.length)return [bias==='start'?Math.max(...exact):Math.min(...exact)]
   if(raw===canonical&&offset===0)return [0]
   return []
  }
  const cands:number[]=[]
  const push=(n:number)=>{if(n>=0&&n<=dstTotal&&!cands.includes(n))cands.push(n)}
  if(exact.length){
   const ordered=exact.slice().sort((a,b)=>bias==='start'?b-a:a-b)
   for(const n of ordered)push(n)
  }
  if(raw===canonical&&offset===0)push(0)
  // Include leading, internal, and trailing small escaped/normalized gaps and
  // exact gap endpoints (e.g. `H1\~H4` vs `H1~H4`, `<x>` vs `&lt;x&gt;`, CRLF).
  // Every candidate pair is accepted only after parser roundtrip verification.
  for(let i=0;i<=segments.length;i++){
   const prev=i>0?segments[i-1]!:null
   const next=i<segments.length?segments[i]!:null
   const prevFromEnd=prev?(direction==='raw'?prev.canonicalStart:prev.rawStart)+prev.length:0
   if(prevFromEnd>offset)break
   const nextFromStart=next?(direction==='raw'?next.canonicalStart:next.rawStart):srcTotal
   if(offset>=prevFromEnd&&offset<=nextFromStart){
    const prevToEnd=prev?(direction==='raw'?prev.rawStart:prev.canonicalStart)+prev.length:0
    const nextToStart=next?(direction==='raw'?next.rawStart:next.canonicalStart):dstTotal
    const srcGap=nextFromStart-prevFromEnd,dstGap=nextToStart-prevToEnd
    if((srcGap>0||dstGap>0)&&srcGap<=8&&dstGap>=0&&dstGap<=8){
     if(bias==='start'){push(prevToEnd);push(nextToStart)}
     else{push(nextToStart);push(prevToEnd)}
    }
   }
  }
  return cands
 }
 const verified=new Map<string,Range|null>()
 let canonicalNonIdempotent:boolean|null=null
 function isCanonicalNonIdempotent():boolean {
  if(canonicalNonIdempotent===null)canonicalNonIdempotent=!!normalize&&normalize(canonical)!==canonical
  return canonicalNonIdempotent
 }
 function range(start:number,end:number,direction:'raw'|'canonical',verify=true):Range|null {
  const allowGap=verify&&!!normalize
  const fromCands=pointCandidates(start,direction,'start',allowGap)
  const toCands=start===end?fromCands:pointCandidates(end,direction,'end',allowGap)
  if(!fromCands.length||!toCands.length)return null
  if(!verify||!normalize||raw===canonical){
   const from=fromCands[0]!,to=toCands[0]!
   return from<=to?{start:from,end:to}:null
  }
  const key=direction+':'+start+':'+end
  if(verified.has(key))return verified.get(key)!
  const left='\uE106COWRITESELECTIONSTART\uE107',right='\uE108COWRITESELECTIONEND\uE109'
  const mark=(text:string,r:Range)=>cpSlice(text,0,r.start)+left+cpSlice(text,r.start,r.end)+right+cpSlice(text,r.end)
  const src=direction==='raw'?canonical:raw,dst=direction==='raw'?raw:canonical
  let matched:Range|null=null
  if(!src.includes(left)&&!src.includes(right)&&!dst.includes(left)&&!dst.includes(right)){
   const markedSrc=mark(src,{start,end})
   const expected=normalize(markedSrc)
   const relaxNonIdempotent=isCanonicalNonIdempotent()
   for(const from of fromCands){
    for(const to of toCands){
     if(from>to)continue
     const candidate={start:from,end:to}
     const markedDst=mark(dst,candidate)
     if(normalize(markedDst)===expected||(relaxNonIdempotent&&(direction==='raw'?normalize(markedDst)===markedSrc:markedDst===expected))){matched=candidate;break}
    }
    if(matched)break
   }
  }
  verified.set(key,matched)
  return matched
 }
 return {
  toRaw:(start:number,end:number)=>range(start,end,'raw'),
  toCanonical:(start:number,end:number)=>range(start,end,'canonical'),
  project(nextCanonical:string,normalize:(text:string)=>string):string|null {
   if(nextCanonical===canonical)return raw
   const changes=manualDiffs(canonical,nextCanonical),edits:{start:number;end:number;text:string}[]=[]
   for(const change of changes){
    const mapped=range(change.baseStart,change.baseEnd,'raw',false)
    if(!mapped)return null
    edits.push({...mapped,text:change.after})
   }
   let result=raw
   for(const edit of edits.reverse())result=cpSlice(result,0,edit.start)+edit.text+cpSlice(result,edit.end)
   return normalize(result)===nextCanonical?result:null
  },
 }
}
