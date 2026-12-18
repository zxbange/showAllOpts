import { expect, type Page } from './fixtures'
export async function directory(page: Page) {
  if ((page.viewportSize()?.width ?? 1440) > 700)
    return page.getByRole('navigation', { name: '主导航' })
  const dialog = page.getByRole('dialog', { name: '研究目录' })
  if (!(await dialog.isVisible()))
    await page
      .getByRole('navigation', { name: '主导航' })
      .getByRole('button', { name: '研究', exact: true })
      .click()
  return dialog.getByRole('navigation', { name: '模块目录' })
}
export async function activeEntry(page: Page, name: string) {
  const nav = await directory(page)
  await expect(nav.getByRole('link', { name, exact: true })).toHaveAttribute('aria-current', 'page')
  if ((page.viewportSize()?.width ?? 1440) <= 700)
    await page.getByRole('button', { name: '关闭搜索' }).click()
}
