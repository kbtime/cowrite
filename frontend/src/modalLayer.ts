import { nextTick, onMounted, onUnmounted, watch } from 'vue'

const layers: { root: () => HTMLElement | null; inert?: boolean }[] = []

function positionInertLayers() {
  layers.forEach((layer, index) => {
    const root = layer.root()
    if (root) root.inert = index < layers.length - 1 || Boolean(layer.inert)
  })
}

function positionLayers() {
  layers.forEach((layer, index) => {
    const root = layer.root()
    const element = root?.closest<HTMLElement>('.co-modal-backdrop,.cw-modal-backdrop')
    if (element) element.style.zIndex = String(110 + index * 20)
  })
}

let previousOverflow = ''
let previousInert = false
const selector =
  'a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])'

export function useModalLayer(
  root: () => HTMLElement | null,
  close: () => void,
  enabled: () => boolean,
  restore = true,
) {
  const layer = { root, inert: false }
  let trigger: HTMLElement | null = null
  let mounted = false
  let active = false

  function key(event: KeyboardEvent) {
    if (layers.at(-1) !== layer) return
    if (event.key === 'Escape') {
      event.preventDefault()
      event.stopImmediatePropagation()
      close()
      return
    }
    if (event.key !== 'Tab') return
    event.stopImmediatePropagation()
    const nodes = Array.from(root()?.querySelectorAll<HTMLElement>(selector) ?? []).filter(
      (node) =>
        !node.closest('[hidden],[inert]') &&
        getComputedStyle(node).display !== 'none' &&
        getComputedStyle(node).visibility !== 'hidden',
    )
    const first = nodes[0]
    const last = nodes.at(-1)
    if (!nodes.length) {
      event.preventDefault()
      root()?.focus()
      return
    }
    if (
      !root()?.contains(document.activeElement) ||
      (event.shiftKey ? document.activeElement === first : document.activeElement === last)
    ) {
      event.preventDefault()
      ;(event.shiftKey ? last : first)?.focus()
    }
  }

  async function activate() {
    if (active || !mounted || !enabled()) return
    active = true
    trigger = document.activeElement instanceof HTMLElement ? document.activeElement : null
    if (!layers.length) {
      previousOverflow = document.body.style.overflow
      previousInert = Boolean(document.getElementById('app')?.inert)
      document.body.style.overflow = 'hidden'
      const app = document.getElementById('app')
      if (app) app.inert = true
    }
    layers.push(layer)
    layer.inert = Boolean(root()?.inert)
    positionInertLayers()
    positionLayers()
    document.addEventListener('keydown', key, true)
    await nextTick()
    if (active && layers.at(-1) === layer && document.documentElement.dataset.outlineInput !== 'pointer') {
      root()?.querySelector<HTMLElement>('[data-modal-close],button,[tabindex="-1"]')?.focus({ preventScroll: true })
    }
  }

  function release() {
    if (!active) return
    active = false
    document.removeEventListener('keydown', key, true)
    const index = layers.indexOf(layer)
    if (index >= 0) layers.splice(index, 1)
    const element = root()
    if (element) element.inert = Boolean(layer.inert)
    positionInertLayers()
    positionLayers()
    if (!layers.length) {
      document.body.style.overflow = previousOverflow
      const app = document.getElementById('app')
      if (app) app.inert = previousInert
    }
    if (restore && trigger?.isConnected && document.documentElement.dataset.outlineInput !== 'pointer') {
      trigger.focus({ preventScroll: true })
    }
    trigger = null
  }

  watch(
    enabled,
    (open) => {
      if (open) void activate()
      else release()
    },
    { flush: 'post' },
  )
  onMounted(() => {
    mounted = true
    void activate()
  })
  onUnmounted(() => {
    mounted = false
    release()
  })
  return {
    isTop: () => active && layers.at(-1) === layer,
    setTrigger: (element: HTMLElement | null) => {
      if (element) trigger = element
    },
  }
}
