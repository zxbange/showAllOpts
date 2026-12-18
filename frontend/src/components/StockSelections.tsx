import { useCallback } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api/research'
import { useResource } from '../hooks/useResource'
import { groups } from '../lib/researchViews'
const states = {
  baseline: '基准',
  retained: '保留',
  entered: '新进',
  exited: '退出',
  absent: '未入选',
  unknown: '暂无归档',
}
type Snapshot = {
  group: string
  day: string | null
  previous_day: string | null
  state: keyof typeof states
  rank: number | null
  previous_rank: number | null
  yield_pct: number | null
  pe: number | null
}
const keys = ['cash-cow', 'cash-cow-3', 'cash-cow-5', 'cash-cow-10', 'dividend-selection']
export function StockSelections({ code }: { code: string }) {
  const loader = useCallback(
    (signal: AbortSignal) => api<Snapshot[]>('stocks/' + encodeURIComponent(code), signal),
    [code],
  )
  const { data, error, loading, reload } = useResource(loader, keys)
  return (
    <section className="panel stock-selections">
      <div className="rs-line">
        <h2>选股记录 · {code}</h2>
        <button className="button" onClick={reload} disabled={loading}>
          {loading ? '读取中…' : error ? '重试名单' : '重新读取名单'}
        </button>
      </div>
      {error && (
        <p role="status">
          {error}
          {data ? ' · 保留上次结果' : ''}
        </p>
      )}
      {data && (
        <>
          <p>按各规则最近两期已发布的名单核对。奶牛股显示期间平均股息率，高股息显示归档股息率。</p>
          <div className="stock-list">
            {data.map((r) => (
              <Link
                key={r.group}
                to={'/research?tab=selection&group=' + r.group + (r.day ? '&day=' + r.day : '')}
              >
                <strong>{groups[r.group]} ↗</strong>
                <span>
                  {states[r.state]}
                  {r.rank != null ? ' · 第 ' + r.rank + ' 名' : ''}
                </span>
                <small>
                  {r.day ?? '未建立基准'}{' '}
                  {r.previous_day &&
                    ' · 上期 ' +
                      r.previous_day +
                      (r.previous_rank != null ? ' 第 ' + r.previous_rank + ' 名' : '')}
                </small>
                {r.rank != null && (
                  <small>
                    股息率 {r.yield_pct == null ? '—' : r.yield_pct.toFixed(2) + '%'} · PE{' '}
                    {r.pe?.toFixed(2) ?? '—'}
                  </small>
                )}
              </Link>
            ))}
          </div>
        </>
      )}
    </section>
  )
}
