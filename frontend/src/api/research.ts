import { apiFetch } from './http'
export async function api<T>(path: string, signal?: AbortSignal, body?: unknown): Promise<T> {
  const response = await apiFetch('/api/v1/research/' + path, {
    signal,
    method: body ? 'PUT' : 'GET',
    headers: { 'Content-Type': 'application/json' },
    body: body ? JSON.stringify(body) : undefined,
  })
  const data = await response.json()
  if (!response.ok)
    throw new Error(typeof data.detail === 'string' ? data.detail : '读取失败，请稍后再试')
  return data
}
