import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { useState } from 'react'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import type { RuleFieldInfo, RuleNode } from '../../identity/client'
import { hasUnsaved } from '../../primitives/unsaved'
import { StepBuilder } from './StepBuilder'
import { keepChoices } from './RemoveStep'
import { CARD_W, layoutSteps, OUTLET_ROW, START_ID, STUB_H } from './stepLayout'
import { isRefused, moveEarlier, moveLater, NO_CRITERIA, removeStep, walk, type Edited, type ActionNode, type CheckNode, type StepNode } from './stepModel'
import { NEVER, stepProblems } from './stepReview'
import { reachChanges } from './stepReach'
import { criteriaWords, stepName, type StepActionKind } from './stepWords'

// components.md §8: the canvas and the outline of the same steps, every edit on both, laid out by itself.

const FIELDS = [
  { name: 'stage', label: 'Stage', kind: 'enum', tree: null, ops: ['eq', 'in'], variables: [], choices: [{ value: 'new', label: 'New' }, { value: 'won', label: 'Won' }] },
  { name: 'city', label: 'City', kind: 'text', tree: null, ops: ['eq', 'contains'], variables: [], choices: [] },
] as RuleFieldInfo[]
const MAIL: StepActionKind = {
  key: 'email', label: 'Send e-mail', help: 'Sends one e-mail.', describe: (c) => `to ${c.to || 'nobody yet'}`,
  editor: ({ config, onChange }) => <input aria-label="To" value={String(config.to ?? '')} onChange={(e) => onChange({ ...config, to: e.target.value })} />,
  problem: (c) => (c.to ? null : 'Choose who gets it.'),
}
const mail = (id: string, to: string, next: StepNode | null = null): ActionNode => ({ id, kind: 'action', action: 'email', config: { to }, next })
const check = (id: string, stage: string, then: StepNode | null, otherwise: StepNode | null): CheckNode =>
  ({ id, kind: 'check', criteria: { field: 'stage', op: 'eq', value: stage }, then, otherwise })
const FLOW = check('c1', 'won', mail('a1', 'Dana'), check('c2', 'new', mail('a2', 'Sam', mail('a3', 'Kim')), null))

let wide = true
beforeAll(() => {
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  vi.stubGlobal('DOMMatrixReadOnly', class { m22 = 1; constructor() {} })
  vi.stubGlobal('matchMedia', (q: string) => ({ matches: q.includes('min-width') && wide, media: q, addEventListener() {}, removeEventListener() {} }))
  Object.defineProperties(HTMLElement.prototype, { offsetHeight: { configurable: true, get() { return 100 } }, offsetWidth: { configurable: true, get() { return 320 } } })
})
beforeEach(() => { wide = true })

const saved = vi.fn()
function Page({ first = FLOW as StepNode | null, readOnly = false, kinds = [MAIL] }) {
  const [v, setV] = useState(first)
  return <StepBuilder value={v} onChange={(s) => { saved(s); setV(s) }} start={{ title: 'When an order is changed' }} fields={FIELDS} actions={kinds} readOnly={readOnly} />
}
const ids = (s: StepNode | null) => walk(s).map((p) => p.node.id)
const now = () => saved.mock.lastCall![0] as StepNode
const cards = (c: HTMLElement) => [...c.querySelectorAll<HTMLElement>('[data-step]')].map((e) => e.dataset.step)
/** The focus an edit sends to its step has got there (the view's data-focus), however slow the machine. */
const settled = () => waitFor(() => expect(document.querySelector('[data-focus="pending"]')).toBeNull())
/** Opens a menu by its trigger's name and picks an item (Radix opens on Enter). */
async function pick(trigger: RegExp, item: RegExp) {
  await settled()  // the focus of the edit before has moved
  fireEvent.keyDown(screen.getByRole('button', { name: trigger }), { key: 'Enter' })
  fireEvent.click(await screen.findByRole('menuitem', { name: item }))
}

