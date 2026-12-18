import { it, expect } from 'vitest'
import { affectedModules } from './useResource'
it('invalidates only relevant report dependencies', () => {
  expect(affectedModules(['market-sentiment', 'growth-dividend'], ['market-sentiment'])).toBe(true)
  expect(affectedModules('industry-momentum', ['etf-momentum'])).toBe(false)
  expect(affectedModules(undefined, ['etf-momentum'])).toBe(false)
})
