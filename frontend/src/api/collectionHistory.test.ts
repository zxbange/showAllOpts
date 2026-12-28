import { afterEach, expect, it, vi } from 'vitest'
import { getCollectionHistory } from './collectionHistory'
vi.mock('./http', () => ({ apiFetch: vi.fn() }))
import { apiFetch } from './http'
afterEach(() => vi.resetAllMocks())
it('requests only five records and bounds an oversized server response', async () => {
  const signal = new AbortController().signal
  vi.mocked(apiFetch).mockResolvedValue(
    new Response(
      JSON.stringify({ items: Array.from({ length: 8 }, (_, i) => ({ run_key: String(i) })) }),
    ),
  )
  expect((await getCollectionHistory('cash-cow-3', signal)).items).toHaveLength(5)
  expect(apiFetch).toHaveBeenCalledWith(
    '/api/v1/collection-outcomes/history?module=cash-cow-3&limit=5',
    { signal, cache: 'no-store' },
  )
})
it('does not convert network or invalid payload failures into empty history', async () => {
  vi.mocked(apiFetch).mockResolvedValue(new Response('{}', { status: 503 }))
  await expect(getCollectionHistory('cash-cow')).rejects.toThrow()
  vi.mocked(apiFetch).mockResolvedValue(new Response('{"items":{}}'))
  await expect(getCollectionHistory('cash-cow')).rejects.toThrow()
})