describe('layoutSteps', () => {
  it('Then runs on at its card\'s height, Otherwise below everything of Then; no two cards overlap', () => {
    const heights = new Map([['c1', 200], ['a1', 500], ['c2', 260], ['a2', 90], ['a3', 90]])
    const { cards: at, stubs, width, height } = layoutSteps(FLOW, heights)
    const p = Object.fromEntries(at.map((c) => [c.id, c]))
    expect(p.a1.y).toBe(p.c1.y)
    expect(p.c2.x).toBe(p.a1.x)
    expect(p.c2.y).toBeGreaterThanOrEqual(p.a1.y + 500)  // a tall Then pushes Otherwise down
    expect([p.a2.y, p.a3.y]).toEqual([p.c2.y, p.c2.y])
    const boxes = [...at.filter((c) => c.id !== START_ID).map((c) => ({ ...c, w: CARD_W, h: heights.get(c.id)! })), ...stubs.map((s) => ({ ...s, w: 140, h: STUB_H }))]
    for (const a of boxes) for (const b of boxes) {
      if (a !== b) expect(a.x + a.w <= b.x || b.x + b.w <= a.x || a.y + a.h <= b.y || b.y + b.h <= a.y, `${a.id} on ${b.id}`).toBe(true)
      expect(a.x + a.w <= width && a.y + a.h <= height).toBe(true)
    }
  })
  it('a line leaves from its own way out and comes in at its step; an unused way out of a check says so', () => {
    const { lines, stubs, cards: at } = layoutSteps(FLOW, new Map([['c1', 200], ['c2', 200]]))
    const y = (k: string) => lines.find((l) => l.key === k)!.y1
    expect(y('c1:otherwise') - y('c1:then')).toBe(OUTLET_ROW)
    expect(lines.filter((l) => !l.quiet)).toHaveLength(at.length - 1)
    expect(stubs.map((s) => s.id)).toEqual(['c2:otherwise'])          // not after an action: nothing more is expected there
    expect(layoutSteps(null).stubs.map((s) => s.id)).toEqual(['start:next'])
  })
})

describe('the words on a card', () => {
  it('a line each, with the word between; "None of"; nothing yet', () => {
    const a = { field: 'stage', op: 'eq', value: 'won' }, b = { field: 'city', op: 'contains', value: 'York' }
    expect(criteriaWords({ all: [a, b] }, FIELDS)).toEqual({ lead: null, join: 'AND', lines: ['Stage is Won', 'City contains "York"'] })
    expect(criteriaWords({ any: [a, b] }, FIELDS).join).toBe('OR')
    expect(criteriaWords({ not: { any: [a, b] } }, FIELDS)).toEqual({ lead: 'None of:', join: 'OR', lines: ['Stage is Won', 'City contains "York"'] })
    expect(criteriaWords(a, FIELDS).lines).toEqual(['Stage is Won'])
    expect(criteriaWords(NO_CRITERIA, FIELDS).lines).toEqual([])
    expect(stepName(FLOW, FIELDS, [MAIL])).toBe('Check if Stage is Won')
    expect(stepName({ ...mail('x', ''), action: 'fax' }, FIELDS, [MAIL])).toBe('fax (no longer offered)')
  })
})

describe('who an edit reaches', () => {
  const said = (before: StepNode, e: Edited) => reachChanges(before, isRefused(e) ? null : e.steps, FIELDS, [MAIL])
  it('an action before its check: every record; back behind it: only those; a check taken away', () => {
    const f = check('c', 'won', mail('a', 'Dana'), null)
    const out = moveEarlier(f, 'a')
    expect(said(f, out)).toEqual(['Send e-mail to Dana: now runs for every record, not only when Stage is Won.'])
    const e = out as { steps: StepNode }
    expect(said(e.steps, moveLater(e.steps, 'a'))).toEqual(['Send e-mail to Dana: now runs only when Stage is Won, no longer for every record.'])
    expect(said(f, removeStep(f, 'c', 'then'))).toEqual(['Send e-mail to Dana: now runs for every record, not only when Stage is Won.'])
  })
  it('two checks trading places: Otherwise in words, "and N more"; an action among actions: nothing to say', () => {
    expect(said(FLOW, moveEarlier(FLOW, 'c2'))).toEqual([
      'Send e-mail to Sam: now runs when Stage is New; before, when not (Stage is Won), and Stage is New.',
      'Send e-mail to Kim: now runs when Stage is New; before, when not (Stage is Won), and Stage is New.',
      'And 1 more action changed in the same way.'])
    expect(said(FLOW, moveEarlier(FLOW, 'a3'))).toEqual([])
    expect(said(FLOW, removeStep(FLOW, 'a2'))).toEqual([])              // the removed one is gone, the rest is as it was
  })
})

