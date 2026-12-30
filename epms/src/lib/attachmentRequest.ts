// One reading of a refused attachment request for every attachment service
// (PR, PO, PA, GR, agreement, agreement receipt): the server's own reason —
// e.g. file-api's "Unsupported file type" or "File exceeds 25 MB limit" — in
// place of "Upload failed: 415" / "Delete failed: 500" (ISS-0410, E4).

const FALLBACK: Record<number, string> = {
  403: 'you are not allowed to change the attachments of this document.',
  404: 'the file or its document no longer exists.',
  413: 'the file is too large.',
  415: 'this file type is not accepted.',
}

async function reason(res: Response): Promise<string> {
  try {
    const body = await res.clone().json()
    const detail = body?.detail
    if (typeof detail === 'string' && detail.trim()) return detail.trim()
  } catch { /* not JSON */ }
  return FALLBACK[res.status] ?? 'the server could not complete the request. Please try again.'
}

/** The Error to throw for a failed attachment request. */
export async function attachmentFailure(
  res: Response, action: 'upload' | 'delete', filename?: string,
): Promise<Error> {
  const why = await reason(res)
  const what = action === 'upload'
    ? `${filename ? `"${filename}"` : 'The file'} could not be uploaded`
    : 'The file could not be deleted'
  return new Error(`${what}: ${why}`)
}
