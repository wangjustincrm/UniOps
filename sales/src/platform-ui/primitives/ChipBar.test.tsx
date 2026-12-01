import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ChipBar, type ChipItem, type ChipKind } from './ChipBar'
import { shortList } from './chipBarDrag'
import { MultiSelect } from './MultiSelect'
import { TagInput } from './TagInput'

// ChipBar (user 2026-12-01): one wrapping flow of chips ordered by kind, each with its kind's mark; it knows nothing of
// what the chips mean. Every refusal here is paired with its admission.

const kinds: Record<string, ChipKind> = {
  a: { icon: <i>A</i>, tone: 'tone-a', order: 1, label: 'Find' },
  b: { icon: <i>B</i>, tone: 'tone-b', order: 2, label: 'Nest', joiner: '›' },
}
const bar = (items: ChipItem[], extra: Partial<Parameters<typeof ChipBar>[0]> = {}) =>
  render(<ChipBar kinds={kinds} items={items} aria-label="Shape" {...extra} />)
const group = () => screen.getByRole('group', { name: 'Shape' })

/** A DataTransfer for jsdom. */
const transfer = () => {
  const data = new Map<string, string>()
  return { data, dropEffect: 'none', effectAllowed: 'all', get types() { return [...data.keys()] },
    setData: (t: string, v: string) => { data.set(t, v) }, getData: (t: string) => data.get(t) ?? '' }
}

