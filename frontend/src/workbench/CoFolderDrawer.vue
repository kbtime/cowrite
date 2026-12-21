<script setup lang="ts">
import {computed,ref} from 'vue'
import {SourceIcon} from '../source'
import CoModal from './CoModal.vue'
import type {Folder,TagCount} from './types'

const props=defineProps<{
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
 clearAll:[]
}>()

const DEFAULT_VISIBLE_TAGS=8
const tagsCollapsed=ref(false)
const tagsExpandedAll=ref(false)
const tagQuery=ref('')

const rootFolders=computed(()=>props.folders.filter(f=>!f.parent_id))
const childrenOf=(parentId:string)=>props.folders.filter(f=>f.parent_id===parentId)
const sortedTags=computed(()=>[...props.tags].sort((a,b)=>b.count-a.count||a.name.localeCompare(b.name,'zh-CN')))
const showTagSearch=computed(()=>!tagsCollapsed.value&&props.tags.length>10)
const filteredTags=computed(()=>{
 const q=tagQuery.value.trim().toLowerCase()
 if(!q)return sortedTags.value
 return sortedTags.value.filter(t=>t.name.toLowerCase().includes(q))
})
const visibleTags=computed(()=>{
 if(tagQuery.value.trim()||tagsExpandedAll.value)return filteredTags.value
 return filteredTags.value.slice(0,DEFAULT_VISIBLE_TAGS)
})
const canToggleExpandAll=computed(()=>!tagQuery.value.trim()&&sortedTags.value.length>DEFAULT_VISIBLE_TAGS)
const isTagActive=(name:string)=>props.selectedTag.toLowerCase()===name.toLowerCase()
</script>
<template>
 <CoModal title="目录与筛选" drawer @close="emit('close')">
  <div class="co-drawer-section">
   <div class="co-row"><h3>文件夹</h3><button type="button" class="co-button" @click="emit('createFolder','')"><SourceIcon name="docs-folderAdd"/>新建文件夹</button></div>
   <div class="co-folder-list">
    <div class="co-folder-row" :class="{'co-folder-active':selectedFolderId===''}">
     <button type="button" class="co-folder-item" @click="emit('selectFolder','')"><SourceIcon name="docs-document"/><span class="co-folder-name">全部文档</span><span class="co-folder-count">{{totalCount}}</span></button>
    </div>
    <div class="co-folder-row" :class="{'co-folder-active':selectedFolderId==='unfiled'}">
     <button type="button" class="co-folder-item" @click="emit('selectFolder','unfiled')"><SourceIcon name="docs-folder"/><span class="co-folder-name">未归档</span><span class="co-folder-count">{{unfiledCount}}</span></button>
    </div>
    <template v-for="root in rootFolders" :key="root.id">
     <div class="co-folder-row" :class="{'co-folder-active':selectedFolderId===root.id}">
      <button type="button" class="co-folder-item" @click="emit('selectFolder',root.id)"><SourceIcon name="docs-folder"/><span class="co-folder-name">{{root.name}}</span><span class="co-folder-count">{{root.doc_count}}</span></button>
      <div class="co-folder-row-actions">
       <button type="button" :aria-label="'重命名文件夹 '+root.name" @click="emit('renameFolder',root)"><SourceIcon name="docs-pen"/></button>
       <button type="button" class="co-danger" :aria-label="'删除文件夹 '+root.name" @click="emit('deleteFolder',root)"><SourceIcon name="docs-trash"/></button>
      </div>
     </div>
     <div v-for="child in childrenOf(root.id)" :key="child.id" class="co-folder-row co-folder-child" :class="{'co-folder-active':selectedFolderId===child.id}">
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
  <div class="co-drawer-section" data-tag-section>
   <button type="button" class="co-rail-section-head" data-tag-section-toggle :aria-expanded="!tagsCollapsed" @click="tagsCollapsed=!tagsCollapsed">
    <SourceIcon name="docs-tag"/>
    <span class="co-folder-rail-title">标签</span>
    <span class="co-folder-count" data-tag-total-count>{{tags.length}}</span>
    <SourceIcon :name="tagsCollapsed?'docs-right':'docs-down'" class="co-rail-chevron"/>
   </button>
   <template v-if="!tagsCollapsed">
    <label v-if="showTagSearch" class="co-rail-tag-search">
     <SourceIcon name="docs-search"/>
     <input v-model="tagQuery" type="search" class="co-rail-tag-search-input" data-tag-search-input placeholder="筛选标签" aria-label="筛选标签">
    </label>
    <div v-if="visibleTags.length" class="co-folder-list co-rail-tag-list">
     <div v-for="item in visibleTags" :key="item.name" class="co-folder-row" :class="{'co-folder-active':isTagActive(item.name)}">
      <button type="button" class="co-folder-item co-rail-tag-item" :class="{'co-current':isTagActive(item.name)}" :aria-pressed="isTagActive(item.name)" :data-tag-pill="item.name" @click="emit('toggleTag',item.name)">
       <span class="co-folder-name"># {{item.name}}</span>
       <span class="co-folder-count">{{item.count}}</span>
      </button>
     </div>
    </div>
    <p v-else class="co-rail-empty">{{tagQuery.trim()?'无匹配标签':'暂无标签'}}</p>
    <button v-if="canToggleExpandAll" type="button" class="co-rail-expand-btn" data-tag-expand-toggle @click="tagsExpandedAll=!tagsExpandedAll">
     {{tagsExpandedAll?'收起':'展开全部（共 '+tags.length+' 个）'}}
    </button>
   </template>
  </div>
  <template #footer><button type="button" class="co-button" @click="emit('clearAll')">清空目录与标签</button><button type="button" class="co-button co-primary" @click="emit('close')">完成</button></template>
 </CoModal>
</template>
