import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import type { RuleFieldInfo, RuleNode } from '../identity/client'
import { toGroup, toNode, type Group } from '../identity/dataRules'
import { CriteriaEditor, type CriteriaEditorProps } from './CriteriaEditor'
import { CheckPanel } from './flow/StepPanel'
import { NO_CRITERIA } from './flow/stepModel'

// components.md §8: "Edit criteria" is the one criteria editor in a roomier layout: the same value in and out.

const FIELDS = [
  { name: 'city', label: 'City', kind: 'text', tree: null, ops: ['eq', 'contains', 'is_empty'], choices: [], variables: [], help: 'Where the person works.' },
  { name: 'due', label: 'Due', kind: 'date', tree: null, ops: ['gte', 'lt'], choices: [], variables: [{ name: 'today', label: 'Today', many: false, ops: ['gte', 'lt'] }] },
] as unknown as RuleFieldInfo[]
const city = (v: string) => ({ field: 'city', op: 'eq', value: v })

function Live({ start, seen, ...rest }: { start: RuleNode; seen: (n: RuleNode | null) => void } & Partial<CriteriaEditorProps>) {
  const [g, setG] = useState<Group>(() => toGroup(start))
  return <CriteriaEditor layout="blocks" maxDepth={1} fields={FIELDS} {...rest} value={g} onChange={(x) => { setG(x); seen(toNode(x)) }} />
}
const heads = () => screen.getAllByRole('heading', { level: 3 }).map((h) => h.textContent)

describe('CriteriaEditor layout="blocks"', () => {
  it('a block each, headed by its joining word; the word follows how they combine', () => {
    const seen = vi.fn()
    render(<Live start={{ all: [city('A'), city('B'), city('C')] }} seen={seen} />)
    expect(heads()).toEqual(['If', 'And', 'And'])
    fireEvent.click(screen.getByRole('radio', { name: 'Any of these' }))
    expect(heads()).toEqual(['If', 'Or', 'Or'])
    fireEvent.click(screen.getByRole('radio', { name: 'None of these' }))
    expect(heads()).toEqual(['If none of these', 'Or', 'Or'])
    expect(seen).toHaveBeenLastCalledWith({ not: { any: [city('A'), city('B'), city('C')] } })
  })
  it('the operators are choices with their notes; the value sits under the one chosen', () => {
    const seen = vi.fn()
    render(<Live start={city('A')} seen={seen} />)
    const how = screen.getByRole('group', { name: 'How it compares' })
    const has = within(how).getByRole('radio', { name: 'contains' })
    expect(document.getElementById(has.getAttribute('aria-describedby')!)).toHaveTextContent('The text appears anywhere in it')
    fireEvent.click(has)
    fireEvent.change(within(how).getByLabelText('Value'), { target: { value: 'York' } })
    expect(seen).toHaveBeenLastCalledWith({ field: 'city', op: 'contains', value: 'York' })
    fireEvent.click(within(how).getByRole('radio', { name: 'is empty' }))
    expect(within(how).queryByLabelText('Value')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Help: City' }))
    expect(screen.getByText('Where the person works.')).toBeInTheDocument()
  })
  it('duplicate, up, down and remove; the ends are off; the focus follows the block', async () => {
    const seen = vi.fn()
    render(<Live start={{ all: [city('A'), city('B')] }} seen={seen} />)
    expect(screen.getByRole('button', { name: 'Move up: City is "A"' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Move down: City is "B"' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Move up: City is "B"' }))
    expect(seen).toHaveBeenLastCalledWith({ all: [city('B'), city('A')] })
    await waitFor(() => expect(document.activeElement).toHaveAttribute('aria-label', 'If: City is "B"'))
    fireEvent.click(screen.getByRole('button', { name: 'Duplicate: City is "B"' }))
    expect(seen).toHaveBeenLastCalledWith({ all: [city('B'), city('B'), city('A')] })
    fireEvent.click(screen.getByRole('button', { name: 'Remove: City is "A"' }))
    expect(seen).toHaveBeenLastCalledWith({ all: [city('B'), city('B')] })
  })
  it('a group inside is edited in the compact layout and goes back as it was', () => {
    const seen = vi.fn()
    const node = { all: [city('A'), { any: [city('B'), city('C')] }] }
    render(<Live start={node} seen={seen} />)
    expect(screen.getByRole('radiogroup', { name: 'Combine the lines' })).toBeInTheDocument()
    fireEvent.change(screen.getByRole('group', { name: 'City is "C"' }).querySelector('input')!, { target: { value: 'D' } })
    expect(seen).toHaveBeenLastCalledWith({ all: [city('A'), { any: [city('B'), city('D')] }] })
  })
  it('without layout it is the compact one, as data access has it', () => {
    render(<Live start={city('A')} seen={vi.fn()} layout={undefined} />)
    expect(screen.queryByRole('heading', { level: 3 })).toBeNull()
    expect(screen.getByRole('combobox', { name: 'Operator' })).toBeInTheDocument()
  })
})

describe('CheckPanel', () => {
  const panel = (criteria: RuleNode, onSave = vi.fn(), onClose = vi.fn()) => {
    render(<CheckPanel check={{ id: 'c', kind: 'check', criteria, then: null, otherwise: null }} fields={FIELDS} onSave={onSave} onClose={onClose} />)
    return { onSave, onClose, save: () => screen.getByRole('button', { name: 'Save criteria' }) }
  }
  it('a new check opens on its first criteria; Save waits for it, and says why; nothing typed closes unasked', () => {
    const { save, onSave, onClose } = panel(NO_CRITERIA)
    expect(heads()).toEqual(['If'])
    expect(save()).toBeDisabled()
    expect(screen.getByText('Every line needs a value.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(onClose).toHaveBeenCalled()
    fireEvent.change(screen.getByLabelText('Value'), { target: { value: 'York' } })
    fireEvent.click(save())
    expect(onSave).toHaveBeenCalledWith(city('York'))
  })
  it('Add criteria in the footer adds a block and goes to it', async () => {
    panel(city('A'))
    fireEvent.click(screen.getByRole('button', { name: 'Add criteria' }))
    expect(heads()).toEqual(['If', 'And'])
    await waitFor(() => expect(document.activeElement).toHaveAttribute('aria-label', 'And: City is …'))
  })
  it('changed criteria are not dropped without asking', () => {
    const ask = vi.spyOn(window, 'confirm').mockReturnValue(false)
    const { onClose } = panel(city('A'))
    fireEvent.change(screen.getByLabelText('Value'), { target: { value: 'B' } })
    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(ask).toHaveBeenCalled()
    expect(onClose).not.toHaveBeenCalled()
    ask.mockRestore()
  })
})
