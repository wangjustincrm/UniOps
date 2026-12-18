import { fireEvent, render, screen, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { RollupChart, type RollupClient, type RollupLevel } from './index'

// The roll-up chart: a bar per node of one level (the server's numbers), a bar opens the level below it, the path
// leads back; what is in the parent itself, in no node, or withheld is said in words.
const m = (count: number, active: number) => ({ count, sums: {}, split: [{ value: true, count: active }, { value: false, count: count - active }] })
const TOP: RollupLevel = {
  parent: null, every_node: true, split_field: 'active', withheld: null, here: null, total: m(7, 5), unfiled: m(3, 1),
  rows: [{ id: 1, name: 'North', kind: 'unit', more: true, ...m(5, 4) }, { id: 2, name: 'East', kind: 'unit', more: false, ...m(2, 1) }],
}
const NORTH: RollupLevel = {
  parent: { id: 1, name: 'North' }, every_node: true, split_field: 'active', here: m(1, 1), total: m(5, 4), unfiled: m(3, 1),
  withheld: { hours: 'Not totalled: you see this field only in part' },
  rows: [{ id: 3, name: 'Toronto', kind: 'unit', more: false, ...m(4, 3) }],
}

function show(client: RollupClient) {
  render(<QueryClientProvider client={new QueryClient()}>
    <RollupChart client={client} label="Contacts per unit" records="contacts" record="contact" node="unit" split={[{ value: true, label: 'Active' }, { value: false, label: 'Not active' }]} />
  </QueryClientProvider>)
}

describe('RollupChart', () => {
  it.each([
    ['a page of HTML', '<html>proxy</html>'],
    ['another JSON', { items: [], total: 0 }],
    ['rows without counts', { ...TOP, rows: [{ id: 1, name: 'North' }] }],
    ['no unfiled', { ...TOP, unfiled: undefined }],
  ])('a 200 with %s: "Could not read the totals", not a crashed tab', async (_, body) => {
    show({ path: '/x', level: async () => body as unknown as RollupLevel })
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not read the totals')
    expect(screen.queryByRole('img')).toBeNull()
  })
  it('the real shape still draws (the guard admits it)', async () => {
    show({ path: '/y', level: async () => TOP })
    expect(await screen.findByText('Open a bar to see the level below it.')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).toBeNull()
  })
  it('a bar per node with its split; a bar with something below opens that level; the path leads back', async () => {
    const level = vi.fn(async (parent: number | null) => (parent === 1 ? NORTH : TOP))
    show({ path: '/units', level })
    const chart = await screen.findByRole('group', { name: 'Contacts per unit' })
    const bars = within(chart).getAllByRole('button')
    expect(bars.map((b) => b.getAttribute('aria-label'))).toEqual(['North: Active 4, Not active 1; total 5', 'East: Active 1, Not active 1; total 2'])
    expect(screen.getByText('3 contacts have no unit.')).toBeInTheDocument()
    fireEvent.click(bars[1])                                                       // East: nothing below, stays
    expect(level).toHaveBeenLastCalledWith(null)
    fireEvent.click(bars[0])                                                       // North: opens
    expect(await screen.findByRole('img', { name: 'Contacts per unit: North' })).toBeInTheDocument()
    expect(level).toHaveBeenLastCalledWith(1)
    expect(screen.getByText('1 contact in North itself (not in a unit below).')).toBeInTheDocument()
    expect(screen.getByText('Not totalled: you see this field only in part')).toBeInTheDocument()
    expect(screen.queryByText(/have no unit/)).toBeNull()                          // only at the top
    fireEvent.click(screen.getByRole('button', { name: 'All' }))
    expect(await screen.findByRole('group', { name: 'Contacts per unit' })).toBeInTheDocument()
  })
})
