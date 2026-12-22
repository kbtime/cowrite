<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { keyboardOutlineFocus } from '../outlineFocus'
import { SourceIcon } from '../source'
import { filterTags, highlightTagName, isSameTag, sortTags } from './tagFilter'
import type { TagCount } from './types'

const props = withDefaults(
  defineProps<{
    tags: TagCount[]
    selectedTag: string
    autoFocusSearch?: boolean
    enableKeyboardNav?: boolean
  }>(),
  {
    autoFocusSearch: false,
    enableKeyboardNav: true,
  },
)

const emit = defineEmits<{
  select: [name: string, meta: { byKeyboard: boolean }]
  escape: []
  composingChange: [composing: boolean]
}>()

const query = ref('')
const isComposingRef = ref(false)
const searchFocused = ref(false)
const activeIndex = ref(-1)
const searchInputRef = ref<HTMLInputElement | null>(null)
const resultsRef = ref<HTMLElement | null>(null)

const sortedTags = computed(() => sortTags(props.tags))
const filteredTags = computed(() => filterTags(sortedTags.value, query.value))
const summaryText = computed(() =>
  query.value.trim() ? `找到 ${filteredTags.value.length} 个标签` : `全部标签 · ${sortedTags.value.length}`,
)

watch(query, () => {
  if (query.value.trim() && filteredTags.value.length > 0) {
    activeIndex.value = 0
  } else {
    activeIndex.value = -1
  }
})

watch(
  () => filteredTags.value.length,
  (len) => {
    if (len === 0) {
      activeIndex.value = -1
    } else if (activeIndex.value >= len) {
      activeIndex.value = len - 1
    }
  },
)

function isImeEvent(event: KeyboardEvent): boolean {
  return isComposingRef.value || event.isComposing || event.key === 'Process' || event.keyCode === 229
}

function onCompositionStart() {
  isComposingRef.value = true
  emit('composingChange', true)
}

function onCompositionEnd() {
  isComposingRef.value = false
  emit('composingChange', false)
}

function scrollActiveIntoView() {
  void nextTick(() => {
    if (activeIndex.value < 0) return
    const list = resultsRef.value
    if (!list) return
    const options = list.querySelectorAll<HTMLElement>('[role="option"]')
    options[activeIndex.value]?.scrollIntoView?.({ block: 'nearest' })
  })
}

function onKeydown(event: KeyboardEvent) {
  if (isImeEvent(event)) return
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    emit('escape')
    return
  }
  if (!props.enableKeyboardNav) return
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    if (!filteredTags.value.length) return
    activeIndex.value =
      activeIndex.value < 0 ? 0 : Math.min(filteredTags.value.length - 1, activeIndex.value + 1)
    scrollActiveIntoView()
    return
  }
  if (event.key === 'ArrowUp') {
    event.preventDefault()
    if (!filteredTags.value.length) return
    activeIndex.value = activeIndex.value <= 0 ? 0 : activeIndex.value - 1
    scrollActiveIntoView()
    return
  }
  if (event.key === 'Enter') {
    event.preventDefault()
    if (!filteredTags.value.length) return
    const idx = activeIndex.value >= 0 ? activeIndex.value : query.value.trim() ? 0 : -1
    if (idx < 0) return
    const target = filteredTags.value[idx]
    if (target) emit('select', target.name, { byKeyboard: true })
  }
}

function clearSearch(event?: MouseEvent) {
  query.value = ''
  activeIndex.value = -1
  if (event && event.detail === 0 && keyboardOutlineFocus()) {
    searchInputRef.value?.focus({ preventScroll: true })
  }
}

function onOptionClick(name: string, event: MouseEvent) {
  const byKeyboard = event.detail === 0 && keyboardOutlineFocus()
  emit('select', name, { byKeyboard })
}

function focusSearch() {
  searchInputRef.value?.focus({ preventScroll: true })
}

function resetSearch() {
  query.value = ''
  activeIndex.value = -1
  if (isComposingRef.value) {
    isComposingRef.value = false
    emit('composingChange', false)
  }
}

onMounted(() => {
  if (props.autoFocusSearch) {
    focusSearch()
  }
})

onBeforeUnmount(() => {
  searchFocused.value = false
  if (isComposingRef.value) {
    isComposingRef.value = false
    emit('composingChange', false)
  }
})

defineExpose({
  focusSearch,
  resetSearch,
  isComposing: () => isComposingRef.value,
})
</script>

<template>
  <div class="co-tag-picker-body">
    <div class="co-tag-picker-search-wrap">
      <div class="co-tag-picker-search" :class="{ 'co-tag-picker-search-focused': searchFocused }">
        <SourceIcon name="docs-search" />
        <input
          ref="searchInputRef"
          v-model="query"
          type="text"
          inputmode="search"
          autocomplete="off"
          spellcheck="false"
          class="co-tag-picker-search-input"
          data-tag-picker-search
          placeholder="搜索标签名称"
          aria-label="搜索标签名称"
          @focus="searchFocused = true"
          @blur="searchFocused = false"
          @compositionstart="onCompositionStart"
          @compositionend="onCompositionEnd"
          @keydown="onKeydown"
        >
        <button
          v-if="query"
          type="button"
          class="co-tag-picker-clear-btn"
          data-tag-picker-clear-search
          aria-label="清空标签搜索"
          @click="clearSearch"
        >
          <SourceIcon name="docs-close" />
        </button>
      </div>
    </div>

    <div class="co-tag-picker-meta">
      <span data-tag-picker-summary>{{ summaryText }}</span>
      <span>文档数</span>
    </div>

    <div
      ref="resultsRef"
      class="co-tag-picker-results"
      role="listbox"
      aria-label="标签列表"
      data-tag-picker-results
    >
      <template v-if="filteredTags.length">
        <button
          v-for="(item, idx) in filteredTags"
          :key="item.name"
          type="button"
          role="option"
          class="co-tag-picker-option"
          :class="{
            'co-tag-picker-option-selected': isSameTag(selectedTag, item.name),
            'co-tag-picker-option-active': idx === activeIndex,
          }"
          :aria-selected="isSameTag(selectedTag, item.name)"
          :data-tag-option="item.name"
          :data-tag-active="idx === activeIndex ? 'true' : undefined"
          @mouseenter="activeIndex = idx"
          @click="onOptionClick(item.name, $event)"
        >
          <SourceIcon v-if="isSameTag(selectedTag, item.name)" name="check" class="co-tag-picker-check" />
          <span v-else class="co-tag-picker-hash" aria-hidden="true">#</span>
          <span class="co-tag-picker-name">
            <template v-for="(part, partIdx) in highlightTagName(item.name, query)" :key="partIdx">
              <mark v-if="part.match" class="co-tag-highlight">{{ part.text }}</mark>
              <template v-else>{{ part.text }}</template>
            </template>
          </span>
          <span class="co-tag-picker-count">{{ item.count }}</span>
        </button>
      </template>

      <div v-else-if="query.trim()" class="co-tag-picker-empty" data-tag-picker-empty>
        <SourceIcon name="docs-search" />
        <p>没找到匹配的标签</p>
        <button
          type="button"
          class="co-text-button co-tag-picker-empty-clear"
          data-tag-picker-empty-clear
          @click="clearSearch"
        >
          清空搜索
        </button>
      </div>

      <div v-else class="co-tag-picker-empty" data-tag-picker-empty>
        <p>暂无标签</p>
      </div>
    </div>
  </div>
</template>