describe('ChipBar', () => {
  it('orders chips by kind, marks each with its kind (an accessible name) and joins a kind that has a joiner', () => {
    bar([{ id: '2', kind: 'b', text: 'Outer' }, { id: '1', kind: 'a', text: 'Status is Open' }, { id: '3', kind: 'b', text: 'Inner' }])
    const names = within(group()).getAllByRole('img').map((el) => el.getAttribute('aria-label'))
    expect(names).toEqual(['Find: Status is Open', 'Nest: Outer', 'Nest: Inner'])
    expect(group().textContent).toContain('Outer›')  // between the two of kind b
    expect(group().textContent!.split('›')).toHaveLength(2)  // once
    expect(group().textContent).not.toContain('Open›')  // no joiner across kinds
  })

  it('renders nothing with nothing to show; an active drop shows the bar (the pair)', () => {
    const { container, rerender } = bar([])
    expect(container.innerHTML).toBe('')
    rerender(<ChipBar kinds={kinds} items={[]} aria-label="Shape" drop={{ active: true, refused: false, hint: 'Drop here', onDrop: () => {} }} />)
    expect(group()).toHaveAttribute('data-group-drop', 'open')
    expect(screen.getByRole('status')).toHaveTextContent('Drop here')
  })

  it('Delete on a chip removes it; never a locked one (the pair)', () => {
    const removeOpen = vi.fn(); const removeLocked = vi.fn()
    bar([{ id: '1', kind: 'a', text: 'Open', onClick: () => {}, onRemove: removeOpen, removeLabel: 'Remove Open' },
      { id: '2', kind: 'a', text: 'Fixed', locked: true, onClick: () => {}, onRemove: removeLocked }])
    fireEvent.keyDown(screen.getByRole('button', { name: 'Fixed' }), { key: 'Delete' })
    expect(removeLocked).not.toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: /Remove Fixed/ })).toBeNull()
    fireEvent.keyDown(screen.getByRole('button', { name: 'Open' }), { key: 'Backspace' })
    expect(removeOpen).toHaveBeenCalledTimes(1)
  })

  it('Backspace typed in a chip\'s editor never removes the chip; on the chip\'s own × it does (the pair)', () => {
    const remove = vi.fn()
    bar([{ id: '1', kind: 'a', text: 'Code contains x', onClick: () => {}, onRemove: remove, removeLabel: 'Remove it',
      wrap: (chip) => <span>{chip}<input aria-label="Edit the search" /></span> }])
    fireEvent.keyDown(screen.getByRole('textbox', { name: 'Edit the search' }), { key: 'Backspace' })
    expect(remove).not.toHaveBeenCalled()
    fireEvent.keyDown(screen.getByRole('button', { name: 'Remove it' }), { key: 'Delete' })
    expect(remove).toHaveBeenCalledTimes(1)
  })

  it('a refused drop does nothing and says why; an open one calls onDrop (the pair)', () => {
    const onDrop = vi.fn()
    const items: ChipItem[] = [{ id: '1', kind: 'a', text: 'Open' }]
    const { rerender } = bar(items, { drop: { active: true, refused: true, hint: 'Price cannot be grouped', onDrop } })
    expect(group()).toHaveAttribute('data-group-drop', 'refused')
    fireEvent.drop(group(), { dataTransfer: transfer() })
    expect(onDrop).not.toHaveBeenCalled()
    rerender(<ChipBar kinds={kinds} items={items} aria-label="Shape" drop={{ active: true, refused: false, hint: 'Drop to group', onDrop }} />)
    fireEvent.drop(group(), { dataTransfer: transfer() })
    expect(onDrop).toHaveBeenCalledTimes(1)
  })

  it('one kind\'s chips are moved among themselves, to the end on the bar, or removed on "Drop here to remove"', () => {
    const onMove = vi.fn(); const onRemove = vi.fn()
    bar([{ id: 'x', kind: 'b', text: 'X' }, { id: 'y', kind: 'b', text: 'Y' }, { id: 'f', kind: 'a', text: 'F' }, { id: 'y', kind: 'a', text: 'Y of a' }],
      { reorder: { kind: 'b', onMove, onRemove } })
    expect(document.querySelector('[data-group-chip="f"]')).toBeNull()  // another kind: not draggable
    const chip = (id: string) => document.querySelector(`[data-group-chip="${id}"]`)!
    const dt = transfer()
    fireEvent.dragStart(chip('y'), { dataTransfer: dt })
    fireEvent.drop(chip('x'), { dataTransfer: dt })
    expect(onMove).toHaveBeenLastCalledWith('y', 0)
    fireEvent.drop(group(), { dataTransfer: dt })
    expect(onMove).toHaveBeenLastCalledWith('y', 2)
    const holder = (text: string) => screen.getByText(text).closest('.chip-bar-chip')!.parentElement!
    expect(holder('Y').className).toContain('opacity-40')  // the dragged one is dimmed
    expect(holder('Y of a').className).not.toContain('opacity-40')  // one of another kind with the same id is not
    fireEvent.drop(document.querySelector('[data-group-remove]')!, { dataTransfer: dt })
    expect(onRemove).toHaveBeenCalledWith('y')
  })

  it('shows what follows the chips (a count) only beside chips', () => {
    bar([{ id: '1', kind: 'a', text: 'Open' }], { trailing: '212 results' })
    expect(group()).toHaveTextContent('212 results')
  })

  it('shortens a long list of values, the whole list in the title', () => {
    expect(shortList(['Draft', 'Cancelled'])).toEqual({ text: 'Draft, Cancelled' })
    expect(shortList(['Draft', 'Cancelled', 'Open', 'Held', 'Done'])).toEqual({ text: 'Draft, Cancelled, +3', title: 'Draft, Cancelled, Open, Held, Done' })
  })
})

describe('Chip outside the bar', () => {
  it('a TagInput\'s chips look as before: no mark, the neutral tone', () => {
    render(<TagInput label="Codes" values={['A1']} onChange={() => {}} draft="" onDraftChange={() => {}} />)
    const chip = screen.getByText('A1').closest('span.rounded-full') as HTMLElement
    expect(new Set(chip.className.split(/\s+/))).toEqual(new Set(
      'inline-flex max-w-full items-center gap-1 rounded-full border border-neutral-200 bg-neutral-50 py-0.5 pl-2.5 pr-1 text-xs text-neutral-700'.split(' ')))
    expect(chip.querySelector('[role="img"]')).toBeNull()
  })

  it('a MultiSelect\'s chips look as before too', () => {
    render(<MultiSelect label="Kinds" options={[{ value: 'j', label: 'Job' }]} values={['j']} onChange={() => {}} />)
    const chip = screen.getByText('Job').closest('span.rounded-full') as HTMLElement
    expect(new Set(chip.className.split(/\s+/))).toEqual(new Set(
      'inline-flex max-w-full items-center gap-1 rounded-full border border-neutral-200 bg-neutral-50 py-0.5 pl-2.5 pr-1 text-xs text-neutral-700'.split(' ')))
    expect(chip.querySelector('[role="img"]')).toBeNull()
  })
})
