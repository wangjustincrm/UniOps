// The role screen's matrix without React (role-management-ux.md, option C): which keys each row and column stands
// for, an unsaved draft over a read (keys given or taken, a View / Edit / Delete / Export scope changed, the zone,
// Default), the draft in words and as the one PATCH, and the scope's templates. Kept apart so the rules are tested on
// their own.
import type { ChangeLine } from '../patterns/ChangeBar'
import type {
  AccessEntity, AccessKeyCell, AccessModule, AccessRead, AccessRefusal, DataRuleBlock, DataRuleType, RuleNode, ScopeAction, ScopeChange, ScopeMode, Verb,
} from './client'
import { describe } from './dataRules'

export const VERBS: Verb[] = ['view', 'create', 'edit', 'delete', 'export']
export const VERB_LABEL: Record<Verb, string> = { view: 'View', create: 'Create', edit: 'Edit', delete: 'Delete', export: 'Export' }
export type ColId = 'access' | Verb | 'more'
export const COLUMNS: { id: ColId; label: string }[] = [
  { id: 'access', label: 'Access' }, ...VERBS.map((v) => ({ id: v as ColId, label: VERB_LABEL[v] })), { id: 'more', label: 'More' },
]

export interface ScopeState { mode: ScopeMode; condition: RuleNode | null }
/** The data action of a verb's rows (p1-2-data-rules.md §3.3): Create has none (a new row is judged by Edit). */
export const VERB_ACTION: Partial<Record<Verb, ScopeAction>> = { view: 'read', edit: 'write', delete: 'delete', export: 'export' }
export const ACTION_VERB: Record<ScopeAction, Verb> = { read: 'view', write: 'edit', delete: 'delete', export: 'export' }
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
}
export const EMPTY_DRAFT: Draft = { keys: {}, scopes: {} }

export interface KeyInfo {
  cell: AccessKeyCell
  /** Where it shows, in words ("Ledger › Create · Edit · Delete", "Users and roles"). */
  where: string
}

/** Every key of a read, once, with where it shows. */
export function keyIndex(read: AccessRead): Map<string, KeyInfo> {
  const idx = new Map<string, KeyInfo>()
  for (const m of read.modules) {
    for (const e of m.entities) {
      for (const v of VERBS) {
        const c = e.cells[v]
        if (c && !idx.has(c.key)) {
          const verbs = VERBS.filter((x) => e.cells[x]?.key === c.key).map((x) => VERB_LABEL[x])
          idx.set(c.key, { cell: c, where: `${e.label} › ${verbs.join(' · ')}` })
        }
      }
    }
    for (const c of m.more) if (!idx.has(c.key)) idx.set(c.key, { cell: c, where: m.label })
  }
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

/** Give or take keys. Giving also gives their parents (where you may); taking takes their children. A key you may not
 *  give is left as it was: `skipped` counts them. */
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
      const walk = (k: string) => { if (cur(k)) put(k, false); (kids.get(k) ?? []).forEach(walk) }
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
export const sameScope = (a: ScopeState, b: ScopeState) => a.mode === b.mode && (a.mode !== 'conditions' || canon(a.condition) === canon(b.condition))

function fromBlocks(blocks: DataRuleBlock[], action: ScopeAction): ScopeState {
  if (action !== 'read' && blocks.length === 0) return { mode: 'same', condition: null }
  if (blocks.some((b) => b.mode === 'all')) return { mode: 'all', condition: null }
  const cs = blocks.filter((b) => b.mode === 'conditions' && b.condition).map((b) => b.condition as RuleNode)
  if (cs.length === 0) return { mode: 'none', condition: null }
  return { mode: 'conditions', condition: cs.length === 1 ? cs[0] : { any: cs } }
}
/** The cell as saved: View from the scope's blocks; Edit, Delete and Export from their own (none: Same as View). */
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
 *  My units), both; for Edit, Delete and Export also "While {label}" per yes/no state field (judged by the row before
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

/** The chip's value: same, none, all, a template's value, or conditions. */
export function scopeValue(s: ScopeState, ts: Template[]): string {
  if (s.mode !== 'conditions') return s.mode
  return ts.find((t) => sameScope(s, { mode: 'conditions', condition: t.condition }))?.value ?? 'conditions'
}

export function scopeWords(s: ScopeState, type: DataRuleType | undefined, owner: AccessRead['owner'], ts: Template[] = templates(type)): string {
  if (s.mode === 'all') return 'All'
  if (s.mode === 'same') return 'Same as View'
  if (s.mode === 'none') return owner === 'org_unit' ? 'Adds nothing' : 'None'
  const t = ts.find((x) => sameScope(s, { mode: 'conditions', condition: x.condition }))
  return t ? t.label : describe(s.condition, type?.fields ?? [])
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
      text: `${on ? 'Give' : 'Take away'} “${info?.cell.key_label ?? k}” (${info?.where ?? k})` })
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
      text: `${e.label} › ${VERB_LABEL[ACTION_VERB[action]]} rows: ${scopeWords(savedScope(e, action), type, read.owner, ts)} → ${scopeWords(s, type, read.owner, ts)}` })
  }
  const zone = (z: string | null | undefined) => (z ? `${z} only` : 'anywhere')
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
  return r.part
}

export function toPatch(draft: Draft) {
  const add = Object.entries(draft.keys).filter(([, on]) => on).map(([k]) => k).sort()
  const remove = Object.entries(draft.keys).filter(([, on]) => !on).map(([k]) => k).sort()
  const scopes: ScopeChange[] = Object.entries(draft.scopes).sort().map(([k, s]) => {
    const { rt, action } = parseScopeKey(k)
    return { record_type: rt, action, mode: s.mode, condition: s.mode === 'conditions' ? s.condition : null }
  })
  return {
    ...(add.length || remove.length ? { keys: { add, remove } } : {}),
    ...(scopes.length ? { scopes } : {}),
    ...(draft.zone !== undefined ? { zone: draft.zone } : {}),
    ...(draft.isDefault !== undefined ? { is_default: draft.isDefault } : {}),
  }
}

export const draftSize = (d: Draft) => Object.keys(d.keys).length + Object.keys(d.scopes).length + (d.zone !== undefined ? 1 : 0)
  + (d.isDefault !== undefined ? 1 : 0)
