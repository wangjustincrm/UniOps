import { describe, expect, it } from 'vitest'
import META from '../../e2e/fixtures/meta.json'

// The guard for columns drawn from several fields (meta.fields, user 2026-12-02: Orders' Shopify): every field a page's
// column names there is a field some list's /meta filters by (the e2e meta is the server's own, regenerated with it).
// QueryTable says the same per list at run time (columnMismatch); this catches it before.

const sources = import.meta.glob<string>(['../features/**/*.{ts,tsx}', './**/*.{ts,tsx}', '!../**/*.test.{ts,tsx}'],
  { query: '?raw', import: 'default', eager: true })

type Field = { name: string; filterable: boolean }
const filterable = new Set(Object.values(META as Record<string, { fields?: Field[] }>)
  .flatMap((m) => (m.fields ?? []).filter((f) => f.filterable).map((f) => f.name)))

const FIELDS = /meta:\s*\{[^}]*?\bfields:\s*\[([^\]]*)\]/g
const named = Object.entries(sources).flatMap(([file, text]) => [...text.matchAll(FIELDS)]
  .flatMap((m) => [...m[1].matchAll(/'([a-z_]+)'/g)].map((n) => ({ file, field: n[1] }))))

describe('columns drawn from several fields', () => {
  it('name only fields the server filters by', () => {
    expect(named.filter((n) => !filterable.has(n.field)).map((n) => `${n.file}: ${n.field}`)).toEqual([])
  })
  it('Orders\' Shopify column is one, and the pattern bites', () => {
    expect(named.filter((n) => n.file.includes('OrdersPage')).map((n) => n.field)).toEqual(
      ['shopify_financial_status', 'shopify_fulfillment_status', 'archived_in_shopify_at', 'source_cancelled_at'])
    expect([..."meta: { fields: ['a', 'b'] }".matchAll(FIELDS)].length).toBe(1)
  })
})
