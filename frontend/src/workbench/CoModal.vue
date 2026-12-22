<script setup lang="ts">
import {ref} from 'vue'
import {useModalLayer} from '../modalLayer'
import {SourceIcon} from '../source'
import './cowrite.css'
const props=defineProps<{
 title:string
 drawer?:boolean
 wide?:boolean
 revision?:boolean
 dialogClass?:string|Record<string,boolean>|Array<string|Record<string,boolean>>
 backdropStyle?:Record<string,string>
 dialogStyle?:Record<string,string>
 canClose?:()=>boolean
}>()
const emit=defineEmits<{close:[]}>()
const root=ref<HTMLElement|null>(null)
function requestClose(){
 if(props.canClose&&!props.canClose())return
 emit('close')
}
useModalLayer(()=>root.value,requestClose,()=>true)
</script>
<template>
 <Teleport to="body">
  <div class="co-modal-backdrop co-focus" :class="{'co-drawer-backdrop':drawer}" :style="backdropStyle" @click.self="requestClose">
   <section ref="root" class="co-dialog" :class="[{'co-drawer':drawer,'co-wide-dialog':wide,'co-revisions-dialog':revision},dialogClass]" :style="dialogStyle" role="dialog" aria-modal="true" :aria-label="title" tabindex="-1">
    <header class="co-dialog-head"><slot name="header"><h2>{{title}}</h2></slot><button type="button" class="co-icon" data-modal-close aria-label="关闭" @click="emit('close')"><SourceIcon name="docs-close"/></button></header>
    <div class="co-dialog-body"><slot/></div>
    <footer v-if="$slots.footer" class="co-dialog-foot"><slot name="footer"/></footer>
   </section>
  </div>
 </Teleport>
</template>
