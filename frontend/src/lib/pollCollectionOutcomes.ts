import type { CollectionOutcomes } from '../api/collectionOutcomes'

/** One lifecycle per enabled function-page visit; overview never starts a request. */
export function pollCollectionOutcomes(
  enabled: boolean,
  fetchOutcomes: (signal: AbortSignal) => Promise<CollectionOutcomes>,
  onData: (data: CollectionOutcomes) => void,
  onUnavailable: () => void,
) {
  if (!enabled) return () => {}
  let stopped = false
  let request: AbortController | undefined
  let timer: ReturnType<typeof setTimeout> | undefined
  let timeout: ReturnType<typeof setTimeout> | undefined
  let lastPartial: string | null | undefined
  async function poll() {
    let delay = 5000
    request = new AbortController()
    const current = request
    timeout = setTimeout(() => current.abort(), 10000)
    try {
      const next = await fetchOutcomes(current.signal)
      // Check once for a late ETF cache publication without polling a stalled run forever.
      const etf = next.items['etf-shares']
      const partial = etf?.outcome === 'partial' ? etf.finished_at : undefined
      const awaitingPublication = partial !== undefined && partial !== lastPartial
      lastPartial = partial
      if (!awaitingPublication && !Object.values(next.items).some((item) => item?.running))
        delay = 30000
      if (!stopped) onData(next)
    } catch {
      if (!stopped) onUnavailable()
    } finally {
      clearTimeout(timeout)
      timeout = undefined
      if (!stopped && (typeof document === 'undefined' || !document.hidden))
        timer = setTimeout(poll, delay)
    }
  }
  function visibility() {
    clearTimeout(timer)
    if (!document.hidden && !timeout) void poll()
  }
  if (typeof document !== 'undefined') document.addEventListener('visibilitychange', visibility)
  if (typeof document === 'undefined' || !document.hidden) void poll()
  return () => {
    if (typeof document !== 'undefined')
      document.removeEventListener('visibilitychange', visibility)
    stopped = true
    request?.abort()
    clearTimeout(timer)
    clearTimeout(timeout)
  }
}
