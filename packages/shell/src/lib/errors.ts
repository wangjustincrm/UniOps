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
export function errorText(e: unknown, fallback: string, accept?: (e: unknown) => boolean): string {
  if (accept && !accept(e)) return fallback
  if (e && typeof e === 'object') {
    const anyE = e as { response?: { data?: { detail?: unknown } }; message?: unknown }
    const detail = anyE.response?.data?.detail
    if (typeof detail === 'string' && detail) return detail
    if (typeof anyE.message === 'string' && anyE.message) return anyE.message
  }
  return typeof e === 'string' && e ? e : fallback
}
