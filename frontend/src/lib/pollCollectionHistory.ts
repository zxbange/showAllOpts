import type { CollectionHistoryResponse } from '../api/collectionHistory'

/** Cancel both the old module request and its retry loop before changing tabs. */
export function pollCollectionHistory(
  moduleKey: string,
  fetchHistory: (key: string, signal: AbortSignal) => Promise<CollectionHistoryResponse>,
  onData: (data: CollectionHistoryResponse) => void,
  onUnavailable: () => void,
) {
  let stopped = false
  let request: AbortController | undefined
  let next: ReturnType<typeof setTimeout> | undefined
  let timeout: ReturnType<typeof setTimeout> | undefined
  async function poll() {
    let delay = 15000
    request = new AbortController()
    const current = request
    timeout = setTimeout(() => current.abort(), 10000)
    try {
      const result = await fetchHistory(moduleKey, current.signal)
      delay = 60000
      if (!stopped) onData(result)
    } catch {
      if (!stopped) onUnavailable()
    } finally {
      clearTimeout(timeout)
      timeout = undefined
      if (!stopped && (typeof document === 'undefined' || !document.hidden))
        next = setTimeout(poll, delay)
    }
  }
  function visibility() {
    clearTimeout(next)
    if (!document.hidden && !timeout) void poll()
  }
  if (typeof document !== 'undefined') document.addEventListener('visibilitychange', visibility)
  if (typeof document === 'undefined' || !document.hidden) void poll()
  return () => {
    if (typeof document !== 'undefined')
      document.removeEventListener('visibilitychange', visibility)
    stopped = true
    request?.abort()
    clearTimeout(next)
    clearTimeout(timeout)
  }
}
