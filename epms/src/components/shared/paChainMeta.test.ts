import { describe, expect, it } from 'vitest'
import { paChainMeta } from './paChainMeta'

const numbers = new Map([['pp-1', 'PA-20261106-0014']])
const pa = (pa_type: string, prepayment_pa_id: string | null = null) =>
  ({ payment_amount: '113.00', currency: 'CAD', pa_type, prepayment_pa_id })

describe('paChainMeta (ISS-0258)', () => {
  it('names the prepayment a settlement PA closes', () => {
    const m = paChainMeta(pa('settlement', 'pp-1'), numbers)
    expect(m.text).toMatch(/· Settlement of$/)
    expect(m.ref).toBe('PA-20261106-0014')
  })

  it('names the prepayment a balance PA closes', () => {
    const m = paChainMeta(pa('balance', 'pp-1'), numbers)
    expect(m.text).toMatch(/· Balance of$/)
    expect(m.ref).toBe('PA-20261106-0014')
  })

  it('still says Settlement when the prepayment is not in this chain', () => {
    const m = paChainMeta(pa('settlement', 'pp-9'), numbers)
    expect(m.text).toMatch(/· Settlement$/)
    expect(m.ref).toBeUndefined()
  })

  it('keeps the Prepayment label and leaves a regular PA as the amount only', () => {
    expect(paChainMeta(pa('prepayment'), numbers).text).toMatch(/· Prepayment$/)
    expect(paChainMeta(pa('regular'), numbers).text).not.toContain('·')
  })
})
