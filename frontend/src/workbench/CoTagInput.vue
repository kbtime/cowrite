<script setup lang="ts">
import {computed,ref} from 'vue'
import {SourceIcon} from '../source'

const props=withDefaults(defineProps<{
 modelValue:string[]
 suggestions?:string[]
 disabled?:boolean
 compact?:boolean
 ariaLabel?:string
 placeholder?:string
}>(),{
 suggestions:()=>[],
 disabled:false,
 compact:false,
 ariaLabel:'添加标签',
 placeholder:'输入标签后回车',
})
const emit=defineEmits<{'update:modelValue':[tags:string[]]}>()
const draft=ref('')
const hint=ref('')
const listId=`co-tags-list-${Math.random().toString(36).slice(2,9)}`
const MAX_TAGS=8
const MAX_TAG_LEN=30

const options=computed(()=>{
 const selected=new Set(props.modelValue.map(t=>t.toLowerCase()))
 const seen=new Set<string>()
 return props.suggestions.filter(raw=>{
  const key=raw.trim().toLowerCase()
  if(!key||selected.has(key)||seen.has(key))return false
  seen.add(key)
  return true
 })
})

function hasControlChars(text:string) {
 for(let i=0;i<text.length;i++){
  const code=text.charCodeAt(i)
  if(code<32||code===127)return true
 }
 return false
}

function addFromText(raw:string) {
 hint.value=''
 const pieces=raw.replace(/，/g,',').split(',').map(s=>s.trim()).filter(Boolean)
 if(!pieces.length)return
 const next=[...props.modelValue]
 const seen=new Set(next.map(t=>t.toLowerCase()))
 let changed=false
 for(const piece of pieces){
  if(piece.length>MAX_TAG_LEN){hint.value=`单个标签不能超过 ${MAX_TAG_LEN} 字符`;continue}
  if(hasControlChars(piece)){hint.value='标签不能包含控制字符';continue}
  const key=piece.toLowerCase()
  if(seen.has(key))continue
  if(next.length>=MAX_TAGS){hint.value=`每篇最多 ${MAX_TAGS} 个标签`;break}
  seen.add(key)
  next.push(piece)
  changed=true
 }
 draft.value=''
 if(changed)emit('update:modelValue',next)
}

function onKeydown(event:KeyboardEvent) {
 if(event.isComposing||event.keyCode===229)return
 if(event.key==='Enter'||event.key===','||event.key==='，'){
  if(!draft.value.trim())return
  event.preventDefault()
  addFromText(draft.value)
 }else if(event.key==='Backspace'&&!draft.value&&props.modelValue.length){
  emit('update:modelValue',props.modelValue.slice(0,-1))
 }
}

function removeAt(index:number) {
 hint.value=''
 const next=props.modelValue.filter((_,i)=>i!==index)
 emit('update:modelValue',next)
}
</script>
<template>
 <div class="co-tag-editor" :class="{'co-tag-editor-compact':compact}">
  <span v-for="(tag,index) in modelValue" :key="tag.toLowerCase()" class="co-tag-chip">
   <span>{{tag}}</span>
   <button v-if="!disabled" type="button" class="co-tag-chip-remove" :aria-label="'移除标签 '+tag" @click="removeAt(index)">
    <SourceIcon name="docs-close"/>
   </button>
  </span>
  <input
   v-model="draft"
   type="text"
   class="co-tag-input"
   :list="options.length?listId:undefined"
   :disabled="disabled||modelValue.length>=MAX_TAGS"
   :maxlength="MAX_TAG_LEN"
   :aria-label="ariaLabel"
   :placeholder="modelValue.length>=MAX_TAGS?'已达 8 个标签上限':placeholder"
   @keydown="onKeydown"
   @blur="draft.trim()&&addFromText(draft)"
  >
  <datalist v-if="options.length" :id="listId">
   <option v-for="item in options" :key="item" :value="item"/>
  </datalist>
  <span v-if="hint" class="co-tag-hint" role="alert">{{hint}}</span>
 </div>
</template>
