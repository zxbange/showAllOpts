import { StockSelections } from '../components/StockSelections'
import { useVisitFilter, ReturnLink } from '../hooks/visit'
import { ModuleSwitch } from '../components/ModuleSwitch'
import { PageHeader } from '../components/PageHeader'
import { useCallback, useEffect, useRef, useState } from 'react'
import { useSearchParams, useLocation } from 'react-router-dom'
import { Search, Users, RefreshCw } from 'lucide-react'
import { getOwnership, searchOwnership, getSocialEntries } from '../api/client'
import { useResource } from '../hooks/useResource'
import { LoadingState, ErrorState, EmptyState } from '../components/States'
import { OwnershipChart } from '../components/OwnershipChart'
import type { SocialMode } from '../types/ownership'
import '../styles/ownership.css'

const socialModes: Record<SocialMode, { label: string; description: string }> = {
  first: {
    label: '股票首次出现社保持仓',
    description:
      '上季无社保组合，本季有新进社保组合。比较相邻两季完整的十大流通股东名单，按新进组合合计持股数降序；“首次”不代表历史首次买入。',
  },
  combination: {
    label: '新增社保组合',
    description:
      '本季出现上季名单中没有的社保组合，允许原有社保继续持有。比较相邻两季完整的十大流通股东名单，按新进组合合计持股数降序；名单新进不代表首次买入。',
  },
  increase: {
    label: '社保组合加仓',
    description:
      '本季十大流通股东中全部社保组合的持股总数高于上季即入选（含上季为零）。两季名单与持股数须完整，按增加股数降序；送转股和名单变动也可能导致增加。',
  },
}

const categories = [
  ['public_fund', '公募基金'],
  ['qfii', 'QFII'],
  ['social', '社保基金'],
  ['broker', '券商'],
  ['insurance', '保险'],
  ['trust', '信托'],
  ['private', '私募基金'],
]
const num = (value: number | null | undefined, digits = 0) =>
  value == null ? '—' : value.toLocaleString('zh-CN', { maximumFractionDigits: digits })

function StockView({
  code,
  onDataTime,
}: {
  code: string
  onDataTime: (value: string | null) => void
}) {
  const loader = useCallback((signal: AbortSignal) => getOwnership(code, signal), [code])
  const { data, error, loading, reload } = useResource(loader, 'institution-ownership')
  useEffect(() => {
    onDataTime(!loading && !error ? (data?.updated_at ?? null) : null)
  }, [data, loading, error, onDataTime])
  if (loading) return <LoadingState />
  if (error) return <ErrorState message={error} retry={reload} />
  if (!data) return null
  const latest = data.holders.at(-1)
  return (
    <>
      <div className="ownership-stock-heading">
        <div>
          <h2>
            {data.stock.name} <small>{data.stock.code}</small>
          </h2>
          <p>
            {data.stock.industry || '行业暂无'} · 最新已采集报告期{' '}
            {data.reports.at(-1)?.date || '暂无'}
          </p>
        </div>
        <button className="button button-quiet" onClick={reload}>
          <RefreshCw size={16} />
          刷新
        </button>
      </div>
      <section className="ownership-panel">
        <h3>股东户数</h3>
        <div className="ownership-metrics">
          <div>
            <span>最新 A 股股东户数</span>
            <strong>
              {num(latest?.payload.a_share_holders)} <small>户</small>
            </strong>
          </div>
          <div>
            <span>较上次增减</span>
            <strong>
              {num(data.holder_change)} <small>户</small>
            </strong>
          </div>
          <div>
            <span>较上次变化</span>
            <strong>
              {num(data.holder_change_pct, 2)} <small>%</small>
            </strong>
          </div>
          <div>
            <span>统计截止 / 披露日期</span>
            <strong className="ownership-date">
              {latest?.date || '暂无'}
              <small>{latest?.pub_date || '披露日期未知'}</small>
            </strong>
          </div>
        </div>
        {data.holders.length ? (
          <OwnershipChart
            dates={data.holders.map((p) => p.date)}
            values={data.holders.map((p) => p.payload.a_share_holders)}
            title="A股股东户数历史"
            metric="holders"
          />
        ) : (
          <p>暂无股东户数记录。</p>
        )}
        <p className="ownership-note">A 股户数与上一条记录比较，缺失不以总户数代替。</p>
      </section>
      <div className="ownership-grid">
        {categories.map(([key, label]) => {
          const available = data.reports.some((p) => p.payload.categories[key] != null)
          const incomplete = data.reports.some(({ payload }) => {
            const holding = payload.categories[key]
            if (holding) return holding.complete === false
            if (
              !payload.classification_version ||
              !payload.float_members?.length ||
              key === 'public_fund'
            ) {
              return false
            }
            return (key === 'social' ? payload.social_complete : payload.float_complete) === false
          })
          return (
            <section className="ownership-panel" key={key}>
              <h3>
                {label}
                <small>{key === 'public_fund' ? '基金披露持仓' : '十大流通股东披露持仓'}</small>
              </h3>
              {available ? (
                <OwnershipChart
                  dates={data.reports.map((p) => p.date)}
                  values={data.reports.map((p) => {
                    const holding = p.payload.categories[key]
                    const v = key === 'public_fund' ? holding?.market_value : holding?.shares
                    return v == null ? null : v / (key === 'public_fund' ? 1e8 : 1e4)
                  })}
                  counts={data.reports.map((p) => p.payload.categories[key]?.holder_count ?? null)}
                  title={
                    label +
                    (key === 'public_fund' ? '持仓市值趋势（亿元）' : '持股数量趋势（万股）')
                  }
                  metric={key === 'public_fund' ? 'market_value' : 'shares'}
                />
              ) : (
                <p className="ownership-missing">暂无披露记录，不代表持仓为零。</p>
              )}
              {incomplete && <p className="ownership-note">分类信息不完整，仅统计已识别持仓。</p>}
            </section>
          )
        })}
      </div>
      {!data.reports.length && <p>暂无持仓报告，请先采集并同步。</p>}
    </>
  )
}

