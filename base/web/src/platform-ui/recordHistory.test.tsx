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
