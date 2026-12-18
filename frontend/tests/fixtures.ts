import { test as base } from '@playwright/test'
export { expect } from '@playwright/test'
export type { Page, Route } from '@playwright/test'

export const adminSession = {
  user: { id: 'admin', username: 'admin', role: 'admin', enabled: true, created_at: 0 },
  csrf_token: 'test-csrf',
  configured: true,
  https_required: false,
}

// Feature regressions run as a signed-in administrator. accounts.spec.ts exercises
// anonymous/login/read-only/revoked states explicitly by overriding this mock.
export const test = base.extend({
  page: async ({ page }, use) => {
    // Register first so explicit test routes take precedence. A synthetic
    // session has no server cookie. Never forward its requests to a live API.
    if (process.env.E2E_REAL_DATA !== '1') {
      await page.route('**/api/v1/**', (route) =>
        route.fulfill({ status: 503, json: { detail: '测试未配置此接口' } }),
      )
    }
    await page.route('**/api/auth/**', (route) => route.fulfill({ json: adminSession }))
    // The shared cache poll must use the same synthetic session as the page.
    // Cache-specific tests register their own higher-priority route afterwards.
    await page.route('**/api/v1/cache/status', (route) =>
      route.fulfill({
        json: {
          enabled: true,
          refreshing: false,
          manual_enabled: true,
          auto_refresh: true,
          daily_time: '07:00',
          timezone: 'Asia/Shanghai',
          modules: [],
        },
      }),
    )
    await page.route('**/api/v1/collection-outcomes', (route) =>
      route.fulfill({ json: { items: {} } }),
    )
    await page.route('**/api/v1/collection-outcomes/history?**', (route) =>
      route.fulfill({ json: { items: [] } }),
    )
    await use(page)
  },
})
