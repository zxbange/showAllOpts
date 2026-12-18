export const metrics: Record<string, [string, string]> = {
  'market-sentiment': ['市场热度', '%'],
  'market-crowding': ['抱团拥挤度', '%'],
  'microcap-temperature': ['微盘温度', '分'],
  'margin-guarantee': ['两融担保比例', '%'],
  'red-bond-spread': ['红利股债利差', '个百分点'],
  'growth-dividend': ['创红比', ''],
  'star-dividend': ['科创红利比', ''],
}
export const groups: Record<string, string> = {
  value: '高股息 · 非银行',
  bank: '高股息 · 银行',
  '3': '奶牛股 · 3 年',
  '5': '奶牛股 · 5 年',
  '10': '奶牛股 · 10 年',
}

export type Point = { day: string; value: number }
export type Reading = Point & { history?: Point[] }
export function pathFor(key: string) {
  return '/' + (key === 'star-dividend' ? 'growth-dividend?metric=star' : key)
}
export const metricModule = (key: string) => (key === 'star-dividend' ? 'growth-dividend' : key)
export const metricKeys = Object.keys(metrics)
export function comparisonKeys(params: URLSearchParams) {
  const first = params.get('left') ?? ''
  const second = params.get('right') ?? ''
  const left = metricKeys.includes(first) ? first : metricKeys[0]
  const right =
    metricKeys.includes(second) && second !== left ? second : metricKeys.find((x) => x !== left)!
  return [left, right] as const
}
export function align(a: Point[], b: Point[]) {
  const left = new Map(a.map((r) => [r.day, r.value]))
  const right = new Map(b.map((r) => [r.day, r.value]))
  return [...new Set([...left.keys(), ...right.keys()])]
    .sort()
    .map((day) => ({ day, left: left.get(day) ?? null, right: right.get(day) ?? null }))
}
export function delta(item: Reading, unit: string) {
  const previous = item.history?.at(-2)
  if (!previous || previous.day >= item.day) return '暂无同口径前值'
  const change = Number((item.value - previous.value).toFixed(unit === '%' ? 2 : 4))
  return (
    '较 ' +
    previous.day.slice(5) +
    ' ' +
    (change > 0 ? '+' : '') +
    change +
    (unit === '%' ? ' 个百分点' : unit)
  )
}
export function orderedMetrics(pins: string[], only: boolean) {
  const picked = pins
    .map((path) => metricKeys.find((k) => pathFor(k) === path))
    .filter((k): k is string => !!k)
  return only && picked.length ? picked : [...new Set([...picked, ...metricKeys])]
}
