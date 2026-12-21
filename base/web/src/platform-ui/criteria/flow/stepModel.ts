import type { RuleNode } from '../../identity/client'

// The step builder's model (components.md §8): a rule's steps as a tree, and every edit of it as a pure function, so
// the canvas, the outline and undo all do the same thing. A tree cannot hold a loop; nothing here knows what an action does.

/** "Check if…": which way a record goes. */
export interface CheckNode { id: string; kind: 'check'; criteria: RuleNode; then: StepNode | null; otherwise: StepNode | null }
/** Something that is done; `action` is a kind the page offers, `config` what that kind needs. */
export interface ActionNode { id: string; kind: 'action'; action: string; config: Record<string, unknown>; next: StepNode | null }
export type StepNode = CheckNode | ActionNode
/** What the server stores. */
export interface StepTree { steps: StepNode | null }

export type Branch = 'then' | 'otherwise' | 'next'
/** A way out of a step (or of the start: `from` null). An empty one is where a step may come. */
export interface Outlet { from: string | null; branch: Branch }
/** What to add: a check, or an action of a kind with its first config. */
export type NewStep = { kind: 'check' } | { kind: 'action'; action: string; config?: Record<string, unknown> }

export const MAX_STEPS = 30
export const MAX_CHECKS_DEEP = 6
/** A check nobody has given criteria yet: complete in shape, refused on save (the review says so). */
export const NO_CRITERIA: RuleNode = { all: [] }

/** The ways out of a step, in reading order. */
export const branchesOf = (n: StepNode): Branch[] => (n.kind === 'check' ? ['then', 'otherwise'] : ['next'])
export function childAt(n: StepNode, b: Branch): StepNode | null {
  if (n.kind === 'check') return b === 'then' ? n.then : b === 'otherwise' ? n.otherwise : null
  return b === 'next' ? n.next : null
}
function withChild(n: StepNode, b: Branch, child: StepNode | null): StepNode {
  if (n.kind === 'action') return { ...n, next: child }
  return b === 'then' ? { ...n, then: child } : { ...n, otherwise: child }
}

/** Every step in reading order (a step, then what is under Then, then under Otherwise), with where it hangs. */
export interface Placed { node: StepNode; at: Outlet; depth: number }
export function walk(steps: StepNode | null, at: Outlet = { from: null, branch: 'next' }, depth = 0): Placed[] {
  if (!steps) return []
  return [{ node: steps, at, depth }, ...branchesOf(steps).flatMap((b) => walk(childAt(steps, b), { from: steps.id, branch: b }, depth + 1))]
}
export const findStep = (steps: StepNode | null, id: string): Placed | undefined => walk(steps).find((p) => p.node.id === id)
export const countSteps = (steps: StepNode | null): number => walk(steps).length
/** The most checks a record can pass one after the other. */
export function checksDeep(n: StepNode | null): number {
  if (!n) return 0
  const under = Math.max(...branchesOf(n).map((b) => checksDeep(childAt(n, b))))
  return under + (n.kind === 'check' ? 1 : 0)
}

/** Why a tree is over the limits, in words (null: it is not). */
export function overLimit(steps: StepNode | null): string | null {
  if (countSteps(steps) > MAX_STEPS) return `At most ${MAX_STEPS} steps.`
  if (checksDeep(steps) > MAX_CHECKS_DEEP) return `At most ${MAX_CHECKS_DEEP} checks one after the other.`
  return null
}

/** A new id, not used in the tree: "s1", "s2"… (an id is only a name inside its own tree). */
export function freshId(steps: StepNode | null, taken: Iterable<string> = []): string {
  const used = new Set([...walk(steps).map((p) => p.node.id), ...taken])
  let n = used.size + 1
  while (used.has(`s${n}`)) n++
  return `s${n}`
}

function replaceAt(steps: StepNode | null, at: Outlet, put: (old: StepNode | null) => StepNode | null): StepNode | null {
  if (at.from === null) return put(steps)
  if (!steps) return null
  if (steps.id === at.from) return withChild(steps, at.branch, put(childAt(steps, at.branch)))
  // only the path to it is copied: a step that did not change stays the same object
  for (const b of branchesOf(steps)) {
    const child = childAt(steps, b)
    if (child && (child.id === at.from || findStep(child, at.from))) return withChild(steps, b, replaceAt(child, at, put))
  }
  return steps
}

/** Whatever an edit gives: the new tree and the step to show, or why it cannot be done. */
export type Edited = { steps: StepNode | null; focus: string | null } | { refused: string }
const checked = (steps: StepNode | null, focus: string | null): Edited => {
  const why = overLimit(steps)
  return why ? { refused: why } : { steps, focus }
}
export const isRefused = (e: Edited): e is { refused: string } => 'refused' in e

/** A new step at a way out. What was there already comes after it: under Then of a new check, next after an action. */
export function addStep(steps: StepNode | null, at: Outlet, add: NewStep): Edited {
  const id = freshId(steps)
  return checked(replaceAt(steps, at, (old) => (add.kind === 'check'
    ? { id, kind: 'check', criteria: NO_CRITERIA, then: old, otherwise: null }
    : { id, kind: 'action', action: add.action, config: add.config ?? {}, next: old })), id)
}

