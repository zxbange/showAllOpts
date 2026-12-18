import { ScrollableTableRegion } from '../components/ScrollableTableRegion'
import { PageActionButton } from '../components/PageActionButton'
import { CollectionOutcomeLight } from '../components/CollectionOutcome'
import { PageHeaderActions } from '../components/PageHeaderActions'
import { PageHeader } from '../components/PageHeader'
import { useResource } from '../hooks/useResource'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useDesk } from '../components/Desk'
import { useAuth } from '../components/AccountAccess'
import { api as research } from '../api/research'
import { apiFetch } from '../api/http'
import '../styles/holdings.css'

type Position = { strategy2: string; code: string; name: string; amt: string }
type Event = {
  id: number
  strategy2: string
  code: string
  name: string
  delta: string
  before: string
  after: string
  kind: string
  observed_at: string
}
type CloseValuation = {
  trade_date: string | null
  prices: Record<string, string>
  strategy_totals: Record<string, string | null>
}
type Status = {
  close_valuation?: CloseValuation
  close_check?: {
    status: string
    reason: string | null
    trade_date: string
    checked_at: string
  } | null
  manual?: {
    id: string
    status: string
    error: string | null
    phase?: string
    close_result?: { status: string; reason: string | null; trade_date: string | null }
  }
  enabled: boolean
  configured: boolean
  baseline: boolean
  rows: Position[]
  quote_version?: string
  version: number
  window_open: boolean
  trading_day: boolean | null
  calendar_error: string | null
  error: string | null
  observed_at: string | null
}
type History = { days: string[]; events: Event[]; next_before: number | null }
const names: Record<string, string> = { buy: '买入', add: '加仓', reduce: '减仓', clear: '清仓' }
const today = () =>
  new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Shanghai',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(new Date())
const stamp = (value: string | null) =>
  value
    ? new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })
    : '尚未读取'

function valuationValue<T>(values: Record<string, T> | undefined, key: string): T | undefined {
  return values && Object.hasOwn(values, key) ? values[key] : undefined
}

async function request<T>(path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const response = await apiFetch('/api/v1/personal-holdings' + path, {
    method: body === undefined ? 'GET' : 'POST',
    cache: 'no-store',
    signal,
    headers: { 'Content-Type': 'application/json' },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  })
  const result = await response.json()
  if (response.status === 403 && signal && !signal.aborted)
    window.dispatchEvent(new Event('account-session-expired'))
  if (!response.ok) throw new Error(result.detail || '持仓请求失败，请稍后重试')
  return result
}

export function PersonalHoldingsPage() {
  const { session } = useAuth()
  return session?.user?.role === 'admin' ? (
    <Holdings />
  ) : (
    <section className="empty-state">
      <h1>个人持仓</h1>
      <p>仅管理员可访问</p>
    </section>
  )
}

type Archive = {
  dates: string[]
  items: { day: string; observed_at: string; totals: Record<string, string> }[]
}

