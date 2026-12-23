import {Editor} from '@tiptap/vue-3'
import {Extension,Mark,Node,mergeAttributes,type JSONContent} from '@tiptap/core'
import StarterKit from '@tiptap/starter-kit'
import Highlight from '@tiptap/extension-highlight'
import {TableKit} from '@tiptap/extension-table'
import TaskList from '@tiptap/extension-task-list'
import TaskItem from '@tiptap/extension-task-item'
import {Markdown} from '@tiptap/markdown'
import {Plugin,PluginKey,TextSelection} from '@tiptap/pm/state'
import {Transform} from '@tiptap/pm/transform'
import type {Node as PMNode} from '@tiptap/pm/model'
import {Decoration,DecorationSet} from '@tiptap/pm/view'
import {cpSlice} from './diff'
import type {Annotation} from './types'

export const colors={red:'#ffe0db',yellow:'#ffef9f',green:'#ccf1dd'} as const
export const WavyUnderline=Mark.create({
 name:'wavyUnderline',
 parseHTML:()=>[{tag:'span[data-wavy-underline]'}],
 renderHTML:({HTMLAttributes})=>['span',mergeAttributes(HTMLAttributes,{'data-wavy-underline':'true',class:'co-wavy'}),0],
 renderMarkdown:(node,helpers)=>helpers.renderChildren(node),
})
export const ReviewAnchor=Mark.create({
 name:'reviewAnchor',inclusive:false,
 addAttributes:()=>({annotationId:{default:null,parseHTML:element=>element.getAttribute('data-annotation-id')}}),
 parseHTML:()=>[{tag:'span[data-annotation-id]'}],
 renderHTML:({HTMLAttributes})=>['span',{'data-annotation-id':HTMLAttributes.annotationId,class:'co-anchor'},0],
 renderMarkdown:(node,helpers)=>helpers.renderChildren(node),
})
const SAFE_DATA_IMAGE_RE=/^data:image\/(?:png|jpeg|jpg|gif|webp);base64,[A-Za-z0-9+/=\s]+$/i
const CTRL_OR_SPACE_RE=/[\u0000-\u001f\u007f\s]+/g
const CTRL_RE=/[\u0000-\u001f\u007f]/
const STRICT_DATA_CTRL_RE=/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/

