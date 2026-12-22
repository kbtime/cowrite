<script setup lang="ts">
import {computed,nextTick,onBeforeUnmount,onMounted,ref,watch} from 'vue'
import {SourceIcon} from '../source'
import CoTagPickerPopover from './CoTagPickerPopover.vue'
import CoTagQuickSection from './CoTagQuickSection.vue'
import {DESKTOP_QUICK_TAG_LIMIT} from './tagFilter'
import type {Folder,TagCount} from './types'

const props=defineProps<{
 folders:Folder[]
 tags:TagCount[]
 selectedFolderId:string
 selectedTag:string
 totalCount:number
 unfiledCount:number
 collapsed:boolean
}>()
const emit=defineEmits<{
 toggleCollapsed:[]
 selectFolder:[folderId:string]
 createFolder:[parentId?:string]
 renameFolder:[folder:Folder]
 deleteFolder:[folder:Folder]
 toggleTag:[name:string]
 clearTag:[]
}>()

const railRef=ref<HTMLElement|null>(null)
const tagSectionRef=ref<InstanceType<typeof CoTagQuickSection>|null>(null)
const triggerEl=ref<HTMLElement|null>(null)
const pickerOpen=ref(false)
const pickerFocusSearch=ref(false)

const rootFolders=computed(()=>props.folders.filter(f=>!f.parent_id))
const childrenOf=(parentId:string)=>props.folders.filter(f=>f.parent_id===parentId)

function syncTriggerEl(){
 triggerEl.value=tagSectionRef.value?.getTriggerElement()??null
}

function togglePicker(meta:{byKeyboard:boolean}){
 syncTriggerEl()
 if(pickerOpen.value){
  pickerOpen.value=false
  pickerFocusSearch.value=false
 }else{
  pickerFocusSearch.value=meta.byKeyboard
  pickerOpen.value=true
 }
}

function onPickerSelect(name:string){
 emit('toggleTag',name)
}

async function onPickerClose(meta:{byKeyboard:boolean}){
 pickerOpen.value=false
 pickerFocusSearch.value=false
 if(meta.byKeyboard){
  document.documentElement.dataset.outlineInput='keyboard'
  await nextTick()
  tagSectionRef.value?.focusPickerTrigger()
 }
}

function onWindowResize(){
 if(pickerOpen.value&&window.innerWidth<800){
  pickerOpen.value=false
  pickerFocusSearch.value=false
 }
}

watch(()=>props.collapsed,(collapsed)=>{
 if(collapsed){
  pickerOpen.value=false
  pickerFocusSearch.value=false
 }
})

watch(()=>props.tags.length,(len)=>{
 if(len===0){
  pickerOpen.value=false
  pickerFocusSearch.value=false
 }
 void nextTick(syncTriggerEl)
})

onMounted(()=>{
 syncTriggerEl()
 window.addEventListener('resize',onWindowResize)
})

onBeforeUnmount(()=>{
 window.removeEventListener('resize',onWindowResize)
})
</script>
<template>
 <aside ref="railRef" class="co-folder-rail" :class="{'co-folder-rail-collapsed':collapsed}" aria-label="文件夹与标签目录">
  <div class="co-folder-rail-head">
   <button type="button" class="co-folder-mini-btn" data-folder-rail-toggle :aria-expanded="!collapsed" :aria-label="collapsed?'展开文件夹边栏':'收起文件夹边栏'" @click="emit('toggleCollapsed')">
    <SourceIcon :name="collapsed?'docs-right':'docs-back'"/>
    <span v-if="!collapsed" class="co-folder-rail-title">文件夹</span>
   </button>
   <button v-if="!collapsed" type="button" class="co-folder-mini-btn" data-folder-create aria-label="新建文件夹" @click="emit('createFolder','')">
    <SourceIcon name="docs-folderAdd"/><span>新建</span>
   </button>
  </div>
  <template v-if="!collapsed">
   <div class="co-folder-list" data-folder-tree>
    <div class="co-folder-row" :class="{'co-folder-active':selectedFolderId===''}">
     <button type="button" class="co-folder-item" data-folder-select="" :aria-current="selectedFolderId===''?'true':undefined" @click="emit('selectFolder','')">
      <SourceIcon name="docs-document"/><span class="co-folder-name">全部文档</span><span class="co-folder-count">{{totalCount}}</span>
     </button>
    </div>
    <div class="co-folder-row" :class="{'co-folder-active':selectedFolderId==='unfiled'}">
     <button type="button" class="co-folder-item" data-folder-select="unfiled" :aria-current="selectedFolderId==='unfiled'?'true':undefined" @click="emit('selectFolder','unfiled')">
      <SourceIcon name="docs-folder"/><span class="co-folder-name">未归档</span><span class="co-folder-count">{{unfiledCount}}</span>
     </button>
    </div>
    <template v-for="root in rootFolders" :key="root.id">
     <div class="co-folder-row" :class="{'co-folder-active':selectedFolderId===root.id}">
      <button type="button" class="co-folder-item" :data-folder-select="root.id" :aria-current="selectedFolderId===root.id?'true':undefined" @click="emit('selectFolder',root.id)">
       <SourceIcon name="docs-folder"/><span class="co-folder-name">{{root.name}}</span><span class="co-folder-count">{{root.doc_count}}</span>
      </button>
      <div class="co-folder-row-actions">
       <button type="button" :data-folder-rename="root.id" :aria-label="'重命名文件夹 '+root.name" @click="emit('renameFolder',root)"><SourceIcon name="docs-pen"/></button>
       <button type="button" class="co-danger" :data-folder-delete="root.id" :aria-label="'删除文件夹 '+root.name" @click="emit('deleteFolder',root)"><SourceIcon name="docs-trash"/></button>
      </div>
     </div>
     <div v-for="child in childrenOf(root.id)" :key="child.id" class="co-folder-row co-folder-child" :class="{'co-folder-active':selectedFolderId===child.id}">
      <button type="button" class="co-folder-item" :data-folder-select="child.id" :aria-current="selectedFolderId===child.id?'true':undefined" @click="emit('selectFolder',child.id)">
       <SourceIcon name="docs-folder"/><span class="co-folder-name">{{child.name}}</span><span class="co-folder-count">{{child.doc_count}}</span>
      </button>
      <div class="co-folder-row-actions">
       <button type="button" :data-folder-rename="child.id" :aria-label="'重命名文件夹 '+child.path" @click="emit('renameFolder',child)"><SourceIcon name="docs-pen"/></button>
       <button type="button" class="co-danger" :data-folder-delete="child.id" :aria-label="'删除文件夹 '+child.path" @click="emit('deleteFolder',child)"><SourceIcon name="docs-trash"/></button>
      </div>
     </div>
    </template>
   </div>
   <hr class="co-rail-divider">
   <CoTagQuickSection
    ref="tagSectionRef"
    :tags="tags"
    :selected-tag="selectedTag"
    :max-rows="DESKTOP_QUICK_TAG_LIMIT"
    :picker-open="pickerOpen"
    @open-picker="togglePicker"
    @toggle-tag="emit('toggleTag',$event)"
    @clear-tag="emit('clearTag')"
   />
   <CoTagPickerPopover
    :open="pickerOpen&&!collapsed"
    :tags="tags"
    :selected-tag="selectedTag"
    :anchor-el="triggerEl"
    :rail-el="railRef"
    :auto-focus-search="pickerFocusSearch"
    @select="onPickerSelect"
    @close="onPickerClose"
   />
  </template>
 </aside>
</template>
