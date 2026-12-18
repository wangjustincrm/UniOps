// Data access (P1.2): the condition editor's model — a stored condition (RuleNode, the server's JSON) as a tree of
// groups the builder edits, back again unchanged in shape, and the summary in words a cell shows.
import type { RuleAtom, RuleFieldInfo, RuleNode } from './client'

export type GroupMode = 'all' | 'any' | 'none'
export interface Group { kind: 'group'; mode: GroupMode; items: Item[] }
export interface Line { kind: 'line'; atom: RuleAtom }
export type Item = Group | Line

const isAtom = (n: RuleNode): n is RuleAtom => typeof n === 'object' && n !== null && 'field' in n

function toItem(n: RuleNode): Item {
  if (isAtom(n)) return { kind: 'line', atom: n }
  return toGroup(n)
}

/** A stored condition as the builder's root group. "None of" is {not: X} (one item) or {not: {any: [...]}}. */
export function toGroup(n: RuleNode | null): Group {
  if (n === null) return { kind: 'group', mode: 'all', items: [] }
  if (isAtom(n)) return { kind: 'group', mode: 'all', items: [{ kind: 'line', atom: n }] }
  if ('all' in n) return { kind: 'group', mode: 'all', items: n.all.map(toItem) }
  if ('any' in n) return { kind: 'group', mode: 'any', items: n.any.map(toItem) }
  const inner = n.not
  if (!isAtom(inner) && 'any' in inner) return { kind: 'group', mode: 'none', items: inner.any.map(toItem) }
  return { kind: 'group', mode: 'none', items: [toItem(inner)] }
}

function fromItem(i: Item): RuleNode {
  return i.kind === 'line' ? i.atom : fromGroup(i)
}

function fromGroup(g: Group): RuleNode {
  const items = g.items.map(fromItem)
  if (g.mode === 'none') return items.length === 1 ? { not: items[0] } : { not: { any: items } }
  return g.mode === 'all' ? { all: items } : { any: items }
}

/** The builder's root back as a stored condition: a root "All of" one line is that line. Null when empty. */
export function toNode(root: Group): RuleNode | null {
  if (root.items.length === 0) return null
  if (root.mode === 'all' && root.items.length === 1) return fromItem(root.items[0])
  return fromGroup(root)
}

export const OP_LABEL: Record<string, string> = {
  eq: 'is', in: 'is one of', contains: 'contains', starts_with: 'starts with', under: 'is under',
  is_empty: 'is empty', gt: 'is after / more than', gte: 'is from / at least', lt: 'is before / less than',
  lte: 'is up to / at most', between: 'is between',
}

// An ordered comparison in the words of the field's kind (UX round 5): a date is "on or after", a number "at least".
const DATE_OPS: Record<string, string> = { gt: 'is after', gte: 'is on or after', lt: 'is before', lte: 'is on or before' }
const NUMBER_OPS: Record<string, string> = { gt: 'is more than', gte: 'is at least', lt: 'is less than', lte: 'is at most' }

/** An operator's words for a field of this kind (the kind-free OP_LABEL otherwise). */
export function opWords(op: string, kind: string | undefined): string {
  if (kind === 'date' || kind === 'datetime') return DATE_OPS[op] ?? OP_LABEL[op] ?? op
  if (kind === 'number') return NUMBER_OPS[op] ?? OP_LABEL[op] ?? op
  return OP_LABEL[op] ?? op
}

/** Which value an operator takes: none, one, several (a list), or two (between). */
export function arity(op: string): 'none' | 'one' | 'many' | 'two' {
  if (op === 'is_empty') return 'none'
  if (op === 'in' || op === 'under') return 'many'
  if (op === 'between') return 'two'
  return 'one'
}

/** The value an atom starts with when its field or operator changes. */
export function blankValue(op: string): unknown {
  const a = arity(op)
  return a === 'none' ? undefined : a === 'many' ? [] : a === 'two' ? [null, null] : ''
}

const isVar = (v: unknown): v is { var: string; days?: number } => typeof v === 'object' && v !== null && 'var' in v

