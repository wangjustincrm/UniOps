import { describe, expect, it } from 'vitest'
import {
  MAX_CHECKS_DEEP, MAX_STEPS, NO_CRITERIA, addStep, checksDeep, countSteps, duplicateStep, earlierWhy, findStep, isRefused, laterWhy, moveEarlier, moveLater,
  mustChoose, overLimit, pushHistory, redo, removeStep, setConfig, setCriteria, startHistory, undo, walk,
  type ActionNode, type CheckNode, type Edited, type StepNode,
} from './stepModel'

// components.md §8, slice (a): every edit of a rule's steps, as pure functions on the tree the server stores.

const mail = (id: string, next: StepNode | null = null): ActionNode => ({ id, kind: 'action', action: 'email', config: { to: id }, next })
const check = (id: string, then: StepNode | null = null, otherwise: StepNode | null = null): CheckNode =>
  ({ id, kind: 'check', criteria: { field: 'city', op: 'eq', value: id }, then, otherwise })
/** The tree in one line: check(then|otherwise), action>next. */
const say = (n: StepNode | null): string => (!n ? '-' : n.kind === 'check' ? `${n.id}(${say(n.then)}|${say(n.otherwise)})` : `${n.id}${n.next ? `>${say(n.next)}` : ''}`)
const done = (e: Edited) => { if (isRefused(e)) throw new Error(e.refused); return e }
// the user's sample's shape: two checks, the second under Otherwise, an action under each Then
const FLOW = check('A', mail('a'), check('B', mail('b')))

describe('reading', () => {
  it('walks in reading order with where each step hangs; counts steps and checks one after the other', () => {
    expect(walk(FLOW).map((p) => [p.node.id, p.at.from, p.at.branch, p.depth])).toEqual([
      ['A', null, 'next', 0], ['a', 'A', 'then', 1], ['B', 'A', 'otherwise', 1], ['b', 'B', 'then', 2]])
    expect([countSteps(FLOW), checksDeep(FLOW), countSteps(null), checksDeep(null)]).toEqual([4, 2, 0, 0])
    // side by side is not one after the other
    expect(checksDeep(check('x', check('y'), check('z')))).toBe(2)
  })
})

describe('adding', () => {
  it('at an empty way out, at the start, and in front of what is there', () => {
    const e = done(addStep(FLOW, { from: 'B', branch: 'otherwise' }, { kind: 'action', action: 'email', config: { to: 'x' } }))
    expect(say(e.steps)).toBe('A(a|B(b|s5))')
    expect(findStep(e.steps, e.focus!)!.node).toEqual({ id: 's5', kind: 'action', action: 'email', config: { to: 'x' }, next: null })
    expect(say(done(addStep(null, { from: null, branch: 'next' }, { kind: 'check' })).steps)).toBe('s1(-|-)')
    // between: the old steps go on, under Then of a check and next after an action
    expect(say(done(addStep(FLOW, { from: null, branch: 'next' }, { kind: 'check' })).steps)).toBe('s5(A(a|B(b|-))|-)')
    expect(say(done(addStep(FLOW, { from: 'A', branch: 'then' }, { kind: 'action', action: 'email' })).steps)).toBe('A(s5>a|B(b|-))')
    expect((done(addStep(null, { from: null, branch: 'next' }, { kind: 'check' })).steps as CheckNode).criteria).toEqual(NO_CRITERIA)
  })
  it('never changes the tree it was given, and keeps the steps it did not touch', () => {
    const before = JSON.stringify(FLOW)
    const e = done(addStep(FLOW, { from: 'B', branch: 'otherwise' }, { kind: 'check' }))
    expect(JSON.stringify(FLOW)).toBe(before)
    expect((e.steps as CheckNode).then).toBe(FLOW.then)
  })
  it('an id is never used twice, whatever the tree already names its steps', () => {
    let t: StepNode | null = mail('s2')
    for (let i = 0; i < 5; i++) t = done(addStep(t, { from: 's2', branch: 'next' }, { kind: 'action', action: 'email' })).steps
    const ids = walk(t).map((p) => p.node.id)
    expect(new Set(ids).size).toBe(6)
  })
  it('stops at the limits, in words', () => {
    let t: StepNode | null = null
    for (let i = 0; i < MAX_STEPS; i++) t = done(addStep(t, { from: null, branch: 'next' }, { kind: 'action', action: 'email' })).steps  // admit: 30
    expect(addStep(t, { from: null, branch: 'next' }, { kind: 'action', action: 'email' })).toEqual({ refused: 'At most 30 steps.' })
    let c: StepNode | null = null
    for (let i = 0; i < MAX_CHECKS_DEEP; i++) c = done(addStep(c, { from: null, branch: 'next' }, { kind: 'check' })).steps
    expect(overLimit(c)).toBeNull()
    expect(addStep(c, { from: null, branch: 'next' }, { kind: 'check' })).toEqual({ refused: 'At most 6 checks one after the other.' })
  })
})

