<script setup lang="ts">
import {computed,onMounted,ref} from 'vue'
import {errorMessage,request} from '../api'
import CoDiff from './CoDiff.vue'
import CoModal from './CoModal.vue'
import CoReadDoc from './CoReadDoc.vue'
import {docPath} from './api'
import {dateLabel,type Doc,type Snapshot} from './types'
import type {DocumentSession} from './session'

const props=defineProps<{controller:DocumentSession}>()
const emit=defineEmits<{close:[];restored:[]}>()
const items=ref<Snapshot[]>([]),selected=ref<Snapshot|null>(null),loading=ref(true),error=ref(''),confirm=ref(false)
const viewMode=ref<'diff'|'full'>('diff')
const triggers:Record<string,string>={
 initial:'初稿',
 manual:'手动保存',
 before_accept:'采纳前',
 before_batch_accept:'批量采纳前',
 before_restore:'恢复前备份',
 baseline:'新基准版本',
 commit_baseline:'新基准版本',
}
const currentMd=computed(()=>props.controller.state.md)
const currentTitle=computed(()=>props.controller.state.title)
const titleChanged=computed(()=>!!selected.value&&selected.value.title!==currentTitle.value)
const contentSame=computed(()=>!!selected.value&&selected.value.content_md===currentMd.value&&!titleChanged.value)

async function load() {
 loading.value=true
 try{items.value=(await request<{items:Snapshot[]}>(docPath(props.controller.state.doc.id)+'/snapshots')).items;selected.value=items.value[0]||null}
 catch(e){error.value=errorMessage(e)}
 finally{loading.value=false}
}
async function snapshot() {
 try{await props.controller.mutation(doc=>request<Doc>(docPath(doc.id)+'/snapshots',{method:'POST',body:{revision:doc.revision,content_revision:doc.content_revision}}),{localErrors:true});await load()}
 catch(e){error.value=errorMessage(e)}
}
async function restore() {
 if(!selected.value)return
 try{
  const id=selected.value.id
  await props.controller.mutation(doc=>request<Doc>(docPath(doc.id)+'/snapshots/'+encodeURIComponent(id)+'/restore',{method:'POST',body:{revision:doc.revision,content_revision:doc.content_revision}}),{localErrors:true})
  confirm.value=false;emit('restored');await load()
 }catch(e){error.value=errorMessage(e)}
}
onMounted(load)
</script>
<template>
 <CoModal title="历史版本" drawer @close="emit('close')">
  <div class="co-row"><p class="co-muted">恢复前会自动备份当前版本。</p><button class="co-button" :disabled="controller.state.busy||controller.state.conflict" @click="snapshot">存一个版本</button></div>
  <p v-if="error" class="co-alert" role="alert">{{error}}</p><p v-if="loading" role="status">正在加载版本…</p>
  <div class="co-history-list"><button v-for="item in items" :key="item.id" type="button" class="co-history-item" :class="{'co-current':selected?.id===item.id}" @click="selected=item"><strong>v{{item.version_no}} · {{triggers[item.trigger]||item.trigger}}</strong><time>{{dateLabel(item.created_at)}}</time><span>{{item.summary||item.title}}</span></button></div>
  <div v-if="selected" class="co-history-preview">
   <div class="co-history-preview-head">
    <h3>v{{selected.version_no}} · {{triggers[selected.trigger]||selected.trigger}}</h3>
    <div class="co-history-view-tabs" role="tablist" aria-label="历史版本视图">
     <button type="button" role="tab" class="co-button co-history-tab" :class="{'co-current':viewMode==='diff'}" :aria-selected="viewMode==='diff'" data-history-view="diff" @click="viewMode='diff'">对比当前正文</button>
     <button type="button" role="tab" class="co-button co-history-tab" :class="{'co-current':viewMode==='full'}" :aria-selected="viewMode==='full'" data-history-view="full" @click="viewMode='full'">查看该版本全文</button>
    </div>
   </div>
   <template v-if="viewMode==='diff'">
    <p v-if="contentSame" class="co-muted" data-history-same>该历史版本与当前正文内容一致，无差异。</p>
    <template v-else>
     <p class="co-muted co-history-legend">红色为 v{{selected.version_no}} 原有内容，绿色为当前正文改动</p>
     <div v-if="titleChanged" class="co-history-title-diff">
      <span class="co-muted">标题变化：</span>
      <CoDiff :collapse="false" :before="selected.title" :after="currentTitle"/>
     </div>
     <CoDiff :before="selected.content_md" :after="currentMd"/>
    </template>
   </template>
   <template v-else>
    <h4 class="co-history-full-title">{{selected.title}}</h4>
    <CoReadDoc :md="selected.content_md"/>
   </template>
  </div>
  <template #footer><button class="co-button" @click="emit('close')">关闭</button><button class="co-button co-primary" :disabled="!selected||controller.state.busy||controller.state.conflict" @click="confirm=true">恢复到此版本</button></template>
 </CoModal>
 <CoModal v-if="confirm" title="恢复历史版本？" @close="confirm=false"><p>将恢复 v{{selected?.version_no}} 的正文和标题，当前版本会先备份。批注锚点将由服务器重新校验。</p><p v-if="error" class="co-alert" role="alert">{{error}}</p><template #footer><button class="co-button" @click="confirm=false">取消</button><button class="co-button co-primary" :disabled="controller.state.busy" @click="restore">确认恢复</button></template></CoModal>
</template>
