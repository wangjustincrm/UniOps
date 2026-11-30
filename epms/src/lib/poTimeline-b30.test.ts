import { describe, expect, it } from 'vitest'
import { poCreatorLabel } from './poTimeline'
import { depositRefundSteps } from './depositSteps'

// ISS-0273 point 1: the PO timeline's first step names who created the PO.
describe('PO timeline creator (ISS-0273)', () => {
  const live = [{ kind: 'manual' as const }]

  it('names the EPMS user who created the PO', () => {
    expect(poCreatorLabel({ name: 'TEST Procurement' }, live)).toBe('TEST Procurement')
    expect(poCreatorLabel({ name: 'TEST Procurement' }, [])).toBe('TEST Procurement')
  })

  it('reads "NC import" for a PO mirrored from NC', () => {
    expect(poCreatorLabel({ name: 'NC Sync', fromNc: true }, [])).toBe('NC import')
  })

  it('keeps the role only for a PO from the PMS history import', () => {
    expect(poCreatorLabel({ name: 'Farshid Mohammadi' }, [{ kind: 'manual' as const, reconstructed: true }])).toBeUndefined()
    expect(poCreatorLabel({ name: 'Brian Gordon' }, [{ kind: 'imported' as const }])).toBeUndefined()
  })
})

// ISS-0273 point 2: the waiting Finance BP Confirmation names its holders.
describe('deposit refund Finance BP Confirmation names who holds it (ISS-0273)', () => {
  it('shows the holders while the refund waits', () => {
    const [finance] = depositRefundSteps(
      { status: 'submitted', notes: undefined, paid_on: undefined, settlement_waiting_on: 'Amy BP, Zed BP' }, [], null)
    expect(finance.actor).toBe('Amy BP, Zed BP')
    expect(finance.status).toBe('active')
  })
})