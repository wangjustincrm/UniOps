import { describe, expect, it } from 'vitest'
import { NOT_EDITABLE_NOTICE, isEditableStatus, notEditablePath, notEditableText } from './notEditable'

describe('not-editable guard (PRD §3.2.2 Guard, PA-EDIT-001)', () => {
  it('only draft and returned are editable', () => {
    expect(isEditableStatus('draft')).toBe(true)
    expect(isEditableStatus('returned')).toBe(true)
    for (const s of ['pending', 'approved', 'rejected', 'cancelled', 'paid', 'closed']) {
      expect(isEditableStatus(s)).toBe(false)
    }
  })

  it('sends the user to the detail path with the notice flag', () => {
    expect(notEditablePath('/pr/abc')).toBe(`/pr/abc?notice=${NOT_EDITABLE_NOTICE}`)
  })

  it('names the document and its status', () => {
    expect(notEditableText('PR', 'Pending Approval')).toBe('This PR can no longer be edited (status: Pending Approval).')
    expect(notEditableText('PA', 'Approved')).toBe('This PA can no longer be edited (status: Approved).')
  })
})