function decodeHtmlEntities(text:string):string {
 return text
  .replace(/&#(\d+);?/g,(_m,code)=>{const n=Number(code);return n>=0&&n<=0x10ffff?String.fromCodePoint(n):''})
  .replace(/&#[xX]([0-9a-fA-F]+);?/g,(_m,hex)=>{const n=parseInt(hex,16);return n>=0&&n<=0x10ffff?String.fromCodePoint(n):''})
  .replace(/&colon;/gi,':')
  .replace(/&tab;/gi,'\t')
  .replace(/&newline;/gi,'\n')
}

function isCandidateImageSrcSafe(trimmed:string):boolean {
 if(!trimmed)return false
 const compact=trimmed.replace(CTRL_OR_SPACE_RE,'')
 if(!compact||compact.startsWith('//'))return false
 if(/^https?:\/\//i.test(compact)){
  return /^https?:\/\//i.test(trimmed)&&!CTRL_RE.test(trimmed)
 }
 if(SAFE_DATA_IMAGE_RE.test(trimmed)&&!STRICT_DATA_CTRL_RE.test(trimmed))return true
 if(/^(?:\/(?!\/)|\.\/|\.\.\/)/.test(trimmed)){
  return !CTRL_RE.test(trimmed)
 }
 const schemeEnd=compact.search(/[:/?#]/)
 if(schemeEnd<0||compact[schemeEnd]!==':'){
  return !CTRL_RE.test(trimmed)
 }
 return false
}

/** Allow http(s), safe raster base64 data URIs, and relative paths; block XSS schemes. */
export function sanitizeImageSrc(raw:unknown):string {
 if(typeof raw!=='string')return ''
 const trimmed=raw.trim()
 if(!trimmed)return ''
 const unescaped=decodeHtmlEntities(trimmed).trim()
 if(!isCandidateImageSrcSafe(trimmed)||!isCandidateImageSrcSafe(unescaped))return ''
 return trimmed
}

export function isSafeImageSrc(raw:unknown):boolean {
 return sanitizeImageSrc(raw).length>0
}

function hasUnbalancedParens(text:string):boolean {
 let depth=0
 for(const ch of text){
  if(ch==='(')depth++
  else if(ch===')'){
   depth--
   if(depth<0)return true
  }
 }
 return depth!==0
}

function formatImageDest(src:string):string {
 if(!src)return ''
 if((/[\s\u0000-\u001f\u007f]/.test(src)||hasUnbalancedParens(src))&&!/^<.*>$/.test(src)){
  return `<${src}>`
 }
 return src
}

const EMPTY_PARAGRAPH_MARKDOWN='&nbsp;'
const NBSP_CHAR='\xA0'

/** Keep standalone images inside paragraph nodes so inline CoImage always satisfies doc schema. */
export const CoParagraph=Node.create({
 name:'paragraph',
 priority:1000,
 group:'block',
 content:'inline*',
 parseHTML:()=>[{tag:'p'}],
 renderHTML:({HTMLAttributes})=>['p',mergeAttributes(HTMLAttributes),0],
 parseMarkdown:(token:{tokens?:Array<{type?:string;raw?:string;text?:string}>},helpers:{parseInline:(tokens:Array<{type?:string;raw?:string;text?:string}>)=>JSONContent[];createNode:(type:string,attrs?:Record<string,unknown>,content?:JSONContent[])=>JSONContent})=>{
  const tokens=token.tokens||[]
  const content=helpers.parseInline(tokens)
  if(
   tokens.length===1&&tokens[0]?.type==='text'&&
   (tokens[0].raw===EMPTY_PARAGRAPH_MARKDOWN||tokens[0].text===EMPTY_PARAGRAPH_MARKDOWN||tokens[0].raw===NBSP_CHAR||tokens[0].text===NBSP_CHAR)&&
   content.length===1&&content[0]?.type==='text'&&
   (content[0].text===EMPTY_PARAGRAPH_MARKDOWN||content[0].text===NBSP_CHAR)
  ){
   return helpers.createNode('paragraph',undefined,[])
  }
  return helpers.createNode('paragraph',undefined,content)
 },
 renderMarkdown:(node:JSONContent,helpers:{renderChildren:(nodes:JSONContent[])=>string},ctx:{previousNode?:JSONContent|null})=>{
  const content=Array.isArray(node.content)?node.content:[]
  if(content.length===0){
   const prevContent=Array.isArray(ctx?.previousNode?.content)?ctx.previousNode!.content!:[]
   return ctx?.previousNode?.type==='paragraph'&&prevContent.length===0?EMPTY_PARAGRAPH_MARKDOWN:''
  }
  return helpers.renderChildren(content)
 },
 addCommands(){
  return {
   setParagraph:()=>({commands})=>commands.setNode(this.name),
  }
 },
 addKeyboardShortcuts(){
  return {'Mod-Alt-0':()=>this.editor.commands.setParagraph()}
 },
})

export const CoImage=Node.create({
 name:'image',
 inline:true,
 group:'inline',
 draggable:false,
 selectable:true,
 atom:true,
 addAttributes:()=>({
  src:{default:''},
  alt:{default:''},
  title:{default:null},
 }),
 parseHTML:()=>[{
  tag:'img[src]',
  getAttrs:(element:HTMLElement)=>{
   const src=sanitizeImageSrc(element.getAttribute('src'))
   if(!src)return false
   return {
    src,
    alt:element.getAttribute('alt')||'',
    title:element.getAttribute('title')||null,
   }
  },
 }],
 renderHTML:({HTMLAttributes})=>{
  const src=sanitizeImageSrc(HTMLAttributes.src)
  const alt=typeof HTMLAttributes.alt==='string'?HTMLAttributes.alt:''
  const title=typeof HTMLAttributes.title==='string'&&HTMLAttributes.title?HTMLAttributes.title:undefined
  if(!src){
   return [
    'span',
    {class:'co-image-blocked','data-blocked-image':'true'},
    alt?`[已拦截不安全图片：${alt}]`:'[已拦截不安全图片]',
   ]
  }
  const attrs:Record<string,string>={class:'co-image',src,alt}
  if(title)attrs.title=title
  return ['img',mergeAttributes(attrs)]
 },
 markdownTokenName:'image',
 parseMarkdown:(token:{href?:string;text?:string;title?:string|null},helpers:{createNode:(type:string,attrs?:Record<string,unknown>,content?:JSONContent[])=>JSONContent})=>{
  const src=sanitizeImageSrc(token.href||'')
  return helpers.createNode('image',{
   src,
   alt:typeof token.text==='string'?token.text:'',
   title:typeof token.title==='string'&&token.title?token.title:null,
  })
 },
 renderMarkdown:(node:{attrs?:Record<string,unknown>})=>{
  const src=sanitizeImageSrc(node.attrs?.src)
  const alt=typeof node.attrs?.alt==='string'?node.attrs.alt:''
  const title=typeof node.attrs?.title==='string'&&node.attrs.title?node.attrs.title:null
  const dest=formatImageDest(src)
  if(title){
   const escapedTitle=title.replace(/\\/g,'\\\\').replace(/"/g,'\\"')
   return `![${alt}](${dest} "${escapedTitle}")`
  }
  return `![${alt}](${dest})`
 },
})

export const FRONTMATTER_RE=/^(?:\uFEFF)?(?:[ \t]*\r?\n)*---[ \t]*\r?\n(?:([\s\S]*?)\r?\n)?(---|(?:\.\.\.))[ \t]*(?:\r?\n|$)/
const FRONTMATTER_START_RE=/^(?:\uFEFF)?(?:[ \t]*\r?\n)*---[ \t]*\r?\n/
const YAML_KEY_RE=/^(?:[A-Za-z0-9_.\u4e00-\u9fff\u00a0-\uffff][^:\r\n]*?|"(?:[^"\\]|\\.)+"|'(?:[^']|'')+')[ \t]*:(?:[ \t]|$)/
function advanceFlowDepth(text:string,depth:number):number {
 let inSingle=false,inDouble=false,prev=''
 for(let i=0;i<text.length;i++){
  const ch=text[i]!
  if(ch==="'"&&!inDouble)inSingle=!inSingle
  else if(ch==='"'&&!inSingle&&prev!=='\\')inDouble=!inDouble
  else if(!inSingle&&!inDouble){
   if(ch==='['||ch==='{')depth++
   else if(ch===']'||ch==='}')depth=Math.max(0,depth-1)
  }
  prev=ch
 }
 return depth
}
export function looksLikeYamlFrontmatter(body:string|undefined):boolean {
 if(body===undefined||!body.trim())return true
 let hasKey=false,inBlockScalar=false,blockIndent=0,flowDepth=0
 for(const line of body.split(/\r?\n/)){
  if(!line.trim())continue
  const indent=(line.match(/^[ \t]*/)||[''])[0].length
  if(inBlockScalar){
   if(indent>blockIndent)continue
   inBlockScalar=false
  }
  if(flowDepth>0){
   flowDepth=advanceFlowDepth(line,flowDepth)
   continue
  }
  if(/^[ \t]*#/.test(line))continue
  if(indent>0)continue
  if(/^-[ \t]*(?:$|.+)/.test(line)){
   if(!hasKey)return false
   continue
  }
  const keyMatch=YAML_KEY_RE.exec(line)
  if(keyMatch){
   hasKey=true
   const rest=line.slice(keyMatch[0].length).trim()
   if(/^[|>][+-]?\d*[+-]?(?:\s+#.*)?$/.test(rest)){
    inBlockScalar=true
    blockIndent=indent
   }else{
    flowDepth=advanceFlowDepth(rest,0)
   }
   continue
  }
  return false
 }
 return hasKey
}
export const Frontmatter=Node.create({
 name:'frontmatter',
 group:'block',
 content:'text*',
 marks:'_',
 defining:true,
 isolating:true,
 code:true,
 addAttributes:()=>({
  closing:{default:'---'},
  empty:{default:false},
 }),
 parseHTML:()=>[{tag:'pre[data-frontmatter]',preserveWhitespace:'full'}],
 renderHTML:({HTMLAttributes})=>['pre',mergeAttributes({'data-frontmatter':'true',class:'co-frontmatter'},HTMLAttributes),0],
 markdownTokenName:'frontmatter',
 markdownTokenizer:{
  name:'frontmatter',
  level:'block',
  start(src:string){return FRONTMATTER_START_RE.test(src)?0:-1},
  tokenize(src,tokens,lexer){
   if(tokens.some(t=>t.type!=='space')||(lexer as {state?:{top?:boolean}}).state?.top===false)return undefined
   const match=FRONTMATTER_RE.exec(src)
   if(!match||!looksLikeYamlFrontmatter(match[1]))return undefined
   const rawBody=match[1]
   return {
    type:'frontmatter',
    raw:match[0],
    text:rawBody??'',
    closing:match[2]||'---',
    empty:rawBody===undefined,
   }
  },
 },
 parseMarkdown:(token:{text?:string;closing?:string;empty?:boolean},helpers:{createNode:(type:string,attrs?:Record<string,unknown>,content?:JSONContent[])=>JSONContent;createTextNode:(text:string)=>JSONContent})=>{
  const text=(token.text||'').replace(/\r\n/g,'\n')
  const content=text?[helpers.createTextNode(text)]:[]
  return helpers.createNode('frontmatter',{closing:token.closing==='...'?'...':'---',empty:!!token.empty},content)
 },
 renderMarkdown:(node:{attrs?:Record<string,unknown>;content?:JSONContent[]})=>{
  const text=(node.content||[]).map(child=>child.text||'').join('')
  const close=node.attrs?.closing==='...'?'...':'---'
  if(!text&&node.attrs?.empty)return `---\n${close}`
  return `---\n${text}\n${close}`
 },
})
export const anchorsKey=new PluginKey<DecorationSet>('cowrite-anchors')
type EditorCallbacks={insert?:(position:number)=>void;locate?:(id:string)=>void}
export function editorExtensions(callbacks:EditorCallbacks={}) {
 const slots=Extension.create({
  name:'cowriteSlots',
  addProseMirrorPlugins(){return [new Plugin({
   key:anchorsKey,
   state:{
    init:()=>DecorationSet.empty,
    apply:(tr,set)=>tr.getMeta(anchorsKey)??set.map(tr.mapping,tr.doc),
   },
   props:{
    decorations:state=>anchorsKey.getState(state),
    handleClick:(_view,_position,event)=>{
     const target=(event.target as HTMLElement).closest<HTMLElement>('[data-annotation-id]')
     if(target?.dataset.annotationId){callbacks.locate?.(target.dataset.annotationId);return true}
     return false
    },
   },
  })]},
  addKeyboardShortcuts(){return {
   'Alt-Enter':()=>{callbacks.insert?.(this.editor.state.selection.to);return true},
   '/':()=>{
    const selection=this.editor.state.selection
    if(selection.empty&&selection.$from.parent.type.name==='paragraph'&&selection.$from.parent.content.size===0){
     callbacks.insert?.(selection.from);return true
    }
    return false
   },
  }},
 })
 return [
  StarterKit.configure({paragraph:false,heading:{levels:[1,2,3,4]},underline:false,link:{openOnClick:false,autolink:false},trailingNode:false}),
  CoParagraph,
  CoImage,
  // Review-only styles are stored in doc_json and intentionally have no Markdown delimiters.
  Mark.create({name:'underline',parseHTML:()=>[{tag:'u'}],renderHTML:()=>['u',{},0],renderMarkdown:(node,h)=>h.renderChildren(node)}),
  Highlight.extend({renderMarkdown:(node,helpers)=>helpers.renderChildren(node)}).configure({multicolor:true}),
  WavyUnderline,ReviewAnchor,Frontmatter,TableKit.configure({table:{resizable:false}}),TaskList,TaskItem.configure({nested:true}),Markdown,slots,
 ]
}
export function markdown(editor:Editor,json:JSONContent=editor.getJSON()) {
 return editor.markdown!.serialize(json)
}
export function canonicalMarkdown(editor:Editor,source:string) {
 return markdown(editor,editor.markdown!.parse(source))
}
export function createDocumentEditor(content:string|JSONContent='',callbacks:EditorCallbacks={}) {
 return new Editor({extensions:editorExtensions(callbacks),content,contentType:typeof content==='string'?'markdown':undefined,editorProps:{attributes:{class:'cw-prose',role:'textbox','aria-label':'文档正文','aria-multiline':'true'}}})
}
type TableCellBound={start:number;text:string}
type BlockEntry={node:PMNode;position:number;start:number;md:string;cells?:TableCellBound[][]}
type BlockIndex={markdown:string;blocks:BlockEntry[];exact:boolean}
const blockIndexes=new WeakMap<PMNode,BlockIndex>()
function hasTableHeader(node:PMNode) {
 if(node.childCount===0)return false
 const firstRow=node.child(0)
 for(let c=0;c<firstRow.childCount;c++)if(firstRow.child(c).type.name==='tableHeader')return true
 return false
}
function isEscapedPipe(chars:string[],index:number) {
 let slashes=0
 for(let i=index-1;i>=0&&chars[i]==='\\';i--)slashes++
 return slashes%2===1
}
function tableCellBounds(tableMd:string,hasHeader:boolean):TableCellBound[][] {
 const lines=tableMd.split('\n')
 const rows:TableCellBound[][]=[]
 let lineCp=0
 for(let i=0;i<lines.length;i++){
  const line=lines[i]!
  const lineLen=Array.from(line).length
  if(((i===1&&hasHeader)||i>=3)&&line.startsWith('|')){
   const cells:TableCellBound[]=[]
   const chars=Array.from(line)
   const pipes:number[]=[]
   for(let c=0;c<chars.length;c++){
    if(chars[c]==='|'&&!isEscapedPipe(chars,c))pipes.push(c)
   }
   for(let p=0;p+1<pipes.length;p++){
    const p0=pipes[p]!,p1=pipes[p+1]!
    const contentStart=p0+(chars[p0+1]===' '?2:1)
    const contentEnd=p1-(chars[p1-1]===' '?1:0)
    const rawCell=chars.slice(contentStart,Math.max(contentStart,contentEnd)).join('')
    cells.push({start:lineCp+contentStart,text:rawCell.trimEnd()})
   }
   rows.push(cells)
  }
  lineCp+=lineLen+1
 }
 return rows
}
function blockIndex(editor:Editor):BlockIndex {
 const doc=editor.state.doc,cached=blockIndexes.get(doc)
 if(cached)return cached
 let start=0
 const blocks:BlockEntry[]=[]
 doc.forEach((node,position)=>{
  const md=markdown(editor,{type:'doc',content:[node.toJSON()]})
  const entry:BlockEntry={node,position,start,md}
  if(node.type.name==='table')entry.cells=tableCellBounds(md,hasTableHeader(node))
  blocks.push(entry);start+=Array.from(md).length+2
 })
 const current=markdown(editor),result={markdown:current,blocks,exact:blocks.map(block=>block.md).join('\n\n')===current}
 blockIndexes.set(doc,result);return result
}
function clampInlineEndpoints(doc:PMNode,from:number,to:number):{from:number;to:number}|null {
 if(from>=to)return null
 let cFrom=Math.max(0,Math.min(from,doc.content.size))
 let cTo=Math.max(0,Math.min(to,doc.content.size))
 if(!doc.resolve(cFrom).parent.isTextblock){
  const near=TextSelection.near(doc.resolve(cFrom),1)
  if(!doc.resolve(near.from).parent.isTextblock||near.from>=cTo)return null
  cFrom=near.from
 }
 if(!doc.resolve(cTo).parent.isTextblock){
  const near=TextSelection.near(doc.resolve(cTo),-1)
  if(!doc.resolve(near.from).parent.isTextblock||near.from<=cFrom)return null
  cTo=near.from
 }
 return cFrom<cTo?{from:cFrom,to:cTo}:null
}
function boundaryOffset(editor:Editor,doc:PMNode,position:number,bias:'start'|'end',base:string) {
 const marker='\uE104COWRITEBOUNDARY\uE105'
 if(base.includes(marker))return null
 try{
  const resolved=doc.resolve(position)
  const marks=(bias==='start'?resolved.nodeAfter?.marks:resolved.nodeBefore?.marks)||[]
  const tr=new Transform(doc).insert(position,editor.schema.text(marker,marks))
  const marked=markdown(editor,tr.doc.toJSON()),at=marked.indexOf(marker)
  return at>=0&&marked.replace(marker,'')===base?Array.from(marked.slice(0,at)).length:null
 }catch{return null}
}
function tablePosToCanonical(editor:Editor,block:BlockEntry,pmPos:number,bias:'start'|'end'):number|null {
 const marker='\uE104COWRITEBOUNDARY\uE105'
 if(!block.cells)return null
 try{
  const $p=editor.state.doc.resolve(pmPos)
  let cellDepth=-1,rowIdx=-1,colIdx=-1
  for(let d=$p.depth;d>=0;d--){
   const name=$p.node(d).type.name
   if(name==='tableCell'||name==='tableHeader')cellDepth=d
   else if(name==='tableRow'){rowIdx=$p.index(d-1);colIdx=$p.index(d);break}
  }
  if(cellDepth<0||rowIdx<0||colIdx<0)return null
  const cellInfo=block.cells[rowIdx]?.[colIdx]
  if(!cellInfo||cellInfo.text.includes(marker))return null
  const cellNode=$p.node(cellDepth)
  const tableType=editor.schema.nodes.table,rowType=editor.schema.nodes.tableRow,docType=editor.schema.nodes.doc
  if(!tableType||!rowType||!docType)return null
  const singleTable=tableType.create(null,[rowType.create(null,[cellNode])])
  const singleDoc=docType.create(null,[singleTable])
  const insertAt=3+(pmPos-$p.start(cellDepth))
  const res=singleDoc.resolve(insertAt)
  const marks=(bias==='start'?res.nodeAfter?.marks:res.nodeBefore?.marks)||[]
  const tr=new Transform(singleDoc).insert(insertAt,editor.schema.text(marker,marks))
  const markedMd=markdown(editor,tr.doc.toJSON())
  const mCell=tableCellBounds(markedMd,cellNode.type.name==='tableHeader')[0]?.[0]
  if(!mCell)return null
  const idx=mCell.text.indexOf(marker)
  if(idx<0||mCell.text.replace(marker,'')!==cellInfo.text)return null
  return block.start+cellInfo.start+Array.from(mCell.text.slice(0,idx)).length
 }catch{return null}
}
function positionToCanonical(editor:Editor,pos:number,bias:'start'|'end'):number|null {
 const index=blockIndex(editor)
 if(index.exact){
  const block=index.blocks.find(item=>pos>=item.position&&pos<=item.position+item.node.nodeSize)
  if(!block)return null
  if(block.node.type.name==='table')return tablePosToCanonical(editor,block,pos,bias)
  const local=editor.schema.nodes.doc!.create(null,[block.node])
  const offset=boundaryOffset(editor,local,pos-block.position,bias,block.md)
  return offset===null?null:block.start+offset
 }
 return boundaryOffset(editor,editor.state.doc,pos,bias,index.markdown)
}
/** Marker serialization maps PM positions to exact Unicode offsets in canonical Markdown.
 * Refuse a mapping if adding markers changes Markdown structure or escapes. */
export function selectionRange(editor:Editor,from=editor.state.selection.from,to=editor.state.selection.to) {
 const clamped=clampInlineEndpoints(editor.state.doc,from,to)
 if(!clamped)return null
 const start=positionToCanonical(editor,clamped.from,'start')
 const end=positionToCanonical(editor,clamped.to,'end')
 if(start===null||end===null||start>=end)return null
 return {start,end,quote_text:cpSlice(blockIndex(editor).markdown,start,end)}
}
/** No fuzzy search: only a boundary whose serialized Markdown offset matches is valid. */
export function pmRange(editor:Editor,start:number,end:number) {
 const candidates=new Map<number,number>()
 const index=blockIndex(editor)
 if(index.exact&&start===end){
  const block=index.blocks.find(item=>item.start===start)
  if(block)return {from:block.position,to:block.position}
  if(start===Array.from(index.markdown).length)return {from:editor.state.doc.content.size,to:editor.state.doc.content.size}
 }
 for(const [target,bias] of [[start,'start'],[end,'end']] as const){
  const blocks:BlockEntry[]=index.exact?index.blocks.filter(block=>target>=block.start&&target<=block.start+Array.from(block.md).length)
   :[{node:editor.state.doc,position:0,start:0,md:index.markdown}]
  for(const block of blocks){
   if(index.exact&&block.node.type.name==='table'&&block.cells){
    const localTarget=target-block.start
    for(let r=0;r<block.node.childCount&&!candidates.has(target);r++){
     const rowNode=block.node.child(r)
     let rowOffset=block.position+1
     for(let prevR=0;prevR<r;prevR++)rowOffset+=block.node.child(prevR).nodeSize
     let cellOffset=rowOffset+1
     for(let c=0;c<rowNode.childCount&&!candidates.has(target);c++){
      const cellNode=rowNode.child(c)
      const cellInfo=block.cells[r]?.[c]
      if(cellInfo&&localTarget>=cellInfo.start&&localTarget<=cellInfo.start+Array.from(cellInfo.text).length){
       cellNode.descendants((node,relPos)=>{
        if(node.isText&&!candidates.has(target)){
         const text=node.text||''
         let lo=0,hi=node.nodeSize
         while(lo<=hi){
          let middle=Math.floor((lo+hi)/2)
          if(middle>0&&middle<text.length&&/[\uDC00-\uDFFF]/.test(text[middle]!))middle--
          const absPos=cellOffset+1+relPos+middle
          const offset=tablePosToCanonical(editor,block,absPos,bias)
          if(offset===null)break
          if(offset===target){candidates.set(target,absPos);break}
          if(offset<target)lo=Math.max(lo+1,middle+1)
          else hi=middle-1
         }
        }
       })
      }
      cellOffset+=cellNode.nodeSize
     }
    }
    continue
   }
   const local=index.exact?editor.schema.nodes.doc!.create(null,[block.node]):block.node
   local.descendants((node,pos)=>{
    if(node.isText&&!candidates.has(target)){
    let lo=0,hi=node.nodeSize
    while(lo<=hi){
     let middle=Math.floor((lo+hi)/2)
     // PM uses UTF-16. Never split a surrogate pair.
     const text=node.text||''
     if(middle>0&&middle<text.length&&/[\uDC00-\uDFFF]/.test(text[middle]!))middle--
     const offset=boundaryOffset(editor,local,pos+middle,bias,block.md)
     if(offset===null)break
     if(offset+block.start===target){candidates.set(target,pos+middle+block.position);break}
     if(offset+block.start<target)lo=Math.max(lo+1,middle+1)
     else hi=middle-1
    }
    }
   })
  }
 }
 const from=candidates.get(start),to=candidates.get(end)
 return from!==undefined&&to!==undefined?{from,to}:null
}
export function setAnchorDecorations(editor:Editor,annotations:Annotation[],insert:(position:number)=>void,toCanonical?:(start:number,end:number)=>{start:number;end:number}|null) {
 const decorations:Decoration[]=[]
 editor.state.doc.forEach((_node,offset,index)=>{
  if(editor.state.doc.childCount>500)return
  if(index===0)return
  decorations.push(Decoration.widget(offset,()=>{
   const wrapper=document.createElement('span');wrapper.className='co-block-gap';wrapper.contentEditable='false'
   const button=document.createElement('button');button.type='button';button.className='co-insert-between';button.textContent='+ 插入';button.setAttribute('aria-label','在此段前插入内容')
   button.addEventListener('mousedown',event=>event.preventDefault())
   button.addEventListener('click',()=>insert(offset))
   wrapper.append(button);return wrapper
  },{side:-1,key:'gap-'+offset}))
 })
 for(const annotation of annotations){
  if(!annotation.anchor_valid||!['open','proposed'].includes(annotation.status)||annotation.kind==='full_doc')continue
  const offsets=toCanonical?toCanonical(annotation.start,annotation.end):annotation
  if(!offsets)continue
  const range=pmRange(editor,offsets.start,offsets.end)
  if(!range)continue
  if(annotation.kind==='insert'){
   decorations.push(Decoration.widget(range.from,()=>{
    const slot=document.createElement('button');slot.type='button';slot.className='co-insertion-slot';slot.contentEditable='false'
    slot.textContent='此处待插入内容 · 查看插入要求';slot.dataset.annotationId=annotation.id
    return slot
   },{key:annotation.id,side:-1}))
  }else if(range.from<range.to)decorations.push(Decoration.inline(range.from,range.to,{'class':'co-anchor','data-annotation-id':annotation.id}))
 }
 editor.view.dispatch(editor.state.tr.setMeta(anchorsKey,DecorationSet.create(editor.state.doc,decorations)))
}
export function toggleReviewMark(editor:Editor,name:string) {
 if(editor.state.selection.empty||editor.isActive('codeBlock')||editor.isActive('code'))return
 if(name==='erase'){
  const chain=editor.chain().focus()
  for(const mark of ['highlight','bold','italic','underline','wavyUnderline','strike'])chain.unsetMark(mark)
  chain.run();return
 }
 if(name in colors){
  const color=colors[name as keyof typeof colors]
  if(editor.isActive('highlight',{color}))editor.chain().focus().unsetHighlight().run()
  else editor.chain().focus().setHighlight({color}).run()
 }else editor.chain().focus().toggleMark(name).run()
}
/** Reparse source edits and retain marks only on uniquely unchanged blocks. */
export function reparseMarkdown(editor:Editor,source:string,{passive=false}={}) {
 const old=editor.getJSON(),parsed=editor.markdown!.parse(source)
 const keyed=(nodes:JSONContent[]|undefined)=>nodes?.map(node=>({node,key:markdown(editor,{type:'doc',content:[node]})}))||[]
 const before=keyed(old.content),after=keyed(parsed.content)
 const oldCounts=new Map<string,number>(),newCounts=new Map<string,number>(),oldNodes=new Map<string,JSONContent>()
 for(const {key,node} of before){oldCounts.set(key,(oldCounts.get(key)||0)+1);oldNodes.set(key,node)}
 for(const {key} of after)newCounts.set(key,(newCounts.get(key)||0)+1)
 const isSpacer=(node:JSONContent)=>node.type==='paragraph'&&!node.content?.length
 const oldBlocks=passive?before.filter(({node})=>!isSpacer(node)):[]
 const newBlocks=passive?after.filter(({node})=>!isSpacer(node)):[]
 if(passive&&oldBlocks.length===newBlocks.length&&oldBlocks.every(({key},i)=>key===newBlocks[i]?.key)){
  // A passive load may only need a different arrangement of empty paragraphs.
  // Matching the full nonempty block sequence also preserves marks on repeated text.
  let index=0
  parsed.content=after.map(({node})=>isSpacer(node)?node:oldBlocks[index++]!.node)
 }else{
  parsed.content=after.map(({node,key})=>oldCounts.get(key)===1&&newCounts.get(key)===1?oldNodes.get(key)!:node)
 }
 if(passive)editor.chain().setMeta('addToHistory',false).setContent(parsed,{emitUpdate:false}).run()
 else editor.commands.setContent(parsed)
 return {md:markdown(editor),json:editor.getJSON()}
}
