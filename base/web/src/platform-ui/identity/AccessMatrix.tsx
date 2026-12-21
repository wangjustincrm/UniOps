import { Check, Layers, Link2, Lock, Minus } from 'lucide-react'
import { useContext, useEffect, useState, type ReactNode } from 'react'
import { DisabledReason } from '../help/DisabledReason'
import { cn } from '../lib/cn'
import { Checkbox } from '../primitives/Checkbox'
import { ChipPopover } from '../primitives/ChipPopover'
import { MatrixGrid, rollUp, type MatrixCell, type MatrixRow } from '../primitives/MatrixGrid'
import { Popover } from '../primitives/Popover'
import { SheetWidenContext } from '../primitives/sheetLayer'
import { includedWords, type AccessEntity, type AccessModule, type AccessMoreKey, type AccessMove, type AccessRead, type AccessRefusal, type AccessSource, type DataRuleBlock, type DataRuleType, type KeyRef, type ScopeAction, type ScopeMode, type Verb } from './client'
import {
  COLUMNS, VERB_ACTION, actionLabel, endsSoon, entityKeys, hasScope, insideOf, isMove, movesOf, rowsOf, isGiven, moduleKeys, mayGive, refusalId, savedScope, scopeKey, scopeOf, scopeValue,
  scopeWords, setScope, templates, toggleKeys, yoursOf, type ColId, type Draft, type KeyInfo,
} from './accessModel'

/** A key included in broader ones, in words, and whether one of them is given here (the draft). */
function includedHere(idx: Map<string, KeyInfo>, draft: Draft, refs?: KeyRef[]): string | null {
  const words = includedWords(refs)
  return words && refs!.some((b) => isGiven(idx, draft, b.key)) ? `${words} Held here through it.` : words
}

/** What a row of the matrix is. */
export type RowRef =
  | { kind: 'module'; m: AccessModule }
  | { kind: 'entity'; m: AccessModule; e: AccessEntity }
  | { kind: 'key'; m: AccessModule; k: AccessMoreKey }
  /** A workflow transition with criteria of its own, under its entity: its rows, in the Edit column. */
  | { kind: 'move'; m: AccessModule; e: AccessEntity; t: AccessMove }

export interface AccessView {
  rows: MatrixRow[]
  refs: Map<string, RowRef>
}

/** An icon's words, shown on hover, focus and tap (not a title: a phone has no hover). */
const IconHint = ({ title, text, children }: { title: string; text: string; children: ReactNode }) => (
  <DisabledReason hint title={title} reason={text}>
    <button type="button" tabIndex={-1} aria-label={title} className="inline-flex shrink-0 items-center rounded p-0.5 hover:bg-neutral-100">{children}</button>
  </DisabledReason>
)

/** A Security & system group's box: never a bulk give (each key is a power of its own); tick its keys one by one. */
export const SYSTEM_GROUP_WORDS = 'Tick its keys one by one: each is a security power of its own, so the group never gives them all at once.'

/** The matrix's rows: modules → entities (a child type a line under its parent), the Security & system groups → their
 *  keys. `keep` filters entities and keys (a module stays while any of its rows does). */
export function accessRows(read: AccessRead, keep: (ref: RowRef) => boolean = () => true): AccessView {
  const refs = new Map<string, RowRef>()
  const rows: MatrixRow[] = []
  for (const m of read.modules) {
    const kids: MatrixRow[] = []
    if (m.system || m.entities.length === 0) {
      for (const k of m.more) {
        const ref: RowRef = { kind: 'key', m, k }
        if (!keep(ref)) continue
        refs.set(`k:${k.key}`, ref)
        // a block, so a wrapped label keeps its indent (UX round 3 L9)
        kids.push({ id: `k:${k.key}`, label: k.key_label, content: <span className="block" style={{ paddingLeft: `${k.depth}rem` }}>{k.key_label}
          {k.included_in?.length ? <span className="block text-xs text-neutral-500">{includedWords(k.included_in)}</span> : null}</span> })
      }
    } else {
      for (const e of m.entities) {
        const ref: RowRef = { kind: 'entity', m, e }
        if (!keep(ref)) continue
        refs.set(`e:${e.record_type}`, ref)
        kids.push({ id: `e:${e.record_type}`, label: e.label })
        for (const t of movesOf(e)) {
          const id = `t:${scopeKey(e.record_type, t.action)}`
          refs.set(id, { kind: 'move', m, e, t })
          kids.push({ id, label: `${e.label} › ${t.label}`, content: <span className="block pl-4">{t.label}
            <span className="block text-xs text-neutral-500">inside {e.label}’s Edit</span></span> })
        }
        e.children.forEach((c, i) => kids.push({ id: `c:${e.record_type}:${i}`, label: c, line: true, note: `follows ${e.label}` }))
      }
    }
    if (!kids.length) continue
    refs.set(`m:${m.name}`, { kind: 'module', m })
    rows.push({ id: `m:${m.name}`, label: m.label, note: m.system ? 'Security & system' : undefined, children: kids })
  }
  return { rows, refs }
}

