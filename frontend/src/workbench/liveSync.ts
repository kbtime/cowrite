import {ApiError} from '../api'

export type LivePollerState = 'idle' | 'checking' | 'error' | 'offline'

export type LivePollerOptions = {
  intervalMs: number
  backoffMs?: number
  poll: (signal: AbortSignal, meta: {manual: boolean}) => Promise<void>
  shouldPoll?: () => boolean
  onStateChange?: (state: LivePollerState) => void
}

export type LivePoller = {
  start: () => void
  stop: () => void
  triggerNow: () => void
  refreshNow: () => Promise<boolean>
}

function isVisible(): boolean {
  if (typeof document === 'undefined') return true
  return document.visibilityState === 'visible'
}

function isOnline(): boolean {
  if (typeof navigator === 'undefined') return true
  return navigator.onLine !== false
}

function isAbortError(error: unknown): boolean {
  return (
    (error instanceof DOMException && error.name === 'AbortError') ||
    (error instanceof Error && error.name === 'AbortError')
  )
}

export function createLivePoller(options: LivePollerOptions): LivePoller {
  const intervalMs = options.intervalMs
  const backoffMs = options.backoffMs ?? 10000
  let active = false
  let stopped = false
  let inFlight = false
  let inFlightManual = false
  let pendingImmediate = false
  let pendingManual = false
  let currentDelay = intervalMs
  let timer: ReturnType<typeof setTimeout> | undefined
  let controller: AbortController | undefined
  let activeManualPromise: Promise<boolean> | null = null
  let queuedManualPromise: Promise<boolean> | null = null
  let resolveQueuedManual: ((ran: boolean) => void) | null = null

  const emitState = (state: LivePollerState) => {
    options.onStateChange?.(state)
  }

  const settleQueuedManual = (ran: boolean) => {
    const resolve = resolveQueuedManual
    resolveQueuedManual = null
    queuedManualPromise = null
    pendingManual = false
    resolve?.(ran)
  }

  const clearTimer = () => {
    if (timer !== undefined) {
      clearTimeout(timer)
      timer = undefined
    }
  }

  const abortInFlight = () => {
    if (controller) {
      controller.abort()
      controller = undefined
    }
  }

  const canRun = () => {
    if (!active || stopped) return false
    if (!isVisible() || !isOnline()) return false
    return true
  }

  const schedule = (delayMs: number) => {
    clearTimer()
    if (!canRun()) return
    timer = setTimeout(() => {
      timer = undefined
      void runOnce(false)
    }, delayMs)
  }

  const runOnce = async (manual: boolean): Promise<boolean> => {
    if (stopped) return false
    if (!isOnline()) {
      emitState('offline')
      return false
    }
    if (!manual && !canRun()) return false
    if (manual && !active) return false
    if (inFlight) {
      if (manual) {
        if (inFlightManual && activeManualPromise) return activeManualPromise
        pendingManual = true
        if (!queuedManualPromise) {
          queuedManualPromise = new Promise<boolean>((resolve) => {
            resolveQueuedManual = resolve
          })
        }
        return queuedManualPromise
      }
      pendingImmediate = true
      return false
    }
    if (options.shouldPoll && !options.shouldPoll()) {
      if (canRun()) schedule(intervalMs)
      return false
    }
    inFlight = true
    inFlightManual = manual
    emitState('checking')
    const reqController = new AbortController()
    controller = reqController
    let nextDelay = currentDelay
    let completed = false
    let hadError = false
    let halted = false
    try {
      await options.poll(reqController.signal, {manual})
      if (!reqController.signal.aborted) {
        currentDelay = intervalMs
        nextDelay = intervalMs
        completed = true
      }
    } catch (error) {
      if (!reqController.signal.aborted && !isAbortError(error)) {
        hadError = true
        if (error instanceof ApiError && (error.status === 401 || error.status === 403)) {
          halted = true
          stop()
          return false
        }
        currentDelay = backoffMs
        nextDelay = backoffMs
      }
    } finally {
      if (controller === reqController) controller = undefined
      inFlight = false
      inFlightManual = false
      if (!halted && !stopped) {
        if (!isOnline()) emitState('offline')
        else if (hadError) emitState('error')
        else if (completed) emitState('idle')
      }
    }
    if (stopped) {
      settleQueuedManual(false)
      return completed
    }
    if (!isOnline()) {
      settleQueuedManual(false)
      return completed
    }
    if (pendingManual) {
      pendingImmediate = false
      const resolveNext = resolveQueuedManual
      resolveQueuedManual = null
      queuedManualPromise = null
      pendingManual = false
      const ran = await runOnce(true)
      resolveNext?.(ran)
      return completed
    }
    if (!canRun()) return completed
    if (pendingImmediate) {
      pendingImmediate = false
      void runOnce(false)
      return completed
    }
    schedule(nextDelay)
    return completed
  }

  const onVisibilityChange = () => {
    if (!active || stopped) return
    if (!isVisible()) {
      pendingImmediate = false
      clearTimer()
      abortInFlight()
      settleQueuedManual(false)
      return
    }
    if (isOnline()) {
      clearTimer()
      void runOnce(false)
    } else {
      emitState('offline')
    }
  }

  const onOnline = () => {
    if (!active || stopped) return
    if (isVisible()) {
      clearTimer()
      void runOnce(false)
    }
  }

  const onOffline = () => {
    if (!active || stopped) return
    pendingImmediate = false
    clearTimer()
    abortInFlight()
    settleQueuedManual(false)
    emitState('offline')
  }

  const attachListeners = () => {
    if (typeof document !== 'undefined') document.addEventListener('visibilitychange', onVisibilityChange)
    if (typeof window !== 'undefined') {
      window.addEventListener('online', onOnline)
      window.addEventListener('offline', onOffline)
    }
  }

  const detachListeners = () => {
    if (typeof document !== 'undefined') document.removeEventListener('visibilitychange', onVisibilityChange)
    if (typeof window !== 'undefined') {
      window.removeEventListener('online', onOnline)
      window.removeEventListener('offline', onOffline)
    }
  }

  function start() {
    if (active || stopped) return
    active = true
    attachListeners()
    if (!isOnline()) {
      emitState('offline')
      return
    }
    schedule(intervalMs)
  }

  function stop() {
    if (stopped && !active) return
    active = false
    stopped = true
    pendingImmediate = false
    clearTimer()
    abortInFlight()
    settleQueuedManual(false)
    detachListeners()
  }

  function triggerNow() {
    if (!canRun()) return
    clearTimer()
    void runOnce(false)
  }

  function refreshNow(): Promise<boolean> {
    if (stopped || !active) return Promise.resolve(false)
    if (!isOnline()) {
      emitState('offline')
      return Promise.resolve(false)
    }
    clearTimer()
    if (inFlight) return runOnce(true)
    const promise = runOnce(true)
    activeManualPromise = promise
    promise.finally(() => {
      if (activeManualPromise === promise) activeManualPromise = null
    })
    return promise
  }

  return {start, stop, triggerNow, refreshNow}
}
