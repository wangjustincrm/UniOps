import { describe, expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { DataTable } from './primitives/DataTable'
import { columnsOf } from './primitives/columns'
import { allowLinkHosts, fillTemplate, isAllowedHref, templateFields } from './primitives/linkTemplate'
import { RefCellsProvider } from './patterns/RefCells'
import { RecordNavContext, type RecordNav } from './patterns/recordNav'

// Link templates (the user, 2026-12-01): one option for every table — a record of the app ({ ref, key }) or another
// site ({ href }), by the row's fields; an empty field never makes a link.
type Row = { id: number; batch: string | null; batch_id: number | null; tracking: string | null }
const col = columnsOf<Row>()
const nav: RecordNav = { href: (r) => `/things/${r.key}`, open: () => {}, isOpen: () => false, subscribe: () => () => {}, readable: () => true }

function table(rows: Row[]) {
  allowLinkHosts(['track.example'])
  const columns = [
    col.recordLink('batch', 'Batch', { ref: 'x.batch', key: '{batch_id}' }),
    col.siteLink('tracking', 'Tracking', { href: 'https://track.example/t/{tracking}' }),
  ]
  return render(<QueryClientProvider client={new QueryClient()}><RecordNavContext.Provider value={nav}><RefCellsProvider refs={{}}>
    <DataTable<Row> ariaLabel="T" columns={columns} rows={rows} rowKey={(r) => r.id} cardsBelow={false} />
  </RefCellsProvider></RecordNavContext.Provider></QueryClientProvider>)
}

describe('link templates', () => {
  it('fills the row\'s fields; an empty one gives nothing; an address\'s values are URL-encoded', () => {
    expect(fillTemplate('{a}-{b}', { a: 'X', b: 2 })).toBe('X-2')
    expect(fillTemplate('{a}-{b}', { a: 'X', b: '' })).toBeNull()
    expect(fillTemplate('https://h/{q}', { q: 'a b/c?' }, 'url')).toBe('https://h/a%20b%2Fc%3F')
    expect(templateFields('{a} and {b}')).toEqual(['a', 'b'])
  })

  it('another site only over https, on a host the app allows', () => {
    allowLinkHosts(['track.example'])
    expect(isAllowedHref('https://track.example/x')).toBe(true)
    expect(isAllowedHref('https://evil.example/x')).toBe(false)
    expect(isAllowedHref('http://track.example/x')).toBe(false)
    expect(isAllowedHref('javascript:alert(1)')).toBe(false)
  })

  it('a record link is the table\'s reference link; with no key, the text only', () => {
    table([{ id: 1, batch: 'B-77', batch_id: 77, tracking: '1Z 9' }, { id: 2, batch: 'B-78', batch_id: null, tracking: null }])
    expect(screen.getByRole('link', { name: 'B-77' })).toHaveAttribute('href', '/things/77')
    expect(screen.getByText('B-78').closest('a')).toBeNull()                     // no key: never a guessed link
    const site = screen.getByRole('link', { name: '1Z 9' })
    expect(site).toHaveAttribute('href', 'https://track.example/t/1Z%209')
    expect(site).toHaveAttribute('target', '_blank')
    expect(site).toHaveAttribute('rel', expect.stringContaining('noopener'))
    expect(screen.getAllByText('—')).toHaveLength(1)                              // no tracking: "—"
  })

  it('a host not allowed shows the text', () => {
    table([{ id: 1, batch: 'B-1', batch_id: 1, tracking: 'T1' }])
    allowLinkHosts([])
    expect(isAllowedHref('https://track.example/t/T1')).toBe(false)
  })

  it('an unknown {field} fails tsc', () => {
    // @ts-expect-error — 'nope' is no field of Row
    col.recordLink('batch', 'Batch', { ref: 'x.batch', key: '{nope}' })
    // @ts-expect-error — 'nada' is no field of Row
    col.siteLink('tracking', 'Tracking', { href: 'https://track.example/{nada}' })
    expect(true).toBe(true)
  })
})
