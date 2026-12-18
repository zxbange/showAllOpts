import { it, expect } from 'vitest'
import { parseDesk } from './Desk'
import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { Finder } from './Finder'
it('only stores known non-personal destinations', () => {
  const prefs = parseDesk(
    JSON.stringify({
      pins: [
        '/personal-holdings',
        '/valuation-ruler',
        '/valuation-ruler',
        '/system-configuration',
        '//example.com',
        '/institution-ownership?code=123',
      ],
      mask: true,
    }),
  )
  expect(prefs.pins).toEqual(['/valuation-ruler'])
  expect(prefs.mask).toBe(true)
  expect(parseDesk('broken').pins).toEqual([])
})
it('renders the four primary mobile actions without loading private routes', () => {
  const html = renderToStaticMarkup(
    <MemoryRouter>
      <Finder />
    </MemoryRouter>,
  )
  expect(html).toContain('首页')
  expect(html).toContain('看板')
  expect(html).toContain('研究')
  expect(html).toContain('我的')
  expect(html).not.toContain('个人持仓')
})