export function keysAt(ref: RowRef, col: ColId): string[] {
  if (ref.kind === 'module') return moduleKeys(ref.m, col)
  if (ref.kind === 'entity') return entityKeys(ref.e, col)
  if (ref.kind === 'move') return []  // its key is given in its own box; here are its rows only
  return col === 'access' ? [ref.k.key] : []
}

function Box({ state, locked, onClick }: { state: boolean | 'mixed'; locked?: boolean; onClick?: () => void }) {
  return (
    <button type="button" tabIndex={-1} aria-hidden onClick={onClick} disabled={!onClick}
      className={cn('flex h-4 w-4 shrink-0 items-center justify-center rounded border',
        state ? 'border-primary-600 bg-primary-600 text-white' : 'border-neutral-300 bg-white', !onClick && 'cursor-default',
        locked && !state && 'border-dashed')}>
      {state === 'mixed' ? <Minus className="h-3 w-3" /> : state ? <Check className="h-3 w-3" /> : null}
    </button>
  )
}

/** A read-only summary's mark: ✓ given, "some" for a module's mix, — not given; where it comes from on hover, focus
 *  or tap (the cell's words say it too). */
function Mark({ state, from }: { state: boolean | 'mixed'; from: string | null }) {
  const mark = state === 'mixed' ? <span className="text-xs text-neutral-600">some</span>
    : state ? <Check aria-hidden className="h-4 w-4 text-success-700" /> : <span aria-hidden className="text-neutral-400">—</span>
  if (!state || !from) return mark
  return <IconHint title="From" text={from}>{mark}</IconHint>
}

const sourceWords = (s: AccessSource) => s.kind === 'direct' ? 'given directly'
  : s.kind === 'org_unit' ? `${s.role_label} via ${s.org_unit_name}` : `${s.role_label}`

export interface AccessMatrixProps {
  read: AccessRead
  types: DataRuleType[]
  idx: Map<string, KeyInfo>
  draft: Draft
  /** Absent: read-only (a person, a unit's keys, Compare). */
  onDraft?: (d: Draft, skipped: number) => void
  /** "Conditions…" (or Enter on a scope that is more than a template): View's rows, or Edit's, Delete's, Export's. */
  onOpenPanel?: (recordType: string, action: ScopeAction) => void
  refusals?: AccessRefusal[]
  /** The rows to show (filters). */
  view: AccessView
  /** A tint and words per cell beside the draft's (Compare). */
  extra?: (ref: RowRef, col: ColId) => { className?: string; words?: string; node?: ReactNode } | null
  ariaLabel: string
  /** A person's read-only summary (UX round 3 M7): plain ✓ / — marks, the sources on hover, focus or tap; no boxes,
   *  no linked-box hints. */
  summary?: boolean
}

/** The role screen's matrix (role-management-ux.md §1–§3): per entity, a key box per verb (shared keys linked), the
 *  rows of View, Edit, Delete and Export as chips (p1-2-data-rules.md §3.3: each of the last three narrows View; Create
 *  follows Edit), a line per workflow transition with criteria of its own (its rows narrow Edit), More per module, and the Security & system keys; module rows roll their entities up. Space gives or
 *  takes the cell's keys (a module's: every one you may), Enter opens its chip. Read-only for a person or a unit's keys. */
