import { StockLink } from '../components/StockLinks'
import { lazy, Suspense, useCallback, useContext, useState } from 'react'
import { Link, useLocation, useSearchParams } from 'react-router-dom'
import { api } from '../api/research'
import { CalendarNotice } from '../components/CalendarNotice'
import { useResource } from '../hooks/useResource'
import { useAuth } from '../components/AccountAccess'
import { CollectionOutcomeContext, CollectionOutcomeLight } from '../components/CollectionOutcome'
import { individualModules } from '../lib/modules'
import { collectionHistoryText } from '../lib/collectionHistory'
import '../styles/research.css'

import { useDesk } from '../components/Desk'
import { useVisitFilter } from '../hooks/visit'
import {
  metrics,
  groups,
  align,
  metricKeys,
  metricModule,
  comparisonKeys,
  pathFor,
  orderedMetrics,
  delta,
  type Point,
  type Reading,
} from '../lib/researchViews'
const ComparisonChart = lazy(() => import('../components/ComparisonChart'))
const pages: Record<string, string> = {
  summary: '市场概览',
  compare: '指标对比',
  rotation: '动量轮动',
  selection: '名单变化',
  audit: '数据健康',
  alerts: '指标预警',
}
const moduleName = (key: string) => individualModules.find((row) => row.id === key)?.name ?? key
const display = (n?: number | null) => (n == null ? '—' : n.toFixed(2))
const summaryKeys = Object.keys(metrics).filter((k) => k !== 'star-dividend')
function useReport<T>(path: string, key?: string | readonly string[]) {
  const loader = useCallback((signal: AbortSignal) => api<T>(path, signal), [path])
  const { data, error, loading, reload } = useResource(loader, key)
  return {
    data,
    loading,
    error,
    feedback: (
      <div className="rs-feedback">
        <span role="status">
          {error ? error + (data ? ' · 保留上次结果' : '') : loading ? '正在读取…' : ''}
        </span>
        <button className="button" disabled={loading} onClick={reload}>
          {error ? '重试' : '重新读取'}
        </button>
      </div>
    ),
  }
}

