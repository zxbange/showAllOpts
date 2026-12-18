import { individualModules, moduleGroups } from './modules'

export type Destination = { name: string; path: string; group: string; keywords: string }
const variants: Record<string, [string, string, string][]> = {
  commodities: [
    ['A00铝', '', '铝价'],
    ['CCI动力煤', '?instrument=cci', '煤价'],
  ],
  'dividend-selection': [
    ['高股息 · 非银行业', '?method=value', '非银'],
    ['高股息 · 银行业', '?method=bank', '银行股'],
  ],
  'institution-ownership': [
    ['个股机构持仓', '', '股东户数 个股查询'],
    ['社保新进', '?tab=social', '社保持仓'],
  ],
  'growth-dividend': [
    ['创红比', '', '创业板指'],
    ['科创红利比', '?metric=star', '科创50'],
  ],
  'cash-cow': [3, 5, 10].map((years) => [
    '奶牛股 · ' + years + '年',
    '?years=' + years,
    '持续分红 现金流覆盖',
  ]),
}
export const destinations: Destination[] = individualModules.flatMap((m) => {
  const group = moduleGroups.find((g) => g.ids.includes(m.id))?.name ?? m.name
  return (variants[m.id] ?? [[m.name, '', m.tags.join(' ') + ' ' + m.description]]).map(
    ([name, query, terms]) => ({
      group,
      name,
      path: m.path + query,
      keywords: [terms, m.name, group].join(' '),
    }),
  )
})
export function searchDirectory(term: string, group?: string) {
  const normalize = (s: string) => s.toLowerCase().replace(/[\s·（）()]/g, '')
  const query = normalize(term)
  const score = (m: Destination) =>
    normalize(m.name) === query
      ? 0
      : normalize(m.name).startsWith(query)
        ? 1
        : normalize(m.name).includes(query)
          ? 2
          : 3
  return destinations
    .filter(
      (m) =>
        (!group || group === m.group) &&
        !(/^银行/.test(query) && m.name.includes('非银行')) &&
        (!query || normalize(m.name + ' ' + m.keywords).includes(query)),
    )
    .sort((a, b) => score(a) - score(b))
}
