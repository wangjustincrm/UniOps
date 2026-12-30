import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { GR_STATUS_FILTERS, grStatusBadge } from './grStatus'

// ISS-0368: one rejected GR blanked the whole Goods Receipt list.
describe('GR list status badge (ISS-0368)', () => {
  it('shows a rejected receipt', () => {
    expect(grStatusBadge('rejected')).toEqual({ label: 'Rejected', variant: 'danger' })
  })

  it('falls back to a neutral badge for a status it does not know', () => {
    expect(grStatusBadge('on_hold')).toEqual({ label: 'On hold', variant: 'neutral' })
    expect(grStatusBadge('')).toEqual({ label: 'Unknown', variant: 'neutral' })
  })

  it('keeps the labels it had', () => {
    expect(['pending_ack', 'collection_pending', 'collected', 'confirmed', 'discrepancy', 'cancelled']
      .map((s) => grStatusBadge(s).label)).toEqual([
      'Pending Acknowledgement', 'Collection Pending', 'Collected', 'Confirmed', 'Discrepancy', 'Cancelled',
    ])
  })

  it('offers Rejected in the filter', () => {
    expect(GR_STATUS_FILTERS.map((f) => f.value)).toContain('rejected')
  })

  it('the list page uses both and no lookup of its own', () => {
    const src = fs.readFileSync(path.join(__dirname, '../pages/gr/GrListPage.tsx'), 'utf8')
    expect(src).toContain('grStatusBadge(status)')
    expect(src).toContain('GR_STATUS_FILTERS.map(')
    expect(src).not.toContain('GR_STATUS_CONFIG')
  })
})
