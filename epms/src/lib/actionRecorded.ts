// A delegate who approves, returns or rejects a document may lose sight of it
// at once: they see it only while the task is theirs, and the delegation does
// not widen who can see a document (ISS-0387). The page then refetched into
// "Not Found" — or kept the stale "Awaiting action" — and the delegate could
// not tell whether it had worked. The result is kept for the tab's session so
// the page can say the action was recorded, even after a reload.

const key = (docId: string) => `epms.actionRecorded.${docId}`

export function rememberActionRecorded(docId: string, message: string, number?: string): void {
  try {
    sessionStorage.setItem(key(docId), message)
    // The tab keeps the document number after a reload, not the id (ISS-0452).
    if (number) sessionStorage.setItem(`${key(docId)}.number`, number)
  } catch { /* storage off */ }
}

/** The number of a document whose action was recorded in this tab session. */
export function recordedNumber(docId: string | undefined): string | null {
  if (!docId) return null
  try { return sessionStorage.getItem(`${key(docId)}.number`) } catch { return null }
}

export function recordedAction(docId: string | undefined): string | null {
  if (!docId) return null
  try { return sessionStorage.getItem(key(docId)) } catch { return null }
}

/** "Your approval of PR-1 was recorded." */
export function actionRecordedText(action: 'approve' | 'return' | 'reject', number: string): string {
  const noun = { approve: 'approval', return: 'return for revision', reject: 'rejection' }[action]
  return `Your ${noun} of ${number} was recorded.`
}
