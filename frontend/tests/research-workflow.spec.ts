import { test, expect, adminSession } from './fixtures'

test('opt-in daily brief shows comparable dates, preserves zero and stays private to the account', async ({
  page,
}) => {
  let requests = 0
  await page.route('**/api/v1/research/summary', (r) => {
    requests++
    return r.fulfill({
      json: {
        'market-sentiment': {
          day: '2026-12-17',
          value: 0,
          history: [
            { day: '2026-12-16', value: 2 },
            { day: '2026-12-17', value: 0 },
          ],
        },
      },
    })
  })
  await page.goto('/')
  await page.getByRole('button', { name: '全局搜索' }).click()
  const input = page.getByLabel('查找研究页面')
  await input.fill('CCI')
  await page.getByRole('button', { name: '收藏CCI动力煤' }).click()
  await page.keyboard.press('Escape')
  await expect(
    page.locator('.shortcut-row').getByRole('link', { name: 'CCI动力煤' }),
  ).toHaveAttribute('href', '/commodities?instrument=cci')
  expect(requests).toBe(0)
  await page.getByText('首页设置', { exact: true }).click()
  await page.getByLabel('显示每日研究摘要').check()
  const card = page.locator('.rs-grid a').filter({ hasText: '市场热度' })
  await expect(card).toContainText('0.00')
  await expect(card).toContainText('-2 个百分点')
  await page.route('**/api/auth/**', (r) =>
    r.fulfill({
      json: { ...adminSession, user: { ...adminSession.user, id: 'second', role: 'viewer' } },
    }),
  )
  await page.reload()
  await expect(page.locator('.shortcut-row').first()).toContainText('我的常用')
  await expect(page.locator('.shortcut-row a')).toHaveCount(0)
  await expect(page.locator('.rs-grid')).toHaveCount(0)
})

test('compare aligns dates, labels gaps and exports a table without filling missing data', async ({
  page,
}) => {
  await page.route('**/api/v1/research/history?*', (r) => {
    const left = new URL(r.request().url()).searchParams.get('metric') === 'market-sentiment'
    return r.fulfill({
      json: left
        ? [
            { day: '2026-12-15', value: 2 },
            { day: '2026-12-17', value: 0 },
          ]
        : [
            { day: '2026-12-16', value: 1 },
            { day: '2026-12-17', value: 3 },
          ],
    })
  })
  await page.goto('/research?tab=compare')
  await expect(page.getByText(/最近共同日期 2026-12-17/)).toBeVisible()
  const rows = page.locator('tbody tr')
  await expect(rows).toHaveCount(3)
  await expect(rows.first().locator('td')).toHaveText(['2026-12-17', '0.0000', '3.0000'])
  await expect(rows.nth(1).locator('td')).toHaveText(['2026-12-16', '—', '1.0000'])
  await expect(page.locator('.chart-frame canvas')).toBeVisible()
  const downloaded = page.waitForEvent('download')
  await page.getByRole('button', { name: '导出 CSV' }).click()
  expect((await downloaded).suggestedFilename()).toBe('指标对照.csv')
  await page.getByLabel('右轴指标').selectOption('growth-dividend')
  await expect(page).toHaveURL(/right=growth-dividend/)
})

test('snapshot completion refreshes only affected panels and ranking keeps a whole-universe rank', async ({
  page,
}) => {
  const counts: Record<string, number> = {}
  await page.route('**/api/v1/research/**', (r) => {
    const url = new URL(r.request().url())
    const key = url.searchParams.get('module') ?? 'summary'
    counts[key] = (counts[key] ?? 0) + 1
    if (key === 'summary') return r.fulfill({ json: {} })
    const compact = url.searchParams.get('compact') === 'true'
    return r.fulfill({
      json: {
        dates: ['2026-12-17'],
        items: Array.from({ length: compact ? 10 : 70 }, (_, i) => ({
          code: String(i + 1),
          name: '行业' + (i + 1),
          rank: i + 1,
          changes: { 1: 20 },
          streak: 1,
        })),
      },
    })
  })
  await page.goto('/research')
  await expect(page.locator('.rs-pair tbody tr')).toHaveCount(20)
  await page.waitForLoadState('networkidle')
  const before = { ...counts }
  await page.evaluate(() =>
    window.dispatchEvent(new CustomEvent('data-cache-updated', { detail: ['etf-momentum'] })),
  )
  await expect.poll(() => counts['etf-momentum']).toBe(before['etf-momentum'] + 1)
  expect(counts.summary).toBe(before.summary)
  expect(counts['industry-momentum']).toBe(before['industry-momentum'])
  await page.getByRole('link', { name: '动量轮动', exact: true }).click()
  await expect(page.locator('tbody tr')).toHaveCount(50)
  await page.getByRole('button', { name: '下一页' }).click()
  await expect(page.locator('tbody tr')).toHaveCount(20)
  await page.getByLabel('筛选轮动榜').fill('行业69')
  await expect(page.locator('tbody tr')).toHaveCount(1)
  await expect(page.locator('tbody tr td').first()).toHaveText('69')
})

test('selection retains group and date after opening stock research', async ({ page }) => {
  await page.route('**/api/v1/research/selection?*', (r) =>
    r.fulfill({
      json: {
        dates: ['2026-12-17', '2026-12-16'],
        day: '2026-12-17',
        previous_day: '2026-12-16',
        items: [
          {
            state: 'entered',
            name: '样本股份',
            code: '600001',
            exchange: 'SH',
            rank: 1,
            previous: null,
            pe: null,
            yield_pct: 4,
          },
        ],
        exited: [],
      },
    }),
  )
  await page.route('**/api/v1/research/stocks/600001.XSHG', (r) =>
    r.fulfill({
      json: [{ group: '5', day: '2026-12-17', state: 'entered', rank: 1, yield_pct: 4 }],
    }),
  )
  const path = '/research?tab=selection&group=5&day=2026-12-17'
  await page.goto(path)
  await page.getByRole('button', { name: '新进 1' }).click()
  await page.getByRole('link', { name: /样本股份/ }).click()
  await expect(page.locator('.stock-list')).toContainText('奶牛股 · 5 年')
  await page.getByRole('link', { name: '返回研究看板' }).click()
  expect(new URL(page.url()).search).toBe(path.slice(path.indexOf('?')))
  await expect(page.getByRole('button', { name: '新进 1' })).toHaveAttribute('aria-pressed', 'true')
})

test('directory and dashboard fit phone, tablet and desktop widths', async ({ page }, info) => {
  await page.route('**/api/v1/research/**', (r) =>
    r.fulfill({ json: r.request().url().includes('rotation?') ? { items: [], dates: [] } : {} }),
  )
  for (const width of info.project.name === 'desktop' ? [768, 1440] : [360, 390]) {
    await page.setViewportSize({ width, height: 860 })
    for (const path of ['/', '/research']) {
      await page.goto(path)
      await expect(page.locator('main h1')).toBeVisible()
      await expect(page.locator(path === '/' ? '.research-grid' : '.rs-grid')).toBeVisible()
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
        true,
      )
      await page.screenshot({
        path: info.outputPath((path === '/' ? 'home' : 'dashboard') + '-' + width + '.png'),
        animations: 'disabled',
      })
    }
  }
})
