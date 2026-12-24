// The role screen's matrix without React (role-management-ux.md, option C): which keys each row and column stands
// for, an unsaved draft over a read (keys given or taken, a View / Edit / Delete / Export scope changed, the zone,
// Default), the draft in words and as the one PATCH, and the scope's templates. Kept apart so the rules are tested on
// their own.
import type { ChangeLine } from '../patterns/ChangeBar'
import type {
  AccessEntity, AccessKeyCell, AccessModule, AccessMove, AccessRead, AccessRefusal, AccessSource, DataRuleBlock, DataRuleType, FieldLevelKey, MoveAction, RuleNode, ScopeAction, ScopeChange, ScopeMode, Verb,
} from './client'
import { describe } from './dataRules'
import { fieldLines, fieldPatch } from './fieldsModel'

export const VERBS: Verb[] = ['view', 'create', 'edit', 'delete', 'export']
export const VERB_LABEL: Record<Verb, string> = { view: 'View', create: 'Create', edit: 'Edit', delete: 'Delete', export: 'Export' }
export type ColId = 'access' | Verb | 'more'
export const COLUMNS: { id: ColId; label: string }[] = [
  { id: 'access', label: 'Access' }, ...VERBS.map((v) => ({ id: v as ColId, label: VERB_LABEL[v] })), { id: 'more', label: 'More' },
]

/** A block's limits (P1.2 slice 3): its window in business days (until: inclusive), the zones it counts from, the
 *  export cap. */
export interface BlockLimits { valid_from?: string | null; valid_until?: string | null; zones?: string[] | null; max_rows?: number | null }
/** One block of a cell: its rows (null for All, and for Same as View with a cap) and limits; as saved, where its window
 *  stands now (the server's clock). */
export interface ScopeBlock {
  condition: RuleNode | null; limits?: BlockLimits; label?: string | null
  status?: 'active' | 'pending' | 'expired'; days_left?: number | null
}
/** A cell: All (one block, its limits), Conditions (one or more blocks, ORed), None, or Same as View (Edit, Delete,
 *  Export; Export's may carry a cap). */
export interface ScopeState { mode: ScopeMode; blocks: ScopeBlock[] }
/** A cell of one block (no limits): All, or these conditions; or None / Same. */
export const rowsOf = (mode: ScopeMode, condition: RuleNode | null = null): ScopeState =>
  ({ mode, blocks: mode === 'all' || mode === 'conditions' ? [{ condition: mode === 'conditions' ? condition : null }] : [] })
/** The one condition of a one-block cell without limits (what a template is compared with), else null. */
export const onlyCondition = (s: ScopeState): RuleNode | null =>
  s.mode === 'conditions' && s.blocks.length === 1 && !hasLimits(s.blocks[0].limits) ? s.blocks[0].condition : null
export const hasLimits = (l?: BlockLimits) => !!l && (!!l.valid_from || !!l.valid_until || !!l.zones?.length || l.max_rows != null)
/** The data action of a verb's rows (p1-2-data-rules.md §3.3): Create has none (a new row is judged by Edit). */
export const VERB_ACTION: Partial<Record<Verb, ScopeAction>> = { view: 'read', edit: 'write', delete: 'delete', export: 'export' }
const ACTION_VERB: Record<Exclude<ScopeAction, MoveAction>, Verb> = { read: 'view', write: 'edit', delete: 'delete', export: 'export' }
export const isMove = (action: ScopeAction): action is MoveAction => action.startsWith('move:')
export const movesOf = (e: AccessEntity): AccessMove[] => e.scope?.moves ?? []
/** What an action is called: Edit, Delete…; a transition by its own words ("Approve"). */
export const actionLabel = (e: AccessEntity, action: ScopeAction): string => isMove(action)
  ? movesOf(e).find((m) => m.action === action)?.label ?? action : VERB_LABEL[ACTION_VERB[action]]
