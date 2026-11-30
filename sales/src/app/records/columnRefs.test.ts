import { describe, expect, it } from 'vitest'
import { COLUMN_REFS } from './recordTypes'

// The guard for references in tables (the user, 2026-11-27: every page, no page code). A column that names a record is
// a link by its name (COLUMN_REFS), or says which record it names (`meta.ref`, readColumn's `ref`). Fails: a column named
// like a record key that is neither; an opt-out (`ref: false`) with no reason on its line.

// The server's names (sales-api tests/test_record_refs.py NAMED): every list field so named carries its ref there.
const SERVER_NAMED: Record<string, string> = { item_code: 'sales.item', lot: 'sales.lot', order_id: 'sales.order', order_ref: 'sales.order', order_number: 'sales.order', parent_order_id: 'sales.order' }
// Named like a record key: the server's names, and the short or other names pages use for the same things ('ref').
const LIKE = /^(item|item_code|lot|ref|order_id|order_ref|order_number|parent_order_id|parent_reference)$/
// Hand-written on purpose, each with why: one cell names several records (an order, a transfer, a file), so it is not
// one column = one record.
const NOT_YET: Record<string, string> = {
  'features/operations/DocumentsPage.tsx:ref': 'RefsCell: a document names several orders',
  'features/inventory/inventoryColumns.tsx:ref': "a stock move's Record: its order, transfer or file",
}

const sources = import.meta.glob<string>(['../../features/**/*.{ts,tsx}', '../**/*.{ts,tsx}', '../../components/**/*.{ts,tsx}', '!../../**/*.test.{ts,tsx}'],
  { query: '?raw', import: 'default', eager: true })

interface Col { file: string; id: string; line: string; editor: boolean; read: boolean }
const EDITORS = /\b(numberColumn|textColumn|dateColumn|selectColumn)(<[^>]*>)?\('([a-z_]+)'/g
function columns(): Col[] {
  const out: Col[] = []
  for (const [path, src] of Object.entries(sources)) {
    const file = path.replace(/^(\.\.\/)+/, '').replace(/^records\//, 'app/records/')
    for (const line of src.split('\n')) {
      const add = (id: string, editor: boolean, read = false) => out.push({ file, id, line, editor, read })
      for (const m of line.matchAll(/accessorKey: '([a-z_]+)'/g)) add(m[1], false)
      for (const m of line.matchAll(/\{ id: '([a-z_]+)', header:/g)) add(m[1], /\bupdate\b/.test(line))
      for (const m of line.matchAll(/\b\w*col\w*\.\w+\('([a-z_]+)'/gi)) add(m[1], false)
      for (const m of line.matchAll(/\breadColumn(<[^>]*>)?\('([a-z_]+)'/g)) add(m[2], false, true)
      for (const m of line.matchAll(EDITORS)) add(m[3], true)
    }
  }
  return out
}

describe('references in tables: the guard', () => {
  it('the app links every name the server links, to the same type', () => {
    for (const [name, type] of Object.entries(SERVER_NAMED)) expect(COLUMN_REFS[name]?.type, name).toBe(type)
  })

  it('finds the columns (the scan works)', () => {
    const ids = columns().map((c) => `${c.file}:${c.id}`)
    expect(ids).toContain('features/orders/tabs/LinesTab.tsx:item_code')
    expect(ids).toContain('features/invoices/DeliveryPage.tsx:item')
    expect(ids).toContain('features/payments/paymentsColumns.tsx:order_ref')
  })

  it('a column named like a record key is a link (by its name or its ref), or an editor, or listed with why', () => {
    const missing = columns().filter((c) => LIKE.test(c.id) && !c.editor && !(c.id in COLUMN_REFS) && !/\bref: \{|\{ type: 'sales\./.test(c.line))
      .map((c) => `${c.file}:${c.id}${c.read ? '@read' : ''}`).filter((k) => !(k in NOT_YET) && !(k.replace('@read', '') in NOT_YET))
    expect(missing).toEqual([])
  })

  it('an opt-out says why on its line', () => {
    const bare = columns().filter((c) => /\bref: false\b/.test(c.line) && !/\/\/ ./.test(c.line)).map((c) => `${c.file}:${c.id}`)
    expect(bare).toEqual([])
  })

  it('a listed exception is still there (else take it off the list)', () => {
    const keys = new Set(columns().map((c) => `${c.file}:${c.id}${c.read ? '@read' : ''}`))
    for (const k of Object.keys(NOT_YET)) expect(keys.has(k) || keys.has(`${k}@read`), k).toBe(true)
  })
})
