<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { keyboardOutlineFocus } from '../outlineFocus'
import { SourceIcon } from '../source'
import CoTagPickerList from './CoTagPickerList.vue'
import { computeTagPopoverPosition, TAG_POPOVER_MAX_HEIGHT, TAG_POPOVER_WIDTH } from './tagFilter'
import type { TagCount } from './types'

const props = withDefaults(
  defineProps<{
    open: boolean
    tags: TagCount[]
    selectedTag: string
    anchorEl: HTMLElement | null
    railEl: HTMLElement | null
    autoFocusSearch?: boolean
  }>(),
  {
    autoFocusSearch: false,
  },
)

const emit = defineEmits<{
  select: [name: string, meta: { byKeyboard: boolean }]
  close: [meta: { byKeyboard: boolean }]
}>()

const popoverRef = ref<HTMLElement | null>(null)
const listRef = ref<InstanceType<typeof CoTagPickerList> | null>(null)
const box = ref({
  top: 16,
  left: 260,
  width: TAG_POPOVER_WIDTH,
  maxHeight: TAG_POPOVER_MAX_HEIGHT,
})

let rafId = 0
let listening = false

const popoverStyle = computed(() => ({
  top: `${box.value.top}px`,
  left: `${box.value.left}px`,
  width: `${box.value.width}px`,
  maxHeight: `${box.value.maxHeight}px`,
}))

function updatePosition() {
  const hEl = props.railEl ?? props.anchorEl
  const vEl = props.anchorEl ?? props.railEl
  if (!hEl || !vEl) return
  const hRect = hEl.getBoundingClientRect()
  const vRect = vEl.getBoundingClientRect()
  box.value = computeTagPopoverPosition(
    {
      left: hRect.left,
      right: hRect.right,
      top: vRect.top,
      bottom: vRect.bottom,
    },
    {
      width: window.innerWidth,
      height: window.innerHeight,
    },
  )
}

function schedulePosition() {
  if (!props.open) return
  if (rafId) cancelAnimationFrame(rafId)
  rafId = requestAnimationFrame(() => {
    rafId = 0
    if (props.open) updatePosition()
  })
}

function onScroll(event: Event) {
  const target = event.target
  if (target instanceof Node && popoverRef.value?.contains(target)) return
  schedulePosition()
}

function onOutsideEvent(event: Event) {
  if (!props.open) return
  const target = event.target
  if (!(target instanceof Node)) return
  if (popoverRef.value?.contains(target)) return
  if (props.anchorEl?.contains(target)) return
  emit('close', { byKeyboard: false })
}

function onDocumentKeydown(event: KeyboardEvent) {
  if (!props.open || event.key !== 'Escape') return
  if (listRef.value?.isComposing() || event.isComposing || event.keyCode === 229) {
    return
  }
  event.preventDefault()
  event.stopPropagation()
  event.stopImmediatePropagation()
  document.documentElement.dataset.outlineInput = 'keyboard'
  emit('close', { byKeyboard: true })
}

function attachListeners() {
  if (listening) return
  listening = true
  window.addEventListener('resize', schedulePosition)
  document.addEventListener('scroll', onScroll, true)
  document.addEventListener('pointerdown', onOutsideEvent, true)
  document.addEventListener('click', onOutsideEvent, true)
  document.addEventListener('keydown', onDocumentKeydown, true)
}

function detachListeners() {
  if (rafId) {
    cancelAnimationFrame(rafId)
    rafId = 0
  }
  if (!listening) return
  listening = false
  window.removeEventListener('resize', schedulePosition)
  document.removeEventListener('scroll', onScroll, true)
  document.removeEventListener('pointerdown', onOutsideEvent, true)
  document.removeEventListener('click', onOutsideEvent, true)
  document.removeEventListener('keydown', onDocumentKeydown, true)
}

function onSelect(name: string, meta: { byKeyboard: boolean }) {
  emit('select', name, meta)
  emit('close', { byKeyboard: meta.byKeyboard })
}

function onEscape() {
  document.documentElement.dataset.outlineInput = 'keyboard'
  emit('close', { byKeyboard: true })
}

function onCloseClick(event: MouseEvent) {
  const byKeyboard = event.detail === 0 && keyboardOutlineFocus()
  emit('close', { byKeyboard })
}

watch(
  () => props.open,
  async (open) => {
    if (open) {
      updatePosition()
      attachListeners()
      await nextTick()
      if (!props.open) return
      updatePosition()
      if (props.autoFocusSearch) {
        listRef.value?.focusSearch()
      }
    } else {
      detachListeners()
      listRef.value?.resetSearch()
    }
  },
  { immediate: true },
)

watch(
  () => [props.anchorEl, props.railEl],
  () => {
    if (props.open) updatePosition()
  },
)

onBeforeUnmount(() => {
  detachListeners()
})
</script>

<template>
  <Teleport to="body">
    <div
      v-if="open"
      ref="popoverRef"
      class="co-tag-popover co-focus"
      role="dialog"
      aria-modal="false"
      aria-label="选择标签"
      data-tag-popover
      :style="popoverStyle"
    >
      <header class="co-tag-popover-head">
        <h2>选择标签</h2>
        <button
          type="button"
          class="co-icon co-tag-popover-close"
          data-tag-picker-close
          aria-label="关闭标签选择器"
          @click="onCloseClick"
        >
          <SourceIcon name="docs-close" />
        </button>
      </header>
      <CoTagPickerList
        ref="listRef"
        :tags="tags"
        :selected-tag="selectedTag"
        :enable-keyboard-nav="true"
        @select="onSelect"
        @escape="onEscape"
      />
    </div>
  </Teleport>
</template>