/** The cell an action narrows (with no rule of its own it is that cell): Edit for a transition, else View. */
export const insideOf = (action: ScopeAction): 'Edit' | 'View' => (isMove(action) ? 'Edit' : 'View')
/** A draft scope's key: the record type for View, `type|action` for the others. */
export const scopeKey = (rt: string, action: ScopeAction = 'read') => (action === 'read' ? rt : `${rt}|${action}`)
export function parseScopeKey(k: string): { rt: string; action: ScopeAction } {
  const [rt, action] = k.split('|')
  return { rt, action: (action ?? 'read') as ScopeAction }
}
export interface Draft {
  /** Keys given (true) or taken away (false), where it differs from the read. */
  keys: Record<string, boolean>
  /** Scopes changed, by scopeKey (the record type for View, `type|action` for Edit, Delete and Export). */
  scopes: Record<string, ScopeState>
  /** Sent only when changed (null: anywhere). */
  zone?: string | null
  isDefault?: boolean
  /** Field levels changed (P1.4), by "record type|field" (null: back to Default). */
  fields?: Record<string, FieldLevelKey | null>
}
export const EMPTY_DRAFT: Draft = { keys: {}, scopes: {} }

export interface KeyInfo {
  cell: AccessKeyCell
  /** Where it shows, in words: every entity and verb one key covers ("Company, Contact, Region › Create · Edit · Delete
   *  (9 boxes)", "Ledger › Create · Edit · Delete (3 boxes)", "Users and roles"). */
  where: string
  /** How many boxes of the matrix it ticks (0: a More or Security & system key). */
  boxes: number
}

/** Every key of a read, once, with where it shows: a key shared by verbs, or by entities (one permission for a whole
 *  module's records), names every one, so one click never changes more than the words say. */
export function keyIndex(read: AccessRead): Map<string, KeyInfo> {
  const at = new Map<string, { cell: AccessKeyCell; ents: string[]; verbs: Set<Verb>; boxes: number }>()
  const idx = new Map<string, KeyInfo>()
  for (const m of read.modules) {
    for (const e of m.entities) {
      for (const v of VERBS) {
        const c = e.cells[v]
        if (!c) continue
        const a = at.get(c.key) ?? { cell: c, ents: [], verbs: new Set<Verb>(), boxes: 0 }
        if (!a.ents.includes(e.label)) a.ents.push(e.label)
        a.verbs.add(v)
        a.boxes++
        at.set(c.key, a)
      }
    }
  }
  for (const [k, a] of at) {
    const verbs = VERBS.filter((v) => a.verbs.has(v)).map((v) => VERB_LABEL[v]).join(' · ')
    idx.set(k, { cell: a.cell, boxes: a.boxes, where: `${a.ents.join(', ')} › ${verbs}${a.boxes > 1 ? ` (${a.boxes} boxes)` : ''}` })
  }
  for (const m of read.modules) for (const c of m.more) if (!idx.has(c.key)) idx.set(c.key, { cell: c, where: m.label, boxes: 0 })
  return idx
}

/** A key's children (taken away with it: a child counts only under its parent). */
export function childrenOf(idx: Map<string, KeyInfo>): Map<string, string[]> {
  const out = new Map<string, string[]>()
  for (const [k, { cell }] of idx) if (cell.parent) out.set(cell.parent, [...(out.get(cell.parent) ?? []), k])
  return out
}

export const isGiven = (idx: Map<string, KeyInfo>, draft: Draft, key: string) => draft.keys[key] ?? idx.get(key)?.cell.given ?? false
/** Whether you may give it now: not locked, or it was given when read (ticking it again only undoes your change). */
export const mayGive = (idx: Map<string, KeyInfo>, key: string) => { const c = idx.get(key)?.cell; return !!c && (!c.lock || c.given) }
/** Whether you may take it away now: a key given when read needs holding too (it is taken from everyone holding the
 *  role), unless its feature is off (it gives nothing); one you ticked in this draft is only unticked. */
export const mayTake = (idx: Map<string, KeyInfo>, key: string) => {
  const c = idx.get(key)?.cell
  return !!c && (!c.given || !c.lock || c.lock.code === 'feature_off')
}

/** Give or take keys. Giving also gives their parents (where you may); taking takes their children. A key you may not
 *  give or take is left as it was: `skipped` counts them. */
