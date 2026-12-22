<script setup lang="ts">
import { computed, ref } from 'vue'
import { keyboardOutlineFocus } from '../outlineFocus'
import { SourceIcon } from '../source'
import { buildQuickTags, sortTags } from './tagFilter'
import type { TagCount } from './types'

const props = withDefaults(
  defineProps<{
    tags: TagCount[]
    selectedTag: string
    maxRows: number
    compact?: boolean
    pickerOpen?: boolean
  }>(),
  {
    compact: false,
    pickerOpen: false,
  },
)

const emit = defineEmits<{
  openPicker: [meta: { byKeyboard: boolean }]
  toggleTag: [name: string]
  clearTag: []
}>()

const tagsCollapsed = ref(false)
const triggerRef = ref<HTMLButtonElement | null>(null)
let lastTriggerInput: 'keyboard' | 'pointer' | null = null

const sortedTags = computed(() => sortTags(props.tags))
const quickTags = computed(() => buildQuickTags(sortedTags.value, props.selectedTag, props.maxRows))
const selectedQuickTag = computed(() => quickTags.value.find((item) => item.selected) ?? null)
const visibleQuickTags = computed(() =>
  tagsCollapsed.value ? (selectedQuickTag.value ? [selectedQuickTag.value] : []) : quickTags.value,
)
const hasCandidateTags = computed(() => props.tags.length > 0)
const hasSelectedTag = computed(() => props.selectedTag.trim().length > 0)

function onTriggerPointerDown() {
  lastTriggerInput = 'pointer'
}

function onTriggerKeydown(event: KeyboardEvent) {
  if (event.key === 'Enter' || event.key === ' ' || event.key === 'Spacebar') {
    lastTriggerInput = 'keyboard'
    document.documentElement.dataset.outlineInput = 'keyboard'
  }
}

function onOpenPicker(event: MouseEvent) {
  const pointerType = (event as PointerEvent).pointerType
  let byKeyboard: boolean
  if (lastTriggerInput === 'keyboard') {
    byKeyboard = true
  } else if (
    lastTriggerInput === 'pointer' ||
    pointerType === 'mouse' ||
    pointerType === 'touch' ||
    pointerType === 'pen' ||
    event.detail > 0
  ) {
    byKeyboard = false
  } else {
    byKeyboard = keyboardOutlineFocus()
  }
  lastTriggerInput = null
  if (byKeyboard) {
    document.documentElement.dataset.outlineInput = 'keyboard'
  }
  emit('openPicker', { byKeyboard })
}

defineExpose({
  focusPickerTrigger: () => {
    triggerRef.value?.focus({ preventScroll: true })
  },
  getTriggerElement: () => triggerRef.value,
})
</script>

<template>
  <section
    class="co-rail-tag-section"
    :class="{ 'co-tag-section-compact': compact }"
    data-tag-section
    aria-label="标签筛选"
  >
    <div class="co-tag-section-head-row">
      <button
        type="button"
        class="co-rail-section-head"
        data-tag-section-toggle
        :aria-expanded="!tagsCollapsed"
        @click="tagsCollapsed = !tagsCollapsed"
      >
        <SourceIcon name="docs-tag" />
        <span class="co-folder-rail-title">标签</span>
        <span class="co-folder-count" data-tag-total-count>{{ tags.length }}</span>
        <SourceIcon :name="tagsCollapsed ? 'docs-right' : 'docs-down'" class="co-rail-chevron" />
      </button>
      <button
        v-if="compact && !tagsCollapsed && hasCandidateTags"
        ref="triggerRef"
        type="button"
        class="co-tag-picker-trigger co-tag-picker-trigger-compact"
        :class="{ 'co-tag-picker-trigger-open': pickerOpen }"
        data-tag-picker-trigger
        aria-haspopup="dialog"
        :aria-expanded="Boolean(pickerOpen)"
        @pointerdown="onTriggerPointerDown"
        @keydown="onTriggerKeydown"
        @blur="lastTriggerInput = null"
        @click="onOpenPicker"
      >
        <SourceIcon name="docs-search" />
        <span>查找全部标签</span>
        <SourceIcon name="docs-right" class="co-tag-picker-trigger-arrow" />
      </button>
    </div>

    <template v-if="!tagsCollapsed">
      <button
        v-if="!compact && hasCandidateTags"
        ref="triggerRef"
        type="button"
        class="co-tag-picker-trigger"
        :class="{ 'co-tag-picker-trigger-open': pickerOpen }"
        data-tag-picker-trigger
        aria-haspopup="dialog"
        :aria-expanded="Boolean(pickerOpen)"
        @pointerdown="onTriggerPointerDown"
        @keydown="onTriggerKeydown"
        @blur="lastTriggerInput = null"
        @click="onOpenPicker"
      >
        <SourceIcon name="docs-search" />
        <span>查找全部标签</span>
        <SourceIcon name="docs-right" class="co-tag-picker-trigger-arrow" />
      </button>
    </template>

    <div v-if="visibleQuickTags.length" class="co-folder-list co-rail-tag-list">
      <div
        v-for="item in visibleQuickTags"
        :key="item.selected ? `selected:${item.name}` : item.name"
        class="co-folder-row co-tag-quick-row"
        :class="{ 'co-folder-active co-tag-quick-row-selected': item.selected }"
      >
        <button
          type="button"
          class="co-folder-item co-rail-tag-item"
          :class="{ 'co-current': item.selected }"
          :aria-pressed="item.selected"
          :data-tag-pill="item.name"
          :data-tag-missing="item.missingInScope ? 'true' : undefined"
          :title="item.name"
          @click="emit('toggleTag', item.name)"
        >
          <SourceIcon v-if="item.selected" name="check" class="co-tag-check-icon" />
          <span v-else class="co-tag-prefix" aria-hidden="true">#</span>
          <span class="co-folder-name">{{ item.name }}</span>
          <span class="co-folder-count">{{ item.count }}</span>
        </button>
        <button
          v-if="item.selected"
          type="button"
          class="co-tag-row-clear"
          data-tag-clear-inline
          :aria-label="'清除标签筛选 ' + item.name"
          @click="emit('clearTag')"
        >
          <SourceIcon name="docs-close" />
        </button>
      </div>
    </div>

    <template v-if="!tagsCollapsed">
      <p v-if="!hasCandidateTags && !hasSelectedTag" class="co-rail-empty" data-tag-empty>暂无标签</p>
      <p v-else-if="!hasCandidateTags && hasSelectedTag" class="co-rail-empty" data-tag-empty-scope>
        当前范围内暂无其他标签
      </p>
    </template>
  </section>
</template>
