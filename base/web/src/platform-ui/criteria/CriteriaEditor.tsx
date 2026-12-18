import { ArrowDown, ArrowUp, MoreHorizontal, Plus, Trash2 } from 'lucide-react'
import { useEffect, useId, useState } from 'react'
import { Segmented } from '../primitives/ChoiceControls'
import { DropdownMenu } from '../primitives/DropdownMenu'
import { DateInput, NumberInput } from '../primitives/FieldInputs'
import { IconButton } from '../primitives/IconButton'
import { Cluster, Stack } from '../primitives/Layout'
import { MultiSelect } from '../primitives/MultiSelect'
import { Select } from '../primitives/Select'
import { Button, Input } from '../primitives/shell'
import type { RuleAtom, RuleFieldInfo, RuleNode } from '../identity/client'
import { arity, blankValue, describe, incomplete, opWords, toNode, type Group, type GroupMode, type Item } from '../identity/dataRules'
import { MODE_NOTE, opNote, variableNote } from './criteriaNotes'

const MODES = [{ value: 'all', label: 'All of' }, { value: 'any', label: 'Any of' }, { value: 'none', label: 'None of' }]
const LITERAL = '__value__'

export interface CriteriaEditorProps {
  value: Group
  onChange: (g: Group) => void
  fields: RuleFieldInfo[]
  /** Read-only: the controls show, disabled. */
  disabled?: boolean
  /** How deep groups may nest: "+ Group" is offered only above it (data access 3, as built; a transition or a
   *  notification rule 1, the user's sample's shape). */
  maxDepth?: number
  /** The short note under each choice (default on). */
  notes?: boolean
  /** Show what still keeps it from being saved, under the editor (off where the caller already says it). */
  showProblem?: boolean
  /** "Matches N records" under the editor, for a complete condition (none: no count). */
  count?: (node: RuleNode | null) => Promise<number>
}

/** The base's one criteria editor (components.md §1; the P1.2 condition builder, promoted): groups "All of" / "Any of" /
 *  "None of" that nest up to `maxDepth`, and lines Field → Operator → Value, where a value is typed or picked by the
 *  field's kind, or is a variable that fits the field (Me, My units…). Under each choice, a short generated note. */
export function CriteriaEditor({ value, onChange, fields, disabled, maxDepth = 3, notes = true, showProblem, count }: CriteriaEditorProps) {
  const problem = incomplete(value)
  return (
    <Stack gap={2}>
      <GroupBox group={value} onChange={onChange} fields={fields} disabled={disabled} depth={0} maxDepth={maxDepth} notes={notes} />
      {showProblem && problem && <p className="text-sm text-danger-700" role="alert">{problem}</p>}
      {count && <MatchCount group={value} complete={problem === null} count={count} />}
    </Stack>
  )
}

/** "Matches N records": asked 400 ms after the last change, only for a complete condition; the last answer wins. */
function MatchCount({ group, complete, count }: { group: Group; complete: boolean; count: (n: RuleNode | null) => Promise<number> }) {
  const key = JSON.stringify(toNode(group))
  const [state, setState] = useState<{ key: string; text: string } | null>(null)
  useEffect(() => {
    if (!complete) return
    let live = true
    const t = setTimeout(() => {
      setState({ key, text: 'Counting…' })
      count(JSON.parse(key) as RuleNode | null).then(
        (n) => live && setState({ key, text: `Matches ${n.toLocaleString()} record${n === 1 ? '' : 's'}` }),
        () => live && setState({ key, text: 'Could not count the matching records' }))
    }, 400)
    return () => { live = false; clearTimeout(t) }
  }, [key, complete, count])
  const text = !complete ? 'Complete every line to see how many records match.' : state?.key === key ? state.text : 'Counting…'
  return <p className="text-sm text-neutral-600" role="status">{text}</p>
}

function Note({ id, text }: { id: string; text: string }) {
  return text ? <p id={id} className="text-xs text-neutral-500">{text}</p> : null
}

