// PRD §3.2.2 (Guard) and PA-EDIT-001: opening the Edit page of a PR / PA that
// is not in draft or returned goes back to its detail page, which says why.
// The edit page adds ?notice=not-editable to the detail path; the tab key of
// a document page does not include the query (deriveTabMeta), so the detail
// tab stays one tab (ISS-0420).

export const NOT_EDITABLE_NOTICE = 'not-editable'

const EDITABLE_STATUSES = ['draft', 'returned']

export function isEditableStatus(status: string): boolean {
  return EDITABLE_STATUSES.includes(status)
}

/** "/pr/<id>" → "/pr/<id>?notice=not-editable" */
export function notEditablePath(detailPath: string): string {
  return `${detailPath}?notice=${NOT_EDITABLE_NOTICE}`
}

/** "This PR can no longer be edited (status: Pending Approval)." */
export function notEditableText(kind: 'PR' | 'PA', statusText: string): string {
  return `This ${kind} can no longer be edited (status: ${statusText}).`
}
