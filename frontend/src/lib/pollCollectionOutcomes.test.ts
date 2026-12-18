import { afterEach, expect, it, vi } from 'vitest'
import { pollCollectionOutcomes } from './pollCollectionOutcomes'
afterEach(() => vi.useRealTimers())
it('does not access the database status endpoint on overview', async () => {
  vi.useFakeTimers()
  const fetch = vi.fn().mockResolvedValue({ items: {} })
  const stop = pollCollectionOutcomes(false, fetch, vi.fn(), vi.fn())
  await vi.advanceTimersByTimeAsync(30000)
  expect(fetch).not.toHaveBeenCalled()
  stop()
})
it('starts on entering a function page, polls once, and stops on return to overview', async () => {
  vi.useFakeTimers()
  const fetch = vi.fn().mockResolvedValue({ items: {} })
  const onData = vi.fn()
  const stop = pollCollectionOutcomes(true, fetch, onData, vi.fn())
  await vi.advanceTimersByTimeAsync(0)
  expect(fetch).toHaveBeenCalledTimes(1)
  expect(onData).toHaveBeenCalledWith({ items: {} })
  await vi.advanceTimersByTimeAsync(29999)
  expect(fetch).toHaveBeenCalledTimes(1)
  await vi.advanceTimersByTimeAsync(1)
  expect(fetch).toHaveBeenCalledTimes(2)
  stop()
  expect(fetch.mock.calls[1][0].aborted).toBe(true)
  await vi.advanceTimersByTimeAsync(30000)
  expect(fetch).toHaveBeenCalledTimes(2)
})
it('tracks active tasks quickly and slows down once they finish', async () => {
  vi.useFakeTimers()
  const fetch = vi
    .fn()
    .mockResolvedValueOnce({ items: { cache: { running: true } } })
    .mockResolvedValue({ items: { cache: { running: false } } })
  const stop = pollCollectionOutcomes(true, fetch, vi.fn(), vi.fn())
  await vi.advanceTimersByTimeAsync(5000)
  expect(fetch).toHaveBeenCalledTimes(2)
  await vi.advanceTimersByTimeAsync(29999)
  expect(fetch).toHaveBeenCalledTimes(2)
  await vi.advanceTimersByTimeAsync(1)
  expect(fetch).toHaveBeenCalledTimes(3)
  stop()
})
it('aborts an in-flight request and ignores its late result after navigation away', async () => {
  vi.useFakeTimers()
  let resolve!: (value: { items: {} }) => void
  const fetch = vi.fn(
    (_signal: AbortSignal) =>
      new Promise<{ items: {} }>((r) => {
        resolve = r
      }),
  )
  const onData = vi.fn(),
    unavailable = vi.fn()
  const stop = pollCollectionOutcomes(true, fetch, onData, unavailable)
  stop()
  expect(fetch.mock.calls[0][0].aborted).toBe(true)
  resolve({ items: {} })
  await vi.advanceTimersByTimeAsync(30000)
  expect(onData).not.toHaveBeenCalled()
  expect(unavailable).not.toHaveBeenCalled()
  expect(fetch).toHaveBeenCalledTimes(1)
})
it('rechecks each partial ETF run once before resuming idle polling', async () => {
  vi.useFakeTimers()
  const partial = (finished_at: string) => ({
    items: { 'etf-shares': { outcome: 'partial', finished_at } },
  })
  const fetch = vi.fn().mockResolvedValue(partial('first'))
  const stop = pollCollectionOutcomes(true, fetch, vi.fn(), vi.fn())
  await vi.advanceTimersByTimeAsync(5000)
  expect(fetch).toHaveBeenCalledTimes(2)
  await vi.advanceTimersByTimeAsync(29999)
  expect(fetch).toHaveBeenCalledTimes(2)
  fetch.mockResolvedValue(partial('second'))
  await vi.advanceTimersByTimeAsync(5001)
  expect(fetch).toHaveBeenCalledTimes(4)
  stop()
})