export function Summary({ brief = false }: { brief?: boolean }) {
  const { prefs, save } = useDesk()
  const { data, feedback, loading, error } = useReport<
    Record<string, Reading | { unavailable: true }>
  >('summary', summaryKeys)
  const order = orderedMetrics(prefs.pins, prefs.onlyPinned)
  const showRanks = !brief && prefs.rankings
  const keys = brief ? order.slice(0, 3) : order
  return (
    <div className="research-tools">
      <div className="rs-head">
        <h2>{brief ? '每日研究摘要' : '市场指标'}</h2>
        {feedback}
        {brief ? (
          <Link to="/research">查看全部 →</Link>
        ) : (
          <>
            <button
              className="button button-primary"
              onClick={() =>
                window.dispatchEvent(
                  new CustomEvent('data-cache-updated', {
                    detail: [...summaryKeys, 'industry-momentum', 'etf-momentum'],
                  }),
                )
              }
            >
              刷新整个概览
            </button>
            <Link to="/research?tab=compare">对比指标 →</Link>
          </>
        )}
      </div>
      {!brief && (
        <details className="rs-preferences">
          <summary>调整看板</summary>
          <label>
            <input
              type="checkbox"
              checked={prefs.onlyPinned}
              onChange={(e) => save({ onlyPinned: e.target.checked })}
            />{' '}
            只展示已收藏指标
          </label>
          <label>
            <input
              type="checkbox"
              checked={prefs.rankings}
              onChange={(e) => save({ rankings: e.target.checked })}
            />{' '}
            显示动量前十
          </label>
          <p>用搜索中的星标选择指标。展示顺序与首页常用顺序一致，未收藏指标时展示全部。</p>
        </details>
      )}
      <div className="rs-grid">
        {keys.map((key) => {
          const [name, unit] = metrics[key]
          const reading = data?.[key]
          const item = reading && 'value' in reading ? reading : null
          const points = item?.history ?? []
          const values = points.map((row) => row.value)
          const min = Math.min(...values)
          const span = Math.max(...values) - min
          return (
            <Link key={key} to={pathFor(key)}>
              <span>{name}</span>
              <strong>
                {item ? item.value.toFixed(unit === '%' ? 2 : 4) : '—'}{' '}
                <small>{item ? unit : ''}</small>
              </strong>
              {values.length > 1 && (
                <svg
                  className="rs-spark"
                  viewBox="0 0 160 28"
                  preserveAspectRatio="none"
                  role="img"
                  aria-label={name + '最近' + points.length + '次同口径记录趋势'}
                >
                  <polyline
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="1.8"
                    vectorEffect="non-scaling-stroke"
                    points={values
                      .map((v, i) =>
                        [
                          (i * 160) / (values.length - 1),
                          span ? 26 - ((v - min) * 24) / span : 14,
                        ].join(','),
                      )
                      .join(' ')}
                  />
                </svg>
              )}
              <small>
                {item?.day ??
                  (loading
                    ? '读取中'
                    : error || reading
                      ? '读取失败，请重新读取'
                      : '暂无可确认数据')}
              </small>
              {item && <small className="rs-delta">{delta(item, unit)}</small>}
            </Link>
          )
        })}
      </div>
      {showRanks && (
        <div className="rs-pair">
          <Rotation compact initial="industry-momentum" />
          <Rotation compact initial="etf-momentum" />
        </div>
      )}
    </div>
  )
}
function Compare() {
  const [params, set] = useSearchParams()
  const [left, right] = comparisonKeys(params)
  const a = useReport<Point[]>('history?metric=' + left, metricModule(left))
  const b = useReport<Point[]>('history?metric=' + right, metricModule(right))
  const rows = align(a.data ?? [], b.data ?? [])
  const matched = rows.filter((r) => r.left != null && r.right != null)
  const heading = (key: string) =>
    metrics[key][0] + (metrics[key][1] ? '（' + metrics[key][1] + '）' : '')
  const headings = [heading(left), heading(right)]
  function download() {
    const text = [['日期', ...headings], ...rows.map((r) => [r.day, r.left, r.right])]
      .map((r) => r.join(','))
      .join('\r\n')
    const link = document.createElement('a')
    link.download = '指标对照.csv'
    link.href = URL.createObjectURL(new Blob(['\ufeff', text], { type: 'text/csv;charset=utf-8' }))
    link.click()
    setTimeout(() => URL.revokeObjectURL(link.href), 1000)
  }
  return (
    <section>
      <h2>同日指标对照</h2>
      <p>各取最近 120 条同口径记录，按日期对齐。缺失日期不补值，两条线分别读左右轴。</p>
      <div className="rs-pair">
        {[left, right].map((key, i) => (
          <div className="rs-head" key={i}>
            <label>
              {i ? '右轴' : '左轴'}{' '}
              <select
                aria-label={i ? '右轴指标' : '左轴指标'}
                value={key}
                onChange={(e) =>
                  set({ tab: 'compare', left, right, [i ? 'right' : 'left']: e.target.value })
                }
              >
                {metricKeys.map((k) => (
                  <option key={k} disabled={k === (i ? left : right)} value={k}>
                    {heading(k)}
                  </option>
                ))}
              </select>
            </label>
            <Link to={pathFor(key)}>详情</Link>
            {i ? b.feedback : a.feedback}
          </div>
        ))}
      </div>
      {!a.loading && !b.loading && !a.error && !b.error && (
        <p role="status">
          {matched.length
            ? '同日有效记录 ' + matched.length + ' 条 · 最近共同日期 ' + matched.at(-1)!.day
            : '没有共同日期，无法进行同日比较。'}
        </p>
      )}
      {a.data && b.data && rows.length > 0 && (
        <>
          <Suspense fallback={<div className="skeleton chart-skeleton" />}>
            <ComparisonChart rows={rows} headings={headings} />
          </Suspense>
          <div className="rs-head">
            <h2>对照明细</h2>
            <button className="button" onClick={download}>
              导出 CSV
            </button>
          </div>
          <div className="rs-scroll" role="region" aria-label="指标对照记录" tabIndex={0}>
            <table>
              <thead>
                <tr>
                  <th>日期</th>
                  <th>{headings[0]}</th>
                  <th>{headings[1]}</th>
                </tr>
              </thead>
              <tbody>
                {rows
                  .slice()
                  .reverse()
                  .map((row) => (
                    <tr key={row.day}>
                      <td>{row.day}</td>
                      <td>{row.left?.toFixed(4) ?? '—'}</td>
                      <td>{row.right?.toFixed(4) ?? '—'}</td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  )
}
type RotationItem = {
  code: string
  name: string
  rank: number
  changes: Record<number, number | null>
  streak: number
}
function Rotation({
  compact = false,
  initial = 'industry-momentum',
}: {
  compact?: boolean
  initial?: string
}) {
  const [params, setParams] = useSearchParams()
  const location = useLocation()
  const key = compact
    ? initial
    : params.get('module') === 'etf-momentum'
      ? 'etf-momentum'
      : 'industry-momentum'
  const { data, feedback, loading, error } = useReport<{ dates: string[]; items: RotationItem[] }>(
    'rotation?module=' + key + (compact ? '&compact=true' : ''),
    key,
  )
  const [search, setSearch] = useVisitFilter('rank-' + key)
  const [rawPage, choosePage] = useVisitFilter('rank-page-' + key, '1')
  const rows = (data?.items ?? []).filter(
    (r) => compact || (r.name + ' ' + r.code).toLowerCase().includes(search.trim().toLowerCase()),
  )
  const pageSize = compact ? 10 : 50
  const pages = Math.ceil(rows.length / pageSize)
  const page = compact ? 1 : Math.max(1, Math.min(Number(rawPage), pages))
  const lags = compact ? [1, 5] : [1, 5, 10, 20]
  return (
    <section>
      <div className="rs-head">
        {compact ? (
          <h2>
            <Link to={'/research?tab=rotation&module=' + key}>{moduleName(key)}前十 →</Link>
          </h2>
        ) : (
          <select
            aria-label="轮动分类"
            value={key}
            onChange={(e) => setParams({ tab: 'rotation', module: e.target.value })}
          >
            <option value="industry-momentum">申万二级行业</option>
            <option value="etf-momentum">ETF / LOF</option>
          </select>
        )}
        {!compact && (
          <input
            type="search"
            value={search}
            aria-label="筛选轮动榜"
            placeholder="名称或代码"
            onChange={(e) => {
              setSearch(e.target.value)
              choosePage('1')
            }}
          />
        )}
        {feedback}
      </div>
      <p>
        {data?.dates[0] ?? (loading ? '读取中' : error ? '读取失败' : '暂无数据')} ·
        正数表示排名上升
      </p>
      <div className="rs-scroll" tabIndex={0} role="region" aria-label="研究明细，可滚动查看">
        <table>
          <thead>
            <tr>
              <th>排名</th>
              <th>名称</th>
              {lags.map((lag) => (
                <th key={lag} title={data?.dates[lag]}>
                  较 {lag} 期前
                </th>
              ))}
              {!compact && <th>连续前十</th>}
            </tr>
          </thead>
          <tbody>
            {rows.slice((page - 1) * pageSize, page * pageSize).map((row) => (
              <tr key={row.code}>
                <td>{row.rank}</td>
                <td>
                  <Link
                    state={{ from: location.pathname + location.search }}
                    to={
                      '/' +
                      key +
                      '/' +
                      (key === 'etf-momentum' ? 'funds' : 'industries') +
                      '/' +
                      encodeURIComponent(row.code)
                    }
                  >
                    {row.name}
                  </Link>
                </td>
                {lags.map((lag) => {
                  const change = row.changes[lag]
                  return (
                    <td key={lag}>{change == null ? '—' : change > 0 ? '+' + change : change}</td>
                  )
                })}
                {!compact && <td>{row.streak} 期</td>}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {data && !rows.length && (
        <p role="status">{search && !compact ? '没有符合筛选条件的记录' : '暂无可排名的记录'}</p>
      )}
      {!compact && pages > 1 && (
        <div className="rs-head">
          <button
            className="button"
            disabled={page === 1}
            onClick={() => choosePage(String(page - 1))}
          >
            上一页
          </button>
          <span>
            {page} / {pages} 页 · {rows.length} 项
          </span>
          <button
            className="button"
            disabled={page === pages}
            onClick={() => choosePage(String(page + 1))}
          >
            下一页
          </button>
        </div>
      )}
      {!compact && (
        <p>
          按最近 21 个有记录的日期统计，缺值留空。基金以当前候选池回看。连续期数仅统计窗口内记录。
        </p>
      )}
    </section>
  )
}
type Member = {
  exchange?: string
  code: string
  name: string
  rank: number
  yield_pct: number | null
  pe: number | null
}
type Changes = {
  dates: string[]
  day: string | null
  previous_day: string | null
  items: (Member & { state: string; previous: Member | null })[]
  exited: Member[]
}
function Selections() {
  const [params, setParams] = useSearchParams()
  const raw = params.get('group') ?? 'value'
  const group = Object.hasOwn(groups, raw) ? raw : 'value'
  const date = params.get('day') ?? ''
  const { data, feedback, loading, error } = useReport<Changes>(
    'selection?group=' + group + (date ? '&day=' + encodeURIComponent(date) : ''),
    ['bank', 'value'].includes(group) ? 'dividend-selection' : ['cash-cow', 'cash-cow-' + group],
  )
  const [selectionFilter, filter] = useVisitFilter('changes-' + group, 'all')
  const labels: Record<string, string> = { baseline: '基准', retained: '保留', entered: '新进' }
  return (
    <section>
      <div className="rs-head">
        <select
          aria-label="选股组别"
          value={group}
          onChange={(e) => {
            setParams({ tab: 'selection', group: e.target.value })
          }}
        >
          {Object.entries(groups).map(([id, name]) => (
            <option key={id} value={id}>
              {name}
            </option>
          ))}
        </select>
        <select
          aria-label="名单日期"
          value={date}
          onChange={(e) =>
            setParams({
              tab: 'selection',
              group,
              ...(e.target.value ? { day: e.target.value } : {}),
            })
          }
        >
          <option value="">最新发布</option>
          {data?.dates.map((day) => (
            <option key={day}>{day}</option>
          ))}
        </select>
        <Link
          to={
            ['bank', 'value'].includes(group)
              ? '/dividend-selection?method=' + group
              : '/cash-cow?years=' + group
          }
        >
          查看最新名单 →
        </Link>
        {feedback}
      </div>
      {!data && (loading || error) ? null : !data?.day ? (
        <p>暂无已归档名单。首次成功发布后建立基准，历史空缺不回推。</p>
      ) : (
        <>
          <p>
            {data.day} · 入选 {data.items.length} 只 ·{' '}
            {data.previous_day
              ? `对比 ${data.previous_day}，新进 ${data.items.filter((x) => x.state === 'entered').length} 只，退出 ${data.exited.length} 只`
              : '首次记录'}
          </p>
          {data.previous_day && (
            <div className="tool-row" aria-label="名单变化类型">
              {[
                ['all', '全部'],
                ['entered', '新进'],
                ['exited', '退出'],
                ['retained', '保留'],
              ].map(([id, title]) => (
                <button aria-pressed={selectionFilter === id} onClick={() => filter(id)} key={id}>
                  {title}{' '}
                  {id === 'all'
                    ? data.items.length + data.exited.length
                    : id === 'exited'
                      ? data.exited.length
                      : data.items.filter((r) => r.state === id).length}
                </button>
              ))}
            </div>
          )}
          <div className="rs-scroll" tabIndex={0} role="region" aria-label="研究明细，可滚动查看">
            <table>
              <thead>
                <tr>
                  <th>股票</th>
                  <th>状态</th>
                  <th>上期排名</th>
                  <th>排名</th>
                  <th>上期股息率 %</th>
                  <th>{['bank', 'value'].includes(group) ? '归档' : '期间平均'}股息率 %</th>
                  <th>PE</th>
                </tr>
              </thead>
              <tbody>
                {data.items
                  .filter(
                    (r) =>
                      !data.previous_day ||
                      selectionFilter === 'all' ||
                      selectionFilter === r.state,
                  )
                  .map((r) => (
                    <tr key={r.code}>
                      <td>
                        <StockLink code={r.code} exchange={r.exchange}>
                          {r.name} {r.code}
                        </StockLink>
                      </td>
                      <td>{labels[r.state]}</td>
                      <td>{r.previous?.rank ?? '—'}</td>
                      <td>{r.rank}</td>
                      <td>{display(r.previous?.yield_pct)}</td>
                      <td>{display(r.yield_pct)}</td>
                      <td>{display(r.pe)}</td>
                    </tr>
                  ))}
                {['all', 'exited'].includes(selectionFilter) &&
                  data.exited.map((r) => (
                    <tr key={r.code}>
                      <td>
                        <StockLink code={r.code} exchange={r.exchange}>
                          {r.name} {r.code}
                        </StockLink>
                      </td>
                      <td>退出</td>
                      <td>{r.rank}</td>
                      <td>—</td>
                      <td>{display(r.yield_pct)}</td>
                      <td>—</td>
                      <td>—</td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        </>
      )}
      <p>
        按同一数据库及同一规则的每日最后一份已发布结果比较。奶牛股使用周期平均股息率，高股息使用当期方案股息率。退出仅表示本期未入选。
      </p>
    </section>
  )
}
type Coverage = {
  start: string
  end: string
  published: string
  missing: string[]
  unknown_days: number
  count: number
}
function Audit() {
  const [full, set] = useState(false)
  const { data, feedback } = useReport<Record<string, Coverage | null>>('audit?full=' + full)
  const outcomes = useContext(CollectionOutcomeContext)
  return (
    <section>
      <CalendarNotice />
      <div className="rs-head">
        <h2>快照日期核对</h2>
        <label>
          <input type="checkbox" checked={full} onChange={(e) => set(e.target.checked)} /> 全部历史
        </label>
        {feedback}
      </div>
      <p>
        默认近 90
        个自然日。仅核对首末观测间已确认的交易日，无法判断整段未采、缺少个别证券或来源尚未发布。
      </p>
      <div className="rs-scroll" tabIndex={0} role="region" aria-label="研究明细，可滚动查看">
        <table>
          <thead>
            <tr>
              <th>模块</th>
              <th>观测范围</th>
              <th>日期数</th>
              <th>日历未知</th>
              <th>待核验</th>
            </tr>
          </thead>
          <tbody>
            {Object.entries(data ?? {}).map(([key, r]) => (
              <tr key={key}>
                <td>
                  <Link to={'/' + key}>{moduleName(key)}</Link>
                </td>
                <td>{r?.count ? `${r.start} 至 ${r.end}` : r ? '暂无日期' : '快照不可用'}</td>
                <td>{r?.count ?? '—'}</td>
                <td>{r?.unknown_days ?? '—'}</td>
                <td>
                  {r?.count ? (
                    r.missing.length ? (
                      <details>
                        <summary>{r.missing.length} 天</summary>
                        {r.missing.join('、')}
                      </details>
                    ) : (
                      '未发现缺日'
                    )
                  ) : (
                    '—'
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <h2>最近任务</h2>
      {outcomes.unavailable && <p>当前无法核验最新结果</p>}
      {Object.entries(outcomes.data.items).map(([key, item]) => (
        <div className="rs-line" key={key}>
          <span>
            <CollectionOutcomeLight moduleKey={key} />
            {extraNames[key] ?? moduleName(key)}
          </span>
          <span>
            {collectionHistoryText({ ...item, run_key: key, kind: item.kind ?? 'collection' })}
          </span>
        </div>
      ))}
    </section>
  )
}
const extraNames: Record<string, string> = {
  'social-weibo': '微博',
  'social-xueqiu': '雪球',
  'social-cubes': '组合调仓',
  'personal-holdings': '个人持仓',
  'commodities-a00': 'A00 铝',
  'commodities-cci': 'CCI 动力煤',
  'cash-cow-3': '奶牛股 3 年',
  'cash-cow-5': '奶牛股 5 年',
  'cash-cow-10': '奶牛股 10 年',
}
type Rule = {
  low: number | null
  high: number | null
  telegram: boolean
  feishu: boolean
  cooldown: number
  recovery: boolean
  revision: string | null
}
function AlertEditor({ id, label, initial }: { id: string; label: string; initial?: Rule }) {
  const [rule, set] = useState<Rule>(
    initial ?? {
      low: null,
      high: null,
      telegram: false,
      feishu: false,
      recovery: true,
      cooldown: 24,
      revision: null,
    },
  )
  const [busy, wait] = useState(false)
  const [msg, notice] = useState('')
  return (
    <form
      onSubmit={async (e) => {
        e.preventDefault()
        wait(true)
        notice('')
        try {
          const { low, high, telegram, feishu, cooldown, recovery, revision } = rule
          set(
            await api<Rule>('alerts/' + id, undefined, {
              low,
              high,
              telegram,
              feishu,
              cooldown,
              recovery,
              revision,
            }),
          )
          notice('已保存')
        } catch (err) {
          notice((err as Error).message)
        } finally {
          wait(false)
        }
      }}
    >
      <fieldset disabled={busy}>
        <legend>{label}</legend>
        {id === 'calendar' ? (
          <span>提前 45 / 30 / 15 / 7 天及到期时提醒</span>
        ) : (
          <>
            {(['low', 'high', 'cooldown'] as const).map((k) => (
              <label key={k}>
                {{ low: '下限', high: '上限', cooldown: '冷却小时' }[k]}
                <input
                  type="number"
                  step={k === 'cooldown' ? 1 : 'any'}
                  required={k === 'cooldown'}
                  min={k === 'cooldown' ? 0 : undefined}
                  max={k === 'cooldown' ? 720 : undefined}
                  value={rule[k] ?? ''}
                  onChange={(e) =>
                    set({ ...rule, [k]: e.target.value === '' ? null : e.target.valueAsNumber })
                  }
                />
              </label>
            ))}
            <label>
              <input
                type="checkbox"
                checked={rule.recovery}
                onChange={(e) => set({ ...rule, recovery: e.target.checked })}
              />
              恢复提醒
            </label>
          </>
        )}
        {(['telegram', 'feishu'] as const).map((k) => (
          <label key={k}>
            <input
              type="checkbox"
              checked={rule[k]}
              onChange={(e) => set({ ...rule, [k]: e.target.checked })}
            />
            {k === 'telegram' ? 'Telegram' : '飞书'}
          </label>
        ))}
        <button className="button" type="submit">
          保存
        </button>
        <span role="status">{msg}</span>
      </fieldset>
    </form>
  )
}
function Alerts() {
  const { data, feedback } = useReport<Record<string, Rule>>('alerts')
  return (
    <section>
      {feedback}
      <p>
        全站设置，每分钟核对已发布数据。选择渠道后启用，全部取消后保存即关闭。首次已越界或跨越阈值时提醒，超过
        10 天的旧数据跳过。渠道沿用系统配置。
      </p>
      {data &&
        Object.entries({ calendar: ['日历到期', ''], ...metrics }).map(([id, [title, unit]]) => (
          <AlertEditor
            key={id + data[id]?.revision}
            id={id}
            label={title + (unit ? ' · ' + unit : '')}
            initial={data[id]}
          />
        ))}
    </section>
  )
}
export function ResearchPage() {
  const admin = useAuth().session?.user?.role === 'admin'
  const [params] = useSearchParams()
  const requested = params.get('tab') ?? 'summary'
  const tab =
    Object.hasOwn(pages, requested) && (admin || !['audit', 'alerts'].includes(requested))
      ? requested
      : 'summary'
  return (
    <div className="research-tools page-enter">
      <Link to="/">← 返回全部模块</Link>
      <h1>研究看板</h1>
      <nav aria-label="看板分区">
        {Object.entries(pages)
          .filter(([key]) => admin || !['audit', 'alerts'].includes(key))
          .map(([id, name]) => (
            <Link
              key={id}
              aria-current={id === tab ? 'page' : undefined}
              to={'/research?tab=' + id}
            >
              {name}
            </Link>
          ))}
      </nav>
      {tab === 'compare' ? (
        <Compare />
      ) : tab === 'rotation' ? (
        <Rotation />
      ) : tab === 'selection' ? (
        <Selections />
      ) : admin && tab === 'audit' ? (
        <Audit />
      ) : admin && tab === 'alerts' ? (
        <Alerts />
      ) : (
        <Summary />
      )}
    </div>
  )
}
