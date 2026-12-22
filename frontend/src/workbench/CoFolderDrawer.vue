<script setup lang="ts">
import {computed,onBeforeUnmount,onMounted,ref,watch} from 'vue'
import {SourceIcon} from '../source'
import CoModal from './CoModal.vue'
import CoTagPickerList from './CoTagPickerList.vue'
import CoTagQuickSection from './CoTagQuickSection.vue'
import {
 isShortMobileViewport,
 MOBILE_KEYBOARD_HEIGHT,
 MOBILE_QUICK_TAG_LIMIT,
 MOBILE_SHORT_QUICK_TAG_LIMIT,
} from './tagFilter'
import type {Folder,TagCount} from './types'

defineProps<{
 folders:Folder[]
 tags:TagCount[]
 selectedFolderId:string
 selectedTag:string
 totalCount:number
 unfiledCount:number
}>()
const emit=defineEmits<{
 close:[]
 selectFolder:[folderId:string]
 createFolder:[parentId?:string]
 renameFolder:[folder:Folder]
 deleteFolder:[folder:Folder]
 toggleTag:[name:string]
 clearTag:[]
 clearAll:[]
}>()

const drawerView=ref<'main'|'picker'>('main')
const pickerComposing=ref(false)
const pickerListRef=ref<InstanceType<typeof CoTagPickerList>|null>(null)

function openPicker(){
 pickerComposing.value=false
 drawerView.value='picker'
}
function backToDirectory(){
 pickerComposing.value=false
 drawerView.value='main'
}
function onPickerComposingChange(composing:boolean){
 pickerComposing.value=drawerView.value==='picker'?composing:false
}
function canCloseDrawer():boolean{
 if(drawerView.value!=='picker')return true
 if(!pickerListRef.value)return true
 return !(pickerComposing.value&&pickerListRef.value.isComposing())
}
watch(drawerView,()=>{
 pickerComposing.value=false
})
const viewportWidth=ref(typeof window!=='undefined'?(window.visualViewport?.width??window.innerWidth):390)
const viewportHeight=ref(typeof window!=='undefined'?(window.visualViewport?.height??window.innerHeight):844)
const viewportOffsetTop=ref(typeof window!=='undefined'?(window.visualViewport?.offsetTop??0):0)
const windowInnerHeight=ref(typeof window!=='undefined'?window.innerHeight:844)

function updateViewport(){
 if(typeof window==='undefined')return
 viewportWidth.value=window.visualViewport?.width??window.innerWidth
 viewportHeight.value=window.visualViewport?.height??window.innerHeight
 viewportOffsetTop.value=window.visualViewport?.offsetTop??0
 windowInnerHeight.value=window.innerHeight
}

const isCompactDrawer=computed(()=>isShortMobileViewport(viewportWidth.value,viewportHeight.value))
const maxQuickTags=computed(()=>isCompactDrawer.value?MOBILE_SHORT_QUICK_TAG_LIMIT:MOBILE_QUICK_TAG_LIMIT)
const isKeyboardShort=computed(()=>viewportHeight.value<=MOBILE_KEYBOARD_HEIGHT)
const useVisualViewportBounds=computed(()=>
 isKeyboardShort.value||viewportOffsetTop.value>0||windowInnerHeight.value-viewportHeight.value>80
)
const backdropStyle=computed<Record<string,string>|undefined>(()=>{
 if(!useVisualViewportBounds.value)return undefined
 return {
  top:`${Math.max(0,Math.round(viewportOffsetTop.value))}px`,
  height:`${Math.round(viewportHeight.value)}px`,
  bottom:'auto',
 }
})
const dialogStyle=computed<Record<string,string>|undefined>(()=>{
 if(!useVisualViewportBounds.value)return undefined
 const height=Math.max(220,Math.floor(viewportHeight.value-8))
 return {
  height:`${height}px`,
  maxHeight:`${height}px`,
 }
})
const dialogClass=computed(()=>[
 'co-folder-drawer-dialog',
 {
  'co-drawer-picker-dialog':drawerView.value==='picker',
  'co-drawer-keyboard-short':isKeyboardShort.value,
 },
])

onMounted(()=>{
 updateViewport()
 window.addEventListener('resize',updateViewport)
 window.visualViewport?.addEventListener('resize',updateViewport)
 window.visualViewport?.addEventListener('scroll',updateViewport)
})