export function setKeys(idx: Map<string, KeyInfo>, draft: Draft, keys: string[], on: boolean): { draft: Draft; skipped: number } {
  const next = { ...draft.keys }
  const kids = childrenOf(idx)
  let skipped = 0
  const put = (k: string, v: boolean) => {
    if ((idx.get(k)?.cell.given ?? false) === v) delete next[k]
    else next[k] = v
  }
  const cur = (k: string) => next[k] ?? idx.get(k)?.cell.given ?? false
  for (const key of keys) {
    if (on) {
      if (cur(key)) continue
      if (!mayGive(idx, key)) { skipped++; continue }
      for (let k: string | null = key; k; k = idx.get(k)?.cell.parent ?? null) if (!cur(k) && mayGive(idx, k)) put(k, true)
    } else {
      const walk = (k: string) => {
        if (cur(k)) { if (mayTake(idx, k)) put(k, false); else skipped++ }
        (kids.get(k) ?? []).forEach(walk)
      }
      walk(key)
    }
  }
  return { draft: { ...draft, keys: next }, skipped }
}

/** Space on a cell: every key of it given → take them all; else give every one you may. */
export function toggleKeys(idx: Map<string, KeyInfo>, draft: Draft, keys: string[]) {
  return setKeys(idx, draft, keys, !keys.every((k) => isGiven(idx, draft, k)))
}

// ── which keys a row × column stands for ──
export function entityKeys(e: AccessEntity, col: ColId): string[] {
  if (col === 'more') return []
  if (col === 'access') return e.cells.view ? [e.cells.view.key] : []  // Access is computed from View
  return e.cells[col] ? [e.cells[col]!.key] : []
}
export function moduleKeys(m: AccessModule, col: ColId): string[] {
  const uniq = (ks: string[]) => [...new Set(ks)]
  if (m.system || m.entities.length === 0) return col === 'access' ? m.more.map((k) => k.key) : []
  if (col === 'more') return m.more.map((k) => k.key)
  if (col === 'access') return uniq([...m.entities.flatMap((e) => VERBS.flatMap((v) => (e.cells[v] ? [e.cells[v]!.key] : []))), ...m.more.map((k) => k.key)])
  return uniq(m.entities.flatMap((e) => (e.cells[col] ? [e.cells[col]!.key] : [])))
}

// ── scopes ──
const canon = (x: unknown): string => JSON.stringify(x, (_k, v) => (v && typeof v === 'object' && !Array.isArray(v)
  ? Object.fromEntries(Object.keys(v).sort().map((k) => [k, (v as Record<string, unknown>)[k]])) : v))
const limitsKey = (l?: BlockLimits) => ({ valid_from: l?.valid_from || null, valid_until: l?.valid_until || null,
  zones: l?.zones?.length ? [...l.zones].sort() : null, max_rows: l?.max_rows ?? null })
const blocksKey = (s: ScopeState) => canon(s.blocks.map((b) => ({ c: b.condition ?? null, l: limitsKey(b.limits), n: b.label ?? null })))
export const sameScope = (a: ScopeState, b: ScopeState) => a.mode === b.mode && blocksKey(a) === blocksKey(b)

function toBlock(b: DataRuleBlock): ScopeBlock {
  const limits: BlockLimits = { valid_from: b.valid_from_day ?? null, valid_until: b.valid_until_day ?? null, zones: b.zones ?? null, max_rows: b.max_rows ?? null }
  return { condition: b.mode === 'conditions' ? b.condition : null, limits: hasLimits(limits) ? limits : undefined, label: b.label ?? null,
    status: b.status, days_left: b.days_left ?? null }
}
function fromBlocks(blocks: DataRuleBlock[], action: ScopeAction): ScopeState {
  if (action !== 'read') {
    if (blocks.length === 0) return { mode: 'same', blocks: [] }
    if (blocks.every((b) => b.mode === 'all')) return { mode: 'same', blocks: blocks.slice(0, 1).map(toBlock) }  // a cap (Export)
  }
  const all = blocks.find((b) => b.mode === 'all')
  if (all) return { mode: 'all', blocks: [toBlock(all)] }
  const cs = blocks.filter((b) => b.mode === 'conditions' && b.condition)
  if (cs.length === 0) return { mode: 'none', blocks: [] }
  return { mode: 'conditions', blocks: cs.map(toBlock) }
}
/** The cell as saved: View from the scope's blocks; the others from their own (none: Same as View; a transition's:
 *  Same as Edit). */
