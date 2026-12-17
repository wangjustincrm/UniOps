import { Plus, Trash2 } from 'lucide-react'
import { Segmented } from '../primitives/ChoiceControls'
import { DateInput, NumberInput } from '../primitives/FieldInputs'
import { IconButton } from '../primitives/IconButton'
import { Cluster, Stack } from '../primitives/Layout'
import { MultiSelect } from '../primitives/MultiSelect'
import { Select } from '../primitives/Select'
import { Button, Input } from '../primitives/shell'
import type { RuleAtom, RuleFieldInfo } from './client'
import { arity, blankValue, opWords, type Group, type GroupMode, type Item } from './dataRules'

const MODES = [{ value: 'all', label: 'All of' }, { value: 'any', label: 'Any of' }, { value: 'none', label: 'None of' }]
const LITERAL = '__value__'

/** The condition builder (P1.2 §1): groups "All of" / "Any of" / "None of" that nest, and lines Field → Operator →
 *  Value, where a value is typed or picked by the field's kind, or is a variable that fits the field (Me, My units…). */
export function ConditionBuilder({ value, onChange, fields, disabled }: {
  value: Group; onChange: (g: Group) => void; fields: RuleFieldInfo[]; disabled?: boolean
}) {
  return <GroupBox group={value} onChange={onChange} fields={fields} disabled={disabled} depth={0} />
}

function GroupBox({ group, onChange, onRemove, fields, disabled, depth }: {
  group: Group; onChange: (g: Group) => void; onRemove?: () => void; fields: RuleFieldInfo[]; disabled?: boolean; depth: number
}) {
  const set = (i: number, item: Item) => onChange({ ...group, items: group.items.map((x, j) => (j === i ? item : x)) })
  const drop = (i: number) => onChange({ ...group, items: group.items.filter((_, j) => j !== i) })
  const first = fields[0]
  const line = (): Item => ({ kind: 'line', atom: { field: first.name, op: first.ops.includes('eq') ? 'eq' : first.ops[0], value: '' } })
  return (
    <div role="group" aria-label={depth === 0 ? 'Condition' : 'Group'}
      className={depth ? 'rounded-md border border-neutral-200 bg-neutral-50 p-2' : undefined}>
      <Stack gap={2}>
        {(group.items.length >= 2 || group.mode === 'none' || onRemove) && (
          <Cluster gap={2}>
            {/* how lines combine matters from the second line on (None of: also for one) */}
            {(group.items.length >= 2 || group.mode === 'none') && (
              <Segmented aria-label="Combine the lines" value={group.mode} options={MODES} disabled={disabled}
                onChange={(m) => onChange({ ...group, mode: m as GroupMode })} />
            )}
            {onRemove && <IconButton label="Remove this group" icon={<Trash2 className="h-4 w-4" />} onClick={onRemove} disabled={disabled} />}
          </Cluster>
        )}
        {group.items.map((item, i) => item.kind === 'line'
          ? <AtomLine key={i} atom={item.atom} fields={fields} disabled={disabled}
              onChange={(atom) => set(i, { kind: 'line', atom })} onRemove={() => drop(i)} />
          : <GroupBox key={i} group={item} fields={fields} disabled={disabled} depth={depth + 1}
              onChange={(g) => set(i, g)} onRemove={() => drop(i)} />)}
        <Cluster gap={2}>
          <Button type="button" size="sm" variant="secondary" disabled={disabled || !first}
            onClick={() => onChange({ ...group, items: [...group.items, line()] })}><Plus className="h-4 w-4" />Condition</Button>
          {depth < 3 && (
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

function AtomLine({ atom, onChange, onRemove, fields, disabled }: {
  atom: RuleAtom; onChange: (a: RuleAtom) => void; onRemove: () => void; fields: RuleFieldInfo[]; disabled?: boolean
}) {
  const field = fields.find((f) => f.name === atom.field)
  const ops = field?.ops ?? []
  const vars = (field?.variables ?? []).filter((v) => v.ops.includes(atom.op) && (arity(atom.op) !== 'two'))
  const source = isVar(atom.value) ? atom.value.var : LITERAL
  // Its own width decides (a container query): in a narrow place (the side panel) the field and the trash on the first
  // line, the operator and the value under them; from 42rem everything on one line.
  return (
    <div className="@container">
    <div className="grid grid-cols-[minmax(0,1fr)_auto] items-start gap-2 @2xl:grid-cols-[auto_minmax(0,1fr)_auto]">
        <Select aria-label="Field" className="col-start-1 row-start-1 w-full @2xl:w-48" value={atom.field} disabled={disabled}
          options={fields.map((f) => ({ value: f.name, label: f.label }))}
          onChange={(name) => {
            const f = fields.find((x) => x.name === name)
            if (!f) return
            const op = f.ops.includes(atom.op) ? atom.op : f.ops.includes('eq') ? 'eq' : f.ops[0]
            onChange({ field: f.name, op, value: blankValue(op) })
          }} />
      <Cluster gap={2} align="start" className="col-span-2 row-start-2 @2xl:col-span-1 @2xl:col-start-2 @2xl:row-start-1">
        <Select aria-label="Operator" className="w-36 @2xl:w-44" value={atom.op} disabled={disabled}
          options={ops.map((o) => ({ value: o, label: opWords(o, field?.kind) }))}
          onChange={(op) => op && onChange({ ...atom, op, value: blankValue(op) })} />
        {arity(atom.op) !== 'none' && vars.length > 0 && (
          <Select aria-label="Value from" className="w-40 @2xl:w-52" value={source} disabled={disabled}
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
      <div className="col-start-2 row-start-1 @2xl:col-start-3">
        <IconButton label="Remove this condition" icon={<Trash2 className="h-4 w-4" />} onClick={onRemove} disabled={disabled} />
      </div>
    </div>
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
  if (field.kind === 'number') return <NumberInput aria-label={label} className="w-32" disabled={disabled} value={text} onChange={(e) => onChange(e.target.value)} />
  if (field.kind === 'date') return <DateInput aria-label={label} className="w-40" disabled={disabled} value={text} onChange={(e) => onChange(e.target.value)} />
  if (field.kind === 'datetime') {
    // a day, sent as its start in UTC (the server compares instants)
    return <DateInput aria-label={label} className="w-40" disabled={disabled} value={text.slice(0, 10)}
      onChange={(e) => onChange(e.target.value ? `${e.target.value}T00:00:00+00:00` : '')} />
  }
  return <Input aria-label={label} className="w-56" disabled={disabled} value={text} maxLength={255} onChange={(e) => onChange(e.target.value)} />
}