export function setCriteria(steps: StepNode | null, id: string, criteria: RuleNode): Edited {
  const p = findStep(steps, id)
  if (p?.node.kind !== 'check') return { refused: 'This step is no longer there.' }
  return { steps: replaceAt(steps, p.at, (n) => ({ ...(n as CheckNode), criteria })), focus: id }
}
export function setConfig(steps: StepNode | null, id: string, config: Record<string, unknown>): Edited {
  const p = findStep(steps, id)
  if (p?.node.kind !== 'action') return { refused: 'This step is no longer there.' }
  return { steps: replaceAt(steps, p.at, (n) => ({ ...(n as ActionNode), config })), focus: id }
}

/** Whether removing a check has to ask: both its branches hold steps, and only one can take its place. */
export const mustChoose = (n: StepNode): boolean => n.kind === 'check' && !!n.then && !!n.otherwise

/** Take a step away. After an action comes what was next. A check's place is taken by the branch `keep` names, the
 *  other goes with it ('none': both go); not said, the only branch that holds steps stays. */
export function removeStep(steps: StepNode | null, id: string, keep?: 'then' | 'otherwise' | 'none'): Edited {
  const p = findStep(steps, id)
  if (!p) return { refused: 'This step is no longer there.' }
  const n = p.node
  if (n.kind === 'check' && !keep && mustChoose(n)) return { refused: 'Say which branch stays.' }
  const stays = n.kind === 'action' ? n.next : keep === 'none' ? null : keep ? n[keep] : n.then ?? n.otherwise
  return { steps: replaceAt(steps, p.at, () => stays), focus: stays?.id ?? p.at.from }
}

function copy(n: StepNode | null, name: () => string): StepNode | null {
  if (!n) return null
  const id = name()
  return n.kind === 'check' ? { ...n, id, then: copy(n.then, name), otherwise: copy(n.otherwise, name) }
    : { ...n, id, config: structuredClone(n.config), next: copy(n.next, name) }
}

/** A copy right after a step. An action's: the action alone, next. A check's: the check with its Then steps, tried when
 *  this one does not match (at the head of its Otherwise, in front of what was there): "the same, for other records". */
export function duplicateStep(steps: StepNode | null, id: string): Edited {
  const p = findStep(steps, id)
  if (!p) return { refused: 'This step is no longer there.' }
  const taken: string[] = []
  const name = () => { const x = freshId(steps, taken); taken.push(x); return x }
  const n = p.node
  const made = n.kind === 'check'
    ? { ...n, id: name(), then: copy(n.then, name), otherwise: n.otherwise }
    : { ...n, id: name(), config: structuredClone(n.config), next: n.next }
  return checked(replaceAt(steps, { from: id, branch: n.kind === 'check' ? 'otherwise' : 'next' }, () => made), made.id)
}

/** The branch of a step that goes on when another trades places with it: the one it hung from, or its own first. */
const through = (n: StepNode, b: Branch): Branch => (n.kind === 'action' ? 'next' : b === 'next' ? 'then' : b)

/** Why a step cannot move earlier (null: it can). */
export function earlierWhy(steps: StepNode | null, id: string): string | null {
  const p = findStep(steps, id)
  return !p || p.at.from === null ? 'It is the first step.' : null
}
/** Trade places with the step before it. Each keeps its other branch; the line between them runs on: two checks in an
 *  Otherwise chain are simply tried in the other order. */
export function moveEarlier(steps: StepNode | null, id: string): Edited {
  const p = findStep(steps, id)
  const before = p?.at.from ? findStep(steps, p.at.from) : undefined
  if (!p || !before) return { refused: earlierWhy(steps, id) ?? 'This step is no longer there.' }
  const b = p.at.branch
  const on = through(p.node, b)
  const second = withChild(before.node, b, childAt(p.node, on))
  return checked(replaceAt(steps, before.at, () => withChild(p.node, on, second)), id)
}

/** The step it would trade places with, going later: what is next; for a check, first what is under Otherwise. */
const after = (n: StepNode): StepNode | null => (n.kind === 'action' ? n.next : n.otherwise ?? n.then)
export function laterWhy(steps: StepNode | null, id: string): string | null {
  const p = findStep(steps, id)
  return p && after(p.node) ? null : 'It is the last step.'
}
export function moveLater(steps: StepNode | null, id: string): Edited {
  const p = findStep(steps, id)
  const next = p && after(p.node)
  if (!next) return { refused: laterWhy(steps, id) ?? 'This step is no longer there.' }
  const e = moveEarlier(steps, next.id)
  return isRefused(e) ? e : { ...e, focus: id }
}

// ── undo ──
export interface StepHistory { past: (StepNode | null)[]; now: StepNode | null; future: (StepNode | null)[] }
export const UNDO_KEPT = 100
export const startHistory = (now: StepNode | null): StepHistory => ({ past: [], now, future: [] })
export const pushHistory = (h: StepHistory, now: StepNode | null): StepHistory =>
  (now === h.now ? h : { past: [...h.past, h.now].slice(-UNDO_KEPT), now, future: [] })
export const undo = (h: StepHistory): StepHistory => (h.past.length
  ? { past: h.past.slice(0, -1), now: h.past[h.past.length - 1], future: [h.now, ...h.future] } : h)
export const redo = (h: StepHistory): StepHistory => (h.future.length
  ? { past: [...h.past, h.now], now: h.future[0], future: h.future.slice(1) } : h)