function Valuations() {
  const [date, select] = useState('')
  const load = useCallback(
    (signal: AbortSignal) =>
      request<Archive>('/valuations' + (date ? '?day=' + date : ''), undefined, signal),
    [date],
  )
  const { data, error, reload, loading } = useResource(load)
  const [current, previous] = data?.items ?? []
  return (
    <div>
      <p>
        仅保存当日 15 点后已观测且收盘估值完整的策略总额。仓位变化会影响市值，差额不能代表收益。
      </p>
      <label>
        估值日期{' '}
        <select value={date} onChange={(e) => select(e.target.value)}>
          <option value="">最新</option>
          {data?.dates.map((d) => (
            <option key={d}>{d}</option>
          ))}
        </select>
      </label>{' '}
      <button className="button" disabled={loading} onClick={reload}>
        刷新估值历史
      </button>
      <p role="status">
        {error ??
          (loading
            ? '读取中…'
            : current
              ? '持仓观测时间 ' + stamp(current.observed_at)
              : '暂无符合条件的记录')}
      </p>
      {current && (
        <ScrollableTableRegion className="holdings-scroll" label="历史策略市值">
          <table>
            <thead>
              <tr>
                <th>策略</th>
                <th>{current.day}（元）</th>
                <th>{previous?.day ?? '上一记录'}（元）</th>
              </tr>
            </thead>
            <tbody>
              {Array.from(
                new Set([...Object.keys(current.totals), ...Object.keys(previous?.totals ?? {})]),
              ).map((key) => (
                <tr key={key}>
                  <td>{key}</td>
                  <td>{valuationValue(current.totals, key) ?? '—'}</td>
                  <td>{valuationValue(previous?.totals, key) ?? '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </ScrollableTableRegion>
      )}
    </div>
  )
}

type Comparison = {
  version: number
  dates: Record<string, string | null>
  published: string | null
  items: { code: string; name: string; industry: string | null; matched: string[] | null }[]
}
const readComparison = (signal: AbortSignal) => research<Comparison>('overlap', signal)
const selectionNames: Record<string, string> = {
  value: '高股息非银行',
  bank: '高股息银行',
  '3': '奶牛股3年',
  '5': '奶牛股5年',
  '10': '奶牛股10年',
}
function ComparisonTable({ version }: { version: number }) {
  const { data, error, loading, reload } = useResource(readComparison, 'institution-ownership')
  const current = data?.version === version ? data : null
  return (
    <>
      <button className="button" onClick={reload} disabled={loading}>
        刷新对照
      </button>
      <p role="status">
        {error ??
          (loading
            ? '读取中…'
            : !current
              ? '持仓已变化，请刷新对照。'
              : '行业快照 ' + (current.published || '暂无'))}
      </p>
      {current && (
        <>
          <p>
            {Object.entries(current.dates)
              .map(([key, d]) => selectionNames[key] + ' ' + (d ?? '未归档'))
              .join(' · ')}
          </p>
          <ScrollableTableRegion className="holdings-scroll" label="持仓行业与选股对照">
            <table>
              <thead>
                <tr>
                  <th>股票</th>
                  <th>行业</th>
                  <th>命中的已归档名单</th>
                </tr>
              </thead>
              <tbody>
                {current.items.map((row) => (
                  <tr key={row.code}>
                    <td>
                      {row.name} {row.code}
                    </td>
                    <td>{row.industry || '—'}</td>
                    <td>
                      {row.matched
                        ? row.matched.map((key) => selectionNames[key]).join('、') || '—'
                        : '代码无法匹配'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </ScrollableTableRegion>
        </>
      )}
    </>
  )
}

function Holdings() {
  const { prefs, save } = useDesk()
  const [strategyFilter, setStrategy] = useState('')
  const [compare, showComparison] = useState(false)
  const [expanded, expand] = useState(false)
  const [status, setStatus] = useState<Status | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [pollError, setPollError] = useState('')
  const [day, setDay] = useState(today)
  const [history, setHistory] = useState<History>({ days: [], events: [], next_before: null })
  const [historyError, setHistoryError] = useState('')
  const [loadingMore, setLoadingMore] = useState(false)
  const syncId = useRef<string | null>(null)
  const last = useRef<Status | null>(null)
  const generation = useRef(0)
  const mutating = useRef(false)
  const mounted = useRef(true)
  const historyGeneration = useRef(0)
  const groups = useMemo(() => {
    const rows = new Map<string, Position[]>()
    for (const row of status?.rows ?? []) {
      if (!rows.has(row.strategy2)) rows.set(row.strategy2, [])
      rows.get(row.strategy2)!.push(row)
    }
    return [...rows]
  }, [status?.rows])
  useEffect(() => {
    mounted.current = true
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout>
    let reading = false
    async function poll() {
      if (reading || controller.signal.aborted || document.hidden) return
      reading = true
      const token = generation.current
      try {
        if (mutating.current) return
        const prior = last.current
        const suffix = prior?.quote_version
          ? `?version=${prior.version}&quotes=${prior.quote_version}`
          : ''
        const next = await request<Status>('/status' + suffix, undefined, controller.signal)
        if (!controller.signal.aborted && token === generation.current) {
          if (prior && prior.version === next.version && suffix) {
            next.rows ??= prior.rows
            if (prior.quote_version === next.quote_version)
              next.close_valuation ??= prior.close_valuation
          }
          if (!next.rows) {
            last.current = null
            throw new Error('持仓版本已变化，将重新读取。')
          }
          last.current = next
          setPollError('')
          setStatus(next)
        }
      } catch (err) {
        if (!controller.signal.aborted && token === generation.current)
          setPollError((err as Error).message)
      } finally {
        reading = false
        const item = last.current
        const delay =
          !item ||
          !item.quote_version ||
          token !== generation.current ||
          item.manual?.status === 'pending'
            ? 2000
            : item.window_open && item.enabled
              ? 10000
              : 60000
        if (!controller.signal.aborted && !document.hidden) timer = setTimeout(poll, delay)
      }
    }
    function wake() {
      clearTimeout(timer)
      void poll()
    }
    function resumeAfterOperation() {
      // The mutation already returns the full status. Resume on the next tick.
      clearTimeout(timer)
      if (!reading && !document.hidden) timer = setTimeout(poll, 2000)
    }
    document.addEventListener('visibilitychange', wake)
    window.addEventListener('holdings-refresh', resumeAfterOperation)
    void poll()
    return () => {
      document.removeEventListener('visibilitychange', wake)
      window.removeEventListener('holdings-refresh', resumeAfterOperation)
      mounted.current = false
      controller.abort()
      clearTimeout(timer)
    }
  }, [])
  useEffect(() => {
    const controller = new AbortController()
    const token = ++historyGeneration.current
    setHistory({ days: [], events: [], next_before: null })
    setHistoryError('')
    request<History>('/history?day=' + day, undefined, controller.signal)
      .then((value) => {
        if (!controller.signal.aborted && token === historyGeneration.current) setHistory(value)
      })
      .catch((err) => {
        if (!controller.signal.aborted) setHistoryError(err.message)
      })
    return () => controller.abort()
  }, [day, status?.version])
  async function operate(action: 'start' | 'stop' | 'sync') {
    if (mutating.current) return
    mutating.current = true
    setBusy(true)
    setError('')
    generation.current++
    try {
      if (action === 'sync' && !syncId.current) syncId.current = crypto.randomUUID()
      const result = await request<Status>(
        '/' + action,
        action === 'sync' ? { request_id: syncId.current } : {},
      )
      if (action === 'sync') syncId.current = null
      if (mounted.current) {
        last.current = result
        setStatus(result)
      }
    } catch (err) {
      if (mounted.current) {
        setError((err as Error).message)
      }
    } finally {
      generation.current++
      mutating.current = false
      if (mounted.current) window.dispatchEvent(new window.Event('holdings-refresh'))
      if (mounted.current) setBusy(false)
    }
  }
  async function more() {
    if (loadingMore || !history.next_before) return
    const token = historyGeneration.current
    setLoadingMore(true)
    try {
      const result = await request<History>(`/history?day=${day}&before=${history.next_before}`)
      if (mounted.current && token === historyGeneration.current)
        setHistory((old) => ({ ...result, events: [...old.events, ...result.events] }))
    } catch (err) {
      if (mounted.current && token === historyGeneration.current)
        setHistoryError((err as Error).message)
    } finally {
      if (mounted.current) setLoadingMore(false)
    }
  }
  const overlap = useMemo(() => {
    const counts = new Map<string, number>()
    for (const [, rows] of groups)
      for (const row of rows) counts.set(row.code, (counts.get(row.code) ?? 0) + 1)
    return counts
  }, [groups])
  const close = status?.close_valuation
  return (
    <div className="holdings-page">
      <PageHeader>
        <div>
          <h1 aria-label="个人持仓">
            个人持仓
            <CollectionOutcomeLight moduleKey="personal-holdings" />
          </h1>
        </div>
        <span className="holdings-status">
          {!status
            ? '加载中'
            : !status.enabled
              ? '监控已停止'
              : status.calendar_error
                ? '日历待更新'
                : status.window_open
                  ? '监控中'
                  : '等待交易时段'}
        </span>
      </PageHeader>
      <div className="tool-row">
        <button aria-pressed={prefs.mask} onClick={() => save({ mask: !prefs.mask })}>
          {prefs.mask ? '显示持仓' : '隐藏持仓'}
        </button>
        {!prefs.mask && groups.length > 1 && (
          <select
            aria-label="按策略筛选当前持仓"
            value={strategyFilter}
            onChange={(e) => setStrategy(e.target.value)}
          >
            <option value="">全部策略</option>
            {groups.map(([s]) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        )}
      </div>
      {prefs.mask ? (
        <p className="holdings-card">已隐藏持仓明细、历史市值和仓位变动。</p>
      ) : (
        <>
          <section aria-label="当前持仓">
            <div className="holdings-section-title">
              <h2>当前持仓</h2>
              <span>
                {groups.length} 个策略 · {status?.rows.length ?? 0} 项持仓
              </span>
            </div>
            {!status?.baseline ? (
              <p className="holdings-card">等待首次完整持仓快照。</p>
            ) : groups.length === 0 ? (
              <p className="holdings-card">当前无持仓（最近一次完整查询为空）。</p>
            ) : (
              <>
                <p className="holdings-valuation-date">
                  {close?.trade_date ? (
                    <>
                      收盘价日期：<time dateTime={close.trade_date}>{close.trade_date}</time>
                    </>
                  ) : (
                    '收盘价暂不可用'
                  )}
                </p>
                <div className="holdings-groups">
                  {groups
                    .filter(
                      ([s]) =>
                        !strategyFilter ||
                        strategyFilter === s ||
                        !groups.some(([name]) => name === strategyFilter),
                    )
                    .map(([strategy, rows]) => {
                      const total = valuationValue(close?.strategy_totals, strategy)
                      return (
                        <article className="holdings-card" key={strategy}>
                          <header>
                            <h3 className="holdings-strategy-heading">
                              <span>{strategy}</span>
                              <small className="holdings-valuation-total">
                                {total == null ? '待定（收盘价缺失）' : `总市值 ${total} 元`}
                              </small>
                            </h3>
                            <span>{rows.length} 只</span>
                          </header>
                          <ScrollableTableRegion
                            className="holdings-scroll"
                            label="持仓表格，可横向滚动"
                          >
                            <table>
                              <thead>
                                <tr>
                                  <th>股票</th>
                                  <th>代码</th>
                                  <th>股数</th>
                                  <th scope="col" className="holdings-close-price">
                                    收盘价
                                  </th>
                                  <th>策略内占比</th>
                                  <th>持有策略数</th>
                                </tr>
                              </thead>
                              <tbody>
                                {rows.map((row) => (
                                  <tr key={row.code}>
                                    <td>{row.name}</td>
                                    <td>{row.code}</td>
                                    <td>{row.amt}</td>
                                    <td className="holdings-close-price">
                                      {valuationValue(close?.prices, row.code) ?? '—'}
                                    </td>
                                    <td>
                                      {Number(total) > 0 &&
                                      valuationValue(close?.prices, row.code) != null
                                        ? (
                                            (Number(row.amt) *
                                              Number(valuationValue(close?.prices, row.code)) *
                                              100) /
                                            Number(total)
                                          ).toFixed(2) + '%'
                                        : '—'}
                                    </td>
                                    <td>{overlap.get(row.code)}</td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </ScrollableTableRegion>
                        </article>
                      )
                    })}
                </div>
              </>
            )}
          </section>
          <details className="holdings-card" onToggle={(e) => showComparison(e.currentTarget.open)}>
            <summary>持仓行业与选股对照</summary>
            {compare && status && <ComparisonTable key={status.version} version={status.version} />}
          </details>
          <details className="holdings-card" onToggle={(e) => expand(e.currentTarget.open)}>
            <summary>历史策略市值</summary>
            {expanded && <Valuations key={status?.version} />}
          </details>
          <section className="holdings-card holdings-history" aria-label="仓位变动">
            <div className="holdings-section-title">
              <h2>仓位变动</h2>
              <label>
                历史日期{' '}
                <select
                  aria-label="历史日期"
                  value={history.days.includes(day) ? day : ''}
                  disabled={!history.days.length}
                  onChange={(event) => {
                    if (event.target.value) setDay(event.target.value)
                  }}
                >
                  <option value="">
                    {history.days.length ? '选择已有记录的日期' : '暂无历史记录'}
                  </option>
                  {history.days.map((value) => (
                    <option key={value}>{value}</option>
                  ))}
                </select>
              </label>
            </div>
            {historyError && (
              <p role="alert" className="holdings-error">
                {historyError}
              </p>
            )}
            <h3 className="holdings-day">
              {day} <small>北京时间</small>
            </h3>
            {!history.events.length ? (
              <p className="holdings-empty">当天暂无仓位变动记录。</p>
            ) : (
              <ScrollableTableRegion
                className="holdings-scroll holdings-history-scroll"
                label="仓位变动表，可上下左右滚动"
              >
                <table>
                  <thead>
                    <tr>
                      <th>检测时间</th>
                      <th>策略</th>
                      <th>股票</th>
                      <th>代码</th>
                      <th>变动</th>
                      <th>股数变化</th>
                      <th>变化后</th>
                    </tr>
                  </thead>
                  <tbody>
                    {history.events.map((event) => (
                      <tr key={event.id}>
                        <td title={stamp(event.observed_at)}>
                          {new Date(event.observed_at).toLocaleTimeString('zh-CN', {
                            timeZone: 'Asia/Shanghai',
                            hour12: false,
                          })}
                        </td>
                        <td>{event.strategy2}</td>
                        <td>{event.name}</td>
                        <td>{event.code}</td>
                        <td>
                          <span className={'holdings-event ' + event.kind}>
                            {names[event.kind]}
                          </span>
                        </td>
                        <td>{event.delta.startsWith('-') ? event.delta : '+' + event.delta}</td>
                        <td>{event.after}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </ScrollableTableRegion>
            )}
            {history.next_before && (
              <button className="button" disabled={loadingMore} onClick={() => void more()}>
                加载更多
              </button>
            )}
          </section>
        </>
      )}
      <section className="holdings-toolbar">
        <div>
          <small>最近成功读取：{stamp(status?.observed_at ?? null)}</small>
          {status?.close_check?.trade_date === today() &&
            ['unavailable', 'skipped', 'partial', 'cancelled'].includes(
              status.close_check.status,
            ) && (
              <small>
                收盘价：{status.close_check.reason ?? '等待更新'}（{status.close_check.trade_date}）
              </small>
            )}
        </div>
        <div className="holdings-actions">
          <PageHeaderActions>
            <PageActionButton
              disabled={busy || !status?.configured || status?.manual?.status === 'pending'}
              onClick={() => void operate('sync')}
            >
              {status?.manual?.status === 'pending' ? '采集中…' : '更新数据'}
            </PageActionButton>
          </PageHeaderActions>
          <button
            className="button button-primary"
            disabled={busy || !status?.configured}
            onClick={() => void operate(status?.enabled ? 'stop' : 'start')}
          >
            {status?.enabled ? '停止监控' : '开始监控'}
          </button>
        </div>
        <span role="status">
          {status?.manual?.status === 'completed'
            ? status.manual.close_result && status.manual.close_result.status !== 'complete'
              ? '持仓已更新；收盘价：' + (status.manual.close_result.reason ?? '尚未完整更新')
              : '采集完成'
            : status?.manual?.status === 'cancelled'
              ? status.manual.error
              : ''}
        </span>
      </section>
      {(error || pollError || status?.error || status?.calendar_error) && (
        <p className="holdings-error" role="alert">
          {error || pollError || status?.calendar_error || status?.error}
        </p>
      )}
    </div>
  )
}
