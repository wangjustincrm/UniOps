import { describe, expect, it } from 'vitest'
import { signoffHistoryRows, signoffTimelineSteps } from './poTimeline'
import type { ApprovalStep } from '@/types'
import type { PoSignoffStep } from '@/services/po'

// ISS-0235: an NC-mirrored PO is signed off, not approved through the PO chain.
const created: ApprovalStep = { id: 'created', role: 'Procurement Officer', actorName: 'NC import', status: 'completed', action: 'Created' }
const step = (id: string, label: string, signed?: { by: string; at: string }): PoSignoffStep => ({
  id, role: id, label, sig_slot: null, holder_count: 1, holders_without_signature: [],
  signed_by_name: signed?.by ?? null, signed_at: signed?.at ?? null,
})
const pm = (s?: { by: string; at: string }) => step('purchasing_manager', 'Purchasing Manager', s)
const opm = (s?: { by: string; at: string }) => step('opm', 'Operations Manager', s)

describe('NC PO timeline shows the sign-off steps (ISS-0235)', () => {
  it('lists the creation step and the two sign-off steps, not the PO approval chain', () => {
    const steps = signoffTimelineSteps({ status: 'draft', step_idx: 0, steps: [pm(), opm()] }, created)
    expect(steps.map((s) => s.role)).toEqual(['Procurement Officer', 'Purchasing Manager', 'Operations Manager'])
    expect(steps[1].status).toBe('pending')
    expect(steps[1].note).toBe('Sign-off not started')
  })

  it('marks the step waiting for a signature as current', () => {
    const steps = signoffTimelineSteps(
      { status: 'in_review', step_idx: 1, steps: [pm({ by: 'TEST PM', at: '2026-11-06T15:00:00Z' }), opm()] }, created)
    expect(steps[1]).toMatchObject({ status: 'completed', actorName: 'TEST PM', action: 'Signed' })
    expect(steps[2].status).toBe('current')
  })

  it('shows both steps signed once sign-off is complete', () => {
    const steps = signoffTimelineSteps({ status: 'approved', step_idx: 2, steps: [
      pm({ by: 'TEST PM', at: '2026-11-06T15:00:00Z' }), opm({ by: 'TEST OPM', at: '2026-11-06T16:00:00Z' })] }, created)
    expect(steps.slice(1).every((s) => s.status === 'completed' && s.action === 'Signed')).toBe(true)
  })

  it('shows a returned sign-off at the step that returned it', () => {
    const steps = signoffTimelineSteps({ status: 'returned', step_idx: 0, steps: [pm(), opm()] }, created)
    expect(steps[1].status).toBe('returned')
    expect(steps[2].status).toBe('pending')
  })
})

describe('NC PO History lists the sign-off actions (ISS-0235)', () => {
  const at = (h: number) => `2026-11-06T${String(h).padStart(2, '0')}:00:00Z`
  it('keeps raise, sign, return and cancel; leaves notes to the panel', () => {
    const rows = signoffHistoryRows([
      { action: 'submit', actor_name: 'TEST Procurement', actor_role: 'procurement_officer', comment: 'Please sign', at: at(10) },
      { action: 'return', actor_name: 'TEST PM', actor_role: 'purchasing_manager', comment: 'Wrong price', at: at(11) },
      { action: 'note', actor_name: 'TEST Procurement', actor_role: 'procurement_officer', comment: 'Fixed', at: at(12) },
      { action: 'approve', actor_name: 'TEST PM', actor_role: 'purchasing_manager', comment: null, at: at(13) },
      { action: 'cancel', actor_name: 'TEST Procurement', actor_role: 'procurement_officer', comment: null, at: at(14) },
    ])
    expect(rows.map((r) => r.action)).toEqual(['Sign-off raised', 'Sign-off returned', 'Signed', 'Sign-off cancelled'])
    expect(rows[1]).toMatchObject({ role: 'by purchasing manager', actorName: 'TEST PM', note: 'Wrong price', at: at(11) })
  })
})
