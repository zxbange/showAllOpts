import { ChartFrame } from '../components/ChartFrame'
import { useEffect, useMemo, useRef, useState } from 'react'
import { ChartNoAxesCombined, RefreshCw } from 'lucide-react'
import { use as register } from 'echarts/core'
import { LineChart } from 'echarts/charts'
import {
  GridComponent,
  TooltipComponent,
  LegendComponent,
  MarkLineComponent,
} from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { useAuth } from '../components/AccountAccess'
import { PageHeader } from '../components/PageHeader'
import { PageHeaderActions } from '../components/PageHeaderActions'
import { PageActionButton } from '../components/PageActionButton'
import { StatCard } from '../components/StatCard'
import { TrendPanelHeading } from '../components/TrendPanelHeading'
import { HistoryRangeSwitch } from '../components/HistoryRangeSwitch'
import { createChartInstance } from '../lib/chartLifecycle'
import { apiFetch } from '../api/http'
import { createCollectionTask } from '../lib/collectionTask'
import { useCollectionTask } from '../hooks/useCollectionTask'

register([
  LineChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  MarkLineComponent,
  CanvasRenderer,
])

type Point = {
  trade_date: string
  dividend_yield: number
  bond_yield: number
  updated_at: string
}
type Latest = Point & {
  spread: number
  change: number | null
  sample_start: string
  sample_count: number
  sample_percentile: number
  percentile_5y: number | null
  percentile_10y: number | null
}
type Status = {
  running: boolean
  last_success_at?: string
  last_attempt_at?: string
  error?: string | null
  run_id?: string
}
type History = { points: Point[]; latest: Latest | null; status: Status }

async function request<T>(path: string, signal?: AbortSignal, method = 'GET'): Promise<T> {
  const response = await apiFetch('/api/v1/red-bond-spread/' + path, {
    signal,
    method,
    cache: 'no-store',
  })
  if (!response.ok) {
    const error = await response.json().catch(() => null)
    throw new Error(typeof error?.detail === 'string' ? error.detail : '数据请求失败，请稍后重试。')
  }
  return response.json() as Promise<T>
}
const task = createCollectionTask<Status>({
  readStatus: (signal) => request<Status>('status', signal),
  start: () => request<{ started: boolean }>('refresh', undefined, 'POST'),
  activity: (status) => ({
    running: status.running,
    databaseSyncing: false,
    runId: status.run_id,
    attemptAt: status.last_attempt_at,
  }),
  needsHistoryReload: (previous, next) =>
    (previous.running && !next.running) || previous.last_success_at !== next.last_success_at,
  errorText: (error) => (error instanceof Error ? error.message : '采集请求失败'),
  noStartMessage: '当前无法启动采集。',
  activePollMs: 2000,
  idlePollMs: 30000,
})
const percent = (value: number | null | undefined, digits = 1) =>
  value == null ? '—' : value.toFixed(digits) + '%'
const ranges = [
  { value: 30, label: '近1月' },
  { value: 365, label: '近1年' },
  { value: 1826, label: '近5年' },
  { value: 3653, label: '近10年' },
  { value: 0, label: '全部' },
]

function SpreadChart({
  points,
  latest,
  spreadOnly,
}: {
  points: Point[]
  latest: Latest
  spreadOnly: boolean
}) {
  const element = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!element.current) return
    const mounted = createChartInstance(element.current)
    mounted.observe()
    const spread = points.map((point) => +(point.dividend_yield - point.bond_yield).toFixed(4))
    mounted.chart.setOption({
      color: ['#30a69a', '#d39b51'],
      tooltip: { trigger: 'axis' },
      legend: { top: 0 },
      grid: { left: 60, right: 30, top: 36, bottom: 36 },
      xAxis: {
        type: 'category',
        data: points.map((point) => point.trade_date),
        boundaryGap: false,
      },
      yAxis: { type: 'value', name: spreadOnly ? '百分点' : '%', scale: true },
      series: spreadOnly
        ? [
            {
              name: '红利股债利差',
              type: 'line',
              showSymbol: false,
              data: spread,
              markLine: {
                symbol: 'none',
                data: [{ yAxis: latest.spread }],
                label: {
                  formatter: `当前 ${latest.spread.toFixed(4)} · 样本分位 ${percent(latest.sample_percentile)}`,
                },
              },
            },
          ]
        : [
            {
              name: '中证红利股息率',
              type: 'line',
              showSymbol: false,
              data: points.map((point) => point.dividend_yield),
            },
            {
              name: '10年国债收益率',
              type: 'line',
              showSymbol: false,
              data: points.map((point) => point.bond_yield),
            },
          ],
    })
    return () => mounted.dispose()
  }, [points, latest, spreadOnly])
  return (
    <ChartFrame title={spreadOnly ? '股债利差' : '两类收益率'}>
      <div
        ref={element}
        style={{ height: 340, width: '100%' }}
        role="img"
        aria-label={spreadOnly ? '股债利差历史走势' : '两类收益率历史走势'}
      />
    </ChartFrame>
  )
}

