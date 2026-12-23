<script setup lang="ts">
import {computed,nextTick,onBeforeUnmount,onMounted,ref,shallowRef,watch} from 'vue'
import {EditorContent,type Editor} from '@tiptap/vue-3'
import type {JSONContent} from '@tiptap/core'
import {TextSelection} from '@tiptap/pm/state'
import {SourceIcon} from '../source'
import {canonicalMarkdown,colors,createDocumentEditor,markdown,pmRange,reparseMarkdown,selectionRange,setAnchorDecorations,toggleReviewMark} from './editor'
import {markdownCoordinates} from './markdownCoordinates'
import {bubblePosition,type SelectionRect} from './bubble'
import {cpSlice,undoDiff,type LocalDiff} from './diff'
import {formatMarkTooltip} from './markSemantics'
import type {Annotation,MarkKey,MarkSemanticBrief} from './types'
type RangeResult={ok:true;range:{start:number;end:number;quote_text:string}}|{ok:false;reason:'empty'|'unmappable'}
function sameJson(a:unknown,b:unknown):boolean {
 if(Object.is(a,b))return true
 if(typeof a!=='object'||typeof b!=='object'||a===null||b===null)return false
 if(Array.isArray(a)||Array.isArray(b)){
  if(!Array.isArray(a)||!Array.isArray(b)||a.length!==b.length)return false
  for(let i=0;i<a.length;i++)if(!sameJson(a[i],b[i]))return false
  return true
 }
 const oa=a as Record<string,unknown>,ob=b as Record<string,unknown>
 const ka=Object.keys(oa),kb=Object.keys(ob)
 if(ka.length!==kb.length)return false
 for(const k of ka)if(!Object.prototype.hasOwnProperty.call(ob,k)||!sameJson(oa[k],ob[k]))return false
 return true
}
const props=defineProps<{md:string;baseMd:string;json:Record<string,unknown>|null;annotations:Annotation[];source:boolean;disabled?:boolean;readonly?:boolean;suspend?:boolean;mobileRevisionsCount?:number;markSemantics?:Partial<Record<MarkKey,MarkSemanticBrief>>|null}>()
const emit=defineEmits<{
 change:[value:{md:string;json:Record<string,unknown>;canonicalBase?:string}];locate:[id:string];insert:[range:{start:number;end:number;quote_text:string}];message:[text:string];annotate:[intent:string];selectionChange:[hasSelection:boolean];pendingChange:[pending:boolean];openRevisions:[]
}>()
const editor=shallowRef<Editor>(),version=ref(0),sourceText=ref(props.md),sourceInput=ref<HTMLTextAreaElement|null>(null)
const sourceHasSelection=ref(false),bubbleDismissed=ref(false)
const bubble=ref<HTMLElement|null>(null),bubbleStyle=ref<Record<string,string>>({left:'12px',top:'80px'})
const container=ref<HTMLElement|null>(null)
let canvas:Element|null=null
let dockedSelection='',lastSelectionKey=''
const link=ref(''),showLink=ref(false),showBlocks=ref(false),sourcePending=ref(false)
let receiving=false,sourceTimer:ReturnType<typeof setTimeout>|undefined,decorationsTimer:ReturnType<typeof setTimeout>|undefined
let rawSnapshot=props.md,canonicalSnapshot:string|null=null,coordinates=markdownCoordinates('','')
let received:{md:string;json:Record<string,unknown>|null}|null=null
function remember(raw:string,knownCanonical?:string) {
 const ed=editor.value!,canonical=knownCanonical??markdown(ed)
 if(raw!==rawSnapshot||canonical!==canonicalSnapshot)coordinates=markdownCoordinates(raw,canonical,text=>canonicalMarkdown(ed,text))
 rawSnapshot=raw;canonicalSnapshot=canonical
 if(!sourcePending.value)sourceText.value=raw
}
function publish(raw:string,canonicalBase?:string,knownCanonical?:string) {
 received=null
 remember(raw,knownCanonical)
 emit('change',{md:raw,json:editor.value!.getJSON(),...(canonicalBase===undefined?{}:{canonicalBase})})
 version.value++;queueDecorations()
}
function syncSourceSelection() {
 const el=sourceInput.value
 sourceHasSelection.value=!!el&&el.selectionEnd>el.selectionStart
}
const selection=computed(()=>{void version.value;return editor.value?.state.selection})
const hasSelection=computed(()=>!!selection.value&&!selection.value.empty)
const hasEditorSelection=computed(()=>props.source?sourceHasSelection.value:hasSelection.value)
watch(hasEditorSelection,value=>emit('selectionChange',value),{immediate:true})
const colorTools=[{name:'red',label:'标红',icon:'swatch'},{name:'yellow',label:'标黄',icon:'swatch'},{name:'green',label:'标绿',icon:'swatch'}] as const
const styleTools=[{name:'bold',label:'加粗',icon:'bold'},{name:'italic',label:'斜体',icon:'italic'},{name:'underline',label:'下划线',icon:'underline'},{name:'wavyUnderline',label:'波浪线',icon:'wave'},{name:'strike',label:'删除线',icon:'strike'},{name:'erase',label:'清除标记',icon:'erase'}] as const
function markToolHint(name:string):string {
 if(name==='erase')return '清除标记'
 return formatMarkTooltip(name as MarkKey,props.markSemantics)
}
function positionBubble() {
 const ed=editor.value
 if(!ed||ed.isDestroyed||!bubble.value||ed.state.selection.empty||bubbleDismissed.value){if(canvas instanceof HTMLElement)canvas.style.paddingBottom='';dockedSelection='';return}
 try{
  const {from,to}=ed.state.selection,key=from+':'+to,bounds=canvas?.getBoundingClientRect()
  const range=document.createRange(),start=ed.view.domAtPos(from),end=ed.view.domAtPos(to)
  range.setStart(start.node,start.offset);range.setEnd(end.node,end.offset)
  let rects=Array.from(range.getClientRects?.()||[]).filter(r=>r.width>0&&r.height>0) as SelectionRect[]
  if(!rects.length)rects=[ed.view.coordsAtPos(from),ed.view.coordsAtPos(to)]
  const isMobile=window.innerWidth<=768||(typeof window.matchMedia==='function'&&window.matchMedia('(pointer: coarse)').matches)
  const maxWidth=Math.max(240,Math.min(512,window.innerWidth-24,(bounds?.width||window.innerWidth)-16))
  const measuredW=bubble.value.offsetWidth
  const width=Math.min(maxWidth,measuredW>0?measuredW:(isMobile?Math.min(440,window.innerWidth-24):396))
  const height=bubble.value.offsetHeight||(isMobile?112:40)
  const selLeft=Math.min(...rects.map(r=>r.left)),selRight=Math.max(...rects.map(r=>r.right))
  const left=Math.max(12,Math.min((selLeft+selRight)/2-width/2,window.innerWidth-width-12))
  const action=document.querySelector('.co-mobile-work-actions')?.getBoundingClientRect()
  const viewportBottom=window.visualViewport?window.visualViewport.height+window.visualViewport.offsetTop:window.innerHeight
  const bottom=Math.min(viewportBottom-12,bounds?.bottom||viewportBottom,action&&action.height>0?action.top-8:viewportBottom)
  const placement=bubblePosition(rects,height,Math.max(8,bounds?.top||0),bottom)
  const docked=placement.docked||dockedSelection===key
  const top=docked?Math.max(8,bottom-height):placement.top
  bubbleStyle.value=isMobile?{left:left+'px',top:top+'px',width:width+'px'}:{left:left+'px',top:top+'px',maxWidth:maxWidth+'px'}
  if(canvas instanceof HTMLElement){
   canvas.style.paddingBottom=docked?height+32+'px':''
   if(docked){dockedSelection=key;const overlap=placement.selectionBottom-(top-12);if(overlap>0)canvas.scrollTop+=overlap}
   else dockedSelection=''
  }
 }catch{/* Layout metrics are unavailable in DOM-only component tests. */}
}
function onKeydown(event:KeyboardEvent) {
 if(event.key==='Escape'&&!props.source&&hasSelection.value&&!props.disabled&&!props.suspend&&!bubbleDismissed.value){
  event.preventDefault();bubbleDismissed.value=true
  if(canvas instanceof HTMLElement)canvas.style.paddingBottom=''
  dockedSelection=''
 }
}
function changed() {
 if(!editor.value||receiving)return
 const ed=editor.value,next=markdown(ed)
 if(rawSnapshot===canonicalSnapshot){publish(next,undefined,next);return}
 const projected=coordinates.project(next,text=>canonicalMarkdown(ed,text))
 if(projected!==null)publish(projected,undefined,next)
 else {
  // This is a real rich edit that cannot be projected onto the old spelling.
  // Normalize the OLD baseline independently; the server must verify render equivalence.
  publish(next,canonicalMarkdown(ed,props.baseMd),next)
 }
}
function queueDecorations() {
 clearTimeout(decorationsTimer)
 decorationsTimer=setTimeout(()=>{
  if(props.disabled||props.readonly)return
  if(editor.value&&!editor.value.isDestroyed){
   const ed=editor.value,valid=new Set(props.annotations.filter(item=>item.anchor_valid&&['open','proposed'].includes(item.status)).map(item=>item.id))
   const tr=ed.state.tr
   ed.state.doc.descendants((node,pos)=>{
    if(!node.isText)return
    for(const mark of node.marks)if(mark.type.name==='reviewAnchor'&&!valid.has(String(mark.attrs.annotationId)))tr.removeMark(pos,pos+node.nodeSize,mark)
   })
   if(tr.docChanged)ed.view.dispatch(tr.setMeta('preventUpdate',true).setMeta('addToHistory',false))
   setAnchorDecorations(ed,props.annotations,insertAt,coordinates.toCanonical)
  }
 },300)
}
function receive() {
 if(!editor.value||receiving||sourcePending.value)return
 const ed=editor.value
 if(rawSnapshot===props.md&&(props.json===null||sameJson(ed.getJSON(),props.json)||
  (received?.md===props.md&&sameJson(received.json,props.json))))return
 const preserveSelection=rawSnapshot===props.md&&!ed.state.selection.empty?{from:ed.state.selection.from,to:ed.state.selection.to}:null
 receiving=true
 try{
  if(props.json){
   const old=ed.getJSON()
   const load=(json:JSONContent)=>ed.chain().setMeta('addToHistory',false).setContent(json,{emitUpdate:false}).run()
   try{
    load(props.json as JSONContent)
    if(markdown(ed)!==canonicalMarkdown(ed,props.md))reparseMarkdown(ed,props.md,{passive:true})
   }catch{
    load(old)
    reparseMarkdown(ed,props.md,{passive:true})
   }
  }else reparseMarkdown(ed,props.md,{passive:true})
  if(preserveSelection){
   const max=ed.state.doc.content.size
   const from=Math.max(0,Math.min(preserveSelection.from,max)),to=Math.max(0,Math.min(preserveSelection.to,max))
   if(from<to){try{ed.commands.setTextSelection({from,to})}catch{/* Selection cannot be restored across replaced blocks. */}}
  }
  // The editor may need layout nodes absent from server JSON. This is a view
  // of the received revision; only local edits may publish it for saving.
  received={md:props.md,json:props.json}
  remember(props.md);version.value++;queueDecorations()
 }finally{receiving=false}
}
function flushSource() {
 clearTimeout(sourceTimer)
 if(!sourcePending.value||!editor.value||props.readonly)return
 if(sourceText.value===rawSnapshot){
  sourcePending.value=false
  emit('pendingChange',false)
  return
 }
 const raw=sourceText.value
 try{
  receiving=true
  reparseMarkdown(editor.value,raw)
  receiving=false
  sourcePending.value=false
  publish(raw)
  emit('pendingChange',false)
 }
 catch{
  sourcePending.value=true
  emit('pendingChange',true)
  emit('message','源码暂时无法解析，请检查 Markdown 结构后再保存')
 }
 finally{receiving=false}
}
function discardPendingSource() {
 clearTimeout(sourceTimer)
 sourcePending.value=false
 sourceText.value=rawSnapshot
 emit('pendingChange',false)
}
function sourceChange() {
 if(props.readonly)return
 sourcePending.value=true
 emit('pendingChange',true)
 clearTimeout(sourceTimer)
 sourceTimer=setTimeout(flushSource,300)
 syncSourceSelection()
}
function replaceMarkdown(source:string) {
 flushSource();if(!editor.value)return
 receiving=true
 try{reparseMarkdown(editor.value,source)}finally{receiving=false}
 publish(source)
}
watch(()=>[props.md,props.json],receive)
watch(()=>props.annotations,queueDecorations,{deep:true})
watch(()=>[props.disabled,props.readonly],([dis,ro])=>{editor.value?.setEditable(!(dis||ro),false);if(ro)showBlocks.value=false;if(!dis&&!ro)queueDecorations()})
watch(()=>props.source,()=>{flushSource();sourceText.value=rawSnapshot;if(!props.source)sourceHasSelection.value=false;void nextTick(()=>{if(props.source)syncSourceSelection();positionBubble()})})
watch(()=>props.suspend,value=>{if(value&&canvas instanceof HTMLElement)canvas.style.paddingBottom='';else void nextTick(positionBubble)})
function active(name:string) {
 void version.value
 if(name in colors)return editor.value?.isActive('highlight',{color:colors[name as keyof typeof colors]})
 return editor.value?.isActive(name)
}
function mark(name:string) {if(editor.value){toggleReviewMark(editor.value,name);version.value++}}
function rangeDetail():RangeResult {
 flushSource()
 if(!editor.value)return {ok:false,reason:'empty'}
 if(props.source&&sourceInput.value) {
  const element=sourceInput.value,text=sourceText.value
  if(element.selectionStart===element.selectionEnd)return {ok:false,reason:'empty'}
  const quote=text.slice(element.selectionStart,element.selectionEnd),md=rawSnapshot
  if(!quote)return {ok:false,reason:'empty'}
  const start=text===md?element.selectionStart:md.indexOf(quote)
  if(start<0||(text!==md&&md.indexOf(quote,start+quote.length)>=0))return {ok:false,reason:'unmappable'}
  const end=start+quote.length
  return {ok:true,range:{start:Array.from(md.slice(0,start)).length,end:Array.from(md.slice(0,end)).length,quote_text:quote}}
 }
 if(editor.value.state.selection.empty)return {ok:false,reason:'empty'}
 const selected=selectionRange(editor.value)
 if(!selected)return {ok:false,reason:'unmappable'}
 const raw=coordinates.toRaw(selected.start,selected.end)
 return raw?{ok:true,range:{...raw,quote_text:cpSlice(rawSnapshot,raw.start,raw.end)}}:{ok:false,reason:'unmappable'}
}
function range() {
 const result=rangeDetail()
 return result.ok?result.range:null
}
function insertAt(position?:number) {
 flushSource()
 const ed=editor.value
 if(!ed)return
 const pos=position??ed.state.selection.from
 // Place insertion between top-level blocks, never inside a heading or table.
 let index=ed.state.doc.resolve(Math.min(pos,ed.state.doc.content.size)).index(0)
 if(position===undefined&&ed.state.selection.$from.depth>0)index=ed.state.selection.$from.index(0)+1
 const prefix=markdown(ed,{type:'doc',content:ed.getJSON().content?.slice(0,index)})
 const current=markdown(ed),suffix=ed.getJSON().content?.slice(index)
 if(!current.startsWith(prefix)){emit('message','无法精确确定插入点，请在 Markdown 源码中选择位置');return}
 const start=Math.min(Array.from(prefix).length+(prefix&&suffix?.length?2:0),Array.from(current).length)
 const raw=coordinates.toRaw(start,start)
 if(!raw){emit('message','插入位置无法精确对应源码，请重新选择');return}
 emit('insert',{...raw,quote_text:''})
}
function locate(start:number,end:number) {
 flushSource()
 if(props.source&&sourceInput.value){
  sourceInput.value.focus();sourceInput.value.setSelectionRange(cpSlice(rawSnapshot,0,start).length,cpSlice(rawSnapshot,0,end).length);syncSourceSelection();return true
 }
 if(!editor.value)return false
 const canonical=coordinates.toCanonical(start,end)
 const mapped=canonical?pmRange(editor.value,canonical.start,canonical.end):null
 if(!mapped){emit('message','当前位置无法精确对应正文，请重新选择原文');return false}
 if(mapped.from===mapped.to)editor.value.view.dispatch(editor.value.state.tr.setSelection(TextSelection.near(editor.value.state.doc.resolve(mapped.from))).scrollIntoView())
 else editor.value.chain().focus().setTextSelection(mapped).scrollIntoView().run()
 return true
}
function anchor(id:string,start:number,end:number) {
 const ed=editor.value;if(!ed)return
 const canonical=coordinates.toCanonical(start,end)
 const mapped=canonical?pmRange(ed,canonical.start,canonical.end):null
 if(mapped&&mapped.from<mapped.to){
  const tr=ed.state.tr.addMark(mapped.from,mapped.to,ed.schema.marks.reviewAnchor!.create({annotationId:id}))
  ed.view.dispatch(tr)
 }
}
function undoChange(diff:LocalDiff) {
 flushSource()
 const ed=editor.value;if(!ed)return
 const expected=undoDiff(rawSnapshot,diff),canonical=coordinates.toCanonical(diff.start,diff.end)
 const mapped=canonical?pmRange(ed,canonical.start,canonical.end):null
 receiving=true
 try{
  let applied=false
  if(mapped){
   const tr=diff.before?ed.state.tr.insertText(diff.before,mapped.from,mapped.to):ed.state.tr.delete(mapped.from,mapped.to)
   if(markdown(ed,tr.doc.toJSON())===canonicalMarkdown(ed,expected)){ed.view.dispatch(tr);applied=true}
  }
  if(!applied)reparseMarkdown(ed,expected)
 }finally{receiving=false}
 publish(expected)
}
function setLink() {
 const ed=editor.value;if(!ed)return
 if(link.value&&!/^https?:\/\//i.test(link.value)){emit('message','链接请使用 http:// 或 https:// 开头');return}
 if(link.value)ed.chain().focus().setLink({href:link.value}).run()
 else ed.chain().focus().unsetLink().run()
 showLink.value=false
}
function block(value:string) {
 const ed=editor.value;if(!ed)return
 const chain=ed.chain().focus()
 if(value==='paragraph')chain.setParagraph().run()
 else chain.toggleHeading({level:Number(value) as 1|2|3|4}).run()
}
onMounted(()=>{
 const ed=createDocumentEditor(props.md,{insert:insertAt,locate:id=>emit('locate',id)})
 editor.value=ed;ed.setEditable(!(props.disabled||props.readonly))
 remember(props.md)
 ed.on('update',changed)
 ed.on('selectionUpdate',()=>{
  const key=ed.state.selection.from+':'+ed.state.selection.to
  if(key!==lastSelectionKey){lastSelectionKey=key;bubbleDismissed.value=false}
  version.value++;void nextTick(positionBubble)
 })
 ed.on('transaction',()=>version.value++)
 canvas=container.value?.closest('.co-canvas')||null;canvas?.addEventListener('scroll',positionBubble,{passive:true});window.addEventListener('resize',positionBubble,{passive:true});window.addEventListener('keydown',onKeydown)
 receive();queueDecorations()
})
onBeforeUnmount(()=>{clearTimeout(sourceTimer);clearTimeout(decorationsTimer);if(canvas instanceof HTMLElement)canvas.style.paddingBottom='';canvas?.removeEventListener('scroll',positionBubble);window.removeEventListener('resize',positionBubble);window.removeEventListener('keydown',onKeydown);editor.value?.destroy()})
defineExpose({range,rangeDetail,locate,insertAt,anchor,undoChange,replaceMarkdown,flush:flushSource,discardPendingSource,hasPendingSource:()=>sourcePending.value})
</script>
<template>
 <div ref="container" class="co-editor" :class="{'co-editor-readonly':!!readonly}" :aria-busy="disabled">
  <div v-if="editor" class="co-wb-quick co-wb-mobile">
   <template v-if="!source&&!readonly">
    <button type="button" class="co-wb-ink" :disabled="disabled" :aria-expanded="showBlocks" @click="showBlocks=!showBlocks"><SourceIcon name="wb-pen"/><span>格式与结构</span></button>
    <button type="button" class="co-wb-ink" :disabled="disabled" @click="insertAt()"><SourceIcon name="wb-insert"/><span>行间插入</span></button>
   </template>
   <span v-else-if="!source&&readonly" class="co-wb-quick-label" data-mobile-readonly-label>定稿只读</span>
   <span v-else class="co-wb-quick-label">{{readonly?'定稿只读 · 源码':'Markdown 源码'}}</span>
   <button type="button" class="co-wb-ink co-wb-changes" data-mobile-revisions-btn @click="emit('openRevisions')"><SourceIcon name="wb-revisions"/><span>修订 ({{mobileRevisionsCount??0}})</span></button>
  </div>
  <div v-if="!source&&editor&&!readonly" class="co-block-tools co-wb-desktop" role="toolbar" aria-label="段落与结构">
   <button type="button" class="co-button" :disabled="disabled" :aria-expanded="showBlocks" @click="showBlocks=!showBlocks"><SourceIcon name="docs-pen"/>格式与结构</button>
   <button type="button" class="co-button" :disabled="disabled" @click="insertAt()"><SourceIcon name="docs-insert"/>行间插入</button>
   <div v-if="showBlocks" class="co-block-options">
   <select aria-label="段落格式" class="co-input" :disabled="disabled" @change="block(($event.target as HTMLSelectElement).value)"><option value="paragraph">正文</option><option v-for="n in 4" :key="n" :value="n">标题 {{n}}</option></select>
   <button type="button" class="co-button" :disabled="disabled" @click="editor.chain().focus().toggleBulletList().run()">无序列表</button><button type="button" class="co-button" :disabled="disabled" @click="editor.chain().focus().toggleOrderedList().run()">有序列表</button><button type="button" class="co-button" :disabled="disabled" @click="editor.chain().focus().toggleTaskList().run()">任务列表</button>
   <button type="button" class="co-button" :disabled="disabled" @click="editor.chain().focus().toggleBlockquote().run()">引用</button><button type="button" class="co-button" :disabled="disabled" @click="editor.chain().focus().toggleCodeBlock().run()"><SourceIcon name="docs-code"/>代码块</button>
   <button type="button" class="co-button" :disabled="disabled" @click="editor.chain().focus().insertTable({rows:3,cols:3,withHeaderRow:true}).run()">表格</button><button type="button" class="co-button" :disabled="disabled" @click="editor.chain().focus().setHorizontalRule().run()">分隔线</button>
   <button type="button" class="co-button" :disabled="disabled" @click="showLink=!showLink"><SourceIcon name="docs-linkDoc"/>链接</button>
   <template v-if="editor.isActive('table')"><button type="button" class="co-button" @click="editor.chain().focus().addRowAfter().run()">加行</button><button type="button" class="co-button" @click="editor.chain().focus().addColumnAfter().run()">加列</button><button type="button" class="co-button co-danger" @click="editor.chain().focus().deleteRow().run()">删行</button><button type="button" class="co-button co-danger" @click="editor.chain().focus().deleteColumn().run()">删列</button><button type="button" class="co-button co-danger" @click="editor.chain().focus().deleteTable().run()">删除表格</button></template>
   <div v-if="showLink" class="co-inline-form"><input v-model="link" class="co-input" aria-label="链接地址" placeholder="https://"><button type="button" class="co-button" @click="setLink">应用链接</button></div>
   </div>
  </div>
  <div v-if="!source&&editor&&!readonly&&showBlocks" class="co-block-options co-wb-mobile co-wb-mobile-blocks">
   <select aria-label="段落格式" class="co-input" :disabled="disabled" @change="block(($event.target as HTMLSelectElement).value)"><option value="paragraph">正文</option><option v-for="n in 4" :key="n" :value="n">标题 {{n}}</option></select>
   <button type="button" class="co-button" :disabled="disabled" @click="editor.chain().focus().toggleBulletList().run()">无序列表</button><button type="button" class="co-button" :disabled="disabled" @click="editor.chain().focus().toggleOrderedList().run()">有序列表</button><button type="button" class="co-button" :disabled="disabled" @click="editor.chain().focus().toggleTaskList().run()">任务列表</button>
   <button type="button" class="co-button" :disabled="disabled" @click="editor.chain().focus().toggleBlockquote().run()">引用</button><button type="button" class="co-button" :disabled="disabled" @click="editor.chain().focus().toggleCodeBlock().run()"><SourceIcon name="docs-code"/>代码块</button>
   <button type="button" class="co-button" :disabled="disabled" @click="editor.chain().focus().insertTable({rows:3,cols:3,withHeaderRow:true}).run()">表格</button><button type="button" class="co-button" :disabled="disabled" @click="editor.chain().focus().setHorizontalRule().run()">分隔线</button>
   <button type="button" class="co-button" :disabled="disabled" @click="showLink=!showLink"><SourceIcon name="docs-linkDoc"/>链接</button>
   <template v-if="editor.isActive('table')"><button type="button" class="co-button" @click="editor.chain().focus().addRowAfter().run()">加行</button><button type="button" class="co-button" @click="editor.chain().focus().addColumnAfter().run()">加列</button><button type="button" class="co-button co-danger" @click="editor.chain().focus().deleteRow().run()">删行</button><button type="button" class="co-button co-danger" @click="editor.chain().focus().deleteColumn().run()">删列</button><button type="button" class="co-button co-danger" @click="editor.chain().focus().deleteTable().run()">删除表格</button></template>
   <div v-if="showLink" class="co-inline-form"><input v-model="link" class="co-input" aria-label="链接地址" placeholder="https://"><button type="button" class="co-button" @click="setLink">应用链接</button></div>
  </div>
  <div v-if="!source&&hasSelection&&!disabled&&!readonly&&!suspend&&!bubbleDismissed" ref="bubble" class="co-bubble" :style="bubbleStyle" role="toolbar" aria-label="选中文字的标记与批注" @mousedown.prevent>
   <div class="co-bubble-group co-mark-colors">
    <button v-for="tool in colorTools" :key="tool.name" type="button" class="co-icon co-bubble-btn" :class="{'co-current':active(tool.name)}" :data-mark-tool="tool.name" :aria-label="markToolHint(tool.name)" :title="markToolHint(tool.name)" :aria-pressed="!!active(tool.name)" @click="mark(tool.name)"><SourceIcon :name="'docs-'+tool.icon"/><span class="co-swatch-color" :style="{background:colors[tool.name as keyof typeof colors]}"></span></button>
   </div>
   <span class="co-bubble-sep" aria-hidden="true"></span>
   <div class="co-bubble-group co-mark-styles">
    <button v-for="tool in styleTools" :key="tool.name" type="button" class="co-icon co-bubble-btn" :class="{'co-current':active(tool.name)}" :data-mark-tool="tool.name" :aria-label="markToolHint(tool.name)" :title="markToolHint(tool.name)" :aria-pressed="!!active(tool.name)" @click="mark(tool.name)"><SourceIcon :name="'docs-'+tool.icon"/></button>
   </div>
   <span class="co-bubble-sep" aria-hidden="true"></span>
   <div class="co-bubble-group co-bubble-action">
    <button type="button" class="co-button co-primary co-bubble-annotate" aria-label="添加批注" @click="emit('annotate','')"><SourceIcon name="docs-comment"/><span>批注</span></button>
   </div>
  </div>
  <div v-if="source" class="co-source-editor"><p class="co-muted co-wb-desktop">{{readonly?'定稿只读 · 可选中复制源码，点击「继续修订」后可编辑。':'Markdown 源码 · 选中文字后可从修订栏添加批注，Alt+Enter 可在阅读视图插入。'}}</p><textarea ref="sourceInput" v-model="sourceText" class="co-source-text co-input co-mono" aria-label="Markdown 源码" :readonly="readonly" :disabled="disabled" spellcheck="false" @input="sourceChange" @select="syncSourceSelection" @keyup="syncSourceSelection" @mouseup="syncSourceSelection" @blur="flushSource();syncSourceSelection()"></textarea></div>
  <EditorContent v-else-if="editor" :editor="editor" class="co-paper"/>
 </div>
</template>