export function AccessMatrix({ read, types, idx, draft, onDraft, onOpenPanel, refusals = [], view, extra, ariaLabel, summary }: AccessMatrixProps) {
  const [openChip, setOpenChip] = useState<string | null>(null)
  const keysEditable = !!onDraft && !read.locks.keys
  // The matrix needs every column: in a record sheet it opens full width (the person's own width comes back after).
  const widen = useContext(SheetWidenContext)
  useEffect(() => (widen ? widen() : undefined), [widen])
  const groupOnly = (ref: RowRef) => ref.kind === 'module' && ref.m.system
  const typeOf = (rt: string) => types.find((t) => t.key === rt)
  const refusedKey = (k: string) => refusals.find((r) => refusalId(r) === `key:${k}` || r.part === 'keys')
  const toggle = (keys: string[]) => {
    if (!keysEditable || !keys.length) return
    const r = toggleKeys(idx, draft, keys)
    onDraft!(r.draft, r.skipped)
  }
  const stateOf = (keys: string[]) => rollUp(keys.map((k) => isGiven(idx, draft, k)))
  const actionOf = (col: ColId) => VERB_ACTION[col as Verb]
  /** The rows a cell holds: an entity's per verb, a transition's in the Edit column (what it narrows). */
  const rowsAt = (ref: RowRef, col: ColId): { e: AccessEntity; action: ScopeAction; key: string | undefined } | null => {
    if (ref.kind === 'move') return col === 'edit' ? { e: ref.e, action: ref.t.action, key: ref.t.key } : null
    const action = actionOf(col)
    return ref.kind === 'entity' && action ? { e: ref.e, action, key: ref.e.cells[col as Verb]?.key } : null
  }
  const scopeAt = (ref: RowRef, col: ColId) => {
    const at = rowsAt(ref, col)
    return at && scopeKey(at.e.record_type, at.action)
  }
  const changed = (ref: RowRef, col: ColId) => keysAt(ref, col).some((k) => k in draft.keys)
    || (scopeAt(ref, col) ?? '') in draft.scopes
  const refused = (ref: RowRef, col: ColId) => keysAt(ref, col).some((k) => refusedKey(k))
    || (!!scopeAt(ref, col) && refusals.some((r) => refusalId(r) === `scope:${scopeAt(ref, col)}`))
  const noneWords = read.owner === 'org_unit' ? 'Adds nothing' : 'None'
  const rowsWords = (e: AccessEntity, action: ScopeAction) => {
    const type = typeOf(e.record_type)
    return scopeWords(scopeOf(e, draft, action), type, read.owner, templates(type, yoursOf(e, action), action), insideOf(action))
  }

  /** A linked box: the one permission behind it and every box it ticks (one click changes them all). */
  const includedText = (refs?: KeyRef[]) => includedHere(idx, draft, refs)
  const linkWords = (key: string) => {
    const info = idx.get(key)
    return `One permission, “${info?.cell.key_label ?? key}”: ${info?.where ?? key}. Ticking one ticks them all.`
  }

  const cellWords = (row: MatrixRow, col: { id: string; label: string }): string => {
    const ref = view.refs.get(row.id)
    if (!ref) return `${row.label}, ${col.label}: nothing here`
    const c = col.id as ColId
    const keys = keysAt(ref, c)
    const parts: string[] = []
    if (ref.kind === 'move') {
      if (c !== 'edit') parts.push('nothing here')
      else if (!isGiven(idx, draft, ref.t.key)) parts.push(`not given: it needs “${ref.t.key_label}”`)
      else parts.push('given', `rows: ${rowsWords(ref.e, ref.t.action)}`)
    } else if (!keys.length) parts.push(ref.kind === 'entity' && c !== 'more' ? 'not offered here' : 'nothing here')
    else {
      const s = stateOf(keys)
      parts.push(s === 'mixed' ? 'some given' : s ? 'given' : 'not given')
      if (groupOnly(ref) && keysEditable) parts.push(SYSTEM_GROUP_WORDS)
      if (ref.kind === 'entity' && c !== 'access' && c !== 'more') {
        const cell = ref.e.cells[c as Verb]!
        if (!summary && (cell.shared_with?.length || (idx.get(cell.key)?.boxes ?? 0) > 1)) parts.push(linkWords(cell.key).replace(/\.$/, ''))
        const action = actionOf(c)
        if (isGiven(idx, draft, cell.key)) {
          if (action && hasScope(ref.e, action)) parts.push(`rows: ${rowsWords(ref.e, action)}`)
          else if (c === 'create' && hasScope(ref.e, 'write')) parts.push(`rows: same as Edit (${rowsWords(ref.e, 'write')})`)
        }
        if (cell.sources?.length) parts.push(`from ${cell.sources.map(sourceWords).join(', ')}`)
        const inc = includedText(cell.included_in)
        if (inc) parts.push(inc.replace(/\.$/, ''))
        if (cell.lock && !isGiven(idx, draft, cell.key)) parts.push(`locked: ${cell.lock.message}`)
      }
      if (ref.kind === 'key' && ref.k.lock && !isGiven(idx, draft, ref.k.key)) parts.push(`locked: ${ref.k.lock.message}`)
      if (ref.kind === 'key' && ref.k.included_in?.length) parts.push(includedText(ref.k.included_in)!.replace(/\.$/, ''))
    }
    if (changed(ref, c)) parts.push('changed, not saved')
    if (refused(ref, c)) parts.push('refused')
    const x = extra?.(ref, c)
    if (x?.words) parts.push(x.words)
    return `${row.label}, ${col.label}: ${parts.filter(Boolean).join('. ')}`
  }

  /** The chip of a cell's rows: the fixed choices, the templates, and Conditions…. */
  const rowsChip = (e: AccessEntity, action: ScopeAction) => {
    const type = typeOf(e.record_type)
    const st = scopeOf(e, draft, action)
    const ts = templates(type, yoursOf(e, action), action)
    const id = `e:${scopeKey(e.record_type, action)}`
    const words = scopeWords(st, type, read.owner, ts, insideOf(action))
    const fixed = action === 'read'
      ? [{ value: 'none', label: noneWords }, { value: 'all', label: 'All' }]
      : [{ value: 'same', label: `Same as ${insideOf(action)}` }, { value: 'none', label: noneWords }]
    return (
      <ChipPopover label={`${e.label}, ${actionLabel(e, action)} rows: ${words}`} tabIndex={-1}
        open={openChip === id} onOpenChange={(o) => setOpenChip(o ? id : null)} lockedReason={!onDraft ? null : e.scope?.lock?.message ?? null}
        value={scopeValue(st, ts)}
        choices={onDraft ? [...fixed, ...ts.map((t) => ({ value: t.value, label: t.label }))] : []}
        onChoose={(v) => {
          if (!onDraft) return
          const t = ts.find((x) => x.value === v)
          onDraft(setScope(e, draft, t ? rowsOf('conditions', t.condition) : rowsOf(v as ScopeMode), action), 0)
        }}
        more={onDraft && onOpenPanel ? { label: 'Conditions…', onSelect: () => onOpenPanel(e.record_type, action) } : undefined}
        extra={!onDraft ? <ReadOnlyScope e={e} type={type} owner={read.owner} action={action} /> : undefined}
        tone={endsSoon(st) ? 'border-warning-200 bg-warning-50 text-warning-800'
          : st.mode === 'all' ? 'border-success-200 bg-success-50 text-success-800' : st.mode === 'conditions' ? 'border-primary-200 bg-primary-50 text-primary-800'
          : st.mode === 'same' ? 'border-neutral-200 bg-white text-neutral-600' : undefined}>
        {words}
      </ChipPopover>
    )
  }

  const render = (row: MatrixRow, colId: ColId, compact: boolean): ReactNode => {
    const ref = view.refs.get(row.id)
    if (!ref) return null
    const keys = keysAt(ref, colId)
    const x = extra?.(ref, colId)
    if (colId === 'more' && ref.kind === 'module' && keys.length) return <More m={ref.m} {...{ idx, draft, keysEditable, toggle, openChip, setOpenChip }} />
    // a key of the Security & system group has no row verbs: one "—" (View), not six (UX round 3 L10)
    if (ref.kind === 'key' && colId !== 'access') return colId === 'view' ? <span className="text-neutral-400">—</span> : null
    if (ref.kind === 'move') {
      if (colId !== 'edit') return null
      if (isGiven(idx, draft, ref.t.key)) return <span className="flex min-w-0 items-center gap-1.5">{rowsChip(ref.e, ref.t.action)}{x?.node}</span>
      return <IconHint title="Not given" text={`It needs “${ref.t.key_label}”.`}><span aria-hidden className="text-neutral-400">—</span></IconHint>
    }
    if (!keys.length) return <span className="text-neutral-400">—</span>
    const s = stateOf(keys)
    const lockedAll = keys.every((k) => !isGiven(idx, draft, k) && !mayGive(idx, k))
    const entityCell = ref.kind === 'entity' && colId !== 'access' && colId !== 'more' ? ref.e.cells[colId as Verb] : null
    const box = summary
      ? <Mark state={s} from={entityCell?.sources?.length ? `From ${entityCell.sources.map(sourceWords).join(', ')}` : null} />
      : <Box state={s} locked={lockedAll || !keysEditable || groupOnly(ref)} onClick={keysEditable && !groupOnly(ref) ? () => toggle(keys) : undefined} />
    if (ref.kind !== 'entity' || colId === 'access') {
      const lockText = ref.kind === 'key' ? ref.k.lock?.message ?? 'You may not give this key.' : 'You may not give these keys.'
      return (
        <span className="flex items-center gap-1">{box}
          {groupOnly(ref) && keysEditable && <IconHint title="One by one" text={SYSTEM_GROUP_WORDS}><Lock aria-hidden className="h-3 w-3 text-neutral-500" /></IconHint>}
          {lockedAll && keysEditable && !groupOnly(ref) && <IconHint title="Locked" text={lockText}><Lock aria-hidden className="h-3 w-3 text-neutral-500" /></IconHint>}
          {x?.node}
        </span>
      )
    }
    const cell = ref.e.cells[colId as Verb]!
    const on = isGiven(idx, draft, cell.key)
    const scope = ref.e.scope
    const action = actionOf(colId)
    let rows: ReactNode = null
    if (scope && on && action && hasScope(ref.e, action)) {
      rows = rowsChip(ref.e, action)
    } else if (scope && on && colId === 'create' && hasScope(ref.e, 'write')) {
      rows = <span className="text-xs text-neutral-500">Same as Edit</span>
    }
    return (
      <span className={cn('flex min-w-0 items-center gap-1.5', compact && 'flex-wrap')}>
        {box}
        {!summary && (cell.shared_with?.length || (idx.get(cell.key)?.boxes ?? 0) > 1)
          ? <IconHint title="Linked boxes" text={linkWords(cell.key)}><Link2 aria-hidden className="h-3 w-3 text-neutral-500" /></IconHint> : null}
        {cell.lock && !on && onDraft && <IconHint title="Locked" text={cell.lock.message}><Lock aria-hidden className="h-3 w-3 text-neutral-500" /></IconHint>}
        {cell.included_in?.length ? <IconHint title="Included" text={includedText(cell.included_in)!}><Layers aria-hidden className="h-3 w-3 text-neutral-500" /></IconHint> : null}
        {rows}
        {x?.node}
      </span>
    )
  }

  const onOpen = ({ row, col }: MatrixCell) => {
    const ref = view.refs.get(row)
    if (!ref) return
    if (ref.kind === 'module' && col === 'more' && ref.m.more.length) setOpenChip(`more:${ref.m.name}`)
    const at = rowsAt(ref, col as ColId)
    if (!at || !at.key || !hasScope(at.e, at.action) || !isGiven(idx, draft, at.key)) return
    const ts = templates(typeOf(at.e.record_type), yoursOf(at.e, at.action), at.action)
    if (onDraft && onOpenPanel && !at.e.scope!.lock && scopeValue(scopeOf(at.e, draft, at.action), ts) === 'conditions') onOpenPanel(at.e.record_type, at.action)
    else setOpenChip(`e:${scopeKey(at.e.record_type, at.action)}`)
  }

  return (
    <div className="flex flex-col gap-2">
    <MatrixGrid ariaLabel={ariaLabel} rowHeader="Entity" rows={view.rows} columns={COLUMNS}
      renderCell={({ row, column, compact }) => render(row, column.id as ColId, compact)}
      cellLabel={cellWords}
      cellClassName={(row, col) => {
        const ref = view.refs.get(row.id)
        if (!ref) return undefined
        if (refused(ref, col.id as ColId)) return 'bg-danger-50'
        if (changed(ref, col.id as ColId)) return 'bg-warning-50'
        return extra?.(ref, col.id as ColId)?.className
      }}
      onToggle={({ row, col }) => { const ref = view.refs.get(row); if (ref && !groupOnly(ref)) toggle(keysAt(ref, col as ColId)) }}
      onOpen={onOpen} />
    </div>
  )
}

