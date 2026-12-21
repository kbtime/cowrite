<script setup lang="ts">
import {onBeforeUnmount,shallowRef,watch} from 'vue'
import {EditorContent} from '@tiptap/vue-3'
import {createDocumentEditor} from './editor'
const props=defineProps<{md:string}>()
const editor=shallowRef(createDocumentEditor(props.md))
editor.value.setEditable(false)
watch(()=>props.md,md=>editor.value.commands.setContent(md,{contentType:'markdown',emitUpdate:false}))
onBeforeUnmount(()=>editor.value.destroy())
</script>
<template><EditorContent :editor="editor" class="co-preview"/></template>
