<script setup lang="ts">
import {ref} from 'vue'
import {useModalLayer} from '../modalLayer'
import {SourceIcon} from '../source'
import './cowrite.css'
defineProps<{title:string;drawer?:boolean;wide?:boolean;revision?:boolean}>()
const emit=defineEmits<{close:[]}>()
const root=ref<HTMLElement|null>(null)
useModalLayer(()=>root.value,()=>emit('close'),()=>true)
</script>
<template>
 <Teleport to="body">
  <div class="co-modal-backdrop co-focus" :class="{'co-drawer-backdrop':drawer}" @click.self="emit('close')">
   <section ref="root" class="co-dialog" :class="{'co-drawer':drawer,'co-wide-dialog':wide,'co-revisions-dialog':revision}" role="dialog" aria-modal="true" :aria-label="title" tabindex="-1">
    <header class="co-dialog-head"><h2>{{title}}</h2><button type="button" class="co-icon" data-modal-close aria-label="关闭" @click="emit('close')"><SourceIcon name="docs-close"/></button></header>
    <div class="co-dialog-body"><slot/></div>
    <footer v-if="$slots.footer" class="co-dialog-foot"><slot name="footer"/></footer>
   </section>
  </div>
 </Teleport>
</template>
