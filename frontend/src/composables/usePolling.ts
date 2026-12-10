import { onMounted, onUnmounted, toValue, watch, type MaybeRefOrGetter } from 'vue'

export interface PollingOptions {
  interval?: number
  immediate?: boolean
  maxBackoffMs?: number
}

/**
 * Visibility-aware, non-overlapping poller with exponential backoff on errors.
 * Automatically pauses when the browser tab is hidden and refreshes immediately on return.
 */
export function usePolling(
  task: () => void | Promise<void>,
  enabled: MaybeRefOrGetter<boolean>,
  options: PollingOptions = {},
) {
  const baseInterval = options.interval ?? 6000
  const maxBackoffMs = options.maxBackoffMs ?? 30_000
  let timer: ReturnType<typeof setTimeout> | null = null
  let inFlight = false
  let errorStreak = 0
  let stopped = false

  function isHidden(): boolean {
    return typeof document !== 'undefined' && document.visibilityState === 'hidden'
  }

  function clearTimer() {
    if (timer) {
      clearTimeout(timer)
      timer = null
    }
  }

  function nextDelayMs(): number {
    if (errorStreak <= 0) return baseInterval
    return Math.min(maxBackoffMs, baseInterval * 2 ** Math.min(errorStreak, 4))
  }

  function scheduleNext() {
    clearTimer()
    if (stopped || !toValue(enabled) || isHidden()) return
    timer = setTimeout(() => void runOnce(), nextDelayMs())
  }

  async function runOnce() {
    if (stopped || inFlight) return
    inFlight = true
    try {
      await task()
      errorStreak = 0
    } catch {
      errorStreak += 1
    } finally {
      inFlight = false
      scheduleNext()
    }
  }

  function stop() {
    clearTimer()
  }

  function sync() {
    clearTimer()
    if (!stopped && toValue(enabled) && !isHidden()) {
      scheduleNext()
    }
  }

  async function refresh() {
    clearTimer()
    await runOnce()
  }

  function handleVisibilityChange() {
    if (stopped) return
    if (isHidden()) {
      clearTimer()
    } else if (toValue(enabled)) {
      void refresh()
    }
  }

  watch(() => toValue(enabled), sync)

  onMounted(async () => {
    stopped = false
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', handleVisibilityChange)
    }
    if (options.immediate !== false) await refresh()
    else sync()
  })

  onUnmounted(() => {
    stopped = true
    clearTimer()
    if (typeof document !== 'undefined') {
      document.removeEventListener('visibilitychange', handleVisibilityChange)
    }
  })

  return { refresh, restart: sync, stop }
}