export function savedScope(e: AccessEntity, action: ScopeAction = 'read'): ScopeState {
  if (action === 'read') return fromBlocks(e.scope?.blocks ?? [], 'read')
  return fromBlocks(e.scope?.actions?.[action]?.blocks ?? [], action)
}
/** Whether the entity's matrix shows rows for the action (View: it opted in; the others: the read offers them). */
export const hasScope = (e: AccessEntity, action: ScopeAction) => !!e.scope && (action === 'read' || !!e.scope.actions?.[action])
export const scopeOf = (e: AccessEntity, draft: Draft, action: ScopeAction = 'read'): ScopeState =>
  draft.scopes[scopeKey(e.record_type, action)] ?? savedScope(e, action)

export function setScope(e: AccessEntity, draft: Draft, s: ScopeState, action: ScopeAction = 'read'): Draft {
  const scopes = { ...draft.scopes }
  const k = scopeKey(e.record_type, action)
  if (sameScope(s, savedScope(e, action))) delete scopes[k]
  else scopes[k] = s
  return { ...draft, scopes }
}
/** Your own cell for the action, what a template may start from. */
export const yoursOf = (e: AccessEntity, action: ScopeAction = 'read') =>
  action === 'read' ? e.scope?.yours : e.scope?.actions?.[action]?.yours

export interface Template { value: string; label: string; condition: RuleNode }
/** The ready-made rows of a type, from its fields: Own (a person field is Me), My unit and below (a unit field under
 *  My units), both; My team (own, the people I manage, the units I manage); My unit's region (per tree attribute); for Edit, Delete and Export also "While {label}" per yes/no state field (judged by the row before
 *  the change); and, when you see only part of the rows yourself, your own conditions (what you may start from). */
export function templates(type: DataRuleType | undefined, yours?: { all: boolean; conditions: RuleNode[] },
  action: ScopeAction = 'read'): Template[] {
  const out: Template[] = []
  const person = type?.fields.find((f) => f.kind === 'person' && f.variables.some((v) => v.name === 'me.user_id'))
  const unit = type?.fields.find((f) => f.kind === 'tree' && f.variables.some((v) => v.name === 'me.org_units'))
  const own: RuleNode | null = person ? { field: person.name, op: 'eq', value: { var: 'me.user_id' } } : null
  const mine: RuleNode | null = unit ? { field: unit.name, op: 'under', value: { var: 'me.org_units' } } : null
  if (own) out.push({ value: 'own', label: 'Own', condition: own })
  if (mine) out.push({ value: 'my-unit', label: 'My unit and below', condition: mine })
  if (own && mine) out.push({ value: 'own-or-unit', label: 'Own or my unit', condition: { any: [own, mine] } })
  // My team (a manager's): own, owned by the people I manage, or filed under the units I manage.
  const team = person?.variables.some((v) => v.name === 'me.managed_people')
    ? { field: person.name, op: 'in', value: { var: 'me.managed_people' } } as RuleNode : null
  const managed = unit?.variables.some((v) => v.name === 'me.managed_units')
    ? { field: unit.name, op: 'under', value: { var: 'me.managed_units' } } as RuleNode : null
  if (team || managed) out.push({ value: 'my-team', label: 'My team', condition: { any: [own, team, managed].filter((c): c is RuleNode => !!c) } })
  // My unit's region (and any other tree attribute of a unit): the first tree field, this record's or a related one's.
  for (const f of type?.fields ?? []) {
    const attr = f.kind === 'tree' ? f.variables.find((v) => v.name.startsWith('me.unit_attr.')) : undefined
    if (attr && !out.some((t) => t.value === `attr-${attr.name}`)) {
      out.push({ value: `attr-${attr.name}`, label: `${attr.label[0].toUpperCase()}${attr.label.slice(1)}`, condition: { field: f.name, op: 'under', value: { var: attr.name } } })
    }
  }
  if (action !== 'read') {
    for (const f of type?.fields ?? []) {
      if (f.role === 'state' && f.kind === 'bool') out.push({ value: `while-${f.name}`, label: `While ${f.label}`, condition: { field: f.name, op: 'eq', value: true } })
    }
  }
  if (yours && !yours.all) {
    yours.conditions.forEach((c, i) => out.push({ value: `yours-${i}`, label: `Yours: ${describe(c, type?.fields ?? [])}`, condition: c }))
  }
  return out
}

