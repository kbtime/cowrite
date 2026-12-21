/** Keep pointer clicks quiet while preserving native keyboard Tab navigation. */
if (typeof document !== 'undefined') {
  document.addEventListener(
    'pointerdown',
    () => {
      document.documentElement.dataset.outlineInput = 'pointer'
    },
    { capture: true, passive: true },
  )
  document.addEventListener(
    'keydown',
    (event) => {
      if (event.key === 'Tab' || event.key === 'Escape') {
        document.documentElement.dataset.outlineInput = 'keyboard'
      }
    },
    true,
  )
}

export function keyboardOutlineFocus(): boolean {
  return document.documentElement.dataset.outlineInput !== 'pointer'
}