describe('changing', () => {
  it('criteria of a check, config of an action; never of the other kind', () => {
    const c = { field: 'city', op: 'eq', value: 'Regina' }
    expect((done(setCriteria(FLOW, 'B', c)).steps as CheckNode).otherwise).toMatchObject({ id: 'B', criteria: c, then: { id: 'b' } })
    expect(findStep(done(setConfig(FLOW, 'b', { to: 'Dana' })).steps, 'b')!.node).toMatchObject({ config: { to: 'Dana' } })
    expect(isRefused(setCriteria(FLOW, 'a', c)) && isRefused(setConfig(FLOW, 'A', {})) && isRefused(setConfig(FLOW, 'gone', {}))).toBe(true)
  })
})

describe('removing', () => {
  it('an action: what was next takes its place', () => {
    expect(done(removeStep(mail('x', mail('y')), 'x'))).toEqual({ steps: mail('y'), focus: 'y' })
    expect(done(removeStep(FLOW, 'b'))).toMatchObject({ focus: 'B' })
  })
  it('a check with steps on both sides asks which side stays; the other goes with it', () => {
    expect(mustChoose(FLOW)).toBe(true)
    expect(removeStep(FLOW, 'A')).toEqual({ refused: 'Say which branch stays.' })
    expect(say(done(removeStep(FLOW, 'A', 'then')).steps)).toBe('a')
    expect(say(done(removeStep(FLOW, 'A', 'otherwise')).steps)).toBe('B(b|-)')
    expect(done(removeStep(FLOW, 'A', 'none'))).toEqual({ steps: null, focus: null })
  })
  it('with steps on one side only, that side stays without asking', () => {
    expect(say(done(removeStep(FLOW, 'B')).steps)).toBe('A(a|b)')
    expect(say(done(removeStep(check('x', null, mail('y')), 'x')).steps)).toBe('y')
  })
})

describe('duplicating', () => {
  it('an action: once more, next, with a config of its own', () => {
    const e = done(duplicateStep(mail('x', mail('y')), 'x'))
    expect(say(e.steps)).toBe('x>s3>y')
    const [x, made] = walk(e.steps).map((p) => p.node as ActionNode)
    expect(made.config).toEqual(x.config)
    expect(made.config).not.toBe(x.config)
  })
  it('a check: with its Then steps, tried when this one does not match, before what was there', () => {
    const e = done(duplicateStep(FLOW, 'A'))
    expect(say(e.steps)).toBe('A(a|s5(s6|B(b|-)))')
    expect(e.focus).toBe('s5')
    expect(new Set(walk(e.steps).map((p) => p.node.id)).size).toBe(6)
  })
  it('refused over the limits', () => {
    let c: StepNode | null = null
    for (let i = 0; i < MAX_CHECKS_DEEP; i++) c = check(`c${i}`, null, c)
    expect(duplicateStep(c, 'c0')).toEqual({ refused: 'At most 6 checks one after the other.' })
  })
})

describe('moving', () => {
  it('two checks in an Otherwise chain are tried in the other order, each with its own Then', () => {
    expect(say(done(moveEarlier(FLOW, 'B')).steps)).toBe('B(b|A(a|-))')
    expect(say(done(moveLater(FLOW, 'A')).steps)).toBe('B(b|A(a|-))')          // the same, from the other side
    expect(say(done(moveEarlier(done(moveEarlier(FLOW, 'B')).steps, 'A')).steps)).toBe(say(FLOW))  // and back
  })
  it('an action before the check it was under; a check before an action takes it under Then', () => {
    expect(say(done(moveEarlier(FLOW, 'a')).steps)).toBe('a>A(-|B(b|-))')
    expect(say(done(moveEarlier(mail('x', check('C', mail('y'), mail('z'))), 'C')).steps)).toBe('C(x>y|z)')
    expect(say(done(moveLater(mail('x', mail('y')), 'x')).steps)).toBe('y>x')
  })
  it('no step is ever lost or made', () => {
    for (const p of walk(FLOW)) for (const f of [moveEarlier, moveLater]) {
      const e = f(FLOW, p.node.id)
      if (!isRefused(e)) expect(walk(e.steps).map((q) => q.node.id).sort()).toEqual(['A', 'B', 'a', 'b'])
    }
  })
  it('the first and the last say why not', () => {
    expect([earlierWhy(FLOW, 'A'), earlierWhy(FLOW, 'a')]).toEqual(['It is the first step.', null])
    expect([laterWhy(FLOW, 'b'), laterWhy(FLOW, 'A')]).toEqual(['It is the last step.', null])
    expect(moveEarlier(FLOW, 'A')).toEqual({ refused: 'It is the first step.' })
    expect(moveLater(FLOW, 'b')).toEqual({ refused: 'It is the last step.' })
  })
})

describe('undo', () => {
  it('back and forward; a new edit forgets the undone ones; no edit is no step', () => {
    let h = startHistory(null)
    h = pushHistory(h, FLOW)
    h = pushHistory(h, FLOW)
    expect(h.past).toEqual([null])
    h = undo(h)
    expect(h.now).toBeNull()
    expect(undo(h)).toBe(h)
    expect(redo(h).now).toBe(FLOW)
    const other = mail('m')
    h = pushHistory(h, other)
    expect(redo(h).now).toBe(other)
  })
})
