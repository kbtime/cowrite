<script setup lang="ts">
import {computed,reactive,watch} from 'vue'
import {diffWordsWithSpace} from 'diff'
import {SourceIcon} from '../source'
import {createDocumentEditor} from './editor'
import {diffParagraphHunks} from './hunks'

const props=withDefaults(defineProps<{before:string;after:string;readable?:boolean;collapse?:boolean}>(),{collapse:true})
const expandedFolds=reactive<Record<string,boolean>>({})

function readableText(value:string) {
 if(!value||value.length>32000)return value
 if(/^(?:\*{1,3}|_{1,3}|~~)$/.test(value))return '格式调整'
 const editor=createDocumentEditor(value)
 try{return editor.state.doc.textBetween(0,editor.state.doc.content.size,'\n')}finally{editor.destroy()}
}

function inlineParts(rawBefore:string,rawAfter:string):{value:string;added?:boolean;removed?:boolean}[] {
 const before=props.readable?readableText(rawBefore):rawBefore
 const after=props.readable?readableText(rawAfter):rawAfter
 if(props.readable&&rawBefore!==rawAfter&&before===after)return [{value:before},{value:'（格式调整）',added:true}]
 return (Math.max(before.length,after.length)<=32000?diffWordsWithSpace(before,after,{timeout:30,maxEditLength:3000}):undefined)||[{value:before,removed:true},{value:after,added:true}]
}

const segments=computed(()=>props.collapse?diffParagraphHunks(props.before,props.after):[])
const useChunked=computed(()=>props.collapse&&segments.value.some(seg=>seg.kind==='context'))
const parts=computed(()=>useChunked.value?[]:inlineParts(props.before,props.after))

watch(()=>[props.before,props.after],()=>{
 for(const key of Object.keys(expandedFolds))delete expandedFolds[key]
})

function toggleFold(id:string){expandedFolds[id]=!expandedFolds[id]}
</script>
<template>
 <div v-if="useChunked" class="co-diff co-diff-chunked" aria-label="红色删除，绿色新增">
  <template v-for="seg in segments" :key="seg.id">
   <div v-if="seg.kind==='context'" class="co-diff-fold-wrap">
    <button type="button" class="co-diff-fold-btn" data-diff-fold :aria-expanded="!!expandedFolds[seg.id]" @click="toggleFold(seg.id)">
     <SourceIcon :name="expandedFolds[seg.id]?'docs-down':'docs-right'"/>
     <span>{{expandedFolds[seg.id]?'收起未改动的 '+seg.count+' 段':'已折叠未改动的 '+seg.count+' 段 · 点击展开'}}</span>
    </button>
    <div v-if="expandedFolds[seg.id]" class="co-diff-context" data-diff-context>{{seg.text}}</div>
   </div>
   <div v-else class="co-diff-hunk" :data-diff-hunk="seg.id">
    <template v-for="(part,index) in inlineParts(seg.before,seg.after)" :key="index"><del v-if="part.removed">{{part.value}}</del><ins v-else-if="part.added">{{part.value}}</ins><span v-else>{{part.value}}</span></template>
   </div>
  </template>
 </div>
 <div v-else class="co-diff" aria-label="红色删除，绿色新增"><template v-for="(part,index) in parts" :key="index"><del v-if="part.removed">{{part.value}}</del><ins v-else-if="part.added">{{part.value}}</ins><span v-else>{{part.value}}</span></template></div>
</template>