// The rule words never depend on the browser's locale data (ICU): the server writes the same words from the same fixed
// tables (uniops_base/sentences.py), so one rule reads the same on a page, in the audit log and in an e-mail.
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

/** A day in the rule words ("Sep 5, 2026"), from its own Y-M-D; anything else as given. */
export function dayWords(text: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(text)
  if (!m) return text
  const month = MONTHS[Number(m[2]) - 1]
  return month ? `${month} ${Number(m[3])}, ${Number(m[1])}` : text
}

/** An amount in the rule words: 2 decimals, a comma every three digits ("1,234,567.50"). */
export function moneyWords(n: number): string {
  const [whole, cents] = Math.abs(n).toFixed(2).split('.')
  return `${n < 0 ? '-' : ''}${whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',')}.${cents}`
}

export function words(field: RuleFieldInfo | undefined, v: unknown): string {
  if (v === null || v === undefined || v === '') return '…'
  if (isVar(v)) {
    const name = field?.variables.find((x) => x.name === v.var)?.label ?? v.var
    if (v.days) return `${name} ${v.days > 0 ? '+' : '−'} ${Math.abs(v.days)} days`
    return name
  }
  if (Array.isArray(v)) return v.length ? v.map((x) => words(field, x)).join(', ') : '…'
  const choice = field?.choices.find((c) => String(c.value) === String(v))
  if (choice) return choice.label
  if (typeof v === 'boolean') return v ? 'Yes' : 'No'  // as a list's chips say it
  // a datetime condition is a day (its start in UTC, as the editor sends it): said as that day, as the server says it
  if (typeof v === 'string' && (field?.kind === 'date' || field?.kind === 'datetime')) return dayWords(v)
  if (field?.kind === 'number' && field.currency && v !== '' && Number.isFinite(Number(v))) {
    return `${field.currency} ${moneyWords(Number(v))}`
  }
  return typeof v === 'string' && field?.kind === 'text' ? `"${v}"` : String(v)
}

/** A condition in words ("Owner is Me, or Organization unit is under My organization units"). */
export function describe(n: RuleNode | null, fields: RuleFieldInfo[]): string {
  if (n === null) return 'Nothing yet'
  const byName = new Map(fields.map((f) => [f.name, f]))
  const say = (x: RuleNode, nested: boolean): string => {
    if (isAtom(x)) {
      const f = byName.get(x.field)
      const label = f?.label ?? `${x.field} (no longer offered)`
      if (x.op === 'is_empty') return `${label} is empty`
      if (x.op === 'between' && Array.isArray(x.value)) {
        const [lo, hi] = x.value
        if (lo == null) return `${label} is up to ${words(f, hi)}`
        if (hi == null) return `${label} is from ${words(f, lo)}`
        return `${label} is between ${words(f, lo)} and ${words(f, hi)}`
      }
      return `${label} ${opWords(x.op, f?.kind)} ${words(f, x.value)}`
    }
    if ('not' in x) return `not (${say(x.not, false)})`
    const parts = ('all' in x ? x.all : x.any).map((c) => say(c, true))
    const joined = parts.join('all' in x ? ', and ' : ', or ')
    return nested && parts.length > 1 ? `(${joined})` : joined
  }
  return say(n, false)
}

/** What still keeps a builder's condition from being saved, in words (null: it may be). */
export function incomplete(root: Group): string | null {
  const check = (g: Group): string | null => {
    if (g.items.length === 0) return 'A group needs at least one line.'
    for (const i of g.items) {
      if (i.kind === 'group') {
        const r = check(i)
        if (r) return r
        continue
      }
      const { op, value } = i.atom
      const a = arity(op)
      if (a === 'one' && (value === '' || value === null || value === undefined)) return 'Every line needs a value.'
      if (a === 'many' && !isVar(value) && (!Array.isArray(value) || value.length === 0)) return 'Pick at least one value.'
      if (a === 'two' && Array.isArray(value) && value.every((x) => x === null || x === '')) return 'Give at least one side.'
    }
    return null
  }
  return check(root)
}
