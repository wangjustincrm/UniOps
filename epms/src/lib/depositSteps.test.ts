import { describe, expect, it } from 'vitest'
import type { ApiEvent } from '@/services/pr'
import {
  DEPOSIT_SETTLED_STEP, depositRefundSteps, returnedReasonFromNotes,
} from './depositSteps'

const ev = (action: string, over: Partial<ApiEvent> = {}): ApiEvent => ({
  id: action, step_idx: 0, action, actor_id: 'u1', actor_role: 'finance_bp',
  actor_name: 'TEST Finance BP', comment: null, created_at: '2026-11-27T15:00:00Z', kind: 'manual', ...over,
})

describe('depositRefundSteps (ISS-0270, AGR-093 / AGR-094)', () => {
  it('waiting for Finance: the Finance step is open with the deposit wording', () => {
    const s = depositRefundSteps({ status: 'submitted' }, [])
    expect(s.map((x) => x.label)).toEqual(['Finance BP Confirmation', 'Deposit Refund Confirmed (no payment)'])
    expect(s[0].status).toBe('active')
    expect(s[0].note).toContain('confirm the refund has been received')
    expect(s[0].note).not.toContain('credit note')
    expect(s[1].status).toBe('pending')
  })

  it('returned: keeps its own two steps and shows who, when and why on the Finance step', () => {
    const s = depositRefundSteps(
      { status: 'rejected', notes: 'Returned by Finance: Not on the bank statement yet' },
      [ev('refund_returned', { comment: 'Not on the bank statement yet' })],
    )
    expect(s).toHaveLength(2)
    expect(s[0]).toMatchObject({
      label: 'Finance BP Confirmation', status: 'rejected', badge: 'Returned by Finance',
      actor: 'TEST Finance BP', date: '2026-11-27T15:00:00Z', note: 'Not on the bank statement yet',
    })
    expect(s[1].status).toBe('pending')
  })

  it('returned before the event existed: the reason still comes from the notes', () => {
    const s = depositRefundSteps({ status: 'rejected', notes: 'mine\nReturned by Finance: wrong amount' }, [])
    expect(s[0].status).toBe('rejected')
    expect(s[0].note).toBe('wrong amount')
    expect(s[0].actor).toBeUndefined()
  })

  it('confirmed: Finance step done with the confirmer, deposit settled on the reconcile date', () => {
    const s = depositRefundSteps({ status: 'processed', paid_on: '2026-11-27' }, [ev('refund_confirmed')])
    expect(s[0]).toMatchObject({ status: 'done', actor: 'TEST Finance BP' })
    expect(s[1]).toMatchObject({ status: 'done', date: '2026-11-27', dateOnly: true })
  })

  it('confirmed before the event existed: falls back to who settled the deposit', () => {
    const s = depositRefundSteps({ status: 'processed' }, [],
      { settled_by_name: 'Old Confirmer', settled_at: '2026-11-19T10:00:00Z' })
    expect(s[0]).toMatchObject({ actor: 'Old Confirmer', date: '2026-11-19T10:00:00Z' })
  })

  it('no step is named after a prepayment', () => {
    for (const status of ['submitted', 'processed', 'rejected'] as const) {
      for (const step of depositRefundSteps({ status }, [])) expect(step.label).not.toMatch(/Prepayment/)
    }
  })
})

describe('returnedReasonFromNotes', () => {
  it('takes the last Return line', () => {
    expect(returnedReasonFromNotes('Returned by Finance: a\nReturned by Finance: b')).toBe('b')
    expect(returnedReasonFromNotes('nothing here')).toBeUndefined()
    expect(returnedReasonFromNotes(undefined)).toBeUndefined()
  })
})

describe('deposit PA settlement step name (ISS-0270 point 5, decision 2026-11-27)', () => {
  it('is "Deposit Settled" — shown as "Deposit Settled — <name>"', () => {
    expect(DEPOSIT_SETTLED_STEP).toBe('Deposit Settled')
  })
})
