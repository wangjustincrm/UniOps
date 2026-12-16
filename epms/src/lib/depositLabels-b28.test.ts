import { describe, expect, it } from 'vitest'
import type { ApiEvent } from '@/services/pr'
import { statusLabel } from '@/components/ui/badge'
import { historyLine } from './approvalHistory'

const ev = (action: string, over: Partial<ApiEvent> = {}): ApiEvent => ({
  id: action, step_idx: 0, action, actor_id: 'u1', actor_role: 'finance_bp',
  actor_name: 'TEST Finance BP', comment: null, created_at: '2026-11-27T15:00:00Z', kind: 'manual', ...over,
})

describe('Audit History rows of a deposit agreement (ISS-0276 point 3)', () => {
  it('reads the new actions as words, PA kept upper case', () => {
    const row = (action: string, comment: string) =>
      historyLine(ev(action, { actor_role: 'requester', actor_name: 'TEST Requester', comment }))
    expect(row('attachment_added', 'DEP-AGREEMENT-2.pdf')).toEqual({
      action: 'attachment added', role: 'by requester', actorName: 'TEST Requester', note: 'DEP-AGREEMENT-2.pdf' })
    expect(row('attachment_removed', 'DEP-AGREEMENT-1.pdf').action).toBe('attachment removed')
    expect(row('deposit_pa_created', 'PA-20261127-0001 — 500.00 CAD').action).toBe('deposit PA created')
  })
})

describe('status labels on the Deposit card (ISS-0270 point 3)', () => {
  it('a paid PA reads "Processed", as on the PA pages', () => {
    expect(statusLabel('processed')).toBe('Processed')
    expect(statusLabel('rejected')).toBe('Rejected')
  })
})