/** The chip's value: same, none, all, a template's value, or conditions (several blocks, or limits: the panel's). */
export function scopeValue(s: ScopeState, ts: Template[]): string {
  if (s.mode !== 'conditions') return s.blocks.some((b) => hasLimits(b.limits)) ? 'conditions' : s.mode
  const only = onlyCondition(s)
  return (only && ts.find((t) => canon(t.condition) === canon(only))?.value) || 'conditions'
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
/** A business day "2026-12-31" as "Dec 31" (no Date: a date-only string through Date shifts a day west of UTC). */
export function dayWords(day: string): string {
  const [, m, d] = day.split('-').map(Number)
  return `${MONTHS[m - 1]} ${d}`
}
/** A block's limits in words: "temporary, until Dec 31", "ends in 2 days", "expired Dec 31", "starts Jan 5",
 *  "intranet only", "at most 50 rows". */
export function limitWords(b: ScopeBlock): string[] {
  const l = b.limits
  const out: string[] = []
  if (b.status === 'expired' && l?.valid_until) out.push(`expired ${dayWords(l.valid_until)}`)
  else {
    if (b.status === 'pending' && l?.valid_from) out.push(`starts ${dayWords(l.valid_from)}`)
    else if (l?.valid_from && !b.status) out.push(`from ${dayWords(l.valid_from)}`)
    if (l?.valid_until) out.push(b.days_left != null && b.days_left <= 3 && b.days_left >= 0
      ? `temporary, ends ${b.days_left === 0 ? 'today' : `in ${b.days_left} day${b.days_left === 1 ? '' : 's'}`}`
      : `temporary, until ${dayWords(l.valid_until)}`)
  }
  if (l?.zones?.length) out.push(`${l.zones.join(', ')} only`)
  if (l?.max_rows != null) out.push(`at most ${l.max_rows.toLocaleString('en-US')} rows`)
  return out
}
const withLimits = (words: string, b: ScopeBlock) => { const l = limitWords(b); return l.length ? `${words} (${l.join(' · ')})` : words }
/** Whether any block of the cell ends soon (3 days or less) or has ended: the chip's warning tone. */
export const endsSoon = (s: ScopeState) => s.blocks.some((b) => b.status === 'expired' || (b.days_left != null && b.days_left <= 3))
export const isTemporary = (s: ScopeState) => s.blocks.some((b) => !!b.limits?.valid_until || !!b.limits?.valid_from)

/** Where a person's or a unit's key comes from. */
export const sourceWords = (s: AccessSource): string => s.kind === 'direct' ? 'given directly'
  : s.kind === 'org_unit' ? `${s.role_label} via ${s.org_unit_name}` : `${s.role_label}`

export function scopeWords(s: ScopeState, type: DataRuleType | undefined, owner: AccessRead['owner'], ts: Template[] = templates(type),
  inside: 'Edit' | 'View' = 'View'): string {
  if (s.mode === 'all') return withLimits('All', s.blocks[0] ?? { condition: null })
  if (s.mode === 'same') return s.blocks[0] ? withLimits(`Same as ${inside}`, s.blocks[0]) : `Same as ${inside}`
  if (s.mode === 'none') return owner === 'org_unit' ? 'Adds nothing' : 'None'
  return s.blocks.map((b) => {
    const t = ts.find((x) => canon(x.condition) === canon(b.condition))
    return withLimits(t ? t.label : describe(b.condition, type?.fields ?? []), b)
  }).join(' or ')
}

// ── the draft in words, as the PATCH, and the server's refusals ──
export function changeLines(read: AccessRead, idx: Map<string, KeyInfo>, draft: Draft, types: DataRuleType[],
  refusals: AccessRefusal[] = []): ChangeLine[] {
  const refusedOf = (id: string) => refusals.find((r) => refusalId(r) === id || (r.part === 'keys' && id.startsWith('key:')))?.message ?? null
  const lines: ChangeLine[] = []
  for (const [k, on] of Object.entries(draft.keys).sort()) {
    const info = idx.get(k)
    const id = `key:${k}`
    lines.push({ id, kind: on ? 'add' : 'remove', refused: refusedOf(id),
      text: `${info?.where ?? k}: ${on ? 'give' : 'take away'} “${info?.cell.key_label ?? k}”` })
  }
  const ents = read.modules.flatMap((m) => m.entities)
  for (const [k, s] of Object.entries(draft.scopes).sort()) {
    const { rt, action } = parseScopeKey(k)
    const e = ents.find((x) => x.record_type === rt)
    if (!e) continue
    const type = types.find((t) => t.key === rt)
    const ts = templates(type, undefined, action)
    const id = `scope:${k}`
    lines.push({ id, kind: 'change', refused: refusedOf(id),
      text: `${e.label} › ${actionLabel(e, action)} rows: ${scopeWords(savedScope(e, action), type, read.owner, ts, insideOf(action))} → ${scopeWords(s, type, read.owner, ts, insideOf(action))}` })
  }
  const zone = (z: string | null | undefined) => (z ? `${z} only` : 'anywhere')
  for (const f of fieldLines(read, draft.fields)) lines.push({ ...f, kind: 'change', refused: refusedOf(f.id) })
  if (draft.zone !== undefined) lines.push({ id: 'zone', kind: 'change', refused: refusedOf('zone'), text: `Counts from: ${zone(read.zone)} → ${zone(draft.zone)}` })
  if (draft.isDefault !== undefined) {
    lines.push({ id: 'default', kind: 'change', refused: refusedOf('default'),
      text: draft.isDefault ? 'Default: given to every new user' : 'Default: no longer given to new users' })
  }
  return lines
}

export function refusalId(r: AccessRefusal): string {
  if (r.part === 'key') return `key:${r.key}`
  if (r.part === 'scope') return `scope:${scopeKey(r.record_type ?? '', (r.action ?? 'read') as ScopeAction)}`
  if (r.part === 'field') return `field:${r.record_type}|${r.field}`
  return r.part
}

export function toPatch(draft: Draft) {
  const add = Object.entries(draft.keys).filter(([, on]) => on).map(([k]) => k).sort()
  const remove = Object.entries(draft.keys).filter(([, on]) => !on).map(([k]) => k).sort()
  const scopes: ScopeChange[] = Object.entries(draft.scopes).sort().map(([k, s]) => {
    const { rt, action } = parseScopeKey(k)
    const set = (l?: BlockLimits) => Object.fromEntries(Object.entries(limitsKey(l)).filter(([, v]) => v != null))
    const blocks = s.blocks.map((b) => ({ condition: s.mode === 'conditions' ? b.condition : null, ...set(b.limits),
      ...(b.label ? { label: b.label } : {}) }))
    const plain = blocks.length === 1 && Object.keys(blocks[0]).length === 1 && s.mode !== 'same'  // one block, nothing else
    if (!blocks.length || plain) return { record_type: rt, action, mode: s.mode, condition: plain ? blocks[0].condition : null }
    return { record_type: rt, action, mode: s.mode, condition: null, blocks }
  })
  return {
    ...(add.length || remove.length ? { keys: { add, remove } } : {}),
    ...(scopes.length ? { scopes } : {}),
    ...(Object.keys(draft.fields ?? {}).length ? { fields: fieldPatch(draft.fields) } : {}),
    ...(draft.zone !== undefined ? { zone: draft.zone } : {}),
    ...(draft.isDefault !== undefined ? { is_default: draft.isDefault } : {}),
  }
}

export const draftSize = (d: Draft) => Object.keys(d.keys).length + Object.keys(d.scopes).length + (d.zone !== undefined ? 1 : 0)
  + (d.isDefault !== undefined ? 1 : 0) + Object.keys(d.fields ?? {}).length