onBeforeUnmount(()=>{
 pickerComposing.value=false
 window.removeEventListener('resize',updateViewport)
 window.visualViewport?.removeEventListener('resize',updateViewport)
 window.visualViewport?.removeEventListener('scroll',updateViewport)
})
</script>
<template>
 <CoModal
  :title="drawerView==='picker'?'选择标签':'目录与筛选'"
  drawer
  :dialog-class="dialogClass"
  :backdrop-style="backdropStyle"
  :dialog-style="dialogStyle"
  :can-close="canCloseDrawer"
  @close="emit('close')"
 >
  <template #header>
   <div v-if="drawerView==='picker'" class="co-drawer-picker-head">
    <button type="button" class="co-drawer-back-btn" data-tag-picker-back @click="backToDirectory">
     <SourceIcon name="chevron-left"/><span>返回</span>
    </button>
    <h2>选择标签</h2>
   </div>
   <h2 v-else>目录与筛选</h2>
  </template>

  <template v-if="drawerView==='main'">
   <div class="co-drawer-section">
    <div class="co-row"><h3>文件夹</h3><button type="button" class="co-button" @click="emit('createFolder','')"><SourceIcon name="docs-folderAdd"/>新建文件夹</button></div>
    <div class="co-folder-list">
     <div class="co-folder-row" :class="{'co-folder-active':selectedFolderId===''}">
      <button type="button" class="co-folder-item" @click="emit('selectFolder','')"><SourceIcon name="docs-document"/><span class="co-folder-name">全部文档</span><span class="co-folder-count">{{totalCount}}</span></button>
     </div>
     <div class="co-folder-row" :class="{'co-folder-active':selectedFolderId==='unfiled'}">
      <button type="button" class="co-folder-item" @click="emit('selectFolder','unfiled')"><SourceIcon name="docs-folder"/><span class="co-folder-name">未归档</span><span class="co-folder-count">{{unfiledCount}}</span></button>
     </div>
     <template v-for="root in folders.filter(f=>!f.parent_id)" :key="root.id">
      <div class="co-folder-row" :class="{'co-folder-active':selectedFolderId===root.id}">
       <button type="button" class="co-folder-item" @click="emit('selectFolder',root.id)"><SourceIcon name="docs-folder"/><span class="co-folder-name">{{root.name}}</span><span class="co-folder-count">{{root.doc_count}}</span></button>
       <div class="co-folder-row-actions">
        <button type="button" :aria-label="'重命名文件夹 '+root.name" @click="emit('renameFolder',root)"><SourceIcon name="docs-pen"/></button>
        <button type="button" class="co-danger" :aria-label="'删除文件夹 '+root.name" @click="emit('deleteFolder',root)"><SourceIcon name="docs-trash"/></button>
       </div>
      </div>
      <div v-for="child in folders.filter(f=>f.parent_id===root.id)" :key="child.id" class="co-folder-row co-folder-child" :class="{'co-folder-active':selectedFolderId===child.id}">
       <button type="button" class="co-folder-item" @click="emit('selectFolder',child.id)"><SourceIcon name="docs-folder"/><span class="co-folder-name">{{child.name}}</span><span class="co-folder-count">{{child.doc_count}}</span></button>
       <div class="co-folder-row-actions">
        <button type="button" :aria-label="'重命名文件夹 '+child.path" @click="emit('renameFolder',child)"><SourceIcon name="docs-pen"/></button>
        <button type="button" class="co-danger" :aria-label="'删除文件夹 '+child.path" @click="emit('deleteFolder',child)"><SourceIcon name="docs-trash"/></button>
       </div>
      </div>
     </template>
    </div>
   </div>
   <hr class="co-rail-divider">
   <div class="co-drawer-section">
    <CoTagQuickSection
     :tags="tags"
     :selected-tag="selectedTag"
     :max-rows="maxQuickTags"
     :compact="isCompactDrawer"
     @open-picker="openPicker"
     @toggle-tag="emit('toggleTag',$event)"
     @clear-tag="emit('clearTag')"
    />
   </div>
  </template>

  <CoTagPickerList
   v-else
   ref="pickerListRef"
   :tags="tags"
   :selected-tag="selectedTag"
   :auto-focus-search="false"
   :enable-keyboard-nav="true"
   @select="(name)=>emit('toggleTag',name)"
   @composing-change="onPickerComposingChange"
  />

  <template #footer>
   <button type="button" class="co-button co-drawer-clear-btn" data-drawer-clear-all @click="emit('clearAll')">清空目录与标签</button>
   <button type="button" class="co-button co-primary" data-drawer-done @click="emit('close')">完成</button>
  </template>
 </CoModal>
</template>
