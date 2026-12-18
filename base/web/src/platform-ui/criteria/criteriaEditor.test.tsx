import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CriteriaEditor, type CriteriaEditorProps } from './CriteriaEditor'
import { ConditionBuilder } from '../identity/ConditionBuilder'
import { describe as words, type Group } from '../identity/dataRules'
import type { RuleFieldInfo, RuleNode } from '../identity/client'

// components.md §1: the base's one criteria editor (the P1.2 condition builder promoted). Each new part with its
// refusal beside its admission.

const FIELDS = [
  { name: 'owner_id', label: 'Owner', kind: 'person', tree: null, ops: ['eq'], choices: [],
    variables: [{ name: 'me.user_id', label: 'Me', many: false, ops: ['eq'] }] },
  { name: 'city', label: 'City', kind: 'text', tree: null, ops: ['eq', 'contains', 'is_empty'], choices: [], variables: [],
    help: 'Where the person works.' },
  { name: 'due', label: 'Due', kind: 'date', tree: null, ops: ['gte', 'lt'], choices: [], variables: [] },
  { name: 'amount', label: 'Amount', kind: 'number', tree: null, ops: ['gte', 'lt'], choices: [], variables: [], currency: 'CAD' },
] as unknown as RuleFieldInfo[]

const line = (field: string, op: string, value: unknown) => ({ kind: 'line', atom: { field, op, value } })
const group = (mode: string, ...items: unknown[]) => ({ kind: 'group', mode, items }) as unknown as Group

/** The editor with its own state, as a page holds it; `seen` gets every change. */
function Live({ start, seen, ...rest }: { start: Group; seen?: (g: Group) => void } & Partial<CriteriaEditorProps>) {
  const [g, setG] = useState(start)
  return <CriteriaEditor fields={FIELDS} {...rest} value={g} onChange={(x) => { setG(x); seen?.(x) }} />
}

afterEach(() => vi.useRealTimers())

