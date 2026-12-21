import type { RuleAtom, RuleNode } from '../../identity/client'
import { incomplete, toGroup } from '../../identity/dataRules'
import { START_ID } from './stepLayout'
import type { StepNode } from './stepModel'
import { hasCriteria, type StepActionKind } from './stepWords'

// "Review steps" (components.md §8): what keeps the steps from being saved, in words, each on its step. The server checks
// again what it stores; this is so that nobody has to find out there.

export interface StepProblem { id: string; text: string }

type Truth = 'yes' | 'no' | null  // null: it depends on the record
interface Facts { yes: RuleAtom[]; no: RuleAtom[] }
const isAtom = (n: RuleNode): n is RuleAtom => 'field' in n
const plain = (v: unknown): v is string | number | boolean => ['string', 'number', 'boolean'].includes(typeof v)
const list = (a: RuleAtom): (string | number | boolean)[] | null =>
  (a.op === 'eq' && plain(a.value) ? [a.value] : a.op === 'in' && Array.isArray(a.value) && a.value.length && a.value.every(plain) ? a.value as string[] : null)
const has = (vs: unknown[], v: unknown) => vs.some((x) => String(x) === String(v))
/** Text may be compared without regard to case: "york" and "York" are then neither the same nor different here. */
const near = (vs: unknown[], v: unknown) => vs.some((x) => String(x).toLowerCase() === String(v).toLowerCase())

/** The stretch of numbers or days an ordered comparison allows: [from, to], each end with whether it counts. */
function range(a: RuleAtom): { from: number; to: number; open: [boolean, boolean] } | null {
  const num = (v: unknown) => (v === null || v === '' || !plain(v) ? NaN : typeof v === 'string' && /^\d{4}-\d\d-\d\d/.test(v) ? Date.parse(v) : Number(v))
  if (a.op === 'between' && Array.isArray(a.value)) {
    const [lo, hi] = a.value.map(num)
    return Number.isNaN(lo) || Number.isNaN(hi) ? null : { from: lo, to: hi, open: [false, false] }
  }
  const v = num(a.value)
  if (Number.isNaN(v)) return null
  switch (a.op) {
    case 'gt': return { from: v, to: Infinity, open: [true, false] }
    case 'gte': return { from: v, to: Infinity, open: [false, false] }
    case 'lt': return { from: -Infinity, to: v, open: [false, true] }
    case 'lte': return { from: -Infinity, to: v, open: [false, false] }
    default: return null
  }
}

/** What one line known to be true says about another on the same field. Only what is certain; anything else: null. */
function implied(known: RuleAtom, a: RuleAtom): Truth {
  if (known.field !== a.field) return null
  if (JSON.stringify(known) === JSON.stringify(a)) return 'yes'
  if (known.op === 'is_empty') return 'no'          // an empty field matches no other comparison
  if (a.op === 'is_empty') return 'no'
  const ks = list(known), as = list(a)
  if (ks && as) return ks.every((k) => has(as, k)) ? 'yes' : ks.some((k) => near(as, k)) ? null : 'no'
  const kr = range(known), ar = range(a)
  if (kr && ar) {
    if (kr.from > ar.to || kr.to < ar.from) return 'no'
    if ((kr.from === ar.to && (kr.open[0] || ar.open[1])) || (kr.to === ar.from && (kr.open[1] || ar.open[0]))) return 'no'
    const fromIn = kr.from > ar.from || (kr.from === ar.from && (kr.open[0] || !ar.open[0]))
    const toIn = kr.to < ar.to || (kr.to === ar.to && (kr.open[1] || !ar.open[1]))
    if (fromIn && toIn) return 'yes'
  }
  return null
}

function atomTruth(a: RuleAtom, f: Facts): Truth {
  for (const k of f.yes) { const t = implied(k, a); if (t) return t }
  if (f.no.some((k) => JSON.stringify(k) === JSON.stringify(a))) return 'no'
  // "is one of A, B" after both were ruled out one by one
  const vs = list(a), out = f.no.filter((k) => k.field === a.field).flatMap((k) => list(k) ?? [])
  return vs && vs.every((v) => has(out, v)) ? 'no' : null
}

/** Whether criteria match, given what is known of a record by then. 'no' is "does not match", an empty field included, so
 *  the opposite of a 'no' is not certain. */
function truth(n: RuleNode, f: Facts): Truth {
  if (isAtom(n)) return atomTruth(n, f)
  if ('not' in n) return truth(n.not, f) === 'yes' ? 'no' : null
  if ('all' in n) {
    const known = { yes: [...f.yes], no: f.no }
    let all: Truth = 'yes'
    for (const c of n.all) {
      const t = truth(c, known)
      if (t === 'no') return 'no'
      if (t === null) all = null
      if (isAtom(c)) known.yes.push(c)              // each line stands beside the ones before it
    }
    return all
  }
  const ts = n.any.map((c) => truth(c, f))
  return ts.includes('yes') ? 'yes' : ts.every((t) => t === 'no') ? 'no' : null
}

/** What passing a check on one side tells of the record. */
function learn(n: RuleNode, matches: boolean, f: Facts): Facts {
  if (isAtom(n)) return matches ? { ...f, yes: [...f.yes, n] } : { ...f, no: [...f.no, n] }
  if ('not' in n) return matches ? learn(n.not, false, f) : f
  if ('all' in n) return matches || n.all.length === 1 ? n.all.reduce((x, c) => learn(c, matches, x), f) : f
  return !matches || n.any.length === 1 ? n.any.reduce((x, c) => learn(c, matches, x), f) : f
}

export const NEVER = 'This is never done: a record that gets here'

/** Everything that has to be put right first, in the steps' reading order (none: it can be saved). */
export function stepProblems(steps: StepNode | null, kinds: StepActionKind[]): StepProblem[] {
  if (!steps) return [{ id: START_ID, text: 'Nothing happens yet: add a step.' }]
  const out: StepProblem[] = []
  const go = (n: StepNode | null, f: Facts, never?: string): void => {
    if (!n) return
    const say = (text: string) => out.push({ id: n.id, text })
    if (never) say(never)
    if (n.kind === 'action') {
      const kind = kinds.find((k) => k.key === n.action)
      const p = kind ? kind.problem?.(n.config) : 'This action is no longer offered: remove it.'
      if (p) say(p)
      go(n.next, f)
      return
    }
    const missing = hasCriteria(n.criteria) ? incomplete(toGroup(n.criteria)) : 'Say which records this is for: it has no criteria.'
    if (missing) say(missing)
    else if (!n.then && !n.otherwise) say('Nothing happens either way: add a step under Then or Otherwise, or remove the check.')
    const t = missing || never ? null : truth(n.criteria, f)   // under a branch nobody reaches, once is enough
    go(n.then, missing ? f : learn(n.criteria, true, f), t === 'no' ? `${NEVER} never matches the check before it.` : undefined)
    go(n.otherwise, missing ? f : learn(n.criteria, false, f), t === 'yes' ? `${NEVER} always matches the check before it, so it never goes to Otherwise.` : undefined)
  }
  go(steps, { yes: [], no: [] })
  return out
}
