// Parts Catalog → Import CSV result (ISS-0385). The server answers
// { created, updated, errors: [one line per refused row] }; the page read
// { imported, errors: number } and showed "Imported undefined parts".

export interface PartImportResult {
  created: number
  updated: number
  errors: string[]
}

export interface ImportSummary {
  tone: 'success' | 'warning' | 'error'
  text: string
  /** The refused rows, one reason each. */
  rows: string[]
}

const parts = (n: number) => `${n} ${n === 1 ? 'part' : 'parts'}`

export function importSummary(r: PartImportResult): ImportSummary {
  const imported = r.created + r.updated
  const refused = r.errors.length
  const text = [
    `Imported ${parts(imported)} (${r.created} new, ${r.updated} updated).`,
    refused ? `${refused} ${refused === 1 ? 'row was' : 'rows were'} not imported:` : '',
  ].filter(Boolean).join(' ')
  return { tone: !refused ? 'success' : imported ? 'warning' : 'error', text, rows: r.errors }
}