describe('CriteriaEditor', () => {
  it('is the condition builder: the old name is the same component', () => {
    expect(ConditionBuilder).toBe(CriteriaEditor)
  })

  it('a note under each choice, linked to its control; notes={false}: none', () => {
    const start = group('all', line('city', 'contains', 'Tor'), line('due', 'gte', '2026-01-01'),
      line('owner_id', 'eq', { var: 'me.user_id' }))
    const { unmount } = render(<Live start={start} />)
    const mode = screen.getByRole('radiogroup', { name: 'Combine the lines' })
    expect(document.getElementById(mode.getAttribute('aria-describedby')!)).toHaveTextContent('Every line must be true.')
    const [cityField, , ownerField] = screen.getAllByRole('combobox', { name: 'Field' })
    expect(document.getElementById(cityField.getAttribute('aria-describedby')!)).toHaveTextContent('Where the person works.')
    expect(ownerField).not.toHaveAttribute('aria-describedby')       // a field with no help has no note
    const [, dueOp] = screen.getAllByRole('combobox', { name: 'Operator' })
    expect(document.getElementById(dueOp.getAttribute('aria-describedby')!)).toHaveTextContent('The day itself counts.')
    const from = screen.getByRole('combobox', { name: 'Value from' })
    expect(document.getElementById(from.getAttribute('aria-describedby')!)).toHaveTextContent('Whoever is using it at the time.')
    // the mode's note follows the mode
    fireEvent.click(within(mode).getByRole('radio', { name: 'Any of' }))
    expect(screen.getByText('At least one line must be true.')).toBeInTheDocument()
    unmount()
    render(<Live start={start} notes={false} />)
    expect(screen.queryByText('Every line must be true.')).toBeNull()
    expect(screen.queryByText('The day itself counts.')).toBeNull()
    for (const c of screen.getAllByRole('combobox')) expect(c).not.toHaveAttribute('aria-describedby')
  })

  it('each line is a group named by its sentence (a screen reader hears the whole line)', () => {
    render(<Live start={group('all', line('city', 'eq', 'Toronto'))} />)
    expect(screen.getByRole('group', { name: 'City is "Toronto"' })).toBeInTheDocument()
  })

  it('maxDepth: "+ Group" only above it; the default (3) as built', () => {
    const nested = group('all', line('city', 'eq', 'A'), group('any', line('city', 'eq', 'B')))
    const { unmount } = render(<Live start={nested} maxDepth={1} />)
    expect(screen.getAllByRole('button', { name: 'Group' })).toHaveLength(1)      // the top only, not inside the group
    unmount()
    const { unmount: u2 } = render(<Live start={nested} maxDepth={0} />)
    expect(screen.queryByRole('button', { name: 'Group' })).toBeNull()             // lines only
    u2()
    render(<Live start={nested} />)
    expect(screen.getAllByRole('button', { name: 'Group' })).toHaveLength(2)      // the top and the nested group
  })

  it('Move up / Move down from the line\'s menu; the first cannot go up, the last cannot go down', () => {
    const seen = vi.fn()
    render(<Live start={group('any', line('city', 'eq', 'A'), line('city', 'eq', 'B'))} seen={seen} />)
    fireEvent.keyDown(screen.getByRole('button', { name: 'Move: City is "A"' }), { key: 'Enter' })
    const up = screen.getByRole('menuitem', { name: /Move up/ })
    expect(up).toHaveAttribute('aria-disabled', 'true')
    expect(up).toHaveTextContent('It is the first line.')
    fireEvent.click(up)
    expect(seen).not.toHaveBeenCalled()                                            // deny: a disabled move does nothing
    fireEvent.click(screen.getByRole('menuitem', { name: /Move down/ }))
    const g = seen.mock.calls.at(-1)![0] as Group
    expect(g.items.map((i) => (i.kind === 'line' ? i.atom.value : null))).toEqual(['B', 'A'])  // admit
    expect(g.mode).toBe('any')
  })

  it('one line: no move menu (nothing to move)', () => {
    render(<Live start={group('all', line('city', 'eq', 'A'))} />)
    expect(screen.queryByRole('button', { name: /^Move:/ })).toBeNull()
  })

  it('money: the value in the field\'s currency, and the sentence says it to the cent', () => {
    render(<Live start={group('all', line('amount', 'gte', '1000'))} />)
    expect(screen.getByRole('spinbutton', { name: 'Value (CAD)' })).toHaveValue(1000)
    expect(screen.getByText('CAD')).toBeInTheDocument()
    expect(words({ field: 'amount', op: 'gte', value: '1000' }, FIELDS)).toBe('Amount is at least CAD 1,000.00')
    expect(words({ field: 'amount', op: 'gte', value: '' }, FIELDS)).toBe('Amount is at least …')
  })

  it('showProblem: what keeps it from being saved, in words; off by default (the caller may say it)', () => {
    const incomplete = group('all', line('city', 'eq', ''))
    const { unmount } = render(<Live start={incomplete} />)
    expect(screen.queryByRole('alert')).toBeNull()
    unmount()
    render(<Live start={incomplete} showProblem />)
    expect(screen.getByRole('alert')).toHaveTextContent('Every line needs a value.')
  })

  it('count: asked 400 ms after the last change, only when complete; the last answer wins; a failure says so', async () => {
    vi.useFakeTimers()
    const count = vi.fn(async (n: RuleNode | null) => (JSON.stringify(n).includes('Tor') ? 3 : 1))
    render(<Live start={group('all', line('city', 'eq', ''))} count={count} />)
    expect(screen.getByRole('status')).toHaveTextContent('Complete every line to see how many records match.')
    await act(async () => { vi.advanceTimersByTime(1000) })
    expect(count).not.toHaveBeenCalled()                                           // deny: an incomplete one is not counted
    const value = screen.getByRole('textbox', { name: 'Value' })
    fireEvent.change(value, { target: { value: 'T' } })
    fireEvent.change(value, { target: { value: 'Tor' } })
    await act(async () => { vi.advanceTimersByTime(399) })
    expect(count).not.toHaveBeenCalled()                                           // still typing
    await act(async () => { vi.advanceTimersByTime(1) })
    expect(count).toHaveBeenCalledTimes(1)                                          // once, for the last text
    expect(count).toHaveBeenCalledWith({ field: 'city', op: 'eq', value: 'Tor' })
    expect(screen.getByRole('status')).toHaveTextContent('Matches 3 records')
    count.mockRejectedValueOnce(new Error('down'))
    fireEvent.change(value, { target: { value: 'Ott' } })
    await act(async () => { vi.advanceTimersByTime(400) })
    expect(screen.getByRole('status')).toHaveTextContent('Could not count the matching records')
  })

  it('no count given: no count line', () => {
    render(<Live start={group('all', line('city', 'eq', 'A'))} />)
    expect(screen.queryByRole('status')).toBeNull()
  })
})
