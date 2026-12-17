import { expect, test } from './fixtures'

test('platform cards use monitor state, one scan, automatic completion, logout and cancellation', async ({
  page,
}) => {
  const status = {
    enabled: false,
    authors: [],
    counts: {},
    browser_login_available: true,
    token_configured: false,
    chat_id_configured: false,
    weibo_cookie_configured: false,
    xueqiu_cookie_configured: true,
    last_check: null,
    next_check: null,
  }
  type State = {
    id?: string
    state: string
    message: string
    image?: boolean
    session: {
      state: string
      source?: string
      pause_reason_code?: string
      verification_pending?: boolean
    }
  }
  const jobs: Record<string, State> = {
    weibo: { state: 'idle', message: '未登录', session: { state: 'logged_out' } },
    xueqiu: { state: 'success', message: '旧扫码结果', session: { state: 'normal' } },
  }
  let starts = 0
  let clicks = 0
  let scrolls = 0
  await page.route('**/api/v1/**', async (route) => {
    const request = route.request(),
      path = new URL(request.url()).pathname
    if (!path.includes('/social-monitor'))
      return route.fulfill({ status: 503, json: { detail: '测试' } })
    if (path.includes('/browser/')) {
      expect(request.headers()['x-browser-login-key']).toBeUndefined()
      if (request.method() === 'POST') expect(request.headers()['x-csrf-token']).toBe('test-csrf')
      const platform = path.includes('/xueqiu/') ? 'xueqiu' : 'weibo'
      if (path.endsWith('/start')) {
        starts++
        jobs[platform] = {
          id: 'a'.repeat(32),
          state: 'waiting',
          message: '等待扫码',
          image: true,
          session: { state: 'logged_out' },
        }
      } else if (path.endsWith('/logout')) {
        jobs[platform] = { state: 'idle', message: '未登录', session: { state: 'logged_out' } }
      } else if (path.endsWith('/action')) {
        const action = request.postDataJSON().action
        if (action === 'click') {
          clicks++
          jobs[platform] = { ...jobs[platform], image: false, message: '登录页正在跳转' }
        } else if (action === 'scroll_down') {
          scrolls++
        } else {
          expect(action).toBe('cancel')
          jobs[platform] = {
            state: 'cancelled',
            message: '已取消',
            session: { state: 'logged_out' },
          }
        }
      } else if (path.includes('/image/')) {
        return route.fulfill({
          contentType: 'image/png',
          body: Buffer.from(
            'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII=',
            'base64',
          ),
        })
      }
      return route.fulfill({ json: jobs[platform] })
    }
    return route.fulfill({
      json: path.endsWith('/posts') ? { total: 0, page: 1, items: [] } : status,
    })
  })
  await page.goto('/social-monitor')
  await page.getByRole('tab', { name: '平台登录' }).click()
  const card = (name: string) =>
    page
      .locator('.social-browser-card')
      .filter({ has: page.getByRole('heading', { name, exact: true }) })
  const weibo = card('微博'),
    xueqiu = card('雪球')
  await expect(xueqiu.getByRole('status')).toHaveText('扫码登录成功')
  await expect(xueqiu.getByRole('button', { name: '扫码登录', exact: true })).toHaveCount(0)
  await expect(xueqiu.getByRole('button', { name: '退出登录' })).toBeVisible()
  await expect(page.getByRole('button', { name: '隐藏登录窗口' })).toHaveCount(0)
  await weibo.getByRole('button', { name: '扫码登录', exact: true }).dblclick()
  await expect(weibo.getByAltText('微博官方登录画面')).toBeVisible({ timeout: 2500 })
  expect(starts).toBe(1)
  const screen = weibo.getByRole('button', { name: '操作微博官方登录画面' })
  await screen.click()
  await expect(weibo.getByRole('status')).toHaveText('登录页正在跳转')
  await expect(screen).toBeDisabled()
  await expect(weibo.getByAltText('微博官方登录画面')).toBeVisible()
  expect(clicks).toBe(1)
  jobs.weibo = { ...jobs.weibo, image: true, message: '等待扫码' }
  await expect(screen).toBeEnabled()
  await weibo.getByRole('button', { name: '向下滚动' }).click()
  await expect.poll(() => scrolls).toBe(1)
  jobs.weibo = {
    id: 'a'.repeat(32),
    state: 'success',
    message: '登录正常',
    session: { state: 'normal' },
  }
  await expect(weibo.getByRole('status')).toHaveText('扫码登录成功')
  await expect(weibo.getByAltText('微博官方登录画面')).toHaveCount(0)
  await expect(weibo.getByRole('button', { name: '扫码登录', exact: true })).toHaveCount(0)
  page.once('dialog', (dialog) => dialog.accept())
  await weibo.getByRole('button', { name: '退出登录' }).click()
  await expect(weibo.getByRole('status')).toHaveText('未登录')
  await weibo.getByRole('button', { name: '扫码登录', exact: true }).click()
  await expect(weibo.getByAltText('微博官方登录画面')).toBeVisible()
  await weibo.getByRole('button', { name: '取消扫码' }).click()
  await expect(weibo.getByAltText('微博官方登录画面')).toHaveCount(0)
  await expect(weibo.getByRole('button', { name: '扫码登录', exact: true })).toBeVisible()
  expect(starts).toBe(2)
  // A successful scan is not a successful grab. A pending check cannot hide an active pause.
  jobs.xueqiu = {
    state: 'success',
    message: '登录正常',
    session: {
      state: 'restricted',
      source: 'scan',
      pause_reason_code: 'captcha_required',
      verification_pending: true,
    },
  }
  await expect(xueqiu.getByRole('status')).toHaveText('扫码登录成功')
  await expect(xueqiu.getByText('采集验证：已暂停，平台要求人工安全验证')).toBeVisible()
  await expect(xueqiu.getByRole('link', { name: '雪球官方页面' })).toHaveAttribute(
    'href',
    'https://xueqiu.com/',
  )
  await expect(xueqiu.getByAltText('雪球官方登录画面')).toHaveCount(0)
  expect(starts).toBe(2)

  jobs.xueqiu = {
    state: 'success',
    message: '登录正常',
    session: { state: 'normal', source: 'scan', verification_pending: true },
  }
  await expect(xueqiu.getByText('采集验证：等待抓取验证')).toBeVisible()
  await expect(xueqiu.getByRole('link', { name: '雪球官方页面' })).toHaveCount(0)

  jobs.xueqiu = {
    state: 'success',
    message: '登录正常',
    session: { state: 'normal', source: 'monitor' },
  }
  await expect(xueqiu.getByText('采集验证：登录凭据已通过抓取验证')).toBeVisible()

  jobs.xueqiu = { state: 'success', message: '登录正常', session: { state: 'expired' } }
  await expect(xueqiu.getByText('采集验证：登录已失效，请重新扫码')).toBeVisible()
  await expect(xueqiu.getByRole('button', { name: '扫码登录', exact: true })).toBeVisible()
})