function GroupBox({ group, onChange, onRemove, fields, disabled, depth, maxDepth, notes }: {
  group: Group; onChange: (g: Group) => void; onRemove?: () => void; fields: RuleFieldInfo[]; disabled?: boolean
  depth: number; maxDepth: number; notes: boolean
}) {
  const noteId = useId()
  const set = (i: number, item: Item) => onChange({ ...group, items: group.items.map((x, j) => (j === i ? item : x)) })
  const drop = (i: number) => onChange({ ...group, items: group.items.filter((_, j) => j !== i) })
  const move = (i: number, by: -1 | 1) => {
    const items = [...group.items]
    ;[items[i], items[i + by]] = [items[i + by], items[i]]
    onChange({ ...group, items })
  }
  const first = fields[0]
  const line = (): Item => ({ kind: 'line', atom: { field: first.name, op: first.ops.includes('eq') ? 'eq' : first.ops[0], value: '' } })
  const showMode = group.items.length >= 2 || group.mode === 'none'
  const mover = (i: number) => group.items.length < 2 ? undefined : { up: i > 0 ? () => move(i, -1) : undefined, down: i < group.items.length - 1 ? () => move(i, 1) : undefined }
  return (
    <div role="group" aria-label={depth === 0 ? 'Condition' : 'Group'}
      className={depth ? 'rounded-md border border-neutral-200 bg-neutral-50 p-2' : undefined}>
      <Stack gap={2}>
        {(showMode || onRemove) && (
          <div>
            <Cluster gap={2}>
              {/* how lines combine matters from the second line on (None of: also for one) */}
              {showMode && (
                <Segmented aria-label="Combine the lines" value={group.mode} options={MODES} disabled={disabled}
                  aria-describedby={notes ? noteId : undefined}
                  onChange={(m) => onChange({ ...group, mode: m as GroupMode })} />
              )}
              {onRemove && <IconButton label="Remove this group" icon={<Trash2 className="h-4 w-4" />} onClick={onRemove} disabled={disabled} />}
            </Cluster>
            {notes && showMode && <Note id={noteId} text={MODE_NOTE[group.mode] ?? ''} />}
          </div>
        )}
        {group.items.map((item, i) => item.kind === 'line'
          ? <AtomLine key={i} atom={item.atom} fields={fields} disabled={disabled} notes={notes} mover={mover(i)}
              onChange={(atom) => set(i, { kind: 'line', atom })} onRemove={() => drop(i)} />
          : <GroupBox key={i} group={item} fields={fields} disabled={disabled} depth={depth + 1} maxDepth={maxDepth} notes={notes}
              onChange={(g) => set(i, g)} onRemove={() => drop(i)} />)}
        <Cluster gap={2}>
          <Button type="button" size="sm" variant="secondary" disabled={disabled || !first}
            onClick={() => onChange({ ...group, items: [...group.items, line()] })}><Plus className="h-4 w-4" />Condition</Button>
          {depth < maxDepth && (
            <Button type="button" size="sm" variant="secondary" disabled={disabled || !first}
              onClick={() => onChange({ ...group, items: [...group.items, { kind: 'group', mode: 'any', items: [line()] }] })}>
              <Plus className="h-4 w-4" />Group</Button>
          )}
        </Cluster>
      </Stack>
    </div>
  )
}

const isVar = (v: unknown): v is { var: string; days?: number } => typeof v === 'object' && v !== null && 'var' in v

