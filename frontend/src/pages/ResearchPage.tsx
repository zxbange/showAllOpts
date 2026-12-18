import { useCallback, useContext, useState } from 'react'
import { Link, useLocation, useSearchParams } from 'react-router-dom'
import { api } from '../api/research'
import { CalendarNotice } from '../components/CalendarNotice'
import { useResource } from '../hooks/useResource'
import { useAuth } from '../components/AccountAccess'
import { CollectionOutcomeContext, CollectionOutcomeLight } from '../components/CollectionOutcome'
import { individualModules } from '../lib/modules'
import { collectionHistoryText } from '../lib/collectionHistory'
import '../styles/research.css'

const metrics: Record<string, [string, string]> = {
  'market-sentiment': ['市场热度', '%'],
  'market-crowding': ['抱团拥挤度', '%'],
  'microcap-temperature': ['微盘温度', '分'],
  'margin-guarantee': ['两融担保比例', '%'],
  'red-bond-spread': ['红利股债利差', '个百分点'],
  'growth-dividend': ['创红比', ''],
  'star-dividend': ['科创红利比', ''],
}
const groups: Record<string, string> = {
  value: '高股息 · 非银行',
  bank: '高股息 · 银行',
  '3': '奶牛股 · 3 年',
  '5': '奶牛股 · 5 年',
  '10': '奶牛股 · 10 年',
}
const pages: Record<string, string> = {
  summary: '市场概览',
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

function Summary() {
  const { data, feedback, loading, error } = useReport<
    Record<string, { day: string; value: number }>
  >('summary', summaryKeys)
  return (
    <>
      <div className="rs-head">
        <h2>市场指标</h2>
        {feedback}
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
      </div>
      <div className="rs-grid">
        {Object.entries(metrics).map(([key, [name, unit]]) => {
          const item = data?.[key]
          return (
            <Link
              key={key}
              to={'/' + (key === 'star-dividend' ? 'growth-dividend?metric=star' : key)}
            >
              <span>{name}</span>
              <strong>
                {item ? item.value.toFixed(unit === '%' ? 2 : 4) : '—'}{' '}
                <small>{item ? unit : ''}</small>
              </strong>
              <small>
                {item?.day ?? (loading ? '读取中' : error ? '读取失败' : '暂无可确认数据')}
              </small>
            </Link>
          )
        })}
      </div>
      <div className="rs-pair">
        <Rotation compact initial="industry-momentum" />
        <Rotation compact initial="etf-momentum" />
      </div>
    </>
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
  const lags = compact ? [1, 5] : [1, 5, 10, 20]
  return (
    <section>
      <div className="rs-head">
        {compact ? (
          <h2>{moduleName(key)}前十</h2>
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
            {data?.items.slice(0, compact ? 10 : undefined).map((row) => (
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
      {!compact && (
        <p>
          按最近 21 个有记录的日期统计，缺值留空。基金以当前候选池回看。连续期数仅统计窗口内记录。
        </p>
      )}
    </section>
  )
}
type Member = {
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
          <div className="rs-scroll" tabIndex={0} role="region" aria-label="研究明细，可滚动查看">
            <table>
              <thead>
                <tr>
                  <th>状态</th>
                  <th>股票</th>
                  <th>上期排名</th>
                  <th>排名</th>
                  <th>上期股息率 %</th>
                  <th>股息率 %</th>
                  <th>PE</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((r) => (
                  <tr key={r.code}>
                    <td>{labels[r.state]}</td>
                    <td>
                      {r.name} {r.code}
                    </td>
                    <td>{r.previous?.rank ?? '—'}</td>
                    <td>{r.rank}</td>
                    <td>{display(r.previous?.yield_pct)}</td>
                    <td>{display(r.yield_pct)}</td>
                    <td>{display(r.pe)}</td>
                  </tr>
                ))}
                {data.exited.map((r) => (
                  <tr key={r.code}>
                    <td>退出</td>
                    <td>
                      {r.name} {r.code}
                    </td>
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
  const tab = params.get('tab') ?? 'summary'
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
      {tab === 'rotation' ? (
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
