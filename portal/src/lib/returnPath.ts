/**
 * The Portal page a signed-out user asked for, kept across the sign-in
 * (ISS-0306, 30/11): /admin?section=security opened without a session goes to
 * /login?next=%2Fadmin%3Fsection%3Dsecurity and, once signed in, back to it —
 * no longer always to Home.
 *
 * Only a path on Portal itself is accepted: it must start with a single "/"
 * ("//evil.example" and "/\evil.example" are other hosts to a browser), carry
 * no scheme, and resolve to this origin. Anything else is ignored, so a crafted
 * link cannot turn the sign-in page into an open redirect. Module URLs keep
 * using ?returnUrl= (safeReturnUrl in lib/api.ts, PORTAL.md SSO-003).
 */

/** The query parameter that carries the requested Portal path. */
export const NEXT_PARAM = 'next'

// Pages that make no sense to come back to after signing in.
const NOT_A_TARGET = ['/login', '/logout']

export function safeReturnPath(raw: string | null | undefined, origin: string = window.location.origin): string | null {
  if (!raw || typeof raw !== 'string') return null
  if (!raw.startsWith('/') || raw.startsWith('//') || raw.includes('\\')) return null
  // Control characters / whitespace are stripped by URL parsers and can hide a
  // second leading slash ("/\t/evil.example").
  if (/[\u0000-\u001f\u007f\s]/.test(raw)) return null
  let url: URL
  try {
    url = new URL(raw, origin)
  } catch {
    return null
  }
  if (url.origin !== origin) return null
  if (NOT_A_TARGET.some((p) => url.pathname === p || url.pathname.startsWith(p + '/'))) return null
  return url.pathname + url.search + url.hash
}

/** "/login?next=…" for the current (or a given) Portal location; plain "/login" for Home. */
export function loginPathFor(pathAndSearch: string, origin: string = window.location.origin): string {
  const target = safeReturnPath(pathAndSearch, origin)
  if (!target || target === '/') return '/login'
  return `/login?${NEXT_PARAM}=${encodeURIComponent(target)}`
}

/** The validated ?next= of the current URL, or null. */
export function requestedReturnPath(search: string = window.location.search): string | null {
  return safeReturnPath(new URLSearchParams(search).get(NEXT_PARAM))
}
