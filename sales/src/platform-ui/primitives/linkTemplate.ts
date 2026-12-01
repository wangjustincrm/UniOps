// Link templates (the user, 2026-12-01: "define an address pattern with the row's data, configure it to show the
// number, and the link opens it on click" — one option for every table). A template names the row's fields in braces:
// '{settlement_ref}', 'https://track.example/{tracking}'. A field that is empty makes the whole template empty: the
// cell is its text (or "—"), never a link to a guessed address.

/** The field names a template uses: '{a}-{b}' → 'a' | 'b'. */
export type TemplateFields<S extends string> = S extends `${string}{${infer F}}${infer R}` ? F | TemplateFields<R> : never

/** A template whose every {field} is a field of the row (T): an unknown name fails tsc. */
export type RowTemplate<T, S extends string> = [TemplateFields<S>] extends [Extract<keyof T, string>] ? S : never

/** A link to a record of the app (its own tab): the text shown, the record's type and its key. */
export interface RecordLinkTemplate { text: string; ref: string; key: string }

/** A link to another site (a new browser tab): the text shown and the address. */
export interface ExternalLinkTemplate { text: string; href: string }

export type LinkTemplate = RecordLinkTemplate | ExternalLinkTemplate

const FIELD = /\{([^{}]+)\}/g

/** The fields a template names, in order. */
export const templateFields = (template: string): string[] => [...template.matchAll(FIELD)].map((m) => m[1])

/** The template with the row's values in place ("url": each URL-encoded); null when a field it names is empty. */
export function fillTemplate(template: string, row: unknown, mode: 'text' | 'url' = 'text'): string | null {
  if (row == null || typeof row !== 'object') return null
  let empty = false
  const out = template.replace(FIELD, (_m, name: string) => {
    const v = (row as Record<string, unknown>)[name]
    if (v == null || v === '' || (typeof v !== 'string' && typeof v !== 'number')) { empty = true; return '' }
    return mode === 'url' ? encodeURIComponent(String(v)) : String(v)
  })
  return empty ? null : out
}

// The sites a link may go to, declared once by the app (allowLinkHosts): a template with any other host shows its text.
let hosts: ReadonlySet<string> = new Set()

/** The hosts external links may open (the app says so once, at start): exact names, lower case. */
export function allowLinkHosts(list: readonly string[]): void {
  hosts = new Set(list.map((h) => h.toLowerCase()))
}

/** An address external links may open: https, and a host the app allows. */
export function isAllowedHref(href: string): boolean {
  try {
    const u = new URL(href)
    return u.protocol === 'https:' && hosts.has(u.hostname.toLowerCase())
  } catch {
    return false
  }
}

export const isRecordLink = (t: LinkTemplate): t is RecordLinkTemplate => 'ref' in t
