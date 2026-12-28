import { expect, test } from './fixtures'

test('a slow cache status response is not repeatedly cancelled by the polling timer', async ({
  page,
}) => {
  await page.route('**/api/v1/cache/status', async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 4200))
    await route.fulfill({
      json: {
        enabled: true,
        refreshing: false,
        manual_enabled: true,
        auto_refresh: false,
        daily_time: '07:00',
        timezone: 'Asia/Shanghai',
        next_refresh_at: null,
        modules: [
          {
            id: 'industry-momentum',
            name: '行业动量',
            ready: true,
            updated_at: '2026-10-30T20:00:00+08:00',
            rows: 25,
            error: null,
          },
        ],
      },
    })
  })
  await page.goto('/')
  await page.getByRole('button', { name: '数据同步状态', exact: true }).click()
  await expect(page.getByRole('dialog').getByText('行业动量', { exact: true }).first()).toBeVisible(
    { timeout: 12000 },
  )
  await expect(page.getByRole('dialog')).toContainText('已就绪')
})