/** A module's More: "n of m", opening its keys as boxes. */
function More({ m, idx, draft, keysEditable, toggle, openChip, setOpenChip }: {
  m: AccessModule; idx: Map<string, KeyInfo>; draft: Draft; keysEditable: boolean; toggle: (keys: string[]) => void
  openChip: string | null; setOpenChip: (id: string | null) => void
}) {
  const id = `more:${m.name}`
  const on = m.more.filter((k) => isGiven(idx, draft, k.key)).length
  return (
    <Popover open={openChip === id} onOpenChange={(o) => setOpenChip(o ? id : null)} className="w-72"
      trigger={<button type="button" tabIndex={-1} aria-label={`${m.label}, More: ${on} of ${m.more.length}`}
        className="rounded-full border border-neutral-200 bg-neutral-50 px-2.5 py-0.5 text-xs text-neutral-700">{on} of {m.more.length}</button>}>
      <ul className="flex flex-col gap-1 p-1 text-sm">
        {m.more.map((k) => (
          <li key={k.key}>
            <Checkbox checked={isGiven(idx, draft, k.key)} onCheckedChange={() => toggle([k.key])}
              disabled={!keysEditable || (!isGiven(idx, draft, k.key) && !mayGive(idx, k.key))}
              label={<>{k.key_label}{k.lock && !isGiven(idx, draft, k.key) && <span className="text-xs text-neutral-500"> · {k.lock.message}</span>}
                {k.included_in?.length ? <span className="text-xs text-neutral-500"> · {includedHere(idx, draft, k.included_in)}</span> : null}</>} />
          </li>
        ))}
      </ul>
    </Popover>
  )
}

