import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { it, expect } from 'vitest'
import { ResearchPage } from './ResearchPage'
import { StockLink } from '../components/StockLinks'
import { SameDay } from '../components/SameDay'
function render(tab: string) {
  return renderToStaticMarkup(
    <MemoryRouter initialEntries={['/research?tab=' + tab]}>
      <ResearchPage />
    </MemoryRouter>,
  )
}
it.each(['alerts', 'audit', 'invalid'])(
  'falls back to public summary for restricted or unknown tab %s',
  (tab) => {
    const html = render(tab)
    expect(html).not.toMatch(/全站设置|数据健康|指标预警/)
    expect(html).toContain('市场指标')
    expect(html).toMatch(/aria-current="page"[^>]*href="\/research\?tab=summary"/)
  },
)
it('does not claim an empty archive before the response', () => {
  const html = render('selection')
  expect(html).toContain('正在读取')
  expect(html).not.toContain('暂无已归档名单')
})
it('uses canonical exchange codes for stock links and ignores malformed symbols', () => {
  const html = renderToStaticMarkup(
    <MemoryRouter>
      <StockLink code="600001" exchange="SH">
        A
      </StockLink>
      <StockLink code="bad">B</StockLink>
    </MemoryRouter>,
  )
  expect(html).toContain('code=600001.XSHG')
  expect(html.match(/<a /g)).toHaveLength(1)
})
it('reports a missing day independently of the latest reading', () => {
  const html = renderToStaticMarkup(
    <MemoryRouter initialEntries={['/market-crowding?day=2026-12-16']}>
      <SameDay
        latest="2026-12-17"
        to="/market-sentiment"
        label="热度"
        points={[{ date: '2026-12-17' }]}
        render={() => '不应回填'}
      />
    </MemoryRouter>,
  )
  expect(html).toContain('当前区间无该日记录')
  expect(html).toContain('最新 2026-12-17')
  expect(html).not.toContain('不应回填')
})
