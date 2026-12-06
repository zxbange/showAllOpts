import { test, expect } from './fixtures'

test('red dividend bond spread displays same-day values and honest sample rank', async ({
  page,
}) => {
  const point = {
    trade_date: '2026-12-04',
    dividend_yield: 4.33,
    bond_yield: 1.558,
    updated_at: '2026-12-04T21:10:00+08:00',
  }
  const status = {
    running: false,
    last_success_at: point.updated_at,
    last_attempt_at: point.updated_at,
  }
  await page.route('**/api/v1/red-bond-spread/**', (route) =>
    route.fulfill({
      json: route.request().url().endsWith('/status')
        ? status
        : {
            points: [point],
            latest: {
              ...point,
              spread: 2.772,
              change: null,
              sample_start: point.trade_date,
              sample_count: 1,
              sample_percentile: 50,
              percentile_5y: null,
              percentile_10y: null,
            },
            status,
          },
    }),
  )
  await page.goto('/red-bond-spread')
  await expect(page.getByRole('heading', { name: '市场情绪 红利股债利差' })).toBeVisible()
  await expect(page.locator('.stat-card').filter({ hasText: '红利股债利差' })).toContainText(
    '2.7720',
  )
  await expect(page.getByText('历史不足', { exact: true })).toHaveCount(2)
  await expect(page.getByText('50.0%', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: '更新数据' })).toBeEnabled()
  await expect(page.getByRole('img', { name: '股债利差历史走势' })).toBeVisible()
  await expect(page.locator('[data-history-module="red-bond-spread"]')).toBeVisible()
})
