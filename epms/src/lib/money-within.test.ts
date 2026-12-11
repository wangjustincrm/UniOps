import { describe, expect, it } from 'vitest'
import { withinOneCent } from './money'

describe('withinOneCent (INV-MATCH-002)', () => {
  it.each([[100, 99.99], [99.99, 100], [200, 199.99], [50, 49.99], [1130.1, 1130.11], [8, 8]])(
    '%d and %d are equal', (a, b) => expect(withinOneCent(a, b)).toBe(true))
  it.each([[100, 99.98], [100, 100.02], [0, 0.02]])(
    '%d and %d are not', (a, b) => expect(withinOneCent(a, b)).toBe(false))
})
