/**
 * Tab titles of document pages (ISS-0452, EPMS.md UI-TAB-001, UI-USER-001).
 *
 * A route title never contains a route parameter: the route table only knows
 * the URL, and the parameter is an id ("PR d5e31cef", "Visit visits"). Until
 * the page knows the document number the tab shows the document kind and
 * "Loading…"; the page then names the tab with docTabTitle(), which also gives
 * a readable title when the document is not found or not open to the user.
 * scripts/rules-guard.mjs (UI-TAB-001) checks every routes.tsx.
 */

/** "PR · Loading…": the route title of an id-keyed document tab. */
export function loadingTitle(kind: string): string {
  return `${kind} · Loading…`
}

export interface DocTabTitleState {
  /** The document is still being read: keep the route's "Loading…" title. */
  loading: boolean
  /** The read finished with a document. */
  found: boolean
  /** Its number (or name) once found. */
  number?: string | null
  /** Put before the number: "Edit " → "Edit PO-20261223-0001". */
  prefix?: string
}

/**
 * The title a document page gives its tab: `prefix + number` once the
 * document is read, "<kind> (no number)" when it has none, "<kind> not
 * found" when the read finished without it (not found, no access, error),
 * and undefined while loading (the route's loadingTitle stays).
 */
export function docTabTitle(kind: string, s: DocTabTitleState): string | undefined {
  if (s.found) {
    const n = typeof s.number === 'string' ? s.number.trim() : ''
    return n ? `${s.prefix ?? ''}${n}` : `${s.prefix ?? ''}${kind} (no number)`
  }
  if (s.loading) return undefined
  return `${kind} not found`
}