function SocialView({
  onSelect,
  onDataTime,
}: {
  onSelect: (code: string) => void
  onDataTime: (value: string | null) => void
}) {
  const [period, setPeriod] = useVisitFilter('report')
  const [rawMode, setMode] = useVisitFilter('report-mode', 'first')
  const mode: SocialMode = Object.hasOwn(socialModes, rawMode) ? (rawMode as SocialMode) : 'first'
  const [query, setQuery] = useVisitFilter('report-filter')
  // Keep only report metadata while loading; never reuse another mode's result rows.
  const [reportOptions, setReportOptions] = useState({ period: '', periods: [] as string[] })
  const resultsRef = useRef<HTMLDivElement>(null)
  const loader = useCallback(
    (signal: AbortSignal) => getSocialEntries(period, mode, signal),
    [period, mode],
  )
  const { data, error, loading, reload } = useResource(loader, 'institution-ownership')
  useEffect(() => {
    onDataTime(!loading && !error ? (data?.updated_at ?? null) : null)
  }, [data, loading, error, onDataTime])
  useEffect(() => {
    if (data) setReportOptions({ period: data.period, periods: data.periods })
  }, [data])
  useEffect(() => {
    if (resultsRef.current) resultsRef.current.scrollTop = 0
  }, [period, mode, query])
  const periods = data?.periods ?? reportOptions.periods
  const selectedPeriod = period || data?.period || reportOptions.period
  const items = data?.items.filter((r) => r.code.includes(query) || r.name.includes(query)) || []
  const columns =
    mode === 'increase'
      ? [
          { label: '股票 / 行业', width: '20%' },
          { label: '上季度合计（万股）', width: '15%' },
          { label: '本季度合计（万股）', width: '15%' },
          { label: '增加股数（万股）', width: '14%' },
          { label: '增幅', width: '10%' },
          { label: '本季度披露持股比例', width: '16%' },
          { label: '披露日期', width: '10%' },
        ]
      : [
          { label: '股票 / 行业', width: '20%' },
          { label: '新进社保组合', width: '36%' },
          { label: '合计持股数（万股）', width: '17%' },
          { label: '披露持股比例', width: '14%' },
          { label: '披露日期', width: '13%' },
        ]
  const counts = [
    { label: '已采集', value: data?.collected_count },
    { label: '可比较', value: data?.comparable_count },
    { label: '无法判定', value: data?.unknown_count },
    { label: '当前匹配', value: data ? items.length : undefined },
  ]
  return (
    <>
      <p
        className="ownership-summary ownership-social-summary"
        aria-live="polite"
        aria-busy={loading}
      >
        {counts.map(({ label, value }) => (
          <span className="ownership-summary-item" key={label}>
            {label} <span className="ownership-summary-value">{value ?? '—'}</span> 只
          </span>
        ))}
      </p>
      <section className="ownership-panel ownership-social-panel">
        <div className="ownership-controls">
          <label>
            报告期{' '}
            <select
              aria-label="社保报告期"
              value={selectedPeriod}
              disabled={!periods.length}
              onChange={(e) => setPeriod(e.target.value)}
            >
              {!periods.includes(selectedPeriod) && (
                <option value={selectedPeriod}>
                  {selectedPeriod || (loading ? '最新报告期' : '暂无报告期')}
                </option>
              )}
              {periods.map((p) => (
                <option key={p}>{p}</option>
              ))}
            </select>
          </label>
          <label>
            筛选口径{' '}
            <select
              aria-label="社保筛选口径"
              value={mode}
              onChange={(e) => setMode(e.target.value as SocialMode)}
            >
              {Object.entries(socialModes).map(([value, option]) => (
                <option key={value} value={value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
          <input
            aria-label="筛选社保股票"
            placeholder="代码或股票名称"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <button className="button button-quiet" onClick={reload} disabled={loading}>
            刷新
          </button>
        </div>
        <div className="ownership-rules">
          {Object.entries(socialModes).map(([value, option]) => (
            <p
              key={value}
              className={
                'ownership-note ' + (mode === value ? 'ownership-rule' : 'ownership-rule-reserve')
              }
              aria-hidden={mode !== value}
            >
              {option.description} 比例沿用源表披露口径。
            </p>
          ))}
        </div>
        {loading && (
          <span className="sr-only" role="status" aria-label="正在加载数据">
            正在加载数据…
          </span>
        )}
        <div
          className="ownership-table-wrap ownership-social-results"
          ref={resultsRef}
          aria-busy={loading}
          role="region"
          aria-label="社保筛选结果"
          tabIndex={0}
        >
          <table className="ownership-table ownership-social-table">
            <colgroup>
              {columns.map((column) => (
                <col key={column.label} style={{ width: column.width }} />
              ))}
            </colgroup>
            <thead>
              <tr>
                {columns.map((column) => (
                  <th key={column.label} scope="col">
                    {column.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {loading
                ? Array.from({ length: 8 }, (_, row) => (
                    <tr key={row} className="ownership-loading-row" aria-hidden="true">
                      {columns.map((column, index) => (
                        <td key={column.label}>
                          <span className="skeleton ownership-cell-placeholder" />
                          {index === 0 && (
                            <span className="skeleton ownership-cell-placeholder ownership-cell-secondary" />
                          )}
                        </td>
                      ))}
                    </tr>
                  ))
                : !error &&
                  items.map((r) => (
                    <tr key={r.code}>
                      <td>
                        <button
                          data-visit={r.code}
                          className="ownership-stock-link"
                          onClick={() => onSelect(r.code)}
                        >
                          {r.name}
                        </button>
                        <small>
                          {r.code} · {r.industry || '暂无行业'}
                        </small>
                      </td>
                      {mode === 'increase' ? (
                        <>
                          <td>
                            {num(r.previous_shares == null ? null : r.previous_shares / 1e4, 2)}
                          </td>
                          <td>
                            {num(r.current_shares == null ? null : r.current_shares / 1e4, 2)}
                          </td>
                          <td>{num(r.change_shares == null ? null : r.change_shares / 1e4, 2)}</td>
                          <td>{r.change_pct == null ? '上季为零' : `${num(r.change_pct, 2)}%`}</td>
                          <td>{r.current_ratio == null ? '—' : `${num(r.current_ratio, 3)}%`}</td>
                        </>
                      ) : (
                        <>
                          <td className="ownership-member-names">
                            {r.new_combinations?.map((m, i) => (
                              <div key={m.id || i} title={m.name}>
                                {m.name}
                              </div>
                            ))}
                          </td>
                          <td>{num(r.new_shares == null ? null : r.new_shares / 1e4, 2)}</td>
                          <td>
                            {r.new_combinations?.map((m, i) => (
                              <div key={m.id || i}>
                                {m.ratio == null ? '—' : `${num(m.ratio, 3)}%`}
                              </div>
                            ))}
                          </td>
                        </>
                      )}
                      <td>{r.pub_date || '未知'}</td>
                    </tr>
                  ))}
            </tbody>
          </table>
          {!loading &&
            (error ? (
              <div className="ownership-table-message">
                <ErrorState message={error} retry={reload} />
              </div>
            ) : (
              !items.length && (
                <p className="ownership-missing ownership-table-message">
                  暂无匹配记录；未披露或名单不完整不参与判定。
                </p>
              )
            ))}
        </div>
      </section>
    </>
  )
}

export function OwnershipPage() {
  const [params, setParams] = useSearchParams()
  const location = useLocation()
  const origin = typeof location.state?.from === 'string' ? location.state.from.split('?')[0] : ''
  const source = (
    {
      '/cash-cow': '奶牛股',
      '/dividend-selection': '高股息选股',
      '/research': '研究看板',
      '/institution-ownership': '社保筛选',
    } as Record<string, string>
  )[origin]
  const code = params.get('code') || ''
  const tab = params.get('tab') || 'stock'
  const timeKey = `${tab}:${code}`
  const [dataTime, setDataTime] = useState<{ key: string; value: string | null } | null>(null)
  const onDataTime = useCallback(
    (value: string | null) => setDataTime({ key: timeKey, value }),
    [timeKey],
  )
  const [query, setQuery] = useState('')
  const [term, setTerm] = useState('')
  useEffect(() => {
    const timer = setTimeout(() => setTerm(query.trim()), 250)
    return () => clearTimeout(timer)
  }, [query])
  const loader = useCallback(
    (signal: AbortSignal) =>
      term ? searchOwnership(term, signal) : Promise.resolve({ stocks: [] }),
    [term],
  )
  const { data, error, loading, reload } = useResource(loader, 'institution-ownership')
  const select = (value: string) =>
    setParams(
      { code: value, tab: 'stock' },
      tab === 'social' ? { state: { from: location.pathname + location.search } } : {},
    )
  return (
    <div className="page-enter ownership-page">
      {source && <ReturnLink fallback={origin} label={'返回' + source} />}
      <PageHeader
        dataTimeNaiveBeijing
        dataUpdatedAt={dataTime?.key === timeKey ? dataTime.value : null}
        switcher={
          <ModuleSwitch
            label="机构持仓模块切换"
            value={tab}
            onChange={(id) => setParams({ tab: id, ...(id === 'stock' && code ? { code } : {}) })}
            items={[
              {
                id: 'stock',
                collectionKey: 'institution-ownership',
                name: '个股查询',
                description: '机构持仓 · 股东户数',
                icon: Search,
              },
              {
                id: 'social',
                collectionKey: 'institution-ownership',
                name: '社保新进',
                description: '新进组合 · 持股增减',
                icon: Users,
              },
            ]}
          />
        }
      >
        <div>
          <h1>
            个股机构持仓 <span className="heading-tag">筹码观察</span>
          </h1>
          <p>查询机构持仓、股东户数与季度社保变动。</p>
        </div>
        <Users size={32} />
      </PageHeader>

      {tab === 'social' ? (
        <SocialView onSelect={select} onDataTime={onDataTime} />
      ) : (
        <>
          <p className="ownership-note">
            公募展示披露市值，季报与半年报、年报范围不同；其余六类汇总十大流通股东披露股数，账户数不等于机构家数。
          </p>
          <section className="ownership-panel">
            <label className="ownership-search">
              <Search size={20} />
              <input
                aria-label="搜索股票"
                placeholder="输入股票代码或名称"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
            </label>
            {query.trim() &&
              query.trim() === term &&
              (loading ? (
                <p>正在查询…</p>
              ) : error ? (
                <ErrorState message={error} retry={reload} />
              ) : (
                <div className="ownership-results">
                  {data?.stocks.map((s) => (
                    <button
                      key={s.code}
                      className={s.code === code ? 'selected' : ''}
                      onClick={() => select(s.code)}
                    >
                      <strong>{s.name}</strong>
                      <span>{s.code}</span>
                    </button>
                  ))}
                </div>
              ))}
            {query.trim() &&
              query.trim() === term &&
              !loading &&
              !error &&
              !data?.stocks.length && <p>暂无匹配股票；尚未采集的股票需先入库并同步。</p>}
          </section>
          {code ? (
            <>
              <StockView key={code} code={code} onDataTime={onDataTime} />
              <StockSelections code={code} />
            </>
          ) : (
            <EmptyState title="选择股票查看持仓" description="输入代码或名称，或从社保列表进入。" />
          )}
        </>
      )}
    </div>
  )
}
