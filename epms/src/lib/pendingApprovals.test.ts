import { describe, expect, it } from 'vitest'
import { moreApprovalsText } from '@/lib/pendingApprovals'

describe('Pending Approvals panel (ISS-0387)', () => {
  it('says when the card counts more than the panel lists', () => {
    expect(moreApprovalsText(8, 12)).toBe('Showing 8 of 12')
    expect(moreApprovalsText(8, 8)).toBeNull()
    expect(moreApprovalsText(3, undefined)).toBeNull()
  })
})