export function RedBondSpreadPage() {
  const { session } = useAuth()
  const admin = session?.user?.role === 'admin'
  const { status, statusError, actionError, pending, accepted, uncertain, historyRevision, act } =
    useCollectionTask(task, session, admin)
  const [data, setData] = useState<History | null>(null)
  const [error, setError] = useState('')
  const [range, setRange] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    request<History>('history', controller.signal)
      .then((result) => {
        if (!controller.signal.aborted) {
          setData(result)
          setError('')
        }
      })
      .catch((reason: unknown) => {
        if (!controller.signal.aborted)
          setError(reason instanceof Error ? reason.message : '数据读取失败')
      })
    return () => controller.abort()
  }, [historyRevision])
  const latest = data?.latest
  const points = useMemo(() => {
    if (!data || !range || !data.latest) return data?.points ?? []
    const cutoff = Date.parse(data.latest.trade_date) - range * 86400000
    return data.points.filter((point) => Date.parse(point.trade_date) >= cutoff)
  }, [data, range])
  const busy = pending || accepted || uncertain || !!status?.running
  const rank = (value: number | null | undefined) => (value == null ? '历史不足' : percent(value))
  const icon = <ChartNoAxesCombined size={18} />
  const sample = latest
    ? `${latest.sample_start} 至 ${latest.trade_date} · ${latest.sample_count}条`
    : '等待采集'
  return (
    <div className="page-enter">
      <PageHeader dataUpdatedAt={latest?.updated_at}>
        <div>
          <h1>
            <span className="section-label">市场情绪</span> 红利股债利差
          </h1>
        </div>
      </PageHeader>
      {admin && (
        <PageHeaderActions>
          <PageActionButton
            icon={RefreshCw}
            spin={busy}
            disabled={busy || !status}
            onClick={() => void act()}
          >
            {busy ? '采集中…' : '更新数据'}
          </PageActionButton>
        </PageHeaderActions>
      )}
      {(error || actionError || statusError || status?.error) && (
        <p role="alert">{error || actionError || statusError || status?.error}</p>
      )}
      <div className="stats-grid">
        <StatCard
          label="红利股债利差"
          value={latest?.spread.toFixed(4) ?? '—'}
          suffix="百分点"
          note={
            latest?.change == null
              ? '较前观测日 —'
              : `较前观测日 ${latest.change >= 0 ? '+' : ''}${latest.change.toFixed(4)}个百分点`
          }
          icon={icon}
          accent
        />
        <StatCard
          label="中证红利股息率"
          value={percent(latest?.dividend_yield, 2)}
          note={'计算用股本 D/P2 · ' + (latest?.trade_date ?? '等待采集')}
          icon={icon}
        />
        <StatCard
          label="10年国债收益率"
          value={percent(latest?.bond_yield, 4)}
          note={latest?.trade_date ?? '等待采集'}
          icon={icon}
        />
        <StatCard
          label="已采集样本分位"
          value={rank(latest?.sample_percentile)}
          note={sample}
          icon={icon}
        />
        <StatCard
          label="近5年历史分位"
          value={rank(latest?.percentile_5y)}
          note="同口径完整历史才计算"
          icon={icon}
        />
        <StatCard
          label="近10年历史分位"
          value={rank(latest?.percentile_10y)}
          note="同口径完整历史才计算"
          icon={icon}
        />
      </div>
      <section className="panel trend-panel">
        <TrendPanelHeading
          title="红利股息率与国债收益率"
          description={sample}
          actions={
            <HistoryRangeSwitch
              options={ranges}
              value={range}
              onChange={setRange}
              label="历史范围"
            />
          }
        />
        {latest ? (
          <SpreadChart points={points} latest={latest} spreadOnly={false} />
        ) : (
          <p>暂无同日有效数据</p>
        )}
      </section>
      <section className="panel trend-panel">
        <TrendPanelHeading
          title="股债利差历史走势"
          description={
            latest
              ? `当前样本分位 ${rank(latest.sample_percentile)} · 近5年 ${rank(latest.percentile_5y)} · 近10年 ${rank(latest.percentile_10y)}`
              : '等待数据'
          }
        />
        {latest && <SpreadChart points={points} latest={latest} spreadOnly />}
      </section>
    </div>
  )
}