test('a late status response cannot reopen a cancelled scan', async ({ page }) => {
  const initial = { state: 'idle', message: '未登录', session: { state: 'logged_out' } }
  let state: Record<string, unknown> = initial
  let hold = false,
    held = false
  let release: () => void = () => {}
  const delayed = new Promise<void>((resolve) => {
    release = resolve
  })
  await page.route('**/api/v1/**', async (route) => {
    const path = new URL(route.request().url()).pathname
    if (!path.includes('/social-monitor'))
      return route.fulfill({ status: 503, json: { detail: '测试' } })
    if (path.includes('/browser/xueqiu/')) return route.fulfill({ json: initial })
    if (path.includes('/browser/weibo/')) {
      if (path.endsWith('/start')) {
        state = {
          id: 'b'.repeat(32),
          state: 'waiting',
          message: '等待扫码',
          image: false,
          session: { state: 'logged_out' },
        }
      } else if (path.endsWith('/action')) state = initial
      const snapshot = state
      if (path.endsWith('/status') && hold) {
        hold = false
        held = true
        await delayed
      }
      return route.fulfill({ json: snapshot })
    }
    return route.fulfill({
      json: path.endsWith('/posts')
        ? { total: 0, page: 1, items: [] }
        : {
            enabled: false,
            authors: [],
            counts: {},
            browser_login_available: true,
          },
    })
  })
  try {
    await page.goto('/social-monitor')
    await page.getByRole('tab', { name: '平台登录' }).click()
    const weibo = page
      .locator('.social-browser-card')
      .filter({ has: page.getByRole('heading', { name: '微博', exact: true }) })
    await weibo.getByRole('button', { name: '扫码登录', exact: true }).click()
    hold = true
    await expect.poll(() => held, { timeout: 10000 }).toBe(true)
    await weibo.getByRole('button', { name: '取消扫码' }).click()
    await expect(weibo.getByRole('status')).toHaveText('未登录')
    release()
    await expect(weibo.getByRole('button', { name: '扫码登录', exact: true })).toBeVisible()
    await expect(weibo.getByRole('button', { name: '取消扫码' })).toHaveCount(0)
  } finally {
    release()
  }
})

test('Xueqiu keeps the same official frame after scan until collection succeeds', async ({
  page,
}) => {
  const id = 'c'.repeat(32)
  let collected = false
  let checks = 0
  await page.route('**/api/v1/**', async (route) => {
    const path = new URL(route.request().url()).pathname
    if (!path.includes('/social-monitor'))
      return route.fulfill({ status: 503, json: { detail: '测试' } })
    if (path.includes('/browser/weibo/'))
      return route.fulfill({
        json: { state: 'idle', message: '未登录', session: { state: 'logged_out' } },
      })
    if (path.includes('/browser/xueqiu/image/')) {
      return route.fulfill({
        contentType: 'image/png',
        body: Buffer.from(
          'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII=',
          'base64',
        ),
      })
    }
    if (path.includes('/browser/xueqiu/')) {
      if (path.endsWith('/action')) {
        expect(route.request().postDataJSON()).toMatchObject({ id, action: 'check' })
        checks++
      }
      return route.fulfill({
        json: collected
          ? {
              id,
              state: 'success',
              image: false,
              window_notice: '采集成功，窗口已关闭。',
              session: { state: 'normal', source: 'monitor' },
            }
          : {
              id,
              state: 'awaiting_collection',
              image: true,
              revision: 1,
              session: {
                state: 'restricted',
                source: 'scan',
                pause_reason_code: 'captcha_required',
              },
            },
      })
    }
    return route.fulfill({
      json: path.endsWith('/posts')
        ? { total: 0, page: 1, items: [] }
        : { enabled: false, authors: [], counts: {}, browser_login_available: true },
    })
  })
  await page.goto('/social-monitor')
  await page.getByRole('tab', { name: '平台登录' }).click()
  const card = page
    .locator('.social-browser-card')
    .filter({ has: page.getByRole('heading', { name: '雪球', exact: true }) })
  const frame = card.getByAltText('雪球官方登录画面')
  await expect(card.getByRole('status')).toHaveText('扫码登录成功，官方窗口仍打开')
  await expect(frame).toBeVisible()
  await card.getByRole('button', { name: '验证完成，检查登录状态' }).click()
  await expect.poll(() => checks).toBe(1)
  await expect(frame).toBeVisible()
  collected = true
  await expect(frame).toHaveCount(0)
  await expect(card.getByText('采集成功，窗口已关闭。')).toBeVisible()
})