function AtomLine({ atom, onChange, onRemove, fields, disabled, notes, mover }: {
  atom: RuleAtom; onChange: (a: RuleAtom) => void; onRemove: () => void; fields: RuleFieldInfo[]; disabled?: boolean
  notes: boolean; mover?: { up?: () => void; down?: () => void }
}) {
  const ids = { field: useId(), op: useId(), source: useId() }
  const field = fields.find((f) => f.name === atom.field)
  const ops = field?.ops ?? []
  const vars = (field?.variables ?? []).filter((v) => v.ops.includes(atom.op) && (arity(atom.op) !== 'two'))
  const source = isVar(atom.value) ? atom.value.var : LITERAL
  const said = describe(atom, fields)
  const fieldNote = notes ? field?.help ?? '' : ''
  const operatorNote = notes ? opNote(atom.op, field?.kind) : ''
  const sourceNote = notes && isVar(atom.value) ? variableNote(atom.value.var) : ''
  // Its own width decides (a container query): in a narrow place (the side panel) the field and the trash on the first
  // line, the operator and the value under them; from 42rem everything on one line.
  return (
    <div className="@container" role="group" aria-label={said}>
    <div className="grid grid-cols-[minmax(0,1fr)_auto] items-start gap-2 @2xl:grid-cols-[auto_minmax(0,1fr)_auto]">
        <Select aria-label="Field" className="col-start-1 row-start-1 w-full @2xl:w-48" value={atom.field} disabled={disabled}
          aria-describedby={fieldNote ? ids.field : undefined}
          options={fields.map((f) => ({ value: f.name, label: f.label }))}
          onChange={(name) => {
            const f = fields.find((x) => x.name === name)
            if (!f) return
            const op = f.ops.includes(atom.op) ? atom.op : f.ops.includes('eq') ? 'eq' : f.ops[0]
            onChange({ field: f.name, op, value: blankValue(op) })
          }} />
      <Cluster gap={2} align="start" className="col-span-2 row-start-2 @2xl:col-span-1 @2xl:col-start-2 @2xl:row-start-1">
        <Select aria-label="Operator" className="w-36 @2xl:w-44" value={atom.op} disabled={disabled}
          aria-describedby={operatorNote ? ids.op : undefined}
          options={ops.map((o) => ({ value: o, label: opWords(o, field?.kind) }))}
          onChange={(op) => op && onChange({ ...atom, op, value: blankValue(op) })} />
        {arity(atom.op) !== 'none' && vars.length > 0 && (
          <Select aria-label="Value from" className="w-40 @2xl:w-52" value={source} disabled={disabled}
            aria-describedby={sourceNote ? ids.source : undefined}
            options={[{ value: LITERAL, label: 'A value' }, ...vars.map((v) => ({ value: v.name, label: v.label }))]}
            onChange={(s) => onChange({ ...atom, value: s === LITERAL || s === null ? blankValue(atom.op) : { var: s } })} />
        )}
        {/* narrow: the value takes the rest of the operator's line (its own line only below 8rem) */}
        {arity(atom.op) !== 'none' && (!isVar(atom.value) || atom.value.var === 'today') && (
          <div className="min-w-[8rem] flex-1 @2xl:flex-none @max-2xl:[&>*]:w-full">
            {isVar(atom.value)
              ? <DaysInput atom={atom} onChange={onChange} disabled={disabled} />
              : field && <ValueInput field={field} op={atom.op} value={atom.value} disabled={disabled} onChange={(value) => onChange({ ...atom, value })} />}
          </div>
        )}
      </Cluster>
      <Cluster gap={1} className="col-start-2 row-start-1 @2xl:col-start-3">
        {mover && (
          <DropdownMenu label={`Move: ${said}`} align="end"
            trigger={<Button type="button" size="sm" variant="ghost" aria-label={`Move: ${said}`} title="Move" disabled={disabled}>
              <MoreHorizontal className="h-4 w-4" aria-hidden /></Button>}
            items={[
              { label: 'Move up', icon: <ArrowUp className="h-4 w-4" />, onSelect: () => mover.up?.(), disabled: !mover.up, disabledReason: mover.up ? undefined : 'It is the first line.' },
              { label: 'Move down', icon: <ArrowDown className="h-4 w-4" />, onSelect: () => mover.down?.(), disabled: !mover.down, disabledReason: mover.down ? undefined : 'It is the last line.' },
            ]} />
        )}
        <IconButton label="Remove this condition" icon={<Trash2 className="h-4 w-4" />} onClick={onRemove} disabled={disabled} />
      </Cluster>
    </div>
    {/* the notes under the line, in the order of its choices; each is its control's description */}
    {(fieldNote || operatorNote || sourceNote) && (
      <div className="mt-1 flex flex-wrap gap-x-4" data-criteria-notes>
        <Note id={ids.field} text={fieldNote} />
        <Note id={ids.op} text={operatorNote} />
        <Note id={ids.source} text={sourceNote} />
      </div>
    )}
    </div>
  )
}