describe.each([['canvas'], ['outline']])('StepBuilder, %s', (view) => {
  const show = async (props = {}) => {
    saved.mockClear()
    wide = view === 'canvas'
    const r = render(<Page {...props} />)
    await waitFor(() => expect(r.container.querySelector(view === 'canvas' ? '[data-step-canvas]' : '[data-step-outline]')).toBeTruthy())
    return r
  }
  it('the steps in reading order, once, as named groups with their words; only one of the two views', async () => {
    const { container } = await show()
    expect(cards(container)).toEqual(['start', 'c1', 'a1', 'c2', 'a2', 'a3'])
    expect(within(screen.getByRole('group', { name: 'Check if Stage is Won' })).getByText('Stage is Won')).toBeInTheDocument()
    expect(screen.getByRole('group', { name: 'Send e-mail to Sam' })).toBeInTheDocument()
    expect(screen.getAllByText('Nothing happens')).toHaveLength(1)
    expect(container.querySelectorAll('[data-step-canvas], [data-step-outline]')).toHaveLength(1)
    expect(container.querySelector('[role=application]')).toBeNull()
  })
  it('adds a step at a way out, asks what it needs, and gives it the focus', async () => {
    const { container } = await show()
    await pick(/^Add a step: Otherwise, after Check if Stage is New/, /^Send e-mail/)
    const panel = await screen.findByRole('dialog', { name: 'Send e-mail' })
    expect(within(panel).getByRole('button', { name: 'Save' })).toBeDisabled()   // to nobody
    fireEvent.change(within(panel).getByLabelText('To'), { target: { value: 'Ann' } })
    fireEvent.click(within(panel).getByRole('button', { name: 'Save' }))
    expect(walk(now()).find((p) => p.node.id === 's6')).toMatchObject({ at: { from: 'c2', branch: 'otherwise' }, node: { config: { to: 'Ann' } } })
    await waitFor(() => expect((document.activeElement as HTMLElement).dataset.step).toBe('s6'))
    expect(container.querySelectorAll('[data-step]')).toHaveLength(7)
  })
  it('a new check goes in front of what was there', async () => {
    await show()
    await pick(/^Add a step: Then, after When an order/, /^Check if/)
    expect(await screen.findByRole('dialog', { name: 'Edit criteria' })).toBeInTheDocument()
    expect(now()).toMatchObject({ kind: 'check', criteria: NO_CRITERIA, then: { id: 'c1' }, otherwise: null })
  })
  it('duplicate, move, remove, undo and redo', async () => {
    await show()
    await pick(/^Actions: Send e-mail to Sam/, /^Duplicate/)
    expect(ids(now())).toEqual(['c1', 'a1', 'c2', 'a2', 's6', 'a3'])
    await pick(/^Actions: Send e-mail to Kim/, /^Move earlier/)
    expect(ids(now())).toEqual(['c1', 'a1', 'c2', 'a2', 'a3', 's6'])
    await pick(/^Actions: Send e-mail to Kim/, /^Remove/)
    expect(ids(now())).toEqual(['c1', 'a1', 'c2', 'a2', 's6'])
    expect(screen.getByRole('status')).toHaveTextContent('Removed: Send e-mail to Kim. Undo brings it back.')
    for (let i = 0; i < 3; i++) fireEvent.click(screen.getByRole('button', { name: 'Undo' }))
    expect(now()).toBe(FLOW)                                            // exactly what it was
    expect(screen.getByRole('button', { name: 'Undo' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Redo' }))
    expect(ids(now())).toEqual(['c1', 'a1', 'c2', 'a2', 's6', 'a3'])
  })
  it('an action moved past its check: who it reaches now is said, with Undo beside it', async () => {
    await show()
    await pick(/^Actions: Send e-mail to Dana/, /^Move earlier/)
    const note = screen.getByRole('region', { name: 'Who is reached now' })
    const words = 'Send e-mail to Dana: now runs for every record, not only when Stage is Won.'
    expect(note).toHaveTextContent(words)
    expect(screen.getByRole('status')).toHaveTextContent(words)
    fireEvent.click(within(note).getByRole('button', { name: 'Undo this' }))
    expect(now()).toBe(FLOW)
    expect(screen.queryByRole('region', { name: 'Who is reached now' })).toBeNull()
    await waitFor(() => expect((document.activeElement as HTMLElement).dataset.step).toBe('a1'))
    await pick(/^Actions: Send e-mail to Kim/, /^Move earlier/)          // still under the same checks
    expect(screen.queryByRole('region', { name: 'Who is reached now' })).toBeNull()
  })
  it('what cannot be done is greyed with why', async () => {
    await show()
    fireEvent.keyDown(screen.getByRole('button', { name: /^Actions: Check if Stage is Won/ }), { key: 'Enter' })
    const item = await screen.findByRole('menuitem', { name: /^Move earlier/ })
    expect(item).toHaveTextContent('It is the first step.')
    fireEvent.click(item)
    expect(saved).not.toHaveBeenCalled()
  })
  it('removing a check asks which steps stay, and does nothing before it is said', async () => {
    await show()
    await pick(/^Actions: Check if Stage is Won/, /^Remove/)
    const d = await screen.findByRole('dialog', { name: 'Remove this check?' })
    const go = within(d).getByRole('button', { name: 'Remove check' })
    expect(go).toBeDisabled()
    expect(saved).not.toHaveBeenCalled()
    fireEvent.click(within(d).getByRole('radio', { name: 'Keep the Otherwise steps (3)' }))
    fireEvent.click(go)
    expect(ids(now())).toEqual(['c2', 'a2', 'a3'])
  })
  it('the remove shortcut is grey and shows only on the card under the pointer or with the focus', async () => {
    await show()
    const shortcuts = [...document.querySelectorAll<HTMLElement>('[data-remove-shortcut]')]
    if (view === 'outline') { expect(shortcuts).toHaveLength(0); return }
    expect(shortcuts.length).toBeGreaterThan(0)
    for (const b of shortcuts) {
      expect(b.className).not.toMatch(/danger/)
      expect(b.className).toMatch(/\bopacity-0\b/)
      expect(b.className).toMatch(/group-hover\/card:opacity-100/)
      expect(b.className).toMatch(/group-focus-within\/card:opacity-100/)
    }
  })
  it('read-only: the same steps, nothing to change; Expand, Help and Show all stay', async () => {
    await show({ readOnly: true })
    expect(screen.getByRole('group', { name: 'Check if Stage is Won' })).toBeInTheDocument()
    for (const n of [/^Add a step/, /^Actions/, /^Edit/, /^Undo/, /^Redo/]) expect(screen.queryByRole('button', { name: n })).toBeNull()
    expect(screen.queryByTitle('Remove')).toBeNull()
    expect(screen.getAllByRole('button', { name: /^(Expand|Collapse): / })).toHaveLength(5)
    expect(screen.getAllByRole('button', { name: /^Help: / }).length).toBeGreaterThan(0)
  })
})

describe('stepProblems', () => {
  const at = (steps: StepNode | null) => stepProblems(steps, [MAIL]).map((p) => [p.id, p.text])
  const amount = (op: string, value: unknown) => ({ field: 'amount', op, value })
  const two = (a: RuleNode, b: RuleNode): StepNode =>   // b is checked where a did not match and where it did
    ({ id: 'c', kind: 'check', criteria: a, then: { id: 'd', kind: 'check', criteria: b, then: mail('yes', 'A'), otherwise: mail('no', 'B') }, otherwise: null })
  it('sound steps have none; no steps, an empty check, an action with nobody, one nobody offers', () => {
    expect(at(FLOW)).toEqual([])
    expect(at(null)).toEqual([['start', 'Nothing happens yet: add a step.']])
    expect(at({ ...check('c', 'won', mail('a', ''), null), criteria: NO_CRITERIA })).toEqual([
      ['c', 'Say which records this is for: it has no criteria.'], ['a', 'Choose who gets it.']])
    expect(at(check('c', '', mail('a', 'x'), null))).toEqual([['c', 'Every line needs a value.']])
    expect(at(check('c', 'won', null, null))[0][1]).toMatch(/^Nothing happens either way/)
    expect(at({ ...mail('a', 'x'), action: 'fax' })).toEqual([['a', 'This action is no longer offered: remove it.']])
  })
  it('a branch nobody reaches: the same field already decided on the way', () => {
    const won = { field: 'stage', op: 'eq', value: 'won' }, fresh = { field: 'stage', op: 'eq', value: 'new' }
    expect(at(two(won, fresh))).toEqual([['yes', `${NEVER} never matches the check before it.`]])
    expect(at(two(won, won))[0][0]).toBe('no')                              // always matches: Otherwise is dead
    expect(at(two(won, { field: 'stage', op: 'in', value: ['won', 'new'] }))[0][0]).toBe('no')
    expect(at(two({ all: [won, amount('gte', 1000)] }, amount('lt', 500)))[0][0]).toBe('yes')
    expect(at(two(amount('gt', 10), amount('gte', 10)))[0][0]).toBe('no')
    expect(at(check('c', 'won', mail('a', 'x'), check('d', 'won', mail('b', 'y'), null)))[0][0]).toBe('b')   // the same again under Otherwise
    expect(at({ ...check('c', '', mail('a', 'x'), null), criteria: { all: [won, fresh] } })[0][0]).toBe('a')  // against itself
  })
  it('what is not certain is not called dead', () => {
    const won = { field: 'stage', op: 'eq', value: 'won' }
    for (const [a, b] of [
      [won, { field: 'city', op: 'eq', value: 'x' }],                       // another field
      [{ field: 'city', op: 'eq', value: 'York' }, { field: 'city', op: 'eq', value: 'york' }],   // case
      [{ any: [won, { field: 'city', op: 'eq', value: 'x' }] }, { field: 'stage', op: 'eq', value: 'new' }],
      [amount('gte', 10), amount('lte', 10)], [amount('gt', 10), amount('gt', 20)],
      [{ field: 'owner', op: 'eq', value: { var: 'me.user_id' } }, { field: 'owner', op: 'eq', value: 'u1' }],
      [{ not: won }, { not: { field: 'stage', op: 'eq', value: 'new' } }],
    ] as [RuleNode, RuleNode][]) expect(at(two(a, b)), JSON.stringify([a, b])).toEqual([])
    // not (Stage is Won) is no Stage at all, too: "Stage is New" after it is open
    expect(at(check('c', 'won', mail('a', 'x'), check('d', 'new', mail('b', 'y'), mail('z', 'q'))))).toEqual([])
  })
})

describe('summary, review and save', () => {
  const HALF = check('c1', 'won', mail('a1', ''), null)
  function Saver({ first, onSave }: { first: StepNode; onSave: (s: StepNode | null) => Promise<void> }) {
    const [v, setV] = useState<StepNode | null>(first)
    return <StepBuilder value={v} onChange={setV} onSave={onSave} start={{ title: 'When an order is changed' }} fields={FIELDS} actions={[MAIL]} />
  }
  it('what is wrong: on the card, in the list with a link to it, and Save off until it is right', async () => {
    wide = false
    const onSave = vi.fn(async () => undefined)
    render(<Saver first={HALF} onSave={onSave} />)
    const review = screen.getByRole('region', { name: 'Review steps' }), save = screen.getByRole('button', { name: 'Save steps' })
    expect(save).toBeDisabled()
    expect(within(screen.getByRole('group', { name: /^Send e-mail to nobody/ })).getByText('Choose who gets it.')).toBeInTheDocument()
    fireEvent.click(within(review).getByRole('button', { name: /^Send e-mail to nobody yet/ }))
    await waitFor(() => expect((document.activeElement as HTMLElement).dataset.step).toBe('a1'))
    await pick(/^Actions: Send e-mail to nobody/, /^Edit/)
    fireEvent.change(await screen.findByLabelText('To'), { target: { value: 'Ann' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(within(review).getByText('Every step is complete.')).toBeInTheDocument()
    expect(hasUnsaved()).toBe(true)
    fireEvent.click(save)
    await waitFor(() => expect(onSave).toHaveBeenCalledWith(expect.objectContaining({ then: expect.objectContaining({ config: { to: 'Ann' } }) })))
    await waitFor(() => expect(hasUnsaved()).toBe(false))
    expect(save).toBeDisabled()                                            // nothing left to save
  })
  it('something changed and something wrong: Save stays off', async () => {
    wide = false
    render(<Saver first={FLOW} onSave={async () => undefined} />)
    const save = screen.getByRole('button', { name: 'Save steps' })
    expect(save).toBeDisabled()                                            // nothing changed yet
    await pick(/^Actions: Send e-mail to Sam/, /^Duplicate/)
    expect(save).toBeEnabled()
    await pick(/^Add a step: Otherwise, after Check if Stage is New/, /^Send e-mail/)
    fireEvent.click(await screen.findByRole('button', { name: 'Close' }))
    expect(save).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }))
    expect(save).toBeEnabled()
  })
  it('the summary follows the steps; read-only has it and no review', async () => {
    wide = false
    const { unmount } = render(<Page />)
    const said = screen.getByRole('region', { name: 'What this rule does' })
    expect(within(said).getAllByRole('listitem').map((l) => l.textContent)).toEqual([
      '•If Stage is Won: send e-mail to Dana.', '•Otherwise, if Stage is New: send e-mail to Sam; then send e-mail to Kim.', '•Otherwise: nothing happens.'])
    await pick(/^Actions: Send e-mail to Kim/, /^Remove/)
    expect(said).not.toHaveTextContent('Kim')
    unmount()
    render(<Page readOnly />)
    expect(screen.getByRole('region', { name: 'What this rule does' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Review steps' })).toBeNull()
  })
  it('Undo that goes off gives the focus to Redo', async () => {
    wide = false
    render(<Page />)
    await pick(/^Actions: Send e-mail to Sam/, /^Duplicate/)
    expect(document.querySelector('[data-focus="pending"]')).toBeTruthy()  // the state is real: the focus is on its way
    await settled()
    const undo = screen.getByRole('button', { name: 'Undo' })
    undo.focus()
    fireEvent.click(undo)
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Redo' })))
  })
})

describe('StepBuilder', () => {
  it('another kind of action is only data: it is offered, shown and edited', async () => {
    wide = false
    const task: StepActionKind = { key: 'task', label: 'Make a task', help: 'Adds one task.', describe: (c) => `“${c.title}”`, first: { title: 'Call' }, editor: () => <p>Task form</p> }
    render(<Page first={null} kinds={[MAIL, task]} />)
    await pick(/^Add a step: Then, after/, /^Make a task/)
    expect(await screen.findByText('Task form')).toBeInTheDocument()
    expect(now()).toMatchObject({ action: 'task', config: { title: 'Call' } })
  })
  it('long criteria: three lines, "+1 more", Show all', () => {
    wide = false
    const four = { all: ['a', 'b', 'c', 'd'].map((v) => ({ field: 'city', op: 'contains', value: v })) }
    render(<Page first={{ ...check('c', 'new', null, null), criteria: four }} />)
    expect(screen.getByText('+1 more')).toBeInTheDocument()
    expect(screen.queryByText('City contains "d"')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Show all' }))
    expect(screen.getByText('City contains "d"')).toBeInTheDocument()
  })
  it('another value from outside starts undo anew: undo never brings back another rule', async () => {
    wide = false
    const p = { start: { title: 'x' }, fields: FIELDS, actions: [MAIL] }
    let v: StepNode | null = FLOW
    const r = render(<StepBuilder {...p} value={v} onChange={(s) => { v = s }} />)
    await pick(/^Actions: Send e-mail to Sam/, /^Duplicate/)
    r.rerender(<StepBuilder {...p} value={v} />)
    expect(screen.getByRole('button', { name: 'Undo' })).toBeEnabled()
    await act(async () => r.rerender(<StepBuilder {...p} value={mail('z', 'Zoe')} />))
    expect(screen.getByRole('button', { name: 'Undo' })).toBeDisabled()
  })
  it('keepChoices: both branches: three choices; one: its own or none', () => {
    expect(keepChoices(FLOW).map((c) => c.value)).toEqual(['then', 'otherwise', 'none'])
    expect(keepChoices(FLOW.otherwise as CheckNode).map((c) => c.value)).toEqual(['then', 'none'])
  })
})
