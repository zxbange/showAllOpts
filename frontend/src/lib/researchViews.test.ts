import { it, expect } from 'vitest'
import { align, delta, comparisonKeys, orderedMetrics } from './researchViews'
it('aligns distinct calendars without filling nulls or dropping real zeros', () => {
  expect(
    align(
      [{ day: '02', value: 0 }],
      [
        { day: '01', value: 3 },
        { day: '02', value: -1 },
      ],
    ),
  ).toEqual([
    { day: '01', left: null, right: 3 },
    { day: '02', left: 0, right: -1 },
  ])
})
it('preserves units and distinguishes a missing baseline', () => {
  const today = { day: '2026-01-02', value: 0 }
  expect(delta(today, '%')).toContain('暂无')
  expect(delta({ ...today, history: [{ day: '2026-01-01', value: 1 }, today] }, '%')).toContain(
    '-1 个百分点',
  )
})
it('normalizes unsupported choices and follows exact saved paths', () => {
  expect(comparisonKeys(new URLSearchParams('left=unknown&right=market-sentiment'))).toEqual([
    'market-sentiment',
    'market-crowding',
  ])
  expect(orderedMetrics(['/growth-dividend?metric=star', '/cash-cow'], true)).toEqual([
    'star-dividend',
  ])
  expect(orderedMetrics([], true)).toHaveLength(7)
})
