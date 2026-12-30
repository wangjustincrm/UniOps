import { describe, expect, it } from 'vitest'
import { AGREEMENT_TYPE_TIPS, depositPaBlockReasons, lastAdmissibleDay } from './agreements'

// `today` is passed explicitly so the assertions do not depend on when the
// suite runs.

const agr = (over: Partial<{ status: string; valid_to: string; grace_days: number }> = {}) => ({
  status: 'active', valid_to: '2026-11-17', grace_days: 0, ...over,
}) as Parameters<typeof depositPaBlockReasons>[0]

describe('lastAdmissibleDay', () => {
  it('adds the grace days to valid-to as calendar days', () => {
    expect(lastAdmissibleDay({ valid_to: '2026-11-17', grace_days: 0 })).toBe('2026-11-17')
    expect(lastAdmissibleDay({ valid_to: '2026-11-17', grace_days: 30 })).toBe('2026-12-17')
    expect(lastAdmissibleDay({ valid_to: '2026-12-31', grace_days: 1 })).toBe('2027-01-01')
    expect(lastAdmissibleDay({ valid_to: '2028-02-28', grace_days: 1 })).toBe('2028-02-29')
  })
})

describe('depositPaBlockReasons (AGR-095 / AGR-012)', () => {
  it('is empty for an active agreement inside its window with an attachment', () => {
    expect(depositPaBlockReasons(agr(), 1, '2026-11-17')).toEqual([])
  })

  it('blocks an agreement still labelled active once today is past valid-to + grace (ISS-0275)', () => {
    const r = depositPaBlockReasons(agr(), 1, '2026-11-18')
    expect(r).toHaveLength(1)
    expect(r[0]).toContain('ended on 2026-NOV-17')
    expect(r[0]).toContain('grace 0 days')
  })

  it('allows an expired agreement still inside its grace window', () => {
    expect(depositPaBlockReasons(agr({ status: 'expired', grace_days: 30 }), 1, '2026-12-17')).toEqual([])
    expect(depositPaBlockReasons(agr({ status: 'expired', grace_days: 30 }), 1, '2026-12-18')).toHaveLength(1)
  })

  it('names the status of an agreement that is not approved', () => {
    const r = depositPaBlockReasons(agr({ status: 'draft' }), 1, '2026-11-01')
    expect(r).toHaveLength(1)
    expect(r[0]).toMatch(/^The agreement is Draft/)
  })

  it('a Draft past valid-to + grace lists Draft, ended AND no attachment — no else-if (ISS-0452 E)', () => {
    const r = depositPaBlockReasons(agr({ status: 'draft', valid_to: '2026-12-01', grace_days: 5 }), 0, '2026-12-22')
    expect(r).toHaveLength(3)
    expect(r[0]).toMatch(/^The agreement is Draft/)
    expect(r[1]).toContain('ended on 2026-DEC-01')
    expect(r[2]).toContain('No attachment')
  })

  it('lists every unmet condition — not admissible AND no attachment (ISS-0276)', () => {
    const r = depositPaBlockReasons(agr({ status: 'draft' }), 0, '2026-11-01')
    expect(r).toHaveLength(2)
    expect(r[1]).toContain('No attachment')
    expect(depositPaBlockReasons(agr(), 0, '2026-11-01')).toEqual([r[1]])
  })
})

describe('AGREEMENT_TYPE_TIPS (§3.17.1, AGR-032)', () => {
  const all = (t: keyof typeof AGREEMENT_TYPE_TIPS) => AGREEMENT_TYPE_TIPS[t].join(' ')

  it('no type says every matched invoice is a legacy settlement needing a reason (ISS-0233)', () => {
    for (const t of Object.keys(AGREEMENT_TYPE_TIPS) as (keyof typeof AGREEMENT_TYPE_TIPS)[]) {
      expect(all(t)).not.toMatch(/legacy settlement/i)
    }
  })

  it('only the house account asks for receipts or a settle-without-receipts reason', () => {
    expect(all('house_account')).toMatch(/Settle without receipt evidence/)
    expect(all('recurring')).not.toMatch(/Settle without receipt evidence/)
    expect(all('milestone')).not.toMatch(/Settle without receipt evidence/)
  })

  it('deposit tips talk about no invoices / no Not to Exceed and the attachment needed to submit (ISS-0276)', () => {
    const d = all('deposit')
    expect(d).toMatch(/No invoices and no Not to Exceed/)
    expect(d).toMatch(/required to submit/)
    expect(d).not.toMatch(/warning only/)
    expect(d).not.toMatch(/invoice dated/)
  })
})
