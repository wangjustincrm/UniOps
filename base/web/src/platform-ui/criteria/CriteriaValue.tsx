import type { RuleAtom, RuleFieldInfo } from '../identity/client'
import { arity } from '../identity/dataRules'
import { DateInput, NumberInput } from '../primitives/FieldInputs'
import { Cluster } from '../primitives/Layout'
import { MultiSelect } from '../primitives/MultiSelect'
import { Select } from '../primitives/Select'
import { Input } from '../primitives/shell'

// A criteria line's value, typed or picked by its field's kind: the same in both layouts of the criteria editor.

/** Today ± N days (only for today). */
export function DaysInput({ atom, onChange, disabled }: { atom: RuleAtom; onChange: (a: RuleAtom) => void; disabled?: boolean }) {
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

export function ValueInput({ field, op, value, onChange, disabled }: {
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
