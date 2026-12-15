/**
 * An error → one sentence for the screen (ISS-0350 point 11). Every module uses
 * this one instead of its own errMsg / errorMessage copy (rules-guard UI-ERR-001).
 *
 * Order: a server `detail` string (axios-style `response.data.detail`), then the
 * error's own message, then a plain string, then `fallback`.
 *
 * `accept` narrows which errors may show their own text: a module whose copy
 * showed only its API errors (`err instanceof ApiError ? err.message : fallback`)
 * passes `isApiError`, so a network or programming error still shows the
 * friendly fallback, as before.
 */
/**
 * A server `detail` as one sentence. FastAPI sends a list of {loc, msg}
 * objects for a field that fails validation; put straight into an Error it
 * read "[object Object]" (ISS-0407, ISS-0420 B4). Every module turns a detail
 * into text with this one instead of its own copy (rules-guard UI-ERR-002).
 *
 * A string is shown as it is; a validation list becomes "Field: message; …";
 * an object with its own readable `message` shows that; anything else gets
 * `fallback`.
 */
export function detailText(detail: unknown, fallback: string): string {
  if (typeof detail === 'string') return detail || fallback
  if (Array.isArray(detail)) {
    const lines = detail.flatMap((d: { loc?: unknown[]; msg?: unknown } | null) => {
      if (typeof d?.msg !== 'string') return []
      const msg = d.msg.replace(/^Value error, /, '')
      const field = Array.isArray(d.loc) ? d.loc.filter((p) => typeof p === 'string' && p !== 'body').pop() : undefined
      const label = typeof field === 'string' ? field.replace(/_/g, ' ') : ''
      return [label ? `${label[0].toUpperCase()}${label.slice(1)}: ${msg}` : msg]
    })
    return lines.join('; ') || fallback
  }
  if (detail && typeof detail === 'object' && typeof (detail as { message?: unknown }).message === 'string') {
    return (detail as { message: string }).message || fallback
  }
  return fallback
}

export function errorText(e: unknown, fallback: string, accept?: (e: unknown) => boolean): string {
  if (accept && !accept(e)) return fallback
  if (e && typeof e === 'object') {
    const anyE = e as { response?: { data?: { detail?: unknown } }; message?: unknown }
    const detail = anyE.response?.data?.detail
    if (detail != null) {
      const text = detailText(detail, '')
      if (text) return text
    }
    if (typeof anyE.message === 'string' && anyE.message) return anyE.message
  }
  return typeof e === 'string' && e ? e : fallback
}