/** A read-only scope's detail: the rows in words, and for a person each source that gives them — View's, and Edit's,
 *  Delete's, Export's per source of their key (a source with no rows of the action: its View rows), a transition's per
 *  source of its key (none of its own: the rows of Edit). */
function ReadOnlyScope({ e, type, owner, action }: { e: AccessEntity; type: DataRuleType | undefined; owner: AccessRead['owner']; action: ScopeAction }) {
  const sources = action === 'read' ? e.scope?.sources : e.scope?.actions?.[action]?.sources
  if (!sources) {
    return <p className="p-2 text-xs text-neutral-600">Rows: {scopeWords(savedScope(e, action), type, owner, templates(type, undefined, action), insideOf(action))}</p>
  }
  const words = (blocks: DataRuleBlock[]) => action !== 'read' && blocks.length === 0
    ? (isMove(action) ? 'Same as Edit (the rows of Edit)' : 'Same as View (its View rows)')
    : scopeWords(action === 'read' ? savedScope({ ...e, scope: { ...e.scope!, blocks } })
      : savedScope({ ...e, scope: { ...e.scope!, actions: { [action]: { mode: 'conditions' as const, blocks } } } }, action), type, 'role')
  return (
    <ul className="flex flex-col gap-1 p-2 text-xs text-neutral-700">
      {sources.map((s, i) => (
        <li key={i}>
          <span className="font-medium">{sourceWords(s)}</span>
          {s.role_zone && <span> · only from {s.role_zone}{s.counts_here === false ? ' (not from here)' : ''}</span>}
          {': '}
          {s.kind === 'direct' ? (isMove(action) ? words([]) : 'gives no rows') : words(s.blocks)}
        </li>
      ))}
      {sources.length === 0 && <li>No source gives this permission.</li>}
      {action === 'read' && e.scope?.direct_only && <li className="text-warning-700">Given directly only: this gives no rows.</li>}
    </ul>
  )
}
