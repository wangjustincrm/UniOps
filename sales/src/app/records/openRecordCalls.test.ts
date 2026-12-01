import { describe, expect, it } from 'vitest'

// The guard for hand-written record openers (the user, 2026-12-01: "a feature, not a different implementation for each
// table and record"). A reference to a record is a link (RefLink, a column's recordLink, a RefsCell's render): its own
// tab, a real address, right-click, Back. `openRecord('/list', id)` — a list's sheet opened by hand — stays only where
// it says why, here. A new one fails until it is a link, or is added with its reason.
const ALLOWED: Record<string, string> = {
  'features/health/HealthPage.tsx': 'Connections are a CrudPage whose record view is its edit form: no record page yet',
  'features/health/SchedulerSection.tsx': 'Connections are a CrudPage whose record view is its edit form: no record page yet',
  'features/orders/OrderDetailView.tsx': 'Reorder is an action: it opens the order it just made, not a reference',
  'features/orders/OrderPayment.tsx': 'the settlement gets its record page in step D (item 41), then this becomes a link',
}

const sources = import.meta.glob<string>(['../../features/**/*.{ts,tsx}', '../**/*.{ts,tsx}', '../../components/**/*.{ts,tsx}', '!../../**/*.test.{ts,tsx}'],
  { query: '?raw', import: 'default', eager: true })

const CALL = /\bopenRecord\(\s*'([^']+)'/g
const rel = (path: string) => path.replace(/^(\.\.\/)+/, '').replace(/^src\//, '')

describe('hand-written record openers', () => {
  const calls = Object.entries(sources).flatMap(([path, text]) => [...text.matchAll(CALL)].map((m) => ({ file: rel(path).replace(/^app\//, 'app/'), target: m[1] })))

  it('every one left says why; a reference is a link', () => {
    const unexplained = calls.filter((c) => !ALLOWED[c.file]).map((c) => `${c.file} → ${c.target}`)
    expect(unexplained).toEqual([])
  })

  it('no reason outlives its call', () => {
    const files = new Set(calls.map((c) => c.file))
    expect(Object.keys(ALLOWED).filter((f) => !files.has(f))).toEqual([])
  })

  it('the pattern bites', () => {
    expect([..."x(); openRecord('/orders', id)".matchAll(CALL)].map((m) => m[1])).toEqual(['/orders'])
  })
})