/** Today ± N days (only for today). */
function DaysInput({ atom, onChange, disabled }: { atom: RuleAtom; onChange: (a: RuleAtom) => void; disabled?: boolean }) {
  const v = atom.value as { var: string; days?: number }
  if (v.var !== 'today') return null
  return (
    <label className="flex items-center gap-1 text-sm text-neutral-600">
      <span>± days</span>
      <NumberInput aria-label="Days from today" className="w-24" disabled={disabled} value={v.days ?? ''}
        onChange={(e) => {
          const days = e.target.value === '' ? undefined : Math.trunc(Number(e.target.value))
          onChange({ ...atom, value: days ? { var: 'today', days } : { var: 'today' } })
        }} />
    </label>
  )
}

/** A choice's value as the field's kind: a tree's node ids are numbers. */
const typed = (field: RuleFieldInfo, v: string): unknown => (field.kind === 'tree' ? Number(v) : field.kind === 'bool' ? v === 'true' : v)

function ValueInput({ field, op, value, onChange, disabled }: {
  field: RuleFieldInfo; op: string; value: unknown; onChange: (v: unknown) => void; disabled?: boolean
}) {
  const options = field.kind === 'bool'
    ? [{ value: 'true', label: 'Yes' }, { value: 'false', label: 'No' }]
    : field.choices.map((c) => ({ value: String(c.value), label: `${'  '.repeat(Math.max((c.depth ?? 1) - 1, 0))}${c.label}` }))
  const a = arity(op)
  if (a === 'two') {
    const [lo, hi] = Array.isArray(value) ? value : [null, null]
    const side = (v: unknown, i: number) => (
      <One field={field} value={v ?? ''} disabled={disabled} label={i ? 'To' : 'From'}
        onChange={(x) => onChange(i ? [lo, x === '' ? null : x] : [x === '' ? null : x, hi])} />
    )
    return <Cluster gap={1}>{side(lo, 0)}<span className="text-sm">and</span>{side(hi, 1)}</Cluster>
  }
  if (a === 'many') {
    const values = Array.isArray(value) ? value.map(String) : []
    if (options.length) {
      return <MultiSelect label="Values" className="w-64" options={options} values={values} disabled={disabled}
        onChange={(vs) => onChange(vs.map((v) => typed(field, v)))} />
    }
    return <Input aria-label="Values, separated by commas" className="w-64" disabled={disabled} value={values.join(', ')}
      onChange={(e) => onChange(e.target.value.split(',').map((x) => x.trim()).filter(Boolean))} />
  }
  if (options.length) {
    return <Select aria-label="Value" className="w-56" value={value === '' || value == null ? null : String(value)}
      options={options} disabled={disabled} onChange={(v) => onChange(v === null ? '' : typed(field, v))} />
  }
  return <One field={field} value={value} onChange={onChange} disabled={disabled} label="Value" />
}

function One({ field, value, onChange, disabled, label }: {
  field: RuleFieldInfo; value: unknown; onChange: (v: unknown) => void; disabled?: boolean; label: string
}) {
  const text = value == null ? '' : String(value)
  if (field.kind === 'number' && field.currency) {
    // money: a number in the field's currency, to the cent
    return (
      <label className="flex items-center gap-1 text-sm text-neutral-600">
        <span>{field.currency}</span>
        <NumberInput aria-label={`${label} (${field.currency})`} className="w-32" step="0.01" disabled={disabled} value={text}
          onChange={(e) => onChange(e.target.value)} />
      </label>
    )
  }
  if (field.kind === 'number') return <NumberInput aria-label={label} className="w-32" disabled={disabled} value={text} onChange={(e) => onChange(e.target.value)} />
  if (field.kind === 'date') return <DateInput aria-label={label} className="w-40" disabled={disabled} value={text} onChange={(e) => onChange(e.target.value)} />
  if (field.kind === 'datetime') {
    // a day, sent as its start in UTC (the server compares instants)
    return <DateInput aria-label={label} className="w-40" disabled={disabled} value={text.slice(0, 10)}
      onChange={(e) => onChange(e.target.value ? `${e.target.value}T00:00:00+00:00` : '')} />
  }
  return <Input aria-label={label} className="w-56" disabled={disabled} value={text} maxLength={255} onChange={(e) => onChange(e.target.value)} />
}
