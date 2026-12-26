import { render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { historyValues, RecordHistory, type HistoryValues } from './index'

// A record's History says a field's values in the page's words where the field has labelled values (end of v1,
// item 2): "Waiting → Read", not "PENDING → PROCESSED"; a value without a label, and a field without labels, as stored.

const entry = (before: Record<string, unknown>, after: Record<string, unknown>) =>
  [{ id: 1, at: '2026-12-23T12:00:00Z', user_name: 'Op', action: 'update' as const, before, after, reason: null }]
function show(before: Record<string, unknown>, after: Record<string, unknown>, values?: HistoryValues) {
  const history = vi.fn(async () => entry(before, after))
  return render(<QueryClientProvider client={new QueryClient()}>
    <RecordHistory resource={{ basePath: `/h-${Math.random()}`, history }} id={1} values={values} />
  </QueryClientProvider>)
}

describe('History in words', () => {
  it('merges the labels a page declares: /meta enum_labels, form options, a status map (a later source wins)', () => {
    expect(historyValues({
      meta: [{ name: 'stage', enum_labels: { new: 'New', won: 'Won' } }, { name: 'city' }],
      fields: [{ name: 'terms', options: [{ value: 'n30', label: 'Net 30' }] }, { name: 'stage', options: [{ value: 'won', label: 'Won it' }] }, { name: 'note' }],
      maps: { status: { PENDING: { label: 'Waiting' } } },
    })).toEqual({ stage: { new: 'New', won: 'Won it' }, terms: { n30: 'Net 30' }, status: { PENDING: 'Waiting' } })
    expect(historyValues({})).toEqual({})
  })

  it('shows a labelled field in its words; an unlabelled value, another field and a list as they are or in words', async () => {
    show({ status: 'PENDING', name: 'A', tags: ['a'], kind: 'OLD' }, { status: 'PROCESSED', name: 'B', tags: ['a', 'b'], kind: 'NEW' },
      { status: { PENDING: 'Waiting', PROCESSED: 'Read' }, tags: { a: 'Alpha', b: 'Beta' }, kind: { NEW: 'Fresh' } })
    const line = (k: string) => screen.getByText(k).parentElement!.textContent
    expect(await screen.findByText('status')).toBeInTheDocument()
    expect(line('status')).toBe('status: Waiting → Read')
    expect(line('tags')).toBe('tags: Alpha → Alpha, Beta')
    expect(line('kind')).toBe('kind: OLD → Fresh')        // a value no label names (an old one): as stored
    expect(line('name')).toBe('name: A → B')              // a field without labels: unchanged
    expect(screen.queryByText(/PROCESSED/)).toBeNull()
  })

  it('without labels it is as before: the stored values', async () => {
    show({ status: 'PENDING' }, { status: 'PROCESSED' })
    expect(await screen.findByText('status')).toBeInTheDocument()
    expect(screen.getByText('status').parentElement!.textContent).toBe('status: PENDING → PROCESSED')
  })
})

describe('History, UX pass 12-24 (items 6 and 7)', () => {
  type E = { id: number; action: 'create' | 'update'; after: Record<string, unknown> | null; before?: Record<string, unknown> | null; reason: string | null }
  function many(entries: E[], id = 39) {
    const history = vi.fn(async () => entries.map((e) => ({ at: '2026-12-23T12:00:00Z', user_name: 'Op', before: null, ...e })))
    return render(<QueryClientProvider client={new QueryClient()}>
      <RecordHistory resource={{ basePath: `/h-${Math.random()}`, history }} id={id} />
    </QueryClientProvider>)
  }
  const item = async (n: number) => { await screen.findAllByRole('listitem'); return document.querySelectorAll('ol > li')[n].textContent }  // an entry, not its change lines

  it('6: a file attached to the record is not "Created"; its own creation still is', async () => {
    many([
      { id: 3, action: 'create', after: { id: 1, name: 'visit-notes.txt', record_type: 'contacts.contact', record_key: '39' }, reason: 'file attached: visit-notes.txt (12 bytes)' },
      { id: 2, action: 'create', after: { id: 7, name: 'x' }, reason: null },
      { id: 1, action: 'create', after: { id: 39, name: 'Ava' }, reason: 'sample contacts' },
    ])
    expect(await item(0)).toMatch(/file attached: visit-notes\.txt \(12 bytes\)$/)
    expect(await item(0)).not.toContain('Created')                 // deny: was "Created" under a file
    expect(await item(1)).toMatch(/Added$/)                        // another row with no reason: "Added"
    expect(await item(2)).toMatch(/sample contacts.*Created$/)    // admit: the record's own creation
  })

  it('6: an attached row whose id happens to equal the record id is still not "Created"', async () => {
    many([{ id: 1, action: 'create', after: { id: 39, record_key: '39' }, reason: 'file attached: a.pdf (1 KB)' }])
    expect(await item(0)).not.toContain('Created')
  })

  it('7: an operation key is in words or left out; a workflow step and a person\'s reason stay', async () => {
    many([
      { id: 5, action: 'update', before: { active: true }, after: { active: false }, reason: 'deactivate' },
      { id: 4, action: 'update', before: { status: 'lead' }, after: { status: 'active' }, reason: 'Activate' },
      { id: 3, action: 'update', before: { name: 'A' }, after: { name: 'B' }, reason: 'update' },
      { id: 2, action: 'create', after: { id: 39 }, reason: 'import.csv' },
      { id: 1, action: 'create', after: { id: 39 }, reason: 'create' },
    ])
    expect(await item(0)).toContain(' · Deactivated')
    expect(await item(1)).toContain(' · Activate')
    expect(await item(2)).not.toMatch(/ · update/)                 // deny: the raw key
    expect(await item(3)).toContain(' · Imported from a CSV file')
    expect(await item(4)).not.toMatch(/ · create/)                 // deny: was "· create" above "Created"
    expect(await item(4)).toMatch(/Created$/)
  })

  it('7: a reason that names a property of every object ("constructor") is a reason like any other', async () => {
    many([{ id: 2, action: 'update', before: { name: 'A' }, after: { name: 'B' }, reason: 'constructor' },
      { id: 1, action: 'update', before: { name: 'B' }, after: { name: 'C' }, reason: 'toString' }])
    expect(await item(0)).toContain(' · constructor')
    expect(await item(1)).toContain(' · toString')
  })
})
