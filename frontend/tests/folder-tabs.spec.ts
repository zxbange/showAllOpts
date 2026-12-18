import { directory } from './navigation'
import { test, expect } from './fixtures'

test('three performance modules preserve URLs, stable layout, contrast and hit targets', async ({
  page,
}, info) => {
  // Measure settled colors, not intermediate hover/selection transition frames.
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.route('**/api/v1/**', (route) =>
    route.fulfill({ status: 503, json: { detail: '离线导航测试' } }),
  )
  await page.goto('/dividend-selection')
  const nav = page.getByRole('navigation', { name: '业绩选股模块切换' })
  const names = ['奶牛股', '高股息低估值（非银行业）', '高股息低估值（银行业）']
  await expect(nav.getByRole('link')).toHaveCount(3)
  expect(await nav.getByRole('link').allTextContents()).toEqual(['奶牛股', '非银行', '银行'])
  for (const name of names) await expect(nav.getByRole('link', { name, exact: true })).toBeVisible()
  await expect(
    nav.getByRole('link', { name: '高股息低估值（非银行业）', exact: true }),
  ).toHaveAttribute('aria-current', 'page')
  const initialHeight = await nav.evaluate((el) => el.getBoundingClientRect().height)
  for (const [name, method] of [
    ['高股息低估值（非银行业）', 'value'],
    ['高股息低估值（银行业）', 'bank'],
    ['高股息低估值（非银行业）', 'value'],
  ]) {
    await nav.getByRole('link', { name, exact: true }).click()
    await expect(page).toHaveURL(new RegExp(`dividend-selection\\?method=${method}$`))
    await expect(nav.locator('[aria-current="page"]')).toHaveCount(1)
    await expect(nav.getByRole('link', { name, exact: true })).toHaveAttribute(
      'aria-current',
      'page',
    )
    expect(await nav.evaluate((el) => Math.round(el.getBoundingClientRect().height))).toBeCloseTo(
      initialHeight,
      2,
    )
    await expect
      .poll(() =>
        nav.locator('.active').evaluate((el) => Math.round(el.getBoundingClientRect().height)),
      )
      .toBe(44)
    const result = await nav.evaluate((el) => {
      const luminance = (color: string) => {
        const values = color
          .match(/[\d.]+/g)!
          .slice(0, 3)
          .map(Number)
          .map((v) => {
            v /= 255
            return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4
          })
        return values[0] * 0.2126 + values[1] * 0.7152 + values[2] * 0.0722
      }
      const tabs = Array.from(el.children) as HTMLElement[]
      const active = tabs.find((t) => t.classList.contains('active'))!
      const inactive = tabs.filter((t) => t !== active)
      return {
        activeHeight: Math.round(active.getBoundingClientRect().height),
        inactiveHeights: inactive.map((t) => Math.round(t.getBoundingClientRect().height)),
        gaps: tabs
          .slice(1)
          .map((t, i) =>
            Math.round(t.getBoundingClientRect().left - tabs[i].getBoundingClientRect().right),
          ),
        colors: tabs.map((t) => getComputedStyle(t).backgroundColor),
        contrasts: tabs.map((t) => {
          const foreground = luminance(getComputedStyle(t).color),
            background = luminance(getComputedStyle(t).backgroundColor)
          return (
            (Math.max(foreground, background) + 0.05) / (Math.min(foreground, background) + 0.05)
          )
        }),
      }
    })
    expect(result.activeHeight).toBe(44)
    expect(result.inactiveHeights).toEqual([44, 44])
    expect(result.gaps.every((v) => v >= 6)).toBe(true)
    expect(new Set(result.colors).size).toBe(2)
    expect(Math.min(...result.contrasts)).toBeGreaterThanOrEqual(4.5)
  }
  for (const link of await nav.getByRole('link').all()) {
    await link.focus()
    const unobstructed = await link.evaluate((el) => {
      const text = el.querySelector('strong')!.getBoundingClientRect()
      return [text.left + 2, (text.left + text.right) / 2, text.right - 2].every((x) =>
        el.contains(document.elementFromPoint(x, (text.top + text.bottom) / 2)),
      )
    })
    expect(unobstructed).toBe(true)
  }
  await page.keyboard.press('Home')
  await expect(nav.getByRole('link', { name: '奶牛股', exact: true })).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(/cash-cow$/)
  await page.reload()
  await expect(nav.getByRole('link', { name: '奶牛股', exact: true })).toHaveAttribute(
    'aria-current',
    'page',
  )
  await page.screenshot({ path: info.outputPath('performance-navigation.png'), fullPage: true })
  await page.goBack()
  await expect(
    nav.getByRole('link', { name: '高股息低估值（非银行业）', exact: true }),
  ).toHaveAttribute('aria-current', 'page')
  await page.goForward()
  await expect(nav.getByRole('link', { name: '奶牛股', exact: true })).toHaveAttribute(
    'aria-current',
    'page',
  )
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  await page.goto('/')
  await expect(page.getByRole('link', { name: '进入高股息选股', exact: true })).toHaveCount(0)
  await page.getByRole('textbox', { name: '搜索研究模块' }).fill('高股息')
  await expect(page.locator('.research-card')).toHaveCount(1)
  const entry = page.getByRole('link', { name: '进入业绩选股', exact: true })
  await expect(entry).toHaveAttribute('href', '/cash-cow')
  await entry.click()
  await expect(page).toHaveURL(/cash-cow$/)
  await expect(nav.getByRole('link').first()).toHaveText('奶牛股')
  await expect(nav.getByRole('link').first()).toHaveAttribute('aria-current', 'page')
  await nav.getByRole('link', { name: '高股息低估值（银行业）', exact: true }).click()
  await expect(page).toHaveURL(/dividend-selection\?method=bank$/)
  for (let repeat = 0; repeat < 2; repeat += 1) {
    await (await directory(page)).getByRole('link', { name: '业绩选股', exact: true }).click()
    await expect(page).toHaveURL(/cash-cow$/)
    await expect(nav.getByRole('link').first()).toHaveAttribute('aria-current', 'page')
    await expect(nav.locator('[aria-current="page"]')).toHaveCount(1)
  }
})
