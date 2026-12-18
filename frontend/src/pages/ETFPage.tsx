import { HistoryRangeSwitch, compactHistoryRanges } from '../components/HistoryRangeSwitch'
import { DisplayRefreshButton } from '../components/PageActionButton'
import { PageHeader } from '../components/PageHeader'
import { useCallback } from 'react'
import { useSearchParams } from 'react-router-dom'
import { Info } from 'lucide-react'
import { getETFHistory } from '../api/client'
import { useResource } from '../hooks/useResource'
import { ETFCollectionPanel } from '../components/ETFCollectionPanel'
import { ETFShareTable } from '../components/ETFShareTable'
import { ETFChart } from '../components/ETFChart'
import { LoadingState, ErrorState, EmptyState } from '../components/States'
import { etfGroups, marketValueSeries, chartSeries } from '../lib/etf'
import '../styles/etf.css'

export function ETFPage() {
  const [params, setParams] = useSearchParams()
  const group = etfGroups.some((item) => item.id === params.get('group'))
    ? params.get('group')!
    : 'hs300'
  const groupName = etfGroups.find((item) => item.id === group)!.name
  const days =
    compactHistoryRanges.find((r) => String(r.value) === params.get('days'))?.value ?? 365
  const mode = params.get('mode') === 'marketValue' ? 'marketValue' : 'shares'
  function update(changes: Record<string, string | null>) {
    // BrowserRouter can still be rendering the previous navigation during rapid edits.
    const next = new URLSearchParams(window.location.search)
    for (const [key, v] of Object.entries(changes)) {
      if (v) next.set(key, v)
      else next.delete(key)
    }
    setParams(next)
  }
  const setSelected = (code: string | null) => update({ fund: code, compare: null })
  const loader = useCallback(
    (signal: AbortSignal) => getETFHistory(group, days, signal),
    [group, days],
  )
  const { data, error, loading, reload } = useResource(loader, 'etf-shares')
  const marketValue = mode === 'marketValue'
  const selectedFund = data?.funds.find((fund) => fund.code === params.get('fund'))
  const selected = selectedFund?.code ?? null
  const peer = selected
    ? data?.funds.find((f) => f.code !== selected && f.code === params.get('compare'))
    : undefined
  const questionableDays =
    data?.market_values?.filter((point) => point.quality_flags?.length).length ?? 0
  const sharesHaveGaps =
    data &&
    chartSeries(data, false, selected, peer?.code).series.some((series) =>
      series.values.some((value) => value === null),
    )
  const hasMarketValue =
    data && marketValueSeries(data).series[0].values.some((value) => value != null)
  return (
    <div className="page-enter etf-page">
      <PageHeader dataTimeNaiveBeijing dataUpdatedAt={data?.updated_at}>
        <div>
          <h1>
            ETF 份额与市值<span className="heading-tag">{groupName}</span>
          </h1>
          <p>展示跟踪基金的份额和流通市值，无法据此认定具体持有人。</p>
        </div>
        <div className="heading-actions">
          <DisplayRefreshButton ariaLabel="刷新ETF数据" onClick={reload} loading={loading} />
        </div>
      </PageHeader>
      <div className="etf-chart-toolbar etf-controls">
        <label htmlFor="etf-group">跟踪指数</label>
        <select
          id="etf-group"
          value={group}
          onChange={(event) => {
            update({ group: event.target.value, fund: null, compare: null })
          }}
        >
          {etfGroups.map((item) => (
            <option key={item.id} value={item.id}>
              {item.name}
            </option>
          ))}
        </select>
        <div className="range-switch" aria-label="ETF曲线指标">
          <button
            className={!marketValue ? 'active' : ''}
            aria-pressed={!marketValue}
            onClick={() => update({ mode: null })}
          >
            总份额
          </button>
          <button
            className={marketValue ? 'active' : ''}
            aria-pressed={marketValue}
            onClick={() => update({ mode: 'marketValue' })}
          >
            流通市值
          </button>
        </div>
        <HistoryRangeSwitch
          label="ETF历史范围"
          options={compactHistoryRanges}
          value={days}
          onChange={(v) => update({ days: String(v) })}
        />
      </div>
      {loading ? (
        <LoadingState />
      ) : error ? (
        <ErrorState message={error} retry={reload} />
      ) : (
        data && (
          <>
            {!marketValue && !data.end_date && (
              <EmptyState
                title="暂无ETF份额数据"
                description="请由管理员在本页面配置并触发采集，或切换其他指数。"
              />
            )}
            {!marketValue && params.get('fund') && !selected && (
              <p role="status">该分组未收录所选基金，已展示组内全部基金。</p>
            )}
            {(marketValue || data.end_date) && (
              <section className="panel etf-trend-panel">
                <div className="panel-heading">
                  <div>
                    <div className="panel-title">
                      <span className="status-dot" />
                      <h2>
                        {marketValue
                          ? `合计流通市值 · ${groupName}`
                          : `总份额变化曲线 · ${selectedFund?.name ?? '全部'}${peer ? ' 与 ' + peer.name : ''}`}
                      </h2>
                    </div>
                    <p>
                      {data.start_date ?? '—'} — {data.end_date ?? '—'} · {data.observed_days}{' '}
                      个有记录的交易日
                    </p>
                  </div>
                </div>
                <div className="etf-chart-toolbar">
                  <span>
                    {marketValue ? '同日份额 × 收盘价后求和；缺数据不估算' : '曲线单位：亿份'}
                  </span>
                  {!marketValue && selected && data.funds.length > 1 && (
                    <label>
                      同组对比{' '}
                      <select
                        value={peer?.code ?? ''}
                        onChange={(e) => update({ compare: e.target.value })}
                      >
                        <option value="">不对比</option>
                        {data.funds
                          .filter((f) => f.code !== selected)
                          .map((f) => (
                            <option key={f.code} value={f.code}>
                              {f.name}
                            </option>
                          ))}
                      </select>
                    </label>
                  )}
                  {!marketValue && selected && (
                    <button className="button button-quiet" onClick={() => setSelected(null)}>
                      显示全部 ETF
                    </button>
                  )}
                </div>
                {!marketValue && sharesHaveGaps && (
                  <p role="status" className="etf-collection-hint">
                    所选区间存在未采齐或暂无可用份额的交易日，按交易日保留空白；不补值、不跨缺口连线。
                  </p>
                )}
                {marketValue && !hasMarketValue ? (
                  <EmptyState
                    title={questionableDays ? '流通市值数据待核验' : '流通市值数据未齐'}
                    description="所选区间尚无全部跟踪 ETF 同日份额与收盘价齐全的记录，不以零或估算值代替。可切换区间或稍后刷新。"
                  />
                ) : !marketValue &&
                  selectedFund &&
                  !selectedFund.points.length &&
                  !peer?.points.length ? (
                  <EmptyState
                    title="该ETF在所选区间暂无数据"
                    description="可以切换到全部历史，或查看其他 ETF。"
                  />
                ) : (
                  <ETFChart
                    data={data}
                    marketValue={marketValue}
                    selected={marketValue ? null : selected}
                    peer={marketValue ? undefined : peer?.code}
                  />
                )}
                <div className="panel-bottom">
                  <span>拖动滑块缩放 · 缺失日期留空</span>
                  <span>
                    {marketValue
                      ? `跟踪清单 ${data.funds.length} 只 ETF · 单日数据全部齐全才显示合计`
                      : `区间内有数据 ${data.available_funds} / ${data.funds.length} 只`}
                  </span>
                </div>
              </section>
            )}
            {!marketValue && data.end_date && (
              <ETFShareTable data={data} selected={selected} onSelect={setSelected} />
            )}
            {marketValue && (
              <aside className="etf-method-note">
                <Info size={19} />
                <div>
                  <strong>流通市值口径</strong>
                  <p>
                    仅展示当前指数跟踪清单的 ETF
                    合计市值，单位为亿元人民币，不展示单只市值、不额外加权。任一 ETF
                    缺少同日份额或收盘价，该日曲线中断，不插值。
                  </p>
                  {questionableDays > 0 && (
                    <p role="status">
                      {questionableDays}{' '}
                      个交易日因疑似份额拆并或异常跳变暂不显示市值，待核验后再使用；异常也可能来自真实申赎。
                    </p>
                  )}
                  {data.funds.some((fund) => fund.code.endsWith('.XSHE')) && (
                    <p>
                      深市历史收盘价受数据源及核验范围限制，仅使用已核验日期；缺价保留空白。页面日常采集不回补更早历史，历史数据请通过聚宽平台脚本从
                      2024-01-01 起补齐。
                    </p>
                  )}
                </div>
              </aside>
            )}
          </>
        )
      )}
      <ETFCollectionPanel onCollected={reload} />
    </div>
  )
}
