import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { Coins } from 'lucide-react'
import { expect, it } from 'vitest'
import { CollectionOutcomeContext, CollectionOutcomeLight } from './CollectionOutcome'
import { ModuleSwitch } from './ModuleSwitch'

it('renders an accessible non-color-only lamp directly after the unchanged tab label', () => {
  const html = renderToStaticMarkup(
    <CollectionOutcomeContext.Provider
      value={{
        data: {
          items: {
            'dividend-selection': {
              outcome: 'failed',
              finished_at: '2026-11-18T12:00:00+08:00',
              trigger: 'manual',
            },
          },
        },
        unavailable: false,
      }}
    >
      <MemoryRouter>
        <ModuleSwitch
          label="业绩选股"
          items={[
            {
              id: 'dividend-bank',
              name: '银行',
              description: '银行选股',
              icon: Coins,
              href: '/dividend-selection?method=bank',
            },
          ]}
        />
      </MemoryRouter>
    </CollectionOutcomeContext.Provider>,
  )
  expect(html).toContain('aria-label="银行"')
  expect(html).toContain('<strong>银行<span class="collection-outcome collection-outcome--failed"')
  expect(html).toContain('role="img"')
  expect(html).toContain('aria-label="最近一次已结束手动采集：失败；')
  expect(html).toContain('data-collection-key="dividend-selection" data-symbol="!"></span>')
  expect(html.replace(/<[^>]+>/g, '')).toBe('银行')
})

it('renders neutral when no completion exists, or the status endpoint is unavailable', () => {
  expect(renderToStaticMarkup(<CollectionOutcomeLight moduleKey="cash-cow" />)).toContain(
    '尚无已完成采集记录',
  )
  const html = renderToStaticMarkup(
    <CollectionOutcomeContext.Provider
      value={{
        data: {
          items: {
            'cash-cow': {
              outcome: 'success',
              finished_at: '2026-11-18T12:00:00+08:00',
              trigger: 'scheduled',
            },
          },
        },
        unavailable: true,
      }}
    >
      <CollectionOutcomeLight moduleKey="cash-cow" />
    </CollectionOutcomeContext.Provider>,
  )
  expect(html).toContain('collection-outcome--unknown')
  expect(html).not.toContain('collection-outcome--success')
})

it.each([
  ['success', false, 'success'],
  ['failed', false, 'failed'],
  ['partial', false, 'failed'],
  ['running', false, 'running'],
  ['missing', false, 'unknown'],
  ['success', true, 'unknown'],
] as const)(
  'groups the latest commodity outcomes into one light: %s, unavailable=%s',
  (outcome, unavailable, tone) => {
    const item = {
      outcome: 'success' as const,
      finished_at: '2026-11-18T12:00:00+08:00',
      trigger: 'scheduled' as const,
    }
    const html = renderToStaticMarkup(
      <CollectionOutcomeContext.Provider
        value={{
          data: {
            items: {
              'commodities-a00': item,
              ...(outcome === 'missing'
                ? {}
                : {
                    'commodities-cci':
                      outcome === 'running' ? { ...item, running: true } : { ...item, outcome },
                  }),
            },
          },
          unavailable,
        }}
      >
        <MemoryRouter>
          <ModuleSwitch
            tabs
            label="大宗商品"
            items={[
              {
                id: 'feed',
                name: '报价',
                description: '报价',
                icon: Coins,
                collectionKey: 'combined-commodities',
                collectionMembers: [
                  { key: 'commodities-a00', name: 'A00' },
                  { key: 'commodities-cci', name: 'CCI' },
                ],
              },
              { id: 'settings', name: '配置', description: '登录', icon: Coins },
            ]}
          />
        </MemoryRouter>
      </CollectionOutcomeContext.Provider>,
    )
    expect(html.match(/data-collection-key=/g)).toHaveLength(1)
    expect(html).toContain(
      `<strong>报价<span class="collection-outcome collection-outcome--${tone}"`,
    )
    expect(html).toContain('data-collection-key="combined-commodities"')
    expect(html).toMatch(/aria-label="A00：[^"]+；CCI：[^"]+"/)
    expect(html).toContain('<strong>配置</strong>')
  },
)
