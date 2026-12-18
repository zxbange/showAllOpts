import { it, expect } from 'vitest'
import { destinations, searchDirectory } from './directory'
it.each([
  ['估值标尺', '/valuation-ruler'],
  ['cci', '/commodities?instrument=cci'],
  ['银行业', '/dividend-selection?method=bank'],
  ['非银行', '/dividend-selection?method=value'],
  ['科创红利比', '/growth-dividend?metric=star'],
  ['EMA', '/market-crowding'],
  ['社保', '/institution-ownership?tab=social'],
])('direct destination %s', (term, href) => expect(searchDirectory(term)[0].path).toBe(href))
it('limits directory to public research tools', () => {
  expect(
    destinations.every((x) => !x.path.includes('personal') && !x.path.includes('configuration')),
  ).toBe(true)
  expect(searchDirectory('行业', '微盘观察')).toHaveLength(0)
})
