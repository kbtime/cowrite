<script setup lang="ts">
import {onMounted,ref} from 'vue'
import {errorMessage} from '../api'
import CoModal from './CoModal.vue'
import CoReadDoc from './CoReadDoc.vue'
import {referencePreview} from './references'

const props=defineProps<{docId:string;snapshotId:string}>()
const emit=defineEmits<{close:[]}>()
const preview=ref<{title:string;version_no:number;content_md:string}|null>(null)
const error=ref('')
onMounted(async()=>{
 try{preview.value=await referencePreview(props.docId,props.snapshotId)}
 catch(cause){error.value=errorMessage(cause)}
})
</script>

<template>
 <CoModal :title="preview ? preview.title+' · v'+preview.version_no : '查看定稿原文'" drawer wide @close="emit('close')">
  <p v-if="error" class="co-alert" role="alert">{{error}}</p>
  <CoReadDoc v-else-if="preview" :md="preview.content_md"/>
  <p v-else role="status" class="co-muted">正在读取定稿版本…</p>
 </CoModal>
</template>
