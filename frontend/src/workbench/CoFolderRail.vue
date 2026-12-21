<script setup lang="ts">
import {computed,ref} from 'vue'
import {SourceIcon} from '../source'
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
 <aside class="co-folder-rail" :class="{'co-folder-rail-collapsed':collapsed}" aria-label="文件夹与标签目录">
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
   <section class="co-rail-tag-section" data-tag-section aria-label="标签筛选">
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
   </section>
  </template>
 </aside>
</template>
